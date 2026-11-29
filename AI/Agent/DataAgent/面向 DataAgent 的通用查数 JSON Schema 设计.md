# 面向 DataAgent 的通用查数 JSON Schema 设计

> 做 ChatBI / Data Agent 这一年，我最大的认知转变是：**准确率问题不是模型问题，而是输出空间的设计问题**。
>
> 这篇文章只聚焦一件事：**为 DataAgent 设计一份通用的查数 JSON Schema，作为 LLM 的约束性输出**。它不绑定任何具体引擎——LLM 只负责把自然语言收敛成这份结构化 JSON，后续由 DataAgent 的语义层 / 查询适配器把它翻译成 ClickHouse、Doris、Postgres 或任意后端的 SQL。Schema 的字段设计大量借鉴了 Cube.dev REST Query Format 里被生产验证过的成熟约定（`member/operator/values` 三元组、时间维度、operator 按成员类型受限等），但**它是一份后端无关的通用协议，Cube 只是参考实现之一**。

---

## 1. 为什么要给 DataAgent 设计一份"通用查数 JSON Schema"

主流 NL2SQL 让大模型"读 schema → 直接写 SQL"，在真实分析场景里往往翻车：

| 直写 SQL 的问题 | 表现 | 根因 |
|---|---|---|
| **幻觉字段** | 编造 `orders.amout`、不存在的表 | 真实 schema 太大/太脏，模型记不准 |
| **口径漂移** | 同一个 GMV，每次 `SUM` 的范围/过滤都不同 | 口径没有单一事实来源，散落在 SQL 里 |
| **越权失控** | 忘记带租户过滤、读到无权数据 | 权限靠模型"自觉"，而非系统强制 |
| **方言绑架** | 换个数仓，SQL 就得重写 | 模型直接产出引擎强相关的语法 |

解法不是"把 SQL 写得更小心"，而是**换掉 LLM 的产出目标**：让它产出的不是一段 SQL，而是一份**受约束的结构化查询 JSON**。口径、join、权限、方言全部下沉到 DataAgent 的语义层与查询适配器去确定性处理。这份 JSON 就是本文要设计的通用 Schema。

### 设计总纲

一条裸 SQL 里隐含的决策数不胜数：查哪张表、怎么 join、聚合函数、过滤写在 WHERE 还是 HAVING、日期区间怎么算、按什么排序、方言怎么写……让 LLM 一次性隐式做完所有决策，任何一处错了都是整条 SQL 错。

通用 Schema 要做的，是把这些决策**拆开、显式化，再把其中大部分从模型手里拿走**——join 和聚合口径固化进语义层，权限和方言交给适配器，日期算术交给日期解析库。最后真正留给模型的，只剩几个"必须理解自然语言才能回答"的决策点，每个都对应 Schema 的一个字段：

- 要哪个 **指标**（measures）？
- 按什么 **维度** 拆（dimensions）？
- 时间范围哪段、什么 **粒度**（timeDimensions）？
- 有什么 **筛选**（dimension_filters / measure_filters / segments）？
- 要 **前几名**、怎么排序（order + limit）？

于是本文的总纲只有一句话：

> **每个字段只做一件事，取值空间必须可枚举、可校验；凡是能下沉到语义层或适配器的决策，绝不留给模型；字段命名与结构对齐业界成熟约定（此处参考 Cube Query Format），仅在能显著增强对 LLM 的结构约束时才刻意偏离（如把过滤拆成 dimension_filters / measure_filters，见 3.3）。**

---

## 2. 通用 JSON Schema（完整）

下面这份 Schema 直接作为 function-calling 的 `parameters`。它是**业务无关**的：所有 `enum` 都是**运行时占位**，由 DataAgent 按当前用户权限从语义层元数据动态注入（详见 3.1）。接口层在"纯查询字段"之外做了两处面向 LLM 的调整：把过滤按聚合时机拆成 `dimension_filters`（WHERE）与 `measure_filters`（HAVING）（详见 3.3），并增加一个 `clarification_needed` 逃逸字段。

**先给一张"如何读这份 Schema"的地图**：它大量使用 Draft-07 的结构手段，把约束尽量前移到 Schema 层。读代码前先对照下表，遇到对应字段再翻到详解小节：

| 结构手段 | 出现位置 | 解决什么 | 详见 |
|---|---|---|---|
| 运行时占位 `enum` | measures / dimensions / segments / 各 `member` | 取值按用户权限从语义层动态注入，候选里根本没有非法成员 | 3.1 |
| `definitions` + 递归 `$ref` | `dimension_filter_node / leaf / group` | 用三个具名定义表达无限深度的过滤树 | 3.3 |
| `anyOf`（叶子 vs 逻辑组） | `dimension_filter_node` | 让"单个条件"与"and/or 分组"在结构上互斥 | 3.3 |
| `anyOf`（查询 vs 澄清） | Schema 顶层 | "要么给出查询、要么反问"的二选一 | 3.7 |
| `oneOf`（对象 vs 元组数组） | `order` | 兑现两种等价排序形态 | 3.6 |

```json
{
  "name": "query_metrics",
  "description": "查询业务指标。所有成员名必须来自 enum（运行时按权限注入），禁止编造。时间意图填 timeDimensions（dateRange 优先用相对短语，如 last quarter），不要塞进过滤字段。聚合前筛选（如地区=华东）填 dimension_filters；聚合后筛选（如销售额>100万）填 measure_filters。不填 order 时走默认排序，Top-N 通常只需填 limit。口径/时间/维度有歧义或指标不存在时，填 clarification_needed 反问，禁止猜测、禁止强行凑一个最像的指标。",
  "parameters": {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
      "measures": {
        "type": "array",
        "items": { "enum": ["<可查询指标名，运行时从语义层注入>"] },
        "minItems": 1,
        "description": "要查询的指标（业务概念，聚合口径已在语义层固化）。这是查询的锚点，除非触发 clarification_needed，否则必填。"
      },
      "dimensions": {
        "type": "array",
        "items": { "enum": ["<可查询维度名，运行时注入>"] },
        "description": "分组维度。留空即查全局总量。"
      },
      "segments": {
        "type": "array",
        "items": { "enum": ["<预定义命名过滤，运行时注入>"] },
        "description": "语义层预定义的命名过滤（受治理的快捷筛选）。当用户意图正好命中某个 segment 时优先用它，而不是手写等价过滤。"
      },
      "dimension_filters": {
        "type": "array",
        "items": { "$ref": "#/definitions/dimension_filter_node" },
        "description": "聚合前过滤（WHERE），如'华东区'。数组顶层元素之间是 AND；元素内部可用 or 分组表达'或'。日期范围请优先用 timeDimensions.dateRange；此处日期算子只用于需要嵌进 or 分支的局部日期约束。初期若只要扁平数组，把 items 直接指向 #/definitions/dimension_filter_leaf（不引用 group 定义）即可从结构上关闭嵌套。"
      },
      "measure_filters": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "member": { "enum": ["<指标名，运行时注入；不含维度>"] },
            "operator": {
              "enum": ["equals", "notEquals", "gt", "gte", "lt", "lte", "set", "notSet"]
            },
            "values": {
              "type": "array",
              "items": { "type": "string" },
              "description": "统一传字符串，须为规范十进制（如 \"1000000\"，禁止 \"100万\"/\"+42\"/\"1,5\"/\"NaN\"）。set/notSet 不需要 values。"
            }
          },
          "required": ["member", "operator"],
          "additionalProperties": false,
          "description": "聚合后过滤三元组，编译为 HAVING。member 只能是指标。保持扁平，不支持 and/or 嵌套。"
        },
        "description": "聚合后过滤（HAVING），如'销售额超过 100 万'。"
      },
      "timeDimensions": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "dimension": { "enum": ["<时间维度名，运行时注入>"] },
            "dateRange": {
              "description": "相对短语（last quarter / last 6 months / from 7 days ago to now）或 [\"YYYY-MM-DD\",\"YYYY-MM-DD\"]。由日期解析库按查询时区解析为绝对区间。",
              "oneOf": [
                { "type": "string" },
                { "type": "array", "items": { "type": "string" }, "minItems": 2, "maxItems": 2 }
              ]
            },
            "granularity": {
              "enum": ["hour", "day", "week", "month", "quarter", "year"],
              "description": "趋势类问题才填（返回时间序列）；只查区间总量则不填（只过滤不分组）。该 enum 也应按后端/语义层能力运行时注入（如需 minute 或自定义粒度）。"
            },
            "compareDateRange": {
              "type": "array",
              "items": {
                "description": "每个元素是相对短语或 [start,end]。",
                "oneOf": [
                  { "type": "string" },
                  { "type": "array", "items": { "type": "string" } }
                ]
              },
              "minItems": 2,
              "description": "同比/环比多区间对比，如 [\"this week\",\"last week\"]。"
            }
          },
          "required": ["dimension"],
          "additionalProperties": false
        },
        "description": "时间维度（数组，可多个）。承载时间范围 + 粒度。"
      },
      "order": {
        "description": "排序。两种等价形态任选其一：① 对象 {成员名: asc|desc}（单字段、或不在意多字段次序时最简洁）；② 元组数组 [[成员名, asc|desc], ...]（多字段且需稳定次序时用它——JSON 对象键序不可靠）。不填时走默认排序（首个带 granularity 的时间维升序 → 首个 measure 降序 → 首个 dimension 升序）；传空对象或空数组表示不排序。",
        "oneOf": [
          {
            "type": "object",
            "additionalProperties": { "enum": ["asc", "desc"] }
          },
          {
            "type": "array",
            "items": {
              "type": "array",
              "items": [
                { "enum": ["<成员名，运行时注入>"] },
                { "enum": ["asc", "desc"] }
              ],
              "additionalItems": false,
              "minItems": 2,
              "maxItems": 2
            }
          }
        ]
      },
      "limit": {
        "type": "integer",
        "minimum": 1,
        "maximum": 1000,
        "default": 100,
        "description": "返回行数上限（Top-N）。服务端会再强制夹逼一次。"
      },
      "clarification_needed": {
        "type": "string",
        "description": "无法确定口径/时间/维度，或所需指标不存在时，输出向用户澄清的问题。此时不要填 measures。该字段仅存在于接口层，翻译为后端查询前必须剥离。"
      }
    },
    "definitions": {
      "dimension_filter_leaf": {
        "type": "object",
        "properties": {
          "member": { "enum": ["<维度名，运行时注入；不含指标>"] },
          "operator": {
            "enum": [
              "equals", "notEquals",
              "contains", "notContains",
              "startsWith", "notStartsWith",
              "endsWith", "notEndsWith",
              "gt", "gte", "lt", "lte",
              "set", "notSet",
              "inDateRange", "notInDateRange",
              "beforeDate", "beforeOrOnDate",
              "afterDate", "afterOrOnDate"
            ]
          },
          "values": {
            "type": "array",
            "items": { "type": "string" },
            "description": "统一传字符串。number 维度须为规范十进制；布尔维度用受控值（如 \"true\"/\"false\"）；日期用 YYYY-MM-DD 或相对短语。set/notSet 不需要 values。"
          }
        },
        "required": ["member", "operator"],
        "additionalProperties": false,
        "description": "叶子过滤：聚合前过滤三元组，编译为 WHERE。member 只能是维度。"
      },
      "dimension_filter_group": {
        "type": "object",
        "properties": {
          "and": { "type": "array", "items": { "$ref": "#/definitions/dimension_filter_node" } },
          "or": { "type": "array", "items": { "$ref": "#/definitions/dimension_filter_node" } }
        },
        "minProperties": 1,
        "additionalProperties": false,
        "description": "逻辑分组：仅含 and / or，元素递归引用过滤节点。初期不注入本定义即可从结构上关闭嵌套。"
      },
      "dimension_filter_node": {
        "description": "过滤节点：要么是叶子三元组，要么是 and/or 逻辑分组。",
        "anyOf": [
          { "$ref": "#/definitions/dimension_filter_leaf" },
          { "$ref": "#/definitions/dimension_filter_group" }
        ]
      }
    },
    "anyOf": [
      { "required": ["measures"] },
      { "required": ["clarification_needed"] }
    ],
    "additionalProperties": false
  }
}
```

一份填好的实例（用户问："上季度华东区销售额超过 100 万的品类，按月看趋势，取前 5"；enum 已注入具体成员）：

```json
{
  "measures": ["orders.total_revenue"],
  "dimensions": ["products.category"],
  "timeDimensions": [
    { "dimension": "orders.created_at", "dateRange": "last quarter", "granularity": "month" }
  ],
  "dimension_filters": [
    { "member": "users.region", "operator": "equals", "values": ["华东"] }
  ],
  "measure_filters": [
    { "member": "orders.total_revenue", "operator": "gt", "values": ["1000000"] }
  ],
  "limit": 5
}
```

这份 JSON 与任何具体引擎无关：DataAgent 的查询适配器读它，`dimensions` 进 `GROUP BY`、`dimension_filters` 合并进 `WHERE`、`measure_filters` 合并进 `HAVING`、`timeDimensions` 展开为时间截断 + 范围过滤，再按目标方言生成 SQL（若后端是 Cube 这类单一 `filters` 协议，适配器把两个过滤数组合并回一个 `filters` 即可）。下面逐字段讲设计意图。

---

## 3. 逐字段设计意图

### 3.1 measures —— "查什么"

`measures` 承载指标意图，是查询的锚点，也是唯一必填字段（除非触发澄清）：
```json
"measures": ["orders.total_revenue", "orders.count"]
```

**为什么是 enum 数组而不是自由字符串**：取值只能来自运行时注入的可查询成员名单——按当前用户权限从语义层元数据过滤后灌进 `enum`。这一步直接消灭了 Text2SQL 最大的失败源：**模型填不出一个不存在或无权的指标，因为候选里根本没有**。枚举是运行时注入的，不是写死的：权限变了、加了新指标，取值空间自动跟着变，不用改一行 prompt。

**为什么指向"指标"而不是列名**：`orders.total_revenue` 在语义层里是一个完整定义——`sum(amount)` 且只统计已完成订单。"营收含不含退款"这种口径决策在建模时就做完了，模型选这个名字就等于继承了整套口径。**选的是业务概念，不是物理字段**，这是财务和销售看到同一个数字的根本保证。

**为什么是数组**：一句"看下销售额和订单量"天然多指标，一次取回，不用拆两轮。

**不同场景怎么填**

| 用户问法 | `measures` 填法 | 说明 |
|---|---|---|
| "上月总营收多少" | `["orders.total_revenue"]` | 单指标 |
| "看下销售额和订单量" | `["orders.total_revenue", "orders.count"]` | 多指标一次取回，不拆两轮 |
| "客单价是多少" | `["orders.avg_order_value"]` | 比率/派生指标由语义层预定义，**不让模型自己 `sum/count`**（否则口径又漂了） |
| "本季度 GMV" | `["orders.gmv"]` | GMV 与 total_revenue 口径不同，选对指标名＝选对口径 |

### 3.2 dimensions —— "按什么拆"

`dimensions` 维度承载分组意图（"按品类"、"各区域"、"分渠道"）：
```json
"dimensions": ["products.category"]
```

**为什么与 measures 分开**：因为"要看的数"和"拆数的角度"是两种不同的语言意图，分开后模型不会把"华东"误填成指标、把"销售额"误填成分组。**字段的边界应该对齐意图的边界。**

**为什么不给 join 字段**：`products.category` 和 `orders.total_revenue` 可能跨两张表，怎么 join？答案是模型不需要知道——join path 固化在语义层模型里。我们让模型只面向"可组合成员白名单"填字段：**能出现在同一个候选 enum 里的成员，就是能组合的成员**。join 决策被结构性地移出了模型的输出空间。

**留空即总量**："上月总营收"和"上月各品类营收"的区别只是这个字段空不空，意图差异被压缩成最小的结构差异。

**不同场景怎么填**

| 用户问法 | `dimensions` 填法 | 说明 |
|---|---|---|
| "上月总营收" | `[]`（留空） | 不拆，查全局总量 |
| "各品类营收" | `["products.category"]` | 单维分组 |
| "各区域各品类的营收" | `["users.region", "products.category"]` | 多维交叉，等价 `GROUP BY region, category` |
| "各供应商所在城市的下单量" | `["suppliers.city"]` | 维度跨表也无妨——join path 固化在语义层，模型只选名字 |

### 3.3 dimension_filters / measure_filters —— 拆分与结构设计

过滤是 LLM 最容易填错的地方。业界成熟协议（如 Cube）通常用 **单个 `filters` 数组**，靠成员类型在编译期自动分流到 WHERE / HAVING。本 Schema 却 **刻意拆成两个字段** ——这是全文最需要解释的一处设计取舍，也是它相对 Cube 官方协议刻意分道的地方。先看语义本质。用户嘴里都叫"过滤"，其实是执行时机完全不同的两件事：

> "华东区的销售额" —— 先筛原始行再聚合（SQL 的 **WHERE**）；
> "销售额超过 100 万的品类" —— 先聚合再筛结果（SQL 的 **HAVING**）。

```json
"dimension_filters": [
  { "member": "users.region", "operator": "equals", "values": ["华东"] }
],
"measure_filters": [
  { "member": "orders.total_revenue", "operator": "gt", "values": ["1000000"] }
]
```

**（1）为什么拆：把语义决策前移到字段选择**

单数组方案里，模型要靠"选对 member"来 **隐式** 表达 WHERE/HAVING 意图；拆分后，模型必须 **显式** 决定"这条塞哪个数组"，意图边界对齐了字段边界，混淆概率大幅下降。这就是"字段的边界应该对齐意图的边界"在过滤上的落地。

**（2）拆分最实在的收益：两个字段各自的 enum 可以独立收窄**

- `dimension_filters.member` 只枚举维度，`operator` 只给维度合法算子（contains/startsWith/inDateRange…）；
- `measure_filters.member` 只枚举指标，`operator` 只给指标合法算子（equals/gt/gte/lt/lte/set/notSet）。

于是"对指标发 `contains`""对字符串发 `gt`"这类错误，**在 Draft-07 结构层就被拦掉**，不必等到代码语义校验器。模型每个字段看到的候选更短、更相关，填错概率更低。operator 与成员类型的完整映射如下：

| operator | 适用字段与类型 | 语义 |
|---|---|---|
| `equals` / `notEquals` | 两侧皆可（string/number/time 维度、指标） | 精确匹配，支持多值（多值即 IN）；判空请用 set/notSet 而非 `equals null` |
| `contains` / `notContains` | 仅 dimension_filters（string） | 大小写不敏感的 `LIKE %v%` |
| `startsWith` / `notStartsWith` | 仅 dimension_filters（string） | 前缀匹配 |
| `endsWith` / `notEndsWith` | 仅 dimension_filters（string） | 后缀匹配 |
| `gt` / `gte` / `lt` / `lte` | 两侧皆可（number 维度、指标） | 数值比较，值须为规范十进制 |
| `set` / `notSet` | 两侧皆可 | 非空 / 判空，**不需要 values** |
| `inDateRange` / `notInDateRange` | 仅 dimension_filters（time） | 时间区间；支持相对短语 |
| `beforeDate` / `beforeOrOnDate` / `afterDate` / `afterOrOnDate` | 仅 dimension_filters（time） | 单边时间比较 |

**空值判断专用 `set`/`notSet`**——不要让模型写 `equals null`，那在多数引擎里恒为 false。另外，operator 与 values 的**基数对应**（`gt`/`lt` 只应 1 个值、`equals` 可多值即 IN、`set`/`notSet` 不带值）Draft-07 表达不了，需交给校验器兜底。

**（3）拆分让"SQL 不可能的情况"变成结构上不可写**

单数组协议有一条尴尬约束：同一个 `and`/`or` 逻辑组里不能混放维度过滤和指标过滤（SQL 无法把 WHERE 和 HAVING 塞进同一布尔表达式），而这条 Draft-07 表达不了，只能靠代码校验器兜底。拆分后，两个数组天然进不了同一个逻辑组——**这条约束从"运行时校验"前移成了"结构上不可表达"**，正是"能用结构表达的约束，就不要用 prompt 文字叮嘱"。

**（4）拆分不损失常用表达力**

有人担心拆开会没法表达复杂条件。其实真正 SQL 无法表达的只有 `(维度条件 OR 指标条件)`，而单数组协议同样禁止它。拆分后：`dimension_filters` 顶层元素之间是 AND（全部进 WHERE）、`measure_filters` 顶层元素之间是 AND（全部进 HAVING）、两组之间再 AND，覆盖了绝大多数真实查询（如"华东或华南 且 营收>100万"）。维度内部的"或"用一个 `or` 分组节点表达——该节点只有 `or`、不含 member/operator，靠 `anyOf` 与叶子三元组区分：

```json
"dimension_filters": [
  {
    "or": [
      { "member": "users.region", "operator": "equals", "values": ["华东"] },
      { "member": "users.region", "operator": "equals", "values": ["华南"] }
    ]
  }
]
```

**（5）为什么 `measure_filters` 不支持嵌套，而 `dimension_filters` 支持**

这不是厚此薄彼，而是 SQL 语义、使用频率、出错面三者共同决定的：

- **WHERE 天生支持任意布尔嵌套，HAVING 极少需要。** 维度过滤能组合出 `(region='华东' OR region='华南') AND category LIKE '%电子%'`；而 HAVING 是对聚合结果筛选，业务里几乎全是"某指标 > / < 某值"。
- **顶层数组元素之间本来就是 AND。** `measure_filters` 用扁平数组即可覆盖"营收>100万 且 订单量>10"这类多指标 AND（编译成 `HAVING revenue>1000000 AND count>10`），不需要 `or` 分组。
- **本质限制：WHERE 和 HAVING 不能混进同一个布尔表达式。** 所以 `measure_filters` 即便开放 `or`，也只能是"指标 OR 指标"——为几乎不存在的伪需求，引入模型最易填错的嵌套结构，不划算。

于是 `measure_filters` 的 `items` 直接内联成一个扁平叶子（`required:[member,operator]`、无 `and`/`or`），`dimension_filters` 才需要下面这套可递归的定义。

**（6）`definitions` 三件套：leaf / group / node 如何表达递归过滤树**

`dimension_filters.items` 没有内联，而是 `$ref` 到 `definitions` 里的三个定义。要解决的是一件事：**数组里一个元素可能是两种互斥形态之一，且能无限深度嵌套**。

**① 两种形态互斥 → 拆两个定义 + `anyOf`。** 元素要么是**叶子** `dimension_filter_leaf`（`{member, operator, values}`），要么是**逻辑组** `dimension_filter_group`（`{and|or}`）。二者字段完全不同：若合成一个定义再 `required:[member,operator]`，纯 `{or:[...]}` 分组会因缺 member 被判非法；若去掉 `required`，又会放进 `{}`、残缺叶子。拆成两个定义、各自 `additionalProperties:false`（叶子不许 and/or、组不许 member），二者**严格互斥**，再用 `dimension_filter_node` 的 `anyOf` 让元素"要么叶子、要么组"，恰好命中其一。

**② 递归 → `node` 是自引用锚点。** 组的 `and`/`or` 里每个元素又可以是叶子或组，形成闭环：

```
dimension_filters.items
   └─$ref→ dimension_filter_node
              └─anyOf→ [ dimension_filter_leaf ,  dimension_filter_group ]
                                                    └─ and/or.items ─$ref→ dimension_filter_node（回到起点）
```

JSON Schema 的递归只能靠 `$ref` 指向具名定义；不抽出 `node`，就得在 group 里无限展开 `anyOf[leaf,group]`，根本写不完。三者职责：**leaf = 一个条件长什么样；group = 一组条件的逻辑组合；node = "数组里一个元素"的抽象（叶子或组），既是入口又是递归锚点**。这本质就是一棵过滤表达式的 **AST**——节点要么是操作数（leaf），要么是带子表达式的运算符（group）。

**③ 附带收益：嵌套成了"结构级开关"。** 想初期禁用嵌套，只需把 `dimension_filters.items` 从 `$ref: dimension_filter_node` 改成 `$ref: dimension_filter_leaf`，模型在 Schema 里就**根本看不到 `and`/`or`**——比在 description 里写"别嵌套"可靠得多，因为 `additionalProperties:false` 拦不住已被定义的 `and`/`or`。

一个三层嵌套实例，看 `node` 如何被递归解析：

```json
"dimension_filters": [
  { "or": [
    { "member": "users.region", "operator": "equals", "values": ["华东"] },
    { "and": [
      { "member": "users.region", "operator": "equals", "values": ["华南"] },
      { "member": "products.category", "operator": "contains", "values": ["电子"] }
    ] }
  ] }
]
```

顶层是 group（`or`）→ 第 1 个元素是 leaf、第 2 个又是 group（`and`）→ 里面两个 leaf，编译为：

```sql
WHERE ( region = '华东' OR ( region = '华南' AND category LIKE '%电子%' ) )
```

**（7）values 统一字符串数组 + 数值规范十进制**

所有值统一传字符串（数值、布尔也转字符串），日期用 `YYYY-MM-DD`。number 成员的值必须是 **规范十进制**：

| 接受 | 拒绝 |
|---|---|
| `"42"`、`"-42"`、`"0"` | `"+42"`、`"042"`、`" 42"`、`""` |
| `"1.5"`、`"-0.5"` | `".5"`、`"5."`、`"1,5"` |
| `"1e3"`、`"1.5E-10"` | `"0x1F"`、`"1_000"`、`"NaN"`、`"Infinity"`、`"true"` |

把这条写进 description，能让模型直接产出 `"1000000"` 而不是 `"100万"`；再在校验器里做一遍格式检查，等于免费送一层质检。多值数组天然表达"华东或华南"（`equals` 多值即 IN）。

**不同场景怎么填**（除注明外都进 `dimension_filters`）

- "品类名包含'电子'" → `{ "member": "products.category", "operator": "contains", "values": ["电子"] }`
- "华东或华南" → `{ "member": "users.region", "operator": "equals", "values": ["华东", "华南"] }`（多值即 IN，比 `or` 分组更省）
- "没填收货地址的订单" → `{ "member": "orders.shipping_address", "operator": "notSet" }`（判空用 `notSet`，绝不写 `equals null`）
- "2024 年之前首单的老客" → `{ "member": "users.first_order_at", "operator": "beforeDate", "values": ["2024-01-01"] }`
- "订单量少于 10 的冷门品类" → 进 `measure_filters`：`{ "member": "orders.count", "operator": "lt", "values": ["10"] }`（聚合后过滤，走 HAVING）

### 3.4 timeDimensions —— "哪段时间、什么粒度"

注意它是 **数组**（允许同时约束多个时间维度）：
```json
{ "dimension": "orders.created_at", "dateRange": "last quarter", "granularity": "month" }
```

**为什么时间要独立成字段，而不是混进 dimension_filters**：三个理由——
- 时间是查数问题里出现频率最高的意图，几乎每问必有，值得一等公民待遇；
- 时间有"范围 + 粒度"二维结构，普通三元组过滤器表达不了；
- 把日期范围集中到时间维度，适配器才能统一做时区解析、时间截断，以及（在有预聚合的后端）命中物化视图。写进 `dimension_filters` 的日期算子只应用于"需要嵌进某个 or 分支的局部日期约束"。

**为什么 dateRange 允许相对短语**：`"last quarter"`、`"last 6 months"`、`"from 7 days ago to now"` 由日期解析库（如 Chrono）按查询时区解析成绝对区间。设计目的只有一个：**把日期算术从概率模型手里拿走**。让 LLM 自己算"上季度是几月几号到几月几号"，跨财年、闰月、"最近 7 天含不含今天"这些边界错误率很高；让它只输出短语、计算交给确定性代码，这一类错误直接归零。这是全部字段设计里性价比最高的一处。

**为什么 granularity 是可选枚举**：它精确区分了两种极易混淆的意图——"按月看趋势"（`granularity=month`，返回时间序列）和"看这三个月的总量"（不填 granularity，只过滤不分组）。枚举给到 second/minute/hour/day/week/month/quarter/year；用 enum 而非自由字符串，才能杜绝模型发明 `"biweekly"` 这种引擎不认的值。

此外 `time_dimension` 为什么内置 **compareDateRange —— 同比环比**：
```json
"compareDateRange": ["this week", "last week"]
```

同比环比是高频意图。若协议不支持，就得拆两次查询在应用层对齐拼接——多一轮 LLM 调用、多一处出错点。一个字段原生表达多区间对比，把它交给适配器展开即可。

**不同场景怎么填**（下面是 `timeDimensions` 数组里的一个元素）

- "上季度总营收"（只过滤、不分组）→ `{ "dimension": "orders.created_at", "dateRange": "last quarter" }`（不填 `granularity`）
- "最近 6 个月每月营收"（趋势）→ `{ "dimension": "orders.created_at", "dateRange": "last 6 months", "granularity": "month" }`
- "今天每小时订单量"（当日分时）→ `{ "dimension": "orders.created_at", "dateRange": "today", "granularity": "hour" }`
- "2024 年第一季度营收"（绝对区间）→ `{ "dimension": "orders.created_at", "dateRange": ["2024-01-01", "2024-03-31"] }`
- "本周 vs 上周"（环比）→ `{ "dimension": "orders.created_at", "compareDateRange": ["this week", "last week"], "granularity": "day" }`

### 3.5 segments —— 受治理的"快捷过滤"

`segments` 是语义层里 **预定义的命名过滤**，比如"已完成订单""本月活跃用户"：

```json
"segments": ["orders.completed"]
```

**为什么值得暴露给 LLM**：很多业务过滤口径复杂、容易写错。把它们固化成 segment，再作为 enum 暴露给模型，模型只要"选名字"，就等于复用了建模时定义好的、经过治理的过滤逻辑——**比让模型手写等价的 `dimension_filters` 更安全，进一步压缩过滤幻觉**。description 里明确告诉模型："命中某个 segment 时优先用 segment，别手写等价过滤"。当 `segments` 与 `dimension_filters` 同时出现时，语义按 **AND** 合并（segment 相当于一条受治理的预置过滤）。

**不同场景怎么填**

- "已完成订单的营收" → `"segments": ["orders.completed"]`（命中预定义 segment，别再手写 `status equals completed`）
- "本月活跃用户的付费转化" → `"segments": ["users.active_this_month"]`
- "已完成订单里、华东区的营收"（segment + 普通过滤，AND 合并）→ `"segments": ["orders.completed"]` 搭配 `"dimension_filters": [{ "member": "users.region", "operator": "equals", "values": ["华东"] }]`

### 3.6 order + limit —— "前几名"的组合表达

`order + limit` 承载 Top-N 意图（"卖得最好的 10 个品类"）：
```json
"order": { "orders.total_revenue": "desc" },
"limit": 10
```

**order 的格式**：一个对象，键是成员名、值是 `asc`/`desc`（也支持元组数组 `[["member","desc"]]` 以固定多字段排序次序）。**不要设计成 `{member, direction}` 这种自造结构**——它不是通用约定，还得再翻译一层。

**善用默认排序省冗余**：不填 `order` 时的默认规则建议定为——首个带 granularity 的时间维升序 → 首个 measure 降序 → 首个 dimension 升序。这样"Top 10 品类"（无时间粒度）只需填 `limit: 10`，默认就会按首个 measure 降序。把默认规则写进 description，模型就不会画蛇添足地乱填排序。**把适配器默认行为告知模型，能省掉一类冗余错误。**

**limit 是资源安全阀**：Schema 里 `maximum`、`default` 先限一道，服务端再强制夹逼一次。模型填不填、填多大，都不会造成失控查询。

**不同场景怎么填**

| 用户问法 | `order` / `limit` | 说明 |
|---|---|---|
| "Top 10 品类"（按营收） | `"limit": 10`（不填 order） | 默认排序自动按首个 measure 降序 |
| "营收最低的 5 个区域" | `"order": {"orders.total_revenue": "asc"}`、`"limit": 5` | 显式升序取尾部 |
| "先按区域、再按营收排" | `"order": [["users.region","asc"],["orders.total_revenue","desc"]]` | 多字段且要稳定次序 → 用元组数组 |
| "列出所有品类"（不排序） | `"order": {}` | 空对象表示不排序 |

### 3.7 clarification_needed —— 逃逸字段，比任何查询字段都重要

这是 **唯一一个不属于查询协议本身的接口层字段**，给模型一个"不填查询"的合法出口：
```json
"clarification_needed": "你说的'活跃用户'是指登录过还是下过单？这两个口径我们都有定义。"
```

这是最容易被忽略、但失败代价最高的设计。如果不给出口，模型面对语义层没有的指标、或有歧义的口径时，会找一个"看起来最像"的指标凑数，然后给出一个 **错误但自信的数字**。查数系统里，"强行填满"比"填不出来"危险得多——前者摧毁信任，后者只是多一轮对话。

**结构上让"二选一"成立**：顶层用 `anyOf: [{required:["measures"]}, {required:["clarification_needed"]}]` 表达"要么给出查询、要么反问"。因此 **绝不能把 `measures` 放进顶层 `required`**——否则模型一旦想反问，就会因缺 `measures` 被判非法，这个逃逸出口形同虚设。

**关键工程细节**：`clarification_needed` 只存在于 LLM 接口层，适配器在翻译成后端查询前**必须剥离它**。

**不同场景怎么触发**（此时不填 `measures`）

| 触发场景 | `clarification_needed` 输出示例 |
|---|---|
| 口径歧义 | "你说的'活跃用户'是指登录过还是下过单？这两个口径我们都有定义。" |
| 指标不存在 | "语义层里没有'用户幸福感指数'，你想看的是 NPS 还是活跃度？" |
| 时间含糊 | "'最近的销售额'具体指最近 7 天、30 天，还是本季度？" |
| 维度歧义 | "'各地区营收'里的地区，是按收货地址还是用户注册地？" |

---

## 4. 刻意不开放的字段

同样重要的是**哪些字段不进 Schema**：

| 不给模型的字段 | 由谁负责 | 设计目的 |
|---|---|---|
| `timezone` | 服务端按用户上下文注入 | 时间解释基准不能由模型猜（否则"上季度"边界整体偏移） |
| 行级权限 / 用户身份 | 语义层编译期按 security context 附加 | 越权在结构上不可表达 |
| `sql` / `join` / 聚合函数 | 语义层模型定义 | 口径与关联的正确性不依赖模型 |
| 引擎方言 / 物理表名 | 查询适配器负责 | 后端可替换，模型产出保持中立 |
| 分组内 Top-N（如"每品类销量前 3 的商品"） | 语义层预定义 / 初期不开放 | 需要 window/partition 语义，`limit` 只是全局行数；硬开放会引入模型难以驾驭的复杂结构 |
| `offset` / `total` / `ungrouped` 等高级项 | 初期不开放 | 每多一个字段就多一块出错面，链路稳了再逐步放开 |

权限设计的第一原则在这里体现得最清楚：**不是校验模型有没有越权，而是让越权根本没有表达通道。**

---

## 5. 踩坑复盘

把设计和联调里踩过的坑集中放在这里。

**坑 1：把 `order` 设计成 `{member, direction}`。** 通用约定是 **对象**（键为成员名、值为 `asc`/`desc`）或 **元组数组** `[["member","desc"]]`。自造 `{member,direction}` 结构既不通用、还得再翻译一层，违背"字段对齐成熟约定"的初衷。

**坑 2：把 `timeDimensions` 设计成单数对象。** 应为 **数组**，允许同时约束多个时间维度；用单数会限制表达力，也需要额外转换。

**坑 3：在强绑定后端的协议里盲目拆过滤字段。** 拆分 `dimension_filters`/`measure_filters` 的前提是——你本来就有一个后端无关的翻译适配器（本文场景）。单 `filters` 靠成员类型自动分流 WHERE/HAVING 即可，硬拆反而引入映射失真、丢掉"产出即查询"的可复现性。**拆或不拆，取决于有没有那层适配器**——本文有，所以拆。

**坑 4：让模型用 `equals null` 判空。** 在多数引擎里 `= NULL` 恒为 false。判空必须用专用的 `set`/`notSet`，且不传 `values`。这条要在 description 里显式写死，并在 operator 枚举里提供 `set`/`notSet`。

**坑 5：operator 不按成员类型受限。** 如果 string 维度也能发 `gt`、time 维度也能发 `contains`，模型迟早会填出引擎无法翻译的组合。拆分过滤字段后，`dimension_filters` 与 `measure_filters` 各自的 `operator` enum 已按类型收窄，大部分非法组合在结构层就被拦；剩余跨字段规则再交给校验器兜底。

**坑 6：数值格式不约束。** `"100万"`、`"+42"`、`"1,5"`、`"NaN"` 这类值会一路漏到后端才炸，甚至被某些引擎静默宽松转换。Schema 里要求规范十进制，校验器再兜一遍——别把"没报错"当"被接受了"。

**坑 7：日期范围塞进 `dimension_filters`。** 全局日期约束应走 `timeDimensions.dateRange`，适配器才能统一做时区解析、时间截断和物化命中；`dimension_filters` 里的日期算子只用于需要嵌进 `or` 分支的局部约束。混用会让"上季度"这类高频意图既难优化又易错。

**坑 8：`clarification_needed` 忘了剥离。** 它是接口层私有字段，后端查询协议不认识。翻译前必须剥掉，否则会因未知字段报错。

**坑 9：`timezone` 让模型猜。** 时间解释基准必须由服务端按用户上下文注入。开放给模型，"上季度""最近 7 天"的边界会整体偏移，且极难排查。

**坑 10：用 description 叮嘱"别嵌套"，而不是从结构上关掉。** 逻辑分组是模型填错率最高的结构。要初期禁用，正确做法是把 `dimension_filters.items` 指向 `dimension_filter_leaf`（不引用 group 定义），让模型在 Schema 里根本看不到 `and`/`or`——只在文字里写"初期别嵌套"没用，因为 `additionalProperties:false` 拦不住已经定义好的 `and`/`or`。`measure_filters` 则始终扁平。等基础链路稳定、有了充分校验和定向修复能力，再把 group 定义接回去、放开维度侧嵌套。

**坑 11：把 `measures` 放进顶层 `required`，顺手废掉了澄清出口。** 一旦 `measures` 是顶层必填，模型想走 `clarification_needed` 反问时就会因缺 `measures` 被 Schema 判非法——最重要的逃逸字段反而用不了。正确做法是顶层用 `anyOf:[{required:["measures"]},{required:["clarification_needed"]}]` 表达"要么查、要么问"的二选一。同理，叶子过滤器与 `and`/`or` 逻辑组也必须用 `anyOf` 区分，不能给整个 item 强加 `required:["member","operator"]`（否则纯 `{or:[...]}` 分组永远非法）。

---

*本文的字段设计参考了 Cube.dev REST (JSON) API Query Format 的成熟约定，但 Schema 本身面向 DataAgent 通用场景、后端无关。具体协议细节以你所用引擎/语义层的当前版本为准。*
