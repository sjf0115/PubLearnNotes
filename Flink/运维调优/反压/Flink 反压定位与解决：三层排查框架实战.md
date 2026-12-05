反压（Back Pressure）是 Flink 流作业中出现频率最高的性能问题，也是最容易被误判为故障的问题。反压本身并不是错误，而是 Flink 的自我保护机制——当某个算子的处理速度跟不上上游数据的生产速度时，Flink 通过基于信用的缓冲区机制（Credit-based）自动减缓上游的发送速率，防止数据堆积导致内存溢出。但反压一旦持续，会导致 Checkpoint 超时、端到端延迟飙升，最终影响业务的服务等级协议。

排查反压的核心思路可以概括为三步：定位瓶颈算子、分析瓶颈原因、选择解决方案。本文将这个过程拆解为三层递进式的排查框架：Web UI 快速定位、Metrics 深度分析、火焰图根因诊断。

## 1. 第一层：Web UI 快速定位

Flink Web UI 提供了最直接的反压视图，是排查工作的起点。在 Job 页面的 Back Pressure 选项卡中，可以看到每个 SubTask 的反压状态和详细指标。

### 1.1 理解三个核心指标

Flink 用三个指标来评估每个 SubTask 的负载状态，这三个指标在任何时间点的和都约为 1000 毫秒：backPressuredTimeMsPerSecond 表示被反压的时间，即该 SubTask 因为下游消费太慢而被迫等待的时间；idleTimeMsPerSecond 表示空闲等待时间，通常是等待输入数据的时间；busyTimeMsPerSecond 表示实际工作时间，即 SubTask 在做有用功的时间。这些指标每两秒更新一次，反映的是最近两秒内的平均值。

状态判定标准分为三级：OK 表示反压比例不超过百分之十，属于正常状态；LOW 表示反压比例在百分之十到五十之间，需要关注但不紧急；HIGH 表示反压比例超过百分之五十，需要立即排查处理。

### 1.2 理解反压传播方向

反压的传播方向与数据流方向完全相反。以一个简单的 Source → Sink 作业为例，如果 Source 算子显示 HIGH 状态，说明不是 Source 生产太快，而是 Sink 消费太慢，压力沿着数据流的反方向传播到了 Source。因此排查时的关键原则是：找到第一个变为 HIGH 状态的算子(下游往上游传导)——它才是真正的瓶颈所在。如果所有算子都处于 HIGH 状态，瓶颈通常在 Sink 端，比如写入 Kafka 或 HDFS 的速度太慢。

### 1.3 Web UI 的局限性

Web UI 的反压检测依赖于采样机制，默认采集一百个样本，存在两个重要局限。首先是延迟较高，状态每两秒更新一次，对于突发性反压可能无法及时捕捉。其次是粒度较粗，只显示 SubTask 级别的聚合状态，无法区分问题是数据倾斜还是算子本身处理慢。当 Web UI 无法给出明确结论时，需要进入第二层使用 Metrics 进行深度分析。

> Back Pressure 选项卡，它只显示反压状态，不显示数据量分布，所以单看这一页，确实分不清是倾斜还是算子慢。

## 2. 第二层：Metrics 深度分析

Flink 内置了丰富的 Metrics 体系，结合 Prometheus 和 Grafana 可以构建精确的监控面板，定位反压的根本原因。

### 2.1 必看的关键指标

以下指标是排查反压时需要重点关注的：numRecordsInPerSecond 和 numRecordsOutPerSecond 分别表示每个 SubTask 的每秒输入和输出记录数。如果同一算子不同 SubTask 的输入速率差异超过五倍，说明存在数据倾斜。numBytesInLocal 和 numBytesOutLocal 表示本地 Shuffle 的数据量，反映算子间的数据传输压力。lastCheckpointSize 表示上一次 Checkpoint 的状态大小，如果该值持续增长，可能触发 RocksDB Compaction 导致写入延迟增大。lastCheckpointDuration 表示 Checkpoint 耗时，反压会导致 Checkpoint 长时间无法完成。

### 2.2 四象限法定位瓶颈类型

根据 CPU 使用率和内存使用率的组合，可以将反压瓶颈分为四类。
- 高 CPU 加高内存：算子计算密集且内存压力大，可能是序列化或反序列化开销过大，也可能是正则匹配或复杂计算逻辑导致。排查方式是采集火焰图分析热点函数。
- 高 CPU 加低内存：通常是算子逻辑本身耗时过长，比如复杂事件处理（CEP）中的模式匹配、大量状态查询中的键值查找等。解决方案是优化算子逻辑或增加并行度。
- 低 CPU 加高内存：状态后端压力大，常见于 RocksDB 的 Compaction 不及时导致写入缓冲区堆积。可以调整 state.backend.rocksdb.compaction.style 配置，或增大 TaskManager 的内存。
- 低 CPU 加低内存：大概率是外部依赖响应慢，比如写入 Kafka 时 broker 响应延迟、查询外部数据库时网络超时、写入 HDFS 时 NameNode 响应慢等。排查重点应转向外部系统。

### 2.3 数据倾斜导致的反压

数据倾斜是反压的高频根因之一。在 KeyBy 操作之后的算子中，如果某些 Key 的数据量远超其他 Key，会导致处理这些热点 Key 的 SubTask 成为瓶颈。

定位方法是对比同一算子各 SubTask 的 numRecordsInPerSecond 指标，如果最大值与中位数之比超过五倍，基本可以确认存在数据倾斜。常见解决方案包括：对 Group By 场景使用两阶段聚合（先加随机前缀做局部预聚合，再做全局聚合）；对 Join 场景使用热点 Key 打散（对倾斜 Key 添加随机盐值，分摊到多个 SubTask 处理）；以及适当增加算子并行度来缓解轻微倾斜。

## 3. 第三层：火焰图根因诊断

当 Metrics 指向算子本身存在性能问题时，需要使用火焰图来定位代码级别的瓶颈。

### 3.1 采集火焰图的方法

Flink 支持通过 JVM 的 async-profiler 工具采集 CPU 火焰图。采集命令为 `./profiler.sh -d 30 -f flamegraph.html <tm_pid>`，表示对指定 TaskManager 进程采集 30 秒的 CPU profile。也可以在 flink-conf.yaml 中通过 env.java.opts 配置 JVM 参数，启用异步采样支持。

### 3.2 看懂火焰图的要点

火焰图中，横轴表示采样中各函数出现的频率，宽度越大的函数说明占用 CPU 时间越多。排查反压时重点关注以下几类函数：

OperatorChain 相关函数占比高，说明算子链的调度开销较大，可以尝试使用 disableChaining() 禁用算子链来减少调度开销。序列化和反序列化函数（如 TypeSerializer.serialize）占比高，说明数据格式的编解码开销大，考虑使用 Protobuf 等更高效的序列化框架替代 Kryo。正则表达式匹配函数（java.util.regex）占比高，说明用户代码中的正则逻辑在高吞吐下成为瓶颈，需要优化正则表达式或改用字符串操作替代。状态后端操作函数（如 RocksDB.write、RocksDB.get）占比高，说明状态访问过于频繁，需要优化状态 TTL 或减小状态大小。

### 3.3 非对齐 Checkpoint 的配置与权衡

当反压导致 Checkpoint 长时间无法完成时，可以启用非对齐 Checkpoint（Unaligned Checkpoint）来缓解 Checkpoint 超时的问题。配置方法是在 flink-conf.yaml 中设置 `execution.checkpointing.unaligned: true`，并设置 `execution.checkpointing.aligned-checkpoint-timeout: 30s`。

非对齐 Checkpoint 的工作原理是：当 Checkpoint 触发时，不需要等待所有缓冲区中的数据排空，而是直接快照当前缓冲区中的数据内容。这使得 Checkpoint 的完成时间不再受反压影响。但需要权衡的是：非对齐 Checkpoint 会显著增大 Checkpoint 的数据量，因为需要保存缓冲区中的所有数据，而不仅仅是状态后端的快照。该特性从 Flink 1.11 版本引入，到 1.13 版本趋于稳定。

需要强调的是，非对齐 Checkpoint 并不能解决反压本身，它只是保证了在反压期间 Checkpoint 仍能正常完成，避免作业因 Checkpoint 连续超时而被取消。反压的根因仍然需要通过上述三层框架来定位和解决。

## 4. 常见解决方案汇总

根据瓶颈类型选择对应的解决手段：资源不足时增大 TaskManager 的内存或 CPU 配置，或增加算子并行度。外部依赖响应慢时，写 Kafka 增大 batch.size 和 linger.ms 参数，写 HDFS 增大 Block 大小，查询数据库时使用异步 IO。数据倾斜时使用两阶段聚合或热点 Key 打散。算子逻辑慢时优化用户函数实现、减少不必要的序列化操作、使用基本数据类型替代包装类型。状态过大时设置 State TTL 自动清理过期状态、切换到 RocksDB StateBackend。Checkpoint 慢时启用非对齐 Checkpoint、增大 Checkpoint 超时时间、调整 RocksDB 写入参数。
