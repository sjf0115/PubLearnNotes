做过流式作业运维的人都知道，最难的不是把作业跑起来，而是**在升级作业的同时，数据一条不丢、一条不重**。日常运行中，Exactly-Once 靠 Checkpoint 机制自动保障；但一旦遇到版本升级、逻辑重大调整，状态兼容性、事务连续性、Sink 幂等性这三个平时被框架"藏"得很好问题，会同时暴露出来。处理不好，轻则数据重复，重则静默丢数——而且往往是几周后才在下游报表里被发现。

本文结合多年生产经验，系统梳理作业升级场景下保障 Exactly-Once 语义的方法论：先建立分析框架，再按五类典型场景逐一拆解，最后给出可直接落地的升级 Checklist 和踩坑复盘。文中版本以生产上广泛使用的 **Flink 1.13.x** 为基准，涉及新版本差异会单独标注。

---

## 1. 先建立坐标系：端到端 Exactly-Once 的三根支柱

讨论"升级时如何保证 Exactly-Once"之前，必须先明确：流式作业的 Exactly-Once 从来不是 Checkpoint 一个机制的事，而是三根支柱共同支撑的结果：

```
支柱一：Source 可重放
  Kafka offset 存入 Checkpoint/Savepoint，恢复时可回到精确位置重放
      │
支柱二：内部状态一致
  Checkpoint/Savepoint 保证算子状态与消费位点原子快照
      │
支柱三：Sink 端到端语义
  事务型 Sink（Kafka 2PC）或 幂等型 Sink（主键覆盖/upsert）
      ▼
三者同时成立 = 端到端 Exactly-Once；任何一根断裂 = 整体降级
```

**升级动作对三根支柱的破坏方式各不相同**，这正是场景分析的出发点：

| 支柱 | 升级带来的威胁 |
|------|---------------|
| Source 可重放 | 位点本身不丢（在 Savepoint 里），但**重放窗口拉长**：升级期间积压的数据要不要重算？重算会不会击穿 Sink 幂等？ |
| 内部状态一致 | **状态不兼容**：算子 UID 变化、State Schema 变化、逻辑语义变化，Savepoint 恢复失败或恢复出"错误但能跑"的状态 |
| Sink 端到端 | **事务悬挂**：老作业停止时未提交/未中止的 Kafka 事务；新作业启动后事务恢复失败；非事务 Sink 的重放重复写入 |

升级方案的设计，本质上就是逐根检查这三根支柱会不会断、断了怎么接。

---

## 2. 场景一：兼容性升级——逻辑微调，状态可复用

最常见的升级：修 Bug、调参数、加旁路输出，**算子拓扑和状态语义基本不变**。标准动作是 `stop-with-savepoint` + 从 Savepoint 恢复，但魔鬼在细节里。

### 2.1 标准流程

```
① 老作业: flink stop --savepointPath hdfs:///flink/savepoints $jobId
      → 触发同步 Savepoint，屏障 对齐后所有算子状态落盘
      → 作业进入 FINISHED，Kafka offset 一并存入 Savepoint
② 部署新版本 jar / SQL
③ 新作业: flink run -s hdfs:///flink/savepoints/savepoint-xxx ...
      → 从 Savepoint 恢复状态与位点
      → 首个 Checkpoint 成功后，升级闭环完成
④ 观察 1~2 个 Checkpoint 周期 + 下游数据比对，确认无异常
```

这个流程能成立的前提有三个，每一个都对应大量生产事故：

### 2.2 前提一：所有有状态算子显式声明 UID

Flink 根据算子 UID 的 hash 生成状态分配的 key。**没有显式 `uid()` 的算子，其自动生成的 ID 依赖拓扑结构和算子链**——升级时哪怕只是调整了并行度设置顺序、加了一个 map 算子，自动 ID 就会变化，恢复时轻则报 `Cannot map checkpoint state for operator xxx`，重则（配合了 `--allowNonRestoredState`）状态被**静默丢弃**，作业"正常"跑起来但结果错了。

```java
// 正确姿势：每个有状态算子都有稳定、可读、永不复用的 UID
stream.keyBy(...).process(new MyFunc()).uid("order-agg-v1").name("order-agg");
```

UID 规范建议：`业务域-算子语义-版本`，一经上线永不修改；逻辑大改需要废弃旧状态时，用新 UID + `--allowNonRestoredState` 主动放弃旧状态，而不是复用旧 UID 塞入不同语义。

### 2.3 前提二：State Schema 演进在允许范围内

POJO 状态（1.13 的 PojoSerializer）支持的演进操作：

| 操作 | 是否支持 |
|------|---------|
| 新增字段（有默认值） | 支持 |
| 删除字段 | 支持 |
| 修改字段类型 | **不支持** |
| 字段重命名 | **不支持**（等同于删+增，历史值丢失） |
| POJO → Row/Tuple 等换序列化器 | **不支持**（需 State Processor API 迁移） |

生产建议：状态类**首选 Avro/Protobuf**定义，它们的 Schema Evolution 能力（默认值、字段增删、别名）远强于 POJO；如果已用 POJO，升级前用 Schema 兼容性检查工具（如 `savepoint` 的 `_metadata` 解析）预检，不要靠线上试错。

### 2.4 前提三：慎用 `--drain`

`stop-with-savepoint --drain` 会在停止前把 Watermark 推进到 `MAX_WATERMARK`、flush 所有窗口。这意味着：

- 所有未到期的事件时间窗口**提前触发输出**；
- 这批提前输出的数据水位语义已经"透支"，新作业从该 Savepoint 恢复后，窗口状态是空的，但下游已经收到过一次结果。

**drain 只用于作业彻底下线（不再恢复）**。升级场景一律用不带 drain 的 `stop-with-savepoint`，保持水位和窗口状态原样冻结。

---

## 3. 场景二：逻辑重大调整——状态语义不再兼容

这是题目里"修改逻辑有重大调整"的情形：聚合口径变了（sum 改 count）、keyBy 维度变了、状态结构大改。此时即使 Savepoint 物理上能恢复，**旧状态对新逻辑也是错误输入**——比如新逻辑按"用户+天"聚合，旧状态里存的是"用户+小时"的中间值，恢复后直接算出错的数据。

先做一个关键判断：

```
新旧逻辑的中间状态语义是否兼容？
    │
    ├─ 兼容（只是修 Bug、调阈值） → 走场景一
    │
    └─ 不兼容 → 三条路径选一：
         A. 重放重算（推荐，最常用）
         B. State Processor API 状态迁移（重量级）
         C. 双轨并行灰度切换（最稳，成本最高）
```

### 3.1 路径 A：重放重算——用可重放 Source 换状态兼容

核心思想：**放弃旧状态，让新逻辑从 Kafka 历史位点重新算一遍**。Source 可重放是第一根支柱，用好了它，状态不兼容问题就转化为 Sink 幂等问题：

```
① 老作业正常运行，不停止（或停止但不依赖其状态）
② 确定重算起点 offset：
     - 新逻辑只影响最近 N 天 → 从 N 天前位点起
     - 全量口径变更 → 从 topic 最早可用位点起（注意 retention）
③ 新作业以「指定 offset + 全新状态」启动（不带 -s 参数）
④ 重算期间 Sink 必须满足其一：
     - 事务型：Kafka EOS，下游 read_committed，重算数据以事务原子可见
     - 幂等型：主键覆盖（upsert），重算结果天然修正旧值
⑤ 重算追平后，新老输出切换（见 3.3）
```

**这条路径成立的前提是 Sink 幂等或事务化**。如果 Sink 是"追加写、无主键"的目标（如普通日志表、append-only topic），重放必然产生重复——这时要么给目标加幂等键改造，要么走路径 C 影子表方案。

一个容易忽略的细节：重算起点之前、但**事件时间落在重算窗口内**的迟到数据怎么办？重放是从 offset 维度重来的，只要 offset 覆盖完整，迟到数据自然包含在内——这正是"用重放替代状态迁移"在正确性上的优势：**offset 是数据完备性的锚点，状态只是加速器**。

### 3.2 路径 B：State Processor API——离线改写 Savepoint

Flink 提供 State Processor API，可以把 Savepoint 当作数据集读取、转换、重新写出（1.13 使用 `org.apache.flink.state.api` 包，基于 DataSet API）：

```java
// 示意：读旧 Savepoint 的状态 → 转换 → 写新 Savepoint
ExecutionEnvironment env = ExecutionEnvironment.getExecutionEnvironment();
ExistingSavepoint old = Savepoint.load(env, "hdfs:///.../old-sp", new HashMapStateBackend());
DataSet<OrderAgg> converted = old.readKeyedState("order-agg-v1", new AggReader());
Savepoint.create(new HashMapStateBackend(), 128)
    .withOperator("order-agg-v2",
        OperatorTransformation.bootstrapWith(converted)
            .keyBy(agg -> agg.userId)
            .transform(new AggBootstrapper()))
    .write("hdfs:///.../new-sp");
```

适用场景：状态体量太大、重放成本不可接受（如保留期外的历史数据）、或需要"修复"而非"重算"状态。

生产中的坦率建议：**这条路径工程成本很高**——你要写一个一次性的批作业去理解新旧两套状态结构，测试成本高、出错后难以回滚。除非重放确实不可行，否则优先路径 A。我们团队多年只在大状态 + 短保留期的少数场景真正用过它。

### 3.3 路径 C：双轨并行——灰度切换的标准姿势

逻辑重大调整时最稳的生产方案，本质是把"升级"变成"数据对比实验"：

```
                 ┌──→ 老作业（v1 逻辑）──→ 生产 topic/表 ──→ 下游正常使用
Kafka 源 topic ──┤
                 └──→ 新作业（v2 逻辑）──→ 影子 topic/表 ──→ 仅用于比对

阶段一：双跑
  新老作业消费同一 topic（不同 consumer group / 不同位点起点）
  新作业输出写影子目标，不影响生产

阶段二：比对
  - 总量比对：条数、关键指标 sum/count 按小时分区对比
  - 抽样比对：按主键抽样逐字段 diff
  - 差异归因：确认每个差异都是「预期内的口径变化」

阶段三：切换（关键步骤）
  ① 记录切换锚点：老作业停止时刻的 offset / 事件时间水位
  ② 下游读切换：从影子表切到生产表（或新作业 Sink 改写到生产目标）
  ③ 重叠窗口去重：切换前后必然有一段双写重叠期，
     依靠幂等键（主键 + 版本号/事件时间）让重复写无害化

阶段四：回滚预案保持热备
  老作业 Savepoint 保留，切换后 N 天内可随时回退
```

切换时刻的 Exactly-Once 靠的不是"无缝衔接"，而是**重叠 + 幂等**：宁可让新老输出在切换窗口内重复写同一批主键，也不要留下空洞。重复可以被幂等键消解，空洞只能靠重放填补——而重放窗口一旦错过（超出 Kafka retention），就永久丢失了。

---

## 4. 场景三：Kafka 事务型 Sink——升级时的事务连续性

如果 Sink 是 Kafka 且开启了 EOS（`FlinkKafkaProducer.Semantic.EXACTLY_ONCE`，1.14+ 为 `KafkaSink` + `DeliveryGuarantee.EXACTLY_ONCE`），升级时要额外处理**事务生命周期**问题。先回顾机制：

```
Kafka EOS = 两阶段提交（2PC）嵌进 Checkpoint 节奏：

  Checkpoint N 开始   → producer.beginTransaction()，数据写入事务（pre-commit）
  Checkpoint N 完成   → producer.commitTransaction()，数据对 read_committed 消费者可见
  故障/升级恢复       → 从 Savepoint 找回「悬挂事务」的事务 ID → 恢复 producer → 提交悬挂事务
```

### 4.1 升级时的三个事务陷阱

**陷阱一：悬挂事务超时被 Broker 中止。** 老作业 `stop-with-savepoint` 停止时，最后一个未 commit 的事务会悬挂在 Broker 上，等待新作业恢复后提交。Broker 会在 `transaction.timeout.ms` 后主动 abort 它。**新作业必须在超时窗口内完成恢复**，否则这批数据对 `read_committed` 消费者永久不可见——静默丢数。

参数关系必须满足：

```
checkpoint 间隔 + 预期停机时长 + 恢复启动耗时  <  transaction.timeout.ms  ≤  broker 的 transaction.max.timeout.ms

生产典型配置：
  checkpoint 间隔:            1~3 min
  transaction.timeout.ms:    15 min（不超过 broker 上限，broker 默认即 15 min）
  → 留给升级恢复的时间窗口约 12 min，一般够用，但大状态作业要实测恢复耗时
```

注意 FlinkKafkaProducer 客户端默认 `transaction.timeout.ms = 1h`，**大于** Broker 默认上限 15min——不显式配置会在 producer 初始化时直接报错，这是升级新作业"起不来"的高频原因之一。

**陷阱二：下游消费端隔离级别不对。** 端到端语义要求下游用 `isolation.level=read_committed`。如果下游是 `read_uncommitted`（默认值），事务中的"脏数据"会提前可见，升级期间 abort 的事务数据甚至会先出现再消失——下游看到"数据回退"，本质是隔离级别没配对。

**陷阱三：恢复时事务上下文丢失。** 从 Savepoint 恢复时，Flink 1.13 的 FlinkKafkaProducer 会把恢复出的悬挂事务 hang 到新 producer 上并在首次 checkpoint 时提交。但要警惕两种破功情形：

- 升级时**没有从 Savepoint 恢复**而是全新启动（路径 A 重放）——悬挂事务没人提交，只能等 Broker 超时 abort。此时必须确认：abort 的那段数据会被重放覆盖，下游 `read_committed` 视角无损；
- **更换了 transactional.id 前缀**——事务 ID 由 `transactional.id.prefix` + subtask 序号构成，新作业如果改了 prefix，就无法认领旧悬挂事务。升级时 prefix 必须保持不变。

### 4.2 版本差异速记

| 版本 | Kafka Sink 形态 | 升级相关差异 |
|------|----------------|-------------|
| ≤1.13 | `FlinkKafkaProducer`（Semantic.EXACTLY_ONCE） | 悬挂事务恢复依赖 savepoint 中的事务上下文；timeout 默认 1h 需显式调低 |
| 1.14+ | `KafkaSink` + Committer 模型 | 事务提交信息作为独立状态进 checkpoint，恢复语义更清晰，支持跨作业提交恢复的改进 |
| 1.15+ | 同上 | 事务 ID 池化优化，减少悬挂事务数量 |

跨大版本升级（如 1.13 → 1.15）时，Savepoint 兼容性要单独验证，Kafka Sink 的状态结构在两个体系间**不保证互通**，必要时按场景二的路径 A 重放。

---

## 5. 场景四：非事务型 Sink——幂等设计兜底

大量真实 Sink 并不支持事务：MySQL、ClickHouse、Redis、ES、HBase。它们的 Exactly-Once 全部依赖**幂等写**，升级/重放场景下幂等设计是否扎实直接决定数据质量。

### 5.1 幂等键的选择层次

```
第一层：业务天然主键
  订单号、用户ID+日期、设备ID+事件时间
  → upsert / INSERT ON DUPLICATE KEY UPDATE / ReplacingMergeTree

第二层：主键 + 版本判据
  当同一主键会被多次「合法更新」时，需要版本列防止旧值覆盖新值：
  ClickHouse: ReplacingMergeTree(update_time) + FINAL/argMax 查询
  MySQL:      UPDATE ... WHERE version < ? 或 INSERT ... ON DUPLICATE
              KEY UPDATE col = IF(VALUES(version) > version, ..., col)

第三层：全局去重表（最后手段）
  无主键的 append 场景，用「作业ID + 事件指纹」写去重表，
  重放前先查后写。成本高，仅在无法改造目标表时使用。
```

### 5.2 各 Sink 的升级实践要点

| Sink | 幂等手段 | 升级/重放注意事项 |
|------|---------|------------------|
| MySQL/HBase | 主键 upsert | 重放时注意自增列/触发器等副作用不幂等 |
| ClickHouse | ReplacingMergeTree(version) | 去重是**后台异步**的，比对阶段要加 FINAL 或 argMax；批量写入部分失败时按 block 重放 |
| Redis | key 覆盖 + TTL | 无版本判据时旧值可能覆盖新值，重放乱序要小心 |
| ES | doc _id upsert | 同主键多次写以最后为准，重放顺序建议按事件时间 |
| upsert-kafka | 按 key 的 compaction | 天然幂等，是"中间层去重"的常用选择：先写 upsert topic，再由下游物化 |

一个反复验证过的架构经验：**当 Sink 幂等能力弱时，在链路中间加一层 upsert-kafka 或带主键的存储做"去重锚点"**，把"至少一次 + 幂等"组合成事实上的 Exactly-Once，比给每个末端 Sink 都做事务改造划算得多。

---

## 6. 场景五：回滚——升级方案的一半是撤退方案

Exactly-Once 的保障必须覆盖"升级失败"这条分支。回滚设计三要素：

**① Savepoint 链管理。** 升级前老作业的 Savepoint 是回滚的唯一锚点，必须独立归档（不依赖作业的 savepoint 目录自动清理策略）；新作业运行期间产生的 Savepoint 也要保留最近 N 个——回滚不一定回到升级前，也可能是"新版作业回退到自己两小时前的状态"。

**② 回滚的数据语义。** 从老 Savepoint 重启老版本作业，意味着老作业会从升级时刻的 offset 重放。这段数据新作业可能已经写过一遍——**Sink 幂等性在这里第三次发挥作用**（前两次：升级恢复、重放重算）。如果 Sink 不幂等，回滚必然产生重复数据，回滚预案等于没有。

**③ 双轨期的回滚最简单。** 场景二路径 C 的双轨方案，回滚 = 下游把读切回老目标，新作业影子数据直接丢弃，零数据风险。这是双轨成本换来的最大收益：**任何时刻都有热备退路**。

---

## 7. 生产升级 Checklist

把上述场景收敛为一张可执行的检查单，升级前逐项打钩：

```
【升级前】
□ 所有有状态算子已声明稳定 uid()，新版本未改动 UID
□ State Schema 变更在演进允许范围内（或已确定走重放/迁移路径）
□ 序列化器类型确认（POJO 演进规则 / Avro 兼容性预检）
□ 停止方式确认：升级用 stop-with-savepoint，不带 --drain
□ Savepoint 路径独立归档，清理策略不会误删
□ Kafka EOS 作业：transaction.timeout.ms ≤ broker 上限，
  且 > checkpoint 间隔 + 预期停机 + 恢复耗时；transactional.id.prefix 不变
□ 下游消费端 isolation.level=read_committed 确认
□ Sink 幂等键确认（主键/版本列），重放不产生脏覆盖
□ maxConcurrentCheckpoints=1，checkpoint 失败告警正常
□ 回滚预案就绪：老 jar + 老 Savepoint + 回滚操作步骤演练过

【升级中】
□ 新作业从 Savepoint 恢复，无 "Cannot map state" 告警
□ 首个 Checkpoint 成功（EOS 场景意味着悬挂事务已提交）
□ Kafka 无长时间 hanging 事务（kafka-transactions 工具巡检）

【升级后】
□ 下游总量比对：条数/关键指标 vs 升级前基线
□ 抽样主键 diff，差异均可归因
□ 观察 24h（覆盖一个完整业务周期）后再清理老资源
```

---

## 8. 踩坑复盘

多年升级实战中踩过的坑，集中在这里：

1. **没写 uid() 就升级**：加了一个 map 算子导致下游所有自动 UID 位移，恢复报状态映射失败；更可怕的是配合 `--allowNonRestoredState` 后状态被静默丢弃，作业"正常"跑了两周才从指标异常发现。教训：UID 是上线准入项，代码评审强制检查；
2. **升级时误用 --drain**：窗口被提前 flush，新作业恢复后那批窗口数据"消失"，下游日报少了两个小时。教训：drain 只用于作业下线，写进操作手册的禁用项；
3. **transaction.timeout.ms 默认 1h 撞上 broker 上限 15min**：新作业 producer 初始化直接报错起不来，升级窗口被迫延长。教训：EOS 作业的 Kafka 事务参数纳入配置基线统一管理；
4. **停机时间超过事务超时，悬挂事务被 abort**：恢复后作业一切正常，但下游 read_committed 消费者少了停机前最后一个 checkpoint 周期的数据——静默丢数。教训：大状态作业升级前先实测恢复耗时，倒推 timeout 配置；
5. **改了 transactional.id.prefix**：新作业无法认领旧悬挂事务，旧事务只能超时 abort，同时新事务从头开始，衔接处出现数据空洞。教训：prefix 与 uid 同级管理，永不变；
6. **POJO 状态字段改类型**（Long → String）：Savepoint 恢复直接失败，被迫走重放。教训：状态类字段类型视为"只增不改"的契约，要改就走新 UID + 重放；
7. **下游 read_uncommitted 看脏数据**：升级期间下游反馈"数据先出现又消失"，排查半天是消费端隔离级别问题，不是 Flink 的锅。教训：端到端语义是链路契约，上下游一起配；
8. **重放起点超出 Kafka retention**：想全量重算，结果最早 offset 已被清理，中间一段数据永久缺失，只能接受口径断层并在报表标注。教训：重放可行性检查第一步是确认 retention 覆盖，长期口径类需求应提前把原始数据归档到 HDFS/对象存储；
9. **ClickHouse 比对时没加 FINAL**：ReplacingMergeTree 后台合并未完成，比对脚本查出大量"重复"，误判新作业有 Bug，虚惊一场。教训：比对 SQL 模板固化（FINAL/argMax），不临时手写；
10. **Redis Sink 重放乱序覆盖**：无版本判据，重放时旧事件时间的值后写入，覆盖了新值。教训：无版本列的 KV Sink，重放必须按事件时间有序，或补版本字段；
11. **升级后立刻删老 Savepoint 和老 jar**：第三天发现新逻辑有边界 Bug，回滚无路，只能重放 + 人肉修数。教训：老资源保留期至少覆盖一个完整业务周期（我们定为 30 天）；
12. **双轨切换没留重叠窗口**：追求"精确切换"，老作业停、新作业起在同一 offset 交接，结果交接瞬间一批数据两边都没写——空洞比重复难修一百倍。教训：切换原则是"宁重叠勿空洞"，重复交给幂等键消解。

---

## 9. 总结

| 场景 | 核心手段 | Exactly-Once 靠什么闭环 |
|------|---------|------------------------|
| 兼容性升级 | stop-with-savepoint + UID/Schema 纪律 | Savepoint 原子快照 + 事务/幂等 Sink 接续 |
| 逻辑重大调整（可重放） | 指定 offset 全新启动重算 | Source 可重放 + Sink 幂等/事务 |
| 逻辑重大调整（大状态） | State Processor API 迁移 | 新 Savepoint + 正常恢复 |
| 逻辑重大调整（高风险） | 双轨并行 + 比对 + 重叠切换 | 影子输出隔离 + 幂等键消解重叠 |
| Kafka EOS 作业升级 | 事务参数基线 + prefix 不变 + 及时恢复 | 悬挂事务在超时窗口内被新作业提交 |
| 非事务 Sink 升级 | 幂等键（主键/版本列）+ 必要时中间去重层 | 至少一次投递 + 幂等写 = 事实 Exactly-Once |
| 回滚 | Savepoint 链归档 + 老资源保留期 | 回滚重放同样落在幂等保护圈内 |

三条贯穿全文的原则，值得最后再强调一遍：

1. **Exactly-Once 是链路契约，不是 Flink 单方的能力**——Source 可重放、状态一致、Sink 事务/幂等三根支柱，加上下游 read_committed 的消费契约，缺一根就整体降级；
2. **状态是加速器，offset 才是数据完备性的锚点**——状态不兼容时，重放几乎总是可行的兜底路径，前提是你为 Sink 幂等做足了功课、为 retention 留足了余量；
3. **宁重叠勿空洞**——升级切换的一切设计（drain 与否、双轨重叠、回滚重放）都遵循这个原则：重复可以被幂等消解，空洞往往无法弥补。

把升级当作一次"有预案的故障恢复"来设计，Exactly-Once 才能在变更面前真正立得住。
