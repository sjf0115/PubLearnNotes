---
sourceUrl: "https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/"
sourceTitle: "Portable SQL Expressions in Apache Ossie"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-17"
translated: true
---

# 如何在 Apache Ossie 里写出可移植的 SQL 表达式？

在 Apache Ossie 中，"可移植 SQL"的含义是：一份表达式只写一次、只用一种定义好的表达式语言，凡是实现了这门语言的消费方都能得到一致的解释。在当前锁定的开发快照（`b796238b4b296aa0817274dfef6f10d59952805b`）里，这门可移植表达式语言叫作 `OSSIE_SQL_2026`，而且它**只存在于表达式对象顶层的 `sql` 字段**。各家厂商的方言写法要放到别的地方，Ossie 把它们当作不透明的东西来处理。

这篇文章聚焦在：怎样写出能跨引擎、跨工具保持可移植的表达式，同时又把厂商专有的写法保留下来，供往返转换和迁移使用。最终目标只有一个——当一份模型从一个系统挪到另一个系统时，尽量少出现"同一个模型、算出不同数字"的尴尬。

想要更宏观的 Ossie 背景，可以先读 [Apache Ossie 知识库](https://developer.dremio.com/kb/apache-ossie/)。至于 Dremio 里围绕模型迁移与校验的工作流，也可以看[《用 Apache Ossie 转换器迁移语义模型》](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)和[《在 CI 中测试 Apache Ossie 语义模型》](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)。

## 一句话速览

- 可移植 SQL 要写在 `expression.sql` 里，遵循 `OSSIE_SQL_2026` 语义。
- `expression.nonportable_dialects` 是用来放厂商写法的可选元数据，实现方完全可以忽略它。
- 从 `nonportable_dialects` 到可移植 `sql` **不存在隐式回退**。省略了 `sql`，就等于没有可移植含义。
- 字段表达式是标量，只能读取该数据集 `source` 里的源列；聚合要放在指标里。
- 在这个开发快照里，因为各引擎表现不一致，`ROUND`、`DATEDIFF` 以及带 `NULL` 参数的 `GREATEST` / `LEAST` 的语义都被收紧了。

## Ossie 表达式里的"可移植"到底指什么

Ossie 核心规范只点名了一种由规范亲自定义语义的表达式语言：`OSSIE_SQL_2026`。关键在于这门语言写在哪儿——它写在表达式的顶层 `sql` 里，而不是某个 dialect 条目里。所有 dialect 列表里的 `dialect` 值，都被视为 Ossie 不予理解的厂商或第三方表达式语言，实现方可以忽略；注册了某个 dialect 值，也并不意味着它就被支持用来查询。

这种划分是有意为之。你可以为了往返转换而保留厂商专有语法，但你的"可移植契约"始终只待在一个地方。

核心规范还把可移植性的边界划得很明确：核心语义不得依赖扩展区（extension areas），包括不可移植的方言变体。一个合规实现**不需要**去读 `nonportable_extensions`，就能产出规范定义的行为；反过来，只通过扩展定义出来的行为本身就是不可移植的，绝不能冒充成可移植的 Ossie 行为。

本文所有内容都以锁定版本的发展期规范为准。规范把 `0.3.0.dev0` 标注为草稿、可变，所以请把下面这些规则理解成"绑定到该快照的开发期行为"，而不是对所有下游工具的保证。

```mermaid
graph LR
    A["编写 Authoring<br/>在 expression.sql 里<br/>用 OSSIE_SQL_2026 语义<br/>写可移植含义<br/>可选地在<br/>nonportable_dialects<br/>补充厂商写法"] --> B["校验 Validation<br/>Schema 只要求 sql 与<br/>nonportable_dialects 二选一<br/>但可移植性审查要求 sql<br/>因为不可移植项是不透明的"] --> C["消费 Consumption<br/>合规消费者把 sql<br/>读作可移植契约<br/>可完全忽略<br/>nonportable_dialects"] --> D["翻译 Translation<br/>面向语义不同的引擎时<br/>翻译器输出等价 SQL<br/>保留 OSSIE_SQL_2026 含义"]
```

*图 1：Ossie 中可移植与不可移植表达式各自的路径*

### 表达式对象有严格的结构

字段和指标都用一个 `expression` 对象。规范给它定了严格的契约：

- `sql` 是主要的可移植形式，用 `OSSIE_SQL_2026` 书写。
- `nonportable_dialects` 是可选的，可以携带厂商专有的变体。
- `sql` 和 `nonportable_dialects` 至少要有一个，两者都能单独存在。
- 顶层 `sql` 是**唯一**的可移植形式，`nonportable_dialects` 里的条目永远不能替代它。

最后一条正是大多数可移植性错误的源头。如果你发布的模型只有厂商方言表达式，那它在某一个产品内部或许仍然可用，但你并没有通过 Ossie 交付出一份可移植的含义。

### 没有隐式回退，也没有"碰巧可移植"

Ossie 把 `nonportable_dialects` 里的每一条都当作不透明处理。在这份开发版的变更历史中，甚至明确点名：放在 `nonportable_dialects` 里的 `OSSIE_SQL_2026` 条目同样是不透明的。也就是说，除非同样的文本也出现在 `sql` 里，否则哪怕你把自认为可移植的 SQL 塞进了 `nonportable_dialects`，它依然不是一个可移植表达式。

所以，当你在做可移植性审查时，要专门扫描那些缺了 `sql` 的地方。别想当然地以为某个 dialect 条目一定会被解读——即便那个方言字符串看着眼熟。

### 可移植模型，远不只是语法问题

即便表面语法完全一样，当语义没被约束清楚时，不同引擎依然可能返回不同结果。规范变更里专门点出了几个在实践中确实暴露过差异、并因此收紧了可移植语义的地方：

- `ROUND(x, d)` 的平局：采用"远离零"的方向。
- `/` 除法：真除法，整数也不例外。
- `DATEDIFF(part, start, end)`：数的是**跨越的边界**。
- `GREATEST` 和 `LEAST`：遵循 SQL 可选特性 T054 的行为，任一参数为 `NULL` 就返回 `NULL`。

按 Ossie 的说法，可移植 SQL 的本质是"可移植的含义"，语法只是承载它的载体。

## 先搭一个能推演的小夹具

做可移植性工作，手上有能逼出边界情况的小夹具会顺畅很多。本文使用配套提供的极简夹具，两张表：

| 表 | 行 |
| --- | --- |
| `orders` | `(order_id=1, net_amount=100)`、`(order_id=2, net_amount=60)` |
| `order_lines` | `(order_id=1, line_id=1)`、`(order_id=1, line_id=2)`、`(order_id=2, line_id=1)` |

夹具故意做得极小，让你不用真正跑起来也能算出输出。它也恰好暴露了语义建模里的一个经典问题：把 `orders` join 到 `order_lines` 时会发生扇出。如果你在 join 之后对 `orders.net_amount` 求和，订单 1 会被重复计两次，和就变成了 `260` 而不是 `160`。

Ossie 核心规范在名称解析和指标作用域规则上花了很多功夫，帮工具把语义理清。可移植 SQL 表达式是其中一环，用正确的作用域来书写它们则是另一环。

## 从核心开始：数据集、字段与关系

在 `0.3.0.dev0` 里，一份独立文档恰好表示**一个**语义模型。文档必须包含 `version`、`name`，以及一个非空的 `datasets` 数组。早先的开发快照曾用过 `semantic_model` 包装层，但这个快照只接受这种扁平的文档结构。

下面这份最小模型既表达了上面的夹具，又建好了一条关系。文中出现的这些表达式之所以可移植，正是因为它们都用了 `expression.sql`。

```yaml
version: 0.3.0.dev0
name: portable_sql_demo

datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: net_amount
        datatype: Decimal
        expression:
          sql: net_amount

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: line_id
        datatype: Integer
        expression:
          sql: line_id

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
```

这段 YAML 里其实藏了不少和可移植性相关的细节。

### 结构化 source 能减少标识符歧义

核心规范允许 `source` 是一个字符串，或是一个带 `kind` 的对象。一个 `kind: table` 的 source 会按"分段"来命名表，每一段都按存储原样、字面理解。这就避免了在模型文件里自造一套引号规则——尤其是当名字里带点的时候。

如果某个 `source` 的 `kind` 是消费者不支持的，消费者必须拒绝它。这是一条落在 SQL 之外的可移植性约束。如果你追求最大程度的互通，就要把你各类消费者接受的 kind 写进文档，也别把字符串型 source 当成"人人都懂"——因为规范明说它的解释是**依消费者而定**的。

### 关系命名字段，而不是源列

在这个开发快照里，关系的 `from_columns` 和 `to_columns` 里放的是数据集里**声明的字段名**，而不是底层表里的列名。规范明确写了这一点，变更历史也把"在未发布的开发期 schema 内这是一次破坏性变更"标注了出来——因为早先的工具对这些名字到底指什么各执一词。

这个设计取舍对可移植 SQL 很关键，因为它把你推向一个稳定的接口。你可以重命名或改写某个字段表达式，而不必连带重写依赖它的每一条关系和每一个指标。

### 基数只是提示信息

关系里的 `cardinality` 字段可以是 `ManyToOne`、`OneToMany` 或 `OneToOne`，默认是 `ManyToOne`。规范说得很清楚：基数**不暗示**引用完整性、join 类型或过滤条件的传播。它是有用的元数据，但绝不能替代正确的指标定义。

## 字段的可移植 SQL：保持标量、限定在 source 作用域

字段表达式是一段不含聚合的标量 SQL 表达式。在 Ossie 里，一个数据集的字段定义了这个数据集对外的公共接口。字段表达式只能读取该数据集 `source` 里的列，就像视图的 select 列表只能引用它 from 子句里的列一样。

规范还给"度量"划了一条边界：字段表达式不得引用 source 里的度量列，因为字段永远不是度量；度量的求值归指标管。

下面几种字段写法，依据核心规范里的示例和规则，都能保持可移植。

### 用 LOWER 做大小写归一

规范在一个多方言字段示例里用了 `LOWER(email)`。这为你的可移植大小写归一提供了一个安全的基准——前提是你的目标引擎都在各自 SQL 方言里支持某个转小写函数。在 Ossie 里，把可移植形式放进 `sql`。

```yaml
- name: email_normalized
  datatype: String
  expression:
    sql: LOWER(email)
```

请注意缺了什么：类型转换（cast）。规范里的 cast 写法只出现在 `nonportable_dialects` 示例中，比如 `::VARCHAR` 和 `SAFE_CAST(... AS STRING)`。本文为此配套锁定的那些源里，并没有定义可移植的 cast 语法——所以处理转换时，要么在可移植层里干脆避开它，要么通过你的消费方共同认可的其它可移植构造来表达。

### 用 || 做字符串拼接

规范里的计算字段示例用 `||` 做字符串拼接。这让你在可移植层里有一种"看着可移植"的组串方式——同样，前提是你的消费方能把 `OSSIE_SQL_2026` 翻译到它们的目标引擎。

```yaml
- name: order_label
  datatype: String
  expression:
    sql: "'order_' || CAST(order_id AS VARCHAR)"
```

这个例子也暴露了一个常见风险：把字符串和整数拼接时，某些引擎往往需要显式转换。既然这里的上游文档没定义可移植的 cast 语法，最安全的可移植做法就是**避开这个模式**，除非你的翻译器层已经规定了该如何下推它。

### 同一字段里，可移植 SQL 与厂商写法并存

规范里的多方言字段示例展示了"厂商写法和可移植 SQL 并存"的推荐结构。结构是固定的：`nonportable_dialects` 是一个对象列表，每个对象都有一个 `dialect` 字符串和一个 `expression` 字符串。

```yaml
- name: email_normalized
  expression:
    sql: LOWER(email)
    nonportable_dialects:
      - dialect: SNOWFLAKE
        expression: LOWER(email)::VARCHAR
      - dialect: BIGQUERY
        expression: SAFE_CAST(LOWER(email) AS STRING)
```

从规范文本能提炼出两条实操准则：

- 别指望任何 `dialect` 条目会被解读——实现方可能会忽略它们。
- 别把这些厂商写法当成缺失 `sql` 时的替代方案——顶层 `sql` 是唯一的可移植形式。

如果你想让模型可移植，就把 `nonportable_dialects` 当作文档说明和往返转换的支持，而不是一条执行路径。

## 指标的可移植 SQL：聚合待在这里，作用域又格外严格

聚合的归属地是指标。Ossie 把指标分成两种放置位置，内部结构完全相同：

- **数据集作用域指标**：放在 `datasets[].metrics` 里，完全在单个数据集内部解析。
- **模型作用域指标**：放在模型根级的 `metrics` 里，可以借助关系跨数据集。

这里的可移植 SQL 依然写在 `expression.sql` 里。可移植性的坑通常是**作用域写错**，而不是语法写错。

```mermaid
graph LR
    F["字段 Fields<br/>字段表达式只读取<br/>数据集 source 里的源列<br/>保持标量不含聚合"] --> DM["数据集指标<br/>按不带限定名的字段名<br/>聚合本数据集字段<br/>可用 source.column 引用物理列"] --> MM["模型指标<br/>用 dataset.field 限定引用<br/>跨数据集聚合<br/>可用 AGG 复用数据集指标"] --> R["结论<br/>这些作用域规则能防止<br/>新增字段或 join 引入重复时<br/>含义被静默改变"]
```

*图 2：名称解析与指标作用域的流向*

### 数据集作用域指标：对净额求和

在这个夹具上，最简单的指标就是订单净额的数据集级求和。

```yaml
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
    metrics:
      - name: total_net_amount
        datatype: Decimal
        expression:
          sql: SUM(net_amount)
```

它遵循规范指标作用域一节里的规则：

- 在数据集作用域指标里，一个不带限定名的名字必须是该数据集的已声明字段。
- 它不得引用其它数据集的字段。

在夹具上，`orders.total_net_amount` 确定是 `160`，因为它把 100 + 60 加起来。

### 模型作用域指标：总行数 vs 总订单数

有了两个数据集和一条关系，你就能定义模型作用域指标、引用跨数据集的字段了。关键规则是：模型作用域指标要用 `dataset.field` 来引用字段，而不是引用源列。

```yaml
metrics:
  - name: total_order_lines
    datatype: Integer
    expression:
      sql: COUNT(order_lines.line_id)

  - name: total_orders
    datatype: Integer
    expression:
      sql: COUNT(orders.order_id)
```

在夹具上，预期结果是确定的：

- `total_order_lines` 是 `3`，因为有三行 line。
- `total_orders` 是 `2`，因为有两行 order。

这两个指标之所以躲开了 join 重复的陷阱，是因为它们在**正确的粒度**上数标识符。规范的基数元数据能帮消费者选出安全的 join 路径，但你仍然需要那种在消费者实际生成的 join 之下依然正确的指标。

### join 扇出诊断：一个看着对、实则错的指标

语义建模里有个很常见的诊断查询："按 line 汇总订单净额"。如果某个工具把 `order_lines` join 到 `orders`，然后在不补偿重复的情况下对 `orders.net_amount` 求和，订单 1 的金额就会被重复计两次。

用这个夹具，你不用真正跑就能推出错误结果。join 之后的行会是这样：

| order\_id | line\_id | orders.net\_amount |
| --- | --- | --- |
| 1 | 1 | 100 |
| 1 | 2 | 100 |
| 2 | 1 | 60 |

把重复的 `100` 加进去，和就成了 `260`。正确的总额是 `160`。可移植 SQL 表达式的书写并不能自动解决这个问题，但它确实能把意图显式化，从而让合规消费者有机会替你把关。

核心规范里更宏观的语义文档覆盖了度量关系与求值概念，这个开发快照还新增了面向关系式查询和宽表查询的接口。本文仍停留在表达式与作用域这一层——在这一层，光是避免有歧义的引用、把指标复用而非在多处重写聚合，就已经能改善结果了。

### AGG(dataset.metric)：安全地复用一个数据集指标

在这个开发快照里，模型作用域指标可以用 `AGG(dataset.metric)` 来求值一个数据集作用域指标。规则很严格：

- 参数必须是对某个数据集作用域指标的**单个**引用，写成 `dataset.metric`。
- `AGG` 调用**不得**带 `FILTER (WHERE ...)` 子句。
- 模型作用域指标**不得**以任何其它方式引用一个指标。

用这个夹具，先在 orders 上定义一个数据集指标，再到模型作用域复用它。

```yaml
datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: net_amount
        expression:
          sql: net_amount
    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)

metrics:
  - name: average_order_value
    datatype: Decimal
    expression:
      sql: AGG(orders.total_net_amount) / COUNT(DISTINCT orders.order_id)
```

在夹具上，`AGG(orders.total_net_amount)` 在消费查询的上下文里求值为 `160`，`COUNT(DISTINCT orders.order_id)` 是 `2`。在这个开发快照里，真除法是 `OSSIE_SQL_2026` 语义的一部分，所以预期的数学结果是 `80`。

这是一个很好的例子，说明为什么"语义"比"语法"更重要。有些引擎在两个参数都是整数时默认做整数除法，而规范变更历史明确指出：`/` 在可移植 SQL 里是真除法。一个面向"整数除法引擎"的翻译器，就得输出一段等价的表达式，把可移植含义保住。

### 数据集指标与 `source.column` 限定

数据集作用域指标可以直接把数据集 `source` 的列写成 `source.column` 来引用。这个限定符是必须的，这样当你日后新增一个同名字段时，含义也不会变。

之所以说它是可移植性特性，是因为它消除了歧义：数据集作用域指标可以明确表达"我要的是那个物理列"，而不带限定名的引用则必须指向一个已声明字段。

规范里也埋着一把利刃：`source` 并非保留字。如果你的数据集声明了一个叫 `source` 的字段，那么名字 `source` 就会解析到那个字段，导致指标没法再用限定符去引用源列。

这就催生了一条值得团队统一采纳的风格准则：**别把字段命名为 `source`**。

```yaml
metrics:
  - name: total_net_amount_physical
    expression:
      sql: SUM(source.net_amount)
```

到底选 `SUM(net_amount)` 还是 `SUM(source.net_amount)`，是一个建模选择。如果你想让所有消费者都把你的字段定义当作契约，就倾向于用不带限定名的字段引用；如果你需要一个无论字段定义如何都绑定到某个物理列的指标，就用 `source.column`，并接受它把模型耦合到了物理 schema 上。

## 可移植的 NULL 行为：用那些语义被明确规定过的函数

NULL 处理是最快丢掉可移植性的方式之一。在本文配套的上游文档里，最具体的 NULL 契约是针对 `GREATEST` 和 `LEAST` 的：在这个开发快照里，它们遵循 SQL:2023 可选特性的行为——任一参数为 NULL 即返回 NULL。

这一点很重要，因为有些引擎会**跳过** NULL 参数，返回非 NULL 输入里的最大值。而在 `OSSIE_SQL_2026` 语义下，那是不正确的。面向"跳过 NULL"引擎的翻译器，必须输出一段等价表达式，在任何参数为 NULL 时都返回 NULL——比如规范变更历史里作为一种思路提到的 `CASE` 写法。

下面这个可移植字段用 `GREATEST` 把负值"夹"到零，同时带一个诊断上的小转折：当输入为 NULL 时它行为不同，而这个不同恰恰是按定义可移植的。

```yaml
- name: net_amount_nonnegative
  datatype: Decimal
  expression:
    sql: GREATEST(net_amount, 0)
```

在可移植语义下的预期行为：

- `net_amount` 是 `100`，结果为 `100`。
- `net_amount` 是 `-5`，结果为 `0`。
- `net_amount` 是 `NULL`，结果为 `NULL`，而**不是** `0`。

最后一种情况常常让团队措手不及，尤其当某个引擎原生的 `GREATEST` 会跳过 NULL 时。可移植表达式把意图说得清清楚楚，而语义契约则强制翻译出正确的行为。

如果你的业务含义是"把 NULL 当零处理"，这里提供的源并没有定义一个可移植的 `COALESCE` 契约，所以别在"可移植"的名义下自己发明一个。实际上你依然可以编码这条规则，但你应该把各类消费者支持哪些函数写进文档，或者用一个把这条规则定义清楚的翻译层。描述你的模型时，把这个区别讲利落。

## 可移植的数值语义：ROUND 平局与真除法

这份开发快照的变更历史点出了两个因引擎而异的数值行为：除法和舍入平局。在 `OSSIE_SQL_2026` 里：

- `/` 是真除法，所以 `5 / 2` 等于 `2.5`。
- `ROUND(x, d)` 遇到平局时"远离零"。

即便没有能跑起来的引擎，你也能搭出确定性的推演测试，来验证你的翻译器或消费者行为。

### 除法：在指标里把"我要整数"这件事写明白

如果一个指标应该是个小数比值，就把它写成比值。当你想表达"去重"时用 `COUNT(DISTINCT ...)`——规范示例用的就是这种聚合形式，而且它能避免粒度错误。

```yaml
- name: net_amount_per_order
  datatype: Decimal
  expression:
    sql: SUM(orders.net_amount) / COUNT(DISTINCT orders.order_id)
```

在夹具上，预期结果是 `160 / 2 = 80`。即便某个目标引擎本来要做整数除法，这个结果仍然是 `80`，因为可移植语义规定的是真除法。

### 舍入：用能暴露平局规则的边界值

舍入平局常出现在 `2.5`、`-2.5` 这类值上。在"远离零"规则下：

- `ROUND(2.5, 0)` 是 `3`。
- `ROUND(-2.5, 0)` 是 `-3`。

下面这个模型作用域指标，故意用夹具里两个整数相除造出一个"半个"再舍入。它不是业务指标，而是一个可移植性探针——你可以把它留在纯测试模型里，或放在只跑 CI 的表达式套件里。

```yaml
- name: rounding_probe
  datatype: Integer
  expression:
    sql: ROUND(COUNT(order_lines.line_id) / COUNT(DISTINCT orders.order_id), 0)
```

从夹具推演：`COUNT(order_lines.line_id)` 是 `3`，`COUNT(DISTINCT orders.order_id)` 是 `2`，真除法得到 `1.5`，此时平局规则用不上。预期结果是 `2`。

如果你想在同样的结构下真正造出一个平局，就调整探针，用你自己的夹具算出 `2.5`。重点在于这套"协议"：挑那些在规范定义语义下预期结果毫无歧义的表达式，然后把任何差异都当作翻译缺陷。

这里的源没有定义可移植的字面量类型或可移植 cast，所以把探针限定在规范文本明确讨论过的构造之内。

## 可移植的日期语义：DATEDIFF 数的是跨越的边界

日期运算是另一个可移植性陷阱。在这个开发快照里，`DATEDIFF(part, start_date, end_date)` 被定义为数**跨越的边界**。变更历史给了个具体例子：`DATEDIFF(month, DATE '2015-12-31', DATE '2016-01-01')` 等于 `1`。

有些引擎把日期差理解成"经过的完整单位数"。按那种读法，同样的日期会得出 `0` 个月，因为还没满一整月。可移植语义选择了"边界计数"。面向"整单位经过"引擎的翻译器，必须输出一段等价表达式。

下面这个可移植字段把"距离某个固定边界过去了多少个月"作为一个演示表达式来表达。你要不要这样建模，是个业务问题；可移植性问题在于语义有没有被定义——而在这个开发快照里，`DATEDIFF` 的语义是明确定义了的。

```yaml
- name: months_from_2015_12_31
  datatype: Integer
  expression:
    sql: DATEDIFF(month, DATE '2015-12-31', order_date)
```

这个例子依赖一个类型为 `Date` 的字段 `order_date`。核心规范支持 `datatype: Date`，并且给了一个用该类型的时间维度字段示例。

如果你的消费者面向的是原生 `DATEDIFF` 语义各异的引擎，那这类表达式恰恰就该待在可移植 `sql` 里，从而逼着翻译器去做正确的事。

```mermaid
graph LR
    P["可移植表达式<br/>在 expression.sql 里<br/>用 OSSIE_SQL_2026 语义<br/>定义 DATEDIFF"] --> E["引擎差异<br/>部分引擎按<br/>整单位经过计数<br/>而非跨越边界<br/>导致数值结果不同"] --> T["翻译器职责<br/>面向整单位引擎时<br/>须输出等价表达式<br/>使结果符合<br/>跨越边界的含义"] --> D["探针设计<br/>用固定 DATE 字面量<br/>和已知边界<br/>让审查时预期结果无歧义"]
```

*图 3：DATEDIFF"跨越边界"语义的检查思路*

### 日期字段还通过 is\_time 携带一个角色标记

核心规范把数据类型和时间角色分开。一个字段可以有 `datatype: Date`，同时带一个 `dimension.is_time` 标记。省略 `is_time` 时，它的默认值由 datatype 推导：如果 datatype 是某种时间类型，`is_time` 默认为 true，否则为 false；显式写的值优先。

这有助于可移植性，因为它免去了猜测。你的 SQL 表达式告诉消费者**如何计算**这个值，而 datatype 和 role 则帮助消费者正确地**呈现和分组**这个值。

## 诊断工作流：如何尽早抓出不可移植表达式

把可移植 SQL 表达式的书写当成一套可以机械化执行的检查，效果最好。由于 Ossie 模型是 YAML 或 JSON 文档，这些检查很自然地契合到代码评审和 CI 工作流里。

Dremio 关于"基于转换器的迁移"和"CI 测试"的两篇文章是很有用的背景，能帮你理解这些检查在更大工作流里处于什么位置——具体见[《用 Apache Ossie 转换器迁移语义模型》](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)和[《在 CI 中测试 Apache Ossie 语义模型》](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)。本文聚焦在表达式**内部**要检查什么，好让那些流水线真正抓到可移植性问题。

### 检查 1：每个声称可移植的表达式都得有 sql

一个模型完全可以只用 `nonportable_dialects`、没有 `sql` 也通过校验，因为 schema 规则是"至少有一个即可"。用于往返保留没问题，但它不可移植。为了可移植意图，要立一条硬性策略：每个字段和指标都必须有 `expression.sql`，`nonportable_dialects` 只是可选元数据。

### 检查 2：nonportable\_dialects 条目永远不暗示支持

核心规范说 dialect 值是自由格式的字符串，也可能被忽略。所以把它们当作参考信息。如果你是维护翻译器的一方，可以自己决定认识哪些 dialect 字符串。但 Ossie 本身不会因为某个字符串存在，就定义它是"被支持的"。

### 检查 3：字段表达式保持标量、限定在 source 作用域

字段表达式不应含聚合。一旦你看到 `SUM`、`COUNT`、`AVG`，它几乎肯定是指标而不是字段。规范还说字段表达式引用的是数据集 source 的源列，而不是其它字段。所以，一个引用了另一个字段名的字段，超出了这个版本支持的范围。

### 检查 4：遵循指标作用域规则

直接用规范作用域一节里这几条规则：

- 数据集作用域指标只通过不带限定名的名字引用本数据集的已声明字段，并可通过 `source.column` 引用物理源列。
- 模型作用域指标只能通过 `dataset.field` 引用字段，不引用源列。
- 模型作用域指标只能通过 `AGG(dataset.metric)` 来求值数据集作用域指标，参数是单个指标引用、不带 filter 子句。

这些规则让表达式的含义在模型演进时保持稳定。新增一个字段，不应该静默改变某个已有指标的名称解析。

### 检查 5：避开与保留字的碰撞，尤其是 source

作用域一节指出 `source` 并非保留字。如果一个数据集声明了名叫 `source` 的字段，指标就会失去对 `source.column` 这个命名空间的访问。这是个可移植性隐患，因为它破坏了其它数据集可能依赖的一种写法。

### 检查 6：针对引擎有差异的语义，专门建探针

变更历史本身就是一份现成的清单，列出了那些在引擎间有差异的语义：`ROUND`、真除法、`DATEDIFF`、`GREATEST` / `LEAST` 的 NULL 行为。加一些小的"探针指标"，让它们从你的夹具产出无歧义的结果。如果你愿意，可以把它们挡在生产目录之外，但要留在同一个仓库里，好让翻译回归能被评审抓到。

```mermaid
graph LR
    S["静态检查<br/>表达式缺 sql<br/>字段表达式含聚合<br/>或模型指标引用<br/>不带限定名字段<br/>则评审不通过"] --> M["语义探针<br/>为真除法 ROUND 平局<br/>DATEDIFF 含义<br/>GREATEST/LEAST NULL<br/>保留小型探针指标"] --> X["夹具求值<br/>用极小夹具算出预期输出<br/>规避歧义结果<br/>捕获 join 扇出"] --> G["回归闸门<br/>与预期值的任何偏差<br/>视为翻译器或消费者缺陷<br/>而非要求改写模型"]
```

*图 4：面向 CI 的表达式可移植性检查*

## 可复用的工件：一份可移植表达式测试模型 + 预期结果

本节提供两个工件：

1. 一个紧凑的 Ossie 模型文件，你可以改一改用于 CI，聚焦这个开发快照里的表达式可移植性规则。
2. 一套由夹具推导出的、确定性的预期结果协议，让你不用靠猜就能验证翻译器或消费者。

### 工件 1：可移植表达式探针模型

```yaml
version: 0.3.0.dev0
name: portable_sql_expression_probes

datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: net_amount
        datatype: Decimal
        expression:
          sql: net_amount
      - name: net_amount_nonnegative
        datatype: Decimal
        expression:
          sql: GREATEST(net_amount, 0)

    metrics:
      - name: total_net_amount
        datatype: Decimal
        expression:
          sql: SUM(net_amount)

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: line_id
        datatype: Integer
        expression:
          sql: line_id

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne

metrics:
  - name: total_orders
    datatype: Integer
    expression:
      sql: COUNT(orders.order_id)

  - name: total_order_lines
    datatype: Integer
    expression:
      sql: COUNT(order_lines.line_id)

  - name: average_order_value
    datatype: Decimal
    expression:
      sql: AGG(orders.total_net_amount) / COUNT(DISTINCT orders.order_id)

  - name: rounding_probe
    datatype: Integer
    expression:
      sql: ROUND(COUNT(order_lines.line_id) / COUNT(DISTINCT orders.order_id), 0)
```

依据锁定版本的源，这份工件覆盖了：

- 可移植表达式永远写在 `expression.sql` 里。
- 字段表达式是标量，并使用了一个 NULL 语义被明确规定的函数（`GREATEST`）。
- 通过 `AGG(orders.total_net_amount)` 演练了数据集指标的复用。
- 通过一个比值和一个舍入探针演练了真除法。

### 工件 2：由夹具推导的预期结果协议

用这套协议来验证某个声称能解释或翻译本模型中 `OSSIE_SQL_2026` 表达式的实现。协议的措辞全部用"你能从夹具手算出来的结果"来表达。

| 探针 | 如何从夹具求值 | 预期结果 |
| --- | --- | --- |
| `orders.total_net_amount` | 把 orders 的 net_amount 相加：100 + 60 | `160` |
| `total_orders` | 数订单行：order\_id {1,2} | `2` |
| `total_order_lines` | 数 line 行：(1,1)、(1,2)、(2,1) | `3` |
| `average_order_value` | AGG(orders.total\_net\_amount) / COUNT(DISTINCT orders.order\_id) = 160 / 2 | `80` |
| `rounding_probe` | ROUND( total\_order\_lines / total\_orders, 0 ) = ROUND(3 / 2, 0) = ROUND(1.5, 0) | `2` |

想把这个协议扩展到 NULL 处理，可以在一个单独的测试夹具里加第三行订单，让它的 `net_amount` 为 NULL，然后验证 `GREATEST(net_amount, 0)` 在规范所述的可移植语义下返回 NULL。本文不提供完整的 DDL 或 insert 脚本，因为这里锁定的源没有定义一套标准的夹具 provision 方式，硬编命令反而会降低可靠性。

## 参考来源

- [Apache Ossie Core Metadata Specification（快照 b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Apache Ossie Significant specification changes（快照 b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio Developer Knowledge Base: Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio 博客：Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio 博客：Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)
