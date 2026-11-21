# Flink 反压排查权威指南（实战版）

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

排查反压要回答四个递进的问题：**是不是反压（还是模仿者）？反压的形态是什么（全局还是倾斜）？源头在哪个算子？先做什么后做什么？** 前三个靠指标体系回答（第 2~7 章），第四个靠处置时序回答（第 8 章）。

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
| `numRecordsInPerSecond` / `numRecordsOutPerSecond` | 上下游速率对比：上游明显高于下游 ⇒ 反压的直观表现。但**速率低 ≠ 反压**（可能只是 Source 慢），必须结合第 3/4 章确认。另一个更重要的用法见 6.2：**对比历史基线判断是流量涨了还是算子慢了** |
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

## 6. 实战排查主线：从症状到定位

真实故障从不以"我发生了反压"开场，而是以症状开场：延迟涨了、Kafka Lag 涨了、Checkpoint 开始超时、业务方投诉数据慢。**反压只是候选假设之一，而且经常不是真相**——所以排查主线的第一步是鉴别诊断，而不是直接翻反压指标。

### 6.1 症状入口：先做鉴别诊断

| 症状 | 是反压吗 | 快速鉴别 |
|------|---------|---------|
| Kafka Lag 涨，但 Job Graph 无红色顶点、Source 之外 Idle 偏高 | ❌ Source 读取能力/并行度不足，或上游写入暴涨 | 看 Source 顶点 busy 是否打满 + Lag 增速 vs 消费速率 |
| 延迟涨 + 某顶点 Busy 打满、其上游 BackPressured 高 | ✅ 计算瓶颈反压 | 进 6.2 快速分诊，再走第 7 章定位 |
| 延迟涨 + 反压随 Checkpoint 周期同步起伏 | ⚠️ Checkpoint 劣化**导致**的周期性反压 | 对齐 checkpoint 时间线，看 alignment/sync 时长与状态大小（见 7.4） |
| 延迟涨 + 下游 Idle 高、全链路无 backPressured | ❌ Watermark 停滞（idle 分区卡住窗口）或上游真没数据 | 看 `currentInputWatermark` 是否长期不推进（见 7.4） |
| 反压只在整点/固定周期出现 | ⚠️ 定时器/窗口集中触发风暴，形似反压 | busy 周期性尖峰而 backPressured 不高（见 7.4） |

### 6.2 五分钟快速分诊：拿到告警先做三件事

确认真的是反压嫌疑后，不要一上来就逐指标巡检。生产上最快的三个动作：

1. **看 Job Graph 色块交界**：Web UI 作业总览一眼扫过去，红色（HIGH）与非红色顶点的**交界处就是源头**——最后一个红顶点的直接下游是头号嫌疑。几十个顶点的大作业，这一步 10 秒钟完成粗定位；
2. **对比吞吐历史基线**：把 `numRecordsInPerSecond` 的当前曲线和昨天/上周同时段叠在一起。**流量涨了 ⇒ 容量问题**（走扩容/限流），**流量没涨但处理慢了 ⇒ 性能劣化**（走代码/状态/GC 排查）——两条路的处置完全不同，这一眼决定作战方向；
3. **查 Checkpoint 是否同步劣化**：最近几次 checkpoint 的时长、大小、失败率有没有和反压同时恶化。有 ⇒ 反压与 checkpoint 互相拖累的复合问题（第 8 章有专门对策）；没有 ⇒ 单纯吞吐问题。

### 6.3 完整定位流程（指标级）

快速分诊圈定方向后，用指标体系走完整流程：

1. **确认持续性**：反压指标看 5~10 分钟窗口。负载尖峰、Checkpoint 期间、故障恢复追数据造成的临时反压通常可忽略，不必处置。
2. **圈定嫌疑顶点**：沿 Source → Sink 方向，找**最后一个 BackPressured 高（或 `outPoolUsage` 高）的顶点**——从最后一个正在经历反压的算子往后找，**它的下一个顶点就是头号嫌疑**。
3. **三分法定性嫌疑顶点**：Busy 高 ⇒ 坐实自身瓶颈（转入第 8 章：先止血，再用火焰图下钻）；BackPressured 也高 ⇒ 瓶颈在更下游，回到第 2 步；Idle 高 ⇒ 排除，重新审视圈定。
4. **Subtask 下钻查倾斜**：同一顶点内各 Subtask 的 ratio、`busyTimeMsPerSecond`、`numRecordsInPerSecond` 悬殊 ⇒ 倾斜，按 7.3 的三类倾斜继续下钻（记住 Vertex 级等级取的是最大值，一个红的就能把整个顶点标红）。
5. **甄别网络型反压**：发送侧 `outPoolUsage` 高、**所有**接收侧 `inPoolUsage` 低 ⇒ 瓶颈不在算子而在共享网络/同机其他进程（Checkpoint IO、DFS、日志、Metrics、其他 TM 进程）。

## 7. 准确判定：指标组合决策法

### 7.1 组合判读表（in/out PoolUsage 四象限）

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

### 7.2 三分法定性：受害者、嫌疑犯、挨饿者

对任一 Subtask，看三个时间指标的占比：

- **BackPressured 高** ⇒ **受害者**：瓶颈在下游，继续往下游找；
- **Busy 高（且 BackPressured 低）** ⇒ **嫌疑犯**：自己算不过来，就是瓶颈候选；
- **Idle 高** ⇒ **挨饿者**：上游给得慢，与反压无关，直接排除。

### 7.3 倾斜下钻：三类倾斜，三种对策

"部分 Subtask 红"只说明有倾斜，实战必须再分三类——成因不同，对策完全不同：

| 倾斜类型 | 特征 | 热区定位手段 | 对策 |
|---------|------|-------------|------|
| **Source 分区倾斜** | Source 算子各 Subtask `numRecordsOut` 悬殊，且与 Kafka partition 一一对应 | 对比各 partition 的消息量（kafka-consumer-groups / JMX per-partition lag） | 上游生产端改分区策略（key 打散）；Source 并行度对齐 partition 数；无法改上游时用自定义 partition 分配 |
| **key 热点** | keyBy 后的算子个别 Subtask `numRecordsIn` 远高于其他 | 对 key 做 topN 抽样统计（采样打印计数 / 窗口 topN 聚合），常见元凶：null/空字符串默认 key、头部大客户、爬虫流量集中 key | 两阶段聚合（加随机前缀 localKeyBy 预聚合 → 去前缀二次聚合）；热 key 单独通道处理；无效 key 提前过滤或旁路 |
| **定时器/窗口倾斜** | busy 呈周期性尖峰，与窗口触发时刻对齐，Subtask 间不均 | 对齐窗口 fire 时间线；检查是否大量窗口同时关闭 | 改增量聚合（`AggregateFunction`/`ProcessWindowFunction` 组合，避免全量缓存）；细化窗口粒度；加 allowedLateness 前先评估触发集中度 |

### 7.4 反压模仿者：像反压但不是反压

以下五种情况的表象与反压高度相似，误按反压处置会白费力气：

1. **速率下降 ≠ 反压**：先看 Source 是否本来就没数据（Idle 高、各池使用率低 ⇒ 挨饿而非反压）；
2. **GC 长停顿**：周期性"伪反压"与 GC 时间线重合，开 GC 日志比对；长停顿造成的阻塞要按 GC 问题处理（堆大小/收集器/内存泄漏），扩并行度无效；
3. **定时器/窗口集中触发风暴**：事件时间窗口 + 追数场景，大批窗口同时 fire，busy 周期性打满而 backPressured 不高。扩并行度同样无效，按 7.3 的定时器倾斜处置；
4. **Watermark 停滞**：某个 idle 的 Kafka 分区卡住 watermark 推进，窗口迟迟不输出，下游集体"挨饿"，表象像全局堵塞。看 `currentInputWatermark` 是否长期不推进，处置是 `WatermarkStrategy.withIdleness(...)`；
5. **Checkpoint 反向拖累**：大状态 + 对齐开销 + 在途数据大，checkpoint 期间出现与周期同步的反压。注意因果方向——不只是"反压导致 checkpoint 超时"，checkpoint 劣化同样会制造反压。对齐 checkpoint 时间线确认后，按第 8 章的非对齐 Checkpoint / Debloating 处置。

### 7.5 判定速查表

| 观察到的现象 | 结论 |
|--------------|------|
| `backPressuredTimeMsPerSecond` 持续 > 500 | 该 Subtask 严重反压（受害者），往下游找 |
| `busyTimeMsPerSecond` ≈ 1000 且 backPressured ≈ 0 | 该 Subtask 是瓶颈嫌疑犯 |
| `outPoolUsage` = 100% | 已被反压（比时间比率更早预警） |
| `inPoolUsage` 持续 ≈100% | 正在向上游施加反压 |
| floating ≈100% + exclusive ≈100% | 全部输入 Channel 被顶住：全局瓶颈 |
| floating ≈100% + exclusive 不高 | 仅部分 Channel 反压：疑似倾斜，进 7.3 分型 |
| 发送 out 高 + 所有接收 in 低 + 吞吐低 | 网络/credit 往返瓶颈，调 `buffers-per-channel` |
| busy 周期性尖峰 + backPressured 不高 | 定时器风暴或 GC，进 7.4 排除 |
| 吞吐涨 + 反压出现 | 容量问题（对比历史基线确认），走扩容/限流 |
| `inputQueueLength` = 0 | 正常（本地 Channel 恒为 0），该指标不可用 |

## 8. 定位之后：先止血、再根治、后防复发

故障现场没人先改代码。真实处置有严格的时序：**分钟级止血恢复业务，天级根治消除瓶颈，周级防复发避免重来**。

### 8.1 分钟级：止血（先恢复，再究因）

| 手段 | 适用场景 | 注意 |
|------|---------|------|
| **扩并行度** | 嫌疑犯 busy 打满且资源有余量；容量型反压 | 最快的止血手段；重启作业从最近 savepoint/checkpoint 恢复，评估恢复耗时与追数时间 |
| **上游限流/削峰** | 流量突增超过容量红线，扩容来不及 | 与业务方确认限流水位；Kafka 场景可降低消费速率保集群稳定 |
| **降级非核心逻辑** | enrichment 维表关联、旁路统计等拖慢主链路 | 临时跳过或抽样处理，恢复后补数；降级开关要提前预埋 |
| **临时放宽 Checkpoint** | checkpoint 与反压互相拖累 | 加大间隔甚至临时关闭换取吞吐，是**最后手段**——期间故障恢复会丢更多进度，必须有人盯守 |

### 8.2 天级：根治（按源头类型下钻）

**嫌疑犯 Busy 打满 → 火焰图下钻代码热点**（1.13+ Web UI 内置，默认关闭需显式开启 `rest.flamegraph.enabled: true`；1.13 之前只能 async-profiler/Arthas attach TM 进程；详细用法见姊妹篇《Flink 实战：使用火焰图定位作业性能瓶颈》）：

| 火焰图模式 | 采样对象 | 判读 |
|-----------|---------|------|
| **On-CPU** | 采样瞬间处于 RUNNABLE/NEW 状态的线程栈 | 顶部被用户函数/序列化栈占据 ⇒ 计算优化方向；注意 Java 中 socket 读也是 RUNNABLE，同步 IO 会混入此图，用"busy 高 + 容器 CPU 低"识破 |
| **Off-CPU** | 采样瞬间处于 WAITING/TIMED_WAITING/BLOCKED 状态的线程栈 | 全是 JDBC/HTTP 客户端阻塞栈 ⇒ 同步 IO 是元凶，改 `AsyncDataStream` 异步化，优化算法是白费力气 |
| **Full** | 全部状态混合（内置默认视图） | 初筛，看时间大致分布在哪一侧 |

抓图前提：负载持续稳定（busy 稳定接近 1000）再采样，间歇性负载下采样噪声会严重误导。三个高频热点模式：

1. **Kryo 回退**：火焰图出现 `com.esotericsoftware.kryo.*` 宽条 ⇒ POJO 未被识别、序列化回退到 Kryo。补无参构造器/getter-setter 或注册自定义 Serializer，往往一行改动换来数倍吞吐；
2. **RocksDB 状态访问**：`RocksDBValueState/MapState` 的 get/put 占比宽 ⇒ 状态访问是瓶颈。状态 TTL 瘦身、用 MapState 聚合访问替代细粒度多次访问、调 block cache；
3. **同步外部调用**：Off-CPU 图上 JDBC/HTTP/Redis 客户端栈占主导 ⇒ 异步化 + 连接池 + 本地缓存。

**其余源头类型的根治对策**：

| 源头类型 | 根治手段 |
|---------|---------|
| **数据倾斜** | 按 7.3 分型处置：分区策略 / 两阶段聚合、热 key 旁路 / 增量聚合 |
| **网络型（out 高 + 所有 in 低）** | 增大 `buffers-per-channel`；隔离同机资源竞争（Checkpoint 上传限速、DFS/日志 IO 隔离）；跨机房场景评估专线带宽 |
| **攒批不足（远程 Buffer 填充率低）** | 增大 `buffer-timeout`（默认 100ms）换取更高填充率，牺牲少量延迟 |
| **GC 伪反压** | 按 GC 调优处理：增大堆/换收集器/排查内存泄漏，反压会随之消失 |
| **反压与 Checkpoint 互拖** | ① **非对齐 Checkpoint**：1.11 实验性引入，**1.14 起 GA**，Barrier 越过在途数据直接推进，checkpoint 时长与在途数据量解耦；1.12+ 可配 `execution.checkpointing.aligned-checkpoint-timeout` 做"先对齐、超时转非对齐"的折中。② **Buffer Debloating（1.14+）**：把在途数据压到约 1 秒，同时缓解反压传导与 checkpoint 体量。1.13.6 只能用非对齐 Checkpoint（实验性）与对齐超时 |

> 根治上线后回到第 6/7 章复测：三分法角色翻转（原嫌疑犯 busy 下降、上游 backPressured 消退）才算闭环。

### 8.3 周级：防复发

- **容量基线沉淀**：把本次"流量水位 vs 处理能力"的对比数据归档，形成各核心作业的容量红线（如：单并行度稳定处理 X 条/秒，峰值流量需并行度 ≥ N）；
- **压测验证**：大促/补数等可预期高峰前，按容量基线做压测，提前扩容而不是等反压告警；
- **告警阈值治理**：复盘本次告警的时效与误报情况，调整阈值与分级（见第 9 章）；告警太多等于没有告警。

## 9. 监控落地：Prometheus + 告警规则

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

告警分级建议（避免告警疲劳）：`backPressured > 500` 持续 5 分钟为 **warning**（工作时间处理）；`> 900` 持续 10 分钟且伴随端到端延迟/Lag 上涨为 **critical**（立即介入）。**反压告警要与业务后果指标（Lag、延迟）联动升级**——只有反压没有后果的可以降级处理，避免值班同学被无后果的 warning 淹没。

Grafana 面板建议：每个核心顶点一块，画 BackPressured/Busy/Idle 堆叠面积图 + `outPoolUsage`/`inPoolUsage` 双折线，两坐标系对照着看；再加一块**吞吐日线对比面板**（今天 vs 昨天 vs 上周同时段），支撑 6.2 的基线对比动作。

## 10. 总结

| 主题 | 结论（基线 1.13.6+，差异已标注） |
|------|-------------------------------|
| 排查主线 | 症状入口鉴别诊断 → 5 分钟快速分诊（色块交界/基线对比/checkpoint 联动）→ 指标级完整定位 → 止血 → 根治 → 防复发 |
| 反压本质 | 输出 Buffer 申请被阻塞，压力沿 credit-based 流控逆向传导；是自我保护而非故障 |
| 第一权威信号 | `backPressuredTimeMsPerSecond`（UI/REST 比率 = 它/1000；OK≤0.10<LOW≤0.5<HIGH）；1.13 起从线程采样切换为 Metrics |
| 时间预算 | busy + backPressured + idle ≈ 1000ms/秒，数值 ÷10 即百分比；busy 是派生值 |
| 缓冲坐标 | `outPoolUsage=100%` ⇒ 已被反压（更早预警）；`inPoolUsage` 持续 100% ⇒ 正在向上游施压 |
| 定性口诀 | BackPressured 高=受害者，Busy 高=嫌疑犯，Idle 高=挨饿者 |
| 倾斜分型 | Source 分区倾斜 / key 热点 / 定时器倾斜，定位手段与对策各不相同 |
| 反压模仿者 | GC 停顿、定时器风暴、Watermark 停滞、Checkpoint 反向拖累、Source 没数据 |
| 代码级下钻 | busy 打满坐实后用火焰图（1.13+ Web UI 内置，默认关闭需 `rest.flamegraph.enabled=true`）：On-CPU/Off-CPU 分流，高频热点为 Kryo 回退、RocksDB 访问、同步 IO |
| 治理时序 | 分钟级止血（扩容/限流/降级）→ 天级根治（火焰图/倾斜/网络/GC/checkpoint）→ 周级防复发（容量基线/压测/告警治理） |
| 版本线 | 非对齐 Checkpoint：1.11 实验 → 1.12 对齐超时 → **1.14 GA**；内置火焰图：**1.13+**（截至 1.15 默认关闭、experimental）；Buffer Debloating：**1.14+**；1.13.6 无 Debloating |
| 禁用指标 | `outputQueueLength` / `inputQueueLength`（本地 Channel 恒 0）；`numBuffersOut`（滞后）；Latency 直方图（非端到端） |

一句话收束：**从症状而非反压入场，先鉴别诊断排除模仿者，用色块交界和历史基线三分钟粗定位，再用时间三分法与 PoolUsage 四象限把源头和形态判准；处置上严守"止血→根治→防复发"的时序，busy 打满的嫌疑犯交给火焰图下钻到代码级**——这才是生产上跑得通的反压排查闭环。
