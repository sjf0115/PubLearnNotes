---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/"
sourceTitle: "Apache Ossie Name Resolution: Which Status Did You Mean?"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

# Apache Ossie 名称解析：你说的到底是哪个 status？

我完全可能写出一个合法无误的 status 表达式，却照样给分析师错的回答。一个账号已被封禁（suspended）的客户，照样可以有一笔已支付（paid）的订单。按"客户的当前状态"过滤，和按"订单下单时的状态"过滤，回答的根本是两个不同的问题。

Apache Ossie 给这两个字段各自独立的地址。你把表达式写在哪一层，就决定了你该如何指称它们。下面的例子使用未发布的 `0.3.0.dev0` 核心规范，即文末链接的那个修订版。

## 一个在结账后账号状态变了的客户

先摆两个客户：客户 7 已被封禁，客户 9 处于活跃。订单 81 属于客户 7，状态是 paid；订单 82 属于客户 9，状态是 pending。每个 status 的值都刻意互不相同——要是数值撞了车（比如恰好两个活跃客户、两笔已完成订单），错误的表达式也可能碰巧算对。

```mermaid
graph LR
    A["订单 81<br/>客户 7 已支付"] --> B["客户 7<br/>当前已封禁"] --> C["问题<br/>该看哪个 status？"]
```

*图 1：把两条记录摆在一起读*

数仓里，orders 表存的是 `o_id`、`c_id`、`status` 三列，customers 表存的是 `c_id`、`status` 两列。下面这份模型给两个数据集都起了 `id` 和 `status` 这样的公开字段名。关系用的字段，是订单上代表买家的哪一个。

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

## 为什么 status 会"指到自己头上"？

在字段定义内部，`expression.sql: status` 读的是源列。这个表达式产出的公开字段，名字也可以叫 `status`。你可以把公开字段改名成 `payment_status`，而底层表的列纹丝不动。但模型里其它地方引用这个字段的表达式，就必须跟着改名走。

```mermaid
graph LR
    A["存储的列<br/>status"] --> B["发布的字段<br/>payment_status"] --> C["模型内引用<br/>orders.payment_status"]
```

*图 2：跟着一次字段改名走完全程*

即便内部名字保持不变，我也会给这两个字段各起一个不同的展示名。BI 工具可以把"支付状态"和"账号状态"并排显示——选过滤条件的人，不该被迫打开 YAML 才能看出两者区别。

## 一个指标到底能"看见"什么？

`order_count` 指标住在 orders 里面。它的表达式中，`COUNT(id)` 数的是那个已声明的订单字段的非空值。物理名 `o_id` 在这个位置是可以通过 `source.o_id` 访问的。而模型级指标则要用带限定的字段名，比如 `orders.id`。要是换成 `orders.o_id`，名称解析规则会直接判它失败——因为这个数据集从未暴露过叫 `o_id` 的字段。

```mermaid
graph LR
    A["字段表达式<br/>o_id"] --> B["数据集指标<br/>COUNT(id)"] --> C["模型指标<br/>COUNT(orders.id)"]
```

*图 3：同一个订单号，三种引用方式*

JSON Schema 校验器只能确认你的表达式里放的是一串字符串——它对 `COUNT(orders.o_id)` 这种错误照样放行。想抓住这类错误，得用语义校验器去解析引用，或者在支持该修订版的读取方里把表达式编译一遍。建议在合法示例旁边刻意留一个非法示例，好检验你的工具是不是只把表达式当文本存了下来。

## join 键应该怎么解析？

`buyer` 要在 orders 内部解析，`id` 要在 customers 内部解析。如果把关系的第一项改成 `id`，你会得到一条"语法上完全说得通"的订单号对客号的关系——两个名字都存在，所以连解析器都可能接受这个错误的业务键。

```sql
WITH orders(o_id, c_id, status) AS (
  VALUES (81, 7, 'paid'), (82, 9, 'pending')
), customers(c_id, status) AS (
  VALUES (7, 'suspended'), (9, 'active')
)
SELECT o.o_id, o.status AS payment_status, c.status AS account_status
FROM orders o LEFT JOIN customers c ON o.c_id = c.c_id
ORDER BY o.o_id;
```

```mermaid
graph LR
    A["正确的键<br/>81 找到客户 7"] --> B["错误的键<br/>81 谁也匹配不上"] --> C["对照检查<br/>两个账号状态都要看"]
```

*图 4：检查 join 的结果*

把 join 条件换成 `o.o_id = c.c_id` 再跑一遍：两个 account_status 全变成了 null，而左连接照样返回两行。这就是为什么我在评审关系时一定要看真实的 status 值——"两行"这个行数，完全可能掩盖一个把样例里所有客户都弄丢了的模型。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [名称解析规则](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#name-resolution)
- [指标该放哪里？Apache Ossie 中的数据集作用域 vs 模型作用域](https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/)
- [Apache Ossie Relationships: How Join Cardinality Can Double-Count Revenue](https://www.dremio.com/blog/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue/)

## 相关阅读

- [Apache Ossie 数据集的 source：表、视图，还是 SQL 查询？](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
