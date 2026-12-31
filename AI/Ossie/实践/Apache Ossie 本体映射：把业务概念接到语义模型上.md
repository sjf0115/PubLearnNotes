---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/"
sourceTitle: "Apache Ossie Ontology Mappings: Connect Business Concepts to a Semantic Model"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-17"
translated: true
---

# Apache Ossie 本体映射：把业务概念接到语义模型上

本体映射（ontology mapping）是业务语言与语义模型之间缺失的那座桥。在 Apache Ossie 里，你先在本体（ontology）中定义业务概念，再在语义模型中定义数据集和字段，然后写一份**独立的映射文档**，明确说出 `ORDERS.net_amount` 这样的数据集字段如何变成一个 `Amount` 值、这个值又如何成为 `Order.net_amount` 这条本体关系中的最终角色。

本文聚焦于锁定在提交 `b796238b4b296aa0817274dfef6f10d59952805b` 的 Ossie 开发快照中的映射文档形态。该快照版本号为 `0.3.0.dev0`，明确未发布且可变，所以这里的一切行为都请按"开发期行为"对待，而不是跨读取器、跨 catalog、跨查询引擎的保证。映射规范本身为厂商特定扩展留了口子，而本体解析（ontology resolution）是实现相关的。

想看 Ossie 与 Dremio 对开放语义交换的整体论述，可以先读这几篇 Dremio 链接：

- [Apache Ossie（孵化中）：Open Semantic Interchange 的新名字](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/)
- [在 Apache Polaris 中治理 Apache Ossie 语义模型](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [Apache Ossie 知识库](https://developer.dremio.com/kb/apache-ossie/)

## 摘要

- Ossie 本体定义的是具有业务含义的概念与关系。
- Ossie 映射文档是一份独立文件，恰好引用**一个**本体和**一个**语义模型，然后把模型字段映射到本体概念和关系上。
- 身份映射（identity mapping）解决"如何找到那个对象"——在 Ossie 里由 `identify_by` 声明的标识关系驱动。
- 角色映射（role mapping）解决"如何为关系角色供给对象"——在 Ossie 里通过 link mapping 树表达，避免在每条关系里重复写"我怎么找到这个 Order 对象"的逻辑。
- 文档校验是 schema 层的。非空标识符、多重性、`requires` 约束这类填充规则写在体规范里，但**是否强制取决于消费方**。

## Ossie 所说的"本体"和"映射"是什么

在 Ossie 本体规范中，本体是由概念、关系和业务规则构成的层次化概念模型。概念分为 `EntityType` 和 `ValueType` 两类，每个概念都有一个非空唯一的 `name`。关系归属于扮演其第一角色的概念之下，每条关系用"概念名 + 关系名"拼接来标识，比如 `Person.earns`。关系具有集合语义，link 中不含 null。这些细节直接来自锁定快照（`0.3.0.dev0`）的本体规范：[ontology/ontology.md](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/ontology/ontology.md)。

映射在同一份文档的 "Ontology mappings" 一节中被讨论。关键点是：映射如今被定位为**独立的映射文档**，用 `ontology/mapping.json` 校验；内嵌在本体文档里的映射已被弃用。本体规范声明，弃用的 `ontology_mappings` 列表只是为了让既有文档还能通过校验才继续被接受，新工作应当使用独立的映射文档。`0.3.0.dev0` 的规范变更日志（[docs/spec_changes.md](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)）也强化了这种分离——把本体、模型、映射三类文档拆开，是有意为之的变更。

映射文档的顶层形态很简单：携带 `version`、`name`，对一份本体文档和一份语义模型文档的引用，外加一个 `concept_mappings` 列表。每条概念映射可以同时映射对象、映射链接，或两者都做——取决于你要填充本体的哪个部分。

这就是整个工作流的核心：本体按业务术语保持稳定，语义模型按数据集术语保持稳定，你用一份映射文档把两者连起来——而当中物理存储变化时，需要改的只是这份映射文档。

```mermaid
graph LR
    A["语义模型<br/>ORDERS ORDER_LINES 等数据集<br/>暴露 order_id net_amount line_nr"] --> B["本体<br/>Order Amount OrderLineItem 等概念<br/>定义含义 身份与约束"] --> C["映射文档<br/>独立文件 引用一个模型与一个本体<br/>把字段映射到概念与关系"] --> D["解析器与消费方<br/>解析引用 校验形状<br/>按映射把数据解释为本体对象与链接"]
```

*图 1：靠一份映射文档，从数据集走到业务概念*

## 具体目标：Customer 与 Order，外加一份独立映射文档

我们要建模两个业务概念：

- **Customer**：代表买家的实体概念。
- **Order**：代表客户订单的实体概念。

还会纳入 **OrderLineItem** 概念，因为它是演示 Ossie 复合身份映射（用 `referent_mappings`）最干净的例子。本体规范里就有一个复合标识概念（`OrderLineItem`）的显式示例：标识关系是 `nr` 和 `order`，并展示了嵌套 referent mapping 如何构建这个身份。我们会紧贴那个模式，不自行发明身份机制。

语义模型一侧，示例夹具是：

- `orders`：(order\_id=1, net\_amount=100)、(order\_id=2, net\_amount=60)
- `order_lines`：(order\_id=1, line\_nr=1)、(order\_id=1, line\_nr=2)、(order\_id=2, line\_nr=1)

映射文档会在表达式中使用 `ORDERS.order_id`、`ORDERS.net_amount` 这样的数据集字段，还会用到第二个数据集 `ORDER_LINES` 的 `ORDER_LINES.order_id` 和 `ORDER_LINES.line_nr`。本体规范把映射表达式描述为"在一个或多个数据集字段之上写 SQL 表达式"，其示例用的是 `DATASET.FIELD` 风格，如 `LINEITEMS.L_ORDERKEY`、`METRICS.SALES`。我们也沿用这个风格。

## 第 1 步：用业务语言定义本体

下面这份小型本体文件定义了 `Customer`、`Order`、`OrderLineItem`，以及夹具所需的值类型 `OrderId`、`LineNr`、`Amount`。它遵循锁定的本体 schema：

- 根键是 `concepts` 而不是 `ontology`——这与变更日志里描述的 `0.3.0.dev0` 破坏性变更一致。
- 概念用自己的 `name` 字段命名。
- 值类型继承内建值概念，如 `Integer` 和 `Decimal`。
- 实体类型可以用 `identify_by` 声明一条或多条标识关系。

```yaml
name: CommerceOntology
version: 0.3.0.dev0
description: Business ontology for customers and orders.
concepts:
  - name: OrderId
    type: ValueType
    extends: [Integer]
    description: Business identifier for an order.

  - name: LineNr
    type: ValueType
    extends: [Integer]
    description: Line number within an order.

  - name: Amount
    type: ValueType
    extends: [Decimal]
    description: Monetary amount.
    requires:
      - "Amount > 0.0"

  - name: Customer
    type: EntityType
    description: A customer in the commerce domain.
    # Intentionally left without identify_by in this minimal example.
    # The fixture data provided for this post has no customer key.

  - name: Order
    type: EntityType
    description: A customer order.
    identify_by: [nr]
    relationships:
      - name: nr
        roles:
          - concept: OrderId
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderId}"

      - name: net_amount
        roles:
          - concept: Amount
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} has net amount {Amount}"

  - name: OrderLineItem
    type: EntityType
    description: A line item within an order.
    identify_by: [nr, order]
    requires:
      - "OrderLineItem.nr"
      - "OrderLineItem.order"
    relationships:
      - name: nr
        roles:
          - concept: LineNr
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} has line number {LineNr}"

      - name: order
        roles:
          - concept: Order
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} belongs to {Order}"
```

### 为什么夹具填不出 Customer，本体里还是要留着它

映射文档只能映射语义模型暴露的东西。本文的夹具只有订单和订单明细，没有客户键。与其编造一个客户键或编造数据集列，这份本体把 `Customer` 留作一个业务概念占位符，把可运行的映射集中在 `Order` 和 `OrderLineItem` 上。

这种分离正是拥有本体的一个实际好处：即便某个具体的语义模型没有装下填充每个概念所需的全部数据集，你也可以携带稳定的业务定义。

## 第 2 步：描述语义模型的数据集与字段

映射规范在"数据集和字段如何声明"上引用的是"Ossie 核心语义模型规范"，而本体规范的映射一节默认数据集字段名已存在、可供表达式引用。本文所依据的上游文档里并不包含核心语义模型文档本身，所以我不在这里断言一份完整语义模型文件的精确形状。

能从上游文档确有把握地断言的，是映射表达式使用的命名约定。本体映射示例里的表达式引用数据集名和字段，如 `PERSONS.SSN`、`LINEITEMS.L_ORDERKEY`、`METRICS.SALES`。所以对我们的夹具，假定语义模型暴露了名为 `ORDERS` 和 `ORDER_LINES` 的数据集，字段为：

- `ORDERS.order_id`
- `ORDERS.net_amount`
- `ORDER_LINES.order_id`
- `ORDER_LINES.line_nr`

如果你需要确切的语义模型 YAML 及其经 schema 校验的形状，请以 Apache Ossie 官方文档和 Dremio Ossie 知识库为起点：[https://developer.dremio.com/kb/apache-ossie/](https://developer.dremio.com/kb/apache-ossie/)。数据集与字段命名之外的任何键，这里都是有意省略的。

## 第 3 步：写一份独立的映射文档

锁定的本体规范把映射文档定义为一份独立文件，必备部件是：

- `version`、`name`；
- `ontology_ref` 和 `semantic_model_ref`，各含必填的 `name` 和可选的 `iri`；
- `concept_mappings`：每条概念映射把一个概念映射到 `object_mappings` 和/或 `link_mappings`。

下面这份映射文档干三件事：

1. 映射 `Order` 对象：把 `ORDERS.order_id` 映射到标识关系 `Order.nr` 所使用的标识值类型（`OrderId`）。
2. 映射关系 `Order.net_amount`：提供一个由 `ORDERS.net_amount` 计算出的 `Amount`。
3. 映射 `OrderLineItem` 对象：使用复合身份——映射行号、并嵌套 referent mappings 来映射所属 `Order` 对象，做法与本体规范展示 `OrderLineItem` 的方式完全一致。

```yaml
version: 0.3.0.dev0
name: CommerceModelToOntologyMapping
description: Maps ORDERS and ORDER_LINES datasets into the CommerceOntology.

ontology_ref:
  name: CommerceOntology
  iri: ./commerce.ontology.yaml

semantic_model_ref:
  name: CommerceSemanticModel
  iri: ./commerce.semantic_model.yaml

concept_mappings:
  - concept: Order

    # Identity mapping: Order objects are located through Order.nr, which is a simple identifier.
    object_mappings:
      - expression: ORDERS.order_id

    # Role mapping: map fields into relationships grouped under Order.
    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.nr
              expression: ORDERS.order_id
        children:
          - object_mapping:
              concept: Amount
              expression: ORDERS.net_amount
            relationship: net_amount

  - concept: OrderLineItem

    # Compound identity mapping: uses identifying relationships nr and order.
    object_mappings:
      - referent_mappings:
          - relationship: nr
            expression: ORDER_LINES.line_nr
          - relationship: order
            referent_mappings:
              - relationship: Order.nr
                expression: ORDER_LINES.order_id
```

### 用 Ossie 的术语解释这份映射文档在做什么

本体规范把映射机制拆成对象映射和链接映射。

**对象映射（object mappings）** 填充一个概念的对象。规范说：当概念是值类型、或具有简单标识符的实体类型时，对象映射可以就是一条 SQL 表达式。规范甚至给了 `Person` 的例子：`Person` 通过 `Person.nr` 拥有简单标识符，映射用 `expression: PERSONS.SSN` 来定位人。我们的 `Order` 概念照同样方式建模：`identify_by: [nr]`，且 `Order.nr` 把 `Order` 连到 `OrderId` 值类型。这就是为什么 `Order` 的对象映射一条 `expression: ORDERS.order_id` 就够了。

**Referent mappings** 服务于那些"并非由单一值类型简单标识"的实体概念。本体规范映射一节把 referent mappings 描述为一个以标识关系名为键的列表，每条给出计算标识值的表达式，并附有 `OrderLineItem` 的完整复合身份示例。我们的 `OrderLineItem` 映射紧贴那个结构，包括在 `order` 下的嵌套映射——因为 `Order` 本身是一个实体。

**链接映射（link mappings）** 填充归属于该概念的关系。规范把链接映射定义为一种树结构：每个节点映射到对象元组，并可选地指明一个关系（relationship），该关系的 link 就包含这些元组。这正是避免在 `Order` 下每条关系都重写一遍"找 Order 对象"逻辑的办法。在我们的映射里，根节点经由 `Order.nr` 映射到 `Order`，子节点再映射 `Amount` 角色并点名 `net_amount` 关系。

```mermaid
graph LR
    A["根元组<br/>经标识关系 Order.nr<br/>用 ORDERS.order_id<br/>referent 映射到 Order 对象"] --> B["子元组扩展<br/>把 ORDERS.net_amount<br/>映射为概念 Amount 的对象"] --> C["填充关系<br/>子节点点名 net_amount<br/>生成 (Order, Amount) 链接"] --> D["复用<br/>根节点的 Order 映射<br/>可供其他 Order 关系复用<br/>不必重复身份逻辑"]
```

*图 2：Order.net_amount 的 link mapping 树*

## 身份映射 vs 角色映射：怎么调试两者的差别

我在实践中见到的映射失败，多数是把对象身份和关系角色混为一谈。Ossie 的映射 schema 强迫你把两者拆开——这是好事——但也意味着你需要一套方法来诊断到底哪一侧错了。

### 身份映射：你能不含糊地指认那个对象吗

身份映射回答的是："这个模型里的一个 Order 对象到底是什么？我之后怎么再次引用它？"在 Ossie 本体规范中，首选标识符（preferred identifier）的机制是：

- 实体类型通过一条或多条**标识关系**来引用；
- `identify_by` 数组列出构成首选标识符的关系名；
- 标识关系永远是二元的，且其第一角色由被引用的实体扮演。

我们的本体里，`Order` 由 `nr` 标识；这条关系是二元的，把 `Order` 连到 `OrderId`。

我们的映射据此写下：

```yaml
object_mappings:
  - expression: ORDERS.order_id
```

如果消费方无法从这条表达式构建出稳定的 `Order` 对象，那么每个需要 `Order` 的下游关系都会晃。

不需要任何专门工具就能做的具体诊断检查：

- **查标识完备性**：每个参与订单事实的行，order id 是否都非空。本体规范说关系的 link 不含 null。消费方可能拒绝 null、丢行、或直接报错。
- **查标识唯一性**：`Order.nr` 上的 `OneToOne` 多重性描述的是一种函数约束——本体规范把二元关系的 `OneToOne` 定义为双向都是多对一。如果两张不同的订单共享同一个 `OrderId`，标识符就塌缩了。
- **查类型对齐**：`OrderId` 继承 `Integer`。如果你的字段是字符串，要么在映射表达式里转型，要么改本体的值类型。映射规范称表达式为 SQL，转型在消费方支持的表达式语言范围内；但具体的可移植函数集，超出了本体映射这节文档的范畴。

### 角色映射：你能可靠地填充关系的最后一个角色吗

角色映射是把关系的 link 构造成元组。例如 `Order.net_amount` 是二元关系：第一角色是 `Order`，第二角色是 `Amount`。它的 link mapping 必须可靠地提供这两个对象。

link mapping 树就是为编码这种结构而设计的。我们的映射里，根节点产出 `(Order)` 元组，子节点在父元组上扩展出一个 `Amount`，产出 `(Order, Amount)` 元组。

如果 `Order` 身份映射没问题、但 `Order.net_amount` 的结果仍然不对，把注意力放在最后一个角色上：

- **值类型约束**：我们的 `Amount` 概念带 `requires: [ "Amount > 0.0" ]`。本体规范把 `requires` 描述为约束概念填充集的表达式。某个消费方是否强制它，是实现相关的。若强制，零值和负值会被拒绝或过滤掉。
- **多重性预期**：`Order.net_amount` 上的 `ManyToOne` 表示每个 Order 在该角色上至多一个 Amount。如果你的数据集对同一 order id 产出两个不同的净额，你就是在制造互相冲突的 link。

```mermaid
graph LR
    A["确认身份输入<br/>检查 ORDERS.order_id<br/>这类标识字段<br/>对每行都存在且稳定"] --> B["确认标识符规则<br/>核对 identify_by 与多重性<br/>如 Order.nr 的 OneToOne<br/>避免碰撞"] --> C["确认角色取值<br/>核对最后角色的表达式<br/>如 ORDERS.net_amount<br/>与 Amount 大于 0 等约束"] --> D["确认元组形状<br/>link mapping 层数<br/>要匹配关系的目数<br/>按正确的角色数建元组"]
```

*图 3：身份映射 vs 角色映射的调试流程*

## 引用解析与 schema 校验：规范到底保证了什么

映射文档有两类正确性检查：schema 校验器能做的检查，以及需要真正求值表达式和填充集才能做的检查。

### Schema 校验管的是文档形状和必填字段

本体规范说映射文档用 `ontology/mapping.json` 校验。从给定规范文本中，我们可以落实几条硬性要求：

- `version` 和 `name` 存在且非空。
- `ontology_ref.name` 必须非空，且等于所引用本体文档自己的 `name`。规范称此为"引用的身份"（the reference's identity）。
- `semantic_model_ref.name` 必须非空，且等于语义模型文档自己的 `name`。
- `concept_mappings` 必填。
- 每条概念映射内部，`object_mappings` 与 `link_mappings` 至少要有一个。

规范变更日志还点出了更严格的校验：非空标识符、IRI、引用和映射 SQL 表达式。这意味着一个锁定该修订版的开发期消费方，可以在 schema 校验阶段就提前拒绝空字符串。参见 docs/spec_changes.md 中的 "Non-empty ontology identifiers" 条目。

### 引用解析是实现相关的

映射规范把 `ontology_ref` 与 `semantic_model_ref` 下的 `iri` 描述为**可选**的解析位置：相对引用会相对于映射文档的位置或 base IRI 来解析；而在"catalog 按名字解析文档"的环境里，`iri` 可以省略。

最后这个措辞很重要。规范允许多种解析策略，所以你看到的行为取决于读你文件的那个 catalog 或解析器。如果要把这些文档放进 catalog，先核实：它如何按 `name` 解析、如何处理相对 IRI、是否会锁定版本。规范本身不承诺单一行为。

### 映射的跨文档唯一性

规范变更日志里有一条互操作规则，在你拥有一大堆映射时会要命："**每个语义模型与本体的组合，至多一份映射文档**。"这条规则被描述为跨文档规则——单文档校验不会检查它——日志还提到，按 `name` 解析文档的 catalog 应当拒绝同一组合的第二份映射文档。

这有直接的运营含义：如果你在仓库里发现两份映射文件引用了相同的 `ontology_ref.name` 和 `semantic_model_ref.name`，把它们合并。否则消费方可能对同一个概念映射面对互相冲突的答案。

## 可追溯性：一张能交给数据管理员的映射表

当你能展示"从语义模型字段到本体关系"的血缘时，映射会更容易治理。下面是示例映射的可追溯表，每行都指向映射文档的一个具体片段，并写明本体目标与所用的语义模型字段表达式。

| 本体目标 | 映射类型 | 语义模型字段表达式 | 在映射中的位置 |
| --- | --- | --- | --- |
| Order（经 Order.nr 的对象身份） | 对象映射（简单标识符） | `ORDERS.order_id` | `concept_mappings[Order].object_mappings[0].expression` |
| Order.nr（标识关系） | link mapping 根节点内的 referent mapping | `ORDERS.order_id` | `concept_mappings[Order].link_mappings[0].object_mapping.referent_mappings[0]` |
| Order.net\_amount（关系） | 链接映射（Amount 的角色映射） | `ORDERS.net_amount` | `concept_mappings[Order].link_mappings[0].children[0]` |
| OrderLineItem（经 nr, order 的对象身份） | 对象映射（复合标识符） | `ORDER_LINES.line_nr` 与 `ORDER_LINES.order_id` | `concept_mappings[OrderLineItem].object_mappings[0].referent_mappings` |
| OrderLineItem.nr（标识关系） | Referent mapping | `ORDER_LINES.line_nr` | `referent_mappings[0]` |
| OrderLineItem.order（标识关系） | 嵌套 referent mapping 指向实体 Order | `ORDER_LINES.order_id` | `referent_mappings[1].referent_mappings[0]` |

这类可追溯表也是治理系统挂接"审批状态"的地方。Dremio 对治理 Ossie 语义模型与访问范围的观点在前文链接的 Polaris 治理篇里有述——即便映射保持为独立工件，它在"团队如何思考权限边界"上仍是有用的背景。

## 用给定夹具推出的预期结果

这一节给出无歧义的测试协议。它不预设任何引擎、catalog 或校验器，只声明：用本文的夹具行来求值时，映射**断言**消费方应当得到什么。

### 夹具数据

把夹具表示成语义模型暴露的两个逻辑数据集：

```sql
-- ORDERS
-- order_id | net_amount
-- 1        | 100
-- 2        | 60

-- ORDER_LINES
-- order_id | line_nr
-- 1        | 1
-- 1        | 2
-- 2        | 1
```

### 应当存在哪些对象

消费方对 `ORDERS` 求值 `concept_mappings[Order].object_mappings` 时，按对象身份规则，`Order` 对象由 `Order.nr` 和 `OrderId` 值标识，映射表达式是 `ORDERS.order_id`。从夹具出发，得到两张订单：

- `OrderId` 为 1 的 `Order`
- `OrderId` 为 2 的 `Order`

消费方对 `ORDER_LINES` 求值 `concept_mappings[OrderLineItem].object_mappings` 时，复合身份说 `OrderLineItem` 对象由 (`nr`, `order`) 这对标识关系确定，其中：

- `nr` 用 `ORDER_LINES.line_nr`；
- `order` 指向一个 `Order` 对象，由 `ORDER_LINES.order_id` 经 `Order.nr` 定位。

从夹具出发，得到三条明细身份：

- (order\_id=1, line\_nr=1)
- (order\_id=1, line\_nr=2)
- (order\_id=2, line\_nr=1)

### 应当存在哪些关系链接

从 `Order` 的 link mapping 树看，子节点点名 `relationship: net_amount`，并用 `ORDERS.net_amount` 映射 `concept: Amount`。

因此，对每张订单身份，应存在一条 `Order.net_amount` link：

- Order 1 的净额是 100
- Order 2 的净额是 60

由于本体声明了 `Amount > 0.0`，这两个值都满足约束。再说一次：某个消费方到底在加载时强制 `requires`、查询时强制、还是根本不强制，是实现相关的。

```mermaid
graph LR
    A["Order 对象<br/>两个身份 OrderId 1 与 2<br/>来自 ORDERS.order_id"] --> B["OrderLineItem 对象<br/>三个复合身份 1-1 1-2 2-1<br/>来自 ORDER_LINES 两列"] --> C["Order.net_amount 链接<br/>两条 订单1-金额100<br/>订单2-金额60<br/>来自 ORDERS.net_amount"] --> D["约束检查<br/>Amount 要求大于 0.0<br/>夹具满足<br/>是否强制取决于消费方"]
```

*图 4：夹具应产出的对象与链接*

## 两个常见映射问题及推理方式

### 问题 1：link mapping 树编译通过了，关系却是空的

用 Ossie 的话说，这通常意味着根对象映射没有解析出这棵树所依赖的实体对象。在我们的例子里，如果 `Order.nr` 的 referent mapping 与 `Order` 的对象映射对不上，你就可能得到两套互不相同的"订单身份"解释。

注意我们把 `ORDERS.order_id` 用了两次：一次在 `Order.object_mappings`，一次在 link mapping 根节点的 referent mapping 里。在这个最小示例里，这份重复是刻意的，为的是让身份规则保持一致。构建更大的树时，留一份检查清单：

- referent mapping 里的关系名要和标识关系名一致。本体映射示例中，关系可以写成 `Item.nr` 这样的带前缀形式，也可以只写 `nr`；像上面的 `Order.nr` 那样显式带前缀可以消除歧义。
- 表达式要用对数据集。订单明细的身份映射里，嵌套的 `Order.nr` 用的是 `ORDER_LINES.order_id` 而不是 `ORDERS.order_id`——因为这份身份是从 `ORDER_LINES` 的行算出来的。

### 问题 2：复合身份塌缩，明细项无声丢失

复合身份映射很容易一不小心漏掉一个分量。我们的本体里，`OrderLineItem.identify_by` 同时包含 `nr` 和 `order`。如果你的映射只给了 `line_nr`、没给所属订单，那么行号 1 就会在不同订单之间撞车。

本体规范的示例对"复合键的某个分量本身是实体时要嵌套 referent mappings"写得非常明白，我们照做了。如果你看到碰撞，核验你的映射是否包含：

- `identify_by` 里每条标识关系各对应一条 referent mapping；
- 只要标识关系指向实体类型，就用嵌套 referent mapping——实体不能被直接引用，必须借它自己的标识关系来引用。

## Dremio 的位置，以及哪些是实现相关

Apache Ossie 是 Apache 体系下的开源规范工作。Dremio 参与这个生态并持续书写 Ossie，因为可互操作的语义元数据很重要。

同时，规范在若干行为上谨慎地留给实现。从给定规范文本看：被引用文档的解析可以走 IRI，也可以走 catalog 按名解析；`requires`、多重性、派生规则这类本体业务规则，本体语言里有描述，但映射文本并未声称每个消费方都必须在同一时刻、以同一方式强制每条规则。

所以，当你评估 Dremio 的某项功能、或任何厂商围绕 Ossie 映射的集成时，问三个具体问题：

- 映射文档如何解析——按 URI、按 catalog 名，还是两者都行？
- 哪些本体规则在导入时校验、哪些在查询时校验、哪些只是建议性的？
- 映射表达式如何解析——映射规范说表达式是 SQL 表达式，但本体映射一节并没有内嵌完整的 SQL 方言定义。

想要更多 Dremio 视角下"Ossie 作为开放语义交换"的上下文，读文首链接的孵化概述篇和 Polaris 治理篇。

## 可复用的工件

### 1) 本体文件：commerce.ontology.yaml

前文那份本体的独立可复制版本。

```yaml
name: CommerceOntology
version: 0.3.0.dev0
description: Business ontology for customers and orders.
concepts:
  - name: OrderId
    type: ValueType
    extends: [Integer]
    description: Business identifier for an order.

  - name: LineNr
    type: ValueType
    extends: [Integer]
    description: Line number within an order.

  - name: Amount
    type: ValueType
    extends: [Decimal]
    description: Monetary amount.
    requires:
      - "Amount > 0.0"

  - name: Customer
    type: EntityType
    description: A customer in the commerce domain.

  - name: Order
    type: EntityType
    description: A customer order.
    identify_by: [nr]
    relationships:
      - name: nr
        roles:
          - concept: OrderId
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderId}"

      - name: net_amount
        roles:
          - concept: Amount
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} has net amount {Amount}"

  - name: OrderLineItem
    type: EntityType
    description: A line item within an order.
    identify_by: [nr, order]
    requires:
      - "OrderLineItem.nr"
      - "OrderLineItem.order"
    relationships:
      - name: nr
        roles:
          - concept: LineNr
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} has line number {LineNr}"

      - name: order
        roles:
          - concept: Order
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} belongs to {Order}"
```

### 2) 映射文件：commerce.mapping.yaml

前文那份映射的独立可复制版本。它假定你的语义模型有暴露相应字段的 `ORDERS` 与 `ORDER_LINES` 数据集。

```yaml
version: 0.3.0.dev0
name: CommerceModelToOntologyMapping
description: Maps ORDERS and ORDER_LINES datasets into the CommerceOntology.

ontology_ref:
  name: CommerceOntology
  iri: ./commerce.ontology.yaml

semantic_model_ref:
  name: CommerceSemanticModel
  iri: ./commerce.semantic_model.yaml

concept_mappings:
  - concept: Order
    object_mappings:
      - expression: ORDERS.order_id

    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.nr
              expression: ORDERS.order_id
        children:
          - object_mapping:
              concept: Amount
              expression: ORDERS.net_amount
            relationship: net_amount

  - concept: OrderLineItem
    object_mappings:
      - referent_mappings:
          - relationship: nr
            expression: ORDER_LINES.line_nr
          - relationship: order
            referent_mappings:
              - relationship: Order.nr
                expression: ORDER_LINES.order_id
```

### 3) 测试协议与预期输出

用这份清单确认消费方在按预期解读映射。它不依赖任何工具，不预设 CLI 或运行时。

1. **Schema 校验**：把 `commerce.ontology.yaml` 对本体 schema、`commerce.mapping.yaml` 对锁定修订版的 `ontology/mapping.json` 做校验。确认所有标识符与表达式都是非空字符串——对应变更日志提到的更严格校验。
2. **引用解析**：确认映射文档能解析 `ontology_ref` 和 `semantic_model_ref`——按 `iri` 值解析，或按你的实现走 catalog 名称解析。
3. **对象身份**：
   - 确认对 `Order` 身份求值得到恰好两个不同的 `Order` 对象，标识为 1 和 2。
   - 确认对 `OrderLineItem` 身份求值得到恰好三个对象：(1,1)、(1,2)、(2,1)。
4. **关系链接**：确认对 `Order.net_amount` 求值得到恰好两条 link：(Order 1, Amount 100) 与 (Order 2, Amount 60)。
5. **约束行为**：如果你的消费方强制概念的 `requires` 约束，确认往夹具里塞入 ≤ 0.0 的金额会被拒绝或过滤；如果你的消费方把 `requires` 当建议，把这个行为记录为实现细节。

## 进阶：跨两个数据集映射同一个客户标识符

订单明细的例子说明了复合标识符为何重要。客户数据则带来另一种考验：一行客户数据和一行订单数据，可能从两个不同的源字段识别出**同一个**客户。有了共享标识符，两处引用会归并到同一个业务对象；而一笔复购会给该客户再添一张订单。

用客户键 41 和 42 做夹具：订单 1、订单 2 属于客户 41，订单 3 属于客户 42。预期的本体填充应是**两个客户、三张订单、三条订单-客户链接**。追踪订单 2 时，凭标识符回到客户 41。如果把"对客户 41 的物理引用"各算一个客户对象，填充结果就错了。

在本体里定义业务身份和关系。两个输入里的客户键来自同一个编号域；如果各源系统自己发号，请先把这些号码归一到同一个共享键，再下这个断言。

```yaml
version: 0.3.0.dev0
name: CustomerOrderOntology
concepts:
  - name: CustomerKey
    type: ValueType
    extends: [Integer]
  - name: OrderKey
    type: ValueType
    extends: [Integer]
  - name: Customer
    type: EntityType
    identify_by: [key]
    relationships:
      - name: key
        roles:
          - concept: CustomerKey
        multiplicity: OneToOne
        verbalizes:
          - "{Customer} is identified by {CustomerKey}"
  - name: Order
    type: EntityType
    identify_by: [key]
    relationships:
      - name: key
        roles:
          - concept: OrderKey
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderKey}"
      - name: placed_by
        roles:
          - concept: Customer
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} was placed by {Customer}"
```

语义模型命名源支撑的字段。哪怕眼下的分析场景只要订单计数，也把标识符保留在模型里——映射表达式需要那根把逻辑行连到客户对象的键。

```yaml
version: 0.3.0.dev0
name: CustomerOrderModel
datasets:
  - name: CUSTOMERS
    source: demo.customers
    primary_key: [customer_id]
    fields:
      - name: customer_id
        datatype: Integer
        expression:
          sql: customer_id
  - name: ORDERS
    source: demo.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: customer_id
        datatype: Integer
        expression:
          sql: customer_id
```

映射同时引用两份文档。客户填充集用客户数据集；关系映射则借订单上的客户字段，引用**已存在的** Customer 标识符。关系分组在 Order 概念下，因为第一角色由订单供给。

```yaml
version: 0.3.0.dev0
name: CustomerOrderMapping
ontology_ref:
  name: CustomerOrderOntology
semantic_model_ref:
  name: CustomerOrderModel
concept_mappings:
  - concept: Customer
    object_mappings:
      - expression: CUSTOMERS.customer_id
  - concept: Order
    object_mappings:
      - expression: ORDERS.order_id
    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.key
              expression: ORDERS.order_id
        children:
          - relationship: placed_by
            object_mapping:
              referent_mappings:
                - relationship: Customer.key
                  expression: ORDERS.customer_id
```

再拿"缺失客户键"和"两行源数据声明同一个客户键"各重复一遍检查，并决定你的消费方应当如何处理这两种情况。对源行做一次孤儿检查（orphan check），就能在模型到达下游消费方之前发现未解析的订单引用。记录你的消费方的行为：是拒绝映射、报告未匹配引用，还是另有成文行为。锁定的 JSON schema 能核验这三份文档的形状；而预期填充集与链接计数，则是对解读这些文档的消费方的独立验收项。

## 来源

- [Apache Ossie 本体规范（锁定修订版 b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/ontology/ontology.md)
- [Apache Ossie 重要规范变更（锁定修订版 b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio 博客：Apache Ossie 孵化中](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/)
- [Dremio 博客：在 Apache Polaris 中治理 Apache Ossie 语义模型](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [Dremio 开发者知识库：Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)

## 接着看下一篇示例

- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Adding AI Context to Apache Ossie Models: Synonyms, Instructions, and Example Questions](https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/)
