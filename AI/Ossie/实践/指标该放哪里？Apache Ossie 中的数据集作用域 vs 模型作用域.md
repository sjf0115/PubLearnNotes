---
title: "指标该放在哪里？Apache Ossie 中的数据集作用域 vs 模型作用域"
sourceUrl: "https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/"
sourceTitle: "Metric Scope in Apache Ossie"
sourceAuthor: "Alex Merced"
sourceSite: "Dremio Blog"
publishedAt: "2026-12-17"
lang: zh-CN
summary: "在 Apache Ossie 里，指标放在数据集作用域还是模型作用域，不是风格选择，而是一份语义契约。本文用一个极小的电商样例讲清作用域规则、AGG 复用方式，并给出一套可落地的判断清单与排错矩阵。"
---

# 指标该放在哪里？Apache Ossie 中的数据集作用域 vs 模型作用域

> 本文由 Dremio 博客 *Metric Scope in Apache Ossie*（作者 Alex Merced）完整翻译整理，做了术语统一与自然化表达；原文中的四张流程示意图已转写为等价的 Mermaid 图。基准为 Ossie 核心规范 `0.3.0.dev0`（pinned revision `b796238`）。

**太长不看（TL;DR）**

- 在 Apache Ossie 里，指标放在哪**是一种语义契约，而不是排版偏好**。数据集作用域的指标只在单个数据集内部解析；模型作用域的指标可以跨数据集解析。
- 如果一个指标的表达式用到了另一个数据集，它就应该放在模型作用域。
- 如果你希望这个指标能「只靠数据集本身就被查询到」，那就把它定义在 `datasets[].metrics` 里。
- 在锁定到 `b796238b4b296aa0817274dfef6f10d59952805b` 的 Ossie 核心规范中，模型作用域的指标只能通过 `AGG(dataset.metric)` 来复用数据集作用域的指标。这里的 `AGG` 是**规范层面的约定**，并不代表某个具体引擎的运行实现。

## 指标的位置，本身就是它含义的一部分

Apache Ossie 给了指标两个「合法的家」：数据集作用域和模型作用域。核心规范说得很明确——这两种位置的指标**对象结构完全相同**，区别在于**表达式允许引用什么**、以及**这个指标想表达什么**。数据集作用域的指标归属于某一个数据集，并且完全在它内部解析；模型作用域的指标挂在模型根上，可以把多个数据集的字段组合起来。

这个区别在日常建模里非常要命，因为大量指标 bug 的表现形式，要么是「名字解析不出来」，要么更糟——join 之后比率悄悄算错、却无人察觉。Ossie 的做法是把作用域规则定得很严来防这类问题。本文所依据的核心规范开发快照（`b796238` 里的 `0.3.0.dev0`）明确规定了：每种作用域下**哪些名字是合法的**，以及当一个指标需要复用另一个指标定义时**`AGG` 该怎么用**。

下文我会用一个很小的电商风格夹具——一张 `orders`（订单）表加一张 `order_lines`（订单明细行）表——来演示：先在 `orders` 上建模数据集作用域的指标，再建一个必须「知道」`order_lines` 存在的模型作用域指标，从而绕开一个经典的扇出（fan-out）错误。过程中我们会整理出一份实用的判断清单，以及一张可以拿来诊断「表达式为什么在规范下不合法」的解析矩阵。

> 想看 Ossie 模型在真实工作流里的更多用法，可参考 Dremio 的这几篇资料：[Apache Ossie 知识库](https://developer.dremio.com/kb/apache-ossie/)、[用 Apache Ossie 转换器迁移语义模型](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)、[在 CI 中测试 Apache Ossie 语义模型](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)。

## 夹具：订单与订单明细行

我们需要一个小到能徒手推算的夹具。本文引用的规范文本讲的是**语义与解析规则**，它并不自带一个可运行的数据库。所以我们能产出的最有用的东西，是一份清晰的夹具 + 可以在任意 SQL 系统里验证的预期结果，然后确保你的 Ossie 模型表达了同样的意图。

### 表与数据行

**orders** 含有这些必需列：

- `order_id`
- `order_date`
- `region`
- `status`
- `net_amount`

**order_lines** 把订单关联到明细行号。本文只需要用它来「在 join 时制造重复」。

```
orders
(order_id, net_amount)
(1, 100)
(2, 60)

order_lines
(order_id, line_number)
(1, 1)
(1, 2)
(2, 1)
```

由此，真实合计一目了然：

- 订单净额合计 = `160`。
- 订单数 = `2`。
- 平均客单价 = `160 / 2 = 80`。

**陷阱藏在 join 里。** 如果把 `orders` join 上 `order_lines`，订单 1 会出现两次、订单 2 出现一次。此时天真地对 join 后的行做 `SUM(orders.net_amount)`，得到的是 `100 + 100 + 60 = 260`。**只是加了个 join，一个「对订单求和」的含义就被悄悄改写了。**

Ossie 在两个地方对付这个问题：

- 在**核心规范**里：强制指标表达式只能按指标作用域引用特定的名字，并为「一个指标如何通过 `AGG` 复用另一个指标」制定了明确规则。
- 在**关系语义草案**（relational semantics）里：把 `AGG()` 定义为在查询接口中计算度量（measure）所使用的函数，并基于**行标识（row identity）**给出「去重」保证。注意，这是**对一个查询接口的规范**，不是对某个实现的承诺。

## Ossie 核心规范里的数据集作用域 vs 模型作用域

Ossie 核心规范定义了两种指标位置：

- **数据集作用域指标**：挂在 `datasets[].metrics` 下。
- **模型作用域指标**：挂在模型根的 `metrics` 下。

规范同时定义了三层名字解析：**源列（source columns）→ 数据集字段（dataset fields）→ 指标（metrics）**。字段是数据集的对外接口——主键、关系、模型作用域指标引用的都是**字段**，而不是源列。数据集作用域的指标用**非限定名**引用本数据集的字段，并且只能通过 `source.column` 的形式引用源列（在度量关系上还有额外限制）。

这些规则绝不是纸上谈兵。它们逼着你做出判断：这个指标到底是**某一个数据集的属性**，还是一个**依赖关系与 join 路径的跨数据集概念**。

```mermaid
graph LR
    A["源列 数据集物理表或查询里的真实列 字段表达式读取它们"] --> B["数据集字段 数据集的对外接口 主键 关系与模型指标都引用字段而非源列"]
    B --> C["数据集指标 声明在 datasets 下 表达式用非限定字段名 有限场景可用 source.column"]
    C --> D["模型指标 声明在模型根 表达式用 dataset.field 限定名 只能通过 AGG 引用数据集指标"]
```

*图 1：Ossie 中名字如何按作用域逐层解析*

### 一份实用的判断清单

当你问「这个指标该放哪」时，我喜欢先用三个问题起手，每个问题都严丝合缝地对应规范允许什么。

**1）这个指标能否只靠一个数据集就算出来？**

如果表达式只用该数据集已声明的字段就能写出来，它就能待在这个数据集里；只要用到别的数据集的字段，就不能。规范明确写着：数据集作用域的指标**不得引用另一个数据集的字段**——如果非要引用，它就该归到模型作用域。

**2）你是否希望这个指标能在数据集关系上被直接查询？**

关系语义草案会把数据集作用域指标映射成该数据集关系上的**度量列**，而模型作用域指标在这个接口里**不会**被暴露成度量列。核心规范本身并不强制任何具体的查询暴露方式，但如果你打算把数据集关系发布给下游 SQL 消费者，这条差异是个很好的建模启发。

**3）这个指标是不是一个「跨不同输入」的比率？**

很多团队习惯把任何比率都当成「派生指标」，一律塞到模型作用域，结果模型根的指标列表越来越臃肿。更合理的分界线是：**分子和分母聚合的是不是同一批基础行**。

- 如果两部分都聚合的是订单，那它可以在 `orders` 上做数据集作用域。
- 如果一部分聚合订单、另一部分聚合订单明细行，或者客户、工单，那它就是跨数据集的，应归到模型作用域。

这条界线还能让你在「平均」问题上保持诚实：按 `SUM(net_amount) / COUNT(order_id)` 算的「平均客单价」是对**订单**求平均；而 `SUM(net_amount) / COUNT(order_lines)` 并不是平均客单价，它是**每行营收**。形状相同，含义完全不同。

## 搭建 Ossie 模型：数据集、字段、关系

我们用的规范快照是 `0.3.0.dev0`，被标注为 draft 且可变。这一点很重要——你应当把它当作**开发中的行为**，而不是现在每个工具都支持的稳定特性。本文只在核心规范对「指标作用域」和「名字解析」已定义的范围内讨论。

### 最小模型 YAML

下面这个模型定义了两个数据集 `orders` 和 `order_lines`，外加一个关系。关键点在于：**关系里的列名是数据集字段名，不是源列**。规范说得很清楚——`relationships[].from_columns` 和 `relationships[].to_columns` 指的是那些数据集里**已声明的字段**。

```yaml
version: 0.3.0.dev0
name: commerce_orders

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
      - name: region
        expression:
          sql: region
        datatype: String
      - name: status
        expression:
          sql: status
        datatype: String
      - name: net_amount
        expression:
          sql: net_amount
        datatype: Decimal

  - name: order_lines
    source: sales.public.order_lines
    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
      - name: line_number
        expression:
          sql: line_number
        datatype: Integer

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
```

这里有几处细节正在替我们干活：

- 每个数据集都声明了自己的字段。规范指出：一个**没有任何字段**的数据集「不会向主键、关系或模型作用域指标暴露任何东西」。
- 我们声明了 `orders.primary_key`。在关系语义草案里，`primary_key` 被视为度量「行标识」的一个天然来源。核心规范本身并不要求查询引擎一定这么用它，但这个声明对**互操作**仍然有价值。
- 我们刻意把模型写得很短，好让表达式解析一目了然。

## 在 orders 上建模数据集作用域指标

数据集作用域的指标归属于某一个数据集，其表达式完全在该数据集内部解析。核心规范对这里能出现哪些名字要求很严：

- 非限定名必须是本数据集已声明的字段。
- 源列必须写成限定形式 `source.column`。
- 数据集作用域指标**不得**引用另一个数据集的字段。

对我们的夹具来说，最有用的几个简单指标是：

- `total_net_amount`：`SUM(net_amount)`
- `order_count`：`COUNT(order_id)`
- `avg_order_value`：`SUM(net_amount) / COUNT(order_id)`

```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
      - name: region
        expression:
          sql: region
      - name: status
        expression:
          sql: status
      - name: net_amount
        expression:
          sql: net_amount

    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)
        datatype: Decimal
        description: 对所有订单行求 net_amount 之和。

      - name: order_count
        expression:
          sql: COUNT(order_id)
        datatype: Integer
        description: 统计订单行数。

      - name: avg_order_value
        expression:
          sql: SUM(net_amount) / COUNT(order_id)
        datatype: Decimal
        description: 每个订单行的平均 net_amount。
```

这几个指标之所以适合放在数据集作用域，是因为它们的定义只需要**订单粒度**的数据。假如你团队以后再加一个由 `status` 派生的字段 `is_completed`，这些指标照样能解析——因为它们引用的是一组稳定的字段名。

### 夹具上的预期结果

代入夹具数值：

- `orders.total_net_amount` 应为 `160`。
- `orders.order_count` 应为 `2`。
- `orders.avg_order_value` 应为 `80`。

这些预期值与任何具体引擎无关，是夹具定义直接推出的结果。

## 诊断核心：名字解析，以及表达式为什么会失败

绝大多数「指标作用域」的困惑，都表现为下面几种症状之一：

- 一个数据集指标不小心引用了另一个数据集。
- 一个模型指标用了非限定字段名，结果要么撞名、要么谁都解析不到。
- 一个指标想直接引用另一个指标——而规范不允许，除非用那个非常特定的 `AGG` 形式。

核心规范的名字解析章节给了一个干净的心智模型：

- 字段表达式读取**源列**。
- 指标读取**字段**。
- 模型层的构造**不会穿透**某个数据集去够它的源列。

下面这张矩阵可以直接拿去评审时用。每一行是一种表达式形态，每一列是这个表达式出现的地点。「合法」指的是在这份快照的规范规则下合法。

| 表达式形态 | 数据集内的字段表达式 | 该数据集内数据集作用域指标 | 模型根上的模型作用域指标 |
| --- | --- | --- | --- |
| `net_amount` | 合法（引用源列） | 仅当 `net_amount` 是已声明字段时才合法 | 不合法，必须限定为 `orders.net_amount` |
| `orders.net_amount` | 不合法，字段表达式不能引用别的字段或数据集 | 不合法，数据集指标用非限定字段名 | 合法 |
| `source.net_amount` | 不适用——字段表达式里字段是直接命名源列、不加 `source.` | 合法（指代本数据集的一个源列） | 不合法，模型指标不能引用源列 |
| `SUM(net_amount)` | 不合法，字段必须是标量、不含聚合 | 合法 | 不合法，必须写成 `SUM(orders.net_amount)` |
| `SUM(orders.net_amount)` | 不合法 | 不合法 | 合法 |
| `orders.total_net_amount` | 不合法 | 不合法，数据集指标不能直接引用另一个指标 | 不合法，模型指标不能直接引用数据集指标 |
| `AGG(orders.total_net_amount)` | 不合法 | 不合法，数据集指标不用这种形式引用别的指标 | 合法（这是被允许的复用机制） |

涉及 `orders.total_net_amount` 的那两行，正是许多团队翻车的地方。规范规定：模型作用域指标**只能通过 `AGG(dataset.metric)`** 来对一个数据集作用域指标求值，**裸引用**数据集指标是不被支持的。这是有意为之——它防止一个模型作用域指标把「指标」误当成「行级别的值」来用。

## 何时必须用模型作用域：跨数据集概念

现在来定义一个真正依赖另一个数据集的指标。我们算「每行营收」（revenue per line），它把订单营收和明细行数混在了一起。这和平均客单价不是一回事——它回答的是另一个问题，并且依赖 `order_lines`。

我们需要两个组成部分：

- 总营收，属于**订单粒度**。
- 总行数，属于**明细行粒度**。

还没写 Ossie YAML，你就已经能看出数据集作用域为什么不够用了：要是把这个指标放进 `orders`，它需要 `order_lines`，而核心规范说这对数据集作用域指标是**不合法的**。它属于模型作用域——在那里，表达式可以用完全限定名同时引用 `orders.net_amount` 和 `order_lines.line_number`。

```mermaid
graph LR
    A["需要两种粒度 营收在订单粒度 明细行在 order_line 粒度"] --> B["join 带来重复风险 订单 join 到明细行会复制订单行 对 join 后的行直接求和会虚增营收"]
    B --> C["作用域边界 数据集作用域指标不能引用另一个数据集 跨数据集比率应归模型作用域"]
    C --> D["模型指标表达式 用限定字段名定义 revenue_per_line 为 SUM 加 COUNT 之比"]
```

*图 2：为什么「每行营收」逼着你用模型作用域*

### 用数据集字段定义一个模型作用域指标

```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(orders.net_amount) / COUNT(order_lines.line_number)
    datatype: Decimal
    description: 营收除以订单明细行数。
```

这在模型作用域是合法的，因为模型作用域指标的表达式可以用 `dataset.field` 引用跨数据集的字段。规范还指出模型作用域指标**不能引用源列**，所以我们只用字段。

在夹具上，预期结果是：

- 总营收 = `160`。
- 总行数 = `3`。
- 每行营收 = `160 / 3` ≈ `53.3333`。

注意我们躲开了什么。要是当初硬把它塞进 `orders.metrics`，写成：

```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(net_amount) / COUNT(order_lines.line_number)
```

这就违反了数据集作用域指标规则，因为它引用了另一个数据集。**数据集作用域不是「指标的默认堆放处」**——它是一个指标能够**独立站在这张数据集关系上**时才该去的地方。

## 用 AGG 从模型指标复用数据集指标

模型作用域也是你精心搭建「跨数据集指标词汇表」的地方。规范允许模型作用域指标复用数据集作用域指标，但**只认一种机制**：`AGG(dataset.metric)`——参数是**单个**数据集指标引用，且这个调用**不带** `FILTER (WHERE ...)` 子句。

规范同样把「不允许什么」写得很死：

- 不能不加 `AGG` 就直接写 `orders.total_net_amount` 去引用一个数据集指标。
- 不能对**字段**施加 `AGG` 用在模型作用域指标里。在这个作用域下，`AGG` 是专门留给「求值一个数据集指标引用」用的。
- 不能对**模型作用域指标**再施加 `AGG`。

这样就得到一个清爽的分层：数据集作用域指标在单个数据集上定义可复用的度量；模型作用域指标把它们当作积木来用。

### 示例：把平均客单价做成一个复用数据集指标的模型作用域指标

我们已经有 `orders.total_net_amount` 和 `orders.order_count` 两个数据集指标了。模型作用域指标可以复用它俩：

```yaml
metrics:
  - name: avg_order_value_model
    expression:
      sql: AGG(orders.total_net_amount) / AGG(orders.order_count)
    datatype: Decimal
    description: 由数据集作用域指标计算出的平均客单价。
```

这比把 `avg_order_value` 留在数据集作用域更好吗？有时候是的。如果你想在模型层维护一个「权威口径的平均客单价」，这个模式能让你把核心度量留在 `orders` 上，同时在模型作用域定义精心打磨的比率。

那它是必须的吗？不是。这纯粹是一种建模选择。

在夹具上，预期结果依然是 `80`。

```mermaid
graph LR
    A["数据集上的基础度量 把 orders 的 total_net_amount 与 order_count 定义为数据集作用域指标"] --> B["不能直接引用指标 模型指标不能裸写 orders 指标引用 规范禁止"]
    B --> C["AGG 是复用闸门 模型指标只能通过 AGG 引用数据集指标"]
    C --> D["模型作用域派生比率 把 avg_order_value_model 定义为两个 AGG 之比"]
```

*图 3：如何从模型指标安全地复用数据集指标*

## 落到实处的 join 陷阱：指标作用域与求值语义在哪里相遇

到目前为止，作用域判断都围绕一句「我能不能引用到我要的名字」。但在真实分析系统里，更难的问题是：**当用户去 join 别的表时，这个指标还能保持正确吗？** 上游文档把这个问题分两层来处理：

- **核心规范**定义你如何声明指标、各种表达式在哪里合法，包括把 `AGG(dataset.metric)` 定为模型作用域指标唯一合法的复用机制。
- **关系语义草案**则规定了一个查询接口：在其中数据集作用域指标是**度量**，通过 `AGG()` 求值并带有正确性保证。

与作用域的关键联系在于：

- 若指标是**数据集作用域**的，关系语义草案会把它当作该数据集关系上的一列**度量**；下游查询通过 `AGG()` 来求值这个度量。
- 若指标是**模型作用域**的，关系语义草案说它在该接口里**不会**被暴露成度量列——在那个接口里它没有声明归属的关系。

这意味着，只有**数据集作用域指标**才直接参与关系语义草案所描述的那份「度量契约」。这份契约的核心是一个**行标识**，它防止 join 放大把度量虚高。草案基于「一个输出分组派生自哪些源行」来定义求值语义，并给出若干保证，包括切片切块（slice and dice）时的响应正确性、以及跨 join 不重复。

本文并不声称某个具体引擎实现了这些保证。它作为**建模指南**仍然有价值，因为它告诉你 Ossie 想在查询接口层标准化什么。**数据集作用域天然对齐「度量」这个概念**；**模型作用域则对齐跨数据集计算**——后者在查询层可能需要一个刻意指定的归属关系，或者一个宽表接口，具体取决于消费者。

### 用夹具做一次具体的 sanity check

拿 `orders.total_net_amount` 来说。如果消费者查询把 orders join 上 order_lines，我们已经看到：对 join 后的行做裸 `SUM(orders.net_amount)` 会得到 `260`，作为订单总营收它是错的。

关系语义草案描述的是另一种消费模式：度量通过 `AGG(measure)` 求值，从而让 join 不会把结果撑大。在那套设定下，度量的行标识会阻止重复的 join 行被计算两次。同样，这是**关于查询接口的规范表述**，不是 Dremio 或任何其它系统的运行时承诺。

那这跟作用域有什么关系？如果你把「总营收」留在**数据集作用域**，它就能成为数据集关系上的一列**度量**；如果你改为在**模型作用域**用 `SUM(orders.net_amount)` 定义总营收，那么按关系接口草案，这个指标就**不是**数据集度量了。工具也许照样能算出来，但它落在了那份文档所描述的「度量契约」之外。

**作用域并不能神奇地修好扇出。但作用域能决定——你能否参与进那套「为规避扇出错误而设计的、基于度量的查询接口」。**

## 常见建模错误，以及规范如何帮你抓到它们

### 错误一：把跨数据集指标放进数据集

这是最常见的。有人想要「每客户营收」，因为感觉它像个订单指标，就把它写进了 `orders.metrics`。规范里甚至给了一个明确的非法示例，正是这种「数据集作用域指标引用了 `customers.id`」因而按规则不合法的模式。修法是：把它挪到模型作用域，或者在另一个建模步骤里把 join 折进某个数据集的源关系。

在我们的夹具世界里，对应的错误就是试图在 `orders` 上定义「每行营收」——它需要 `order_lines`，它属于模型作用域。

### 错误二：在模型指标里用非限定名

模型作用域指标**必须**把字段限定成 `dataset.field`。如果你在模型作用域写 `SUM(net_amount)`，规范说这不合法，因为模型作用域指标要用**多段名**引用字段。这样在两个数据集有同名字段时就不会有歧义。

一条实用的排错口诀：**如果你的表达式在模型根的 `metrics` 数组里，就扫一遍有没有裸标识符**——它们几乎总该带上前面的数据集名限定。例外只有函数名、字面量和关键字。

### 错误三：把比率当成平均

这个在高管仪表盘里屡见不鲜。有人会算这么个东西：

```sql
SUM(orders.net_amount) / COUNT(order_lines.line_number)
```

然后给它贴上「平均客单价」的标签。可这个指标是**每行营收**，不是平均客单价。真正的平均客单价应该是：

```sql
SUM(orders.net_amount) / COUNT(orders.order_id)
```

用 Ossie 的话说：

- 真正的平均客单价可以在 orders 上做**数据集作用域**。
- 每行营收在我们的模型里天生是**跨数据集**的，应归到**模型作用域**。

于是作用域成了一种「倒逼机制」：它推着你把跨数据集的比率**显式地命名和定义**，而不是把它们藏在订单的指标列表里——而消费者在那里默认读到的是订单粒度。

## 一套在任何环境都能跑的验证协议

上游文档定义了交换格式与语义，但**并没有**规定某个命令行工具或某个必须调用的校验器。所以我们不去编造命令，而是给出一套协议，你用现有用来校验 Ossie YAML 和查询数仓表的工具就能执行。

### 协议步骤

1. **把夹具数据行载入**两张由你 `source` 指针命名的表里。用你的数据库支持的任何方式。（略去的细节：具体载入语句取决于数据库。）
2. **不 join，直接在 `orders` 上核对基线数字**：
	```sql
	SELECT
	  SUM(net_amount) AS total_net_amount,
	  COUNT(order_id) AS order_count,
	  SUM(net_amount) / COUNT(order_id) AS avg_order_value
	FROM orders;
	```
	夹具上的预期结果：`160`、`2`、`80`。
3. **通过 join 上 `order_lines` 复现扇出陷阱**：
	```sql
	SELECT
	  SUM(o.net_amount) AS sum_over_joined_rows
	FROM orders o
	JOIN order_lines l ON o.order_id = l.order_id;
	```
	夹具上的预期结果：`260`。
4. **核对跨数据集比率（每行营收）**：
	```sql
	SELECT
	  SUM(o.net_amount) AS revenue,
	  COUNT(l.line_number) AS line_count,
	  SUM(o.net_amount) / COUNT(l.line_number) AS revenue_per_line
	FROM orders o
	JOIN order_lines l ON o.order_id = l.order_id;
	```
	夹具上的预期结果：revenue `160`、line_count `3`、revenue_per_line `160/3`。
5. **用上文的矩阵复核 Ossie 表达式的合法性**。这是一次规范合规检查。如果某个指标表达式违反了作用域规则，就**去改 YAML**，而不是指望下游消费者替你脑补意图。

这套协议给你的信心是：在你引入任何语义层实现之前，你的指标定义就已经和你意图的业务含义对上了。

## 我如何判定一个指标在 Ossie 里「正确的家」

对每个团队都没有唯一正确答案，但规范确实给出了硬边界，能让你做出一致的决策。

### 当数据集掌握粒度时，就放进数据集作用域

如果一个指标天然就该在某个数据集的粒度上定义，数据集作用域就是它合适的家。订单上的总营收归 orders，订单数归 orders；一个「完成率」（完成订单数除以总订单数）也归 orders——前提是它所有输入都是订单字段。

数据集作用域还能让指标**紧贴它所依赖的字段**。因为在同一个数据集里，字段和数据集指标**共享一个命名空间**，所以如果你不小心让某个指标名和字段名撞了，还能得到一次**早期的撞名检查**。

### 当指标必须靠关系才有意义时，就放进模型作用域

如果一个指标需要来自多个数据集的数据，模型作用域就是那个合规的家。哪怕你心里把它当成「一个订单指标」，Ossie 在意的也是**表达式引用了什么**，而不是它出现在哪块仪表盘上。

模型作用域也是你能使用显式复用模式 `AGG(dataset.metric)` 的地方。它让你既能避免重复定义，又守住了「数据集指标才是基础度量」这个理念。

```mermaid
graph LR
    A["定位指标的家 看它在 datasets 的 metrics 下 还是在模型根的 metrics 下"] --> B["检查标识符形态 数据集指标应非限定引用字段 模型指标应写成 dataset.field"]
    B --> C["检查指标复用规则 只有模型指标能用 AGG 引用数据集指标 数据集指标不能那样引用别的指标"]
    C --> D["靠挪位置或改写来修复 引用跨了数据集就挪到模型作用域 需要复用就在模型作用域用 AGG 组合数据集指标"]
```

*图 4：针对一个报错的指标表达式、按作用域排查的流程*

---

## 参考来源

- [Apache Ossie 核心规范（pinned revision b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Ossie 模型的关系查询接口（pinned revision b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)
- [重要规范变更（pinned revision b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio 开发者知识库：Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio 博客：用 Apache Ossie 转换器迁移语义模型](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio 博客：在 CI 中测试 Apache Ossie 语义模型](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## 继续下一篇示例

- [用 YAML 构建你的第一个 Apache Ossie 语义模型](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [在 Apache Ossie 中编写可移植的 SQL 表达式](https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/)

> 原文链接：[Where should a metric live in Apache Ossie: dataset scope vs model scope](https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/) · 作者 Alex Merced · Dremio Blog · 发布于 2026-12-17。本文为完整中文翻译整理，术语已统一，四张示意图由原文 SVG 转写为 Mermaid。
