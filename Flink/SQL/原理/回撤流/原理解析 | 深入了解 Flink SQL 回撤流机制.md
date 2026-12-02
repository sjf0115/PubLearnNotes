在传统的批处理 SQL 中，数据是有界的、不变的，查询执行一次就能得到确定性的结果。然而在流处理场景中，数据是无界的、持续到达的，查询需要不断更新之前已经产出的结果。这就引出了 Flink SQL 中一个核心且容易被忽视的机制 —— **回撤流（Retraction Stream）**。

回撤流是 Flink SQL 实现"在无界流上做 SQL"这一承诺的关键基础设施。如果不能深入理解它，就无法真正掌握 Flink SQL 的行为逻辑，也无法有效排查生产中那些"结果不对"的诡异问题。

## 1. 为什么需要回撤流

### 1.1 从一个简单案例说起

假设我们有一个用户点击事件流，需要实时统计每个城市的用户数量：

```sql
SELECT city, COUNT(*) AS cnt
FROM user_clicks
GROUP BY city
```

当数据不断流入时，执行过程如下：

| 输入事件 | city=北京 当前结果 | city=上海 当前结果 |
|---------|:---:|:---:|
| (Alice, 北京) | 1 | - |
| (Bob, 上海) | 1 | 1 |
| (Carol, 北京) | 2 | 1 |

问题来了：当 Carol 的事件到达时，`(北京, 1)` 这条旧结果需要被更新为 `(北京, 2)`。如果下游是一个 Kafka topic 或另一个 SQL 算子，它如何知道之前输出的 `(北京, 1)` 已经"过时"了？

**答案就是回撤（Retraction）**：在输出新结果 `(北京, 2)` 之前，先发送一条回撤消息 `撤回(北京, 1)`，告知下游那条旧结果已作废。

### 1.2 本质问题：流上的动态表

Flink SQL 将流数据建模为**动态表（Dynamic Table）**，SQL 查询在动态表上持续执行，产生一个不断更新的结果表。但最终结果需要转换回流输出，这就面临一个根本问题：

- **Append-Only 模式**：如果查询结果只增不改（如简单的 `SELECT ... WHERE ...` 过滤），直接输出新增行即可
- **Update 模式**：如果查询结果会修改已输出的行（如聚合、去重、排序），就必须有一种机制来**撤回旧结果、发送新结果**

回撤流正是 Flink SQL 解决 Update 模式输出的核心方案。

## 2. Changelog 与消息类型

### 2.1 Flink 的 Changelog 语义

Flink SQL 内部将所有数据流统一抽象为 **Changelog Stream（变更日志流）**，每条消息都带有一个 `RowKind` 标记，表明这条数据的操作语义：

| RowKind | 缩写 | 含义 |
|---------|------|------|
| `INSERT` | `+I` | 新增一行 |
| `UPDATE_BEFORE` | `-U` | 更新前的旧值（回撤） |
| `UPDATE_AFTER` | `+U` | 更新后的新值 |
| `DELETE` | `-D` | 删除一行 |

### 2.2 三种输出模式

根据 Changelog 中包含的消息类型不同，Flink SQL 的输出流可以分为三种模式：

**（1）Append-Only 模式**

只包含 `+I` 消息。适用于不产生结果更新的查询，如简单过滤、窗口聚合（窗口结束时一次性输出结果）等：

```
+I (北京, 1)     -- 窗口1结果
+I (上海, 2)     -- 窗口1结果
+I (北京, 3)     -- 窗口2结果
```

**（2）Retract 模式（回撤模式）**

包含 `+I`、`-D`、`-U`、`+U` 消息。通过发送"撤回旧值 + 发送新值"的方式表达结果更新：

```
+I (北京, 1)     -- 初始结果
+I (上海, 1)     -- 初始结果
-U (北京, 1)     -- 撤回旧值
+U (北京, 2)     -- 发送新值
```

**（3）Upsert 模式**

只包含 `+U` 和 `-D` 消息，要求输出必须有**唯一键（Primary Key）**。下游通过主键覆盖旧值，不需要显式的撤回消息：

```
+U (北京, 1)     -- key=北京，插入
+U (上海, 1)     -- key=上海，插入
+U (北京, 2)     -- key=北京，覆盖旧值
```

### 2.3 Retract 与 Upsert 的关系

| 对比维度 | Retract 模式 | Upsert 模式 |
|---------|------------|------------|
| 是否需要主键 | 不需要 | 必须有主键 |
| 更新表达方式 | 撤回旧值 + 发送新值（两条消息） | 直接发送新值（一条消息，按 key 覆盖） |
| 消息量 | 较大（每次更新两条） | 较小（每次更新一条） |
| 下游要求 | 无特殊要求 | 下游必须支持按 key 更新 |
| 适用范围 | 任何查询 | 只有结果具有主键的查询 |

Retract 模式是最通用的，几乎所有场景都可以使用。Upsert 模式是一种优化，减少了消息量但对下游有更高要求。

## 3. 回撤流的产生机制

### 3.1 哪些算子会产生回撤

并非所有 SQL 算子都会产生回撤消息。以下是常见算子的输出特征：

| 算子类型 | 输入 | 输出 | 是否产生回撤 |
|---------|------|------|:---:|
| 无状态过滤 `WHERE` | Append | Append | 否 |
| 无状态投影 `SELECT` | Append | Append | 否 |
| 无界聚合 `GROUP BY` | Append | Retract/Upsert | **是** |
| 窗口聚合 `TUMBLE/HOP/SESSION` | Append | Append | 否 |
| 去重 `DISTINCT` | Append | Retract | **是** |
| `TOP-N` / `ROW_NUMBER` | Append/Retract | Retract | **是** |
| 双流 Regular JOIN | Append/Retract | Retract | **是** |
| 时间区间 JOIN | Append | Append | 否 |
| Lookup JOIN | Append/Retract | 与左流一致 | 视情况 |
| UNION ALL | 任意 | 与输入一致 | 视输入 |

**核心规律**：只要算子需要**修改或删除已输出的结果**，就必须产生回撤。

### 3.2 无界聚合的回撤机制详解

以 `SELECT city, COUNT(*) FROM clicks GROUP BY city` 为例，逐步分析内部状态变化和输出：

```
输入事件流：(Alice, 北京), (Bob, 上海), (Carol, 北京), (Dave, 北京)

── 时刻1：收到 (Alice, 北京) ──
状态更新：{北京: 1}
输出：+I (北京, 1)

── 时刻2：收到 (Bob, 上海) ──
状态更新：{北京: 1, 上海: 1}
输出：+I (上海, 1)

── 时刻3：收到 (Carol, 北京) ──
状态更新：{北京: 2, 上海: 1}
输出：-U (北京, 1), +U (北京, 2)

── 时刻4：收到 (Dave, 北京) ──
状态更新：{北京: 3, 上海: 1}
输出：-U (北京, 2), +U (北京, 3)
```

注意：
- 第一次出现的 key 输出 `+I`（插入）
- 后续更新输出 `-U` + `+U` 对（回撤旧值 + 更新新值）
- 算子内部维护了**上一次输出的值**，以便构造回撤消息

### 3.3 Regular JOIN 的回撤机制

双流 JOIN 是回撤产生最复杂的场景。以 `LEFT JOIN` 为例：

```sql
SELECT o.order_id, o.amount, u.name
FROM orders o
LEFT JOIN users u ON o.user_id = u.user_id
```

```
── 时刻1：orders 收到 (order_1, 100, user_A) ──
左流到达，右流无匹配
输出：+I (order_1, 100, NULL)       -- LEFT JOIN 输出 NULL

── 时刻2：users 收到 (user_A, "张三") ──
右流到达，发现 order_1 可以匹配了
输出：-D (order_1, 100, NULL)       -- 撤回之前的 NULL 结果
      +I (order_1, 100, "张三")     -- 输出正确的 JOIN 结果
```

这展示了 `LEFT JOIN` 中一个典型的回撤场景：左流先到时输出了 NULL，当右流数据到达后必须撤回旧结果并发送新结果。

## 4. 回撤的传播与消费

### 4.1 算子链中的回撤传播

回撤消息会沿着算子链向下游传播。当一个算子的输入流包含回撤消息时，它必须正确处理这些消息：

```sql
-- 两级聚合：先按城市统计用户数，再按用户数统计城市数
SELECT cnt, COUNT(*) AS city_count
FROM (
    SELECT city, COUNT(*) AS cnt
    FROM user_clicks
    GROUP BY city
)
GROUP BY cnt
```

**执行流程分析**：

```
── 内层聚合输出 ──
+I (北京, 1)
+I (上海, 1)
-U (北京, 1)    -- 北京用户数从1变为2
+U (北京, 2)

── 外层聚合接收到上述 Changelog ──
收到 +I (北京, 1) → 状态 {1: 1}，输出 +I (1, 1)
收到 +I (上海, 1) → 状态 {1: 2}，输出 -U (1, 1), +U (1, 2)
收到 -U (北京, 1) → 状态 {1: 1}，输出 -U (1, 2), +U (1, 1)
收到 +U (北京, 2) → 状态 {1: 1, 2: 1}，输出 +I (2, 1)
```

外层聚合必须理解 `-U` 的含义（从对应分组中减去），这就是回撤传播的核心。

### 4.2 下游 Sink 如何消费回撤

不同类型的 Sink 对回撤消息的处理方式不同：

| Sink 类型 | 处理方式 | 典型产品 |
|-----------|---------|---------|
| Append-Only Sink | 只接受 `+I`，收到回撤会报错 | Kafka（无 key）、文件系统 |
| Upsert Sink | 按 key 覆盖写入，`-D` 删除 | Kafka（有 key）、MySQL、Redis |
| Retract Sink | 完整处理所有 RowKind | 部分自定义 Sink |

**常见报错**：

```
TableException: Table sink 'xxx' doesn't support consuming update changes
```

这个错误就是因为一个 Append-Only Sink 接收到了包含回撤消息的流。解决方案是换用支持 Upsert 的 Sink，或重写查询使其产出 Append-Only 流。

## 5. 回撤流的状态开销

### 5.1 为什么回撤需要状态

为了生成回撤消息，算子必须记住**上一次发给下游的值**。以聚合算子为例：

- **聚合结果状态**：当前 `COUNT(*)` 的值（用于计算新结果）
- **上次输出状态**：上一次发送给下游的值（用于构造 `-U` 回撤消息）

这意味着产生回撤的算子至少需要维护**双份状态**，这是回撤流机制的核心代价。

### 5.2 状态大小分析

| 算子 | 状态内容 | 大小估算 |
|------|---------|---------|
| 无界聚合 | 每个 key 的聚合值 + 上次输出值 | O(key 数量) |
| Regular JOIN | 两边完整数据 | O(两个流的数据量) |
| DISTINCT | 每个值的计数器 | O(去重基数) |
| TOP-N | 每个分区的 Top N 元素 | O(分区数 × N) |

**生产影响**：对于高基数的 GROUP BY 键（如 user_id），状态可能达到 TB 级别，必须配合 **State TTL** 控制状态大小。

### 5.3 配置 State TTL

```sql
-- 设置空闲状态保留时间
SET 'table.exec.state.ttl' = '24h';
```

超过 TTL 未被访问的状态会被清理。但注意：**状态清理后如果该 key 再次出现，算子无法发出正确的回撤消息**，可能导致下游结果不准确。这是状态有限性和结果正确性之间的权衡。

## 6. 回撤流与 Changelog 生态

### 6.1 CDC 数据源天然是 Changelog

Change Data Capture（CDC）工具捕获的数据库变更日志，天然就是一个 Changelog 流：

```sql
CREATE TABLE orders (
    order_id BIGINT,
    amount DECIMAL(10,2),
    status STRING,
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH (
    'connector' = 'mysql-cdc',
    'hostname' = 'localhost',
    'database-name' = 'shop',
    'table-name' = 'orders'
);
```

MySQL-CDC 源产出的 Changelog 包含 `+I`、`-U`、`+U`、`-D` 四种消息，完美对应数据库的 INSERT/UPDATE/DELETE 操作。这些消息流经 Flink SQL 算子时，算子需要正确消费和传播这些 Changelog 消息。

### 6.2 Changelog 格式与 Connector

| Connector | 支持的 Changelog 模式 | 备注 |
|-----------|---------------------|------|
| Kafka + canal-json | I/UB/UA/D | 完整 CDC 格式 |
| Kafka + debezium-json | I/UB/UA/D | 完整 CDC 格式 |
| Kafka + upsert-kafka | UA/D | 需定义 primary key |
| JDBC | UA/D (upsert) | 按 key 写入 |
| Elasticsearch | UA/D (upsert) | 按 _id 写入 |
| HBase | UA/D (upsert) | 按 rowkey 写入 |
| FileSystem | I only | 只支持 Append |

### 6.3 Changelog 在算子间的传递

Flink SQL 的优化器会根据算子链推断每个节点所需的 Changelog 模式：

```
Source(Append) → Filter(Append) → Agg(Retract) → Sink(Upsert)
```

如果 Sink 只支持 Upsert 但上游是 Retract 模式，优化器会检查是否可以从查询中推导出主键。如果可以（如 GROUP BY key），则自动转换为 Upsert 模式；如果不能推导主键，则报错。

## 7. 回撤流的常见问题与排查

### 7.1 问题一：数据膨胀

**现象**：下游 Kafka 消息量远超输入量。

**原因**：每次聚合值更新都会产生一对 `-U` / `+U` 消息。如果输入数据的 key 命中率很高（大部分事件对应已存在的 key），消息量会是输入的 2 倍甚至更多。

**解决方案**：
- 启用 **Mini-Batch 聚合**，在算子内部攒批后只输出最终结果：
  ```sql
  SET 'table.exec.mini-batch.enabled' = 'true';
  SET 'table.exec.mini-batch.allow-latency' = '5s';
  SET 'table.exec.mini-batch.size' = '5000';
  ```
- 使用 **Upsert Sink**，下游按 key 覆盖，减少传输量
- 考虑窗口聚合代替无界聚合（窗口结束才输出一次，无回撤）

### 7.2 问题二：多级聚合结果不准确

**现象**：两级 GROUP BY 嵌套后，最终结果与预期不符。

**原因**：外层聚合必须正确处理内层聚合的 `-U`/`+U` 消息。如果外层聚合是基于 Retract 输入，必须在收到 `-U` 时"撤销"之前的聚合操作。

**排查方法**：
```sql
-- 使用 DataStream API 打印中间流的 RowKind
-- 或者将中间结果写入支持 Changelog 的 Sink 观察
INSERT INTO debug_kafka_sink
SELECT city, COUNT(*) AS cnt
FROM user_clicks
GROUP BY city;
```

### 7.3 问题三：Sink 不支持回撤

**现象**：
```
The query is not supported by the connector 'filesystem'.
The queried table requires to handle update/delete changes.
```

**解决方案选择**：

| 方案 | 说明 | 适用场景 |
|------|------|---------|
| 改用支持 Upsert 的 Sink | 如 JDBC、Elasticsearch | 结果有主键 |
| 改写查询为 Append 模式 | 使用窗口聚合代替无界聚合 | 可接受窗口延迟 |
| 添加中间物化层 | 先写入 Upsert Sink，再查询 | 架构允许增加组件 |

### 7.4 问题四：回撤丢失导致数据不一致

**现象**：从 Savepoint 恢复后，部分 key 的聚合结果出现"翻倍"。

**原因**：如果下游 Sink 的消费位点与 Flink 的 Checkpoint 不一致，可能导致部分回撤消息丢失而新增消息被重复消费。

**解决方案**：
- 确保端到端的 Exactly-Once 语义
- 使用支持事务的 Sink（如 Kafka 事务、2PC JDBC Sink）
- 恢复时从一致性快照点重启整个链路

## 8. 性能优化：减少不必要的回撤

### 8.1 Mini-Batch 聚合

Mini-Batch 是减少回撤消息量最有效的手段。原理：

```
不启用 Mini-Batch：
  输入 a, a, a → 输出 +I(a,1), -U(a,1) +U(a,2), -U(a,2) +U(a,3)  [5条消息]

启用 Mini-Batch（batch内3条）：
  输入 a, a, a → 输出 +I(a,3)  [1条消息]
```

攒批后只输出最终结果，中间的更新被合并掉了。

### 8.2 Local-Global 两阶段聚合

对于高并发场景，开启 Local-Global 优化：

```sql
SET 'table.optimizer.agg-phase-strategy' = 'TWO_PHASE';
```

- **Local 阶段**：每个并行实例在本地预聚合，产出增量结果
- **Global 阶段**：汇总各 Local 结果，输出最终回撤流

这减少了 Shuffle 数据量和 Global 阶段的状态更新频率。

### 8.3 去重优化：使用 FIRST_VALUE / LAST_VALUE

如果只需要去重而非完整聚合，考虑使用 `ROW_NUMBER()` + `WHERE rn = 1`：

```sql
SELECT *
FROM (
    SELECT *,
        ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_time DESC) AS rn
    FROM events
)
WHERE rn = 1;
```

Flink 优化器会识别这个模式并应用 Deduplication 优化，只在值真正变化时才发出回撤。

### 8.4 避免不必要的回撤：NOT NULL 约束和主键

声明 `PRIMARY KEY` 和 `NOT NULL` 约束可以帮助优化器更好地推断 Changelog 模式：

```sql
CREATE TABLE result_table (
    city STRING NOT NULL,
    cnt BIGINT NOT NULL,
    PRIMARY KEY (city) NOT ENFORCED
) WITH (
    'connector' = 'upsert-kafka',
    'topic' = 'city-counts',
    ...
);
```

有了主键声明，Flink 可以使用 Upsert 模式代替 Retract 模式，将每次更新从两条消息减少为一条。

## 9. 回撤流的底层实现

### 9.1 RowData 与 RowKind

在 Flink 内部，每条记录都是一个 `RowData` 对象，其中包含一个 `RowKind` 枚举字段：

```java
public enum RowKind {
    INSERT("+I", (byte) 0),
    UPDATE_BEFORE("-U", (byte) 1),
    UPDATE_AFTER("+U", (byte) 2),
    DELETE("-D", (byte) 3);
}
```

算子在处理数据时，根据 `RowKind` 决定如何更新内部状态：

- 收到 `+I` 或 `+U`：将值**累加**到聚合状态
- 收到 `-U` 或 `-D`：将值从聚合状态中**撤回**

### 9.2 聚合算子的实现模型

以 `GroupAggFunction` 为核心的聚合算子，内部状态包含：

```
┌─────────────────────────────────────────────────────┐
│               GroupAggFunction                        │
│                                                      │
│  State:                                              │
│    accumulators  →  聚合累加器（如 COUNT 的计数值）     │
│    lastEmittedValue → 上次输出的结果值                 │
│                                                      │
│  处理逻辑：                                           │
│    1. 收到 +I/+U → accumulate(value)                 │
│    2. 收到 -U/-D → retract(value)                    │
│    3. 计算新结果 newValue = getValue(accumulators)    │
│    4. if newValue != lastEmittedValue:               │
│         emit -U(lastEmittedValue)                    │
│         emit +U(newValue)                            │
│         lastEmittedValue = newValue                  │
└─────────────────────────────────────────────────────┘
```

关键点：步骤 4 中的比较确保了**只有结果真正变化时才发出回撤**，避免无意义的消息。

### 9.3 RetractableTopNFunction 的实现

TopN 算子是回撤逻辑最复杂的算子之一。当输入流包含回撤消息时：

1. 收到 `-U`：从排名列表中删除该行
2. 如果被删除的行在 Top N 范围内：
   - 回撤该行：`emit -D(old_row)`
   - 原本排名第 N+1 的行递补进入 Top N：`emit +I(new_row)`
3. 收到 `+U`：将新值插入排名列表，可能触发排名变化，再次产生回撤

这种级联的回撤传播是 "回撤风暴" 的典型来源。

## 10. 实践建议总结

### 10.1 设计原则

1. **优先使用窗口聚合**：如果业务能接受窗口延迟，窗口聚合是 Append-Only 的，无回撤开销
2. **尽量声明主键**：让优化器选择 Upsert 模式，减少消息量
3. **启用 Mini-Batch**：生产环境几乎必开，显著减少回撤消息
4. **控制聚合层级**：避免多层嵌套聚合，每增加一层都会放大回撤
5. **选择合适的 Sink**：输出有更新的结果时，必须使用支持 Upsert/Retract 的 Sink

### 10.2 排查工具箱

| 排查手段 | 用途 |
|---------|------|
| `EXPLAIN CHANGELOG_MODE` | 查看每个算子的 Changelog 模式 |
| Web UI → Task Metrics | 观察 numRecordsOut 是否异常 |
| 中间结果写 Kafka | 观察中间流的实际 RowKind 分布 |
| State TTL 监控 | 检查状态是否持续增长 |
| `table.exec.mini-batch.enabled` | 开启攒批减少回撤量 |

### 10.3 心智模型

理解回撤流最关键的心智模型：

> **Flink SQL 的每个有状态算子，本质上是在维护一个不断更新的物化视图。当物化视图的某一行发生变化时，必须通过回撤旧值 + 发送新值来通知下游。**

把每个算子想象成一个"微型数据库表"，输入是 DML 变更流，输出是这个表的变更日志 —— 这就是回撤流的本质。
