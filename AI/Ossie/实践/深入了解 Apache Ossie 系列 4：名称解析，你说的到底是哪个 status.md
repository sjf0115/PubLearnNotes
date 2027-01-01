---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/"
sourceTitle: "Apache Ossie Name Resolution: Which Status Did You Mean?"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

我完全可以写出一个语法完全正确的 `status` 表达式，但仍然给分析人员错误答案。 一个账号已被封禁（suspended）的客户，照样可以有一笔已支付（paid）的订单。按"客户的当前状态"过滤，和按"订单下单时的状态"过滤，回答的根本是两个不同的问题。Apache Ossie 为这两个字段提供了不同的位置。你在哪里编写表达式，决定了如何引用它们。

> 下面的例子使用未发布的 `0.3.0.dev0` 核心规范

## 1. 一个在结账后账号状态发生变化的客户

假设有两个客户：客户 7 已被封禁，客户 9 还处于活跃状态。订单 81 属于客户 7，状态为已支付；订单 82 属于客户 9，状态为待支付。刻意让每个状态值都不同。如果有两个活跃客户和两笔已完成订单，错误表达式可能看起来也是对的。

```mermaid
graph LR
    A["订单 81<br/>客户 7 已支付"] --> B["客户 7<br/>当前已封禁"] --> C["问题<br/>该看哪个 status？"]
```

> *图 1：把两条记录摆在一起读*

数仓在 `orders` 中以 `o_id`、`c_id` 和 `status` 存储这些列，在 `customers` 中以 `c_id` 和 `status` 存储。下面的模型为两个数据集都定义了 `id` 和 `status` 字段。关联关系使用每笔订单中代表购买方的 `buyer` 字段。

```yaml
version: 0.3.0.dev0
name: fulfillment
datasets:
  - name: orders
    source: shop.orders
    fields:
      - name: id
        expression: {sql: o_id}
      - name: buyer
        expression: {sql: c_id}
      - name: status
        expression: {sql: status}
    metrics:
      - name: order_count
        expression: {sql: COUNT(id)}
  - name: customers
    source: shop.customers
    fields:
      - name: id
        expression: {sql: c_id}
      - name: status
        expression: {sql: status}
relationships:
  - name: buyer_account
    from: orders
    to: customers
    from_columns: [buyer]
    to_columns: [id]
    cardinality: ManyToOne
metrics:
  - name: buyers
    expression: {sql: "COUNT(DISTINCT orders.buyer)"}
```

## 2. 为什么 `status` 引用的是它自己？

在字段定义内部，`expression.sql: status` 读取的是源列。该表达式创建的公开字段也可以命名为 `status`。你可以将公开字段重命名为 `payment_status`，而不改变底层表中的列。但是模型中其他引用该字段的表达式必须跟随重命名。

```mermaid
graph LR
    A["存储的列<br/>status"] --> B["公开的字段<br/>payment_status"] --> C["模型内引用<br/>orders.payment_status"]
```

> *图 2：跟着一次字段改名走完全程*

即便内部名字保持不变，我也会给这两个字段各起一个不同的展示名。BI 工具可以把"支付状态"和"账号状态"并排显示。选择过滤条件的人无需打开 YAML，也应该能看出二者的区别。

## 3. 指标能看到什么？

`order_count` 指标位于 `orders` 内部。在这个指标表达式中，使用 `COUNT(id)` 统计已声明订单 `id` 字段的非空值。也可以通过 `source.o_id` 访问物理名 `o_id`。而模型作用域指标则要用带限定的字段名，比如 `orders.id`。要是换成 `orders.o_id`，名称解析规则会直接判它失败，因为这个数据集从未暴露过叫 `o_id` 的声明字段。

```mermaid
graph LR
    A["字段表达式<br/>o_id"] --> B["数据集指标<br/>COUNT(id)"] --> C["模型指标<br/>COUNT(orders.id)"]
```

> *图 3：同一个订单号，三种引用方式*

JSON Schema 校验器只能确认你的表达式里放的是一串字符串，它对 `COUNT(orders.o_id)` 这种错误照样放行。想抓住这类错误，得用语义校验器去解析引用，或者在支持该修订版本的读取器中编译表达式。建议在合法示例旁边刻意留一个非法示例，这样可以判断工具是真正解析表达式，还是仅仅把它当作文本存储。

## 4. join 键应该怎么解析？

在 `orders` 中解析 `buyer`，在 `customers` 中解析 `id`。如果把第一项改成 `id`，会形成一个语法上看似合理的关联 JOIN：用订单编号匹配客户编号。由于名称都存在，即使是解析器也可能接受这个错误的业务键。

```sql
WITH orders(o_id, c_id, status) AS (
  VALUES (81, 7, 'paid'), (82, 9, 'pending')
), 
customers(c_id, status) AS (
  VALUES (7, 'suspended'), (9, 'active')
)
SELECT o.o_id, o.status AS payment_status, c.status AS account_status
FROM orders o 
LEFT JOIN customers c 
ON o.c_id = c.c_id
ORDER BY o.o_id;
```

```mermaid
graph LR
    A["正确的键<br/>81 找到客户 7"] --> B["错误的键<br/>81 谁也匹配不上"] --> C["对照检查<br/>两个账号状态都要看"]
```

> *图 4：检查 join 的结果*

把 join 条件换成 `o.o_id = c.c_id` 再跑一遍：两个 account_status 全变成了 null，而左连接照样返回两行。这就是为什么在评审关联关系时，我会检查实际状态值。行数为 2，可能掩盖了样例中所有客户都未匹配的问题。






Ossie 模型三层名称：
- **源列**：由数据集所引用的表、视图或者是 `source` 中查询。如果数据源是度量关系（measure relation），它的部分列属于度量值；这类列 **只能由数据集维度的指标在 `AGG` 内部引用**。
- **数据集字段**：在数据集的 `fields` 中显式声明的字段。每个字段都基于该数据集的源列来定义，逻辑上和视图的 `SELECT` 列表一样：只能引用 `FROM` 子句对应的列。数据集字段就是这个数据集对外的公开接口。
- **指标**：分为数据集级指标（`datasets[].metrics`）和模型级指标(`metrics`)，二者都基于数据集字段定义。数据集级指标还可以直接使用本数据集的源列，写法为 `source.column`，并可以通过 `AGG(source.measure)` 对源度量列做聚合计算。

除了数据集自己的字段、数据集级指标，外部不能穿透数据集直接访问源列。数据集没有声明字段时，主键、关联、模型级指标都无法引用它。

| 名称出现位置 | 指向对象 |
|---|---|
| 字段 `expression` | 同数据集源列，且不能是度量列 |
| `primary_key`、`unique_keys` | 同数据集字段 |
| `relationships.from_columns` | `from` 数据集字段 |
| `relationships.to_columns` | `to` 数据集字段 |
| 数据集级指标表达式 | 无限定：本数据集字段；`source.column`：源列；`AGG` 内：源度量 `source.measure` |
| 模型级指标表达式 | `dataset.field`：指定数据集字段；`AGG` 内：数据集级指标 `dataset.metric` |

示例：数据集把源列 `o_totalprice` 包装成字段 `total_amount`：
```
datasets:
  - name: orders
    source: sales.public.orders   # 源列：o_orderkey, o_custkey, o_totalprice, total_cents
    primary_key: [order_id]       # 字段名，不是 o_orderkey
    fields:
      - name: order_id
        expression:
          sql: o_orderkey
      - name: customer_id
        expression:
          sql: o_custkey
      - name: total_amount
        expression:
          sql: o_totalprice
      - name: total_usd
        expression:
          sql: total_cents / 100.0

relationships:
  - name: orders_to_customers
    from: orders
    to: customers
    from_columns: [customer_id]   # orders 的字段，不是 o_custkey
    to_columns: [id]              # customers 的字段

metrics:
  - name: total_revenue
    expression:
      sql: SUM(orders.total_usd)   # 字段，不是源列
```

下面这些写法非法：
- `SUM(orders.o_totalprice)`、`from_columns: [o_custkey]`：它们是源列，不是暴露字段。
- 模型级指标写 `SUM(total_usd)`：模型级指标必须带数据集限定。
- 数据集指标写 `SUM(o_totalprice)`：裸名称必须指向字段，要写 `SUM(source.o_totalprice)`。

如果字段和源列同名：字段表达式内部该名字指向源列；其余位置指向字段。数据集级指标仍然可以用 `source.amount` 访问源列。

直接面向源表生成 SQL 的消费方，需要把字段引用替换成字段表达式，`source.column` 替换成原始列。例如 `SUM(orders.total_amount)` 编译为 `SUM(o_totalprice)`；`AGG(source.total_revenue)` 编译为 `AGG(total_revenue)`。

当前版本不支持：
- 字段表达式引用其他字段（同数据集或跨数据集）
- 指标引用另一个指标（模型级指标通过 `AGG(dataset.metric)` 除外）
- 把另一个数据集作为 `source`

未来版本可能增加这些能力。