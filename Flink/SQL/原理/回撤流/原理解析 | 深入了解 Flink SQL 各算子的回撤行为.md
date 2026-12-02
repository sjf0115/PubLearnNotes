Flink SQL 的回撤流行为并非由单一机制决定，而是由**每个算子的具体实现**共同决定的。不同的算子在面对输入的 Changelog 消息时，有着截然不同的处理逻辑和输出特征。掌握每个算子的回撤行为，是理解复杂 SQL 执行计划、排查数据不一致问题的关键。

本文逐一分析 Flink SQL 中各类算子如何**产生**和**消费**回撤消息，并通过 `EXPLAIN CHANGELOG_MODE` 展示实际的 Changelog 模式推导。

## 1. Changelog Mode 基础

### 1.1 三种 Changelog Mode

每个算子的输入和输出都有一个 **Changelog Mode**，表示该流中可能出现的消息类型：

| 缩写 | 含义 | 对应 RowKind |
|------|------|-------------|
| `I` | INSERT | `+I` |
| `UB` | UPDATE_BEFORE | `-U` |
| `UA` | UPDATE_AFTER | `+U` |
| `D` | DELETE | `-D` |

常见组合：
- `[I]` → Append-Only
- `[I, UB, UA]` → Retract（有插入和更新）
- `[I, UB, UA, D]` → 完整 Retract（有插入、更新和删除）
- `[UA, D]` → Upsert

### 1.2 算子的输入/输出约束

每个算子对输入的 Changelog Mode 有要求，同时决定了输出的 Changelog Mode：

```
算子: f(input_changelog_mode) → output_changelog_mode
```

优化器会沿着算子链从上到下推导，确保每个算子的输入满足其要求。如果不满足（如 Over 窗口收到了更新流），则报错。

## 2. 无界聚合（GroupAggregate）

### 2.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 支持所有 Changelog Mode |
| 输出 Mode | `[I, UB, UA]`（Retract）或 `[UA, D]`（Upsert） |
| 是否有状态 | 是（聚合累加器 + 上次输出值） |
| 是否产生回撤 | 是（key 非首次出现时） |

### 2.2 内部逻辑

```java
// 伪代码：GroupAggregate 处理逻辑
void processElement(RowData input) {
    RowKind kind = input.getRowKind();
    Object key = extractKey(input);

    // 根据 RowKind 更新聚合状态
    if (kind == INSERT || kind == UPDATE_AFTER) {
        accumulate(key, input);   // 累加
    } else {  // UPDATE_BEFORE || DELETE
        retract(key, input);      // 撤回
    }

    // 计算新聚合结果
    Object newValue = getValue(key);
    Object lastOutput = getLastOutput(key);

    // 只在结果变化时输出
    if (!newValue.equals(lastOutput)) {
        if (lastOutput != null) {
            emit(-U, lastOutput);   // 撤回旧值
        } else {
            // 首次输出用 +I
        }
        emit(+U, newValue);         // 发送新值
        updateLastOutput(key, newValue);
    }
}
```

### 2.3 消费回撤的能力

GroupAggregate 可以正确消费上游的 `-U`/`-D` 消息：

```sql
-- 外层聚合消费内层的回撤
SELECT cnt, COUNT(*) AS city_count
FROM (
    SELECT city, COUNT(*) AS cnt FROM clicks GROUP BY city
    -- 输出: [I, UB, UA]
)
GROUP BY cnt;
-- 外层接收 [I, UB, UA]，每条消息都正确处理
```

收到 `-U (city=北京, cnt=2)` 时，外层从 `cnt=2` 的分组中减去 1。

### 2.4 示例

```sql
EXPLAIN CHANGELOG_MODE
SELECT city, COUNT(*) AS cnt FROM clicks GROUP BY city;

-- 输出：
-- GroupAggregate(groupBy=[city], select=[city, COUNT(*) AS cnt])
--   changelogMode=[I,UB,UA]
-- +- TableSourceScan(table=[[clicks]], changelogMode=[I])
```

## 3. 窗口聚合（WindowAggregate）

### 3.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 仅 `[I]`（Append-Only） |
| 输出 Mode | `[I]`（Append-Only） |
| 是否有状态 | 是（窗口内累加器） |
| 是否产生回撤 | **否** |

### 3.2 为什么不产生回撤

窗口聚合在窗口**关闭**时一次性输出最终结果，输出后窗口销毁，不会再有更新。因此结果是 Append-Only 的。

```
窗口 [10:00, 10:05)：
  收集所有事件 → 窗口关闭 → 输出 +I (window_end=10:05, city=北京, cnt=42)
  该窗口不再接收数据，结果确定性输出
```

### 3.3 不支持更新流输入

窗口聚合只接受 Append-Only 输入。如果上游是更新流，会报错：

```
TableException: Window aggregate can not accept retract/update message.
```

**原因**：窗口按事件时间分配数据，如果收到 `-U`，窗口可能已关闭（迟到数据问题），无法正确处理。

### 3.4 示例

```sql
SELECT
    window_end, city, COUNT(*) AS cnt
FROM TABLE(TUMBLE(TABLE clicks, DESCRIPTOR(ts), INTERVAL '5' MINUTE))
GROUP BY window_end, city;

-- changelogMode=[I]  ← Append-Only 输出
```

## 4. Regular JOIN

### 4.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 支持所有 Changelog Mode |
| 输出 Mode | `[I, UB, UA, D]`（完整 Retract） |
| 是否有状态 | 是（双流缓存） |
| 是否产生回撤 | 是 |

### 4.2 各 JOIN 类型的回撤差异

**INNER JOIN**：

```sql
SELECT * FROM orders o JOIN users u ON o.user_id = u.user_id;
```

- 当左流新事件到达 + 右流有匹配 → `+I`
- 当已匹配的右流记录被撤回 → `-D`（之前的 JOIN 结果失效）
- 当右流记录更新 → `-U`（旧 JOIN 结果）+ `+U`（新 JOIN 结果）

**LEFT JOIN**：

```sql
SELECT * FROM orders o LEFT JOIN users u ON o.user_id = u.user_id;
```

- 左流到达 + 右流无匹配 → `+I (order, NULL)`
- 右流随后到达匹配 → `-D (order, NULL)` + `+I (order, user)`
- 右流记录更新 → `-U (order, old_user)` + `+U (order, new_user)`

**LEFT JOIN 的"NULL 回撤"** 是最常见的回撤场景之一：先输出 NULL 填充结果，当右流数据到达后撤回并重新输出。

**RIGHT JOIN**：与 LEFT JOIN 对称。

**FULL JOIN**：

```sql
SELECT * FROM a FULL JOIN b ON a.id = b.id;
```

- 双方都可能输出 NULL 填充结果
- 回撤行为是 LEFT JOIN 和 RIGHT JOIN 的叠加
- 消息量最大

### 4.3 示例

```sql
EXPLAIN CHANGELOG_MODE
SELECT o.order_id, u.city
FROM orders o LEFT JOIN users u ON o.user_id = u.user_id;

-- Join(joinType=[LeftOuterJoin], ...)
--   changelogMode=[I,UB,UA,D]
```

## 5. Interval JOIN（时间区间 JOIN）

### 5.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 仅 `[I]`（Append-Only） |
| 输出 Mode | `[I]`（Append-Only） |
| 是否有状态 | 是（时间窗口内的缓存） |
| 是否产生回撤 | **否** |

### 5.2 为什么不产生回撤

Interval JOIN 通过时间条件限制匹配范围：

```sql
SELECT o.order_id, p.pay_amount
FROM orders o, payments p
WHERE o.order_id = p.order_id
  AND p.pay_time BETWEEN o.order_time AND o.order_time + INTERVAL '30' MINUTE;
```

- 匹配关系一旦建立就不会改变（时间条件决定性匹配）
- 过期数据自动清理，不影响已输出结果
- 因此输出是 Append-Only 的

### 5.3 限制

- 只接受 Append-Only 输入
- 必须有**事件时间**的时间条件约束

## 6. Lookup JOIN

### 6.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 支持所有 Changelog Mode |
| 输出 Mode | 与左流（驱动流）一致 |
| 是否有状态 | 通常无（直接查外部表） |
| 是否产生回撤 | **取决于左流** |

### 6.2 回撤传播规则

Lookup JOIN 本身不"产生"新的回撤，而是**透传**左流的 Changelog Mode：

- 左流是 `[I]` → 输出 `[I]`
- 左流是 `[I, UB, UA, D]` → 输出 `[I, UB, UA, D]`

```sql
-- 左流是 CDC（含 -U/+U） → Lookup JOIN 输出也含 -U/+U
SELECT o.order_id, o.amount, d.city
FROM orders_cdc o  -- [I, UB, UA, D]
JOIN dim_table FOR SYSTEM_TIME AS OF o.proc_time AS d
ON o.city_id = d.city_id;
-- 输出: [I, UB, UA, D]（与左流一致）
```

### 6.3 NDU 风险

当左流的 `-U` 触发重新查询维表时，如果维表数据已变化，就会出现 NDU 问题（参见系列文章《回撤流与非确定性更新》）。

## 7. DISTINCT / Deduplication

### 7.1 DISTINCT 的回撤行为

| 属性 | 说明 |
|------|------|
| 输入要求 | 支持所有 Changelog Mode |
| 输出 Mode | `[I, UB, UA, D]` |
| 是否产生回撤 | 是（当某个值的计数从 N→0 时产生 `-D`） |

```sql
SELECT DISTINCT city FROM clicks;
```

内部维护每个值的引用计数：
- 某 city 首次出现：计数 0→1，输出 `+I (city)`
- 再次出现：计数 1→2，不输出（已去重）
- 上游撤回一条：计数 2→1，不输出
- 上游再撤回一条：计数 1→0，输出 `-D (city)`

### 7.2 Deduplication（ROW_NUMBER = 1 去重）

```sql
SELECT * FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY event_time) AS rn
    FROM events
) WHERE rn = 1;
```

Flink 优化器识别这个模式后，使用 **Deduplication** 算子：

| 属性 | 说明 |
|------|------|
| 输入要求 | `[I]`（Append-Only） |
| 输出 Mode | `[I, UB, UA]`（保留首条/末条时） |
| 是否产生回撤 | 取决于 ORDER BY 方向 |

- `ORDER BY event_time ASC`（保留最早）：首条确定后不再变化 → `[I]`（Append-Only）
- `ORDER BY event_time DESC`（保留最新）：每次新数据到达都可能更新 → `[I, UB, UA]`

## 8. TOP-N / ROW_NUMBER

### 8.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 支持所有 Changelog Mode |
| 输出 Mode | `[I, UB, UA, D]` |
| 是否产生回撤 | **是，且可能产生级联回撤** |

### 8.2 级联回撤详解

```sql
-- TOP 3 城市
SELECT * FROM (
    SELECT city, cnt,
        ROW_NUMBER() OVER (ORDER BY cnt DESC) AS rn
    FROM city_stats  -- Retract 流
) WHERE rn <= 3;
```

当排名第 2 的城市 cnt 变化导致其掉到第 4 时：

```
输入：-U (上海, 50)  +U (上海, 30)

TOP-N 算子内部处理：
  旧排名：[北京:100, 上海:50, 广州:40]
  新排名：[北京:100, 广州:40, 深圳:35]

输出：
  -D (上海, 50, rn=2)     -- 上海被踢出 Top 3
  -U (广州, 40, rn=3)     -- 广州旧排名
  +U (广州, 40, rn=2)     -- 广州新排名（升到第 2）
  +I (深圳, 35, rn=3)     -- 深圳递补进入第 3

一条输入触发了 4 条输出 → 级联回撤
```

### 8.3 优化建议

- 尽量使用**Append-Only 输入**（窗口 TOP-N）
- 结合 Mini-Batch 降低输入更新频率
- 限制 N 的大小

## 9. UNION ALL

### 9.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | 任意（各分支可以不同） |
| 输出 Mode | 各分支 Mode 的并集 |
| 是否有状态 | 否 |
| 是否产生回撤 | **不产生，只透传** |

### 9.2 透传规则

```sql
SELECT * FROM stream_a   -- [I]
UNION ALL
SELECT * FROM stream_b;  -- [I, UB, UA]

-- 输出 Mode: [I, UB, UA]（取并集）
```

UNION ALL 不做任何处理，直接合并多个流。如果任一分支包含回撤消息，输出就包含回撤。

## 10. Over 窗口（Over Aggregate）

### 10.1 行为特征

| 属性 | 说明 |
|------|------|
| 输入要求 | **仅 `[I]`（Append-Only）** |
| 输出 Mode | `[I]`（Append-Only） |
| 是否有状态 | 是（窗口范围内的数据） |
| 是否产生回撤 | 否 |

### 10.2 为什么不支持更新流

Over 窗口为**每一行**计算一个窗口聚合值（如 `SUM(amount) OVER (PARTITION BY ... ORDER BY ... ROWS BETWEEN ...)`）。如果输入包含回撤，算子需要"修改"之前已经输出的每一行的窗口值，这在流模式下代价极高。

```sql
-- 正确：输入是 Append-Only
SELECT user_id, amount,
    SUM(amount) OVER (PARTITION BY user_id ORDER BY ts ROWS BETWEEN 5 PRECEDING AND CURRENT ROW)
FROM orders;  -- [I]

-- 错误：输入包含回撤
SELECT *,
    SUM(cnt) OVER (ORDER BY city)
FROM (SELECT city, COUNT(*) AS cnt FROM clicks GROUP BY city);
-- 报错：Over aggregate does not support consuming update changes
```

## 11. 其他算子的回撤行为

### 11.1 Filter（WHERE）

| 输入 | 输出 | 说明 |
|------|------|------|
| `[I]` | `[I]` | 透传过滤 |
| `[I,UB,UA]` | `[I,UB,UA]` | 透传过滤（-U 也需要过滤传递） |
| `[I,UB,UA,D]` | `[I,UB,UA,D]` | 透传所有类型 |

Filter 不改变 Changelog Mode，只决定哪些行通过。

**注意**：`-U` 消息也会经过 WHERE 条件判断。如果 `-U` 的值不满足条件而 `+U` 满足，下游只会收到 `+U` 而没有配对的 `-U`，这可能是正确的（新增了一行）。

### 11.2 Projection（SELECT 列投影）

| 输入 | 输出 | 说明 |
|------|------|------|
| 任意 | 与输入一致 | 不改变 Changelog Mode |

纯投影不影响回撤行为。

### 11.3 Calc（投影 + 过滤的融合）

Flink 优化器通常将 SELECT 和 WHERE 融合为一个 `Calc` 算子，行为是二者的组合。

## 12. Changelog Mode 推导实战

### 12.1 使用 EXPLAIN 查看

```sql
-- 查看完整执行计划的 Changelog Mode
EXPLAIN CHANGELOG_MODE
INSERT INTO result_sink
SELECT o.order_id, u.city, SUM(o.amount) AS total
FROM orders_cdc o
LEFT JOIN users_cdc u ON o.user_id = u.user_id
GROUP BY o.order_id, u.city;
```

### 12.2 推导过程示例

```
算子链推导：

Source(orders_cdc) → changelogMode=[I,UB,UA,D]  (CDC 源)
Source(users_cdc)  → changelogMode=[I,UB,UA,D]  (CDC 源)
       ↓
Join(LEFT) → changelogMode=[I,UB,UA,D]  (Regular JOIN 产生完整回撤)
       ↓
GroupAggregate(GROUP BY order_id, city) → changelogMode=[I,UB,UA]
       ↓
Sink(result_sink, PK=order_id) → 需要 [UA,D] 或 [I,UB,UA]
```

### 12.3 模式不兼容时的处理

当算子的输入 Mode 不满足要求时，Flink 的处理策略：

| 情况 | Flink 行为 |
|------|-----------|
| Append-Only 算子收到更新流 | **报错** |
| Upsert Sink 收到 Retract 流 | 自动转换（丢弃 -U，保留 +U） |
| Append Sink 收到更新流 | **报错** |

## 13. 总结：算子回撤行为速查表

| 算子 | 输入要求 | 输出 Mode | 产生回撤 | 消费回撤 |
|------|---------|-----------|:---:|:---:|
| Filter / Projection | 任意 | 透传输入 | 否 | 透传 |
| GroupAggregate | 任意 | [I,UB,UA] | 是 | 是 |
| Window Aggregate | [I] only | [I] | 否 | 否 |
| Regular JOIN | 任意 | [I,UB,UA,D] | 是 | 是 |
| Interval JOIN | [I] only | [I] | 否 | 否 |
| Lookup JOIN | 任意 | 透传左流 | 否 | 透传 |
| DISTINCT | 任意 | [I,UB,UA,D] | 是 | 是 |
| Deduplication (ASC) | [I] | [I] | 否 | 否 |
| Deduplication (DESC) | [I] | [I,UB,UA] | 是 | 否 |
| TOP-N | 任意 | [I,UB,UA,D] | 是 | 是 |
| Over Aggregate | [I] only | [I] | 否 | 否 |
| UNION ALL | 任意 | 各分支并集 | 否 | 透传 |

**阅读建议**：遇到具体的回撤问题时，先通过 `EXPLAIN CHANGELOG_MODE` 定位到算子链中的 Changelog Mode，再对照本表分析每个算子的行为，即可快速定位问题根源。
