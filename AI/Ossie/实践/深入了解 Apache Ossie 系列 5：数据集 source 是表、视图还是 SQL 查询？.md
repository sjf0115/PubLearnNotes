---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/"
sourceTitle: "Apache Ossie Dataset Sources: Table, View, or SQL Query"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

orders 数据集有三行，其中一行是已取消。那么当一个分析师打开这个数据集时，该看到两行还是三行？在 Apache Ossie 里写下第一个指标之前，你得先决定：这个问题由谁来答。想让消费方自己决定哪些订单该被统计时，就用表；当业务已经达成一致，数据集必须排除已取消订单时，用一个受治理的视图；而当还想先试试水一个规则时，再决定是否请人来维护成视图时，一段查询字符串就能帮上忙。

## 从一个"选择会产生影响"的 source 开始

下面这段是给一个临时（scratch）数据库准备的小型 SQL 夹具。把语句在一个空的 schema 里跑一遍。两笔已支付订单加起来值 65；如果把那笔已取消的订单也算进去，总额就变成 165。这个差值大到足以在预览里一眼看穿。

```sql
CREATE TABLE orders_raw AS
SELECT * FROM (VALUES
  (1, 'paid', 40),
  (2, 'canceled', 100),
  (3, 'paid', 25)
) AS t(order_id, order_status, amount);
CREATE VIEW paid_orders AS
SELECT order_id, order_status, amount
FROM orders_raw WHERE order_status = 'paid';
```

```mermaid
graph LR
    A["原始订单<br/>3 行 合计 165"] --> B["已支付订单<br/>2 行 合计 65"] --> C["差额<br/>订单 2 占了 100"]
```

*图 1：让粒度保持可见*

我使用的是下面锁定的、尚未发布的 Apache Ossie `0.3.0.dev0` 核心规范。这种结构化的表引用是一个开发期特性；较早的消费方可能只接受字符串。在你改动一个正在工作的文件之前，先确认你的读者（消费方）支持哪个版本。

## 模型什么时候该直接指向一张表？

这份文档会把每一笔订单的 amount 都暴露出来。把它放到一个临时会话里试试——在那里，不带限定名的名字会解析到这个夹具。字段表达式读取 source 的一列，指标则读取你声明的那个字段。

```yaml
version: 0.3.0.dev0
name: checkout
datasets:
  - name: orders
    source:
      kind: table
      identifier: [orders_raw]
    fields:
      - name: amount
        expression: {sql: amount}
    metrics:
      - name: order_value
        expression: {sql: SUM(amount)}
```

预期结果是 165。如果读取方返回的是 65，就去找有没有保存过的过滤条件或行级策略；在改动指标之前，先核对你的会话究竟解析到了哪张表。另一个 schema 里可能存在一张同名表，而它对"已完成订单"的定义却不同。

```mermaid
graph LR
    A["物理关系<br/>orders_raw"] --> B["逻辑数据集<br/>orders"] --> C["数据集指标<br/>order_value"]
```

*图 2：同一个计算，三个名字*

用多段式标识符时，每一个条目就是一个名字。`[sales, public, orders_raw]` 包含三段；`[sales, "public.orders_raw"]` 包含两段——写在某个条目内部的、字面意义上的点，会留在那个名字里。规范把前导各位置的含义留给了消费方。请务必确认你的工具是如何解读它的 catalog 和 schema 的。

## 改用视图会有什么变化？

把 source 块替换成下面这段片段即可。字段和指标可以原样不动——视图已经替你选好了哪些订单能进入聚合。

```yaml
source:
  kind: table
  identifier: [paid_orders]
```

结构化的表形式同样能命名视图。支持这一形式的消费方，能按标识符解析出这个关系。于是预期总额变成了 65。在分发这个版本之前，我会把暴露出的指标改名为 `paid_order_value`——因为一个打开指标选择器的读者，有权利知道那笔已取消订单发生了什么。

```mermaid
graph LR
    A["物理表<br/>由报表作者<br/>决定选哪些行"] --> B["共享视图<br/>由视图所有者<br/>修改 SQL"] --> C["内嵌查询<br/>由模型维护者<br/>编辑文本"]
```

*图 3：过滤条件的变更由谁负责？*

如果你的团队会在 Dremio 里构建虚拟数据集（virtual dataset），那就检查一下视图 SQL，并在一个全新的会话里测试读取方的访问权限。拿到这份 Ossie 文档的人，仍然需要在目标环境里拥有对该视图的访问权——文件里的一个名字，无法在那里把视图重建出来。

## 什么时候值得一用 SQL 字符串？

针对一个能识别 SQL 字符串的消费方，做一次短平快的实验时，可以把同一个 source 换成这个表达式。

```yaml
source: "SELECT order_id, order_status, amount FROM orders_raw WHERE order_status = 'paid'"
```

这份草稿把字符串的解释权交给了消费工具。有些读取方也许会照着查询文本，去字面查找一张以此命名的表；而一次 schema 校验并不能替你断定这一点。让工具把它实际发出的 SQL、或它试图定位的那个关系展示给你看。

```mermaid
graph LR
    A["原始表<br/>预期 165"] --> B["视图<br/>预期 65"] --> C["SQL 字符串<br/>若支持则预期 65"]
```

*图 4：跑一遍接收方的检查*

在把文件交出去之前，我会再加一笔 status 为 null 的第四订单。一个显式的等值判断，仍然只会选出已支付订单；可如果哪位同事把规则改写成"除已知取消外全都算"，那些状态未知的订单就可能被区别对待。把 Finance 期望的结果写清楚——这个决定，通常会比"选表、选视图还是选查询"的最初抉择活得更久。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [数据集 source 规则](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#source)
- [在 Apache Ossie 中编写可移植的 SQL 表达式](https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/)
- [用 YAML 构建你的第一个 Apache Ossie 语义模型](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)

## 相关阅读

- [Apache Ossie 名称解析：你说的到底是哪个 status？](https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/)
