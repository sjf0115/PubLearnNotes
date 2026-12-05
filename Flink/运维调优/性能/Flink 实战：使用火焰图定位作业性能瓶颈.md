# Flink 实战：使用火焰图定位作业性能瓶颈

> **版本基线：Flink 1.13.6 及之后版本**。内置火焰图功能的配置项、REST 端点、采样与分类语义均已逐一对照 1.13/1.14/1.15 源码核实，与外部工具（async-profiler）的差异点单独标注。本文是《Flink 反压排查权威指南》的姊妹篇：反压指南负责把瓶颈定位到**算子级**（嫌疑犯 Busy 打满），本文负责下钻到**代码级**——CPU 时间到底烧在哪个调用栈上。

---



















## 1. 火焰图是什么：给线程"拍 X 光片"

### 1.1 采样式剖析的直觉

性能剖析（Profiling）分两派：**插桩式**（在代码里埋点计时，精确但侵入、开销大）和 **采样式**（周期性给线程"拍照"，记录它此刻正在执行哪个调用栈，低开销、统计意义上准确）。火焰图属于后者。

原理朴素得像人口普查：每隔一小段时间（比如 10ms）抓一次目标线程的调用栈，抓上几千次，然后把所有栈 **合并去重** 画成一张图——某个函数出现在栈里的次数越多，它在图上占的 **横向宽度** 就越宽。宽 = 时间占比高 = 热点。

### 1.2 怎么读火焰图：三个关键认知

火焰图是一种可视化手段，能够有效地给出以下几类问题的答案：
- 当前有哪些方法正在消耗 CPU 资源？
- 某个方法的消耗量与其他方法相比处于什么水平？
- 调用栈中是哪一连串调用，最终执行到了某个特定方法？

![](https://nightlies.apache.org/flink/flink-docs-release-2.3//fig/flame_graph_on_cpu.png)

火焰图是通过对调用栈进行多次采样构建而成的。每一次方法调用都用一个条形表示，条形的长度与该调用在采样样本中出现的次数成正比。
从 Flink 1.13 开始，Flink 已原生支持火焰图。要生成火焰图，请进入某个正在运行作业的作业流程图（job graph），选中你关注的算子，然后在右侧菜单中点击 Flame Graph（火焰图）选项卡：

![](https://nightlies.apache.org/flink/flink-docs-release-2.3//fig/flame_graph_operator.png)

> 任何测量过程本身都不可避免地会影响被测量的对象（参见双缝实验）。对 CPU 调用栈做采样也不例外。为避免对生产环境造成非预期的影响，火焰图目前是一项需要显式开启（opt-in）的功能。要启用它，需要在 Flink 配置文件中设置 rest.flamegraph.enabled: true。我们建议在开发环境和预生产环境中启用它，而在生产环境中则应把它当作实验特性来对待。

1. **X 轴不是时间轴**——横向是栈帧合并后的展示，宽度代表该函数（及其子调用）在采样中出现的 **比例**。不要从左往右"读时序"；
2. **Y 轴是调用深度**——下方是调用者（caller），上方是被调用者（callee），塔尖是线程当时正在执行的最深处函数；
3. **找"又宽又平的塔尖"**——宽说明占比高，平顶说明时间消耗在这个函数自身（而不是它的子调用）。又宽又深但塔尖分散的栈，通常是框架管道，不用管。

一句话口诀：**只看宽平顶，忽略窄尖塔**。偶尔一次的深栈（窄尖塔）是噪声，持续的宽平顶才是瓶颈。

## 2. On-CPU 与 Off-CPU：先分清"算得慢"还是"等得久"

除了 On-CPU 火焰图之外，还提供 Off-CPU 和 Mixed（混合）两种可视化视图，可以通过面板顶部的选择器在它们之间切换：

![](https://nightlies.apache.org/flink/flink-docs-release-2.3//fig/flame_graph_selector.png)

Off-CPU 火焰图用于呈现采样中捕获到的阻塞调用。两者的划分方式如下：
- On-CPU：Thread.State 处于 [RUNNABLE, NEW]（可运行、新建）
- Off-CPU：Thread.State 处于 [TIMED_WAITING, WAITING, BLOCKED]（限时等待、等待、阻塞）

![](https://nightlies.apache.org/flink/flink-docs-release-2.3//fig/flame_graph_off_cpu.png)

Mixed（混合）模式的火焰图则由处于所有可能状态的线程的调用栈构建而成。

![](https://nightlies.apache.org/flink/flink-docs-release-2.3//fig/flame_graph_mixed.png)

线程慢只有两种可能：CPU 真在烧（算得慢），或者线程被挂起（等得久）。两类火焰图分别回答这两个问题：

| 图类型 | 采样对象 | 回答的问题 | 典型热点 |
|--------|---------|-----------|---------|
| **On-CPU** | 正在占用 CPU 的线程栈 | 算力烧在哪了？ | 序列化、正则、JSON 解析、聚合计算、压缩 |
| **Off-CPU** | 被阻塞/等待的线程栈 | 时间等在哪了？ | 同步 JDBC/HTTP/Redis、锁竞争、磁盘状态访问、`sleep`/`park` |

**先做这个分流，再谈优化**：On-CPU 热点要优化算法和序列化；Off-CPU 热点要异步化（`AsyncDataStream`）、加缓存、调连接池——方向搞反，力气全白费。一个 busy ≈ 1000ms 的算子，完全可能 CPU 利用率只有 30%——那 70% 都在 Off-CPU 里等着。

## 3. Flink 1.13+ 内置火焰图：Web UI 里的官方支持

### 3.1 开启与配置（默认关闭，注意！）

1.13 起 Web UI 内置了任务线程火焰图（FLIP-137），但 **截至 1.15 它仍标记为 experimental，且默认关闭**，需要显式开启：

```
# flink-conf.yaml
rest.flamegraph.enabled: true
```

全部相关配置（1.13.6 源码核实的默认值）：

| 配置项 | 默认值 | 含义 |
|--------|-------|------|
| `rest.flamegraph.enabled` | **false** | 总开关，开启后 Web UI 的算子（Vertex）详情页出现 **Flame Graph** 页签 |
| `rest.flamegraph.num-samples` | 100 | 构建一张图采集的样本数 |
| `rest.flamegraph.delay-between-samples` | 50ms | 两次采样的间隔（100 × 50ms ≈ 5 秒采样窗口） |
| `rest.flamegraph.refresh-interval` | 60s | 统计结果过期时间，过期后重新采样 |
| `rest.flamegraph.cleanup-interval` | 10min | 长期无人访问的缓存清理周期 |
| `rest.flamegraph.stack-depth` | 100 | 参与构建的最大栈深度 |

### 3.2 采样与分类机制：它和 async-profiler 不是一回事

内置火焰图的实现路径是：JobManager 侧的采样跟踪器 **周期性通过 RPC 向 TaskManager 抓取任务线程的线程栈快照**（含线程状态），按"类名.方法名:行号"合并计数成树。REST 端点为：

```
GET /jobs/:jobid/vertices/:vertexid/flamegraph?type=FULL|ON_CPU|OFF_CPU
```

不传 `type` 时默认 `FULL`。**三种类型的划分依据是"采样瞬间的线程状态"**：

| type | 纳入的线程状态 | 语义 |
|------|---------------|------|
| `ON_CPU` | `RUNNABLE`、`NEW` | 采样那一刻线程处于可运行状态 |
| `OFF_CPU` | `WAITING`、`TIMED_WAITING`、`BLOCKED` | 采样那一刻线程在等待/阻塞 |
| `FULL` | 全部状态 | 混合视图，初筛用 |

这个实现方式带来三个**必须知道的局限**（都是源码级事实，不是猜测）：

**局限一：它的"On-CPU"不是真 CPU 时间。** 划分依据是 Java 线程状态，而 Java 里**阻塞在 socket 读上的线程状态也是 RUNNABLE**（JDK 的历史包袱）。所以同步 JDBC 查询、HTTP 调用等待网络响应时，会**混进内置 On-CPU 图**——看到 JDBC 驱动的宽条出现在 On-CPU 图里，别急着定性"计算重"，它大概率在等网络。真 CPU 时间剖析要靠 async-profiler 的 `cpu` 模式（基于 perf 事件），或者用内置 Off-CPU 图交叉验证（锁/等待类阻塞会落在那边）。

**局限二：Vertex 级聚合，不能按 Subtask 过滤。** 1.13.6 的 REST 端点只有 `type` 一个查询参数，构建火焰图时把该 Vertex **所有 Subtask 的采样合并进同一棵树**。后果：数据倾斜场景下，单个热点 Subtask 的信号会被其他健康 Subtask 稀释——比如 8 个 Subtask 里 1 个被热 key 打爆，它的热点栈在聚合图里宽度直接除以 8。倾斜排查要么用外部工具按线程过滤，要么临时把并行度缩到 1 复现。

**局限三：采样精度低，且看不到 GC/JIT 等 JVM 内部线程。** 100 个样本、50ms 间隔，只能筛出"占比 5% 以上"级别的粗热点；且采样对象只有任务线程，GC 线程、JIT 编译线程完全不在图里——**GC 问题请去查 GC 日志，内置火焰图帮不了你**。

### 3.3 定位

三个局限说清楚了内置火焰图的角色：**生产环境的第一道粗筛**——不用登机器、不用装工具、开销可控，适合值班时快速判断"热点大概在哪一类"。要精确到函数级、线程级、Subtask 级，就上外部工具。

## 4. 外部工具实战：async-profiler 与 Arthas

### 4.1 找到目标进程

火焰图看的是 TaskManager 进程（用户代码跑在 TM 里，别对着 JobManager 抓）：

```bash
jps -l | grep TaskManagerRunner
# 或
ps aux | grep TaskManagerRunner
```

一个 TM 上可能跑多个 slot、多个作业的 subtask，抓图后要靠**线程名过滤**——Flink 任务线程名形如 `算子名 (2/8)#0`（含 subtask 序号与并行度），Source 线程带 `Legacy Source Thread -` 前缀。

### 4.2 async-profiler：事实标准

```bash
# On-CPU：基于 perf 事件的真 CPU 时间剖析，60 秒，输出交互式 HTML
./profiler.sh -d 60 -e cpu -f /tmp/cpu-$(hostname).html <TM_PID>

# Off-CPU 的正确姿势：wall 模式（按墙上时钟采样所有状态，等待时间无处遁形）
./profiler.sh -d 60 -e wall -t -f /tmp/wall.html <TM_PID>

# 锁竞争专项
./profiler.sh -d 60 -e lock -f /tmp/lock.html <TM_PID>

# 内存分配热点（GC 压力的根源定位）
./profiler.sh -d 60 -e alloc -f /tmp/alloc.html <TM_PID>
```

`-t` 按线程拆分展示，配合线程名精确锁定某个 Subtask——这正是内置火焰图做不到的。

**容器/K8s 环境的权限坑**：`cpu` 模式依赖 perf 事件，宿主机 `kernel.perf_event_paranoid` 过高（>1）或容器未放开权限时采集不到，退化方案是改用 `-e itimer`（基于定时器的 CPU 采样，无需 perf 权限，精度略降但够用）：

```bash
./profiler.sh -d 60 -e itimer -f /tmp/cpu.html <TM_PID>
```

### 4.3 Arthas：交互式的便捷替代

Arthas 的 `profiler` 命令内嵌了 async-profiler，适合已部署 Arthas 的环境：

```bash
profiler start --event cpu        # 开始采集
profiler stop --format html       # 停止并生成 HTML 报告
profiler start --event wall       # wall 模式同理
```

### 4.4 生产采集纪律

- 采集时长 30~120 秒足够（样本量与置信度的平衡），别挂着不管采半小时；
- async-profiler 开销在 1% 量级，生产可用；但**采集动作本身要报备**，高水位运行的作业任何额外开销都可能成为压死骆驼的稻草；
- 采集前提是**负载持续稳定**：busy 稳定接近 1000 再抓，间歇性负载下样本被空闲期稀释，图会严重误导。

## 5. 解读方法论：三步法 + 高频热点模式库

### 5.1 三步解读法

拿到一张火焰图，按固定顺序看：

1. **看主干占比**：任务线程的主干是"取数据 → 用户函数 → 发数据"的循环。先确认宽度大头在主干的哪一段——用户函数段宽是业务逻辑问题，序列化/反序列化段宽是数据类型问题，主干之外（mailbox、checkpoint 同步阶段）宽是框架交互问题；
2. **找宽平顶**：在占比大的分支里自底向上找"又宽又平"的塔尖，那就是时间燃烧点；
3. **对照模式库定性**：把宽平顶的栈名和下面的高频模式对号入座，直接得出治理方向。

### 5.2 Flink 作业高频热点模式库（多年实战沉淀）

| 火焰图上看到的宽条 | 定性 | 治理动作 |
|------------------|------|---------|
| `com.esotericsoftware.kryo.*` | **Kryo 回退**：POJO 未被 Flink 原生序列化器识别，退化到 Kryo（慢一个数量级）。常见诱因：字段缺 getter/setter、无无参构造器、泛型擦除 | 补齐 POJO 规范；或注册自定义 `TypeSerializer`；用 `env.getConfig().disableGenericTypes()` 在测试环境强制暴露回退 |
| `RocksDBValueState.get/put`、`RocksDBMapState.*` | **状态访问热点**：细粒度高频访问磁盘状态后端 | 状态 TTL 瘦身；用 `MapState` 一次访问聚合多个字段，替代多次 `ValueState` 读写；调大 block cache；评估换 `ValueState<List>` 批量提交 |
| JDBC 驱动 / HTTP 客户端 / Redis 客户端栈（`socketRead0` 居顶） | **同步外部调用**：注意在内置 On-CPU 图里也会出现（RUNNABLE 陷阱），wall 模式确认 | 改 `AsyncDataStream` + 异步客户端；加本地缓存（Caffeine）；维表场景评估广播状态或预加载 |
| log4j/logback 的 appender 栈 | **热路径打日志**：map/process 里同步刷日志 | 删除或降级为采样打印（如 1/1000）；改异步 Appender |
| Jackson/Gson/fastjson 的 parse/serialize | **JSON 热点**：每条记录都在做全量 JSON 解析 | 只解析用到的字段（流式 parser）；上游改 Avro/Protobuf；缓存 ObjectMapper 实例 |
| `java.util.regex.Matcher` | **正则回溯**：灾难性回溯的正则能吃满 CPU | 重写正则消除嵌套量词；改手写字符扫描；对输入做前置长度/前缀过滤 |
| `InternalTimerServiceImpl` + 窗口 trigger 栈 | **定时器风暴**：大批窗口/timer 同时触发（追数场景常见） | 增量聚合替代全量缓存；打散窗口触发；细化窗口粒度 |
| `snapshotState`、`SubtaskCheckpointCoordinator` 同步段 | **Checkpoint 同步阶段重**：状态快照的同步部分占用了处理时间 | 减小状态、开启增量 checkpoint（RocksDB）、评估非对齐 checkpoint（1.14+ GA） |
| GC 线程栈（仅外部工具可见） | **GC 压力** | 别在火焰图里深挖，转 GC 日志分析；`alloc` 模式定位分配热点，常见元凶是临时对象风暴（每条记录 new 一堆） |

## 6. 端到端实战：一次"假 On-CPU"排查

**背景**：订单宽表作业，链路为 Kafka Source → `keyBy(userId)` → 维表关联（同步 JDBC 查用户画像）→ 1 分钟窗口聚合 → Kafka Sink。上线两周后延迟持续上涨，反压排查（按《反压排查权威指南》流程）确认：维表关联算子 Busy ≈ 950ms、其上游全线 BackPressured——嫌疑犯坐实，进入火焰图下钻。

**第一步，内置火焰图粗筛**。开启 `rest.flamegraph.enabled` 后打开该 Vertex 的 Flame Graph 页签，On-CPU 视图里一条宽栈直冲塔尖：

```
com.mysql.cj.jdbc.ClientPreparedStatement.executeQuery
  → com.mysql.cj.protocol.a.NativeProtocol.readMessage
    → java.net.SocketInputStream.socketRead0   ← 宽平顶
```

**第二步，识破 RUNNABLE 陷阱**。`socketRead0` 是网络等待——这是 3.2 节局限一的现场版：它出现在"On-CPU"图里，但烧的不是 CPU，是**等待**。交叉验证：TM 所在容器 CPU 使用率只有 25%，而 busy ≈ 950ms——"忙"但不耗 CPU，铁证是 Off-CPU 型瓶颈。

**第三步，外部工具精确定位**。async-profiler wall 模式按线程抓取：

```bash
./profiler.sh -d 60 -e wall -t -f /tmp/wall.html <TM_PID>
```

wall 图显示任务线程 78% 的墙上时间落在 JDBC 同步查询栈上；进一步发现画像表单次查询 P99 达 40ms，而窗口聚合本身只占 6%。

**第四步，对症治理**。三招齐下：

```java
// 1. 同步查库改为异步 IO
AsyncDataStream.unorderedWait(
    orderStream,
    new AsyncUserProfileEnricher(),   // 内部用异步 MySQL 客户端 + 连接池
    3, TimeUnit.SECONDS,
    100);                             // 并发在途请求上限

// 2. 热点用户画像加本地缓存（Caffeine，5 分钟过期）
// 3. 画像表按 userId 分片预加载高频段到广播状态（评估后未采用，维护成本高）
```

**第五步，复测闭环**。上线后同口径复测：维表关联算子 Busy 从 950ms 降到 210ms，上游 BackPressured 归零，端到端延迟回落，容器 CPU 使用率升到 60%（等待换成了真干活）。再抓一张 On-CPU 火焰图确认新热点：宽度大头变成了窗口聚合的序列化段——下一个优化候选（POJO 规范化，消除 Kryo 回退），但已不构成交付风险，转入日常优化清单。

这个案例浓缩了火焰图排查的完整心法：**内置图粗筛 → 用"busy 高但 CPU 低"识破等待型瓶颈 → wall 模式定量 → 异步化治理 → 复测翻转角色**。

## 7. 误区与经验复盘

集中复盘本文踩过和见过的坑：

1. **把 X 轴当时间轴**。火焰图横向是占比不是时序，"左边先执行"是误读；想看时序用 trace 工具，不是火焰图。
2. **在内置 On-CPU 图里看到 socketRead 就定性"计算重"**。Java 的 RUNNABLE 包含网络等待，内置火焰图按线程状态分类，同步 IO 会混进 On-CPU——必须用"busy 高 + 容器 CPU 低"的组合识破，或换 async-profiler 的真 CPU 模式。
3. **用内置火焰图排查倾斜**。它是 Vertex 级聚合（1.13.6 无 Subtask 过滤参数），单点热点被健康 Subtask 稀释；倾斜场景用外部工具 `-t` 按线程过滤。
4. **拿火焰图查 GC**。内置采样只覆盖任务线程，GC 线程根本不在图里；GC 问题看 GC 日志，分配热点用 async-profiler 的 `alloc` 模式。
5. **负载不稳时抓图**。采样剖析的前提是热点持续存在；间歇性负载下抓出来的图是噪声的平均值。抓图前先确认 busy 稳定高位。
6. **容器里 cpu 模式采不到数据**。perf 权限未放开（`perf_event_paranoid`），退化用 `-e itimer`，别反复折腾宿主机内核参数。
7. **对着 JobManager 进程抓图**。用户代码在 TaskManager 里跑，JM 上抓到的全是调度线程。
8. **一个 TM 多作业时看混线程**。按线程名 `算子名 (n/m)#0` 过滤，或临时独占部署复现。
9. **把 Off-CPU 图里的所有等待都当问题**。等下游 credit、等 mailbox 邮件是流控的正常呼吸；只有**本可并行却串行等待**的部分（同步 IO、锁）才是治理对象。
10. **优化后不复测**。治理是否生效的唯一标准是复测：角色翻转（busy 降、上游 backPressured 消退）+ 新火焰图确认旧热点消失。优化不看图，等于没优化。

## 8. 总结

| 主题 | 结论 |
|------|------|
| 定位 | 反压指南定位到"哪个算子"，火焰图下钻到"哪行代码"；只在嫌疑犯 Busy 打满坐实后启用 |
| 读图口诀 | 只看宽平顶，忽略窄尖塔；X 轴是占比不是时间 |
| 先分流再优化 | On-CPU 热 ⇒ 优化计算/序列化；Off-CPU 热 ⇒ 异步化/缓存/连接池 |
| 内置火焰图 | 1.13+ 提供（FLIP-137），**默认关闭**（`rest.flamegraph.enabled=false`，截至 1.15 仍是 experimental）；type=FULL/ON_CPU/OFF_CPU，按线程状态分类；Vertex 级聚合、精度有限、看不到 GC——定位是第一道粗筛 |
| RUNNABLE 陷阱 | 内置 On-CPU 图会混入同步网络 IO（socketRead 也是 RUNNABLE）；用"busy 高 + CPU 低"识破等待型瓶颈 |
| 外部工具 | async-profiler（cpu/wall/lock/alloc 四模式 + `-t` 按线程）是精查标准；容器无 perf 权限退化 itimer；Arthas profiler 命令是便捷替代 |
| 高频模式 | Kryo 回退、RocksDB 细粒度访问、同步 IO、热路径日志、JSON 全量解析、正则回溯、定时器风暴、checkpoint 同步段 |
| 闭环纪律 | 负载稳定再抓图 → 粗筛 → 分流 → 定量 → 治理 → 复测角色翻转 |

一句话收束：**火焰图不是"性能问题的万能入口"，而是瓶颈定位链条的最后一跳**——三分法把嫌疑犯钉死在某个算子之后，先用内置图粗筛方向，识破 RUNNABLE 陷阱分清"算得慢"还是"等得久"，再用 async-profiler 精确定位到函数与线程，治理后复测翻转角色，才算真正闭环。
