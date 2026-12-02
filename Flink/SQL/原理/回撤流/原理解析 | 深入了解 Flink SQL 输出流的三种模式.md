Flink SQL 将流数据建模为动态表（Dynamic Table），SQL 查询在动态表上持续执行，产生一个不断更新的结果表。然而，最终结果必须转换回数据流才能传递给下游系统。由于流上的查询可能会更新之前已经输出的行，Flink SQL 需要在结果流中编码这些"变更"。不同的查询语义和下游系统能力，决定了 Flink SQL 如何编码这些变更 —— 这就是 **输出流的三种模式：Append、Retract 和 Upsert**。

理解这三种模式，是掌握 Flink SQL 动态表到流转换、正确选择 Sink Connector、排查数据不一致问题的关键基础。

## 1. 从动态表到流：为什么需要不同的输出模式

### 1.1 核心问题

从动态表到流之所以需要不同的输出模式，核心原因在于：动态表的变更（INSERT、UPDATE、DELETE）是复杂多样的，而下游的“流”或外部系统对这些变更的“消费能力”和“语义支持”却千差万别。输出模式，本质上就是一套编码协议，它决定了如何将动态表内部复杂的变更，翻译成下游能够正确理解和处理的流式消息。

### 1.2 三种模式概览

三种模式应对不同的“消费能力”：不同的下游场景，对“变化”的接受能力不同，这就催生了三种编码方案。

| 模式 | 编码方式 | 消息类型 | 适用场景 |
|------|---------|---------|---------|
| **Append** | 每次只追加新行 | `+I` | 结果只增不改 |
| **Retract** | 撤回旧值 + 发送新值 | `+I`, `-U`, `+U`, `-D` | 任何查询（最通用） |
| **Upsert** | 按主键覆盖写入 | `+U`, `-D` | 结果有唯一主键 |

这三种模式本质上是在**表达能力**和**传输效率**之间做不同的权衡。

## 2. Append 模式详解

### 2.1 定义与语义

Append 模式是最简单的输出模式：流中只包含 `INSERT (+I)` 消息，每条记录代表结果表中新增的一行，且**一旦输出就不再更改**。

```
时间线：
  t1 → +I (北京, 100)
  t2 → +I (上海, 200)
  t3 → +I (北京, 150)
```

这等价于说：结果表只会增长，不会修改已有行，也不会删除行。

### 2.2 适用查询类型

只有那些**不会更新已输出结果**的查询，才能产生 Append 模式的输出：

**（1）无状态操作**

```sql
-- 简单过滤：每条事件独立判断，输出后不会更改
SELECT user_id, event_type, event_time
FROM user_events
WHERE event_type = 'click';

-- 投影和转换
SELECT
    user_id,
    UPPER(city) AS city,
    amount * 0.9 AS discounted_amount
FROM orders;
```

**（2）窗口聚合**

窗口聚合在窗口关闭时一次性输出结果，输出后窗口不再接收数据，因此结果不会更改：

```sql
-- 滚动窗口聚合
SELECT
    window_start,
    window_end,
    city,
    COUNT(*) AS click_count,
    SUM(amount) AS total_amount
FROM TABLE(
    TUMBLE(TABLE orders, DESCRIPTOR(event_time), INTERVAL '1' HOUR)
)
GROUP BY window_start, window_end, city;
```

**（3）时间区间 JOIN（Interval JOIN）**

```sql
-- 时间区间 JOIN：只在时间范围内匹配，过期后不再更新
SELECT o.order_id, o.amount, p.pay_time
FROM orders o, payments p
WHERE o.order_id = p.order_id
  AND p.pay_time BETWEEN o.order_time AND o.order_time + INTERVAL '30' MINUTE;
```

**（4）UNION ALL（当所有输入都是 Append 时）**

```sql
SELECT * FROM click_events_app
UNION ALL
SELECT * FROM click_events_web;
```

### 2.3 Append 模式的 Sink

以下 Sink 只接受 Append 模式的流：

```sql
-- Kafka Sink（无主键声明时为 Append-Only）
CREATE TABLE kafka_sink (
    user_id STRING,
    city STRING,
    amount DECIMAL(10,2),
    event_time TIMESTAMP(3)
) WITH (
    'connector' = 'kafka',
    'topic' = 'output-events',
    'properties.bootstrap.servers' = 'localhost:9092',
    'format' = 'json'
);

-- 文件系统 Sink
CREATE TABLE file_sink (
    dt STRING,
    city STRING,
    total_amount DECIMAL(10,2)
) PARTITIONED BY (dt) WITH (
    'connector' = 'filesystem',
    'path' = 'hdfs:///data/output',
    'format' = 'parquet'
);
```

### 2.4 常见错误

当一个 Retract/Upsert 模式的查询试图写入 Append-Only Sink 时会报错：

```
TableException: Table sink 'kafka_sink' doesn't support consuming update
changes [...] please consider a sink that supports update/delete changes,
or rewrite your query to output append-only results.
```

**解决思路**：
- 改写查询：将无界聚合改为窗口聚合
- 换用支持 Upsert 的 Sink：如 `upsert-kafka`、JDBC Sink

### 2.5 Append 模式的优势与局限

| 优势 | 局限 |
|------|------|
| 零额外开销，无需维护"上次输出"状态 | 不支持聚合结果更新 |
| 可写入任何存储系统（文件、消息队列） | 无法表达 UPDATE 和 DELETE 语义 |
| 下游无需特殊处理 | 适用查询类型有限 |
| 天然支持 Exactly-Once（幂等追加） | - |

## 3. Retract 模式详解

### 3.1 定义与语义

提供“通用”的撤回语义。这是最通用、但可能效率较低的模式。Retract（回撤）模式通过一对消息来表达结果更新：先发送一条**撤回消息**表示旧结果作废，再发送一条**新增消息**表示新结果生效。

消息类型：
- `+I`（INSERT）：首次新增一行
- `-U`（UPDATE_BEFORE）：撤回旧值
- `+U`（UPDATE_AFTER）：发送新值
- `-D`（DELETE）：删除一行

```
时间线（按城市统计点击数）：
  t1 → +I (北京, 1)          -- 北京首次出现
  t2 → +I (上海, 1)          -- 上海首次出现
  t3 → -U (北京, 1)          -- 撤回北京旧值
       +U (北京, 2)          -- 发送北京新值
  t4 → -U (北京, 2)          -- 撤回北京旧值
       +U (北京, 3)          -- 发送北京新值
```

### 3.2 工作原理

Retract 模式的核心在于算子内部维护的**上次输出状态**：

```
算子内部状态：
┌──────────────────────────────────┐
│  key    │ 聚合值  │ 上次输出值    │
├──────────────────────────────────┤
│  北京   │   3    │     3         │
│  上海   │   1    │     1         │
└──────────────────────────────────┘

处理新事件 (北京) 时：
  1. 更新聚合值：3 → 4
  2. 比较新值与上次输出值：4 ≠ 3
  3. 发出回撤：-U (北京, 3)
  4. 发出更新：+U (北京, 4)
  5. 更新上次输出值：3 → 4
```

### 3.3 适用查询类型

Retract 模式是最通用的模式，几乎所有查询都可以使用，特别是：

**（1）无界聚合**

```sql
-- 非窗口 GROUP BY
SELECT city, COUNT(*) AS cnt, SUM(amount) AS total
FROM orders
GROUP BY city;
```

**（2）去重查询**

```sql
-- DISTINCT 去重
SELECT DISTINCT user_id, city
FROM user_events;
```

**（3）非窗口 TOP-N**

```sql
-- 实时排行榜
SELECT *
FROM (
    SELECT
        city,
        total_amount,
        ROW_NUMBER() OVER (ORDER BY total_amount DESC) AS rn
    FROM city_stats
)
WHERE rn <= 10;
```

**（4）Regular JOIN（双流 JOIN）**

```sql
-- LEFT JOIN：右流数据迟到时需要回撤 NULL 结果
SELECT o.order_id, o.amount, u.user_name
FROM orders o
LEFT JOIN users u ON o.user_id = u.user_id;
```

**（5）多级聚合**

```sql
-- 外层聚合必须消费内层的回撤消息
SELECT cnt, COUNT(*) AS city_count
FROM (
    SELECT city, COUNT(*) AS cnt
    FROM user_clicks
    GROUP BY city
)
GROUP BY cnt;
```

### 3.4 Retract 消息在多级算子链中的传播

Retract 模式的一个关键特性是它可以在算子链中**逐级传播**。下游算子在收到 `-U` 消息时，必须从自身状态中"撤销"对应的操作：

```
┌────────────────┐         ┌────────────────┐         ┌────────┐
│  Agg1(GROUP BY │  Retract│  Agg2(GROUP BY │  Retract│        │
│  city)         │────────→│  cnt)          │────────→│  Sink  │
└────────────────┘         └────────────────┘         └────────┘

Agg1 输出：                   Agg2 处理：
+I (北京, 1) ─────────→ 收到 +I → {1: 1}, 输出 +I (1, 1)
+I (上海, 1) ─────────→ 收到 +I → {1: 2}, 输出 -U (1, 1), +U (1, 2)
-U (北京, 1) ─────────→ 收到 -U → {1: 1}, 输出 -U (1, 2), +U (1, 1)
+U (北京, 2) ─────────→ 收到 +U → {1: 1, 2: 1}, 输出 +I (2, 1)
```

可以看到：
- 外层 Agg2 收到 `-U (北京, 1)` 时，从 key=1 的计数中减去 1
- 收到 `+U (北京, 2)` 时，为 key=2 的计数加 1
- 整个过程中，Agg2 的输出本身也是 Retract 模式

### 3.5 Retract 模式的状态代价

为了生成回撤消息，算子必须记住上次输出的值，这带来额外的状态开销：

| 算子 | 额外状态 | 说明 |
|------|---------|------|
| 无界聚合 | 每个 key 的上次输出值 | 与聚合状态同等大小 |
| Regular JOIN | 双方完整数据 | 需要随时发现新匹配和取消旧匹配 |
| TOP-N | 每个分区的历史排名 | 排名变化时需要回撤旧排名行 |
| DISTINCT | 每个值的出现次数 | 从 N→0 时需要发出 `-D` |

### 3.6 Retract 模式 Sink 示例

一个能消费 Retract 流的自定义 Sink 通常需要这样处理：

```sql
-- 使用 JDBC Sink（天然支持 Retract/Upsert）
CREATE TABLE jdbc_sink (
    city STRING,
    cnt BIGINT,
    PRIMARY KEY (city) NOT ENFORCED
) WITH (
    'connector' = 'jdbc',
    'url' = 'jdbc:mysql://localhost:3306/analytics',
    'table-name' = 'city_stats'
);

-- Flink 会将 -U/-D 转为 DELETE，+I/+U 转为 INSERT/UPDATE
INSERT INTO jdbc_sink
SELECT city, COUNT(*) AS cnt
FROM user_clicks
GROUP BY city;
```

## 4. Upsert 模式详解

### 4.1 定义与语义

Upsert（Update or Insert）模式要求结果流具有**唯一主键**。更新通过发送带有相同主键的新值来实现，下游系统按主键**覆盖**旧值，而不需要显式的撤回消息。这是为“高效更新”提供的优化方案。

消息类型：
- `+U`（UPSERT）：插入或更新（按主键）
- `-D`（DELETE）：按主键删除

```
时间线（按城市统计点击数，主键=city）：
  t1 → +U (北京, 1)          -- key=北京，插入
  t2 → +U (上海, 1)          -- key=上海，插入
  t3 → +U (北京, 2)          -- key=北京，覆盖旧值（无需撤回）
  t4 → +U (北京, 3)          -- key=北京，覆盖旧值（无需撤回）
```

**对比 Retract 模式**：Retract 在 t3 需要两条消息（`-U` + `+U`），Upsert 只需要一条。

### 4.2 主键推导机制

Upsert 模式的核心前提是**结果流必须有主键**。Flink SQL 优化器会自动从查询语义中推导主键：

| 查询模式 | 推导出的主键 |
|---------|------------|
| `GROUP BY city` | `city` |
| `GROUP BY city, dt` | `(city, dt)` |
| `SELECT DISTINCT user_id, city` | `(user_id, city)` |
| `ROW_NUMBER() OVER (PARTITION BY user_id ...)` + `WHERE rn=1` | `user_id` |

如果无法推导主键（如多层嵌套查询模糊了主键来源），Flink 将退回到 Retract 模式。

### 4.3 Upsert 模式的工作流程

```
算子内部处理（无需维护"上次输出值"状态）：
┌──────────────────────────────────┐
│  key    │ 聚合值                  │
├──────────────────────────────────┤
│  北京   │   3                    │
│  上海   │   1                    │
└──────────────────────────────────┘

处理新事件 (北京) 时：
  1. 更新聚合值：3 → 4
  2. 直接发出：+U (北京, 4)

下游 Sink 收到后：
  按 key=北京 覆盖写入，无论之前值是什么
```

**关键优势**：算子不需要维护"上次输出值"状态，因为下游通过主键自行覆盖。这减少了算子的状态开销。

### 4.4 Upsert-Kafka Connector

`upsert-kafka` 是 Upsert 模式最典型的 Sink Connector：

```sql
CREATE TABLE upsert_kafka_sink (
    city STRING,
    cnt BIGINT,
    total_amount DECIMAL(10,2),
    PRIMARY KEY (city) NOT ENFORCED
) WITH (
    'connector' = 'upsert-kafka',
    'topic' = 'city-aggregates',
    'properties.bootstrap.servers' = 'localhost:9092',
    'key.format' = 'json',
    'value.format' = 'json'
);

INSERT INTO upsert_kafka_sink
SELECT city, COUNT(*) AS cnt, SUM(amount) AS total_amount
FROM orders
GROUP BY city;
```

`upsert-kafka` 的语义：
- `+U` 消息：以主键为 Kafka 消息的 key，值为 value 写入
- `-D` 消息：以主键为 key，写入一条 value 为 NULL 的消息（Kafka tombstone）
- 下游消费者通过 Kafka 的日志压缩（Log Compaction）保留每个 key 的最新值

### 4.5 Upsert 模式的源端应用

Upsert 模式不仅用于 Sink，也可以作为 Source。`upsert-kafka` 作为 Source 时：

```sql
CREATE TABLE upsert_kafka_source (
    city STRING,
    cnt BIGINT,
    total_amount DECIMAL(10,2),
    PRIMARY KEY (city) NOT ENFORCED
) WITH (
    'connector' = 'upsert-kafka',
    'topic' = 'city-aggregates',
    'properties.bootstrap.servers' = 'localhost:9092',
    'key.format' = 'json',
    'value.format' = 'json'
);

-- 读取时：有 value 的消息解析为 +U，value 为 null 的消息解析为 -D
SELECT * FROM upsert_kafka_source;
```

### 4.6 Upsert 模式的局限

| 局限 | 说明 |
|------|------|
| 必须有主键 | 无法推导主键时不可用 |
| 下游必须支持按 key 覆盖 | 文件系统、普通 Kafka topic 不支持 |
| 无法表达无主键的删除 | 删除必须基于主键 |
| 中间算子链不适用 | 多级算子链中间仍需 Retract 传播 |

## 5. 三种模式的深度对比

### 5.1 消息量对比

以同一个查询 `SELECT city, COUNT(*) FROM clicks GROUP BY city` 为例，假设北京连续收到 5 个事件：

**Append 模式（不适用于此查询）**：无法表达更新。

**Retract 模式**：
```
+I (北京, 1)              -- 1条
-U (北京, 1), +U (北京, 2) -- 2条
-U (北京, 2), +U (北京, 3) -- 2条
-U (北京, 3), +U (北京, 4) -- 2条
-U (北京, 4), +U (北京, 5) -- 2条
总计：9条消息
```

**Upsert 模式**：
```
+U (北京, 1)  -- 1条
+U (北京, 2)  -- 1条
+U (北京, 3)  -- 1条
+U (北京, 4)  -- 1条
+U (北京, 5)  -- 1条
总计：5条消息
```

Upsert 模式的消息量约为 Retract 模式的 **55%**（每次更新减少一条撤回消息）。

### 5.2 状态开销对比

| 模式 | 算子需要维护的额外状态 | 说明 |
|------|---------------------|------|
| Append | 无 | 输出后不再关心 |
| Retract | 每个 key 的上次输出值 | 用于构造 `-U` 回撤消息 |
| Upsert | 无（依赖下游覆盖） | 主键语义由下游保证 |

### 5.3 对下游的要求

| 模式 | 对下游 Sink 的要求 | 典型 Sink |
|------|-------------------|----------|
| Append | 支持追加写入即可 | Kafka、文件系统、Print |
| Retract | 理解四种 RowKind，或转为 Upsert 写入 | JDBC、ES（自动转为 Upsert） |
| Upsert | 支持按主键覆盖/删除 | upsert-kafka、JDBC、Redis、HBase |

### 5.4 查询适用范围

```
                ┌────────────────────────────────────┐
                │          Retract 模式               │
                │   (所有查询都适用，最通用)            │
                │                                    │
                │     ┌──────────────────────┐       │
                │     │    Upsert 模式        │       │
                │     │  (结果有主键时适用)    │       │
                │     │                      │       │
                │     │  ┌──────────────┐    │       │
                │     │  │ Append 模式   │    │       │
                │     │  │(结果只增不改) │    │       │
                │     │  └──────────────┘    │       │
                │     └──────────────────────┘       │
                └────────────────────────────────────┘
```

这三种模式是包含关系：Append ⊂ Upsert ⊂ Retract。

## 6. Flink SQL 如何自动选择输出模式

### 6.1 优化器的推断逻辑

Flink SQL 优化器会根据查询语义和 Sink 的能力自动选择最优的输出模式：

```
1. 分析查询是否只产出 INSERT → 是 → Append 模式
2. 分析 Sink 是否声明了主键 → 是 → 尝试 Upsert 模式
3. 验证查询结果的主键是否可推导，且与 Sink 主键匹配
   → 是 → Upsert 模式
   → 否 → Retract 模式
4. 如果 Sink 不支持 Retract → 报错
```

### 6.2 通过 EXPLAIN 查看 Changelog 模式

```sql
EXPLAIN CHANGELOG_MODE
SELECT city, COUNT(*) AS cnt
FROM user_clicks
GROUP BY city;
```

输出中会显示每个算子节点的 Changelog 模式：

```
== Optimized Execution Plan ==
GroupAggregate(groupBy=[city], select=[city, COUNT(*) AS cnt], changelogMode=[I,UA,UB])
+- TableSourceScan(table=[[...user_clicks]], fields=[...], changelogMode=[I])
```

其中：
- `changelogMode=[I]` → Append
- `changelogMode=[I,UA,UB]` → Retract
- `changelogMode=[UA,D]` → Upsert

### 6.3 Sink 端的模式协商

当查询产出 Retract 流但 Sink 声明了主键时，Flink 会自动将 Retract 转换为 Upsert：

```sql
-- 查询产出 Retract 流
-- 但 Sink 声明了 PRIMARY KEY (city)
-- Flink 自动转换：-U/+U pair → 单条 +U
CREATE TABLE mysql_sink (
    city STRING,
    cnt BIGINT,
    PRIMARY KEY (city) NOT ENFORCED
) WITH (
    'connector' = 'jdbc',
    'url' = 'jdbc:mysql://...',
    'table-name' = 'city_stats'
);

-- 写入时，Flink 将 -U 丢弃，只发送 +U（因为 MySQL 用 UPSERT 语义写入）
INSERT INTO mysql_sink
SELECT city, COUNT(*) AS cnt
FROM user_clicks
GROUP BY city;
```

## 7. 实战场景选型指南

### 7.1 场景一：实时数据入湖

```sql
-- 需求：将实时事件流写入 HDFS/S3
-- 特征：只追加，不更新
-- 选择：Append 模式

-- 方案：使用窗口聚合（产出 Append 流）
INSERT INTO hdfs_sink
SELECT
    window_end,
    city,
    COUNT(*) AS cnt,
    SUM(amount) AS total
FROM TABLE(
    TUMBLE(TABLE orders, DESCRIPTOR(event_time), INTERVAL '5' MINUTE)
)
GROUP BY window_end, city;
```

### 7.2 场景二：实时大屏/指标看板

```sql
-- 需求：实时展示各城市最新统计值
-- 特征：需要更新已有值，有明确主键
-- 选择：Upsert 模式

INSERT INTO redis_sink  -- 主键: city
SELECT city, COUNT(*) AS cnt, SUM(amount) AS total
FROM orders
GROUP BY city;
```

### 7.3 场景三：实时数据同步/ETL

```sql
-- 需求：将 CDC 变更同步到下游，支持 INSERT/UPDATE/DELETE
-- 特征：完整的 Changelog 语义
-- 选择：Retract 或 Upsert 模式

-- 源表（CDC）
CREATE TABLE source_orders (
    order_id BIGINT,
    status STRING,
    amount DECIMAL(10,2),
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);

-- 目标表（JDBC）
CREATE TABLE target_orders (
    order_id BIGINT,
    status STRING,
    amount DECIMAL(10,2),
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH ('connector' = 'jdbc', ...);

-- 完整同步，保留所有变更语义
INSERT INTO target_orders
SELECT * FROM source_orders;
```

### 7.4 场景四：多级聚合 + 最终写出

```sql
-- 需求：先按 city 聚合，再按 cnt 分布统计
-- 特征：中间层是 Retract，最终可以用 Upsert
-- 关键：中间层的 Retract 传播不可避免

INSERT INTO final_sink  -- 主键: cnt_range
SELECT
    CASE
        WHEN cnt < 10 THEN '0-9'
        WHEN cnt < 100 THEN '10-99'
        ELSE '100+'
    END AS cnt_range,
    COUNT(*) AS city_count
FROM (
    SELECT city, COUNT(*) AS cnt
    FROM user_clicks
    GROUP BY city
)
GROUP BY
    CASE
        WHEN cnt < 10 THEN '0-9'
        WHEN cnt < 100 THEN '10-99'
        ELSE '100+'
    END;
```

## 8. 模式转换与兼容性

### 8.1 从 Retract 到 Upsert 的自动转换

当 Sink 定义了主键且查询结果可以推导出相同的主键时，Flink 自动进行模式转换：

```
上游算子输出（Retract）：     Sink 写入（Upsert）：
  -U (北京, 2)       ──→       丢弃（Sink 用新值覆盖）
  +U (北京, 3)       ──→       UPSERT (北京, 3)
```

转换条件：
1. Sink 声明了 `PRIMARY KEY`
2. 查询结果中可推导出的主键与 Sink 主键一致
3. Sink Connector 支持 Upsert 语义

### 8.2 主键不匹配时的问题

```sql
-- 查询按 city 聚合（主键是 city）
-- 但 Sink 声明的主键是 (city, dt)
CREATE TABLE sink_table (
    city STRING,
    dt STRING,
    cnt BIGINT,
    PRIMARY KEY (city, dt) NOT ENFORCED  -- 主键包含 dt，但查询结果中无 dt
) WITH (...);

-- 这种情况 Flink 无法使用 Upsert 模式
-- 因为查询结果的主键（city）无法覆盖 Sink 主键（city, dt）
```

### 8.3 DataStream API 中的转换

在 DataStream API 中操作 Retract/Upsert 流时：

```java
// Table → DataStream 转换
// Retract 模式
DataStream<Row> retractStream = tableEnv.toChangelogStream(resultTable);
// 每条 Row 带有 RowKind 标记

// 如果确认是 Append 模式
DataStream<Row> appendStream = tableEnv.toDataStream(resultTable);
// 只接受 INSERT 消息，收到 UPDATE/DELETE 会抛异常
```

## 9. 性能优化策略

### 9.1 选择合适模式以减少开销

| 场景 | 推荐模式 | 原因 |
|------|---------|------|
| 下游支持按 key 写入 | Upsert | 消息量少 50%，算子状态更小 |
| 下游只支持追加 | 改写为 Append 查询 | 避免模式不匹配 |
| 多级算子链 | 中间 Retract + 最终 Upsert | Retract 保证中间正确性 |

### 9.2 Mini-Batch 减少消息量

无论 Retract 还是 Upsert 模式，Mini-Batch 都能显著减少输出消息量：

```sql
SET 'table.exec.mini-batch.enabled' = 'true';
SET 'table.exec.mini-batch.allow-latency' = '5s';
SET 'table.exec.mini-batch.size' = '5000';
```

效果对比：

```
不启用 Mini-Batch（Retract 模式，5个事件）：
  +I(北京,1), -U(北京,1)+U(北京,2), -U(北京,2)+U(北京,3), ... → 9条消息

启用 Mini-Batch（5s窗口攒批）：
  +I(北京,5) → 1条消息
```

### 9.3 避免"回撤风暴"

在多级聚合和 TOP-N 场景中，一条回撤消息可能触发下游的级联回撤，造成"回撤风暴"：

```sql
-- 反例：三级嵌套聚合，回撤逐级放大
SELECT category, avg_cnt, COUNT(*) AS city_count
FROM (
    SELECT category, city, COUNT(*) AS avg_cnt  -- 第一级：回撤
    FROM events
    GROUP BY category, city
)
GROUP BY category, avg_cnt;  -- 第二级：消费回撤 + 产生回撤

-- 优化：减少聚合层级，或在中间层使用窗口
```

## 10. 总结

| 维度 | Append | Retract | Upsert |
|------|--------|---------|--------|
| 消息类型 | `+I` | `+I, -U, +U, -D` | `+U, -D` |
| 主键要求 | 不需要 | 不需要 | 必须 |
| 每次更新消息数 | N/A | 2条 | 1条 |
| 算子额外状态 | 无 | 上次输出值 | 无 |
| 下游要求 | 支持追加 | 理解 RowKind | 支持按 key 覆盖 |
| 适用查询 | 过滤、窗口聚合 | 所有查询 | 有主键的查询 |
| 典型 Sink | Kafka、文件 | JDBC（自动转 Upsert） | upsert-kafka、Redis |

**选型决策树：**

1. 查询结果是否只增不改？ → **Append 模式**
2. 查询结果有主键且下游支持按 key 写入？ → **Upsert 模式**
3. 其他情况 → **Retract 模式**

掌握这三种模式的本质区别和适用场景，是用好 Flink SQL 进行流式数据处理的基础。在实际生产中，优先考虑能否用 Append 模式（最简单高效），其次选择 Upsert 模式（消息量少），最后才使用 Retract 模式（最通用但开销最大）。
