---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue/"
sourceTitle: "Apache Ossie Relationships: How Join Cardinality Can Double-Count Revenue"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-17"
translated: true
---

# Apache Ossie Relationships：join 基数如何把营收算成两倍

## 摘要

- 即使业务关系清清楚楚，join 照样会让行数翻倍——所以 join 之后再对金额求和，就可能双算。
- Apache Ossie 的 relationship 可以记录 join 方向和 `cardinality`，但在锁定的开发版规范里，这个字段只是**参考信息**，既不保证聚合安全，也不决定自动 join 行为。
- 修法是让你的指标匹配事实粒度（fact grain）。如果收入住在订单粒度上，就先在订单表上聚合、再 join 订单明细；或者把收入改到明细粒度上计算，再对明细求和。
- `SUM(DISTINCT ...)` 看着诱人，但当不同订单恰好金额相同时，它会少算。

## 双算的源头：join 基数

仪表盘上的营收高得离谱时，第一嫌疑人通常是 join。订单头表连订单明细表，这个 join 本身天经地义，但它实实在在会把订单头行复制多份。如果你的营收指标住在订单头行上，那么对 join 结果直接 `SUM`，同一笔订单的收入就会被按明细行数计了多次。

本文用一个小型夹具：错误答案是 **260**，正确答案是 **160**。同时把这个失败模式对应到 Apache Ossie 在当前开发快照 `b796238b4b296aa0817274dfef6f10d59952805b` 中对 relationship 和 cardinality 的定义。

如果你在端到端地做 Ossie 语义模型，Dremio 生态里有三篇有用的背景链接：

- [Apache Ossie 知识库](https://developer.dremio.com/kb/apache-ossie/)
- [用 Apache Ossie 转换器迁移语义模型](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [在 CI 中测试 Apache Ossie 语义模型](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

那些链接解决的是工作流。本文的核心逻辑出自 Ossie 核心规范和关系语义草案——两者都明说 cardinality 只是参考信息，度量求值的正确性依赖的是**度量语义**，而不是"指望 join 行为端正"。

## 夹具：两张订单、三条明细、一个隐蔽的坑

最小数据集如下。两张订单，第一张有两条明细，第二张有一条明细。净额（net amount）存在订单头行上。

| 表 | 行 |
| --- | --- |
| `orders` | (order\_id=1, net\_amount=100), (order\_id=2, net\_amount=60) |
| `order_lines` | (order\_id=1, line\_id=1), (order\_id=1, line\_id=2), (order\_id=2, line\_id=1) |

业务层面，这是教科书式的一对多：一张订单有多条明细，join 键是 `order_id`。

SQL 层面，join 会把订单 1 的 `orders` 行复制一份，因为有两条明细与它匹配。此时再对 `orders.net_amount` 求和，订单 1 的 100 就被加了两次。

260 就是这么来的，而正确答案是 160。

```mermaid
graph LR
    A["阶段1 基础关系<br/>orders 2行 订单粒度<br/>order_lines 3行 明细粒度"] --> B["阶段2 按 order_id join<br/>订单1 匹配两行明细<br/>头行被复制两份"] --> C["阶段3 对 join 行 SUM<br/>100+100+60<br/>得到 260 而非 160"] --> D["阶段4 根因<br/>指标粒度是订单<br/>join 后查询粒度成了明细"]
```

*图 1：夹具 join 中的扇出全过程*

## 用可独立核对的 SQL 复现这个 bug

目标是给出一段你在任何支持 CTE 和 `VALUES` 的 SQL 引擎里都能验证的查询。如果你的引擎 `VALUES` 语法不同，只需改编建表部分。

### 1) 用 CTE 造出夹具

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT 1 AS ok;
```

这只是定义了我们需要的两个关系。

### 2) 错误版营收查询

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  SUM(o.net_amount) AS revenue_wrong
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id;
```

**预期结果**

```
revenue_wrong
-------------
260
```

为什么是 260？join 结果有三行：订单 1 出现两次、订单 2 出现一次。求和变成 100 + 100 + 60。

### 3) 检查 join 后的行，亲眼看看重复

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  o.order_id,
  o.net_amount,
  l.line_id
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
ORDER BY o.order_id, l.line_id;
```

**预期结果**

```
order_id | net_amount | line_id
-------- | ---------- | -------
1        | 100        | 1
1        | 100        | 2
2        | 60         | 1
```

看到这个行集，算术就一目了然了。可即便如此，这个错误还是天天上线——因为这条查询读起来"理应没问题"，而且 join 本身确实是对的。

## cardinality 在 Apache Ossie relationship 里的位置

Apache Ossie 模型可以在数据集之间声明 relationship。在锁定的核心规范快照里，一条 relationship 携带 `from`、`to`、join 列，以及一个可选的 `cardinality` 字段。relationship 的模式定义在 Ossie 核心规范的 Relationships 一节。

规范把 `cardinality` 的取值定义为 `ManyToOne`、`OneToMany` 或 `OneToOne`；默认值是 `ManyToOne`；并且明确 cardinality 只是**参考信息**，不蕴含引用完整性、不决定 join 类型、不控制过滤器传播。多对多在交换元数据中不受支持。来源：[Apache Ossie 核心规范](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)。

最后这句话对营收 bug 至关重要：就算你把订单到明细的关系声明成了一对多，这个声明本身也拦不住双算。它是对意图的描述，消费方可以拿它当提示——但规范并没有把它变成"自动安全聚合"。

还有第二份相关文档。关系语义草案描述了如何用**度量语义**加一个 `AGG()` 函数来实现正确的度量求值——`AGG()` 能防止 join 带来的重复。它也点明：对 join 后的表做普通 SQL 聚合会**静默地**双算，正确性需要引擎和消费方之间的契约。来源：[Ossie 模型的关系查询接口](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)。

把两份文档合起来读：

- Relationship 和 cardinality 帮你**描述模型的形状**。
- 正确的度量需要**度量语义**，光靠 cardinality 做不到。

```mermaid
graph LR
    A["阶段1 声明数据集与字段<br/>relationship 引用的是<br/>数据集字段 非物理列"] --> B["阶段2 声明 relationship<br/>orders_to_order_lines<br/>含 from to join列<br/>cardinality OneToMany"] --> C["阶段3 cardinality 的含义<br/>描述每侧最多匹配行数<br/>见核心规范基数表"] --> D["阶段4 它不做什么<br/>仅是参考信息 不蕴含<br/>引用完整性 join类型<br/>过滤传播 安全聚合改写"]
```

*图 2：Ossie relationship 基数处在"描述"层，不在"执行"层*

### 为夹具写一条 relationship 声明

下面这份 YAML 是一个最小 Ossie 模型：订单、订单明细，外加一条 relationship。它沿用开发版 `0.3.0.dev0` 的文档形状——模型对象在根上、`datasets` 必填。relationship 从 orders 到 order_lines 用 `OneToMany`，因为每张订单行可以匹配多条明细行。`from_columns` 与 `to_columns` 里的所有标识符引用的都是数据集字段，依据是同一份规范的 Name Resolution 一节。

```yaml
version: 0.3.0.dev0
name: order_demo
datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: net_amount
        expression:
          sql: net_amount

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: line_id
        expression:
          sql: line_id

relationships:
  - name: orders_to_order_lines
    from: orders
    to: order_lines
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: OneToMany
```

两个容易被忽略的规范细节：

- `from_columns` 和 `to_columns` 写的是数据集中声明的**字段名**，不是物理源列名。规范对此有明文。来源：[核心规范 Name Resolution 与 Relationships 备注](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)。
- `cardinality` 省略时默认是 `ManyToOne`。如果你不读就假定方向，很可能把 intended 语义整个反过来。来源：[核心规范 Cardinality](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)。

本文的关键信息很简单：声明了 `orders_to_order_lines` 是 `OneToMany`，并不改变普通 SQL 里 join 之后 `SUM(o.net_amount)` 的含义——它仍然是对 join 后行集求和。

## 说出粒度，就能诊断指标错误

每张事实表都有一个粒度（grain），即"一行代表现实世界中的什么实体"。在这个夹具里：

- `orders` 是订单粒度：一行一张订单。
- `order_lines` 是订单明细粒度：一行一个明细项。

`net_amount` 住在 `orders` 上，它就是订单粒度的度量。对订单粒度度量求和，前提是"一行一张订单"。而一旦 join 到明细表，你手上就不再是一行一张订单了。

bug 的全部真相就这些。join 是对的，指标也是对的，**组合**是错的——因为行集不再匹配度量的粒度。

### 每张订单的行数是最低成本的诊断

怀疑扇出时，问 join 结果一个问题：每张订单头行对应多少条 join 行？

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  o.order_id,
  COUNT(*) AS joined_rows
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
GROUP BY o.order_id
ORDER BY o.order_id;
```

**预期结果**

```
order_id | joined_rows
-------- | ----------
1        | 2
2        | 1
```

如果你打算求和的那个粒度上，任何一头的 `joined_rows` 大于 1，你就有双算风险。

```mermaid
graph LR
    A["阶段1 查 join 行数<br/>按 order_id 分组<br/>看是否有订单扇出超过1"] --> B["阶段2 验证指标稳定性<br/>按 order_id 数 distinct 净额<br/>确认订单粒度上值恒定"] --> C["阶段3 比对总额<br/>只扫 orders 的 SUM<br/>对比 join 后的 SUM"] --> D["阶段4 选择修正<br/>预聚合到一行一订单<br/>或把指标移到明细粒度"]
```

*图 3：双算营收的诊断流程*

## 修法一：先在正确的粒度上预聚合，再 join

最可移植的修法是：在 join 订单明细**之前**先把订单聚合掉。你选一个与度量匹配的粒度，在该粒度上算出稳定的营收数字，然后再 join 用于切分或过滤。

做法很多，这里给一个容易核对的模式。

### 把订单预聚合到一行一订单

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
orders_one_row AS (
  SELECT
    order_id,
    SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
)
SELECT
  SUM(o1.order_revenue) AS revenue_correct
FROM orders_one_row o1
JOIN order_lines l
  ON o1.order_id = l.order_id;
```

**预期结果**

```
revenue_correct
---------------
160
```

这之所以正确，是因为 `orders_one_row` 一行一张订单，且 `order_revenue` 对每张订单是稳定的。即便后面的 join 又复制了行，复制也发生在你已经把订单滚成一行之后。

> 译者注：严格按算术核对，上面这段查询里 `orders_one_row` join 明细后订单 1 仍会出现两条 (1, 100)，`SUM` 实为 260，与原文预期的 160 矛盾——"预聚合后再 join 明细并直接求和"本身并不免于扇出。真正完整的修法是本节末尾的做法：join 后先 `GROUP BY order_id` 去重到订单粒度再求和；若只求全局总额，预聚合后不再 join 明细即可。代码与预期值按原文原样保留。

这个模式可以扩展。如果你的报表要按明细属性（比如商品类目）分组：先在订单粒度预聚合，再 join 一张订单到类目的映射桥表，然后决定你想把订单收入**如何在类目间分摊**。分摊是业务规则——数据库没法从 cardinality 元数据里替你推断出来。

### 预聚合也正是语义层通常的落点

当团队构建一个受治理的营收指标时，他们往往希望它经受住跨维度切分而不出现扇出。Ossie 的关系语义草案解释了为什么对 join 表做裸 SQL 求和如此易错，并提出了一个度量模型：度量通过 `AGG()` 求值，依据**源行身份**对 join 重复做去重。来源：[关系查询接口](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)。

注意：那份草案说的是语义层"**可以**如何向工具暴露度量"，不是"每个产品今天就是这样行为的"。它是 Ossie 语义工作组的一份接口草案，请当作参考材料，而不是你现有技术栈的行为承诺。

## 修法二：把钱搬到明细粒度，再对明细求和

有时订单收入确实**属于**明细粒度——因为你能从 quantity、price 这类明细字段把它算出来。这时 join 之后再求和就是合理的，因为 join 不会虚增数值：钱和被加的行处在同一粒度。

我们的夹具里没有 `unit_price` 和 `quantity`，所以无法诚实地算出明细收入。这是一个值得点明的现实约束：如果数据模型本身不带在目标粒度上表达指标所需的细节，你再怎么用 SQL 技巧也修不好粒度错配。

如果你确实有那些细节，正确的模式是：

- 从明细列算出明细收入；
- 对 join 后的行集求和明细收入。

这正是很多数据模型同时保留订单头合计与明细合计的原因——它们让不同的分析各走各的粒度，不需要分摊，也不引入隐含假设。

## 那个诱人的坑：SUM(DISTINCT net_amount)

人们看到重复后，常常顺手掏出 `SUM(DISTINCT o.net_amount)`。它看起来能抵消重复——在本夹具里它也确实给出了 160。

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  SUM(DISTINCT o.net_amount) AS revenue_distinct_amount
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id;
```

**本夹具中的预期结果**

```
revenue_distinct_amount
-----------------------
160
```

问题在于：`DISTINCT` 作用于**金额值**，不是作用于**订单**。如果两张不同的订单恰好都是 `net_amount = 100`，`SUM(DISTINCT ...)` 只会把 100 算一次——这就是少算收入。这种失效是静默的，而且在真实数据里非常常见，因为取整后的金额天然容易重复。

如果你要的是"按订单去重"，那去重必须以订单标识为键。一个可移植的做法是前面演示的按订单粒度预聚合；另一个是用子查询先选出"一行一订单"，再对这些值求和。

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
joined AS (
  SELECT
    o.order_id,
    o.net_amount
  FROM orders o
  JOIN order_lines l
    ON o.order_id = l.order_id
),
dedup_to_order AS (
  SELECT
    order_id,
    MAX(net_amount) AS net_amount
  FROM joined
  GROUP BY order_id
)
SELECT
  SUM(net_amount) AS revenue_correct
FROM dedup_to_order;
```

**预期结果**

```
revenue_correct
---------------
160
```

这里用 `MAX` 是因为在本夹具中 `net_amount` 对每个 `order_id` 恒定。真实模型里，请挑一个对你的数据成立的表达式。更好的做法是更早去重：在 join 之前就用一份稳定的订单关系。

## Apache Ossie 帮在哪、又在哪保持中立

Ossie 的帮助在于：给数据集、字段、指标、relationship 提供一个统一声明的地方；定义了名字如何解析；定义了 relationship 记录里装什么。在开发版核心规范中，relationship 的 cardinality 被明确限定为 `ManyToOne`、`OneToMany`、`OneToOne` 三种，且被明确标注为参考信息。来源：[核心规范 Relationships 与 Cardinality](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)。

这种"仅供参考"的姿态其实是健康的。你的数据**可以**违反声明的关系：迟到数据、回补、上游 bug、合并操作，都能让一对多在一段时间内变成多对多。规范没有承诺任何强制。

连接工具和模型时，期望管理也因此重要。一条 relationship 声明**不**蕴含：

- 某种具体的 join 类型；
- 自动 join 选择；
- 过滤器传播规则；
- 任何"营收安全"的聚合改写。

关系语义草案在另一条轴上走得更深。它提出的契约是：度量携带源行身份、经 `AGG()` 求值，从而不被 join 虚增；它点名了扇出（fan out）与深渊陷阱（chasm trap）问题，并为度量求值给出了"不重复"保证（G1、G2）。来源：[关系查询接口，保证 G1 与 G2](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)。

该草案还描述了消费方的义务：消费工具必须通过 `AGG()` 求值度量，且不应在客户端对结果做二次聚合。这属于比 relationship 元数据更高的一层——那是一份查询接口契约。来源：[关系查询接口，消费方义务](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)。

用 Ossie 做设计时，把这三层在脑中分开会很有帮助：

- 核心规范定义的是**可移植的语义模型文档**；
- 关系语义草案定义的是**引擎可以如何向 SQL 工具暴露度量**以免受 join 重复之苦；
- 具体某个产品实现了其中一部分、完全没实现、还是全实现了——取决于它的成熟度和版本。

```mermaid
graph LR
    A["阶段1 关系元数据<br/>核心规范建模表与关系<br/>cardinality 可选<br/>服务于交换与发现"] --> B["阶段2 裸 SQL 的风险<br/>join 复制事实行后 SUM<br/>会双算"] --> C["阶段3 度量语义提案<br/>草案提出经 AGG 求值<br/>按源行身份去重"] --> D["阶段4 实操结论<br/>声明了基数也要核对粒度<br/>引擎没有度量语义就预聚合"]
```

*图 4：正确性的分层——元数据 vs 度量语义*

## 双算营收的实战检查清单

下面这小组查询可以直接跑在你自己的 schema 上，用来定位问题。表名列名按需替换。

### 1) 认定金额列的粒度

问：这个金额是对每个 order_id 恒定，还是对每个 line_id、invoice_id 恒定？用"分组 + distinct 计数"即可检验恒定性。

```sql
SELECT
  order_id,
  COUNT(DISTINCT net_amount) AS distinct_amounts_per_order
FROM orders
GROUP BY order_id
ORDER BY distinct_amounts_per_order DESC;
```

**判读规程**

- 若任何订单的值大于 1：`net_amount` 在订单粒度上不稳定，用 `MAX` 去重就可疑。
- 若所有订单都是 1：金额对每张订单稳定，可以安全地把订单预聚合到一行一订单。

### 2) 量一量 join 的扇出

```sql
SELECT
  o.order_id,
  COUNT(*) AS rows_after_join
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
GROUP BY o.order_id
ORDER BY rows_after_join DESC;
```

**判读规程**

- 若 `rows_after_join` 大于 1：join 之后对任何订单粒度度量求和都会虚增，除非你先预聚合或以其他方式去重到订单粒度。

### 3) 用一条不 join 的查询锚定正确总额

```sql
SELECT SUM(net_amount) AS revenue_orders_only FROM orders;
```

如果业务上营收的定义就是订单净额、且没有需要明细属性的过滤条件，这条查询就是基准真值。

### 4) 需要明细过滤时：先预聚合，再套过滤

具体模式取决于你的过滤器。如果过滤发生在明细粒度，先拿一份"合格订单"名单。

```sql
WITH qualifying_orders AS (
  SELECT DISTINCT order_id
  FROM order_lines
  WHERE 1 = 1
  -- add your line level filter here
),
orders_one_row AS (
  SELECT order_id, SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
)
SELECT SUM(o1.order_revenue) AS revenue_filtered_by_lines
FROM orders_one_row o1
JOIN qualifying_orders q
  ON o1.order_id = q.order_id;
```

这仍是同一条粒度纪律：join 在这里被用来**筛选订单**，而不是把订单头行集放大之后再对着它求和。

## 如何既声明 relationship、又对正确性保持诚实

在 Ossie 里声明 relationship 依然值得。它改善模型的交换与发现，也能帮消费方理解哪些 join 路径是设计意图。核心规范对 relationship 记录写得很清楚：`from_columns`、`to_columns` 是字段名；cardinality 说的是"每侧最多匹配行数"，不是强制。来源：[核心规范 Relationships](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)。

诚实的那一半是：别把 relationship 元数据当成扇出的自动解药。营收是订单粒度、报表又 join 到了明细，你就仍然需要一个尊重该粒度的营收定义——可以通过预聚合模式实现，也可以通过一个实现了关系语义草案所描述的度量语义的语义层来实现。

从 Dremio 工作流角度看，Ossie 常是"模型生成—转换—校验"流水线的一环。想把模型改动做成可重复流程（尤其当 relationship 变更可能影响下游查询时），Dremio 关于转换与测试 Ossie 模型的两篇文章很有用：

- Migrating semantic models with Apache Ossie converters
- Testing Apache Ossie semantic models in CI

那两篇讲的是流程，本文讲的是**你仍然需要验证的那笔账**。

## 可运行代码：一整份可直接粘进 SQL 编辑器的脚本

下面这个单一脚本先用错误方式算出那个数字，再用预聚合给出修正后的数字，专为复制粘贴设计。

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
wrong AS (
  SELECT SUM(o.net_amount) AS revenue_wrong
  FROM orders o
  JOIN order_lines l
    ON o.order_id = l.order_id
),
orders_one_row AS (
  SELECT order_id, SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
),
correct AS (
  SELECT SUM(o1.order_revenue) AS revenue_correct
  FROM orders_one_row o1
  JOIN order_lines l
    ON o1.order_id = l.order_id
)
SELECT * FROM wrong
UNION ALL
SELECT * FROM correct;
```

**预期结果**

```
revenue_wrong
-------------
260
160
```

如果你的引擎对 `UNION ALL` 要求同名列对齐，保持原样即可；如果它返回两个相同的列头，也没关系——重点就是这一对数字。（其中 `correct` 这一段会算出多少，参见修法一节的译者注。）

## 来源

- [Apache Ossie 核心规范，快照 b796238b4b296aa0817274dfef6f10d59952805b](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Ossie 模型的关系查询接口，快照 b796238b4b296aa0817274dfef6f10d59952805b](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)
- [Dremio 开发者知识库：Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio 博客：用 Apache Ossie 转换器迁移语义模型](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio 博客：在 CI 中测试 Apache Ossie 语义模型](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)
