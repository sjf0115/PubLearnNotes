---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/"
sourceTitle: "Apache Ossie vs. a Semantic Layer: What Travels with a Model?"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

# Apache Ossie vs 语义层：交接一份模型，究竟有什么能跟着走？

向两个团队询问"净收入"，你可能从**同一张** Iceberg 表拿到两个不同的数字。一个团队在原始订单下单那天扣退款；另一个团队在退款实际处理那天扣。我会先让这两个团队就"报告日期算哪天"达成一致，再考虑把任何一种定义写进共享文件。

Apache Ossie（孵化中）给团队提供的是一个交换语义定义的通用格式。而语义层做的是另一件事：接住一个业务度量的请求、解析它的含义、并协助产出结果。你可以用 Ossie 去传达"我如何定义收入"——但"哪些日期该进这份报告"，仍然得有人来拍板。

## 我能把什么东西交到另一个团队手上？

设想一个每订单一行的数据源，源负责人会在那一行上更新退款金额。我们想要"收入归属到下单日期、并计入该订单后续所有退款"的口径。下面是用未发布的 `0.3.0.dev0` 规范（修订版 `de8a508`）写的一个小模型。采纳这个形态之前，先拿你的导入器对一下这个修订版——开发期的格式还会变。

```yaml
version: 0.3.0.dev0
name: shop
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: ordered_on
        expression: {sql: order_date}
      - name: net_amount
        expression: {sql: "gross - COALESCE(refund, 0)"}
metrics:
  - name: net_revenue
    expression: {sql: "SUM(orders.net_amount)"}
```

```mermaid
graph LR
    A["源<br/>gross 100<br/>refund 15"] --> B["字段<br/>net_amount 等于 85"] --> C["指标<br/>对入选订单求和"]
```

*图 1：跟着一个定义在模型里走一遍*

接收方能看到源引用、字段名和计算方式。这份模型还对 null 做了一个决策：缺失的退款按零计，缺失的 gross 则仍会让净金额为 null。在导入任何东西之前，请让接收团队把这两种情形各解释一遍。

## 语义层仍然要做什么？

消费这份文档的工具，得在自己的环境里找到 `sales.public.orders`；得理解那段 SQL 表达式；得应用请求的分组、选好需要的 join、再把查询发给引擎；引擎还得有读数据的凭证。这每一步，都可能因部署而异。

```mermaid
graph LR
    A["阅读者<br/>选定订单月份"] --> B["语义层<br/>解析指标含义"] --> C["引擎<br/>读取有权限的行"]
```

*图 2：追踪一次"一月销售额"请求*

如果你用 Dremio 查询 Iceberg，可以直接对着表（或一个受治理的视图）用 SQL 搭一份参照结果。记得用下游工具将要使用的同一身份、同一快照。这样一来，即便下游应用对这种开发期格式根本没有原生导入器，你手上仍然有一份可对照的答案。

```sql
SELECT order_date, SUM(gross - COALESCE(refund, 0)) AS net_revenue
FROM sales.public.orders
GROUP BY order_date
ORDER BY order_date;
```

## 一笔退款，改写了上个月的答案

给订单 41 设下单日期 1 月 31 日、gross 100、退款 15 记录在 2 月 2 日；给订单 42 设 2 月 1 日、gross 60、无退款。在退款入账之后再查询——上面那份模型会给出：一月 85、二月 60。

```mermaid
graph LR
    A["按下单日期<br/>一月 85 二月 60"] --> B["按资金动账<br/>一月 100 二月 45"] --> C["两月合计<br/>两种口径都是 145"]
```

*图 3：同一笔退款的两种归期*

一份现金流水报表则会把这笔退款认在二月。要做那个口径，你需要一个独立的交易日期——光凭当前的退款金额，是倒推不出日期的。这就是为什么我会把**两个月度答案**连同文件一起交出去：只核对 145 这个总数，两种实现都能"过关"。

## 交接清单里该有什么？

- 发出模型及其确切的 schema 修订版；列明接收工具需要支持的表达式方言。
- 指明每个环境下，各 source 分别映射到哪张物理表或视图；附上比对所用的日期和快照。
- 附上那两笔示例订单和逐月预期值；请接收方用一个能同时看到两行的身份来跑这个测试。
- 换一个受限账号再跑一遍；确认即便有人手打字段名，引擎执行的仍是预期的策略。

```mermaid
graph LR
    A["定义<br/>检查导入后的表达式"] --> B["结果<br/>逐月比对两个答案"] --> C["访问<br/>以受限用户重跑"]
```

*图 4：检查接收工具*

只要这个指标还存在，我就会把这组退款示例一直跟在模型旁边。下次财务再问"一月怎么到二月就变了"，团队可以直接指出下单日期、退款、以及那笔把调整落回一月的计算。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [关系语义（Relational semantics）](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/relational_semantics.md)
- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Governing Apache Ossie Semantic Models in Apache Polaris: APIs, Privileges, and Scope](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)

## 相关阅读

- [Apache Ossie 数据集的 source：表、视图，还是 SQL 查询？](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
