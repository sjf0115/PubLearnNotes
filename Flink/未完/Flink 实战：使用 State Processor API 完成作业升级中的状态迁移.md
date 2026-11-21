在上一篇文章中，我们把"逻辑重大调整、状态语义不兼容"的升级路径归纳为三条：重放重算、State Processor API 状态迁移、双轨并行灰度。其中重放重算是最常用的，但它有一个硬前提——**Source 的保留期必须覆盖重算窗口**。当这个前提不成立时（Kafka retention 只有 7 天而口径变更要追溯一年、状态体量太大重放要跑三天、或者要修复的是一段"已经损坏"的状态），State Processor API 就是唯一能把状态"接住"的手段。

本文详细拆解如何使用 State Processor API 完成作业升级中的状态迁移，并保证迁移前后的数据准确性。文中 API 均以 **Flink 1.13.6** 源码为准核实（这个 API 有过一次彻底重设计，网上大量老教程的代码在 1.13 上根本编译不过，版本事实尤其重要）。

---

## 1. 需求分析：什么时候需要"改写 Savepoint"

先明确 State Processor API 解决什么问题。它的本质是：**把 Savepoint 从"只能被 Flink 作业恢复的黑盒"变成"可以被批作业读写的普通数据集"**。

```
传统视角:  Savepoint ──(只能整体恢复)──> Flink 流作业
API 视角:  Savepoint ──> 读取(DataSet) ──> 任意转换 ──> 写出新 Savepoint ──> 新作业恢复
```

四类典型需求：

| 需求 | 场景举例 | 对应能力 |
|------|---------|---------|
| **状态审计/取数** | 线上作业状态里到底存了什么？故障排查、数据核对、合规审计 | 读取：`readKeyedState` / `readListState` |
| **状态迁移（本文重点）** | 升级时 keyBy 维度变了、状态字段类型变了、聚合口径变了，旧状态对新逻辑是错误输入 | 读取 + 转换 + 写新 Savepoint |
| **状态初始化** | 新作业冷启动需要"带着历史"上线：从离线数仓把存量数据灌成初始状态，避免漫长的状态预热期 | `Savepoint.create` + bootstrap 写出 |
| **状态修复** | 某次 Bug 把状态写脏了（错误的累加值、重复的 key），需要外科手术式修正 | load → removeOperator → 重建 → write |

与重放重算的决策边界再强调一次：**能用重放解决的优先重放**（简单、可重复、不碰状态内部结构）；重放不可行或成本不可接受时，才动用 State Processor API。

---

## 2. 版本事实：一次彻底的重设计

写代码之前必须搞清楚 API 的版本形态，这是本文最大的"避坑前置"：

```
1.9   FLIP-43 引入第一代 API：org.apache.flink.state.processor 包
      （SavepointReader.read / SavepointWriter.newSavepoint / OperatorIdentifier）
        │  很快被标记 deprecated
1.11  第一代 API 从源码树移除，只保留重设计的 org.apache.flink.state.api 包
      （Savepoint.load / Savepoint.create / OperatorTransformation）
        │
1.13/1.14  基于 DataSet API（ExecutionEnvironment），@PublicEvolving
        │
1.15+ 入口迁移到 StreamExecutionEnvironment（以 BATCH 模式执行），API 形态延续
```

两个直接结论：

1. **网上能搜到的大量教程代码（`SavepointReader`、`OperatorIdentifier.forUid(...)`）在 1.13 上编译不过**——那是 1.9/1.10 的老 API；
2. 1.13 的 State Processor API 是一个**批作业**（DataSet API），编写心智和流作业完全不同：没有 checkpoint、没有 watermark，就是"读文件 → 转换 → 写文件"。

Maven 依赖（注意模块目录叫 `flink-state-processing-api`，但 artifactId 是 `flink-state-processor-api`）：

```xml
<dependency>
    <groupId>org.apache.flink</groupId>
    <artifactId>flink-state-processor-api_2.11</artifactId>
    <version>1.13.6</version>
</dependency>
```

---

## 3. 读取 Savepoint：先看清里面有什么

一切迁移都从"读"开始。入口是 `Savepoint.load`：

```java
ExecutionEnvironment env = ExecutionEnvironment.getExecutionEnvironment();

// 加载已有 Savepoint（1.13 签名：env 是 DataSet 的 ExecutionEnvironment）
ExistingSavepoint savepoint = Savepoint.load(
        env,
        "hdfs:///flink/savepoints/savepoint-abcd-123456",
        new HashMapStateBackend());   // 与作业运行时一致的 state backend
```

`ExistingSavepoint` 提供四类读取入口（均以算子 **uid** 定位，1.13 源码签名）：

| 方法 | 读取对象 | 返回 |
|------|---------|------|
| `readListState(uid, name, typeInfo)` | 算子级 ListState（如 Kafka Source 的 offset） | `DataSource<T>` |
| `readUnionState(uid, name, typeInfo)` | 算子级 UnionState | `DataSource<T>` |
| `readBroadcastState(uid, name, keyType, valueType)` | 广播状态 | `DataSource<Tuple2<K,V>>` |
| `readKeyedState(uid, function)` | **Keyed State（最常用）** | `DataSource<OUT>` |

每个方法都有带 `TypeSerializer` 参数的重载——当运行时用了自定义序列化器（而非 `TypeInformation#createSerializer` 默认产物）时必须使用，否则反序列化失败。

### 3.1 读 Keyed State：KeyedStateReaderFunction

Keyed State 的读取通过 `KeyedStateReaderFunction` 完成，它对每个 key 回调一次。**最关键的纪律：所有状态描述符必须在 `open()` 中急切注册**——源码 javadoc 明确写着，在 `readKey` 里动态注册状态会直接抛 `RuntimeException`：

```java
public class OrderAggReader extends KeyedStateReaderFunction<String, OrderAggSnapshot> {

    private transient ValueState<OrderAgg> aggState;   // 与作业运行时同名同类型

    @Override
    public void open(Configuration parameters) {
        // 必须在这里注册，name 与作业运行时完全一致
        aggState = getRuntimeContext().getState(
                new ValueStateDescriptor<>("order-agg", OrderAgg.class));
    }

    @Override
    public void readKey(String key, Context ctx, Collector<OrderAggSnapshot> out)
            throws Exception {
        OrderAgg agg = aggState.value();
        // Context 还能拿到该 key 注册过的定时器（排查 timer 泄漏很有用）
        Set<Long> timers = ctx.registeredEventTimeTimers();
        out.collect(new OrderAggSnapshot(key, agg, timers.size()));
    }
}

// 使用：uid 必须与作业代码中 .uid("order-agg-v1") 一致
DataSet<OrderAggSnapshot> snapshots =
        savepoint.readKeyedState("order-agg-v1", new OrderAggReader());

snapshots.print();   // 这就是一个普通 DataSet，可以 count、导出、落表
```

这一步在迁移场景中的价值：**先把旧状态完整"盘点"出来**——key 总数、聚合值分布、定时器数量，既为转换逻辑提供输入，也为迁移后的比对留下基线。

### 3.2 读窗口状态：WindowReader

窗口算子的状态藏在 Window 命名空间下，`readKeyedState` 读不到，要走专门的 `window()` 入口：

```java
savepoint.window(TumblingEventTimeWindows.of(Time.hours(1)))
        .process(new MyWindowReaderFunction());   // 也支持 reduce/aggregate 形态的窗口
```

`WindowReaderFunction` 回调时能拿到 window 对象、触发时间、maxTimestamp，把"每个窗口里攒了什么"完整导出。

---

## 4. 写出 Savepoint：bootstrap 三件套

写出的入口是 `Savepoint.create`，配合 `OperatorTransformation` 把任意 DataSet "灌"成算子状态：

```java
// maxParallelism 必须与目标作业一致（见第 7 节踩坑 2）
NewSavepoint newSavepoint = Savepoint.create(new HashMapStateBackend(), 128);
```

写入链路固定为三步：**bootstrapWith(数据集) → [keyBy] → transform(bootstrap 函数)**，产出 `BootstrapTransformation`，再挂到指定 uid 上：

```java
BootstrapTransformation<OrderAgg> transformation =
        OperatorTransformation.bootstrapWith(dataSet)
                .keyBy(agg -> agg.userId)                       // keyed 状态必须 keyBy
                .transform(new OrderAggBootstrapFunction());    // 逐条写状态

newSavepoint
        .withOperator("order-agg-v2", transformation)           // uid = 新作业算子的 uid
        .write("hdfs:///flink/savepoints/migrated-sp");         // 触发批作业执行
```

三种 bootstrap 函数对应三类状态（`org.apache.flink.state.api.functions` 包）：

| 函数 | 写入目标 | 关键回调 |
|------|---------|---------|
| `StateBootstrapFunction<T>` | 算子级状态（ListState 等） | `processElement(T, Context)` |
| `KeyedStateBootstrapFunction<K,T>` | Keyed State | `processElement(T, Context)`，`ctx.timerService()` 可注册**事件时间定时器**，`ctx.getCurrentKey()` 取当前 key |
| `BroadcastStateBootstrapFunction<K,V>` | 广播状态 | `processElement(V, Context)` |

```java
public class OrderAggBootstrapFunction extends KeyedStateBootstrapFunction<String, OrderAgg> {

    private transient ValueState<OrderAgg> aggState;

    @Override
    public void open(Configuration parameters) {
        // 描述符 name 必须与新作业运行时代码一致，否则恢复后读不到
        aggState = getRuntimeContext().getState(
                new ValueStateDescriptor<>("order-agg", OrderAgg.class));
    }

    @Override
    public void processElement(OrderAgg value, Context ctx) throws Exception {
        aggState.update(value);
        // 需要的话可以为每个 key 预注册事件时间定时器
        // ctx.timerService().registerEventTimeTimer(value.nextFireTime);
    }
}
```

窗口状态的写出还需要 `Timestamper` 为每条数据提供时间戳（决定它落进哪个窗口），这是窗口迁移最容易漏掉的一环。

---

## 5. 端到端实战：订单聚合作业的口径升级

把读和写串起来，走一个完整的升级案例。

**背景**：订单实时聚合作业 `order-agg`，旧逻辑按 `userId` 聚合当日金额：

```java
// 旧作业（v1）核心代码
stream.keyBy(order -> order.userId)
      .process(new OrderAggFunction())        // ValueState<OrderAggV1>
      .uid("order-agg-v1");

public class OrderAggV1 {
    public String userId;
    public Double totalAmount;   // 单位：元（Double 累加，有精度漂移问题）
    public Long orderCount;
}
```

**升级需求（v2）**：金额单位改为"分"并换成 Long（消除浮点累加误差），聚合粒度从"按用户"细化为"按用户+日期"（keyBy 维度变化）。**key 变了、值类型变了——旧状态无法直接恢复，且业务要求保留历史累计值，重放窗口早已超出 Kafka retention。** 这正是 State Processor API 的主场。

### 5.1 迁移作业完整代码

```java
public class StateMigrationJob {
    public static void main(String[] args) throws Exception {
        ExecutionEnvironment env = ExecutionEnvironment.getExecutionEnvironment();

        // ── 第一步：读旧状态，完成口径转换 ──────────────────────────
        ExistingSavepoint old = Savepoint.load(
                env, "hdfs:///flink/savepoints/savepoint-v1", new HashMapStateBackend());

        DataSet<OrderAggV1Snapshot> snapshots =
                old.readKeyedState("order-agg-v1", new OrderAggReader());

        // 转换：元(Double) → 分(Long)，按快照中的日期归属拆分新 key
        DataSet<OrderAggV2> migrated = snapshots.map(s -> {
            OrderAggV2 v2 = new OrderAggV2();
            v2.userDate = s.userId + "_" + s.bizDate;          // 新 key 维度
            v2.totalAmountFen = Math.round(s.totalAmount * 100); // 精度转换
            v2.orderCount = s.orderCount;
            return v2;
        }).returns(OrderAggV2.class);

        // ── 第二步：写出全新 Savepoint（新 uid + 新 Schema）────────
        NewSavepoint newSavepoint = Savepoint.create(new HashMapStateBackend(), 128);

        newSavepoint
                .withOperator("order-agg-v2",
                        OperatorTransformation.bootstrapWith(migrated)
                                .keyBy(v2 -> v2.userDate)
                                .transform(new OrderAggV2BootstrapFunction()))
                .write("hdfs:///flink/savepoints/savepoint-v2-migrated");

        env.execute("state-migration-order-agg");

        // ── 第三步：迁移后自校验（读回新 Savepoint 比对）───────────
        verify(env, snapshots, "hdfs:///flink/savepoints/savepoint-v2-migrated");
    }
}
```

要点解读：

- **读侧 `OrderAggReader`** 就是第 3.1 节的模板，注意快照里要带上业务日期字段（如果旧状态没存日期，说明旧 Schema 设计时没为演进留余地，只能按迁移日归并——这是设计教训，见踩坑 10）；
- **写侧用新 uid `order-agg-v2`**：不要复用旧 uid 塞入不同 Schema 的状态。新作业代码同步改为 `.uid("order-agg-v2")`，恢复时按新 uid 对号入座；
- **新 Savepoint 用 `Savepoint.create` 而非改造旧的**：本例所有算子状态都重建，直接写全新的最干净；如果只有部分算子变更，用 `Savepoint.load` 拿到 `ExistingSavepoint`，对不变的算子不动、对变更的算子 `removeOperator(旧uid)` + `withOperator(新uid, ...)` 再 `write`。

### 5.2 升级操作序列

```
① flink stop --savepointPath ... $oldJobId        # 老作业停止，产出 savepoint-v1
② 归档 savepoint-v1（独立目录，防误删）
③ 提交迁移批作业 StateMigrationJob                # 读 v1 → 写 savepoint-v2-migrated
④ 校验（见 5.3），不通过则回到 ① 的现场重来（老作业可用 v1 直接恢复）
⑤ flink run -s .../savepoint-v2-migrated 新版作业jar   # v2 作业带迁移状态启动
⑥ 首个 checkpoint 成功 + 下游指标比对正常 → 升级闭环
⑦ savepoint-v1 保留 30 天（回滚锚点），到期确认无需回滚再清理
```

注意 ④ 的巧妙之处：**迁移作业是纯批任务，失败不影响任何在线系统**；老作业停在 savepoint-v1 上随时可恢复，整个迁移过程天然可重试、可回滚。

### 5.3 准确性校验：迁移的"验收标准"

状态迁移最怕"迁完能跑，但数不对"。三道验收关卡：

```
关卡一：总量守恒
  迁移前: count(key) = N，sum(totalAmount*100) = S，sum(orderCount) = C
  迁移后: 用 readKeyedState 读回新 Savepoint，同样三个指标
  断言: key 数按拆分规则可解释；S、C 完全相等（Long 化后允许 ±1 分/key 的舍入差）

关卡二：抽样字段级 diff
  按 key hash 抽样 1‰（至少覆盖大 key），逐字段比对旧快照与新状态

关卡三：业务口径回放
  取迁移日前后各 1 小时的下游报表数据，与迁移后新作业输出比对，
  确认新口径的输出与预期公式一致
```

校验代码复用同一套 Reader——**用读它的方式来验证写它的结果**，这是 State Processor API 作为"数据集"视角带来的最大工程红利。

---

## 6. 修改已有 Savepoint：部分算子变更的场景

升级不一定推倒重来。`ExistingSavepoint` 继承自 `WritableSavepoint`，支持增量修改：

```java
ExistingSavepoint savepoint = Savepoint.load(env, "hdfs:///.../savepoint-v1", backend);

savepoint
    .removeOperator("order-agg-v1")            // 摘除旧算子状态
    .withOperator("order-agg-v2", transformation)  // 挂入迁移后的新算子状态
    .write("hdfs:///.../savepoint-v1-migrated");
```

未被 remove/replace 的算子（如 Kafka Source 的 offset 状态、其他不相关算子）会**原样保留**——这正适合"只改一个算子"的升级：Source 位点不动，新作业恢复后从原位置继续消费，不重放、不丢数。

但这里藏着本文最重要的一个陷阱，直接来自 1.13 源码 `ExistingSavepoint` 的 javadoc：

> *"for existing operators that remain untouched, the new savepoint only contains a **shallow copy of pointers** to state data that resides in the previous existing savepoint paths. This means that both savepoints **share state** and **one cannot be deleted without corrupting the other**!"*

即：修改式写出的新 Savepoint，未变更算子的状态文件**并没有被复制**，新旧两个 Savepoint 共享同一批物理文件。删除旧 Savepoint 目录（或它的任何状态文件）会**同时损坏新 Savepoint**。生产纪律：

1. 修改式迁移后，**旧 Savepoint 与新 Savepoint 必须作为一个整体管理**，要么都保留、要么先做物理合并（用新作业从新 Savepoint 恢复并触发一次全量 canonical savepoint，之后新旧即可解耦）；
2. 清理策略、TTL 脚本必须把这种"共享引用"考虑进去，按目录独立清理的老脚本会闯祸；
3. 如果磁盘空间允许，**优先选择 `Savepoint.create` 全量重建**（物理独立、无共享引用），把修改式方案留给状态大到无法全量重写的场景。

---

## 7. 踩坑复盘

状态迁移实战中踩过的坑，集中在这里：

1. **删了旧 Savepoint，新 Savepoint 跟着损坏**：修改式写出的浅拷贝共享问题（见第 6 节），是 State Processor API 最大的生产陷阱。教训：迁移完成后先从新 Savepoint 恢复作业并触发一次新的全量 savepoint，实现物理解耦，之后才允许清理旧目录；
2. **maxParallelism 不一致导致状态错乱**：`Savepoint.create(backend, maxParallelism)` 的值决定 key group 总数。它必须与目标作业的 `max-parallelism` 一致——不一致时轻则恢复报错，重则 key 被映射到错误的 subtask。教训：maxParallelism 写进作业配置基线（如 128），迁移代码引用同一常量；
3. **在 readKey 里注册状态描述符**：直接 `RuntimeException`，源码 javadoc 明确要求描述符必须在 `open()` 中急切注册；
4. **uid / state name 对不上**：`readKeyedState` 的 uid、描述符的 name 必须与运行时完全一致，uid 不存在抛 `IOException`；state name 不一致则读出空值——后者更隐蔽，迁移"成功"但状态全空。教训：迁移前用 `readKeyedState` 先做一次盘点（第 3.1 节），确认读到的数据量非零；
5. **复用旧 uid 塞新 Schema**：新逻辑用旧 uid，恢复时序列化器不兼容直接失败，或（更糟）字段错位后"正常"跑出错误数据。教训：Schema 变更一律换新 uid，旧状态该扔就 `removeOperator`；
6. **bootstrap 里注册 processing-time timer**：批环境没有真实的时间推进（内部是 NeverFireProcessingTimeService），processing-time 定时器永远不会触发；需要定时器语义的只能注册**事件时间** timer；
7. **窗口状态迁移忘了 Timestamper**：窗口 bootstrap 需要每条数据的时间戳来决定窗口归属，漏配后数据落错窗口或写出失败；
8. **本地 IDE 跑大状态迁移 OOM**：State Processor 批作业的读侧要在 TaskManager 里打开完整状态（尤其 RocksDB backend），几 GB 的状态本地跑不动。教训：迁移作业提交到集群跑，并给足 managed memory；
9. **拿网上的老 API 代码硬套**：`SavepointReader.read`/`OperatorIdentifier.forUid` 是 1.9 一代 API，1.11 起已从源码树移除，1.13 上编译不过。教训：认准 `org.apache.flink.state.api` 包 + `Savepoint.load/create` 入口；
10. **旧 Schema 没为演进留余地**：本例中旧状态没存业务日期字段，导致"按用户+日期"的新口径只能按迁移日归并历史值。教训：状态 Schema 设计时把"未来可能的拆分维度"（日期、渠道、版本）预留进去，哪怕当时用不上；
11. **自定义序列化器不匹配**：运行时用自定义 `TypeSerializer` 写的状态，读取时必须用带 serializer 参数的重载并传入相同实现，否则反序列化出乱码或异常；
12. **迁移作业没有幂等设计**：迁移批作业中途失败重跑时，若目标路径已有半成品 Savepoint，`write` 行为未定义。教训：每次重跑写全新的带时间戳目录，成功校验后再更新"生效路径"。

---

## 8. 总结

| 要点 | 内容 |
|------|------|
| **定位** | 把 Savepoint 变成可读写的批数据集；重放不可行时的状态迁移手段，也可用于审计、初始化、修复 |
| **版本形态（1.13.6）** | `org.apache.flink.state.api` 包，DataSet API（`ExecutionEnvironment`）；老一代 `state.processor` API 1.11 起已移除；1.15+ 入口迁移到 StreamExecutionEnvironment |
| **读** | `Savepoint.load(env, path, backend)` → `readListState` / `readUnionState` / `readBroadcastState` / `readKeyedState`（`KeyedStateReaderFunction`，描述符必须 open() 注册）/ `window()` |
| **写** | `Savepoint.create(backend, maxParallelism)` → `OperatorTransformation.bootstrapWith(ds).keyBy(...).transform(fn)` → `withOperator(uid, t)` → `write(path)` |
| **改** | `ExistingSavepoint.removeOperator(uid)` + `withOperator(...)`；**浅拷贝共享状态文件，新旧 Savepoint 不能单独删除** |
| **准确性保障** | 总量守恒 + 抽样字段 diff + 业务口径回放三道关卡；用读它的方式验证写它的结果 |
| **升级纪律** | 新 Schema 换新 uid；maxParallelism 与作业一致；旧 Savepoint 保留至解耦后；迁移作业集群执行、幂等可重跑 |

State Processor API 给了我们一把直接打开状态黑盒的钥匙，但钥匙越锋利越要讲纪律：uid 与 maxParallelism 的对应关系、浅拷贝的共享引用、读侧验证的闭环，这三件事做扎实了，"离线改写 Savepoint"才能从一次冒险变成一次可重复、可回滚的标准变更。
