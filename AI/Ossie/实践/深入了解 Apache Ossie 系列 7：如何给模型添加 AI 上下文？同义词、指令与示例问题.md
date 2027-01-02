---
sourceUrl: "https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/"
sourceTitle: "Add AI Context to Apache Ossie Models"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-17"
translated: true
---

# 如何给 Apache Ossie 模型添加 AI 上下文？同义词、指令与示例问题

Apache Ossie 语义模型可以在数据集、字段、关系和指标之外，一并携带"AI 上下文"。在锁定的开发快照 `b796238b4b296aa0817274dfef6f10d59952805b` 里，`ai_context` 是一等公民字段，可以出现在多个层级，取值要么是一段简单字符串，要么是一个结构化对象——对象推荐用三个键：`instructions`（指令）、`synonyms`（同义词）、`examples`（示例）。

这篇文章讲的就是用这几种确切的结构，去消解自然语言提问里的歧义、引导指标选择、在不改变查询结果的前提下把意图表达得更清楚。所有内容都以 Ossie 核心规范草稿（`0.3.0.dev0`）及其定义的元数据语义为锚。凡是运行时行为取决于消费方的地方，我都会直接点明。

### 一句话速览

- Ossie 的 `ai_context` 可以是字符串，也可以是带 `instructions`、`synonyms`、`examples` 的对象。
- 你可以在 model、dataset、relationship、field、metric 这五个层级挂 `ai_context`。
- 用 `instructions` 定义业务含义和归属，用 `synonyms` 映射用户口语，用 `examples` 示范"对的"提问形式。
- 把 AI 上下文和治理、权限分开。Ossie 也定义了诸如 `hidden` 的"扩展元数据"，并明确说它不是访问控制。

如果你正在琢磨语义模型和 AI 代理的治理问题，可以把这篇和 Dremio 关于治理、访问范围的资料配套来看。相关的入门链接有：[《在 Apache Polaris 中治理 Apache Ossie 语义模型：API、权限与范围》](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)、[《语义层治理：管控 AI 代理能访问什么》](https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/)，以及 [Dremio Apache Ossie 开发者知识库](https://developer.dremio.com/kb/apache-ossie/)。

```mermaid
graph LR
    A["模型根级<br/>全局指令设定默认值<br/>比如 revenue 指什么<br/>何时该反问澄清"] --> B["数据集级<br/>声明粒度与领域用语<br/>并警告某些计算<br/>不该用这个数据集"] --> C["字段与指标级<br/>用同义词和示例<br/>把用户术语映射到<br/>具体的列与聚合"] --> D["关系级<br/>join 指引<br/>警告行倍增风险<br/>并给出更安全的提问模式"]
```

*图 1：ai\_context 在 Ossie 模型里各层级的落点*

## Ossie 关于 AI 上下文究竟规定了什么（以及没规定什么）

Ossie 核心规范把一个语义模型文档描述为：必需键是 `version`、`name`、`datasets`。它还在模型根级定义了可选的 `ai_context`，并在数据集、关系、字段、指标这几个层级重复把 `ai_context` 标为可选。目的是在不改变字段和指标核心语义的前提下，额外挂上"给 AI 工具看的"上下文。

在锁定的这个快照里，`ai_context` 允许是：

- 一段简单字符串，用于快速备注；
- 或者一个对象。

规范的"AI Context Structure"一节给出的结构化对象，推荐三个键：

- `instructions`，字符串；
- `synonyms`，数组；
- `examples`，数组。

"推荐（recommended）"这个词很关键。规范定义了 `ai_context` 是字符串或对象，但**没有**规定代理必须如何消费它的严格运行时行为。某个消费方可能完全忽略它、部分使用它，或在排序与消歧时重度依赖它。你撰写时的任务，是造出那种"即便被 imperfectly 使用也依然正确"的上下文。

### AI 上下文是元数据，不是执行语义

Ossie 很小心地把元数据和语义分开。最清楚的例子是 `extended_metadata`：它"不改变查询结果"，并明确写着 `hidden`"不是访问控制"，消费方"绝不能（MUST NOT）依赖它来保护数据"。同样的心态完全适用于 `ai_context`——上下文可以引导，但不强制。

如果你需要强制，那得靠你的 catalog、语义层服务和查询引擎的访问控制。在 Dremio 生态里，治理和代理访问控制是一个独立课题，上面那些 Dremio 链接已有覆盖。我会把那些话题和 Ossie 的可移植元数据字段区分开，也不会超出 Ossie 规范本身所述去暗示任何产品行为。

### 你能在哪些层级挂 ai\_context

在这个快照里，`ai_context` 可用于：

- 模型根级（Model root）
- 数据集（Dataset）
- 关系（Relationship）
- 字段（Field）
- 指标（Metric）

这种分层很有用，因为歧义并不是均匀分布的。一个模型可能需要全局护栏；一个数据集可能需要领域用语；一个字段可能需要同义词和单位说明；一个指标可能需要精确定义，好让代理不把净收入、毛收入、签约额搞混。

## 夹具：两笔订单、三条明细，以及一个老生常谈的分析难题

我想要的夹具是：够小，却仍能触发真实的建模问题。下面就是我们全篇都会引用的数据夹具：

### orders 表

| order\_id | order\_date | region | status | net\_amount |
| --- | --- | --- | --- | --- |
| 1 | (date omitted) | (region omitted) | (status omitted) | 100 |
| 2 | (date omitted) | (region omitted) | (status omitted) | 60 |

### order\_lines 表

| order\_id | line\_id |
| --- | --- |
| 1 | 1 |
| 1 | 2 |
| 2 | 1 |

这个夹具暴露了一个常见的失败模式：用户问"各地区收入"，系统就把 orders join 到 order\_lines，一不小心把订单级指标重复计数了。它还暴露了第二种失败模式：即便没有重复计数，"revenue"到底指净、毛还是签约额，也因人而异。

Ossie 处理的是字段、关系、指标作用域这些机制。它并没有在运行时定义一个通用的"安全 join"。你的语义模型和消费层得配合起来。AI 上下文是降低"选错指标或在错误粒度上使用指标"这一风险的工具之一。

```mermaid
graph LR
    A["订单粒度<br/>orders 有 2 行<br/>net_amount 为 100 与 60"] --> B["明细粒度<br/>order_lines 有 3 行<br/>订单 1 出现两次"] --> C["朴素 join<br/>把明细 join 到订单<br/>得到 3 行<br/>重复了订单 1 的收入"] --> D["错误总额<br/>join 后对 net_amount 求和<br/>得到 260<br/>而正确答案是 160"]
```

*图 2：跨 orders 与 order\_lines 的收入重复计数风险*

## 搭好 Ossie 模型骨架，并在正确的层级挂上 ai\_context

在锁定快照里，一份独立的 Ossie 文档在根级只包含一个语义模型。早先的形态用过一个 `semantic_model` 数组。快照明确把数组形态称为破坏性变更，并说当前 schema"只接受扁平文档结构"。当你从旧博文或旧仓库复制粘贴示例时，记得这一点。

下面是一份完整的模型草稿，重点放在 AI 上下文部分。数据集和指标的形态都遵循规范。SQL 表达式刻意写得简单，且不超出规范所述范围。

```yaml
version: 0.3.0.dev0
name: orders_ai_context_demo
description: |
  Minimal model to show how ai_context can reduce ambiguity in common
  “revenue” and “bookings” questions.
ai_context:
  instructions: |
    Prefer model metrics and dataset metrics over raw fields when a question
    asks for totals, revenue, or bookings.

    “Revenue” in this model defaults to net revenue (orders.net_amount).
    Gross revenue and bookings are defined explicitly as separate metrics.

    If a question asks for “order value” without saying net or gross,
    ask a clarifying question.
  synonyms:
    - "sales"
    - "revenue"
    - "bookings"
  examples:
    - "What is net revenue by region for completed orders?"
    - "Show bookings by month"
    - "How many orders were created last week by region?"

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    description: Order header grain. One row per order.
    ai_context:
      instructions: |
        Use this dataset for order header analysis.
        This is the correct grain for order-level revenue.

        net_amount is owned by Finance and is the default “revenue”.
        gross_amount and bookings are separate concepts and must be requested
        explicitly.
      synonyms:
        - "order header"
        - "purchases"
      examples:
        - "Net revenue by region"
        - "Orders by status"

    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
        description: Order identifier.
        ai_context:
          synonyms:
            - "order"
            - "order number"

      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
        description: Date the order was placed.
        ai_context:
          synonyms:
            - "purchase date"
            - "transaction date"

      - name: region
        expression:
          sql: region
        datatype: String
        description: Selling region at order creation time.
        ai_context:
          synonyms:
            - "sales region"
            - "territory"

      - name: status
        expression:
          sql: status
        datatype: String
        description: Order lifecycle status.
        ai_context:
          instructions: |
            Use status for filtering when a question says “completed”,
            “canceled”, or “pending”.
          synonyms:
            - "state"
            - "order status"

      - name: net_amount
        expression:
          sql: net_amount
        datatype: Decimal
        description: |
          Net revenue for the order.
          Owner: Finance.
        ai_context:
          instructions: |
            Treat net_amount as net revenue.
            If a user asks for revenue without a qualifier, use net_amount.
          synonyms:
            - "net revenue"
            - "net sales"
            - "revenue"

    metrics:
      - name: order_count
        expression:
          sql: COUNT(order_id)
        datatype: Integer
        description: Count of orders.
        ai_context:
          synonyms:
            - "number of orders"
            - "orders"
          examples:
            - "Orders by region"

      - name: total_net_revenue
        expression:
          sql: SUM(net_amount)
        datatype: Decimal
        description: Total net revenue.
        ai_context:
          instructions: |
            Default revenue metric for finance reporting.
          synonyms:
            - "net revenue"
            - "total revenue"
            - "sales"
          examples:
            - "Net revenue by region"

  - name: order_lines
    source: sales.public.order_lines
    description: Order line grain. Many lines per order.
    ai_context:
      instructions: |
        Use this dataset for line-level analysis.
        Do not compute order-level revenue by joining orders to order_lines
        unless the metric is designed for that join.
      synonyms:
        - "line items"
        - "items"
      examples:
        - "How many line items per order?"

    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
        description: Foreign key to orders.

      - name: line_id
        expression:
          sql: line_id
        datatype: Integer
        description: Line identifier within an order.

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
    ai_context:
      instructions: |
        Joining orders to order_lines can repeat each order once per matching line.
        Use order-level metrics from orders to avoid double counting.
      examples:
        - "Line counts by order region"

metrics: []
nonportable_extensions: []
```

### 这个模型里值得注意的地方

第一，AI 上下文出现在每一个能帮上忙的层级。模型根级设定全局默认和澄清行为；orders 数据集声明粒度和归属；net\_amount 字段声明含义以及到"revenue"的默认映射；关系则警告行倍增风险。

第二，模型只用了规范展示过的键和结构。规范把 `ai_context` 描述为字符串或对象，对象示例用的是 `instructions`、`synonyms`、`examples`——我就严格限于此。如果你所在组织想要更丰富的结构，那是 `nonportable_extensions` 的用武之地，但那样你就走到了可移植语义之外。

第三，关系里带了 `cardinality`，这是快照新增的、仅供参考的元数据。规范说基数"不暗示引用完整性、join 类型或过滤传播"。把它当成给工具的一个提示、给人的一条线索即可。

## 定义净、毛、签约额，并把归属写明白

这个话题有一个诉求特别明确：说清楚毛、净、签约额分别归谁。Ossie 并没有自带关于数据归属的、有主张的键。所以最可移植的做法，是把它写进 `description` 和 `ai_context.instructions`。

下面这套模式经得起压力：

- **字段描述**定义这一列是什么。
- **指标描述**定义聚合方式，以及它何时有效。
- **AI 上下文指令**定义如何从含糊的用户用语映射到正确的指标，以及该如何澄清。

在我们的例子里，Finance 拥有 `net_amount` 作为净收入。至于毛收入和签约额，我们需要新的字段或指标。夹具只有 `net_amount`，我不会凭空编造额外的物理列。相反，我只在你确实有对应数据源时，才示范如何把毛收入和签约额建模成独立的指标。

### 在 Ossie 里处理毛额与签约额的两种安全做法

**做法 A：有原始列时就加字段**

如果你的 `orders` 表包含 `gross_amount` 和 `bookings_amount` 列，你可以加上字段，再在数据集作用域指标里对它们聚合。这样仍在规范"字段引用源列"的规则之内。

**做法 B：有清晰定义时就加指标**

如果"bookings（签约额）"是基于 status 过滤或业务规则定义出来的指标，就把那条规则写进指标表达式。在快照里，指标表达式在 `expression.sql` 下用可移植 SQL。如果规则需要因引擎而异的过滤，你可能得用 `nonportable_dialects`——但那对 Ossie 本身是不透明的。规范说实现方"MAY ignore（可以忽略）"厂商方言条目。

由于夹具不含毛额或签约额列，本文余下部分把这些概念留在 AI 上下文里，好让工具去反问澄清，而不是悄悄编造计算。

## 当用户从不提"net\_amount"时，同义词如何帮上忙

大多数用户不会去要 `orders.total_net_revenue`。他们说的是"sales""revenue""GMV""order value""bookings""topline"。在一个没有 AI 上下文的语义模型里，消费方只能猜哪个字段或指标对得上。这一猜，常常就把多个业务定义揉成了同一个，而要等到某块看板已经被用起来了你才会发觉。

同义词是规范给你的、摩擦最低的控制手段。它也是最容易被滥用的。如果什么都是什么的同义词，同义词列表就沦为了噪音。

### 一种带诊断意识的同义词撰写法

我喜欢把同义词当作一层映射，而不是一个词汇堆。每个同义词都该能用下面某条理由来justify：

- 它是人们提问时真会打的词。
- 它在你组织里有稳定的含义。
- 它消解了某一个具体的歧义。

在我们的模型里，我把 `"revenue"` 同时设为 `net_amount` 和 `total_net_revenue` 的同义词。这是故意的，但也有风险。只有当模型根指令清楚写明"revenue 默认指净收入"时，它才安全。缺了这条指令，消费方可能会根据问句的形状，一会儿选原始字段、一会儿选聚合指标。

如果你想要更严格的行为，就把 `"revenue"` 从原始字段上去掉，只留在指标上；然后在字段指令里写"net\_amount 是净收入"，但不宣称它是同义词。这样能迫使工具在用户把 revenue 当聚合来问时优先选指标。

### 示例：能减少 join 型重复计数的同义词组

join 问题往往始于一个类似"按产品看收入"的提问，而产品这个维度待在明细粒度上。如果你的模型同时有明细度量和订单度量，同义词就可能造成无意间的混用。

两个务实动作：

- 把"revenue"类同义词只留在订单级指标上。
- 用明细数据集的 AI 指令来警告粒度错配。

正因如此，`order_lines` 数据集指令才会明确写：除非某个指标就是为那个 join 设计的，否则不要通过 join 来计算订单级收入。

```mermaid
graph LR
    A["用户提问<br/>用户用业务语言问<br/>各地区收入<br/>或按月签约额"] --> B["同义词匹配<br/>同义词把 revenue<br/>导向净收入类实体<br/>把 status 措辞<br/>导向 orders.status"] --> C["指令约束<br/>指令让求和优先选指标<br/>并对 bookings 这类<br/>未定义概念要求澄清"] --> D["更安全的输出<br/>系统选中<br/>orders.total_net_revenue<br/>或反问澄清<br/>而不是瞎猜"]
```

*图 3：ai\_context 如何改进实体选择*

## 指令如何改变提问流程——在不宣称强制的前提下

`instructions` 是你能给模型立"交通规则"的地方。写得好，它能减少错答，也减少把提示词模板硬编码到模型之外；写得差，它就变成第二份没人读的规范。

一段好的指令块有这些特质：

- 短到工具能把它塞进上下文窗口。
- 明确定义默认值。
- 点名哪些情况需要澄清。
- 点名哪些内容超出范围。

### 写引用具体实体的指令

像"对 revenue 小心点"这种含糊指令没有用。在上面那个模型里，模型根指令写的是"Revenue 默认指净收入（orders.net\_amount）"，还写了"如果一个问题问 order value 却没说净还是毛，就反问澄清"。这些句子具体，且绑定到了模型实体上。

数据集指令应该声明粒度。如果一个数据集是一订单一行，就写出来；如果是订单对应多行，也写出来。就这一句话，往往就是"聚合正确"和"聚合翻倍"的分水岭。

### 关系指令是警告行倍增的最佳落点

在 Ossie 里，关系通过字段相等来连接数据集。规范明确说 `from_columns` 和 `to_columns` 命目的是数据集字段，不是源列；也说基数仅供参考，不暗示 join 类型或过滤传播。这意味着消费方仍可能生成会倍增行的 join。

关系级的 `ai_context.instructions` 是最"就近"的警告位置。在示例里，关系说明"join 会增行"，并推荐使用订单级指标。对这个警告而言，这就是正确的作用域，因为它谈的正是这两个数据集一起用时会发生什么。

## 示例：把代理引向你真正想要的那类问题

`examples` 数组的力量被严重低估了。和同义词不同，示例能传达完整的意图。它编码的是一整套模式：哪些字段重要、隐含什么粒度、典型过滤有哪些。

规范示例给出的是像"Show total sales last month."这样简单的问句字符串。这就够了，别过度设计。在每个关键层级放五到十条示例，通常比在模型根堆五十条更有用。

### 覆盖歧义点的示例组

对这个模型，歧义点有：

- "Revenue"可能指净、毛或签约额。
- 订单指标不应在明细粒度上计算。
- status 过滤会改变"orders"和"revenue"的含义。

下面这些问题可以直接粘到相应位置的 `ai_context.examples` 里。

```yaml
ai_context:
  examples:
    - "Net revenue by region for completed orders"
    - "Order count by status and week"
    - "Net revenue month to date"
    - "Bookings by month (clarify booking definition)"
    - "Average net revenue per order by region"
```

注意 bookings 那条示例带了一个括号补充。规范允许示例是任意字符串，不限制其内容。如果你的消费工具会把括号剥掉，就把那句提醒挪到 instructions 里。无论哪种，重点都是铺垫一个"澄清步骤"。

## 一次带真实歧义的小型指标选择评估

现在到实操部分。假设某个消费工具正尝试把自然语言映射到模型实体。Ossie 没有定义这套算法。但你依然可以把 AI 上下文设计好，让一个合理的算法做出更优的选择。

下面是针对我们模型的一次小型、显式的评估。把它当作你自己的语义层或代理集成的测试协议来用——即便你的系统不是确定性的，也能拿它做代码评审。

### 这个模型里的候选实体

| 实体 | 类型 | 粒度 | 关键同义词 |
| --- | --- | --- | --- |
| orders.net\_amount | field | order | net revenue, revenue |
| orders.total\_net\_revenue | metric | aggregate | net revenue, total revenue, sales |
| orders.order\_count | metric | aggregate | orders, number of orders |
| orders.region | field | order | sales region, territory |
| orders.status | field | order | state, order status |

### 评估用例

**用例 1："revenue by region"**

- 歧义：revenue 可能映射到字段，也可能映射到指标。
- 推荐选择：`orders.total_net_revenue`，按 `orders.region` 分组。
- 理由：模型根指令说 revenue 默认指净收入，且求和时优先选指标。

**用例 2："net amount by region"**

- 歧义：仍可能意味着聚合，但措辞指向了字段名。
- 推荐选择：澄清聚合意图，或默认求和。如果你的工具必须自己拍板，就用 `orders.total_net_revenue`，并把这一假设显式呈现出来。
- 理由：用户很少会在"按地区"时还要原始行值而不聚合，示例也强化了求和。

**用例 3："bookings by region"**

- 歧义：bookings 在本模型里没有被定义为字段或指标。
- 推荐选择：反问澄清，不要用净收入来顶替。
- 理由：模型根指令说 bookings 是独立的、必须显式请求；模型里也有会触发澄清的示例文本。

**用例 4："revenue by region and line\_id"**

- 歧义：把订单收入和明细粒度混在了一起。
- 推荐行为：警告这个问题混合了粒度，并给出替代方案，比如"订单粒度下按地区的收入"，或"按地区的明细条数"。
- 理由：关系指令和 order\_lines 数据集指令都警告过 join 行倍增。

最后一个用例，正是现实中把看板算崩的那类。最好的结果是向用户反问一句。Ossie 给了你一个结构化的地方来存放这条策略，让它不必在每个代理里被重新发明一遍。

## 用夹具给出的具体预期结果（以及它们证明了什么）

尽管 Ossie 是元数据规范而非运行时，你依然能为基本的指标含义定义预期结果。用这个夹具，`orders.total_net_revenue` 在所有订单上计算时应等于 `100 + 60 = 160`；`orders.order_count` 应等于 `2`。

这些不是性能基准，而是对一个最小数据集的正确性检查。它们同时也暴露了重复计数的风险：

- 一共有 3 条 order line。
- 如果消费方把 orders 朴素地 join 到 order\_lines，再对每条 join 行求 `orders.net_amount` 的和，订单 1 就会出现两次。
- 这个朴素 join 后的和会是 `100 + 100 + 60 = 260`。

你的语义层在遇到收入类问题时不该给出 260。Ossie 单独无法保证这点，但你可以通过关系指令和指标设计，把出现该结果的概率压低。

### 无歧义测试协议（不涉及引擎专属命令）

1. 把夹具以 `orders` 和 `order_lines` 两张表加载进你的数据库。
2. 注册你的 Ossie 消费方，或用其它方式让它指向这份模型 YAML。
3. 通过消费方发起一个查询，请求 `orders.total_net_revenue`，不带任何分组。
4. 预期结果：160。
5. 再发起一个查询，请求 `orders.order_count`。
6. 预期结果：2。
7. 发起一个查询，请求按地区的收入、但带上明细属性。确认系统会警告或阻止翻倍结果——具体取决于你的治理策略。

诸如确切查询接口、校验命令或 API 调用这类细节，取决于你的 Ossie 消费方。Ossie 规范没有定义 CLI，也没定义必须实现的服务端点，所以我不会在这里凭空造一个。

```mermaid
graph LR
    A["加载夹具<br/>按指定行建<br/>orders 与 order_lines 表"] --> B["注册模型<br/>让 Ossie 消费方<br/>指向这份 YAML 文档"] --> C["提出针对性问题<br/>跑一遍问题包<br/>记录选中的字段<br/>指标与任何澄清"] --> D["核对预期结果<br/>确认 total_net_revenue<br/>为 160<br/>order_count 为 2<br/>混合粒度问题触发警告"]
```

*图 4：用小夹具测试映射正确性的协议*

## 把元数据和运行时行为、权限强制分开

人们很容易一不小心就把 AI 上下文当成策略。Ossie 没有定义策略强制，它定义的是模型结构和表达式的可移植语义。

### Ossie 能可移植地做到的事

- 定义数据集、字段、关系和指标。
- 定义名称解析规则，包括：模型作用域指标用 `dataset.field` 引用字段，数据集作用域指标用不带限定名的字段名。
- 在受支持的层级，把 `ai_context` 挂成字符串或对象。
- 挂上诸如 `hidden`、`group_labels` 的 `extended_metadata`，并声明它不改变查询结果。

### 取决于你消费方和平台的事

- 问题如何被解析、映射到实体。
- 关系基数是否会改变 join 规划。
- 模型指令是被应用、被忽略，还是被部分应用。
- 权限强制，以及某个代理能否看见或查询特定实体。

这对治理很关键。你可能把模型暴露给一个只有部分访问权的代理；你可能还想为"盘点类"工作流采取只读姿态，包括那些不该改动 catalog 状态的、类 MCP 的连接器。这些都是运行时的选择，不是 Ossie 的 schema 字段。要用你平台的治理能力来做这些，而把 `ai_context` 当作"在允许范围内帮你少犯错"的引导。

对于在 Dremio 生态里工作的读者，把 Dremio 的治理文章当作下一站：[《语义层治理：管控 AI 代理能访问什么》](https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/)和[《在 Apache Polaris 中治理 Apache Ossie 语义模型：API、权限与范围》](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)。保持清晰的心智模型：Ossie 描述的是可移植元数据；谁能做什么，由你的 catalog 和执行层决定。

## 经得住评审的实战撰写模式

除非你采纳几条约束，否则 AI 上下文的撰写很快就乱成一团。以下是我觉得对团队可靠可用的几种模式。

### 模式 1：默认放模型根，例外放叶子

模型根是用来声明"revenue 指净收入"这类默认的地方。字段级指令只在需要时才覆盖它。如果你把同一条指令在十个地方各写一遍，它迟早会漂移。

### 模式 2：用同义词映射用户语言，而不是内部黑话

用户说的是"order value""sales"，他们很少说"net\_amount"。用同义词把这两个世界连起来，但要诚实。如果"sales"在营销材料里有时指毛额，那就别在没有澄清指令的情况下把它映射到净收入。

### 模式 3：用示例编码用户常常忘记提的过滤条件

对订单而言，"revenue"往往隐含"已完成订单"。你可以把这点写进示例，也写进 status 字段指令。关键是要以"引导"的口吻来写——规范并没有定义某种能强制过滤的机制。

### 模式 4：关系指令应提到粒度和倍增风险

这里是防止意外算出 260 的地方。用一句简短警告，再配一个推荐的替代问题。替代问题很重要，因为它给了代理一个"次优但正确"的走法。

### 模式 5：别把敏感数据放进 ai\_context

AI 上下文是那种可能在 UI、日志或提示词里被展示出来的元数据。规范没有定义脱敏机制。别让秘密进到它里面。如果你需要把某字段标为敏感，那是治理和分级问题，超出 Ossie 核心规范所定义的范围。

## 两个可复用的小工件

### 工件 1：用于 PR 评审的紧凑 ai\_context 检查清单

```yaml
ai_context_review_checklist:
  - "At model root: define default meaning for revenue and order value"
  - "At each dataset: state the grain in one sentence"
  - "At each relationship: warn about row multiplication when cardinality is ManyToOne or OneToMany"
  - "For key metrics: include at least 2 examples that show typical filters"
  - "For overloaded terms (revenue, bookings): require a clarifying instruction"
  - "Do not treat extended_metadata.hidden as access control"
  - "Avoid sensitive information in any ai_context text"
```

### 工件 2：用于测试映射质量的最小"问题包"

```yaml
question_pack:
  - question: "revenue"
    expected_behavior: "Ask a clarifying question or default to net revenue per model instructions"
  - question: "revenue by region"
    expected_entity: "orders.total_net_revenue"
    expected_group_by: "orders.region"
  - question: "orders by status"
    expected_entity: "orders.order_count"
    expected_group_by: "orders.status"
  - question: "bookings by month"
    expected_behavior: "Clarify bookings definition and do not substitute net revenue"
  - question: "revenue by region and line_id"
    expected_behavior: "Warn about mixed grain and suggest an alternative"
```

这个问题包足够小，你可以手动在 UI 里、在代理对话里、或围绕你的实体链接器写个单元测试来跑。重点不是逼出唯一正确的实现，而是当你改了同义词或指令、导致结果悄然变差时，能把它检测出来。

## 关于 0.3.0.dev0 规范易变性的说明

这个快照的核心规范被明确标为"DRAFT version（草稿版）"，并说 schema 在 0.3.0 正式发布前可能改变。请把这些特性当作该快照的开发期行为，而非每个环境下的稳定性承诺。

该快照还记录了相对更早快照的破坏性变更，包括移除 `semantic_model` 数组包装、把 `custom_extensions` 重命名为 `nonportable_extensions`。如果你现有的工具链还按旧形态来，请先更新模型文档结构，再去迭代 AI 上下文。

## 参考来源

- [Apache Ossie Core Metadata Specification（锁定快照 b796238b4b296aa0817274dfef6f10d59952805b）](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/](https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/)
- [https://developer.dremio.com/kb/apache-ossie/](https://developer.dremio.com/kb/apache-ossie/)

## 接着看下一个示例

- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Apache Ossie Ontology Mappings: Connect Business Concepts to a Semantic Model](https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/)
