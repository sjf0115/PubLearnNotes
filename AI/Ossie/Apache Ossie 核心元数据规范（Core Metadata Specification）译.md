<!--
  Licensed to the Apache Software Foundation (ASF) under one
  or more contributor license agreements.  See the NOTICE file
  distributed with this work for additional information
  regarding copyright ownership.  The ASF licenses this file
  to you under the Apache License, Version 2.0 (the
  "License"); you may not use this file except in compliance
  with the License.  You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

  Unless required by applicable law or agreed to in writing,
  software distributed under the License is distributed on an
  "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
  KIND, either express or implied.  See the License for the
  specific language governing permissions and limitations
  under the License.
-->

> 译文来源：Apache Ossie 核心元数据规范（英文原文）
> 原文链接：https://github.com/apache/ossie/blob/main/core-spec/spec.md
> 版本：0.3.0.dev0（草稿）· 本文档为忠实的中文翻译，代码、字段名与枚举值保持原文不变。

# Apache Ossie - 核心元数据规范

> **草稿版本** —— 尚在开发中，schema 可能在 0.3.0 正式发布前发生变更。

**版本：** 0.3.0.dev0

## 目标（Goals）

- **标准化（Standardization）**：为语义模型定义建立统一的语言与结构，确保在各种工具与系统之间保持一致且易于解读。
- **可扩展性（Extensibility）**：支持领域特定的扩展，同时保持核心兼容性。
- **互操作性（Interoperability）**：支持在不同 AI 与 BI 应用之间进行交换与复用。

## 目录（Table of Contents）

1. [枚举（Enumerations）](#enumerations)
2. [语义模型（Semantic Model）](#semantic-model)
3. [数据集（Datasets）](#datasets)
4. [关系（Relationships）](#relationships)
5. [字段（Fields）](#fields)
6. [指标（Metrics）](#metrics)
7. [扩展元数据（Extended Metadata）](#extended-metadata)
8. [非可移植扩展（Non-portable Extensions）](#non-portable-extensions)
9. [名称解析（Name Resolution）](#name-resolution)
10. [完整示例（Complete Example）](#complete-example)
11. [AI 上下文结构（AI Context Structure）](#ai-context-structure)
12. [版本历史（Version History）](#version-history)
13. [许可（License）](#license)

---

## 枚举（Enumerations）

贯穿整个规范使用的标准枚举值。

### 方言（Dialects）

`dialect` 字段是一个自由格式字符串（free-form string），允许使用任何表达式语言，
而无需变更核心规范。

`OSSIE_SQL_2026` 是本规范定义了其语义的唯一表达式语言
（Ossie 的可移植 SQL 表达式语言，参见 `expression_language.md`），它书写在
表达式的顶层 `sql` 中，而不是作为一个 dialect 条目。每一个 `dialect` 值标识的都是某个
厂商或第三方的表达式语言，Ossie 将其视为不透明（opaque）对象，实现方 MAY（可以）忽略它。
注册某个方言并不意味着 Ossie 支持在该方言中进行查询（参见
[Model Declaration vs. Querying](expression_language.md#model-declaration-vs-querying)）。

关于方言的非规范性（non-normative）目录，参见
[extensions/nonportable_dialects.md](../extensions/nonportable_dialects.md)。

### 数据类型（Data types）

`DataType` 独立于其角色与物理表示，声明某个字段或指标的逻辑值类型。
这些共享名称与 ontology（本体）规范的内建值类型保持一致；`Time`、`DateTimeTz` 与
`Opaque` 是额外增加的核心数据类型。

| DataType | 描述 |
|----------|-------------|
| `String` | 变长 Unicode 字符数据；长度与排序规则（collation）未作规定。 |
| `Integer` | 精确的整数；位宽与有无符号未作规定。 |
| `Decimal` | 精确的十进制数；精度与标度（scale）未作规定。 |
| `Float` | 近似的浮点数。 |
| `Boolean` | 逻辑双值真值类型。 |
| `Date` | 日历日期，不含时间部分。 |
| `Time` | 一天中的时刻，不含日期或时区。 |
| `DateTime` | 本地/民用（civil）日期与时间，不含时区或偏移。 |
| `DateTimeTz` | 带有足够偏移或时区上下文、足以标识某一瞬时时刻的日期与时间。不保证保留具名时区标识符。 |
| `Opaque` | 已知类型，但位于可移植词汇之外。当类型未知或未指定时省略 `datatype`。厂商可在 `nonportable_extensions` 下记录自己的类型名称；该记录不属于可移植类型的一部分。 |

## 语义模型（Semantic Model）

每个 JSON 或 YAML 文档恰好表示一个语义模型。

一个独立文档必须包含 `version`、`name`，以及一个非空的 `datasets`
数组。对于批量交换，请使用多个独立的模型文档。本规范不定义
打包（bundle）格式，也不定义跨模型引用。

### Schema

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `version` | string | 是 | Apache Ossie 规范版本（`0.3.0.dev0`） |
| `name` | string | 是 | 语义模型的唯一标识符 |
| `description` | string | 否 | 供人阅读的描述 |
| `ai_context` | string/object | 否 | 面向 AI 工具的附加上下文（例如自定义指令） |
| `datasets` | array | 是 | 逻辑数据集（事实表与维表）的集合 |
| `relationships` | array | 否 | 定义各逻辑数据集之间如何连接 |
| `metrics` | array | 否 | 模型作用域（model-scoped）的指标：用于跨数据集的聚合，或需要感知跨数据集概念的聚合。参见 [Metric Scoping](#metric-scoping)。 |
| `nonportable_extensions` | array | 否 | 厂商特定属性，用于可扩展性 |

### 示例（Example）

```yaml
version: 0.3.0.dev0
name: sales_analytics
description: 销售与客户分析模型
ai_context:
  instructions: "使用本模型进行销售分析与客户洞察"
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

同一文档结构的 JSON 形式：

```json
{
  "version": "0.3.0.dev0",
  "name": "sales_analytics",
  "datasets": [
    {"name": "orders", "source": "sales.public.orders"}
  ]
}
```

### 迁移早期文档形态（Migrating earlier document shapes）

这是尚未发布的 `0.3.0.dev0` 规范中的一项破坏性变更（breaking change）。早期
版本与早期开发快照使用一个 `semantic_model` 数组。当前 schema 只接受扁平的文档形态；它不接受数组，
也不接受对象包裹（object-valued wrapper）的形式。

要迁移一个只包含单个模型的文档，把该模型的属性移到根层级并移除 `semantic_model`。
迁移后的文档请使用 `version: 0.3.0.dev0`。移除任何根层级的 `dialects` 与 `vendors` 声明；将逐表达式的
方言（per-expression dialects）与厂商信息保留在 `nonportable_extensions` 中。对于
多个模型，为每个模型创建一个文档并分别校验其结果。空的
模型数组无法产生有效的模型文档。请保留模型内容与非可移植扩展；在拆分文档时，
切勿静默地只挑选第一个模型，也不要覆盖某个文件。

对于 [ontology maps](../ontology/ontology.md#ontology-mappings)（本体映射），每个内嵌的
模型都必须是一个完整的 core（核心）文档。

---

## 数据集（Datasets）

逻辑数据集表示业务实体或概念（事实表与维表）。它们包含字段，并定义数据的结构。

### Schema

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `name` | string | 是 | 数据集的唯一标识符 |
| `source` | string/object | 是 | 对某个表或视图、或某个查询的引用。参见 [Source](#source)。 |
| `primary_key` | array | 否 | 能唯一标识各行的数据集字段，每个字段只命名一次 |
| `unique_keys` | array of arrays | 否 | 唯一键定义的数组，每一项是一个数据集字段列表，每个字段只命名一次 |
| `description` | string | 否 | 供人阅读的描述 |
| `ai_context` | string/object | 否 | 面向 AI 工具的附加上下文（例如同义词、常用术语） |
| `fields` | array | 否 | 行级（row-level）属性，用于分组、过滤以及指标表达式 |
| `metrics` | array | 否 | 数据集作用域（dataset-scoped）的指标，即在语义上归属于该数据集的指标；表达式以单段（single-part）名称引用其已声明的字段，并以 `source.column` 引用其来源列，且完全在该数据集内解析。当 `source` 是一个度量关系（measure relation）时，它们可以用 `AGG(source.measure)` 求值其度量。参见 [Metric Scoping](#metric-scoping)。 |
| `nonportable_extensions` | array | 否 | 厂商特定属性 |

### Source

`source` 是一个字符串，或一个带有 `kind` 的对象。

```yaml
# 一个字符串：表引用或查询
source: sales.public.orders

# 一个表，按其各部分命名
source:
  kind: table
  identifier: [sales, public, orders]
```

- 一个字符串形式的 `source` 可以命名某个表或视图，或包含一个查询。其解释因消费方（consumer）而异。
- `kind: table` 命名一个表或视图。`identifier` 是一个由非空字符串组成的有序列表。每个部分是一个按存储原样保存的名称，且某个部分内部的 `.` 是字面量。最后一个部分命名该表或视图。其前面的各位置不暗示特定的 catalog（目录）或 schema（模式）层级。
- 消费方 MUST（必须）拒绝其不支持的 `kind` 所对应的 source。

### 主键示例（Primary Key Examples）

```yaml
# 简单主键
primary_key: [customer_id]

# 复合主键
primary_key: [order_id, line_number]
```

### 唯一键示例（Unique Keys Examples）

```yaml
# 多个唯一键（每个可以是简单键或复合键）
unique_keys:
  - [email]                    # 简单唯一键
  - [first_name, last_name]    # 复合唯一键
```

一个键就是它所命名的字段集合，因此它对每个字段只命名一次。未加引号的
字段名以大小写不敏感（case-insensitive）方式解析（参见
[Namespacing and Identifier Resolution](expression_language.md#namespacing-and-identifier-resolution)），
所以 `[email, EMAIL]` 会对同一个字段命名两次，属于无效。两个 `unique_keys`
定义，若以任意顺序、任意大小写命名了相同的字段，即等同于把同一个键声明了两次；这是冗余而非无效，
校验会将其作为警告（warning）报告。

### 示例（Example）

```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    unique_keys:
      - [order_id]
      - [order_number]
    description: 订单交易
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

## 关系（Relationships）

关系通过各数据集字段之间的相等条件，把逻辑数据集连接起来。它们支持简单键与复合键。

### Schema

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `name` | string | 是 | 关系的唯一标识符 |
| `from` | string | 是 | 包含 `from_columns` 的逻辑数据集 |
| `to` | string | 是 | 包含 `to_columns` 的逻辑数据集 |
| `from_columns` | array | 是 | "from" 数据集中的字段名称数组 |
| `to_columns` | array | 是 | "to" 数据集中的字段名称数组 |
| `cardinality` | string (enum) | 否 | `ManyToOne`、`OneToMany` 或 `OneToOne`。参见 [Cardinality](#cardinality)。 |
| `ai_context` | string/object | 否 | 面向 AI 工具的附加上下文 |
| `nonportable_extensions` | array | 否 | 厂商特定属性 |

### 重要说明（Important Notes）

- 尽管名字如此，`from_columns` 与 `to_columns` 包含的是在 `from` 和 `to` 数据集中所声明的**字段**名称，而不是这些数据集**来源**的**列**名称。参见 [Name Resolution](#name-resolution)。
- `from_columns` 中字段的顺序必须与 `to_columns` 中的顺序一一对应
- 两个数组必须具有相同数量的字段
- 对于简单关系，使用单个字段：`[field1]`
- 对于复合关系，使用多个字段：`[field1, field2]`

### 基数（Cardinality）

`cardinality` 描述关系两侧各能匹配的最大行数：

| 值 | 含义 |
|-------|---------|
| `ManyToOne` | 每个 `from` 行至多匹配一个 `to` 行。 |
| `OneToMany` | 每个 `to` 行至多匹配一个 `from` 行。 |
| `OneToOne` | 上述两个条件同时成立。 |

默认值是 `ManyToOne`。基数（cardinality）仅供参考说明，并不隐含引用完整性、连接类型或过滤传播。多对多（many-to-many）基数不受支持。

### 示例（Examples）

**简单关系（Simple Relationship）：**

```yaml
- name: orders_to_customers
  from: orders
  to: customers
  from_columns: [customer_id]
  to_columns: [id]
```

**复合关系（Composite Relationship）：**

```yaml
# order_lines.product_id = products.id AND order_lines.variant_id = products.variant_id
- name: order_lines_to_products
  from: order_lines
  to: products
  from_columns: [product_id, variant_id]
  to_columns: [id, variant_id]
```

---
## 字段（Fields）

字段表示可用于分组、过滤以及出现在指标表达式中的行级属性。它们可以是简单的列引用，也可以是计算表达式。

在一个数据集内部，字段名称与数据集作用域指标名称共享同一个命名空间，因此某个字段的名称 MUST NOT（不得）与同一数据集的数据集作用域指标名称冲突（参见 [Metric Scoping](#metric-scoping)）。

### Schema

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `name` | string | 是 | 该字段在数据集内的唯一标识符 |
| `expression` | object | 是 | 带有方言支持的表达式定义 |
| `dimension` | object | 否 | 维度元数据（例如 `is_time` 标志） |
| `label` | string | 否 | 用于分类的标签 |
| `display_name` | string | 否 | 向用户显示的、取代 `name` 的名称。它不是标识符；引用时使用 `name`。 |
| `description` | string | 否 | 供人阅读的描述 |
| `datatype` | string (enum) | 否 | 该字段的逻辑数据类型。参见 [Data types](#data-types)。 |
| `ai_context` | string/object | 否 | 面向 AI 工具的附加上下文（例如同义词） |
| `extended_metadata` | object | 否 | 不改变查询结果的元数据。参见 [Extended Metadata](#extended-metadata)。 |
| `nonportable_extensions` | array | 否 | 厂商特定属性 |

### 表达式对象（Expression Object）

使用 `sql` 作为主要的、可移植的表达式。可选的厂商特定变体可以在
`nonportable_dialects` 中提供（见下方的多方言示例）。
`nonportable_dialects` 中的条目对于保留转换器的往返（round trip）很有用，但
其语义对 Ossie 本身而言是未定义的（参见 [Dialects](#dialects)）。

**结构（Structure）：**

```yaml
expression:
  sql: "customer_id"  # 主要的、可移植的 OSSIE_SQL_2026 形式
```

**要点（Key Points）：**

- 使用标量 SQL 表达式（不含聚合）
- 可以是简单的列引用（例如 `customer_id`），也可以是计算表达式（例如 `first_name || ' ' || last_name`）
- 可选的顶层 `sql` 是主要的、可移植的形式，以 OSSIE_SQL_2026 书写
- 顶层 `sql` 与 `nonportable_dialects` 两者之中至少有一个 MUST（必须）存在；其中任一个 MAY（可以）独立存在
- 顶层 `sql` 是唯一可移植的形式。`nonportable_dialects` 中的条目永远不能替代它
- 标识符引用的是数据集 `source` 的列，而不是其他字段。参见 [Name Resolution](#name-resolution)。
- 字段表达式 MUST NOT（不得）引用 `source` 的某个度量列，因为字段永远不是度量。数据集作用域指标用 `AGG(source.measure)` 求值某个来源度量。针对 `source` 生成 SQL 的消费方会检查此规则（参见 [Metric Scoping](#metric-scoping)，规则 9）。
- 同一字段可以提供多个方言版本

### 维度对象（Dimension Object）

| 字段 | 类型 | 描述 |
|-------|------|-------------|
| `is_time` | boolean | 时间角色（temporal-role）标志。当为 `true` 时，区分时间维度的消费方（例如用于时间序列分析或时间过滤）应将此字段视为时间维度。这是一个*角色*标志，独立于字段的数据类型。参见 [DataType and `is_time`: type vs. role](#datatype-and-is_time-type-vs-role)。 |

### 示例（Examples）

**维度的简单列引用（Simple Column Reference for a Dimension）：**

```yaml
- name: customer_id
  expression:
    sql: customer_id
  description: 客户标识符
  dimension:
    is_time: false
```

**计算字段（Computed Field）：**

```yaml
- name: full_name
  expression:
    sql: first_name || ' ' || last_name
  description: 客户全名
  ai_context:
    synonyms:
      - "name"
      - "customer name"
```

**时间维度（Time Dimension）：**

```yaml
- name: order_date
  expression:
    sql: order_date
  datatype: Date
  dimension:
    is_time: true
  description: 下单日期
  ai_context:
    synonyms:
      - "purchase date"
      - "transaction date"
```

**多方言字段（Multi-Dialect Field）：**

```yaml
- name: email_normalized
  expression:
    sql: LOWER(email)
    nonportable_dialects:
      - dialect: SNOWFLAKE
        expression: LOWER(email)::VARCHAR
      - dialect: BIGQUERY
        expression: SAFE_CAST(LOWER(email) AS STRING)
  description: 规范化后的电子邮件地址
```

### DataType 与 `is_time`：类型 vs. 角色（type vs. role）

`datatype` 与 `dimension.is_time` 是两个相互独立、回答不同问题的属性：

- **`datatype`** 描述字段的*数据类型*（例如 `Date`、`Integer`、`String`、`DateTimeTz`）：该字段持有哪一类值。
- **`dimension.is_time`** 是一个*时间角色标志*：无论字段的数据类型如何，该字段是否应被当作时间维度用于时间序列分析或时间过滤。

**`is_time` 的默认值。** 当未显式设置 `is_time` 时，若 `datatype` 属于 `Date`、`Time`、`DateTime`、`DateTimeTz` 之一，则默认为 `true`，否则为 `false`。显式的 `is_time` 始终优先。若要在某个时间类型的列上（例如你不希望它落在时间轴上的审计字段 `created_at`）设为 `is_time: false`，即可退出该默认行为。

常见组合：

| 列示例 | `datatype` | `is_time` | 生效角色 | 原因 |
|---|---|---|---|---|
| `d_date`（日历日期） | `Date` | 省略 | 时间维度 | 时间类型的 `datatype`；`is_time` 默认为 `true`。 |
| `order_timestamp` | `DateTimeTz` | 省略 | 时间维度 | 同上。 |
| `created_at`（审计时间戳） | `DateTime` | `false` | 普通维度 | 显式退出时间类型默认。 |
| `d_year`（整数年份粒度） | `Integer` | `true` | 时间维度 | 非时间类型的 `datatype`；`is_time: true` 使角色明确。 |
| `d_quarter_name`（例如 `"Q1"`） | `String` | `true` | 时间维度 | 字符串值的时间粒度。 |
| `customer_id` | `Integer` | 省略 | 普通维度 | 非时间类型的 `datatype`；`is_time` 默认为 `false`。 |

> **先例（Precedent）。** 这种类型/角色的分离与 [Snowflake Semantic Views 的 YAML 撰写形式](https://docs.snowflake.com/en/user-guide/views-semantic/semantic-view-yaml-spec)如出一辙，后者有一个结构性的 `time_dimensions:` 集合，其条目可以携带任意 `data_type`。已发布的示例将 `order_year` 标注为 `data_type: NUMBER`。LookML 通过其 [`dimension_group`](https://cloud.google.com/looker/docs/reference/param-field-dimension-group) 支持类似的分离，其 `datatype` 枚举涵盖 `date`、`datetime`、`timestamp`，以及整数编码的形式 `epoch` 与 `yyyymmdd`。

**消费方指引（Consumer guidance）。**

- 对于*数据类型*类问题（类型转换、序列化、下游类型推断）：在存在时优先使用 `datatype`。若仅设置了 `is_time: true`，不要据此推断某个具体的标量类型。
- 对于*角色*类问题（在查询 UI 中将字段归类为时间维度、生成时间序列输出段落、选择时间感知的聚合）：当 `is_time` 解析为 `true` 时——无论是显式设置还是由时间类型 `datatype` 默认得出——都将该字段视为时间维度。

---

## 指标（Metrics）

定义在业务数据上的定量度量，表示诸如求和、平均、比率等关键计算。

指标有两种类型：

- **数据集作用域（Dataset-scoped）**（`datasets[].metrics`）：归属于单个数据集的聚合。表达式以单段名称引用该数据集已声明的字段，以 `source.column` 引用其来源列，且完全在该数据集内解析。
- **模型作用域（Model-scoped）**（模型根级 `metrics`）：跨越整个模型中多个数据集的聚合。表达式以多段 `dataset.field` 名称引用字段，并可组合来自多个数据集的字段。

模型作用域指标表达式引用数据集字段。数据集作用域指标表达式引用该数据集的字段，也可引用其 `source` 的列，写作 `source.column`。模型作用域指标只能通过 `AGG(dataset.metric)` 引用某个数据集作用域指标。不支持其他指标引用方式。当某个数据集的 `source` 是一个度量关系时，其数据集作用域指标可以用 `AGG(source.measure)` 求值来源的度量。关于支配每种指标的规则参见 [Metric Scoping](#metric-scoping)，关于名称如何解析参见 [Name Resolution](#name-resolution)。

### Schema

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `name` | string | 是 | 指标的唯一标识符 |
| `expression` | object | 是 | 带有方言支持的表达式定义 |
| `display_name` | string | 否 | 向用户显示的、取代 `name` 的名称。它不是标识符；引用时使用 `name`。 |
| `description` | string | 否 | 供人阅读的描述，说明该指标度量什么 |
| `datatype` | string (enum) | 否 | 该指标的逻辑数据类型。参见 [Data types](#data-types)。 |
| `ai_context` | string/object | 否 | 面向 AI 工具的附加上下文（例如同义词） |
| `extended_metadata` | object | 否 | 不改变查询结果的元数据。参见 [Extended Metadata](#extended-metadata)。 |
| `nonportable_extensions` | array | 否 | 厂商特定属性 |

### 表达式对象（Expression Object）

使用 `sql` 作为主要的、可移植的指标表达式。可选的厂商特定变体可以在
`nonportable_dialects` 中提供。
`nonportable_dialects` 中的条目对于保留转换器的往返很有用，但
其语义对 Ossie 本身而言是未定义的（参见 [Dialects](#dialects)）。

```yaml
expression:
  sql: "SUM(order.sales) / COUNT(DISTINCT order.customer_id)"  # 主要的、可移植的 OSSIE_SQL_2026 形式
  nonportable_dialects:
    - dialect: BIGQUERY
      expression: "SAFE_DIVIDE(SUM(order.sales), COUNT(DISTINCT order.customer_id))"
```

顶层 `sql` 与 `nonportable_dialects` 两者之中至少有一个 MUST（必须）存在；其中任一个 MAY（可以）独立存在。顶层 `sql` 是唯一可移植的形式；`nonportable_dialects` 中的条目永远不能替代它。

### 示例（Examples）

**简单聚合（Simple Aggregation）：**

```yaml
- name: total_revenue
  expression:
    sql: SUM(orders.amount)
  description: 所有订单的总营收
  datatype: Decimal
  ai_context:
    synonyms:
      - "total sales"
      - "revenue"
```

**跨数据集指标（Cross-Dataset Metric）：**

```yaml
- name: avg_orders
  expression:
    sql: SUM(orders.amount) / COUNT(DISTINCT customers.id)
  description: 平均订单
  datatype: Decimal
  ai_context:
    synonyms:
      - "Order Average by customer"
```

### 指标作用域（Metric Scoping）

一个指标可以定义在单个数据集上，也可以定义在模型层级。两种位置使用完全相同的指标结构；它们的区别在于表达式可以引用什么，以及该指标的用途：

- **数据集作用域**指标（`datasets[].metrics`）归属于单个数据集，定义在该数据集的关系（relation）之上：它聚合该数据集的行，或衍生自该数据集 `source` 所暴露的度量（规则 7 与规则 8），从而该数据集携带自己的度量并可独立被查询。
- **模型作用域**指标（模型根级 `metrics`）跨越模型中的多个数据集：它组合来自多个数据集的字段。

| | 数据集作用域（`datasets[].metrics`） | 模型作用域（模型根级 `metrics`） |
|---|---|---|
| 表达式引用 | 本数据集已声明的字段，单段形式：`field`；其 `source` 的列：`source.column`；在 `AGG` 内部：其 `source` 的度量：`AGG(source.measure)` | 任意数据集的字段，多段形式：`dataset.field`；在 `AGG` 内部：数据集作用域指标：`AGG(dataset.metric)` |
| 是否跨越数据集 | 否 | 是，通过关系 |
| 被引用为 | `dataset_name.metric_name` | `metric_name` |

**规则（Rules）**

1. 数据集作用域指标的表达式 MUST 只引用声明它的那个数据集的已声明字段，以单段（无限定）名称书写：`SUM(net_amount)`；以及该数据集 `source` 的列，写作 `source.column`：`SUM(source.quantity)`。它 MUST NOT 引用另一个数据集的字段；一个必须这样做的指标即为模型作用域，且 MUST 声明在模型根级 `metrics` 中。
2. 在数据集作用域指标中，一个未限定名称 MUST 是该数据集的已声明字段。一个来源列 MUST 以 `source` 限定，且该限定词大小写不敏感：`source.quantity` 与 `SOURCE.quantity` 命名的是同一列。即使数据集声明了一个名为 `amount` 的字段，`source.amount` 引用的仍是来源列。
3. `source` 不是保留字：字段或数据集可以命名为 `source`。如果某个数据集声明了一个名为 `source` 的字段，那么名称 `source` 指代的是该字段，于是该数据集的指标便无法引用来源列。
4. 在一个数据集内部，已声明的字段名称与数据集作用域指标名称共享一个命名空间，且二者之间 MUST 全部唯一。
5. 模型作用域指标的表达式以多段名称 `dataset.field` 引用字段，且 MAY 组合来自多个数据集的字段。它不能引用来源列。
6. 模型作用域指标 MAY 用 `AGG(dataset.metric)` 求值一个数据集作用域指标：`AGG(orders.total_revenue) / COUNT(DISTINCT customers.customer_id)`。该参数 MUST 是对某个数据集作用域指标的单个引用，写作 `dataset.metric`，且该调用 MUST NOT 带有 `FILTER (WHERE ...)` 子句。模型作用域指标 MUST NOT 以任何其他方式引用指标：裸写 `orders.total_revenue`、对字段使用 `AGG`、以及对模型作用域指标使用 `AGG`，均为无效。
7. 当数据集的 `source` 是一个度量关系时（参见 [Measure Relation as a `source`](#measure-relation-as-a-source)），数据集作用域指标 MAY 用 `AGG(source.measure)` 求值该 `source` 的某个度量：`AGG(source.total_revenue) / COUNT(DISTINCT order_id)`。该参数 MUST 是对 `source` 某个度量的单个引用，写作 `source.measure`，且该调用 MUST NOT 带有 `FILTER (WHERE ...)` 子句。数据集作用域指标 MUST NOT 以任何其他方式引用来源度量，也 MUST NOT 以任何其他方式调用 `AGG`：`SUM(source.total_revenue)`、对字段使用 `AGG`、以及对指标使用 `AGG`，均为无效。如果 `source` 不是度量关系，数据集作用域指标 MUST NOT 调用 `AGG`。
8. 调用了 `AGG` 的数据集作用域指标是一个衍生度量（derived measure，见 [Relational Query Interface](relational_semantics.md) 第 5.2 节），其数据集仍然是一个把该指标作为度量列的关系。`AGG(source.measure)` 调用把来源度量组合进该指标，而不是在该指标被定义之处对它求值：来源度量是在某个消费查询求值该指标时、在该查询的上下文中被求值的。`source` 的每个度量都保持它所聚合的那些行及其行身份（row identity）（该文档第 3.2 与 3.3 节），即使当 `source` 拥有行身份各不相同的多个度量时也是如此。因此该指标保持了每个来源度量的“无重复”保证（该文档第 8.3 节），即使当某个模型作用域指标用 `AGG(dataset.metric)` 求值它时也是如此。它的其他聚合，例如 `COUNT(DISTINCT order_id)`，聚合的是该数据集的行。
9. Ossie 文档不声明哪些来源列是度量，因此文档校验只检查每个 `AGG` 调用的形式。针对数据集 `source` 生成 SQL 的消费方 MUST 拒绝在 `AGG` 之外引用某个来源度量的指标或字段，也 MUST 拒绝在某个并非 `source` 度量的列上调用 `AGG` 的指标——包括当该 `source` 没有任何度量时。它 MUST NOT 用普通聚合替换 `AGG`，且 MAY 拒绝它并不支持的某个 `source`。

**示例：数据集作用域指标**

```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
        description: 订单标识符
      - name: net_amount
        expression:
          sql: amount - discount
        description: 折扣后的订单金额

    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)
        description: 折扣后的订单总额
        datatype: Decimal

      - name: order_count
        expression:
          sql: COUNT(order_id)
        description: 订单数量
        datatype: Integer
```

在消费方中以 `orders.total_net_amount` 与 `orders.order_count` 引用。

**示例：基于度量关系的数据集作用域指标**

```yaml
datasets:
  - name: orders
    source: sales.semantic.order_metrics   # 一个度量关系：total_revenue 是一个度量列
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
        description: 营收，按来源度量的定义

      - name: revenue_per_order
        expression:
          sql: AGG(source.total_revenue) / COUNT(DISTINCT order_id)
        description: 营收除以订单数量
```

在这个数据集中，`AGG(total_revenue)`、`AGG(region)` 与 `SUM(source.total_revenue)` 均无效（规则 7）。一个表达式为 `total_revenue` 的字段同样无效，因为字段表达式不能引用度量列（参见 [Fields](#fields)）。

**示例：无效的数据集作用域指标**

```yaml
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: net_amount
        expression:
          sql: amount - discount
    metrics:
      # 无效（规则 1）：引用了 customers 数据集，因此该指标是
      # 模型作用域的，应归属于模型根级 metrics
      - name: revenue_per_customer
        expression:
          sql: SUM(net_amount) / COUNT(DISTINCT customers.id)
```

#### 作为 `source` 的度量关系（Measure Relation as a `source`）

[Relational Query Interface](relational_semantics.md)（关系查询接口）把度量关系定义为一个至少含有一个度量列的关系（第 3.1 节）。本节将该定义应用于 `source`——即引擎所持有的一个对象。对于规则 7，当且仅当某个 `source` 至少含有一个度量列且满足以下所有条件时，它才是一个度量关系。所引用的节号均指那份文档。

1. **唯一的行多重集（multiset）。** 该 `source` 拥有一个行多重集，且对其进行的每个查询都读取它。该多重集不依赖于某个查询选择了哪些列。因此，对于相同的分组列与过滤条件，无论查询求值零个、一个还是多个度量，都会返回相同的分组（第 8.4 节）。
2. **每个度量可按每个列。** 查询可以按照 `source` 中任何非度量的列，对每个度量进行分组与过滤（第 7.3 与 7.4 节）。
3. **度量求值。** 每个度量聚合的那些行是在该度量被定义之处就固定下来的。那些行拥有一个不会被查询改变的行身份（第 3.2 节）。查询按照第 8.1 节的定义对该度量求值。
4. **连接。** 查询可以把该 `source` 与另一个关系连接。在这样一个查询中，每个度量在每个分组内仍然至多聚合它的每一行一次（第 7.6 与 8.3 节）。

一个遵循 Relational Query Interface（该文档第 12 节）的引擎，会暴露满足这些条件的度量关系。

上述条件适用于每个 `source`，以及其查询所返回的结果。Layer 3 宽表（[Wide Table Query Interface](wide_table_semantics.md)）并不是度量关系，即使某个查询可以在 `FROM` 中命名它、并用 `AGG` 求值它的度量也是如此：某个查询所返回的分组依赖于它所求值的度量（该文档第 6.1 节），因此条件 1 不成立。

一个拥有数据集作用域指标的 Ossie 数据集，其关系是一个度量关系（Relational Query Interface 第 3.4 节）。本版本仍然不支持把另一个数据集作为其 `source` 的数据集（参见 [Name Resolution](#name-resolution)）。

---
## 扩展元数据（Extended Metadata）

字段或指标上的 `extended_metadata` 存放那些不改变查询结果的可选属性：实现方 MUST NOT 因为设置了其中某项而改变查询结果。其理据见：[Extended Metadata](extended_metadata.md)。

| 属性 | 适用于 | 类型 |
|----------|------------|------|
| `group_labels` | 字段、指标 | array of strings（字符串数组） |
| `hidden` | 字段、指标 | boolean（布尔） |
| `desired_direction` | 指标 | string (enum)（枚举字符串） |
| `default_aggregation` | 字段 | string (enum)（枚举字符串） |
| `default_time_granularity` | 字段 | string (enum)（枚举字符串） |

把属性放在错误种类的对象上——例如把 `desired_direction` 放在字段上——是一个 schema 错误。

### 分组标签（Group labels）

一个或多个分组，例如字段列表中的文件夹（`Revenue`、`Financial Metrics`）。分组不构成层级，也不构成下钻路径（drill path）。

### 隐藏（Hidden）

`hidden: true` 请求消费方把该字段或指标从字段列表中略去。一个被隐藏的字段或指标仍然可以被查询、并按名称引用。`hidden` 不是访问控制；消费方 MUST NOT 依赖它来保护数据。

### 期望方向（Desired direction）

表示该指标取值越高是否越好。它设置在指标上而非字段上，因为同一个字段可以支撑方向相反的多个指标，例如营收（revenue）与退款（refunds）。

| 值 | 含义 |
|-------|---------|
| `higher_is_better` | 数值升高更好 |
| `lower_is_better` | 数值降低更好 |
| `neutral` | 两个方向都不好或都好 |

### 默认聚合（Default aggregation）

消费方针对该字段应当建议使用的聚合。

| 值 | 含义 |
|-------|---------|
| `sum`、`avg`、`min`、`max`、`count`、`count_distinct` | 相应的聚合函数 |
| `median` | `MEDIAN` |
| `stddev`、`variance` | `STDDEV`、`VARIANCE`（样本统计量） |
| `none` | 不隐式聚合 |

省略该属性表示没有偏好，消费方应用其自身的默认值。`none`——例如用于 `customer_id` 这样的数值标识符上——表示除非用户要求，否则消费方 SHOULD NOT（不应该）添加聚合。

### 默认时间粒度（Default time granularity）

消费方针对时间维度应当建议使用的时间桶（time bucket，参见 [Dimension Object](#dimension-object)）。

| 值 | 含义 |
|-------|---------|
| `day`、`week`、`month`、`quarter`、`year` | 建议使用该时间桶 |
| `auto` | 由消费方根据查询的时间范围选择时间桶 |

省略该属性表示没有偏好。不支持 `auto` 的消费方使用其自身默认值。

### 示例（Example）

```yaml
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

## 非可移植扩展（Non-portable Extensions）

`nonportable_extensions` 为一次往返携带厂商特定的状态。每个条目
都有一个厂商名称和一个结构化的 `data` 对象。这一区域不属于可移植的 Ossie
行为。

### 可移植性（Portability）

本规范中定义的任何内容都不依赖扩展区域中的任何属性。
核心语义是自洽独立的。

1. 核心语义 MUST NOT 依赖扩展。核心规范、schema
   与合规性测试 MUST 在忽略扩展区域的情况下定义并校验可移植行为。一个合规的实现
   MUST NOT 需要读取
   `nonportable_extensions` 才能产生本规范所定义的行为。
2. 仅通过扩展定义的行为是非可移植的，且 MUST NOT 被当作可移植的 Ossie 行为来呈现。
3. 生产方 SHOULD（应当）在能够用核心构造表达目标语义时就使用核心构造，
   而不是把这些概念重复到扩展里。

核心 schema 从不引用 `data` 之下的结构。它不定义任何保留
键，也不定义任何公共子键。`data` 之下的键完全由厂商定义。厂商
schema 位于 core-spec 之外。schema 或校验器可以检查某个负载是否为
JSON。它无法判定该负载是否意味着作者所意图的含义。

消费方 MUST 保留它们无法理解的 `data`，且 MAY 忽略它。

### Schema

```yaml
nonportable_extensions:
  - vendor_name: string  # 标识厂商的自由格式字符串
    data: object         # 厂商定义的键；值必须是 JSON
```

| 字段 | 类型 | 必填 | 描述 |
|-------|------|----------|-------------|
| `vendor_name` | string | 是 | 拥有该扩展的厂商或组织的自由格式标识符 |
| `data` | object | 是 | 厂商特定的键/值数据。可以为空（`{}`） |

值可以是任意 JSON 值：字符串、数字、布尔、`null`、数组或嵌套
对象。`data` 内部的 `null` 会按原样保留，这与可选的核心字段不同——后者在其值为 `null` 时会被省略。

### JSON 可表示性（JSON representability）

`data` MUST 可以表示为 JSON。键是字符串。值是 JSON 值。

YAML 在与 JSON 互操作时存在一些坑，因此要防御性地加引号：对任何
YAML 会读成布尔、数字或日期的标量，都加上引号。此表并非
穷尽。

| 书写形式 | 加载器可能产生的结果 |
|---------|---------------------------|
| `yes`、`NO` | 一个布尔值，或所书写的字符串 |
| `true`、`false` | 在 YAML 1.1 与 YAML 1.2 中都是布尔值 |
| `010` | 整数 8，或整数 10 |
| `1e3` | 数字 1000，或字符串 `1e3` |
| `2024-01-01` | 一个日期，而非字符串 `2024-01-01` |

加引号与不加引号的示例见
[extensions/nonportable_extensions.md](../extensions/nonportable_extensions.md)。

### 厂商名称（Vendor Names）

`vendor_name` 字段是一个自由格式字符串，允许任何厂商或组织定义非可移植扩展，而无需变更核心规范。

关于知名工具所使用的 `vendor_name` 值的非规范性目录，参见
[extensions/vendors.md](../extensions/vendors.md)。

### 示例（Example）

```yaml
- vendor_name: DB_VENDOR
  data:
    some_setting: value
    nested:
      option: true
```

`data` 负载是一个结构化对象，Ossie 携带它但并不
解读它。关于厂商特定的扩展示例与已知厂商目录，
参见 [extensions/vendors.md](../extensions/vendors.md)。

---

## 名称解析（Name Resolution）

一个 Ossie 模型有三个层级的名称：

1. **来源列（Source columns）。** 由数据集 `source` 所命名的表、视图或查询的列。Ossie 文档不声明它们。当 `source`
   是一个度量关系时，其部分列是度量；只有数据集作用域指标可以在 `AGG` 内部引用它们（参见
   [Metric Scoping](#metric-scoping)，规则 7 至 9）。
2. **数据集字段（Dataset fields）。** 声明在某个数据集 `fields` 中的字段。每个字段
   都以该数据集的来源列来定义，就像一个视图的 `SELECT` 列表只能引用其 `FROM` 子句中的列一样。一个数据集的
   字段就是它的公开接口。
3. **指标（Metrics）。** 数据集作用域指标（`datasets[].metrics`）与模型作用域
   指标（模型根级 `metrics`），都以数据集字段来定义。
   数据集作用域指标也可以使用其自身数据集的来源列，写作 `source.column`，并用
   `AGG(source.measure)` 求值其来源度量。

除一个数据集自身的字段与数据集作用域指标之外，没有任何东西能穿透一个数据集直达其来源列。一个不声明任何字段的数据集，
向键、关系或模型作用域指标暴露不出任何东西。

| 名称出现之处 | 它所引用之物 |
|------------------------|-------------------|
| 字段 `expression` | 同一数据集 `source` 中一个非度量的列 |
| `datasets[].primary_key`、`datasets[].unique_keys` | 同一数据集的一个字段 |
| `relationships[].from_columns` | `from` 数据集的一个字段 |
| `relationships[].to_columns` | `to` 数据集的一个字段 |
| 数据集作用域指标 `expression`（`datasets[].metrics`） | 未限定：同一数据集的一个字段。`source.column`：其 `source` 中一个非度量的列。在 `AGG` 内部：其 `source` 的一个度量列，限定为 `source.measure` |
| 模型作用域指标 `expression`（模型根级 `metrics`） | 指定数据集的一个字段，限定为 `dataset.field`。在 `AGG` 内部：指定数据集的一个数据集作用域指标，限定为 `dataset.metric` |

例如，一个数据集可以把来源列 `o_totalprice` 暴露为字段
`total_amount`，并从 `total_cents` 衍生出 `total_usd`：

```yaml
datasets:
  - name: orders
    source: sales.public.orders   # 列：o_orderkey, o_custkey, o_totalprice, total_cents
    primary_key: [order_id]       # 字段名，而非 o_orderkey
    fields:
      - name: order_id
        expression:
          sql: o_orderkey      # 来源列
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
    from_columns: [customer_id]   # orders 的字段，而非 o_custkey
    to_columns: [id]              # customers 的字段（该数据集未展示）

metrics:
  - name: total_revenue
    expression:
      sql: SUM(orders.total_usd)   # 字段，而非来源列
```

在这个模型中，以下引用是无效的：

- `SUM(orders.o_totalprice)` 与 `from_columns: [o_custkey]`，因为
  `o_totalprice` 与 `o_custkey` 是来源列，而不是 `orders` 的字段。
- 在模型作用域指标中写 `SUM(total_usd)`，因为模型作用域指标表达式必须用数据集名称限定字段名，
  即使只有一个数据集拥有该名称的字段。
- 在声明于 `orders` 上的指标中写 `SUM(o_totalprice)`，因为数据集作用域指标中的未限定
  名称必须是一个已声明字段。要引用来源列，请写作
  `SUM(source.o_totalprice)`。

如果一个字段与一个来源列同名（例如定义为
`amount` 的字段 `amount`），那么在该数据集的字段表达式内部该名称指代来源列，而在其他所有地方指代字段。数据集作用域指标仍可
用 `source.amount` 引用该来源列。

那些针对来源表（而非针对某个暴露字段的层）生成 SQL 的消费方，必须把每个字段引用替换为该字段的表达式，并把每个 `source.column` 引用替换为 `column`。
例如，`SUM(orders.total_amount)` 会编译为在 `sales.public.orders` 之上的 `SUM(o_totalprice)`，而数据集作用域的 `AGG(source.total_revenue)`
会编译为在该数据集 `source` 之上的 `AGG(total_revenue)`。

本版本的规范不支持：

- 引用另一个字段（无论在同一数据集还是另一数据集）的字段表达式；
- 引用另一个指标的指标表达式，除非是模型作用域指标用 `AGG(dataset.metric)` 求值某个数据集作用域指标；
- 把另一个数据集作为其 `source` 的数据集。

未来版本可能会加入这些能力。

---

## 完整示例（Complete Example）

下面是一个完整的语义模型示例，展示所有组件如何协同工作：

```yaml
version: 0.3.0.dev0
name: ecommerce_analytics
description: 电商销售与客户分析
ai_context:
  instructions: "使用本模型分析销售趋势、客户行为与商品表现"

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    description: 客户订单
    fields:
      - name: order_id
        expression:
          sql: order_id
        description: 订单标识符

      - name: customer_id
        expression:
          sql: customer_id
        description: 客户标识符

      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
        description: 下单日期

      - name: amount
        expression:
          sql: amount
        description: 订单金额

    # 数据集作用域：完全在 orders 数据集内解析
    metrics:
      - name: total_amount
        expression:
          sql: SUM(amount)
        description: 订单总额
        datatype: Decimal

  - name: customers
    source: sales.public.customers
    primary_key: [id]
    description: 客户信息
    fields:
      - name: id
        expression:
          sql: id
        description: 客户标识符

      - name: email
        expression:
          sql: email
        description: 客户邮箱

    # 数据集作用域：完全在 customers 数据集内解析
    metrics:
      - name: customer_count
        expression:
          sql: COUNT(DISTINCT id)
        description: 客户总数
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
  # 模型作用域：通过关系跨越 orders 与 customers
  - name: revenue_per_customer
    expression:
      sql: SUM(orders.amount) / COUNT(DISTINCT customers.id)
    description: 每位客户的平均营收
    datatype: Decimal

nonportable_extensions:
  - vendor_name: SNOWFLAKE
    data:
      warehouse: ANALYTICS_WH
```

---

## AI 上下文结构（AI Context Structure）

`ai_context` 字段可以是一个简单字符串，也可以是一个带有特定键的结构化对象：

**简单字符串（Simple String）：**

```yaml
ai_context: "orders, purchases, sales"
```

**结构化对象（Structured Object）：**

```yaml
ai_context:
  instructions: "用于销售分析"
  synonyms:
    - "orders"
    - "purchases"
    - "sales"
  examples:
    - "Show total sales last month"
    - "What's the revenue by region?"
```

### 推荐的 AI 上下文字段（Recommended AI Context Fields）

| 字段 | 类型 | 描述 |
|-------|------|-------------|
| `instructions` | string | 关于 AI 如何使用此实体的指令 |
| `synonyms` | array | 替代名称与术语 |
| `examples` | array | 示例问题或使用场景 |

---

## 版本历史（Version History）

关于未发布开发版本中的重要合并变更，包括其理据与对消费方的迁移影响，参见
[significant specification change history](../docs/spec_changes.md)（重要规范变更历史）。

- **0.3.0.dev0**（未发布）：开发中的下一个次版本（minor release）。Schema 仍可变动；不要在生产环境中依赖此版本。
  - 取代 `0.2.0.dev0`：不存在 0.2.0 版本。声明 `version: 0.2.0.dev0` 的文档必须改为声明 `0.3.0.dev0`。
  - `source` 也可以是一个带有 `kind: table` 的对象，并含一个由各部分名称组成的 `identifier` 列表。字符串形式的 source 保持不变。消费方拒绝它们不支持的 `kind`。参见 [Source](#source)。
  - 破坏性：`custom_extensions` 更名为 `nonportable_extensions`。旧名称不再被接受。`data` 是一个对象，而非 JSON 编码的字符串。`data` 之下的日期、时间戳或非有限浮点数（non-finite float）都是 schema 错误。参见 [Non-portable Extensions](#non-portable-extensions)。
  - 破坏性：表达式的 `dialects` 键更名为 `nonportable_dialects`。旧名称不再被接受。只有键名变化；其条目以及关于 `sql` 的规则保持不变。参见 [Expression Object](#expression-object)。
  - 破坏性：`nonportable_dialects` 中的 `OSSIE_SQL_2026` 条目与其他任何条目一样是不透明的。顶层 `sql` 是唯一可移植的形式，且“它对此类条目具有权威性”的规则已被移除。若某文档原先的可移植形式是这样一条，请把其文本移入 `sql`。参见 [Expression Object](#expression-object)。
  - 破坏性：每个独立文档在根层级直接包含一个模型；`semantic_model` 数组被移除。
  - 破坏性：在 `OSSIE_SQL_2026` 中，`DATEDIFF(part, start_date, end_date)` 统计的是被跨越的 `part` 边界数量，例如 `DATEDIFF(month, DATE '2015-12-31', DATE '2016-01-01')` 为 `1`。早期版本未作规定，各引擎也各不相同；一个统计“完整单位经过数”的引擎必须求值一个等价的表达式。参见 [Date Difference](expression_language.md#date-difference)。
  - 破坏性：在 `OSSIE_SQL_2026` 中，`ROUND(x, d)` 采用“半数远离零”（half away from zero）来处理平局，且 `/` 是真除法（`5 / 2` 为 `2.5`）。早期版本对两者都未作规定，各引擎在两点上均各不相同；具有其他默认行为的引擎必须求值一个等价的表达式。参见 [Numeric Semantics](expression_language.md#numeric-semantics)。
  - 破坏性：在 `OSSIE_SQL_2026` 中，`EXTRACT` 与 `DATE_PART` 的 `DAYOFWEEK` 部分采用 ISO 8601 星期序号：星期一为 `1`，星期日为 `7`。早期版本未规定编号方式，各引擎也各不相同；采用其他编号的引擎必须求值一个等价的表达式。参见 [Alternative Extraction Syntax](expression_language.md#alternative-extraction-syntax-required)。
  - 破坏性：在 `OSSIE_SQL_2026` 中，`GREATEST` 与 `LEAST` 是 SQL:2023 可选特性 T054 的函数，因此当任一参数为 NULL 时它们返回 NULL。早期版本未规定 NULL 参数，各引擎也各不相同；会跳过 NULL 参数的引擎必须求值一个等价的表达式。参见 [Comparison Functions](expression_language.md#comparison-functions-required)。
  - 破坏性：指标表达式、`primary_key`、`unique_keys` 以及关系的 `from_columns`/`to_columns` 引用的是数据集**字段**，而非数据集 `source` 的**列**。模型作用域指标表达式必须使用限定的 `dataset.field` 引用；数据集作用域指标表达式使用未限定的字段名。早期版本未作此规定，且一些转换器把这些名称读作来源列；那些转换器现在必须把它们解析为字段。参见 [Name Resolution](#name-resolution)。
  - 数据集作用域指标表达式可以引用该数据集 `source` 的列，写作 `source.column`。参见 [Metric Scoping](#metric-scoping)。
  - 模型作用域指标表达式可以用 `AGG(dataset.metric)` 求值一个数据集作用域指标。参见 [Metric Scoping](#metric-scoping)。
  - 破坏性：一个键对每个字段只命名一次。`primary_key` 与每个 `unique_keys` 定义都不再可以重复某个字段，且由于字段名以大小写不敏感方式解析，`[email, EMAIL]` 会重复同一个字段。曾对某字段命名两次的文档，实际声明的列比其看起来的更少，如今会校验失败。一个重述了另一个的 `unique_keys` 定义仍然有效，会被作为警告报告。参见 [Datasets](#datasets)。
  - 当数据集的 `source` 是一个度量关系时，数据集作用域指标表达式可以用 `AGG(source.measure)` 求值该 `source` 的某个度量。字段表达式不得引用度量列。参见 [Metric Scoping](#metric-scoping)。
  - 关系可以声明 `cardinality`：`ManyToOne`（默认）、`OneToMany` 或 `OneToOne`。假定 `from` 是“多”一侧的消费方必须读取它。参见 [Cardinality](#cardinality)。
  - 字段与指标可以携带 `display_name` 以及一个 `extended_metadata` 对象：`group_labels` 与 `hidden`，加上指标上的 `desired_direction`，以及字段上的 `default_aggregation` 与 `default_time_granularity`。二者都不改变查询结果。参见 [Extended Metadata](#extended-metadata)。
- **0.1.1**（2025-12-11）：首次发布
  - 核心语义模型结构
  - 对数据集、关系、字段与指标的支持
  - 多方言指标表达式
  - 厂商可扩展性框架
  - 面向 agent（智能体）的上下文

---

## 许可（License）

详见 LICENSE 文件。
