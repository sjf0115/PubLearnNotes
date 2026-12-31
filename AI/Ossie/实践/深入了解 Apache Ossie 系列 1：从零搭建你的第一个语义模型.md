---
sourceUrl: "https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/"
sourceTitle: "Build Your First Apache Ossie Semantic Model in YAML"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-17"
translated: true
---

Apache Ossie 给了你一种可移植的方式，用 JSON 或 YAML 描述语义模型。思路很简单：定义数据集，定义消费方允许使用的字段，然后在你定义的字段之上定义指标。只要 YAML 保持精简合法，你就能把它存进 git、像代码一样评审、并在到达任何 BI 工具或智能体之前先用 schema 校验一遍。

本文完整走一遍一份针对单个数据集 `orders` 的 YAML 文档：定义六个字段和一个数据集作用域指标，再搭一个小测试样例数据、手工算出预期结果——让你不靠猜就能核对模型逻辑。

> 全部内容锁定在 Apache Ossie 开发快照 Commit `b796238b4b296aa0817274dfef6f10d59952805b`。该快照自报版本为 `0.3.0.dev0`，并将核心规范标记为草案；在正式发布前，Schema 仍可能发生变化。

想了解项目背景和生态定位，先读公告篇 [Apache Ossie, incubating the new name for Open Semantic Interchange](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/)；如果你已经在想自动化，顺带读 [Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)。想要 Dremio 视角的落点和导航，收藏 [developer.dremio.com/kb/apache-ossie](https://developer.dremio.com/kb/apache-ossie/)。

## 1. 摘要

- 根据固定提交版本的 `0.3.0.dev0` Schema，编写一份 YAML 文档，根节点必须包含 `version`、`name` 和 `datasets` 字段。
- 数据集必须声明字段 `fields`，因为在该快照中，键、关联关系和指标引用的是字段，而不是 `source` 对应的原始列。
- 你的数据集作用域指标 `net_revenue` 定义为 `SUM(net_amount)`。
- 你需要使用同一固定快照中的 JSON Schema 校验该 YAML。可以使用任意支持 JSON Schema Draft 2020-12 的校验器，具体实现由你的环境决定。

## 2. 什么才算有效的 Ossie 模型

在当前快照下，一份独立的 JSON 或 YAML 文档恰好表示 **一个** 语义模型。schema 要求：
- `version` 必须为常量 `0.3.0.dev0`；
- `name` 必须是非空字符串；
- `datasets` 必须是非空数组。

根节点上的其他字段皆可选，包括 `description`、`relationships`、`metrics` 和 `nonportable_extensions`。另外需要注意的是：schema **不允许** 根节点出现未知键。如果添加了 Schema 无法识别的顶层属性，校验应当失败。

在 `datasets` 中，每个数据集必须包含：
- `name`；
- `source`。

其余数据集键皆可选，包括 `primary_key`、`fields` 和 `metrics`。本教程会把这三项都加上，因为这样模型更实用，也能更早发现错误。

YAML 里还会看到一个当前快照特有的细节：表达式对象用 `expression.sql` 承载可移植形式，可选用 `expression.nonportable_dialects` 承载不透明的厂商变体。在当前快照里，schema 接受的键名就是 `nonportable_dialects`，换个名字校验不过。

这些规则之所以要紧，是因为早期的常见失败根本不是逻辑错误，而是 **结构** 错误：文件看起来是合法 YAML，但不符合 Schema，因此下游工具可能直接拒绝它，或者按照消费方自己的方式解释它。

## 3. 要建模的数据集与测试样例数据

我们要建模一个 `orders` 数据集：
- `order_id`（主键）
- `order_date`
- `region`
- `status`
- `net_amount`
- `net_revenue`（指标，数据集作用域）

为了让心智模型干净，把数据集的 `source` 视为一张 **已经带有你需要的所有列** 的表或视图。这正符合规范的核心模式：字段读 `source` 对应源列，指标读字段。 下面是用于计算预期结果的测试样例数据。包含两笔订单，外加一张独立的 `order_lines` 表。这张表仅用于演示关联查询中常见的诊断陷阱 —— 连接后导致金额重复计算。

### 3.1 测试样例数据

| 表 | order_id | order_date | region | status | net_amount | line_id |
| --- | --- | --- | --- | --- | --- | --- |
| orders | 1 | 2026-12-15 | East | shipped | 100 |  |
| orders | 2 | 2026-12-16 | West | processing | 60 |  |
| order_lines | 1 |  |  |  |  | 1 |
| order_lines | 1 |  |  |  |  | 2 |
| order_lines | 2 |  |  |  |  | 1 |

订单明细行 `order lines` 与你拿到的测试样例数据一致：`(1,1)`、`(1,2)`、`(2,1)`。订单 1 有两条明细，订单 2 有一条。 这个细节待会儿核对 `net_revenue` 时就派上用场了。

```mermaid
graph LR
    A["测试样例数据行<br/>2 笔订单加 3 行明细<br/>构成预期结果的小型真值集"] --> B["选定数据集粒度<br/>orders 视为订单粒度的事实表<br/>键为 order_id"] --> C["只暴露所需列<br/>声明 order_id order_date<br/>region status net_amount<br/>供指标引用"] --> D["定义唯一指标<br/>net_revenue 取净额求和<br/>匹配订单粒度的业务口径"]
```
> *图 1：从原始行到建模完成的 orders 数据集*

## 4. 写出完整的语义模型 YAML

下面是一个全量 YAML：只含一个数据集，没有关系、没有模型作用域指标——范围收紧，但大模型里要用的机制它都露面了。两个值得留意的编写选择：
- 数据集的 `primary_key` 用的是数据集字段名 `order_id`。在该快照中，键引用的是字段，而不是 `source` 对应的原始列。
- 指标使用不带限定符的名称 `net_amount` 引用字段。在这个快照里，数据集作用域指标用单段名引用本数据集的字段。

```yaml
version: 0.3.0.dev0
name: first_orders_model
description: Simple orders semantic model with one dataset and one metric
ai_context:
  instructions: "Use this model for basic order analysis such as revenue by date, region, and status."

datasets:
  - name: orders
    description: Order header level facts
    source:
      kind: table
      identifier: [sales, public, orders]

    primary_key: [order_id]

    fields:
      - name: order_id
        display_name: Order ID
        description: Unique identifier for an order
        datatype: Integer
        expression:
          sql: order_id
        extended_metadata:
          default_aggregation: none

      - name: order_date
        display_name: Order Date
        description: Calendar date when the order was placed
        datatype: Date
        dimension:
          is_time: true
        expression:
          sql: order_date
        extended_metadata:
          default_time_granularity: day

      - name: region
        display_name: Region
        description: Sales region for the order
        datatype: String
        expression:
          sql: region

      - name: status
        display_name: Status
        description: Current order status
        datatype: String
        expression:
          sql: status

      - name: net_amount
        display_name: Net Amount
        description: Net order amount used for revenue reporting
        datatype: Decimal
        expression:
          sql: net_amount
        extended_metadata:
          default_aggregation: sum

    metrics:
      - name: net_revenue
        display_name: Net Revenue
        description: Sum of net_amount across orders
        datatype: Decimal
        expression:
          sql: SUM(net_amount)
        extended_metadata:
          desired_direction: higher_is_better
          group_labels: [Revenue]

relationships: []
metrics: []
```

这份 YAML 故意写得很朴素，但仍然展示了固定快照中的几个重要部分。

### 4.1 为什么指标写 SUM(net_amount) 而不是 SUM(source.net_amount)

在当前快照里，数据集作用域指标的表达式 **必须** 用单段名引用已声明的字段。规范确实也允许数据集作用域指标用 `source.column` 引用源列，但那是可选项，并且属于另一套命名空间规则。对于第一个模型，建议让指标基于字段定义。

这个习惯后续会带来收益。当你决定修改 `net_amount` 的计算方式时，只需修改字段表达式；指标仍然有效，因为它定义在字段上，而不是直接定义在原始源列上。

### 4.2 为什么非要声明字段 fields

在当前快照中，数据集之上的结构，例如键、关联关系和模型作用域指标，引用的都是数据集字段，而不是源列。这是规范 “名称解析” 章节中明确描述的设计选择。数据集字段就是数据集的**公开接口**。如果省略字段，你依然可以得到一个数据集对象，但它不会向键、关联关系或可移植指标暴露任何字段名。对于大多数语义场景而言，没有字段的数据集是一条死路。

```mermaid
graph LR
    A["源列<br/>字段表达式从数据集<br/>源关系中读列"] --> B["数据集字段<br/>字段成为键与指标<br/>面对的数据集公开接口"] --> C["数据集作用域指标<br/>用单段字段名聚合<br/>如 SUM 净额"] --> D["可移植契约<br/>字段与指标之外的东西<br/>不会以可移植形式<br/>穿透到源列"]
```

> *图 2：锁定快照中的名称解析管线*

## 5. 测试样例数据的预期结果

基本正确性检查不需要跑起来的引擎。有了测试样例数据，你可以手工算出预期值，把它当作第一件诊断工具。

### 5.1 预期输出：数据集粒度上的 net_revenue

`net_revenue` 定义为对所有订单的 `SUM(net_amount)`。测试样例数据里两单是 `100` 和 `60`，预期结果就是 `160`。

| 指标 | 预期值 |
| --- | --- |
| orders.net_revenue | 160 |

### 5.2 预期输出：按 region 分组的 net_revenue

region 是维度字段。按 `region` 分组，数据里出现几个区域就该有几行。

| region | orders.net_revenue |
| --- | --- |
| East | 100 |
| West | 60 |

### 5.3 预期输出：按 order_date 分组的 net_revenue

`order_date` 是时间维度，多数消费方会把它当日期轴。YAML 里我们还设了 `extended_metadata.default_time_granularity` 为 `day`。扩展元数据不改变查询结果——它只是给消费方的提示。

| order_date | orders.net_revenue |
| --- | --- |
| 2026-12-15 | 100 |
| 2026-12-16 | 60 |

### 5.4 一个诊断陷阱：join 到 order_lines 引发双算

测试样例数据带上订单明细，就是为了演示这个经典失败模式。如果消费方或分析人员按照订单明细粒度，将 `orders` 与 `order_lines` 关联，然后对订单头金额求和，订单 1 会出现两次，因为它有两行明细。

对关联后的每一行求和订单头的 `net_amount`，结果是：
- 订单 1 出现两次，100 被加了两次；
- 订单 2 出现一次，60 加了一次。

结果是 `100 + 100 + 60 = 260`，但相对于 “订单粒度下的净收入” 定义，这个结果是错误的。

本教程的 YAML 没有建模关系。但手边留这样一个测试样例数据仍然有用：当数字看起来虚高时，它提醒该问什么问题——先追查询粒度，再问聚合是不是发生在正确的层级上。

Apache Ossie 规范在这个开发周期也包含关系语义与宽表语义的工作，本文聚焦核心 YAML——那是你最需要先做对的东西。

```mermaid
graph LR
    A["正确聚合<br/>对订单求净额之和<br/>测试样例数据得 160"] --> B["引入行倍增<br/>join 明细后<br/>订单1 因两条明细重复"] --> C["错误结果信号<br/>按 join 行加头行净额得 260<br/>粒度错配的快速指征"] --> D["诊断结论<br/>先追查询粒度与 join<br/>再怀疑指标定义"]
```
> *图 3：核对营收、识破双算*

## 6. 用锁定的 schema 校验 YAML

在争论指标逻辑之前，先校验文档结构。当前快照中，项目提供了一份用于单个模型文档的 JSON Schema。该 Schema 声明：
- 根节点是一个对象，必填键 `version`、`name`、`datasets`；
- `version` 是常量字符串，等于 `0.3.0.dev0`；
- 根节点以及大多数嵌套对象设置了 `additionalProperties: false`，因此多余键应当校验失败；
- 表达式是对象，且必须至少包含 `sql` 或 `nonportable_dialects` 中的一个。
- 扩展元数据对象具有固定的键集合，并拒绝未知键。

### 6.1 已确认的校验流程

该 Schema 使用 JSON Schema Draft 2020-12。已确认的工作流如下：
- 把 YAML 加载为 JSON 数据； 
- 用同一快照的 Ossie schema 校验这份 JSON 数据；
- 校验失败就让构建失败。

本文不指定具体的校验器二进制或库，因为这取决于你的编程语言和构建系统，而且上游 Schema 也不强制使用某个工具。关键在于校验协议：使用 Draft 2020-12 对固定版本的 Schema 进行校验，并且不允许额外键。

### 6.2 校验失败时看什么

早期大多数失败都集中在少数几类问题上。下面是我的排查方法。

#### 6.2.1 失败模式 1：顶层结构错误

如果你的文件还在用 `semantic_model` 数组这类旧包装结构，固定版本的 Schema 会拒绝它。在当前快照中，一份文档对应根节点下的一个模型。当你看到 “根节点包含意外属性” 的错误时，应检查第一层缩进结构。

#### 6.2.2 失败模式 2：版本不匹配

Schema 将 `version` 固定为 `0.3.0.dev0`。如果你从其他博客或仓库复制了不同版本字符串，校验会检查出该问题。

#### 6.2.3 失败模式 3：`expression` 下出现多余键

在当前快照中，`expression` 对象只接受 `sql` 和 `nonportable_dialects`。如果使用了其他键，校验应当失败。阅读旧示例并向前迁移时，这一点尤其重要。

#### 6.2.4 失败模式 4：`extended_metadata` 的键放错了对象类型

扩展元数据分别位于字段 `fields` 和指标 `metrics` 中。例如，`desired_direction` 属于指标，而 `default_aggregation` 属于字段。如果把它们放到错误的对象类型上，Schema 应当拒绝，因为不同扩展元数据对象允许的键并不相同。

#### 6.2.5 失败模式 5：看似无害的额外键

如果你习惯了灵活的 YAML 配置，这一点可能会让你踩坑。Schema 在很多位置使用了 `additionalProperties: false`。例如，把 `display_name` 误写成 `displayName`，不会只是警告，而是直接判定为 **非法**。

这种严格性是一种特性：它让不同工具之间的可移植契约保持清晰，同时将厂商特定状态放入 `nonportable_extensions`。核心规范明确规定：可移植语义不得依赖扩展载荷。

```mermaid
graph LR
    A["钉住快照<br/>schema 与规范对齐到<br/>提交 b796238 与<br/>版本 0.3.0.dev0"] --> B["YAML 转 JSON<br/>在你选定的环境里<br/>把 YAML 加载为 JSON"] --> C["Draft 2020-12 校验<br/>对锁定的 JSON Schema 校验<br/>未知键与错形状即失败"] --> D["按位置读错误<br/>修掉常见问题：<br/>根形状错 版本不符<br/>expression 键不对"]
```
> *图 4：Ossie YAML 文档的校验循环*

## 7. 让第一个模型不跑偏的编写取舍

- 能用结构化 table source 就用它
  - 当前版本的快照允许 `source` 为字符串或对象。对象形式 `{kind: table, identifier: [...]}` 免去了"标识符里点号"的解析规则，因为每段标识符都是独立的数组元素。
  - Schema 还规定，消费方必须拒绝自己不支持的 `kind`。对于第一个模型，建议直接使用 `kind: table`。
- 字段表达式保持标量
  - 字段 `fields` 是行级属性，字段表达式就该是标量 SQL 表达式。聚合逻辑应放在指标中。如果把聚合塞进字段，字段就不再是行级属性，不同消费方可能产生令人困惑的行为。
- `datatype` 按意图选，不按物理存储选
  - Ossie 里的 `datatype` 是逻辑类型，并不承诺底层数据库的实际类型。比如 `net_amount` 设成 `Decimal`，表达的是"要做精确金额运算"的意图，即使数仓可能以特定精度和标度存储该字段。
  - schema 也允许在类型未知时省略 `datatype`。
- `dimension.is_time` 与 `datatype` 配合使用
  - 在当前版本的快照中，`dimension.is_time` 是角色标记，独立于 `datatype`。
  - 如果将 `datatype` 设置为 `Date`，但省略 `dimension.is_time`，规范规定 `is_time` 默认为 `true`。第一个模型不妨显式写出来，code review 时 YAML 更好读。
- 别把 `extended_metadata` 当做业务逻辑
  - 规范明确规定，扩展元数据不得改变查询结果。你可以添加分组标签、默认值和隐藏标记，但这些都只是给消费方的提示。如果需要实现逻辑，应将其写入表达式 `expression`。
- 命名保持纪律
  - 在当前快照中，字段名和数据集级指标名在同一数据集内共享命名空间。因此，不能同时将一个字段和一个指标命名为 `net_revenue`。 
  - 建议尽早确定命名规范并坚持使用。我个人倾向于：标识符使用 snake_case，展示名称使用 Title Case。这样既能保持引用稳定，也能让界面更友好。

## 8. 可复制到仓库中的产物

以下产物用于支撑本文的工作流程：编写一个 YAML 文件、校验它，并用一个小型测试样例数据检查预期指标值。

### 8.1 语义模型 YAML 文件

将前面的 YAML 保存为类似 `first_orders_model.ossie.yml` 的文件。文件名可以自行决定，重点是基于当前快照保持 **一个文件对应一个模型**。

### 8.2 测试样例数据数据（CSV）

这些 CSV 与前文测试样例数据表一致。你可以将它们加载到任意临时数据库、本地计算引擎或 DataFrame 工具中。本文不规定具体命令。
```
# orders.csv
order_id,order_date,region,status,net_amount
1,2026-12-15,East,shipped,100
2,2026-12-16,West,processing,60

# order_lines.csv
order_id,line_id
1,1
1,2
2,1
```

### 8.3 预期结果文件

将其保存为仓库中的一个简单文本文件，让代码评审时有一张清晰的真值表可供对照。
```
# expected_results.txt
# Metric: orders.net_revenue
# Definition: SUM(net_amount)
# Fixture orders: (1,100), (2,60)
# Expected net_revenue: 160

# Diagnostic join scenario
# If orders is joined to order_lines and net_amount is summed per joined row:
# order 1 repeats twice due to two lines, order 2 repeats once
# Incorrect sum would be: 100 + 100 + 60 = 260
```

### 8.4 CI 校验协议

关于 CI 测试的文章阐述了在自动化流程中校验 Ossie 模型的动机，在搭建相关流程前值得阅读：《Testing Apache Ossie semantic models in CI》。 在协议层面，保持简单即可：
- 固定你要校验的 Schema 版本和快照。本文使用的是 `0.3.0.dev0`，对应 Commit 为 `b796238b4b296aa0817274dfef6f10d59952805b`。 
- 使用该快照对应的 JSON Schema 校验 YAML 文件。 
- 校验失败时直接让 CI 失败，不要猜测作者的本意。 
- 可选地增加第二项检查：在你自己的环境中执行少量样例数据查询。这不属于 Ossie 本身的能力，并且依赖你的计算引擎，因此应将其记录为工作流的本地扩展。

这样既能保持语义模型的可移植性，也允许你在其上增加环境特定的测试。

## 9. 下一步往哪走

当你熟悉单数据集模型后，下一步就是增加第二个数据集，例如 `order_lines`，并定义它们之间的关联关系。这时，连接路径和粒度感知开始变得重要，也正是语义层体现价值的地方。