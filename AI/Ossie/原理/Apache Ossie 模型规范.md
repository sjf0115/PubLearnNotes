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

| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `version` | string | 是 | Apache Ossie 规范版本（`0.3.0.dev0`） |
| `name` | string | 是 | 语义模型唯一标识 |
| `description` | string | 否 | 可读描述 |
| `ai_context` | string / object | 否 | 给 AI 工具使用的附加上下文（例如自定义提示） |
| `datasets` | array | 是 | 逻辑数据集集合（事实表、维度表） |
| `relationships` | array | 否 | 定义逻辑数据集之间的关联 |
| `metrics` | array | 否 | 模型级指标：跨数据集聚合、需要感知跨数据集概念的指标；参见【指标作用域】 |
| `nonportable_extensions` | array | 否 | 厂商自定义属性，用于扩展 |

### 2.2 示例

```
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

等价 JSON：
```json
{
  "version": "0.3.0.dev0",
  "name": "sales_analytics",
  "datasets": [
    {"name": "orders", "source": "sales.public.orders"}
  ]
}
```

### 2.3 旧文档格式迁移

这份未发布的 `0.3.0.dev0` 规范存在破坏性变更：早期版本和开发快照使用 `semantic_model` 数组包裹；当前模式只接受根平铺结构，不再接受数组或外层包装对象。

迁移单模型文档：将模型属性移到根节点，删掉 `semantic_model`；版本标记为 `0.3.0.dev0`。移除根层级的 `dialects`、`vendors`；表达式内的方言、厂商信息保留在 `nonportable_extensions`。多模型场景拆成一文档一模型，逐个校验。空模型数组不能生成合法文档。保留原有内容和不可移植扩展，拆分文档时不能静默只取第一条、覆盖文件。

对于【本体映射】`ontology/ontology.md#ontology-mappings`，每一个内嵌模型都必须是一份完整的核心文档。

---

## 3. 数据集（Datasets）

逻辑数据集用来表示业务实体或者业务概念（事实表、维度表），它包含字段，并且定义数据结构。

### 3.1 结构定义

| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `name` | string | 是 | 数据集唯一标识 |
| `source` | string / object | 是 | 表、视图引用，或者一段查询；详见【Source】 |
| `primary_key` | array | 否 | 唯一标识行的数据集字段列表，每个字段只写一次 |
| `unique_keys` | array of arrays | 否 | 唯一键集合，每一项是字段列表 |
| `description` | string | 否 | 可读描述 |
| `ai_context` | string / object | 否 | AI 工具附加上下文（同义词、业务术语） |
| `fields` | array | 否 | 行级属性，用于分组、过滤、指标表达式 |
| `metrics` | array | 否 | 数据集级指标：语义归属该数据集；表达式可以直接引用本数据集字段，也可以用 `source.column` 引用源表列；当 `source` 是度量关系时，可以用 `AGG(source.measure)` 引用度量。参见【指标作用域】 |
| `nonportable_extensions` | array | 否 | 厂商自定义属性 |

#### 3.1.1 Source（数据源）

`source` 可以是个字符串，或者是带 `kind` 的对象：
```
# 字符串形式：表/视图引用，或者一段查询
source: sales.public.orders

# 表：按组成部分命名，sales.public.orders
source:
  kind: table
  identifier: [sales, public, orders]
```
- 字符串 `source` 可以代表表、视图，也可以是一段查询；解析逻辑由消费方决定。
- `kind: table`：表示指向一张表或者视图。`identifier` 是由非空字符串组成的有序列表；每一段代表一个原始名称，列表最后一段是表 / 视图名称，前面的片段不强制代表 catalog 或者 schema 层级。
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

```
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

关系（Relationship）通过字段之间的等值条件，把多个逻辑数据集关联起来，支持单字段键与复合键。

### 4.1 结构定义

| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `name` | string | 是 | 关联唯一标识 |
| `from` | string | 是 | 包含 `from_columns` 的逻辑数据集 |
| `to` | string | 是 | 包含 `to_columns` 的逻辑数据集 |
| `from_columns` | array | 是 | `from` 数据集内的字段名列表 |
| `to_columns` | array | 是 | `to` 数据集内的字段名列表 |
| `cardinality` | string（枚举） | 否 | `ManyToOne` / `OneToMany` / `OneToOne`；|
| `ai_context` | string / object | 否 | AI 附加上下文 |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展 |

重要说明：
- `from_columns`、`to_columns`：里面存放的是数据集声明的字段名称，不是源表原始列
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

字段代表行级属性，可用于分组、过滤以及指标表达式中；字段可以是简单列引用，也可以是计算表达式。同一个数据集内，字段名和数据集级指标名共用同一个命名空间，因此字段名称 **严禁** 与该数据集下数据集级的指标名称重名（参见【指标作用域】）。

### 5.1 结构定义

| 字段 | 类型 | 是否必填 | 说明 |
|------|------|----------|------|
| `name` | string | 是 | 数据集内唯一标识 |
| `expression` | object | 是 | 表达式定义，支持方言 |
| `dimension` | object | 否 | 维度元数据（例如 `is_time` 标记） |
| `label` | string | 否 | 分类标签 |
| `display_name` | string | 否 | 前端展示名称；不是标识符，引用仍然使用 `name` |
| `description` | string | 否 | 可读描述 |
| `datatype` | string（枚举） | 否 | 字段逻辑数据类型，参考【数据类型】 |
| `ai_context` | string / object | 否 | AI 附加上下文（同义词） |
| `extended_metadata` | object | 否 | 不改变查询结果的元数据；参见【扩展元数据】 |
| `nonportable_extensions` | array | 否 | 厂商自定义扩展 |

#### 5.1.1 expression

使用 `sql` 作为主要、可移植的表达式。可选的厂商专属变体可以放在 `nonportable_dialects` 中提供（参见下方多方言示例）。`nonportable_dialects` 里的条目有助于保证转换器来回转换的一致性，但这些内容本身的语义不受 Ossie 规范约束。
```
expression:
  sql: "customer_id"  # 标准可移植 OSSIE_SQL_2026
```

要点：
- 使用标量 SQL 表达式，不能包含聚合。
- 可以是简单列引用，也可以是计算表达式（`first_name || ' ' || last_name`）。
- 顶层 `sql` 是唯一可移植形式；`nonportable_dialects` 不能替代它。
- 标识符引用数据集 `source` 的原始列，不能是其他字段；
- 禁止引用 `source` 里的度量列：字段本身不是度量。数据集级指标可以用 `AGG(source.measure)` 引用度量。生成 SQL 的消费方必须校验这条规则。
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
- **数据集级指标（`datasets[].metrics`）**：归属单个数据集的聚合；表达式使用单段名称引用该数据集已定义字段，以 `source.column` 形式引用底层源列，所有解析逻辑都限定在这个数据集内部。
- **模型级指标（根节点 `metrics`）**：跨数据集聚合；表达式使用 `dataset.field` 限定字段，可以组合多个数据集。

模型级指标只能通过 `AGG(dataset.metric)` 引用数据集级指标；表达式使用 `数据集.字段` 这种多段限定名引用字段，可以组合来自不同数据集的字段。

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

### 指标作用域

指标既可以定义在单个数据集上，也可以定义在模型层级。两种位置的指标结构完全一致；区别在于表达式可引用的对象、以及指标的用途：
- **数据集级指标 (datasets[].metrics)**：属于单个数据集，基于该数据集的关系定义：对数据集的行做聚合，或是从数据集 `source` 暴露的指标计算而来（规则 7、8）。这样数据集自带指标，并且可以独立被查询。
- **模型级指标 (metrics)**：覆盖模型内多个数据集：可以组合来自多个数据集的字段。

| | 数据集级 `datasets[].metrics` | 模型级根 `metrics` |
|---|---|---|
| 表达式引用 | 本数据集声明字段：直接写单段名称 `field`；引用 `source` 原生列：`source.column`；在 `AGG` 内可以引用 `source` 度量：`source.measure` | 任意数据集的字段，使用多段限定名：`dataset.field`；`AGG` 内可以引用数据集级指标 `AGG(dataset.metric)` |
| 是否跨数据集 | 否 | 是，依靠关联 |
| 引用方式 | `数据集名.指标名` | `指标名` |

**规则**
- 数据集级指标的表达式 **只能引用该指标所属数据集自身声明的字段** (使用无限定的单段名称书写，例如 `SUM(net_amount)`)，以及 **数据集 `source` 的列** (以 `source.column` 形式书写，例如 `SUM(source.quantity)`)。**禁止引用其他数据集的字段**；如果一个指标需要跨数据集引用字段，则它属于模型级指标，必须定义在模型根节点的 `metrics` 下。
- 在数据集级指标中，无限定名称一定指代本数据集声明的字段。`source` 列必须使用 `source` 限定；`source` 大小写不敏感：`source.quantity` 和 `SOURCE.quantity` 指向同一列。即使数据集内已经声明了名为 `amount` 的字段，`source.amount` 仍然指代 `source` 源列。
- `source` 并不是保留字：字段或数据集本身可以命名为 `source`。如果某个数据集声明了一个名叫 `source` 的字段，那么名称 `source` 就代表该字段，此时该数据集的指标就无法再引用 `source` 列。
- 同一个数据集内，声明的字段名和数据集级指标名共用同一个命名空间，二者之间名称必须全部唯一，不能冲突。
- 模型级指标的表达式通过多段限定名 `dataset.field` 引用字段，可以组合来自多个数据集的字段。**不能引用 `source` 源列**。
- 模型级指标可以通过 `AGG(dataset.metric)` 对数据集级指标求值，示例：`AGG(orders.total_revenue) / COUNT(DISTINCT customers.customer_id)`。传给 `AGG` 的参数必须是对数据集级指标的单次引用，写法为 `dataset.metric`；并且该 `AGG` 调用 **不能附带 `FILTER (WHERE ...)` 子句**。模型级指标不允许以其他任何方式引用指标：直接写 `orders.total_revenue`、对字段做 `AGG`、对模型级指标做 `AGG`，全部非法。
- 如果 `source` 是指标关系（measure relation），数据集级指标可以使用 `AGG(source.measure)` 对 `source` 的度量求值，示例：`AGG(source.total_revenue) / COUNT(DISTINCT order_id)`。传给 `AGG` 的参数必须是对 `source` 度量的单次引用，写法为 `source.measure`；并且该 `AGG` 调用 **不能附带 `FILTER (WHERE ...)` 子句**。数据集级指标不能以其他任何方式引用 `source` 度量，也不能在其他场景调用 `AGG`：`SUM(source.total_revenue)`、对字段做 `AGG`、对指标做 `AGG` 均为非法。如果 `source` 不是指标关系，数据集范围指标禁止调用 `AGG`。



8. 调用 `AGG` 的数据集级指标属于派生度量；源度量在查询执行时才计算，不是在模型定义阶段计算；源度量保留它自己的行身份，保证去重语义传递到模型级指标。其他聚合（`COUNT(DISTINCT)` 等）基于数据集行聚合。
9. Ossie 文档本身不声明哪些源列是度量；校验只检查 `AGG` 语法形式。生成 SQL 的消费方必须拒绝非法引用：在 `AGG` 外部访问度量列、对非度量列使用 `AGG`；不能自动替换 `AGG` 为普通聚合，并且可以拒绝不支持的 source。

**数据集级指标示例：**
```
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

**基于指标关系的数据集级指标：**
```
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
在该数据集中，`AGG(total_revenue)`、`AGG(region)` 和 `SUM(source.total_revenue)` 都是非法写法（规则 7）。
表达式为 `total_revenue` 的字段同样不合法，因为字段表达式不能引用指标列。

**非法数据集级指标示例：**
```
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: net_amount
        expression:
          sql: amount - discount
    metrics:
      # 非法：引用了其他数据集，应放到模型根指标
      - name: revenue_per_customer
        expression:
          sql: SUM(net_amount) / COUNT(DISTINCT customers.id)
```

#### 作为 source 的度量关系

关系查询接口文档定义：度量关系是至少包含一个度量列的关系。满足下面全部条件时，source 才被视为度量关系（条款编号参考该文档）：
1. 唯一行多集：查询不管选哪些度量，读取的行集合不变；分组、过滤条件相同时，返回分组结果一致。
2. 所有非度量列都可以用于所有度量的分组、过滤。
3. 度量求值规则：每个度量聚合的行集合、行身份在定义时固定；查询按规范求值。
4. 支持关联：度量关系和其他关系 JOIN 时，每个度量在分组内最多聚合每一行一次。

符合关系查询接口规范的引擎暴露的度量关系满足以上条件。这些条件作用于 source 以及它的查询返回结果。宽表查询接口里的宽表不是度量关系，因为返回分组取决于选中的指标，不满足条件 1。

带有数据集级指标的 Ossie 数据集本身就是度量关系（关系查询接口 3.4）。当前版本不支持把另一个数据集作为本数据集的 `source`。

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

Ossie 模型三层名称：
1. **源列**：表/视图/查询自带列，文档不声明；source 是度量关系时部分列是度量；只有数据集级指标可以在 `AGG` 内部访问度量列。
2. **数据集字段**：`fields` 里声明的字段；字段定义基于本数据集源列，类似视图 SELECT；数据集对外暴露的接口就是字段。
3. **指标**：数据集级指标、模型级指标；数据集级指标还可以引用本数据集源列 `source.column`，以及 `AGG(source.measure)`。

除了数据集自己的字段、数据集级指标，外部不能穿透数据集直接访问源列。数据集没有声明字段时，主键、关联、模型级指标都无法引用它。

| 名称出现位置 | 指向对象 |
|---|---|
| 字段 `expression` | 同数据集源列，且不能是度量列 |
| `primary_key`、`unique_keys` | 同数据集字段 |
| `relationships.from_columns` | `from` 数据集字段 |
| `relationships.to_columns` | `to` 数据集字段 |
| 数据集级指标表达式 | 无限定：本数据集字段；`source.column`：源列；`AGG` 内：源度量 `source.measure` |
| 模型级指标表达式 | `dataset.field`：指定数据集字段；`AGG` 内：数据集级指标 `dataset.metric` |

示例：数据集把源列 `o_totalprice` 包装成字段 `total_amount`：
```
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

下面这些写法非法：
- `SUM(orders.o_totalprice)`、`from_columns: [o_custkey]`：它们是源列，不是暴露字段。
- 模型级指标写 `SUM(total_usd)`：模型级指标必须带数据集限定。
- 数据集指标写 `SUM(o_totalprice)`：裸名称必须指向字段，要写 `SUM(source.o_totalprice)`。

如果字段和源列同名：字段表达式内部该名字指向源列；其余位置指向字段。数据集级指标仍然可以用 `source.amount` 访问源列。

直接面向源表生成 SQL 的消费方，需要把字段引用替换成字段表达式，`source.column` 替换成原始列。例如 `SUM(orders.total_amount)` 编译为 `SUM(o_totalprice)`；`AGG(source.total_revenue)` 编译为 `AGG(total_revenue)`。

当前版本不支持：
- 字段表达式引用其他字段（同数据集或跨数据集）
- 指标引用另一个指标（模型级指标通过 `AGG(dataset.metric)` 除外）
- 把另一个数据集作为 `source`

未来版本可能增加这些能力。

---

## 完整示例
一份包含全部组件的语义模型：
```yaml
version: 0.3.0.dev0
name: ecommerce_analytics
description: E-commerce sales and customer analytics
ai_context:
  instructions: "Use this model for analyzing sales trends, customer behavior, and product performance"

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    description: Customer orders
    fields:
      - name: order_id
        expression:
          sql: order_id
        description: Order identifier

      - name: customer_id
        expression:
          sql: customer_id
        description: Customer identifier

      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
        description: Order date

      - name: amount
        expression:
          sql: amount
        description: Order amount

    metrics:
      - name: total_amount
        expression:
          sql: SUM(amount)
        description: Total order amount
        datatype: Decimal

  - name: customers
    source: sales.public.customers
    primary_key: [id]
    description: Customer information
    fields:
      - name: id
        expression:
          sql: id
        description: Customer identifier

      - name: email
        expression:
          sql: email
        description: Customer email

    metrics:
      - name: customer_count
        expression:
          sql: COUNT(DISTINCT id)
        description: Total number of customers
        datatype: Integer
        ai_context:
          synonyms:
            - "total customers"
            - "customer base"

relationships:
  - name: orders_to_customers
    from: orders
    to: customers
    from_columns: [customer_id]
    to_columns: [id]

metrics:
  - name: revenue_per_customer
    expression:
      sql: SUM(orders.amount) / COUNT(DISTINCT customers.id)
    description: Average revenue per customer
    datatype: Decimal

nonportable_extensions:
  - vendor_name: SNOWFLAKE
    data:
      warehouse: ANALYTICS_WH
```

---

## 10. AI 上下文结构（AI Context Structure）

`ai_context` 可以是简单字符串，或者结构化对象：

简单字符串：
```yaml
ai_context: "orders, purchases, sales"
```

结构化对象：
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

## 11. 版本历史

未发布开发版本内重要变更、迁移影响见 `docs/spec_changes.md`。
- **0.3.0.dev0**（未发布）：下一个小版本，schema 仍可变，不要生产依赖。
  - 替代 `0.2.0.dev0`；不存在正式 0.2.0 版本。标记 `0.2.0.dev0` 的文档需要升级为 `0.3.0.dev0`。
  - `source` 支持 `kind: table` + `identifier` 列表；字符串形式 source 保留不变；消费方拒绝不识别的 kind。
  - 破坏性变更：`custom_extensions` 重命名为 `nonportable_extensions`；`data` 是对象，不再是 JSON 字符串；`data` 内日期、时间戳、非有限浮点数属于 schema 错误。
  - 破坏性变更：表达式内 `dialects` 重命名为 `nonportable_dialects`；条目结构不变。
  - 破坏性变更：`nonportable_dialects` 里面的 `OSSIE_SQL_2026` 不再特殊；顶层 `sql` 才是唯一可移植形式。
  - 破坏性变更：文档根直接放一个模型，移除 `semantic_model` 数组包裹。
  - 破坏性变更：`OSSIE_SQL_2026` 的 `DATEDIFF` 按跨越边界计数（`DATEDIFF(month, '2015-12-31', '2016-01-01')` 结果为 1）；引擎行为不一致时要等价改写。
  - 破坏性变更：`ROUND(x, d)` 四舍五入远离 0；`/` 是真除法（`5 / 2 = 2.5`）。
  - 破坏性变更：`EXTRACT` / `DATE_PART` 的 `DAYOFWEEK` 遵循 ISO 8601：周一=1，周日=7。
  - 破坏性变更：`GREATEST`、`LEAST` 遵循 SQL:2023，任意参数为 NULL 结果为 NULL；行为不一致的引擎要等价改写。
  - 破坏性变更：指标、主键、唯一键、关联列引用的是数据集字段，不是源列；模型级指标必须 `dataset.field`，数据集级指标裸写字段名；旧转换器如果直接读源列，需要修正解析逻辑。
  - 数据集级指标可以写 `source.column` 引用源列。
  - 模型级指标可以 `AGG(dataset.metric)` 引用数据集级指标。
  - 破坏性变更：主键、唯一键不能重复字段；大小写不敏感，`[email, EMAIL]` 非法；重复定义同一个唯一键是警告。
  - 数据集级指标可以在 source 是度量关系时 `AGG(source.measure)`；字段不能引用度量列。
  - 关联支持 `cardinality`：`ManyToOne`（默认）、`OneToMany`、`OneToOne`；默认假设多方在 from 的工具需要读取这个标记。
  - 字段、指标增加 `display_name`、`extended_metadata`；包含 `group_labels`、`hidden`；指标增加 `desired_direction`；字段增加 `default_aggregation`、`default_time_granularity`；这些元数据不改变查询结果。
- **0.1.1（2025-12-11）**：初始发布
  - 基础语义模型结构
  - 数据集、关联、字段、指标支持
  - 多方言指标表达式
  - 厂商扩展框架
  - Agent 上下文支持

---
