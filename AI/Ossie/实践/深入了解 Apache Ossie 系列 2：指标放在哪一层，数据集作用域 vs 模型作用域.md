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

## 1. 摘要

- 在 Apache Ossie 中，指标的放置位置是 **一种语义契约，而不是样式选择**。数据集作用域的指标只能在单个数据集内部解析；模型作用域的指标可以跨数据集解析。
- 如果一个指标的表达式用到了另一个数据集，那就应该放在模型作用域。
- 如果你希望这个指标可复用，并且仅基于该数据集查询，那就把它定义在 `datasets[].metrics` 里。
- 在 Ossie 核心规范中，模型作用域的指标只能通过 `AGG(dataset.metric)` 来复用数据集作用域的指标。这里的 `AGG` 是 **规范层面的约定**，并不代表某个具体引擎的运行时实现。

## 2. 指标放在哪里，本身就是其含义的一部分

Apache Ossie 为指标提供了两个合法位置：数据集作用域和模型作用域。核心规范说得很明确，这两种位置的指标 **对象结构完全相同**，区别在于 **表达式允许引用什么**、以及 **这个指标想表达什么**。数据集作用域的指标归属于某一个数据集，并且完全在该数据集内部解析；模型作用域的指标挂在模型根节点上，可以组合多个数据集中的字段。

这种差异在日常建模中非常重要，因为许多指标 Bug 表现为名称解析错误，更糟糕的是，可能在 JOIN 后比率悄悄算错，却无人察觉。Ossie 通过严格的作用域规则来预防这类问题。本文所依据的核心规范开发快照（`0.3.0.dev0`，提交 `b796238b4b296aa0817274dfef6f10d59952805b`）明确规定了：每种作用域下 **哪些名字是合法的**，以及当一个指标需要复用另一个指标定义时 **`AGG` 该怎么用**。

下文我会用一个很小的电商风格测试数据用例来演示，包含一张 `orders`（订单）表和一张 `order_lines`（订单明细行）表：我们会先在 `orders` 上定义数据集级指标，然后定义一个必须感知 `order_lines` 的模型级指标，以避免典型的关联扇出错误。过程中会整理一份实用的决策清单，以及一张解析矩阵，用于诊断某个表达式为何不符合规范。

## 2. 测试数据用例：订单与订单明细行

我们需要一个小到能徒手推算的测试数据用例。我们使用的规范文本主要讨论语义和名称解析规则，并不附带一个可运行的数据库。因此，最有价值的产物是一份清晰的测试数据用例和可以在任意 SQL 系统里验证的预期结果，然后再确认 Ossie 模型表达了相同的业务意图。

### 2.1 表与数据行

`orders` 含有这些必需列：
- `order_id`
- `order_date`
- `region`
- `status`
- `net_amount`

`order_lines` 用于将订单与明细行号关联起来。本文只需要利用它在关联时制造重复行：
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

由此可以轻松得到真实总量：
- 订单净金额总额为 `160`。
- 订单数为 `2`。
- 平均客单价为 `160 / 2 = 80`。

**陷阱藏在 join 里。** 如果将 `orders` 与 `order_lines` 关联，订单 1 会出现两次，订单 2 出现一次。在关联后的行上直接执行 `SUM(orders.net_amount)`，会得到：`100 + 100 + 60 = 260`。**只是加了个 join，一个「对订单求和」的含义就被悄悄改写了。**

Ossie 在两个不同层面处理这个问题：
- 在 **核心规范** 里：根据指标作用域，强制指标表达式只能引用特定名称；同时明确规定指标何时可以通过 `AGG` 复用另一个指标。
- 在 **关系语义草案 **（relational semantics）里：把 `AGG()` 定义为在查询接口中计算度量（measure）所使用的函数，并基于 **行标识（row identity）** 给出「去重」保证。注意，这是 **对一个查询接口的规范**，并不代表某个具体实现已经具备该能力。

## 3. Ossie 核心规范里的数据集作用域 vs 模型作用域

Ossie 核心规范定义了两种指标位置：
- **数据集作用域指标**：挂在 `datasets[].metrics` 下。
- **模型作用域指标**：挂在模型根节点的 `metrics` 下。

规范还定义了三个层级的名称解析：**源列（`source columns`）→ 数据集字段（`dataset fields`）→ 指标（`metrics`）**。字段是数据集的对外公开接口。键、关系、模型作用域指标引用的都是 **字段**，而不是源列。数据集作用域的指标可以通过 **不带限定符的名称** 引用本数据集的字段；只有在特定限制下，才能通过 `source.column` 引用源列。对于度量关系，还存在额外限制。

这些规则绝不是纸上谈兵。它们逼着你做出判断：这个指标到底是 **某一个数据集的属性**，还是一个 **依赖关联关系与 join 路径的跨数据集概念**。

```mermaid
graph LR
    A["源列 数据集物理表或查询里的真实列 字段表达式读取它们"] --> B["数据集字段 数据集的对外接口 键 关系与模型指标都引用字段而非源列"]
    B --> C["数据集指标 声明在 datasets 下 表达式用非限定字段名 有限场景可用 source.column"]
    C --> D["模型指标 声明在模型节点 表达式用 dataset.field 限定名 只能通过 AGG 引用数据集指标"]
```

> *图 1：Ossie 中名字如何按作用域逐层解析*

### 3.1 一份实用的判断清单

当你问 “这个指标应该放在哪里” 时，我习惯从三个问题开始。每个问题都能直接对应规范允许的范围。

- **该指标能否仅由一个数据集计算**
  - 如果表达式只需要使用该数据集已声明的字段就能写出来，就可以放在这个数据集中；
  - 如果需要引用其他数据集的字段，就不能放在这个数据集中。
  - 规范明确规定，数据集作用域的指标 **不得引用另一个数据集的字段**。如果必须引用，它就应该放在模型作用域。
- **你是否希望这个指标能在数据集关系上被直接查询**
  - 关系语义草案会把数据集作用域指标映射成该数据集关系上的 **度量列**，而模型作用域指标在这个接口里 **不会** 被暴露成度量列。核心规范本身并未强制规定具体的查询暴露方式，但如果你打算把数据集关系发布给下游 SQL 消费者，这条差异是个很好的建模启发。
- **这个指标是不是一个跨不同输入的比率**
  - 很多团队习惯把所有比率都当成派生指标，一律塞到模型作用域，结果模型根节点的指标列表越来越臃肿。更合理的区分是：**分子和分母聚合的是不是相同的基础行**。
    - 如果两部分聚合的都是订单，就可以作为 `orders` 上的数据集作用域指标。
    - 如果一部分聚合订单，另一部分聚合订单明细、客户或工单，那么它就是跨数据集的，应归到模型作用域。

这个区分也能帮助你正确理解平均值：`SUM(net_amount) / COUNT(order_id)` 计算的是订单维度的平均订单金额；而 `SUM(net_amount) / COUNT(order_lines)` 并不是平均订单金额，它是 **每行营收**。两者形式相同，但业务含义不同。

## 4. 构建 Ossie 模型：数据集、字段与关联关系

我们用的规范快照是 `0.3.0.dev0`，被标注为草案且可能变化。这一点很重要，你应当把它当作 **开发阶段的行为**，而不是现在每个工具都支持的稳定特性。本文只讨论核心规范中定义的指标作用域和名称解析。

### 4.1 最小模型 YAML

下面这个模型定义了两个数据集 `orders` 和 `order_lines`，外加一个关联关系。关键点在于：**关联关系里的列名是数据集字段名，不是源列**。规范说得很清楚——`relationships[].from_columns` 和 `relationships[].to_columns` 指的是那些数据集里 **已声明的字段**。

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

这里有几个细节在发挥作用：
- **每个数据集都声明了字段**
  - 规范指出，一个没有任何字段的数据集 "不会向键、关联关系或模型作用域指标暴露任何内容"。
- **声明了 `orders.primary_key`**
  - 在关系语义草案中，`primary_key` 被视为度量行标识的一个天然来源。核心规范本身并不要求查询引擎必须以这种方式使用它，但该声明仍然有助于模型互操作。
- **我们刻意保持模型简短，使表达式解析过程清晰可见。**

## 5. 在 orders 上建模数据集作用域指标

数据集作用域的指标归属于某一个数据集，其表达式完全在该数据集内部解析。核心规范对表达式中允许使用的名称有严格要求：
- 不带限定符的名称必须是该数据集已声明的字段；
- 源列必须写成限定形式 `source.column`；
- 数据集作用域指标 **不得** 引用另一个数据集的字段。

对我们的测试数据样例来说，最有用的几个简单指标是：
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
        description: 对所有订单计算 net_amount 和。

      - name: order_count
        expression:
          sql: COUNT(order_id)
        datatype: Integer
        description: 统计订单数。

      - name: avg_order_value
        expression:
          sql: SUM(net_amount) / COUNT(order_id)
        datatype: Decimal
        description: 每个订单的平均 net_amount。
```

这几个指标之所以适合放在数据集作用域，是因为它们的定义只需要 **订单粒度** 的数据。假如你团队以后再加一个由 `status` 派生的字段 `is_completed`，这些指标照样能解析，因为它们引用的是稳定的字段名，而不是直接依赖底层源列。

### 5.1 测试数据样例上的预期结果

代入测试数据样例数值：
- `orders.total_net_amount` 应为 `160`。
- `orders.order_count` 应为 `2`。
- `orders.avg_order_value` 应为 `80`。

这些预期值与任何具体引擎无关，是测试数据样例定义直接推出的结果。

## 6. 诊断核心：名称解析与表达式失败原因

绝大多数 "指标作用域" 混淆都会表现为以下症状之一：
- 一个数据集作用域指标不小心引用了另一个数据集。
- 一个模型作用域指标用了非限定字段名，导致名称冲突或无法解析；
- 指标试图直接引用另一个指标，但规范不允许，除非使用特定的 `AGG` 形式。

核心规范的名字解析章节给了一个清晰的心智模型：
- 字段表达式读取 **源列**。
- 指标读取 **字段**。
- 模型级结构 **不会穿透** 某个数据集直接访问其源列。

下面是一张可在代码评审时使用的具体矩阵。每一行表示一种表达式形式，每一列表示该表达式出现的位置。这里的"合法"表示符合当前快照中的规范规则。

| 表达式形态 | 数据集内的字段表达式                       | 该数据集内数据集作用域指标              | 模型根节点上的模型作用域指标                    |
| --- |----------------------------------|----------------------------|-----------------------------------|
| `net_amount` | 合法（引用源列）                         | 仅当 `net_amount` 是已声明字段时才合法 | 不合法，必须限定为 `orders.net_amount`     |
| `orders.net_amount` | 不合法，字段表达式不能引用其他字段或数据集            | 不合法，数据集指标用非限定字段名           | 合法                                |
| `source.net_amount` | 不适用，字段直接命名源列，不使用 `source.` 前缀 | 合法（引用本数据集的源列）              | 不合法，模型作用域指标不能引用源列  |
| `SUM(net_amount)` | 不合法，字段必须是标量、不含聚合 | 合法                         | 不合法，必须写成 `SUM(orders.net_amount)` |
| `SUM(orders.net_amount)` | 不合法 | 不合法                        | 合法 |
| `orders.total_net_amount` | 不合法 | 不合法，数据集作用域指标不能直接引用另一个指标    | 不合法，模型作用域指标不能直接引用数据集作用域指标               |
| `AGG(orders.total_net_amount)` | 不合法 | 不合法，数据集作用域指标不能用这种形式引用别的指标  | 合法（这是被允许的复用机制）                    |

涉及 `orders.total_net_amount` 的那两行，正是许多团队翻车的地方。规范规定：模型作用域指标 **只能通过 `AGG(dataset.metric)`** 来对一个数据集作用域指标求值，直接引用数据集作用域指标是不被支持的。这是有意为之——它防止一个模型作用域指标把指标误当成行级别的值来用。

## 7. 需要模型作用域的场景：跨数据集概念

现在定义一个真正依赖另一个数据集的指标：**每行明细对应的收入（revenue per line）**。它混合了订单收入和明细行数。这和平均订单金额不同，它回答的是另一个问题，并且依赖 `order_lines`。 该指标需要两个组成部分：
- **总收入**：订单粒度；
- **总明细行数**：明细粒度。

即使还没有编写 Ossie YAML，也能看出为什么数据集作用域不够。如果把这个指标放在 `orders` 上，它就需要引用 `order_lines`。而核心规范规定，这对数据集作用域指标是 **不合法的**。因此，它属于模型作用域，在模型作用域表达式可以用完全限定名同时引用 `orders.net_amount` 和 `order_lines.line_number`。

```mermaid
graph LR
    A["需要两种粒度 营收在订单粒度 明细行在 order_line 粒度"] --> B["join 带来重复风险 订单 join 到明细行会复制订单行 对 join 后的行直接求和会虚增营收"]
    B --> C["作用域边界 数据集作用域指标不能引用另一个数据集 跨数据集比率应归模型作用域"]
    C --> D["模型指标表达式 用限定字段名定义 revenue_per_line 为 SUM 加 COUNT 之比"]
```
> *图 2：为什么「每行营收」逼着你用模型作用域*

### 7.1 用数据集字段定义一个模型作用域指标

```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(orders.net_amount) / COUNT(order_lines.line_number)
    datatype: Decimal
    description: 总收入除以订单明细行数。
```

这在模型作用域是合法的，因为模型作用域指标的表达式可以用 `dataset.field` 引用跨数据集的字段。规范还指出模型作用域指标 **不能引用源列**，因此这里只使用字段。在测试数据样例上，预期结果是：
- 总收入 = `160`。
- 总行数 = `3`。
- 每行收入 = `160 / 3` ≈ `53.3333`。

注意我们避免了什么问题。要是当初硬把它塞进 `orders.metrics`，写成：
```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(net_amount) / COUNT(order_lines.line_number)
```

这就违反了数据集作用域指标规则，因为它引用了另一个数据集。数据集级作用域并不是 “默认放置指标的位置”，而是指标能够独立基于其所属数据集关系进行计算的位置。 因此：
- 只依赖当前数据集字段的指标，才适合放在 `datasets[].metrics`；
- 需要跨数据集引用字段、关联关系或不同粒度数据的指标，应放在模型根节点的 `metrics`。

## 8. 使用 `AGG` 在模型级指标中复用数据集指标

模型作用域也是你精心搭建跨数据集指标词汇表的地方。规范允许模型作用域指标复用数据集作用域指标，但只能通过特定机制：`AGG(dataset.metric)`，其中参数必须是单个数据集指标引用，并且调用不能包含 `FILTER (WHERE ...)` 子句。

规范还明确规定了以下限制：
- 不能不加 `AGG` 就直接写 `orders.total_net_amount` 去引用一个数据集指标。必须用 `AGG` 包裹。
- 在模型作用域指标里，不能对 **字段** 施加 `AGG` 用。在这个作用域下，`AGG` 是专门留给计算数据集级指标引用用的。
- 不能对 **模型作用域指标** 再施加 `AGG`。

这样就得到一个清爽的分层：
- 数据集作用域指标在单个数据集上定义可复用的度量；
- 模型作用域指标把它们当作积木来用。

### 8.1 示例：把平均订单金额做成一个复用数据集指标的模型作用域指标

我们已经有 `orders.total_net_amount` 和 `orders.order_count` 两个数据集作用域指标了。模型作用域指标可以复用它俩：
```yaml
metrics:
  - name: avg_order_value_model
    expression:
      sql: AGG(orders.total_net_amount) / AGG(orders.order_count)
    datatype: Decimal
    description: 由数据集作用域指标计算出的平均客单价。
```

这比把 `avg_order_value` 放在数据集级更好吗？有时是的。如果你希望在模型层维护一个统一的平均订单金额口径，这种模式可以让核心度量保留在 `orders` 中，并在模型作用域定义精心打磨的比率指标。 这是必需的吗？不是。它只是一种建模选择。 在该测试数据样例中，预期结果仍然是 **80**。

```mermaid
graph LR
    A["数据集上的基础度量 把 orders 的 total_net_amount 与 order_count 定义为数据集作用域指标"] --> B["不能直接引用指标 模型指标不能裸写 orders 指标引用 规范禁止"]
    B --> C["AGG 是复用闸门 模型指标只能通过 AGG 引用数据集指标"]
    C --> D["模型作用域派生比率 把 avg_order_value_model 定义为两个 AGG 之比"]
```

> *图 3：如何从模型指标安全地复用数据集指标*

## 9. 实际中的关联陷阱：指标作用域与计算语义如何交汇

到目前为止，作用域判断都围绕"我能否引用所需的名称"。但在真实分析系统中，更难的问题是：**当用户去 join 别的表时，这个指标还能保持正确吗？** 上游文档把这个问题分两层来处理：

- **核心规范** 定义如何声明指标，以及不同位置允许使用哪些表达式，包括把 `AGG(dataset.metric)` 定为模型作用域指标唯一合法的复用机制。
- **关系语义草案** 则规定了一种查询接口：在其中数据集作用域指标是 **度量**，通过 `AGG()` 计算，并提供正确性保证。

作用域与计算语义之间的关键联系是：
- 如果指标是 **数据集作用域** 的，关系语义草案会将其视为该数据集关系上的度量列。消费方查询通过 `AGG()` 计算该度量。
- 如果指标是 **模型作用域** 的，关系语义草案规定，模型作用域指标不会在该接口中作为度量列暴露。它们在该接口中没有声明的归属关系。

这意味着，数据集级指标才是直接参与关系语义草案中 “度量” 契约的指标。该契约围绕行标识展开，用于防止关联重复导致度量被放大。草案基于输出分组所对应的源行集合定义计算语义，并声明了多项保证，包括切片、切块响应能力，以及关联后不发生重复计算。

本文并不声称某个具体引擎实现了这些保证。它作为**建模指南**仍然有价值，因为它告诉你 Ossie 想在查询接口层标准化什么。**数据集作用域天然对齐「度量」这个概念**；**模型作用域则对齐跨数据集计算**——后者在查询层可能需要一个刻意指定的归属关系，或者一个宽表接口，具体取决于消费者。

### 用夹具做一次具体的 sanity check

拿 `orders.total_net_amount` 来说。如果消费者查询把 orders join 上 order_lines，我们已经看到：对 join 后的行做裸 `SUM(orders.net_amount)` 会得到 `260`，作为订单总营收它是错的。

关系语义草案描述的是另一种消费模式：度量通过 `AGG(measure)` 求值，从而让 join 不会把结果撑大。在那套设定下，度量的行标识会阻止重复的 join 行被计算两次。同样，这是**关于查询接口的规范表述**，不是 Dremio 或任何其它系统的运行时承诺。

那这跟作用域有什么关系？如果你把「总营收」留在**数据集作用域**，它就能成为数据集关系上的一列**度量**；如果你改为在**模型作用域**用 `SUM(orders.net_amount)` 定义总营收，那么按关系接口草案，这个指标就**不是**数据集度量了。工具也许照样能算出来，但它落在了那份文档所描述的「度量契约」之外。

**作用域并不能神奇地修好扇出。但作用域能决定——你能否参与进那套「为规避扇出错误而设计的、基于度量的查询接口」。**

## 10. 常见建模错误以及规范如何帮助发现

- 错误一：把跨数据集指标放在数据集上
  - 这是最常见的错误。有人想计算 “每客户收入”，但因为它看起来像订单指标，就把它写进 `orders.metrics`。
  - 规范里甚至给了一个明确的非法示例，正是这种「数据集作用域指标引用了 `customers.id`」因而按规则不合法。
  - 修法是：
    - 将指标移动到模型作用域
    - 在单独的建模步骤中，把关联逻辑整合进数据集的源关系。
  - 在测试数据样例中，类似的错误就是试图在 `orders` 上定义「每行明细收入」。它需要 `order_lines`，因此应放在模型作用域。
- 错误二：在模型作用域指标里用非限定名
  - 模型作用域指标 **必须** 使用 `dataset.field` 形式限定字段。如果你在模型作用域写 `SUM(net_amount)`，规范认为这是不合法的，因为模型作用域指标需要使用多段名称引用字段。这样可以避免两个数据集存在同名字段时产生歧义。
  - 实用的诊断规则是：**如果你的表达式在模型根节点的 `metrics` 数组里，就扫一遍有没有裸标识符**，除函数名、字面量和关键字外，它们通常都应加上数据集名称限定。
- 错误三：把比率当成平均值
  - 这种问题经常出现在高管看板中。团队可能计算：`SUM(orders.net_amount) / COUNT(order_lines.line_number)`，却将其标记为 "Average Order Value（平均订单金额）"。
  - 可这个指标是 **每行明细收入**，不是平均订单金额。真正的平均订单金额应该是：`SUM(orders.net_amount) / COUNT(orders.order_id)`

用 Ossie 的话说：
- 真正的平均订单金额可以作为 `orders` 上 **数据集作用域** 指标。
- 每行明细收入在我们的模型里天生是 **跨数据集** 的，应归到 **模型作用域**。

于是作用域成了一种「倒逼机制」：它推着你把跨数据集的比率 **显式地命名和定义**，而不是把它们隐藏在 `orders` 的指标列表里，让消费方误以为该指标具有订单粒度含义。

## 11. 一套在任何环境都能跑的验证协议

上游文档定义了交换格式与语义，但**并没有**规定某个命令行工具或某个必须调用的校验器。所以我们不去编造命令，而是给出一套协议，你用现有用来校验 Ossie YAML 和查询数仓表的工具就能执行。

### 11.1 协议步骤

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

## 12. 我如何判定一个指标在 Ossie 里「正确的家」

对每个团队都没有唯一正确答案，但规范确实给出了硬边界，能让你做出一致的决策。

### 12.1 当数据集掌握粒度时，就放进数据集作用域

如果一个指标天然就该在某个数据集的粒度上定义，数据集作用域就是它合适的家。订单上的总营收归 orders，订单数归 orders；一个「完成率」（完成订单数除以总订单数）也归 orders——前提是它所有输入都是订单字段。

数据集作用域还能让指标**紧贴它所依赖的字段**。因为在同一个数据集里，字段和数据集指标**共享一个命名空间**，所以如果你不小心让某个指标名和字段名撞了，还能得到一次**早期的撞名检查**。

### 12.2 当指标必须靠关系才有意义时，就放进模型作用域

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
