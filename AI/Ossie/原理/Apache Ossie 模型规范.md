# Apache Ossie — 核心元数据规范
> **草案版本** — 仍在开发中，0.3.0 正式发布前结构可能变更。
**版本：0.3.0.dev0**

## 目标
- **标准化**：为语义模型定义建立统一的描述语言与结构，保证各类工具、系统之间解释一致、易于理解。
- **可扩展性**：在保持核心兼容性的前提下，支持领域自定义扩展。
- **互操作性**：支持在不同 AI、BI 应用之间交换、复用语义模型。

## 目录
1. [枚举定义](#枚举定义)
2. [语义模型](#语义模型)
3. [数据集（Datasets）](#数据集datasets)
4. [关联关系（Relationships）](#关联关系relationships)
5. [字段（Fields）](#字段fields)
6. [指标（Metrics）](#指标metrics)
7. [扩展元数据（Extended Metadata）](#扩展元数据extended-metadata)
8. [不可移植扩展（Non-portable Extensions）](#不可移植扩展non-portable-extensions)
9. [名称解析（Name Resolution）](#名称解析name-resolution)
10. [完整示例](#完整示例)
11. [AI 上下文结构（AI Context Structure）](#ai-上下文结构ai-context-structure)
12. [版本历史](#版本历史)
13. [许可证](#许可证)

---

## 1. 枚举定义

规范全文共用的标准枚举值。

### 1.1 方言（Dialects）

`dialect` 字段为自由字符串，允许接入任意表达式语言，无需修改核心规范。

`OSSIE_SQL_2026` 是本规范唯一明确定义语义的表达式语言（Ossie 的可移植 SQL 表达式，详见 `expression_language.md`），它写在表达式顶层 `sql` 中，不作为 dialect 条目。每一个 `dialect` 值代表厂商或第三方表达式语言，Ossie 将其视为不透明内容，实现方可以选择忽略。注册一个方言不代表 Ossie 支持用该方言执行查询（参见【模型声明 vs 查询执行】`expression_language.md#model-declaration-vs-querying`）。

非标准化的方言目录参考：`extensions/nonportable_dialects.md`。

### 1.2 数据类型（Data types）

`DataType` 声明字段或指标的逻辑值类型，独立于它的业务角色和物理存储形式。内置名称和本体规范的值类型对齐；`Time`、`DateTimeTz`、`Opaque` 是额外新增的核心类型。

| DataType | 说明 |
|----------|------|
| `String` | 变长 Unicode 字符；长度、排序规则不做约定 |
| `Integer` | 精确整数；位宽、有无符号不约定 |
| `Decimal` | 精确十进制数；精度、标度不约定 |
| `Float` | 近似浮点数 |
| `Boolean` | 二值逻辑布尔类型 |
| `Date` | 日历日期，不含时间部分 |
| `Time` | 时刻，不含日期、时区 |
| `DateTime` | 本地时间，不带时区/偏移 |
| `DateTimeTz` | 带偏移或时区信息的时间，可以唯一定位一个时间点；不保证保留命名时区标识 |
| `Opaque` | 该类型不在可移植词汇表内；完全未知/未指定类型时，直接省略 `datatype`。厂商可以在 `nonportable_extensions` 记录自己的类型名，该内容不属于可移植类型定义 |

## 2. 语义模型

每一份 JSON / YAML 文档代表一个语义模型。独立文档必须包含 `version`、`name`，以及非空的 `datasets` 数组。批量交换场景使用多个独立模型文档。本规范不定义打包格式，也不支持跨模型引用。

### 2.1 结构定义

| 字段 | 类型 | 是否必填 | 说明                                  |
|------|------|----------|-------------------------------------|
| `version` | string | 是 | Apache Ossie 规范版本（`0.3.0.dev0`）     |
| `name` | string | 是 | 语义模型唯一标识                            |
| `description` | string | 否 | 供人阅读的描述信息                           |
| `ai_context` | string / object | 否 | 给 AI 工具使用的附加上下文（例如，`instructions`）  |
| `datasets` | array | 是 | 逻辑数据集集合（事实表、维度表） |
| `relationships` | array | 否 | 定义逻辑数据集之间的关联                        |
| `metrics` | array | 否 | 模型作用域指标：适用于跨数据集聚合，或是需要感知跨数据集语义的指标 |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展属性，用于能力拓展  |

### 2.2 示例

```yaml
version: 0.3.0.dev0
name: sales_analytics
description: Sales and customer analytics model
ai_context:
  instructions: "Use this model for sales analysis and customer insights"
datasets:
  - name: orders
    source: sales.public.orders
relationships: []
metrics: []
nonportable_extensions:
  - vendor_name: DBT
    data:
      project_name: tpcds_analytics
      models_path: models/semantic
```

等价与如下 JSON：
```json
{
  "version": "0.3.0.dev0",
  "name": "sales_analytics",
  "datasets": [
    {"name": "orders", "source": "sales.public.orders"}
  ]
}
```
> 该语义模型只有一个逻辑数据集 `orders`，对应 `sales.public.orders` 物理表

### 2.3 注意

早期版本和开发快照使用 `semantic_model` 数组包裹；当前模式只接受根平铺结构，不再接受数组或外层包装对象。

---

## 3. 数据集（Datasets）

逻辑数据集 `datasets` 用来表示业务实体或者业务概念（事实表、维度表），包含字段并定义数据结构。

### 3.1 结构定义

| 字段 | 类型 | 是否必填 | 说明                                                                                                                                       |
|------|------|----------|------------------------------------------------------------------------------------------------------------------------------------------|
| `name` | string | 是 | 数据集唯一标识                                                                                                                                  |
| `source` | string / object | 是 | 对表、视图的引用，或者一段查询；详见【Source】                                                                                                               |
| `primary_key` | array | 否 | 唯一标识一行的数据集字段列表，每个字段只能写一次                                                                                                                 |
| `unique_keys` | array of arrays | 否 | 唯一键定义的数组；每一项都是字段列表，列表内每个字段仅出现一次                                                                                                          |
| `description` | string | 否 | 供人阅读的描述                                                                                                                                  |
| `ai_context` | string / object | 否 | 供 AI 工具使用的附加上下文（例如同义词、业务常用术语）                                                                                                            |
| `fields` | array | 否 | 行级属性，用于分组、过滤或者指标表达式中                                                                                                                     |
| `metrics` | array | 否 | 数据集作用域指标：语义上归属数据集；指标表达式可直接使用单段名称引用本数据集声明的字段 `fields`，也可以用 `source.column` 引用源列；当 `source` 是度量关系时，可以用 `AGG(source.measure)` 引用度量。参见【指标作用域】 |
| `nonportable_extensions` | array | 否 | 厂商自定义属性                                                                                                                                  |

#### 3.1.1 Source

`source` 是逻辑数据集（dataset）到物理数据位置的“指针/锚点”，描述逻辑数据集在数据库里实际叫什么、在哪。`source` 可以是个字符串，或者是带 `kind` 的对象：
```
# 字符串形式：表/视图引用，或者一段查询
source: sales.public.orders

# 表：按组成部分命名，sales.public.orders
source:
  kind: table
  identifier: [sales, public, orders]
```
- 字符串形式 `source` 可以是一个表或者视图，也可以是一段查询；解析逻辑由消费方决定。
- `kind: table`：表示指向一张表或者视图。`identifier` 是由非空字符串组成的有序列表；每一段代表一个原始名称，列表最后一段是表/视图名称，前面的片段不强制代表 catalog 或者 schema 层级。
- 消费方遇到自身不支持的 `kind` 类型时，必须拒绝该数据源。

#### 3.1.2 主键

主键示例：
```
# 简单主键
primary_key: [customer_id]

# 复合主键
primary_key: [order_id, line_number]
```

#### 3.1.3 唯一键

唯一键示例：
```
# 多个唯一键（可以单列、复合）
unique_keys:
  - [email]                    # 单列唯一键
  - [first_name, last_name]    # 复合唯一键
```

键（key）是它所引用字段的集合，因此每个字段只能在其中出现一次。不带引号的字段名称解析时大小写不敏感。所以 `[email, EMAIL]` 等价于重复引用同一个字段，属于非法引用。如果有两处 `unique_keys` 定义，引用的是同一批字段，无论顺序、大小写如何，都相当于重复声明：这种情况不算错误，属于冗余，校验时会输出警告。

### 3.2 示例

```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    unique_keys:
      - [order_id]
      - [order_number]
    description: Order transactions
    ai_context:
      synonyms:
        - "purchases"
        - "sales"
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: order_number
        expression:
          sql: order_number
    nonportable_extensions:
      - vendor_name: DBT
        data:
          materialized: table
```

---

## 4. 关联关系（Relationships）

关联关系（Relationship）通过字段之间的等值条件，把多个逻辑数据集关联起来，支持单字段键与复合键。

### 4.1 结构定义

| 字段 | 类型 | 是否必填 | 说明                                                        |
|------|------|----------|-----------------------------------------------------------|
| `name` | string | 是 | 关联关系唯一标识                                                  |
| `from` | string | 是 | 包含 `from_columns` 的逻辑数据集                                  |
| `to` | string | 是 | 包含 `to_columns` 的逻辑数据集                                    |
| `from_columns` | array | 是 | `from` 数据集内的字段名列表                                         |
| `to_columns` | array | 是 | `to` 数据集内的字段名列表                                           |
| `cardinality` | string（枚举） | 否 | 基数，描述两边匹配行的最大数量关系：`ManyToOne` / `OneToMany` / `OneToOne`； |
| `ai_context` | string / object | 否 | AI 附加上下文                                                  |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展                                                   |

重要说明：
- `from_columns`、`to_columns`：里面存放的是数据集声明的字段名称，不是 `source` 指向表/视图中的原始列
  - 两个数组长度必须相等，字段顺序一一对应。
  - 单列关联，数组内只放一个字段；复合关联放多个字段。
- `Cardinality`：基数，描述两边匹配行的最大数量关系
  - `ManyToOne`：每一条 `from` 行最多匹配一条 `to` 行
  - `OneToMany`：每一条 `to` 行最多匹配一条 `from` 行
  - `OneToOne`：上面两条同时成立
  - 默认值为 `ManyToOne`。
  - 基数仅作为信息提示，不代表外键完整性、JOIN 类型、过滤传播逻辑。多对多关联暂不支持。

### 4.2 示例

**简单关联：**
```
# orders.customer_id = customers.id
- name: orders_to_customers
  from: orders
  to: customers
  from_columns: [customer_id]
  to_columns: [id]
```

**复合关联：**
```
# order_lines.product_id = products.id AND order_lines.variant_id = products.variant_id
- name: order_lines_to_products
  from: order_lines
  to: products
  from_columns: [product_id, variant_id]
  to_columns: [id, variant_id]
```

---

## 5. 字段（Fields）

> 字段本来就是用来"命名源列"。

字段代表行级属性，可用于分组、过滤以及指标表达式中；字段可以是简单列引用，也可以是计算表达式。同一个数据集内，字段名和数据集作用域指标名共用同一个命名空间，因此字段名称 **严禁** 与该数据集下数据集作用域的指标名称重名（参见【指标作用域】）。

### 5.1 结构定义

| 字段 | 类型 | 是否必填 | 说明                         |
|------|------|----------|----------------------------|
| `name` | string | 是 | 数据集内字段唯一标识                 |
| `expression` | object | 是 | 表达式定义，支持方言                 |
| `dimension` | object | 否 | 维度元数据（例如 `is_time` 标记）     |
| `label` | string | 否 | 分类标签                       |
| `display_name` | string | 否 | 面向用户展示的名称，用于替代 `name`。不是标识符，引用时仍使用 `name` |
| `description` | string | 否 | 供人阅读的描述  |
| `datatype` | string（枚举） | 否 | 该字段的逻辑数据类型，参考【数据类型】         |
| `ai_context` | string / object | 否 | 供 AI 工具使用的附加上下文（例如同义词） |
| `extended_metadata` | object | 否 | 不会改变查询结果的元数据；参见【扩展元数据】      |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展属性  |

#### 5.1.1 expression

`expression` 使用 `sql` 定义一个表达式。可选的厂商专属变体可以放在 `nonportable_dialects` 中提供（参见下方多方言示例）。`nonportable_dialects` 里的条目有助于保证转换器来回转换的一致性，但这些内容本身的语义不受 Ossie 规范约束。
```
expression:
  sql: "customer_id"  # 标准可移植 OSSIE_SQL_2026
```

要点：
- 字段表达式 `expression` 必须是标量 SQL 表达式，不含任何 **聚合**。它描述的是"一行数据里这个值是什么"，用途是分组、过滤、参与指标计算。
- 可以是简单列引用(`customer_id`)，也可以是计算表达式（`first_name || ' ' || last_name`）。
- 可选的顶层 `sql` 是主要的可移植形式，使用 `OSSIE_SQL_2026` 编写。
- 顶层 `sql` 与 `nonportable_dialects` 至少必须存在一个；二者均可独立存在。`sql` 是唯一的可移植形式。`nonportable_dialects` 中的条目不能替代它。
- `sql` 中的标识符引用的是数据集 `source` 指向表/视图的原始列，不能是数据集声明的字段 `fields`；
- 字段表达式禁止引用 `source` 指向表/视图里的度量列，因为字段本身就不是度量。数据集作用域指标可以用 `AGG(source.measure)` 引用度量。生成 SQL 的消费方必须校验这条规则。
  - 禁止的是 measure column（度量列）。"度量列"是指已经被定义为聚合语义的东西——你在字段表达式里对它做聚合（如 SUM(amount)），或者把它当作已经聚合好的结果来引用。
- 同一个字段可以提供多方言版本。

#### 5.1.2 dimension

| 字段 | 类型 | 说明 |
|------|------|------|
| `is_time` | boolean | 时间角色标记；为 `true` 时，时序分析、时间过滤组件应把它识别为时间维度。这是业务角色标记，独立于数据类型；|

### 5.2 DataType 和 `is_time`：类型 vs 角色

`datatype` 和 `dimension.is_time` 是互相独立的属性，用于表达不同含义：
- `datatype`：描述字段的数据类型（例如 Date、Integer、String、DateTimeTz），代表字段存储的值是什么类型。
- `dimension.is_time`：时间角色标记，表示该字段是否应当在时序分析、时间筛选场景下被当作时间维度，与它的数据类型无关。
  - 如果没有显式设置 `is_time`，当 `datatype` 是 Date、Time、DateTime、DateTimeTz 之一时，默认值为 `true`；其余类型默认 `false`。显式指定的 `is_time` 优先级更高。
  - 对于时间类型的列，可以主动设置 `is_time: false` 来关闭默认行为（例如审计字段 `created_at`，不希望它作为时间轴维度）。

常见组合：

| 列示例 | `datatype` | `is_time` | 生效角色 | 原因 |
|---|---|---|---|---|
| `d_date` 日期 | `Date` | 省略 | 时间维度 | 时间类类型，默认 true |
| `order_timestamp` | `DateTimeTz` | 省略 | 时间维度 | 同上 |
| `created_at` 审计时间 | `DateTime` | `false` | 普通维度 | 主动关闭时间角色 |
| `d_year` 年份整数 | `Integer` | `true` | 时间维度 | 类型不是时间，但业务角色是时间 |
| `d_quarter_name` 季度字符串 | `String` | `true` | 时间维度 | 字符串存储的时间粒度 |
| `customer_id` | `Integer` | 省略 | 普通维度 | 非时间类型，默认 false |

> 参考设计：该“类型-角色分离”思路参考 Snowflake Semantic Views YAML；LookML 也有类似设计，时间维度可以是数字、epoch 等。

消费方指引：
- 针对数据类型相关逻辑（类型转换、序列化、下游类型推导）：优先使用 `datatype`（如果有定义）。如果仅仅设置了 `is_time: true`，不能仅凭这一点推导出具体的标量类型。
- 针对角色语义相关逻辑（在查询界面归类时间维度、生成时序输出分区、选择时间感知聚合函数）：只要 `is_time` 最终判定为 true，就把该字段视为时间维度，不管是显式配置，还是由时间类数据类型推导出来的默认值。

### 5.3 示例

**普通维度，直接引用列：**
```
- name: customer_id
  expression:
    sql: customer_id
  description: Customer identifier
  dimension:
    is_time: false
```

**计算字段：**
```
- name: full_name
  expression:
    sql: first_name || ' ' || last_name
  description: Customer full name
  ai_context:
    synonyms:
      - "name"
      - "customer name"
```

**时间维度：**
```
- name: order_date
  expression:
    sql: order_date
  datatype: Date
  dimension:
    is_time: true
  description: Date when order was placed
  ai_context:
    synonyms:
      - "purchase date"
      - "transaction date"
```

**多方言字段：**
```
- name: email_normalized
  expression:
    sql: LOWER(email)
    nonportable_dialects:
      - dialect: SNOWFLAKE
        expression: LOWER(email)::VARCHAR
      - dialect: BIGQUERY
        expression: SAFE_CAST(LOWER(email) AS STRING)
  description: Normalized email address
```

---

## 6. 指标（Metrics）

业务量化指标，代表求和、平均值、比率等业务计算。分为两类：
- **数据集作用域指标（`datasets[].metrics`）**：归属单个数据集的聚合；表达式使用单段名称引用该数据集已定义字段，以 `source.column` 形式引用底层源列，所有解析逻辑都限定在这个数据集内部。
- **模型作用域指标（根节点 `metrics`）**：跨数据集聚合；表达式使用 `dataset.field` 限定字段，可以组合多个数据集。

模型作用域指标只能通过 `AGG(dataset.metric)` 引用数据集作用域指标；表达式使用 `数据集.字段` 这种多段限定名引用字段，可以组合来自不同数据集的字段。

### 6.1 结构定义

| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `name` | string | 是 | 指标唯一标识 |
| `expression` | object | 是 | 表达式定义，支持方言 |
| `display_name` | string | 否 | 前端展示名称；不是标识符，引用使用 `name` |
| `description` | string | 否 | 指标业务含义 |
| `datatype` | string（枚举） | 否 | 指标逻辑数据类型 |
| `ai_context` | string / object | 否 | AI 附加上下文（同义词） |
| `extended_metadata` | object | 否 | 不改变查询结果的元数据 |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展 |

#### 6.1.1 expression

使用 `sql` 作为主要、可移植的表达式。可选的厂商专属变体可以放在 `nonportable_dialects` 中提供：
```
expression:
  sql: "SUM(order.sales) / COUNT(DISTINCT order.customer_id)"
  nonportable_dialects:
    - dialect: BIGQUERY
      expression: "SAFE_DIVIDE(SUM(order.sales), COUNT(DISTINCT order.customer_id))"
```

`sql` 或 `nonportable_dialects` 至少要有一项；`sql` 才是唯一可移植形式，方言条目不能替代它。

### 6.2 示例

**简单聚合指标：**
```
- name: total_revenue
  expression:
    sql: SUM(orders.amount)
  description: Total revenue across all orders
  datatype: Decimal
  ai_context:
    synonyms:
      - "total sales"
      - "revenue"
```

**跨数据集指标：**
```
- name: avg_orders
  expression:
    sql: SUM(orders.amount) / COUNT(DISTINCT customers.id)
  description: Average orders
  datatype: Decimal
  ai_context:
    synonyms:
      - "Order Average by customer"
```

### 6.3 指标作用域

指标既可以定义在单个数据集上，也可以定义在模型层级。两种位置的指标结构完全一致，区别在于表达式可引用的对象、以及指标的用途：
- **数据集作用域指标 (`datasets[].metrics`)**：属于单个数据集，定义在该数据集的关系上：对数据集的行做聚合，或是从数据集 `source` 的度量派生而来（规则 7、8）。这样数据集自带指标，并且可以独立被查询。
- **模型作用域指标 (模型根节点的 `metrics`)**：覆盖模型内多个数据集：可以组合来自多个数据集的字段。

| | 数据集作用域 `datasets[].metrics` | 模型作用域根 `metrics` |
|---|---|---|
| 表达式引用 | 本数据集声明字段：直接以单段名称 `field` 形式引用；`source` 源列：以 `source.column` 形式引用；`AGG` 内 `source` 度量：以 `source.measure` 形式引用 | 任意数据集的字段，使用多段限定名：`dataset.field`；`AGG` 内数据集作用域指标：以 `AGG(dataset.metric)` 形式引用 |
| 是否跨数据集 | 否 | 是，依靠关联关系 |
| 引用方式 | `数据集名.指标名` | `指标名` |

**规则**
- 数据集作用域指标的表达式 **只能引用该指标所属数据集自身声明的字段** (使用无限定的单段名称书写，例如 `SUM(net_amount)`)，以及 **数据集 `source` 的列** (以 `source.column` 形式书写，例如 `SUM(source.quantity)`)。**禁止引用其他数据集的字段**；如果一个指标需要跨数据集引用字段，则它属于模型作用域指标，必须定义在模型根节点的 `metrics` 下。
- 在数据集作用域指标中，无限定名称一定指代本数据集声明的字段。`source` 列必须使用 `source` 限定；`source` 大小写不敏感：`source.quantity` 和 `SOURCE.quantity` 指向同一列。即使数据集内已经声明了名为 `amount` 的字段，`source.amount` 仍然指代 `source` 源列。
- `source` 并不是保留字：字段或数据集本身可以命名为 `source`。如果某个数据集声明了一个名叫 `source` 的字段，那么名称 `source` 就代表该字段，此时该数据集的指标就无法再引用 `source` 列。
- 同一个数据集内，声明的字段名和数据集作用域指标名共用同一个命名空间，二者之间名称必须全部唯一，不能冲突。
- 模型作用域指标的表达式通过多段限定名 `dataset.field` 引用字段，可以组合来自多个数据集的字段。**不能引用 `source` 源列**。
- 模型作用域指标可以通过 `AGG(dataset.metric)` 对数据集作用域指标求值，示例：`AGG(orders.total_revenue) / COUNT(DISTINCT customers.customer_id)`。传给 `AGG` 的参数必须是对数据集作用域指标的单次引用，写法为 `dataset.metric`；并且该 `AGG` 调用 **不能附带 `FILTER (WHERE ...)` 子句**。模型作用域指标不允许以其他任何方式引用指标：直接写 `orders.total_revenue`、对字段做 `AGG`、对模型作用域指标做 `AGG`，全部非法。
- 如果 `source` 是指标关系（measure relation），数据集作用域指标可以使用 `AGG(source.measure)` 对 `source` 的度量求值，示例：`AGG(source.total_revenue) / COUNT(DISTINCT order_id)`。传给 `AGG` 的参数必须是对 `source` 度量的单次引用，写法为 `source.measure`；并且该 `AGG` 调用 **不能附带 `FILTER (WHERE ...)` 子句**。数据集作用域指标不能以其他任何方式引用 `source` 度量，也不能在其他场景调用 `AGG`：`SUM(source.total_revenue)`、对字段做 `AGG`、对指标做 `AGG` 均为非法。如果 `source` 不是指标关系，数据集范围指标禁止调用 `AGG`。
- 调用 `AGG` 的数据集级指标是一个**派生度量**，其数据集仍然是一个关系，而该指标作为其中的度量列存在。`AGG(source.measure)` 会把源度量组合进指标，但不会在指标定义处立即求值：源度量会在消费方查询计算该指标时，于当前查询上下文中求值。 源中的每个度量都会保留其聚合的行以及这些行的身份；即使源中不同度量具有不同的行身份，也是如此。因此，当模型级指标通过 `AGG(dataset.metric)` 计算该数据集级指标时，它仍能保留每个源度量的**不重复计算保证**。 该指标中的其他聚合，例如 `COUNT(DISTINCT order_id)`，则聚合数据集自身的行。
- Ossie 文档本身不声明哪些源列是度量；校验只检查 `AGG` 语法形式。生成 SQL 的消费方必须拒绝非法引用：在 `AGG` 外部访问度量列、对非度量列使用 `AGG`；不能自动替换 `AGG` 为普通聚合，并且可以拒绝不支持的 `source`。

**数据集作用域指标示例：**
```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
        description: Order identifier
      - name: net_amount
        expression:
          sql: amount - discount
        description: Order amount after discount

    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)
        description: Total order amount after discount
        datatype: Decimal

      - name: order_count
        expression:
          sql: COUNT(order_id)
        description: Number of orders
        datatype: Integer
```
消费方引用时写法为：`orders.total_net_amount`、`orders.order_count`。

**基于度量关系的数据集作用域指标：**
```yaml
datasets:
  - name: orders
    source: sales.semantic.order_metrics   # a measure relation: total_revenue is a measure column
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: region
        expression:
          sql: region

    metrics:
      - name: revenue
        expression:
          sql: AGG(source.total_revenue)
        description: Revenue, as the source measure defines it

      - name: revenue_per_order
        expression:
          sql: AGG(source.total_revenue) / COUNT(DISTINCT order_id)
        description: Revenue divided by the number of orders
```

在该数据集中，`AGG(total_revenue)`、`AGG(region)` 和 `SUM(source.total_revenue)` 都是非法写法（规则 7）。表达式为 `total_revenue` 的字段同样不合法，因为字段表达式不能引用度量列。

**非法数据集作用域指标示例：**
```yaml
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: net_amount
        expression:
          sql: amount - discount
    metrics:
      # 非法：引用了其他数据集，应放到模型作用域指标
      - name: revenue_per_customer
        expression:
          sql: SUM(net_amount) / COUNT(DISTINCT customers.id)
```

#### 6.3.1 作为 source 的度量关系

[Relational Query Interface](https://github.com/apache/ossie/blob/main/core-spec/relational_semantics.md) 将度量关系定义为至少包含一个度量列的关系。本节将该定义应用于 `source`，即引擎持有的对象。对于规则 7，当且仅当一个 `source` 至少包含一个度量列，并且满足以下全部条件时，它才是度量关系。
- **行多重集**
    - 该 `source` 只有一个行多重集，并且所有针对该 `source` 的查询都读取它。该多重集不依赖于查询选择了哪些列。因此，在相同的分组列和过滤条件下，无论查询不计算度量、计算一个度量，还是计算多个度量，返回的分组都相同。
- **每个度量都可按每个非度量列分组和过滤**
    - 查询可以使用 `source` 中任意非度量列，对任意度量进行分组和过滤。
- **度量求值**
  每个度量聚合的行在度量定义时即已固定。这些行具有查询不会改变的行身份。
- **关联**
    - 查询可以将该 `source` 与另一个关系关联。在此查询中，每个度量在每个分组内仍最多聚合其每一行一次。

符合 Relational Query Interface 的引擎，会暴露满足这些条件的度量关系。这些条件适用于每个 `source`，也适用于其查询返回的结果。Layer 3 宽表（[wide_table_semantics](https://github.com/apache/ossie/blob/main/core-spec/wide_table_semantics.md)）不是度量关系；即使查询可以在 `FROM` 中引用它，并使用 `AGG` 计算其指标，也仍然不是。因为查询返回的分组依赖于它计算的指标（该文档第 6.1 节），所以不满足条件 1。

包含数据集级指标的 Ossie 数据集，其对应关系是度量关系（Relational Query Interface 第 3.4 节）。当前版本仍不支持将另一个数据集作为数据源（见 [Name Resolution](https://github.com/apache/ossie/blob/main/core-spec/spec.md#name-resolution)）。

---

## 7. 扩展元数据（Extended Metadata）

字段、指标上的 `extended_metadata` 存放可选属性，**不改变查询结果**；实现方不能因为这些配置改变查询结果。 rationale 参考 `extended_metadata.md`。

| 属性 | 适用对象 | 类型 |
|------|----------|------|
| `group_labels` | 字段、指标 | 字符串数组 |
| `hidden` | 字段、指标 | boolean |
| `desired_direction` | 指标 | 字符串枚举 |
| `default_aggregation` | 字段 | 字符串枚举 |
| `default_time_granularity` | 字段 | 字符串枚举 |

属性放错对象属于 schema 错误，例如 `desired_direction` 不能放在字段上。

### group_labels
分组标签，例如 `Revenue`、`Financial Metrics`；用于目录分组，不形成层级，也不代表下钻路径。

### hidden
`hidden: true` 提示消费方在字段列表隐藏；但仍然可以查询、按名称引用。它不是权限控制，不能用来保护敏感数据。

### desired_direction
指标向好方向，只放在指标上：同一个数值字段可以支撑方向相反的指标（收入、退款）。
- `higher_is_better`：越大越好
- `lower_is_better`：越小越好
- `neutral`：无好坏倾向

### default_aggregation
消费方默认推荐的聚合方式：
`sum`、`avg`、`min`、`max`、`count`、`count_distinct`、`median`、`stddev`、`variance`、`none`。
`none` 表示不自动聚合，例如客户 ID；不填则消费方自行决定默认策略。

### default_time_granularity
时间维度默认推荐的时间桶：
`day`、`week`、`month`、`quarter`、`year`、`auto`。
`auto` 让消费方根据查询时间范围自动选择；不支持 `auto` 的工具回退到自己的默认策略。

### 示例

```
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: customer_id
        expression:
          sql: customer_id
        display_name: Customer ID
        extended_metadata:
          default_aggregation: none
      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
        display_name: Order Date
        extended_metadata:
          default_time_granularity: auto
      - name: amount
        expression:
          sql: amount
        display_name: Sales Amount
        extended_metadata:
          default_aggregation: sum
          group_labels: [Revenue, Financial Metrics]
      - name: refund_amount
        expression:
          sql: refund_amount
        extended_metadata:
          hidden: true
    metrics:
      - name: total_refunds
        expression:
          sql: SUM(refund_amount)
        display_name: Total Refunds
        extended_metadata:
          desired_direction: lower_is_better
          group_labels: [Revenue]
```

---

## 8. 不可移植扩展（Non-portable Extensions）
`nonportable_extensions` 存放厂商私有状态，用于模型来回转换；这部分不属于 Ossie 可移植行为。

### 可移植性原则
核心规范行为不依赖扩展内容。
1. 核心语义、schema、合规校验必须忽略扩展区，保证可移植行为独立；合规实现不需要读取扩展区就能完成规范定义的逻辑。
2. 仅由扩展定义的行为属于不可移植，不能宣称是标准 Ossie 行为。
3. 作者优先使用核心结构表达业务语义，不要重复在扩展里重复定义同类概念。

核心 schema 不解释 `data` 内部结构，没有保留关键字；`data` 内部完全由厂商定义。校验器只校验 payload 是否合法 JSON，不解释业务含义。消费方保留不认识的扩展数据，也可以忽略它。

### 结构

```
nonportable_extensions:
  - vendor_name: string  # 标识厂商/组织的自由文本
    data: object         # 厂商自定义 key-value，值必须是 JSON 可序列化
```
| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `vendor_name` | string | 是 | 厂商/组织标识 |
| `data` | object | 是 | 厂商自定义对象，可以为空 `{}` |

值可以是任意 JSON 类型：字符串、数字、布尔、null、数组、嵌套对象。`data` 内的 `null` 原样保留，和核心字段“缺省就省略”不一样。

### JSON 兼容性
`data` 必须能序列化为 JSON。YAML 存在自动类型转换陷阱，跨 JSON 互通时建议对容易被自动转义的字面量加引号。参考目录：`extensions/nonportable_extensions.md`。

### 厂商名称
`vendor_name` 自由字符串，厂商可以自行定义扩展，不需要修改核心规范。已知工具的厂商名称目录参考 `extensions/vendors.md`。

### 示例
```
- vendor_name: DB_VENDOR
  data:
    some_setting: value
    nested:
      option: true
```

---

## 9. 名称解析（Name Resolution）

> 字段(表达式)只能引用本数据集的非度量源列；数据集作用域指标可引用本数据集字段、`source.column` 非度量列，以及 `AGG(source.measure)` 源度量；模型作用域指标只能用 `dataset.field` 引用字段，或用 `AGG(dataset.metric)` 复用数据集作用域指标。

除数据集自身字段和数据集作用域指标外，其他对象不能穿透数据集访问源列；

Ossie 模型三层名称：
- **源列**：数据集 `source` 引用的表、视图或者查询中的源列。如果 `source` 是度量关系（measure relation），那么它的部分列属于度量值；这类列 **只能由数据集作用域指标在 `AGG` 内部引用**。
- **数据集字段**：在数据集的 `fields` 中显式声明的字段。每个字段都基于该数据集的源列来定义，逻辑上和视图的 `SELECT` 列表一样：只能引用 `FROM` 子句对应的列。数据集字段就是这个数据集对外的公开接口。
- **指标**：分为数据集作用域指标（`datasets[].metrics`）和模型作用域指标(`metrics`)，二者都基于数据集字段定义。数据集作用域指标还可以直接以 `source.column` 的形式使用本数据集的源列，并可以通过 `AGG(source.measure)` 对源度量列做聚合计算。

除了数据集自己的字段、数据集作用域指标，外部不能穿透数据集直接访问源列。数据集没有声明字段时，键、关联关系、模型作用域指标都无法引用它（但该数据集自身的数据集作用域指标仍可访问源列）。

| 名称出现位置  | 指向对象  |
|-------------|-----------|
| 字段表达式 `expression` | 同数据集源列，且不能是度量列  |
| `datasets[].primary_key`、`datasets[].unique_keys` | 同数据集字段  |
| `relationshipsp[].from_columns` | `from` 数据集字段  |
| `relationships[].to_columns` | `to` 数据集字段  |
| 数据集作用域指标表达式 `expression` (`datasets[].metrics`)   | `不带限定符的名称`：本数据集字段；`source.column`：该数据集 `source` 中的非度量列；`AGG`：该数据集 `source` 中的度量列，使用 `source.measure` 形式限定； |
| 模型作用域指标表达式 `expression` (模型根节点 `metrics`)  | `dataset.field`：指定数据集字段；`AGG`：数据集作用域指标 `dataset.metric`，使用 `dataset.metric` 限定。|

> **度量列是携带聚合计算和源行身份的特殊列，不是普通数值列；**

示例：数据集把源列 `o_totalprice` 包装成字段 `total_amount`：
```yaml
datasets:
  - name: orders
    source: sales.public.orders   # 源列：o_orderkey, o_custkey, o_totalprice, total_cents
    primary_key: [order_id]       # 字段名，不是 o_orderkey
    fields:
      - name: order_id
        expression:
          sql: o_orderkey
      - name: customer_id
        expression:
          sql: o_custkey
      - name: total_amount
        expression:
          sql: o_totalprice
      - name: total_usd
        expression:
          sql: total_cents / 100.0

relationships:
  - name: orders_to_customers
    from: orders
    to: customers
    from_columns: [customer_id]   # orders 的字段，不是 o_custkey
    to_columns: [id]              # customers 的字段

metrics:
  - name: total_revenue
    expression:
      sql: SUM(orders.total_usd)   # 字段，不是源列
```

在这个模型中下面这些写法是非法的：
- `SUM(orders.o_totalprice)`、`from_columns: [o_custkey]`：因为 `o_totalprice` 和 `o_custkey` 是源列，不是 `orders` 的声明字段。
- 模型作用域指标写 `SUM(total_usd)`：因为即使只有一个数据集包含同名字段，作用域指标表达式也必须使用数据集名称限定字段名。
- 在 `orders` 上声明的数据集作用域指标 `SUM(o_totalprice)`：数据集作用域指标中的不带限定符名称必须是已声明的字段。若要引用源列，应写成 `SUM(source.o_totalprice)`。

如果字段与源列同名，例如字段 `amount` 定义为 `amount`，那么：
- 在该数据集的字段表达式内部，名称指向源列；
- 在其他所有位置，名称指向字段；
- 数据集作用域指标仍可通过 `source.amount` 引用源列。

如果消费方直接针对源表生成 SQL，而不是针对声明字段的语义层生成 SQL，则必须进行替换：每个字段引用替换为该字段的表达式，每个 `source.column` 引用替换为 `column`。例如 `SUM(orders.total_amount)` 编译为在 `sales.public.orders` 上执行的 `SUM(o_totalprice)`；而数据集作用域的：`AGG(source.total_revenue)` 会编译为在该数据集 `source` 上执行的： `AGG(total_revenue)`。

当前版本不支持：
- 字段表达式引用其他字段，无论位于同一数据集还是跨数据集；
- 指标表达式引用其他指标，唯一例外是模型作用域指标通过 `AGG(dataset.metric)` 计算数据集作用域指标；
- 把另一个数据集作为 `source`。

未来版本可能增加这些能力。

---

## 10. AI 上下文结构（AI Context Structure）

`ai_context` 可以是简单字符串：
```yaml
ai_context: "orders, purchases, sales"
```

或者是结构化对象：
```yaml
ai_context:
  instructions: "Use this for sales analysis"
  synonyms:
    - "orders"
    - "purchases"
    - "sales"
  examples:
    - "Show total sales last month"
    - "What's the revenue by region?"
```

推荐字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `instructions` | string | 给 AI 的使用提示 |
| `synonyms` | array | 别名、业务同义术语 |
| `examples` | array | 示例查询问句、使用场景 |

---
