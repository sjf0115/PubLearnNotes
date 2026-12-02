在前面的文章中，我们分析了回撤流消息乱序导致数据不一致的问题。乱序是"物理层面"的正确性威胁，而本文要讨论的**非确定性更新（Non-Deterministic Update, NDU）**则是"逻辑层面"的正确性威胁 —— 它从根本上破坏了回撤消息的**对偶性**，使得 `-U` 和 `+I` 在内容上不再匹配，导致下游算子和 Sink 无法正确处理回撤。

NDU 问题比乱序更加隐蔽：乱序问题至少在消息内容上是正确的（只是到达顺序不对），而 NDU 问题中消息内容本身就是"错误"的。这使得它更难被发现，一旦出现往往表现为状态持续膨胀、数据莫名丢失等"慢性病"。

## 1. 回撤的对偶性：正确性的基石

### 1.1 什么是对偶性

回撤流的核心契约是：**`-U` 消息的内容必须与之前发出的 `+I`/`+U` 消息完全一致**。

```
正常情况（对偶性成立）：
  t1: +I (order_id=1, city=北京, amount=100)     -- 插入
  t2: -U (order_id=1, city=北京, amount=100)     -- 撤回（内容与 t1 完全一致）
      +U (order_id=1, city=上海, amount=100)     -- 更新
```

下游算子收到 `-U` 时，在状态中查找与之"内容匹配"的行并删除。如果找不到匹配行，就无法正确完成撤回操作。

### 1.2 对偶性被破坏时会发生什么

```
异常情况（对偶性被破坏）：
  t1: +I (order_id=1, process_time='2024-01-01 10:00:00', amount=100)
  t2: -U (order_id=1, process_time='2024-01-01 10:00:05', amount=100)  -- process_time 变了！
      +U (order_id=1, process_time='2024-01-01 10:00:05', amount=200)
```

此时 `-U` 的内容与 `+I` **不匹配**（process_time 不同），下游状态中找不到对应的行，回撤失败。后果：
- 旧数据无法被清理 → **状态膨胀**
- 下游看到的结果包含了本该被撤回的旧数据 → **结果不准确**
- SinkUpsertMaterializer 打印 "state is cleared" 警告 → **数据丢失**

## 2. 非确定性的三大来源

### 2.1 非确定性函数

最常见的 NDU 来源是在 SELECT 列表中使用了**非确定性函数**：

| 函数 | 问题 | 说明 |
|------|------|------|
| `NOW()` / `CURRENT_TIMESTAMP` | 每次执行返回不同时间 | 回撤时时间已变 |
| `UUID()` | 每次生成不同值 | 回撤时 UUID 不同 |
| `RAND()` / `RANDOM()` | 每次生成不同随机数 | 无法复现 |
| `UNIX_TIMESTAMP()` | 无参调用时返回当前时间戳 | 同 NOW() |
| `PROCTIME()` | 处理时间 | 本质同 NOW() |

**典型错误示例**：

```sql
-- 错误！NOW() 是非确定性函数
INSERT INTO result_sink
SELECT
    user_id,
    city,
    COUNT(*) AS cnt,
    NOW() AS update_time     -- 每次聚合值更新时，update_time 都不同
FROM user_clicks
GROUP BY user_id, city;
```

**对偶性分析**：

```
t1: +I (user_id=1, city=北京, cnt=1, update_time='10:00:00')
t2: -U (user_id=1, city=北京, cnt=1, update_time='10:00:05')  -- update_time 变了！
    +U (user_id=1, city=北京, cnt=2, update_time='10:00:05')

下游状态中有：(user_id=1, city=北京, cnt=1, update_time='10:00:00')
收到的 -U 是：  (user_id=1, city=北京, cnt=1, update_time='10:00:05')
→ 无法匹配！旧行无法被删除
```

### 2.2 CDC 元数据字段

CDC Source 提供的元数据字段（如操作类型）本身就是非确定性的：

```sql
CREATE TABLE orders_cdc (
    order_id BIGINT,
    amount DECIMAL(10,2),
    op_type STRING METADATA FROM 'meta.op_type',  -- INSERT/UPDATE/DELETE
    PRIMARY KEY (order_id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);
```

当源表发生 UPDATE 时，Flink CDC 产生的 Changelog：

```
+I (order_id=1, amount=100, op_type='INSERT')    -- 首次插入时 op_type='INSERT'
-U (order_id=1, amount=100, op_type='UPDATE')    -- 更新时 op_type='UPDATE'！
+U (order_id=1, amount=200, op_type='UPDATE')
```

`+I` 的 op_type 是 `'INSERT'`，而 `-U` 的 op_type 是 `'UPDATE'` —— 对偶性被破坏。

### 2.3 Lookup 维表 JOIN

Lookup JOIN 中，维表数据可能在两次查询之间发生变化：

```sql
SELECT o.order_id, o.amount, d.discount_rate
FROM orders o
JOIN discount_config FOR SYSTEM_TIME AS OF o.proc_time AS d
ON o.level = d.level;
```

**场景**：

```
t1: 订单 order_id=1 到达，level=VIP，查维表 → discount_rate=0.8
    输出：+I (order_id=1, amount=100, discount_rate=0.8)

t2: 维表中 VIP 的 discount_rate 从 0.8 改为 0.9

t3: 订单 order_id=1 的 amount 更新（CDC UPDATE）
    Flink 需要发出 -U：
    重新查维表 → discount_rate=0.9（已变！）
    -U (order_id=1, amount=100, discount_rate=0.9)  -- discount_rate 与 +I 不同！
    +U (order_id=1, amount=200, discount_rate=0.9)
```

`+I` 时 discount_rate=0.8，`-U` 时 discount_rate=0.9，对偶性被破坏。

## 3. NDU 问题的危害

### 3.1 SinkUpsertMaterializer 状态膨胀

当 SinkUpsertMaterializer 收到一条 `-U` 但无法在状态中找到匹配行时：
- 它不会删除任何行（因为找不到匹配）
- 之前的 `+I` 行永远留在状态中
- 随着数据持续流入，状态只增不减

**最终后果**：State 持续增长 → 内存/RocksDB 压力增大 → OOM 或性能严重退化。

### 3.2 数据丢失

在某些配置下，SinkUpsertMaterializer 匹配失败后会输出一条 warning 并跳过该事件：

```
The state is cleared because of state ttl. This will result in incorrect result.
```

实际上这不一定是 TTL 清理导致的，而是 NDU 破坏了对偶性。被跳过的事件可能导致下游丢失数据。

### 3.3 下游结果不一致

如果没有 SinkUpsertMaterializer（直接写入 Upsert Sink），NDU 可能导致：
- 多级聚合时，外层算子收到"伪造"的 `-U`，从错误的分组中减去了值
- 最终统计结果出现负数或异常偏大的值

## 4. Flink 的 NDU 检测机制

### 4.1 非确定性更新检测策略

从 Flink 1.16 开始（[FLINK-27849](https://issues.apache.org/jira/browse/FLINK-27849)），引入了 NDU 检测功能：

```sql
-- 开启 NDU 检测（推荐在生产中开启）
SET 'table.optimizer.non-deterministic-update.strategy' = 'TRY_RESOLVE';
```

| 策略值 | 行为 |
|--------|------|
| `IGNORE`（默认） | 不做检测，兼容旧行为 |
| `TRY_RESOLVE` | 检测 NDU 风险，尝试自动修复；无法修复时报错 |

### 4.2 检测原理：StreamNonDeterministicUpdatePlanVisitor

Flink 在生成物理执行计划时，通过 `StreamNonDeterministicUpdatePlanVisitor` 遍历算子树，检查以下条件：

```
检测流程：
1. Sink 是否是 Append-Only？
   └─ 是 → 安全，跳过（Append 流没有 -U）
   └─ 否 → 继续检测 ↓

2. Sink 是否有主键？
   └─ 否 → 可能有问题，但无法处理 → 跳过
   └─ 是 → 继续检测 ↓

3. 从 Sink 向上回溯，检查每个算子的输出列中是否包含非确定性表达式
   └─ 发现 NOW()/UUID()/RAND() → 报错
   └─ 发现 CDC 元数据列（随操作类型变化） → 报错
   └─ 发现 Lookup JOIN 的外部列 → 尝试添加物化

4. 检查是否存在 "非确定性列参与了 key 或条件"
   └─ 是 → 报错，无法自动修复
   └─ 否 → 可能可以通过物化修复
```

### 4.3 检测报错示例

**非确定性函数**：

```
org.apache.flink.table.api.TableException:
The column(s): [update_time] referenced by Sink 'result_table' have
non-deterministic expressions: [NOW()], which may cause wrong result
or unexpected error on downstream operators.
```

**CDC 元数据列**：

```
org.apache.flink.table.api.TableException:
The metadata column(s): 'op_type' in cdc source may cause wrong result
or error on downstream operators, please consider removing these columns
or converting them to regular columns.
```

### 4.4 自动修复：Lookup JOIN 物化

对于 Lookup JOIN 导致的 NDU，Flink 1.16+ 可以自动添加物化层：

**原理**：
- 对于 `+I` / `+U`（插入/更新）：正常查询外部维表
- 对于 `-U` / `-D`（撤回/删除）：**不再查询维表**，而是从内部状态中取出之前缓存的值

```
┌────────────┐     ┌───────────────────────┐     ┌────────────┐
│  CDC Source │────►│  Lookup JOIN          │────►│  下游算子   │
└────────────┘     │  + Materialization    │     └────────────┘
                   │                       │
                   │  +I/+U → 查维表       │
                   │  -U/-D → 查内部缓存   │
                   └───────────────────────┘
```

**代价**：每条 `+I`/`+U` 数据的维表查询结果都需要存入 State，带来额外的状态存储开销。

**限制**：目前只支持**同步 Lookup JOIN**，不支持异步模式。

## 5. 实战：如何发现和修复 NDU 问题

### 5.1 发现 NDU 问题的信号

| 信号 | 说明 |
|------|------|
| 日志中出现 "state is cleared" 警告 | SinkUpsertMaterializer 匹配失败 |
| SinkUpsertMaterializer 状态持续增长 | 旧行无法被匹配删除 |
| 下游数据莫名丢失或偏少 | -U 被跳过 |
| 多级聚合出现负数 | 错误的回撤传播 |
| 开启 TRY_RESOLVE 后作业启动报错 | Flink 检测到 NDU 风险 |

### 5.2 修复方案一：移除非确定性列

**最简单也最推荐的方案**：从查询中去掉引起非确定性的列。

```sql
-- 错误：使用 NOW() 作为更新时间
SELECT user_id, COUNT(*) AS cnt, NOW() AS update_time
FROM clicks GROUP BY user_id;

-- 修复方案1：使用事件时间代替处理时间
SELECT user_id, COUNT(*) AS cnt, MAX(event_time) AS update_time
FROM clicks GROUP BY user_id;

-- 修复方案2：完全移除非确定性列
SELECT user_id, COUNT(*) AS cnt
FROM clicks GROUP BY user_id;
```

### 5.3 修复方案二：移除 CDC 元数据字段

```sql
-- 错误：包含了 op_type 元数据
CREATE TABLE source (
    id BIGINT,
    name STRING,
    op_type STRING METADATA FROM 'meta.op_type',  -- 导致 NDU！
    PRIMARY KEY (id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);

-- 修复：移除元数据字段
CREATE TABLE source (
    id BIGINT,
    name STRING,
    PRIMARY KEY (id) NOT ENFORCED
) WITH ('connector' = 'mysql-cdc', ...);
```

如果确实需要操作类型信息，可以考虑：
- 将其作为**计算列**独立处理，不参与后续 JOIN/聚合
- 在 Append-Only 的分支中使用（Append 流不产生回撤，不受影响）

### 5.4 修复方案三：开启 Lookup JOIN 物化

```sql
-- 开启 NDU 检测和自动修复
SET 'table.optimizer.non-deterministic-update.strategy' = 'TRY_RESOLVE';

-- Flink 会自动为 Lookup JOIN 添加物化层
-- 无需修改 SQL，但需要接受额外的状态开销
SELECT o.order_id, o.amount, d.discount_rate
FROM orders o
JOIN discount_config FOR SYSTEM_TIME AS OF o.proc_time AS d
ON o.level = d.level;
```

### 5.5 修复方案四：改用 Append-Only 输出

如果业务允许，将查询改为 Append-Only 模式可以彻底避免 NDU 问题：

```sql
-- Append-Only：窗口聚合不产生回撤
SELECT
    window_end,
    user_id,
    COUNT(*) AS cnt,
    NOW() AS process_time  -- 在 Append 模式中，NOW() 不会导致 NDU
FROM TABLE(
    TUMBLE(TABLE clicks, DESCRIPTOR(event_time), INTERVAL '5' MINUTE)
)
GROUP BY window_end, user_id;
```

**原理**：Append 模式下只有 `+I` 消息，没有 `-U`，因此不存在"对偶匹配"的问题。

### 5.6 修复方案五：在 Sink 端使用 Upsert 语义

如果下游 Sink 支持按主键 Upsert，且不经过 SinkUpsertMaterializer：

```sql
-- 确保 GROUP BY key 与 Sink 主键一致
-- 这样不会触发 SinkUpsertMaterializer，非确定性列不影响匹配
CREATE TABLE result (
    user_id BIGINT,
    cnt BIGINT,
    update_time TIMESTAMP(3),
    PRIMARY KEY (user_id) NOT ENFORCED
) WITH ('connector' = 'upsert-kafka', ...);

-- GROUP BY user_id → Upsert key = user_id → 与 Sink 主键一致
-- 不触发 SinkUpsertMaterializer，NOW() 不会导致匹配问题
INSERT INTO result
SELECT user_id, COUNT(*) AS cnt, NOW() AS update_time
FROM clicks GROUP BY user_id;
```

**注意**：这只在"不触发 SinkUpsertMaterializer"的条件下有效。如果 Upsert key 与 Sink 主键不一致，仍然会有问题。

## 6. NDU 与乱序问题的关系

### 6.1 两者的区别

| 维度 | 乱序问题 | NDU 问题 |
|------|---------|---------|
| 问题层面 | 物理层（消息到达顺序） | 逻辑层（消息内容不匹配） |
| 根本原因 | 分布式 Shuffle | 非确定性表达式 |
| 消息内容 | 正确，只是顺序错误 | 内容本身不一致 |
| 解决思路 | 物化排序（SinkUpsertMaterializer） | 消除非确定性 |
| 自动检测 | 优化器推断 Upsert Key | NDU Visitor 检测 |

### 6.2 两者的叠加效应

在实际生产中，乱序和 NDU 可能同时存在，造成更复杂的问题：

```sql
-- 同时存在两个问题：
-- 1. JOIN key (user_id) ≠ Sink 主键 (order_id) → 可能乱序
-- 2. NOW() 是非确定性函数 → NDU
INSERT INTO result  -- PK: order_id
SELECT o.order_id, u.city, o.amount, NOW() AS ts
FROM orders o JOIN users u ON o.user_id = u.user_id;
```

此时即使 SinkUpsertMaterializer 解决了乱序问题，NDU 仍然会导致匹配失败。**必须同时解决两个问题**。

### 6.3 统一解决思路

```
问题诊断流程：

1. 查询是否产生更新流？
   └─ 否 → 无问题
   └─ 是 → 继续 ↓

2. 是否存在 NDU？（非确定性函数/元数据/变化的维表）
   └─ 是 → 先修复 NDU（移除非确定性列或开启物化）
   └─ 否 → 继续 ↓

3. Upsert key 是否与 Sink 主键一致？
   └─ 否 → Flink 自动添加 SinkUpsertMaterializer
   └─ 是 → 无乱序风险

原则：先解决 NDU，再解决乱序
```

## 7. 深入理解：为什么分离的 -U/+U 设计容易受 NDU 影响

### 7.1 为什么 Flink 不用复合 UPDATE 事件

读者可能会问：如果 Flink 使用一个包含 (old_value, new_value) 的复合 UPDATE 事件，是不是就不会有 NDU 问题了？

**答案是：在分布式 Shuffle 场景下，复合事件也必须被拆分。**

```sql
-- 假设 GROUP BY city，city 从"北京"变为"上海"
-- 复合事件：UPDATE (old: city=北京,cnt=1) → (new: city=上海,cnt=1)

-- 在 Shuffle 时，old 和 new 的 key 不同：
-- old 需要发给 city=北京 所在的 Task（减去旧值）
-- new 需要发给 city=上海 所在的 Task（加上新值）
-- → 必须拆分为两条独立消息
```

因此，拆分为 `-U` + `+U` 是分布式环境下的必然选择。而一旦拆分，就依赖于"内容匹配"来配对，NDU 就成了潜在风险。

### 7.2 确定性的本质要求

回撤流正确运作的前提：

> **对于同一条数据，无论何时、在哪个 Task 上计算，只要输入相同，输出就必须完全相同。**

任何违反这个原则的表达式都是 NDU 的来源。

## 8. 生产环境建议

### 8.1 上线前检查清单

| 检查项 | 方法 |
|--------|------|
| 是否使用了 NOW()/UUID()/RAND() | 搜索 SQL 中的非确定性函数 |
| 是否使用了 CDC 元数据字段 | 检查 METADATA FROM 声明 |
| 是否有 Lookup JOIN + 更新流 | 检查维表是否会变化 |
| 是否开启了 TRY_RESOLVE | 确认 NDU 检测已开启 |
| 非确定性列是否参与了后续的 JOIN/聚合 | 分析数据流向 |

### 8.2 推荐配置

```sql
-- 生产环境推荐开启 NDU 检测
SET 'table.optimizer.non-deterministic-update.strategy' = 'TRY_RESOLVE';

-- 合理的 State TTL（与 NDU 物化配合）
SET 'table.exec.state.ttl' = '24h';
```

### 8.3 安全使用非确定性函数的场景

并非所有使用 NOW() 的场景都有问题。以下情况是安全的：

| 场景 | 原因 |
|------|------|
| Append-Only 查询中使用 | 没有 -U 消息，无需匹配 |
| Upsert key = Sink 主键且无 SinkUpsertMaterializer | 不需要按全列匹配 |
| 仅用于 Sink 的非 key 列（直接覆盖） | 按主键 Upsert 时非 key 列不参与匹配 |
| 用在 WHERE 条件中过滤 Append 流 | 不影响 Changelog 消息的配对 |

## 9. 总结

| 维度 | 说明 |
|------|------|
| 问题本质 | 非确定性表达式破坏了 -U 与 +I 的对偶性 |
| 三大来源 | 非确定性函数、CDC 元数据、变化的维表 |
| 主要危害 | 状态膨胀、数据丢失、结果不一致 |
| 检测机制 | `table.optimizer.non-deterministic-update.strategy = 'TRY_RESOLVE'` |
| 修复手段 | 移除非确定性列 / 开启物化 / 改用 Append 模式 / 对齐 Key |
| 核心原则 | 更新流中的所有列，无论何时计算，同一输入必须产生同一输出 |

> **一句话总结**：回撤流依赖消息内容的"完全匹配"来配对 +I 和 -U。任何导致"同一行在不同时刻算出不同值"的因素，都会破坏这种匹配关系，这就是 NDU 问题的本质。生产中务必开启 `TRY_RESOLVE` 检测，从源头消除非确定性。
