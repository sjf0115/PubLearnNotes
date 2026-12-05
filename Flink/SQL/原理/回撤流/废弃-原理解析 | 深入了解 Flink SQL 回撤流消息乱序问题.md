在前面的文章中，我们了解了 Flink SQL 回撤流的基本机制：算子通过 `-U`（撤回旧值）和 `+U`（发送新值）消息对来表达结果更新。直觉上，`-U` 和 `+U` 总是成对出现、先后有序地到达下游。但在分布式环境中，**事情远没有这么简单** —— `-U`/`+U` 消息确实可能乱序到达，这是 Flink SQL 中最隐蔽也最容易导致数据不一致的问题之一。

本文将深入分析 Changelog 事件乱序的根本原因、具体危害、Flink 的应对方案以及生产中的最佳实践。

## 1. 问题引入：一个"诡异"的生产案例

先来看一个真实场景。假设我们有一个 CDC 源表 `orders`，需要将其与维度表 `users` 关联后写入下游 MySQL：

```sql
-- CDC 源表
CREATE TABLE orders (
    order_id BIGINT,
    user_id BIGINT,
    amount DECIMAL(10,2),
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);

-- 维度表
CREATE TABLE users (
    user_id BIGINT,
    city STRING,
    PRIMARY KEY (user_id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);

-- 结果表
CREATE TABLE result (
    order_id BIGINT,
    city STRING,
    amount DECIMAL(10,2),
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH ('connector' = 'jdbc', ...);

-- JOIN 查询
INSERT INTO result
SELECT o.order_id, u.city, o.amount
FROM orders o
JOIN users u ON o.user_id = u.user_id;
```

**现象**：当 `users` 表中某用户的 `city` 从"北京"更新为"上海"时，下游 `result` 表中该用户的订单记录**有时正确（city=上海）**，**有时错误（记录被删除或 city 仍为北京）**。

**根因**：正是 Changelog 消息的乱序问题。

## 2. 乱序的根本原因

### 2.1 分布式 Shuffle 是乱序的根源

Flink SQL 在执行 JOIN、GROUP BY 等操作时，需要对数据进行 **Shuffle**（按 key 重新分区）。当一条记录的更新涉及 key 变化时，`-U` 和 `+U` 消息可能被发送到**不同的下游 Task**，进而导致到达 Sink 的顺序不可控。

以上面的 JOIN 为例，当 `users` 表中 user_id=1 的 city 从"北京"更新为"上海"时：

```
users 表变更：
  -U (user_id=1, city=北京)    -- 旧值
  +U (user_id=1, city=上海)    -- 新值

JOIN 算子接收到更新后，需要：
  1. 撤回旧 JOIN 结果：-U (order_id=100, city=北京, amount=99)
  2. 发送新 JOIN 结果：+U (order_id=100, city=上海, amount=99)
```

如果 JOIN 是按 `user_id` Shuffle，而下游 Sink 是按 `order_id` Shuffle（因为结果表主键是 order_id），那么这两条消息在 JOIN 输出时可能走**不同的并行通道**。

### 2.2 乱序的具体机制

让我们用更具体的例子来说明。假设 JOIN 按 `user_id` 分区，但输出需要按 `order_id` 分区写入 Sink：

```
JOIN 输出的原始 Changelog：
  +I (order_id=100, user_id=1, city=北京, amount=99)     -- 初始插入

  -- user_id=1 的 city 更新后：
  -U (order_id=100, user_id=1, city=北京, amount=99)     -- 撤回旧值
  +U (order_id=100, user_id=1, city=上海, amount=99)     -- 发送新值
```

**关键问题**：在 JOIN 算子中，`-U` 消息对应的是旧的 JOIN key（`user_id=1` + `city=北京`），而 `+U` 消息对应的是新的 JOIN key（`user_id=1` + `city=上海`）。如果 JOIN 算子的并行度 > 1，这两条消息可能由**不同的 Task 实例**产生（因为 Shuffle key 变了），它们到达下游 Sink Task 的顺序就不确定了。

### 2.3 乱序的三种排列

假设下游 Sink 接收到的三条消息（`+I`、`-U`、`+U`），可能有以下三种到达顺序：

| 情况 | 到达顺序 | Sink 最终状态 | 是否正确 |
|------|---------|-------------|:---:|
| 情况1 | `+I` → `-U` → `+U` | (order_id=100, city=上海) | 正确 |
| 情况2 | `+I` → `+U` → `-U` | 记录被删除！ | **错误** |
| 情况3 | `+U` → `+I` → `-U` | 记录被删除！ | **错误** |

**情况 2 分析**：
```
1. +I (order_id=100, city=北京) → Sink 写入一行
2. +U (order_id=100, city=上海) → Sink 按 order_id 覆盖 → city=上海
3. -U (order_id=100, city=北京) → Sink 按 order_id 删除 → 记录消失！
```

**情况 3 分析**：
```
1. +U (order_id=100, city=上海) → Sink 写入一行 → city=上海
2. +I (order_id=100, city=北京) → Sink 按 order_id 覆盖 → city=北京
3. -U (order_id=100, city=北京) → Sink 按 order_id 删除 → 记录消失！
```

两种乱序情况都导致了**数据丢失**——一条本该存在的记录被错误地删除了。

## 3. 什么时候会发生乱序

并非所有场景都会出现乱序。乱序需要同时满足两个条件：

1. **存在 Shuffle**：数据在算子之间需要重新分区
2. **Shuffle key 与下游主键不一致**：`-U` 和 `+U` 可能被路由到不同的分区

### 3.1 会发生乱序的典型场景

**（1）JOIN 的 ON 条件与结果表主键不一致**

```sql
-- JOIN key 是 user_id，但结果表主键是 order_id
-- -U 和 +U 可能因为 user_id 对应的数据分布到不同 Task
INSERT INTO result_table  -- PRIMARY KEY (order_id)
SELECT o.order_id, u.city, o.amount
FROM orders o JOIN users u ON o.user_id = u.user_id;
```

**（2）GROUP BY key 经过变换后与结果表主键不一致**

```sql
-- 聚合 key 是 (student_id, student_name)
-- 但写入时拼接为单个字段作为主键
INSERT INTO performance_report  -- PRIMARY KEY (student_info)
SELECT
    CONCAT(CAST(student_id AS STRING), '_', student_name) AS student_info,
    AVG(score) AS avg_score
FROM students
GROUP BY student_id, student_name;
```

**（3）多流 UNION ALL 后聚合**

```sql
-- 两个流 UNION 后再聚合，Shuffle key 可能不同于最终主键
INSERT INTO total_stats  -- PRIMARY KEY (category)
SELECT category, SUM(cnt) AS total_cnt
FROM (
    SELECT category, COUNT(*) AS cnt FROM stream_a GROUP BY category
    UNION ALL
    SELECT category, COUNT(*) AS cnt FROM stream_b GROUP BY category
)
GROUP BY category;
```

### 3.2 不会发生乱序的场景

**（1）单并行度**

如果整条链路的并行度为 1，不存在 Shuffle，自然不会乱序。

**（2）Shuffle key 与下游主键一致**

```sql
-- GROUP BY city，结果表主键也是 city → 同一个 key 的所有消息在同一个 Task
INSERT INTO city_stats  -- PRIMARY KEY (city)
SELECT city, COUNT(*) AS cnt
FROM clicks
GROUP BY city;
```

**（3）查询输出是 Append-Only**

```sql
-- 窗口聚合只输出 +I，没有 -U/+U，不存在乱序问题
SELECT window_end, city, COUNT(*) AS cnt
FROM TABLE(TUMBLE(TABLE clicks, DESCRIPTOR(ts), INTERVAL '1' HOUR))
GROUP BY window_end, city;
```

### 3.3 判断规则总结

```
是否存在乱序？判断流程：

1. 查询是否产生更新流（包含 -U/+U）？
   └─ 否 → 不会乱序 ✓
   └─ 是 → 继续判断 ↓

2. 更新流的 upsert key 是否可推导？
   └─ 否（upsert key 为空）→ 可能乱序 ⚠️
   └─ 是 → 继续判断 ↓

3. upsert key 是否与 Sink 主键一致？
   └─ 是 → 不会乱序 ✓
   └─ 否 → 可能乱序 ⚠️
```

## 4. Upsert Key 的概念

### 4.1 什么是 Upsert Key

**Upsert Key** 是 Flink SQL 内部的概念，指的是在当前 Shuffle 策略下，能够保证**同一个 key 的所有 Changelog 消息（+I/-U/+U/-D）按顺序到达同一个下游 Task** 的键。

简单来说：
- 如果数据按 `city` Shuffle，那么 `city` 就是 upsert key
- 同一个 `city` 的所有消息一定会发到同一个 Task，保证有序

### 4.2 Upsert Key 的推导

Flink SQL 优化器会为每个算子的输出推导 upsert key：

| 算子 | 输出的 Upsert Key |
|------|-----------------|
| `GROUP BY city` | `city` |
| `GROUP BY city, dt` | `(city, dt)` |
| `ROW_NUMBER() OVER (PARTITION BY uid ...)` | `uid` |
| `JOIN ON a.id = b.id`（且结果有唯一主键 `a.id`） | `a.id`（如果按 `a.id` shuffle） |
| `JOIN ON a.level = b.id`（JOIN key ≠ 主键） | **空**（无法保证有序） |

### 4.3 Upsert Key 与 Sink 主键的匹配

当 upsert key 与 Sink 表的主键**匹配**时，同一主键的所有消息一定有序到达 Sink，不会出现乱序问题。

当 upsert key 与 Sink 表的主键**不匹配**（或 upsert key 为空）时，Flink 认为可能发生乱序，需要引入额外机制来保障正确性。

## 5. Flink 的解决方案：SinkUpsertMaterializer

### 5.1 核心思路

Flink 引入了 **SinkUpsertMaterializer** 算子（通过 [FLINK-20374](https://issues.apache.org/jira/browse/FLINK-20374) 实现），作为 JOIN/聚合算子与 Sink 之间的"中间物化层"。它的核心思路是：

> 在内存/状态中维护一份按 Sink 主键组织的物化视图，吸收乱序的 Changelog 事件，最终按正确顺序向 Sink 输出。

### 5.2 工作原理

```
┌──────────┐     可能乱序的 Changelog     ┌──────────────────────┐     有序的 Changelog     ┌──────┐
│  JOIN    │  ──────────────────────────►  │  SinkUpsertMaterializer  │  ──────────────────►  │ Sink │
│  算子    │                              │  (按 Sink 主键物化)        │                      │      │
└──────────┘                              └──────────────────────┘                          └──────┘
```

SinkUpsertMaterializer 内部维护一个**按推导的 upsert key（或全部列）为索引的状态列表**：

- 收到 `+I` / `+U` → 在状态中添加或更新该行
- 收到 `-U` / `-D` → 在状态中查找并删除匹配的行

然后根据 Sink 主键，生成正确的输出 Changelog。

### 5.3 回到前面的例子

用情况 2（`+I → +U → -U`）的乱序场景来分析 SinkUpsertMaterializer 的处理过程：

```
SinkUpsertMaterializer 状态（按 order_id 索引）：

收到 +I (order_id=100, city=北京, amount=99)：
  状态：{100: [(city=北京, amount=99)]}
  输出：+I (order_id=100, city=北京, amount=99)

收到 +U (order_id=100, city=上海, amount=99)：
  状态中 order_id=100 已有一行 → 更新
  状态：{100: [(city=上海, amount=99)]}
  输出：-U (order_id=100, city=北京, amount=99)
        +U (order_id=100, city=上海, amount=99)

收到 -U (order_id=100, city=北京, amount=99)：
  在状态中查找 (city=北京, amount=99) → 未找到（已被替换）
  状态不变：{100: [(city=上海, amount=99)]}
  输出：无（吞掉这条乱序的撤回消息）
```

**最终结果**：Sink 收到的有效 Changelog 是 `+I(北京) → -U(北京) +U(上海)`，最终状态为 `(order_id=100, city=上海)` —— 正确！

### 5.4 SinkUpsertMaterializer 的匹配逻辑

SinkUpsertMaterializer 如何知道一条 `-U` 消息应该匹配状态中的哪一行？

- **有 Upsert Key 时**：按 upsert key 查找，比对 upsert key 相同的行
- **Upsert Key 为空时**：按**全部列值**逐一比对（遍历状态列表）

这就是为什么 upsert key 为空时性能会较差 —— 需要全列匹配。

### 5.5 触发条件

SinkUpsertMaterializer 并不是总会被添加。Flink 优化器只在以下条件满足时才会插入该算子：

1. 查询输出是更新流（包含 `-U`/`+U`）
2. Sink 表定义了主键
3. 查询输出的 upsert key 与 Sink 主键**不匹配**

可以通过 `EXPLAIN` 观察执行计划中是否包含 `SinkMaterializer`：

```sql
EXPLAIN
INSERT INTO result
SELECT o.order_id, u.city, o.amount
FROM orders o JOIN users u ON o.user_id = u.user_id;
```

如果输出中包含类似 `SinkMaterializer(...)` 的节点，说明 Flink 检测到了潜在的乱序风险。

## 6. 乱序带来的其他问题

### 6.1 下游数据库出现"幽灵删除"

**现象**：下游 MySQL/PG 表中的记录莫名其妙消失。

**原因**：乱序到达的 `-U` 消息被 JDBC Sink 翻译为 `DELETE FROM ... WHERE pk = ?`，误删了本应保留的记录。

### 6.2 计数不准确

**现象**：下游的聚合统计值出现负数或异常偏大。

**原因**：下游如果直接对 `-U`/`+U` 做加减操作（如 count - 1 + 1），乱序可能导致减法先于加法执行，出现负值。

### 6.3 状态膨胀

**现象**：SinkUpsertMaterializer 的状态持续增长，不回收。

**原因**：当 `-U` 消息因乱序到达时，在状态中找不到匹配的行（可能已被 TTL 清除），导致"脏数据"一直保留在状态中。

### 6.4 数据最终不一致

**现象**：即使使用了 SinkUpsertMaterializer，在极端情况下仍可能出现不一致。

**原因**：
- State TTL 过短，导致 SinkUpsertMaterializer 的状态被提前清理
- 非确定性函数（如 `NOW()`、`CURRENT_TIMESTAMP`）导致同一行在不同时刻产生不同的列值，使得 `-U` 和 `+U` 的"配对匹配"失败

## 7. 参数调优与实战建议

### 7.1 关键参数：table.exec.sink.upsert-materialize

该参数控制 SinkUpsertMaterializer 的行为：

| 值 | 说明 | 适用场景 |
|---|------|---------|
| `auto`（默认） | Flink 自动推断是否需要 | 大多数生产场景 |
| `none` | 强制禁用 | 确认不存在乱序，追求极致性能 |
| `force` | 强制启用 | 无法自动推断但实际存在乱序 |

```sql
-- 确认不存在乱序时，禁用以提升性能
SET 'table.exec.sink.upsert-materialize' = 'none';

-- 不确定时，使用默认 auto
SET 'table.exec.sink.upsert-materialize' = 'auto';
```

### 7.2 State TTL 设置

SinkUpsertMaterializer 的状态受 `table.exec.state.ttl` 控制：

```sql
SET 'table.exec.state.ttl' = '24h';
```

**设置建议**：
- **过短**（如几分钟）：如果 `-U` 消息延迟到达时状态已被清理，无法正确匹配，导致脏数据残留
- **过长**（如几天）：状态占用过多内存/磁盘
- **推荐**：根据业务中更新事件的最大延迟来设置，通常设为小时级别（如 12h ~ 48h）

### 7.3 从源头避免乱序

最好的解决方案是**从架构设计层面避免乱序的产生**：

**（1）确保 Shuffle Key 与 Sink 主键一致**

```sql
-- 反例：JOIN key 是 user_id，Sink 主键是 order_id → 会乱序
INSERT INTO result (order_id, city, amount)  -- PK: order_id
SELECT o.order_id, u.city, o.amount
FROM orders o JOIN users u ON o.user_id = u.user_id;

-- 优化方案：在 Sink 之前显式按 order_id repartition
-- （Flink 会自动处理，但理解这一点有助于设计）
```

**（2）避免对主键做变换**

```sql
-- 反例：将多列主键拼接为单列 → 丢失唯一性信息
INSERT INTO report (combined_key, value)  -- PK: combined_key
SELECT CONCAT(a, '_', b) AS combined_key, v AS value
FROM source GROUP BY a, b;

-- 正例：保持主键列不变
INSERT INTO report (key_a, key_b, value)  -- PK: (key_a, key_b)
SELECT a AS key_a, b AS key_b, SUM(v) AS value
FROM source GROUP BY a, b;
```

**（3）避免非确定性函数**

```sql
-- 反例：NOW() 在不同 Task 上执行时间不同，导致 -U 和 +U 行值不同
INSERT INTO result
SELECT order_id, amount, NOW() AS process_time  -- 非确定性！
FROM orders;

-- 正例：使用事件时间
INSERT INTO result
SELECT order_id, amount, event_time AS process_time  -- 确定性 ✓
FROM orders;
```

**（4）使用单并行度（适用于小数据量）**

```sql
-- 单并行度避免 Shuffle 引起的乱序
SET 'parallelism.default' = '1';
SET 'table.exec.sink.upsert-materialize' = 'none';
```

## 8. 如何诊断乱序问题

### 8.1 通过执行计划判断

```sql
EXPLAIN INSERT INTO result_table ...;
```

观察输出中是否包含 `SinkMaterializer` 节点：
- **有** → Flink 认为存在乱序风险
- **无** → Flink 认为不会乱序（或已被手动禁用）

### 8.2 通过 Web UI 监控

在 Flink Web UI 中观察 SinkUpsertMaterializer 算子的指标：

- **State Size**：如果持续增长不回收，说明有脏数据残留
- **Records In vs Records Out**：如果 Out < In，说明有消息被"吞掉"（可能是正确的去重，也可能是异常）

### 8.3 通过日志排查

当 SinkUpsertMaterializer 收到一条 `-U` 但在状态中找不到匹配行时，会输出警告日志：

```
WARN - SinkUpsertMaterializer: state has been cleared, this may cause
incorrect result...
```

出现这条日志意味着 State TTL 可能设置过短，或者存在非确定性列导致的匹配失败。

### 8.4 Debug 技巧：插入观测点

在怀疑乱序的位置插入一个中间 Kafka Sink，观察实际的消息顺序：

```sql
-- 将 JOIN 输出写入 Debug Kafka Topic
CREATE TABLE debug_sink (
    order_id BIGINT,
    city STRING,
    amount DECIMAL(10,2),
    row_kind STRING  -- 通过 METADATA 获取
) WITH (
    'connector' = 'kafka',
    'topic' = 'debug-changelog',
    'format' = 'canal-json',  -- canal-json 会保留 RowKind
    ...
);
```

## 9. 乱序规则与不变量

虽然 `-U`/`+U` 可能乱序，但乱序并非完全无规律。Flink 的实现保证了以下**不变量**：

### 9.1 同一 Upsert Key 内有序

对于同一个 upsert key 的消息，它们一定会被路由到同一个 Task，因此**同一 upsert key 内的消息不会乱序**。

```
upsert key = city 时：

city=北京 的所有消息：+I(北京,1) → -U(北京,1) → +U(北京,2) → ...
                     ↑ 这些消息一定按序到达同一个 Task

city=上海 的所有消息：+I(上海,1) → -U(上海,1) → +U(上海,2) → ...
                     ↑ 也一定按序到达同一个 Task（可能与北京不同 Task）
```

### 9.2 配对的 ADD 先于 RETRACT

对于一个特定的 key（或无 upsert key 时的全部列），`+I`/`+U`（ADD 事件）一定**先于**其配对的 `-U`/`-D`（RETRACT 事件）被产生。

但注意：这里的"先产生"不等于"先到达下游"。因为不同的 Task 产生这些消息后，通过网络传输到下游时的延迟不同。

### 9.3 乱序只发生在跨 Task 之间

同一个 Task 内部，消息严格有序。乱序**只会**在 Shuffle 导致消息经过不同 Task 时发生。

## 10. 总结与最佳实践

### 10.1 核心结论

| 问题 | 答案 |
|------|------|
| -U/+U 会乱序吗？ | **会**，在 Shuffle key 与 Sink 主键不一致时 |
| 乱序导致什么问题？ | 数据丢失、结果不一致、状态膨胀 |
| Flink 如何解决？ | SinkUpsertMaterializer（物化中间状态） |
| 如何从源头避免？ | 保持 Shuffle key 与 Sink 主键一致 |

### 10.2 最佳实践清单

1. **设计 SQL 时**：确保聚合/JOIN 的 key 与目标表主键对齐，避免对主键列做变换
2. **避免非确定性函数**：不在更新流的列中使用 `NOW()`、`UUID()`、`RAND()` 等
3. **合理设置 State TTL**：根据业务更新延迟设置，既不能太短（脏数据残留）也不能太长（状态膨胀）
4. **检查执行计划**：通过 `EXPLAIN` 确认是否引入了 SinkUpsertMaterializer
5. **性能敏感时**：如果能确认不存在乱序，手动设置 `table.exec.sink.upsert-materialize = 'none'` 避免额外开销
6. **监控状态大小**：关注 SinkUpsertMaterializer 的 State Size 指标，异常增长需要排查

### 10.3 一句话总结

> **Flink SQL 的 `-U`/`+U` 消息在分布式 Shuffle 场景下确实会乱序。Flink 通过 SinkUpsertMaterializer 在 Sink 前物化状态来解决正确性问题，但这带来了状态和性能开销。最佳策略是从 SQL 设计层面避免乱序的产生。**
