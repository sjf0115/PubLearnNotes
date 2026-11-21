# Flink 反压排查权威指南（深入浅出版）

> **版本基线：Flink 1.13.6 及之后版本**。本指南沉淀自多年生产环境的反压排查与处置经验，所有指标语义均已逐一对照 1.13.6 及之后版本的源码校准，1.14+ 的行为变化在对应位置单独标注。

---

## 1. 认识反压：一条堵车的高速公路

先把直觉建立起来。**反压（Backpressure）的物理本质一句话：发送侧拿不到可用的输出 Buffer，数据"写不出去"，压力沿着数据流逆向传导。**

想象一条多车道高速公路：

```
Source ──→ 算子A ──→ 算子B ──→ Sink
  车流        路段       路段     收费站

收费站（Sink）处理变慢
    → 它前面的路段（算子B）车流积压，路肩（输出缓冲池）停满
    → 算子B 也开不动了，继续往前堵（算子A、Source）
    → 最终整条公路瘫痪，吞吐量下降、延迟飙升
```

Flink 用 **credit-based 流控**实现这条传导链：下游定期告诉上游"我还有几个空闲 Buffer（credit）"，上游有 credit 才发数据。下游消费不动 → credit 耗尽 → 上游的输出 Buffer 申请被阻塞 → 上游的上游接着堵。**反压不是故障，而是系统的自我保护**——没有它，数据会在内存里无限堆积直到 OOM。

结合多年的生产排查经验，反压的成因归结为两大类：

| 成因 | 典型场景 |
|------|---------|
| **接收方慢** | 下游算子自身处理不过来（计算重、外部 IO 阻塞）、被更下游反压、GC 长停顿 |
| **网络通道慢** | 带宽被同机的 Checkpoint 上传、DFS 读写、日志、Metrics 上报等"邻居"超额占用 |

排查反压要回答三个递进的问题：**是否真的反压？反压的形态是什么（全局还是倾斜）？源头在哪个算子？** 下面先认识回答这些问题的观测工具。

## 2. 两套观测坐标系

Flink 提供了两套互补的指标坐标系，外加一组旁证：

| 坐标系 | 指标 | 回答的问题 |
|--------|------|-----------|
| **时间维度** | `busyTimeMsPerSecond` / `backPressuredTimeMsPerSecond` / `idleTimeMsPerSecond` | 任务线程这一秒在干嘛：干活？写不出去？还是没数据可干？ |
| **缓冲维度** | `outPoolUsage` / `inPoolUsage` / `floatingBuffersUsage` / `exclusiveBuffersUsage` | 缓冲池被占了多少：输出侧顶没顶满？输入侧吃不吃得下？ |
| **旁证** | `numRecordsIn/OutPerSecond`、`numBytes*`、`numBuffers*` | 速率与体量的交叉验证 |

**单看任何一个指标都可能误判**——速率低可能只是 Source 没数据；缓冲池满可能只是低并行度小作业的正常水位。两套坐标系互相印证，才能做到"准确"二字。

## 3. 时间三分法：第一权威信号

### 3.1 怎么理解"每秒花费的平均时间（毫秒）"

每个 Subtask 有一个主线程，任何时刻只可能处于三种状态之一。框架像掐秒表一样记账：进入某种状态记下起始时间，离开时把耗时累加到对应指标上。所以这组指标统计的**不是数据量，而是 1 秒钟内线程的"时间去向"**——1 秒 = 1000ms 的预算被切成三段：

```
|<---- busy ---->|<-- backPressured -->|<------ idle ------>|
   干活的时间          想输出但被堵住的时间      没活干等数据的时间

三者之和 ≈ 1000ms，因此数值 ÷ 10 就是百分比
```

三种状态的直观含义：

| 状态 | 线程在干什么 | 说明什么 |
|------|-------------|---------|
| **busy** | 反序列化输入、执行用户函数/窗口计算、序列化输出、处理 mailbox 任务 | 接近 1000 ⇒ 自己是计算瓶颈的**嫌疑犯** |
| **backPressured** | **有结果要往下游发，但发不出去**——阻塞在"申请一个可用的输出 Buffer"上（下游消费不动 → credit 不够 → 本地缓冲池占满） | 持续 > 100 即有可感知反压；接近 1000 为严重反压，自己是**受害者**，瓶颈在下游 |
| **idle** | **能发但没东西可发**——输入端没有数据到达，线程挂起等上游 | 高 ⇒ 在**挨饿**（上游慢或 Source 没数据），与反压方向相反，切勿混淆 |

读数示例：`backPressuredTimeMsPerSecond = 300` 表示统计周期内该 Subtask 平均每秒有 300ms（30% 的时间）卡在"想输出、输出不了"上。

三分法设计的精髓：**"卡住"被拆成了两种方向相反的处境**——输出侧被堵（backPressured，问题在下游）和输入侧断粮（idle，问题在上游）。混为一谈就会找错瓶颈。

### 3.2 版本差异：1.13 是分水岭

- **1.13 之前的 Web UI 反压比率来自线程栈采样**（周期性 `Thread.getStackTrace()` 统计阻塞占比），旧采样代码在 1.13 中已整体删除；
- **1.13.6 及之后**：Web UI/REST 的反压比率直接等于 `backPressuredTimeMsPerSecond / 1000`，是持续发布的 Metrics——零采样开销、秒级实时、可直接对接告警系统；
- 分级阈值不变：`ratio ≤ 0.10` → **OK**；`0.10 < ratio ≤ 0.5` → **LOW**；`ratio > 0.5` → **HIGH**。REST 端点 `/jobs/:jobid/vertices/:vertexid/backpressure`，每个 Subtask 返回 `ratio / idleRatio / busyRatio` 三元组；
- **Vertex 级等级 = 所有 Subtask ratio 的最大值**。UI 上一个 Vertex 标红，可能只有一个 Subtask 在反压——必须下钻 Subtask 视图区分"全局瓶颈"还是"数据倾斜"；
- `busyTimeMsPerSecond` 是**派生指标**（1000 − idle − backPressured），受启用开关门控：流式任务默认启用；在其他场景看到 NaN，是开关未启用而非数据缺失。

## 4. 缓冲池使用率：第二坐标系

时间三分法告诉你"线程被堵了多久"，缓冲维度告诉你"堵在哪一侧、堵了多少条通道"。

| 指标 | 语义与判读 |
|------|-----------|
| `outPoolUsage` | 输出侧本地缓冲池使用率。**= 100% ⇒ 该 Subtask 已被反压**，这是最直接的判定标准。它比时间比率**更早**：池满时任务可能还在往半满的 Buffer 里写、尚未真正阻塞，所以 `outPoolUsage=100%` 与 `backPressuredTimeMsPerSecond>0` 不要求同时出现 |
| `inPoolUsage` | 输入侧缓冲池使用率，**= floating + exclusive 两部分之和**（1.9 起的口径）。**持续 ≈100% ⇒ 输入吃满，正在（或即将）向上游施加反压**，是强信号 |
| `floatingBuffersUsage` | Gate 内共享浮动缓冲使用率。**未到 100% 基本可排除该输入在反压**；到 100% 且任一上游被反压 ⇒ 该输入正在对 Channel 施加反压 |
| `exclusiveBuffersUsage` | Channel 独占缓冲使用率。在 floating ≈100% 前提下，**它越高说明被反压的输入 Channel 越多**；接近 100% ⇒ 几乎所有 Channel 都被顶住（全局性瓶颈而非个别倾斜） |

两条解读"底噪"常识（避免把正常水位当反压）：

1. 任何使用过的输出 Channel 至少常驻占用 1 个 Buffer；接收侧要等 Buffer 中最后一条记录反序列化完才释放它；
2. 低并行度小作业的池使用率天然偏高，阈值要留余量。

> **历史注**：1.8 及之前因 FLINK-11082，空的在途 Buffer 也被计入 backlog，`inPoolUsage=100%` 在完全正常的场景也频繁出现；1.9 起只有"满的或已 flush 的" Buffer 才计入。当前基线（1.13.6+）不受影响，但引用老资料里的 `inPoolUsage` 阈值经验前，先确认对方的集群版本。

> **1.14+ 变化（Buffer Debloating，FLIP-147）**：开启 `taskmanager.network.memory.buffer-debloat.enabled=true` 后，Flink 会动态收缩在途 Buffer，把在途数据量控制在约 1 秒（`buffer-debloat.target`，默认 1s）以内。副作用是 **`inPoolUsage`/`outPoolUsage` 的解读基线会变**：Buffer 变小、池子常态水位下移，"使用率高"不再等价于旧口径的反压强度；配套新增了 `Status.Shuffle.Netty.UsedMemory/TotalMemory/UsedBuffers/TotalBuffers` 一组观测指标。1.13.6 无此特性。

## 5. 旁证与禁用指标

### 5.1 速率/体量指标（只能做交叉验证）

| 指标 | 用途与注意 |
|------|-----------|
| `numRecordsInPerSecond` / `numRecordsOutPerSecond` | 上下游速率对比：上游明显高于下游 ⇒ 反压的直观表现。但**速率低 ≠ 反压**（可能只是 Source 慢），必须结合第 3/4 章确认 |
| `numBytesInRemote` / `numBuffersInRemote` | 两者相除 = 远程 Buffer 平均填充率。**填充率过低且目标是吞吐** ⇒ 增大 `taskmanager.network.memory.buffer-timeout`（默认 100ms）攒批；本地 Channel 无需分析填充率 |
| `numBuffersOut` | **有滞后**：只在 Buffer 写满或被事件（如 Checkpoint Barrier）切断时才递增，不能用它做实时反压判断 |
| `numRecordsOut` ÷ `numBytesOut` | 估算平均序列化记录大小，用于容量规划，非反压指标 |

**吞吐型异常的经典组合**（生产中极易被误判为"算子慢"）：低吞吐 + 发送侧 `outPoolUsage` 频繁 100% + **所有**接收侧 `inPoolUsage` 低 ⇒ 不是算子慢，而是 credit 通知往返时延相对默认 exclusive 缓冲数过大、带宽吃不满（常见于跨机房/高延迟网络）。对策：增大 `taskmanager.network.memory.buffers-per-channel`（默认 2）。

### 5.2 不要使用的指标

**`outputQueueLength` / `inputQueueLength`**：工程实践中明确弃用，1.13.6+ 中它们仍存在但不可用于判断：

- 绝对 Buffer 数难以解释，含义强依赖并行度与 exclusive/floating 配置；
- **本地 Channel 没有独立输入队列**（直接复用输出队列），其贡献恒为 0（FLINK-12576）——纯本地传输的作业 `inputQueueLength` 恒为 0，用它配告警会永远静默。

一律改用 `*PoolUsage` 系列 + 时间三分法。

### 5.3 延迟指标（后果佐证）

`metrics.latency.interval` 开启后的 Latency 直方图可显示记录排队时间随反压上升，但注意三条边界：LatencyMarker 不进入用户代码，度量的**不是端到端延迟**；低负载 Channel 上每跳额外叠加约 `buffer_timeout / 2`；`subtask` 粒度指标量随并行度平方增长、开销大，只建议调试期短开（且依赖集群 NTP 时钟同步）。判断反压以第 3/4 章为准，延迟指标只做后果佐证。

## 6. 准确判定：指标组合决策法

### 6.1 组合判读表（in/out PoolUsage 四象限）

| | `outPoolUsage` 低 | `outPoolUsage` 高 |
|---|---|---|
| **`inPoolUsage` 低** | ✅ 健康 | 已被反压，属临时态：上游尚未（或不再）被反压 |
| **`inPoolUsage` 高** | 若**所有**上游 `outPoolUsage` 低：自身处理慢，即将向上游施加反压 | 被下游或网络反压，且很可能正在向上传播 |
| | 若**任一**上游 `outPoolUsage` 高：**可能正是反压源头** | 被下游反压并向上转发 |

叠加 `floating/exclusiveBuffersUsage` 进一步细分，回答"反压覆盖多少条通道"：

| | `exclusiveBuffersUsage` 低 | `exclusiveBuffersUsage` 高 |
|---|---|---|
| **floating 低 + 所有上游 out 低** | ✅ 健康 | 不应出现 |
| **floating 低 + 任一上游 out 高** | ⚠️ 疑似网络瓶颈 | 不应出现 |
| **floating 高 + 所有上游 out 低** | 反压将出现在**部分**输入 Channel | 反压将出现在**大部分/全部** Channel |
| **floating 高 + 任一上游 out 高** | 反压已在部分 Channel | 反压已在大部分/全部 Channel |

**"部分 Channel" 通常指向数据倾斜，"全部 Channel" 指向全局性瓶颈**——这张表是从"是否反压"走向"什么形态的反压"的关键。

### 6.2 三分法定性：受害者、嫌疑犯、挨饿者

对任一 Subtask，看三个时间指标的占比：

- **BackPressured 高** ⇒ **受害者**：瓶颈在下游，继续往下游找；
- **Busy 高（且 BackPressured 低）** ⇒ **嫌疑犯**：自己算不过来，就是瓶颈候选；
- **Idle 高** ⇒ **挨饿者**：上游给得慢，与反压无关，直接排除。

### 6.3 沿数据流定位源头（五步流程）

1. **确认持续性**：反压指标看 5~10 分钟窗口。负载尖峰、Checkpoint 期间、故障恢复追数据造成的临时反压通常可忽略，不必处置。
2. **圈定嫌疑顶点**：沿 Source → Sink 方向，找**最后一个 BackPressured 高（或 `outPoolUsage` 高）的顶点**——从最后一个正在经历反压的算子往后找，**它的下一个顶点就是头号嫌疑**。
3. **三分法定性嫌疑顶点**：Busy 高 ⇒ 坐实自身瓶颈（转入第 7 章治理）；BackPressured 也高 ⇒ 瓶颈在更下游，回到第 2 步；Idle 高 ⇒ 排除，重新审视圈定。
4. **Subtask 下钻查倾斜**：同一顶点内各 Subtask 的 ratio、`busyTimeMsPerSecond`、`numRecordsInPerSecond` 悬殊 ⇒ 倾斜（记住 Vertex 级等级取的是最大值，一个红的就能把整个顶点标红）。
5. **甄别网络型反压**：发送侧 `outPoolUsage` 高、**所有**接收侧 `inPoolUsage` 低 ⇒ 瓶颈不在算子而在共享网络/同机其他进程（Checkpoint IO、DFS、日志、Metrics、其他 TM 进程）。

### 6.4 排除假信号

- **速率下降就报反压**：先看 Source 是否本来就没数据（Idle 高、各池使用率低 ⇒ 挨饿而非反压）；
- **周期性反压与 GC 重合**：开 GC 日志比对时间线，长停顿造成的"伪反压"要按 GC 问题处理；
- **反压伴随 Checkpoint 超时**（`Checkpoint expired before completing...`）：这是反压的**后果**信号（Barrier 在反压通道中传播变慢），可作旁证，但不能反推源头位置。

### 6.5 判定速查表

| 观察到的现象 | 结论 |
|--------------|------|
| `backPressuredTimeMsPerSecond` 持续 > 500 | 该 Subtask 严重反压（受害者），往下游找 |
| `busyTimeMsPerSecond` ≈ 1000 且 backPressured ≈ 0 | 该 Subtask 是瓶颈嫌疑犯 |
| `outPoolUsage` = 100% | 已被反压（比时间比率更早预警） |
| `inPoolUsage` 持续 ≈100% | 正在向上游施加反压 |
| floating ≈100% + exclusive ≈100% | 全部输入 Channel 被顶住：全局瓶颈 |
| floating ≈100% + exclusive 不高 | 仅部分 Channel 反压：疑似倾斜 |
| 发送 out 高 + 所有接收 in 低 + 吞吐低 | 网络/credit 往返瓶颈，调 `buffers-per-channel` |
| `inputQueueLength` = 0 | 正常（本地 Channel 恒为 0），该指标不可用 |

## 7. 定位之后：治理手册

排查的终点是治理。按第 6 章定性出的源头类型对症下药：

| 源头类型 | 治理手段 |
|---------|---------|
| **嫌疑犯 Busy 打满（计算瓶颈）** | 提高该算子并行度；优化用户逻辑（减少同步 IO、改异步 `AsyncDataStream`、加本地缓存）；排查序列化开销与状态后端访问热点 |
| **数据倾斜（部分 Subtask 红）** | 两阶段聚合（localKeyBy 打散 + 二次聚合）；调整 key 设计；`rebalance()` 均匀分发 |
| **网络型（out 高 + 所有 in 低）** | 增大 `buffers-per-channel`；检查同机资源竞争（Checkpoint 上传限速、DFS/日志 IO 隔离）；跨机房场景评估专线带宽 |
| **攒批不足（远程 Buffer 填充率低）** | 增大 `buffer-timeout`（默认 100ms）换取更高填充率，牺牲少量延迟 |
| **GC 长停顿（伪反压）** | 按 GC 调优处理：增大堆/换收集器/排查内存泄漏，反压会随之消失 |
| **反压拖累 Checkpoint** | ① **非对齐 Checkpoint**：1.11 实验性引入，**1.14 起 GA**，Barrier 越过在途数据直接推进，反压场景下 checkpoint 时长与在途数据量解耦；1.12+ 可配 `execution.checkpointing.aligned-checkpoint-timeout` 做"先对齐、超时转非对齐"的折中。② **Buffer Debloating（1.14+）**：把在途数据压到约 1 秒，同时缓解反压传导与 checkpoint 体量。1.13.6 两者只能用非对齐 Checkpoint（实验性）与对齐超时 |

> 治理后回到第 6 章复测：三分法角色翻转（原嫌疑犯 busy 下降、上游 backPressured 消退）才算闭环。

## 8. 监控落地：Prometheus + 告警规则

```yaml
# flink-conf.yaml
metrics.reporter.prom.factory.class: org.apache.flink.metrics.prometheus.PrometheusReporterFactory
metrics.reporter.prom.port: 9250-9260
```

```promql
# 反压告警：任一 Subtask 每秒被反压时间超过 500ms，持续 5 分钟
max by (job_name, task_name) (flink_taskmanager_job_task_backPressuredTimeMsPerSecond) > 500
  for: 5m

# 瓶颈自证：Busy 打满，持续 5 分钟
max by (job_name, task_name) (flink_taskmanager_job_task_busyTimeMsPerSecond) > 900
  for: 5m

# 缓冲顶满旁证：输出池使用率
max by (job_name, task_name) (flink_taskmanager_job_task_outPoolUsage) > 0.9
  for: 5m
```

两条纪律：

1. **一律 `max by` subtask 而非 avg**——与 REST 端点"Vertex 级取 Subtask 最大 ratio"保持同一口径，避免单个倾斜 Subtask 被平均值稀释；
2. **告警必须带持续窗口（for）**——三分法指标是瞬时秒级值，单点尖峰（Checkpoint、追数）不应触发。

Grafana 面板建议：每个核心顶点一块，画 BackPressured/Busy/Idle 堆叠面积图 + `outPoolUsage`/`inPoolUsage` 双折线，两坐标系对照着看。

## 9. 总结

| 主题 | 结论（基线 1.13.6+，差异已标注） |
|------|-------------------------------|
| 反压本质 | 输出 Buffer 申请被阻塞，压力沿 credit-based 流控逆向传导；是自我保护而非故障 |
| 第一权威信号 | `backPressuredTimeMsPerSecond`（UI/REST 比率 = 它/1000；OK≤0.10<LOW≤0.5<HIGH）；1.13 起从线程采样切换为 Metrics |
| 时间预算 | busy + backPressured + idle ≈ 1000ms/秒，数值 ÷10 即百分比；busy 是派生值 |
| 缓冲坐标 | `outPoolUsage=100%` ⇒ 已被反压（更早预警）；`inPoolUsage` 持续 100% ⇒ 正在向上游施压 |
| 形态细分 | floating/exclusive 组合区分"部分 Channel（倾斜）"与"全部 Channel（全局瓶颈）" |
| 定性口诀 | BackPressured 高=受害者，Busy 高=嫌疑犯，Idle 高=挨饿者 |
| 定位方向 | 沿数据流找最后一个反压顶点，其下一个顶点是头号嫌疑；发送 out 高+所有接收 in 低 ⇒ 网络型 |
| 禁用指标 | `outputQueueLength` / `inputQueueLength`（本地 Channel 恒 0）；`numBuffersOut`（滞后）；Latency 直方图（非端到端） |
| 治理版本线 | 非对齐 Checkpoint：1.11 实验 → 1.12 对齐超时 → **1.14 GA**；Buffer Debloating：**1.14+**（开启后 PoolUsage 解读基线改变）；1.13.6 无 Debloating |
| 告警纪律 | max by subtask + 持续窗口，口径对齐 REST 的"取最大值" |

一句话收束：**先用时间三分法定性每个 Subtask 的角色（受害者/嫌疑犯/挨饿者），再用 PoolUsage 四象限表确认反压的方向与覆盖面，沿数据流走到"最后一个受害者的下游"即源头，最后按治理手册对症下药并复测闭环**——两套坐标系互相印证，才能把"是否反压"判准、把"反压在哪"判对、把"怎么治"落地。
