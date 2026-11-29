# 别再让大模型写 SQL 了：谈谈 Cube 语义层之上的 AI 查数槽位 Schema 设计

> 做 ChatBI / Data Agent 这一年，我最大的认知转变是：**准确率问题不是模型问题，而是输出空间的设计问题**。这篇文章聚焦两件事：每个槽位**为什么这样设计**（设计目的），以及填好的槽位**如何被使用**（从自然语言到数据的完整生命周期）。协议基础是 Cube.dev 语义层的查询 JSON；

---

## 1. 先想清楚：槽位到底是什么

很多人把"槽位"理解为"把用户的话拆成几个字段"。这个理解太浅了。在我的设计里，槽位的本质是：

> **把一次数据分析查询中所有需要"做决策"的点显式列出来，每个决策点给一个受约束的取值空间，让 LLM 只做选择题，不做创作题。**

一条 SQL 里隐含的决策有多少个？查哪张表、怎么 join、聚合函数是什么、过滤条件写在 WHERE 还是 HAVING、日期区间怎么算、按什么排序、方言怎么写……让 LLM 生成 SQL，等于让它一次性隐式做完所有决策，任何一个错了都是整条 SQL 错。

槽位化则是把这些决策拆开、显式化，然后做一件关键的事：**把其中大部分决策从模型手里拿走**——join 和聚合方式固化进语义层模型，权限和方言交给引擎，日期算术交给日期解析库。最后真正留给模型的，只剩少数几个"必须由理解自然语言才能回答"的决策点：
- 用户要哪个 **指标**？
- 按什么 **维度** 拆？
- 时间范围是哪段、什么 **粒度**？
- 有什么 **筛选条件**？
- 要 **前几名**、怎么排序？

这几个决策点，就是槽位。所以槽位设计的总纲只有一句话：

**凡是能下沉到语义层或引擎的决策，就不要留在槽位里让模型做；留下来的每个槽位，取值空间必须可枚举、可校验。**

带着这个总纲，逐个看槽位。

---

## 2. 逐槽位设计：每个槽位为什么存在、为什么长这样

```json
{
  "name": "query_metrics",
  "description": "查询业务指标。成员名必须来自枚举，禁止编造。时间意图填 time_dimension（优先相对短语如 last quarter），不要写进过滤槽。聚合前筛选（如地区=华东）填 dimension_filters；聚合后筛选（如销售额>100万）填 measure_filters。不填 order_by 时引擎默认按第一个指标降序（Top-N 只需填 limit）。口径/时间/维度有歧义或指标不存在时，填 clarification_needed 反问，禁止猜测。",
  "parameters": {
    "$schema": "http://json-schema.org/draft-07/schema#",
    "type": "object",
    "properties": {
      "measures": {
        "type": "array",
        "items": {
          "enum": [
            "orders.total_revenue",
            "orders.count",
            "orders.aov"
          ]
        },
        "minItems": 1,
        "description": "要查询的指标（业务概念，口径已在语义层固化）"
      },
      "dimensions": {
        "type": "array",
        "items": {
          "enum": [
            "products.category",
            "users.region",
            "orders.status"
          ]
        },
        "description": "分组维度。留空即查总量。"
      },
      "time_dimension": {
        "type": "object",
        "properties": {
          "dimension": {
            "enum": [
              "orders.created_at"
            ]
          },
          "date_range": {
            "type": "string",
            "description": "相对短语（last quarter / last 6 months / from 7 days ago to now）或 'YYYY-MM-DD,YYYY-MM-DD'"
          },
          "granularity": {
            "enum": [
              "day",
              "week",
              "month",
              "quarter",
              "year"
            ],
            "description": "趋势类问题才填；查区间总量不填。"
          },
          "compare_date_range": {
            "type": "array",
            "items": {
              "type": "string"
            },
            "minItems": 2,
            "description": "同比/环比对比区间，如 ['this week','last week']"
          }
        },
        "required": [
          "dimension"
        ],
        "additionalProperties": false
      },
      "dimension_filters": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "member": {
              "enum": [
                "products.category",
                "users.region",
                "orders.status",
                "orders.created_at"
              ]
            },
            "operator": {
              "enum": [
                "afterDate",
                "afterOrOnDate",
                "beforeDate",
                "beforeOrOnDate",
                "contains",
                "endsWith",
                "equals",
                "inDateRange",
                "notContains",
                "notEndsWith",
                "notEquals",
                "notInDateRange",
                "notSet",
                "notStartsWith",
                "set",
                "startsWith"
              ]
            },
            "values": {
              "type": "array",
              "items": {
                "type": "string"
              },
              "description": "统一传字符串。数值须为规范十进制（如 \"1000000\"），日期用 YYYY-MM-DD。set/notSet 不需要 values。"
            }
          },
          "required": [
            "member",
            "operator"
          ],
          "additionalProperties": false
        },
        "description": "聚合前过滤（编译为 WHERE）"
      },
      "measure_filters": {
        "type": "array",
        "items": {
          "type": "object",
          "properties": {
            "member": {
              "enum": [
                "orders.total_revenue",
                "orders.count",
                "orders.aov"
              ]
            },
            "operator": {
              "enum": [
                "equals",
                "gt",
                "gte",
                "lt",
                "lte",
                "notEquals",
                "notSet",
                "set"
              ]
            },
            "values": {
              "type": "array",
              "items": {
                "type": "string"
              },
              "description": "统一传字符串。数值须为规范十进制（如 \"1000000\"），日期用 YYYY-MM-DD。set/notSet 不需要 values。"
            }
          },
          "required": [
            "member",
            "operator"
          ],
          "additionalProperties": false
        },
        "description": "聚合后过滤（编译为 HAVING）"
      },
      "order_by": {
        "type": "object",
        "properties": {
          "member": {
            "enum": [
              "orders.total_revenue",
              "orders.count",
              "orders.aov",
              "products.category",
              "users.region",
              "orders.status",
              "orders.created_at"
            ]
          },
          "direction": {
            "enum": [
              "asc",
              "desc"
            ]
          }
        },
        "required": [
          "member",
          "direction"
        ],
        "additionalProperties": false
      },
      "limit": {
        "type": "integer",
        "minimum": 1,
        "maximum": 1000,
        "default": 100,
        "description": "Top-N。服务端会强制夹逼上限。"
      },
      "clarification_needed": {
        "type": "string",
        "description": "无法确定口径/时间/维度或指标不存在时，输出向用户澄清的问题，此时不要填 measures。"
      }
    },
    "additionalProperties": false
  }
}
```

### 2.1 measures —— "查什么"

`measures` 槽位是承载用户的指标意图，这是整个查询的锚点，所以它是唯一必填槽位：
```json
"measures": ["orders.total_revenue", "orders.count"]
```

**为什么是枚举数组而不是自由字符串**：取值只能来自 Cube.dev 语义层 `/meta` 暴露的 `cube.member` 名单。这一步直接消灭了 Text2SQL 最大的失败源——编造字段。模型不可能填出一个不存在的指标，因为候选里没有。

**为什么指向 measure 而不是列名**：`orders.total_revenue` 在语义层里是一个完整定义——`sum(amount)` 且只统计已完成订单。"营收到底含不含退款"这种口径决策已经在建模时做完了，模型选这个名字就等于继承了这套口径。**槽位选的是"业务概念"，不是"物理字段"**，这是财务和销售看到同一个数字的根本保证。

**为什么是数组**：一句"看下销售额和订单量"天然多指标，一次查询取回，不用拆成两轮。

### 2.2 dimensions —— "按什么拆"

`dimensions` 维度承载分组意图（"按品类"、"各区域"、"分渠道"）：
```json
"dimensions": ["products.category"]
```

**为什么与 measures 分开成两个槽**：因为"要看的数"和"拆数的角度"是两种不同的语言意图，分开后模型不会把"华东"误填成指标、把"销售额"误填成分组。槽位的边界应该对齐意图的边界。

**为什么不给 join 槽**：`products.category` 和 `orders.total_revenue` 跨了两个 cube，怎么 join？答案是模型不需要知道——join path 固化在 view 定义里。我们让模型只面向 view 填槽，view 本身就是"合法组合白名单"：**能出现在同一个候选列表里的成员，就是能组合的成员**。join 决策被结构性地移出了模型的输出空间。

**留空即总量**：不填 dimensions 就是查全局汇总。"上月总营收"和"上月各品类营收"的区别只是这个槽空不空，意图差异被压缩成最小的结构差异。

### 2.3 time_dimension —— "哪段时间、什么粒度"

这是我最花心思的槽位，三个子字段各有明确的设计目的：
```json
{
  "dimension": "orders.created_at",
  "date_range": "last quarter",
  "granularity": "month"
}
```

**为什么时间要独立成槽，而不是混进普通过滤器**：三个理由：
- 时间是查数问题里出现频率最高的意图，几乎每问必有，值得一等公民待遇；
- 时间过滤在 Cube 里走 `timeDimensions` 才能命中预聚合的粒度匹配规则，混进普通过滤器会绕过预聚合直扫大表；
- 时间有"范围 + 粒度"二维结构，普通三元组过滤器表达不了。

**为什么 date_range 允许相对短语**：`"last quarter"`、`"last 6 months"`、`"from 7 days ago to now"` 都是合法值，由 Cube（Chrono 库）按查询时区解析成绝对区间。设计目的只有一个：**把日期算术从概率模型手里拿走**。让 LLM 自己算"上季度是 8 月 1 日到 10 月 31 日"，跨财年、闰月、"最近 7 天含不含今天"这些边界情况错误率很高；让它只输出短语，计算交给确定性代码，这一类错误直接归零。这是全部槽位设计里性价比最高的一处。

**为什么 granularity 是可选枚举**：它精确区分了两种极易混淆的意图——"按月看趋势"（granularity=month，返回时间序列）和"看这三个月的总量"（不填 granularity，只过滤不分组）。用户语言里这两句话很像，槽位结构里它们差异清晰。枚举限定为 day/week/month/quarter/year 及模型自定义粒度，杜绝模型发明 "biweekly" 这种引擎不认的值。

此外 `time_dimension` **为什么内置 compare_date_range**：
```json
"compare_date_range": ["this week", "last week"]
```

同比环比是高频意图。如果协议不支持，就得拆两次查询在应用层对齐拼接——多一轮 LLM 调用、多一处出错点。Cube 原生支持多区间对比，一个槽位解决。**设计槽位前先逐字段读透目标协议，一半的"难题"协议已经解决了。**

### 2.4 dimension_filters / measure_filters —— 刻意拆成两个的过滤槽

> "华东区的销售额" —— 先筛数据再聚合（SQL 的 WHERE）；
> "销售额超过 100 万的品类" —— 先聚合再筛结果（SQL 的 HAVING）。

**为什么要拆成两个槽——这是全文我最想强调的设计**：
```json
"dimension_filters": [
  { "member": "users.region", "operator": "equals", "values": ["华东"] }
],
"measure_filters": [
  { "member": "orders.total_revenue", "operator": "gt", "values": ["1000000"] }
]
```

用户嘴里都叫"过滤"，语义上是两件完全不同的事，执行时机一个在聚合前一个在聚合后。Cube 协议里它们共用一个 `filters` 数组，靠 member 类型区分——但这意味着模型每次都要正确理解这层区别，而且 **两者不能放进同一个 and/or 逻辑组**（SQL 无法表达混合组）。

我的选择：在给模型的 Schema 里直接拆成两个槽。**能用结构表达的约束，就不要用 prompt 文字叮嘱**——前者是硬约束，模型想混都混不了；后者是软建议，总有失手的时候。服务端合并两个槽位协议的 `filters` 字段即可，拆分只存在于模型接口层。

**为什么是 member/operator/values 三元组**：把过滤条件原子化。operator 是有限枚举且 **按成员类型受限**（string 才有 contains/startsWith，number 才有 gt/lte，空值判断专用 set/notSet 而非 equals null）。"类型 → 合法操作符"映射同时写进 Schema 描述和校验器，模型填错必被拦截。

**为什么 values 统一字符串数组**：对齐协议（数值也传字符串），且 Cube 新版 planner 会拒绝非规范数值写法（`"+42"`、`"1,5"`、`"NaN"`），等于引擎免费送一层格式校验。多值数组天然表达"华东或华南"（equals 多值即 IN）。

### 2.5 order + limit —— "前几名"的组合表达

`order + limit` 承载 Top-N 意图（"卖得最好的 10 个品类"）：
```json
"order": { "orders.total_revenue": "desc" },
"limit": 10
```

**为什么 limit 有服务端上限、且不让模型随便填**：limit 是资源安全阀。Schema 里 maximum=1000、default=100，服务端再强制夹逼一次。模型填不填、填多大，都不会造成失控查询。

**一个利用默认行为的设计**：Cube 不传 order 时默认按第一个指标降序。所以"Top 10 品类"其实只需填 `limit: 10`。我们把这条默认规则写进工具描述，模型就不会画蛇添足地乱填排序——**把引擎默认行为告知模型，能省掉一类冗余错误**。

### 2.6 clarification_needed —— 逃逸槽，比任何查询槽都重要

`clarification_needed` 给模型一个"不填查询"的合法出口：
```json
"clarification_needed": "你说的'活跃用户'是指登录过还是下过单？这两个口径我们都有定义。"
```

这是最容易被忽略、但失败代价最高的设计。如果不给出口，模型面对语义层没有的指标、或有歧义的口径时，会找一个"看起来最像"的指标凑数，然后给出一个 **错误但自信的数字**。查数系统里，"强行填满"比"填不出来"危险得多——前者摧毁信任，后者只是多一轮对话。

同理还有 `unanswerable`（声明不支持）。这两个槽的存在，把"拒答/反问"从模型的自由发挥变成了协议内的正规行为。

### 2.7 刻意不设计的槽位

同样重要的是 **哪些字段不进 Schema**：

| 不给模型的字段 | 由谁负责 | 设计目的 |
|---|---|---|
| `timezone` | 服务端按用户上下文注入 | 时间解释基准不能由模型猜 |
| 行级权限 / 用户身份 | Cube 编译期按 security context 附加 | 越权在结构上不可表达 |
| `sql` / `join` / 聚合函数 | 语义层模型定义 | 口径与关联的正确性不依赖模型 |
| `ungrouped`、`joinHints`、`total` | 初期不开放 | 每多一个槽位就多一块出错面 |

权限设计的第一原则在这里体现得最清楚：**不是校验模型有没有越权，而是让越权根本没有表达通道。**

---

## 3. 槽位如何使用：一条问题的完整生命周期

设计讲完了，现在讲运行。以真实问题走一遍全流程：`用户（华东区销售经理）："上季度华东区销售额超过 100 万的品类，按月给我看趋势，取前 5。`

### 3.1 Schema 召回 —— 决定模型"能看到哪些槽位选项"

不把全量语义层塞给模型。先按问题检索相关 view / 成员（向量召回 + 规则过滤），再按 **当前用户权限** 过滤（`/meta` 返回的本就是该用户可见的成员），把候选子集的 name / type / description / ai_context 动态注入工具 Schema 的 `enum`。

这一步的使用要点：**枚举是运行时注入的，不是写死的**。权限变了、模型加了新指标，槽位取值空间自动跟着变，不用改一行 prompt。

### 3.2 LLM 填槽 —— 一次 function call，输出结构化 JSON

模型看到的工具描述里带着语义燃料（详见第四节），输出：
```json
{
  "measures": ["orders.total_revenue"],
  "dimensions": ["products.category"],
  "time_dimension": {
    "dimension": "orders.created_at",
    "date_range": "last quarter",
    "granularity": "month"
  },
  "dimension_filters": [
    { "member": "users.region", "operator": "equals", "values": ["华东"] }
  ],
  "measure_filters": [
    { "member": "orders.total_revenue", "operator": "gt", "values": ["1000000"] }
  ],
  "limit": 5
}
```
注意模型没做的事：没算日期、没写 join、没碰权限、没选聚合函数、没填排序（默认指标降序正好）。它只做了五个"理解人话"层面的选择。

### 3.3 确定性校验 —— 不靠模型的质检

校验分两层，各管各的：
- **结构层（JSON Schema Draft-07）**：把落盘的槽位 Schema 声明 `$schema: draft-07`，用标准库（Python `jsonschema`、前端 AJV）直接加载。它拦的是枚举外取值、类型错、必填缺失、`additionalProperties` 这类结构错误——快、零成本、前后端可复用同一份文件。注意一个细节：`$schema` 放在真正的 Schema（工具 `parameters`）上；发给 LLM API 时剥离该键，API 只接受 JSON Schema 子集，声明版本对模型填槽没有作用。
- **语义层（代码校验器）**：Draft-07 表达不了的跨字段规则，逐项检查（全部是代码规则，零 LLM 调用）：
  - 成员存在且在用户权限内；
  - operator 与成员类型匹配；
  - 维度/指标过滤没混进同一逻辑组（拆槽后基本自动满足）；
  - 数值/日期格式合法；
  - lint：日期条件如果出现在普通过滤器且不在 or 分支内 → 自动迁移到 timeDimensions（保预聚合命中）。

两层防线有清晰的分工验证：比如把 `inDateRange` 操作符用在 string 成员上——结构层放行（操作符在枚举内），语义层拦截（类型不匹配）。**结构层管" 形状对不对"，语义层管"意思对不对"**，缺一不可。

**失败时的用法是关键**：把具体错误回传模型做 **定向修复**，而不是整体重生成：
```
校验失败：measure_filters[0].values[0] 值 "100万" 不是合法十进制数。
请仅修正该字段为 "1000000"，其余槽位保持不变。
```

定向修复不会把已填对的槽位改坏，稳定性远好于重生成。上限 2–3 次，仍失败降级为澄清。

### 3.4 槽位 → 协议 → 执行

服务端把模型接口层的槽位映射回 Cube 查询 JSON（合并两个过滤槽、注入 timezone、夹逼 limit），POST `/load`：
```json
{
  "measures": ["orders.total_revenue"],
  "dimensions": ["products.category"],
  "timeDimensions": [{
    "dimension": "orders.created_at",
    "dateRange": "last quarter",
    "granularity": "month"
  }],
  "filters": [
    { "member": "users.region", "operator": "equals", "values": ["华东"] },
    { "member": "orders.total_revenue", "operator": "gt", "values": ["1000000"] }
  ],
  "limit": 5,
  "timezone": "Asia/Shanghai"
}
```

Cube 接手：解析相对日期 → 编译 SQL（维度过滤进 WHERE、指标过滤进 HAVING）→ 按该经理的 security context 附加行级权限 → 命中预聚合 → 返回数据。**槽位里每个字段在这一步都有确定的编译归宿，没有任何字段需要"再解释一次"。**

### 3.5 结果使用 —— 摘要回传，解释随行

返回给模型做自然语言包装的是**结果摘要**（行数、Top-N、聚合值），不是整表——省 token，也避免长表格干扰推理。同时把查询逻辑（哪个指标、什么口径、什么范围）附在回答里，用户问"这数怎么算的"时可直接回溯。**槽位 JSON 本身就是最好的可解释性载体**：它既是执行输入，又是审计记录，又是给用户看的"我理解你要查的是……"确认卡片的数据源。

### 3.6 多轮使用 —— 槽位基底 + 增量 patch

用户追问："换成看华南的。"，此时 **不重新填全部槽位**。会话状态里存着上一轮的完整 Query JSON 作为基底，模型只输出增量：

```json
{ "patch": { "dimension_filters": [
  { "member": "users.region", "operator": "equals", "values": ["华南"] }
] } }
```

服务端 merge 后走同样的校验-执行链路。这样设计的收益：输出短、稳定；"其余条件沿用上一轮"成为结构默认而不是靠模型记忆；每轮最终查询都是完整可审计对象。

（如果用的是 Cube Cloud 托管 Chat API，这一步由复用 `chatId` 自动完成，你的编排 Agent 只需把它包成 `ask_cube(question)` 工具，并在 `sessionSettings` 里传用户身份让 RLS 生效。自研填槽和托管两条路线，槽位生命周期的形状是一样的。）

---

## 4. 槽位取值的"燃料"：语义层怎么喂

槽位定义了能填什么，**填得准不准取决于候选项携带的语义信息**。Cube 给了两个通道，用法有讲究：
- **`description`** —— 人和 AI 都可见。口径直接写进去（"仅统计已完成订单的收入"），不要藏在 SQL filter 里让模型猜。
- **`meta.ai_context`** —— 只给 AI 的指令通道，放消歧规则、同义词、指标优先级：

```
views:
  - name: revenue_overview
    meta:
      ai_context: >
        收入分析首选视图。用户问"销售额/营收/GMV"一律用本视图。
    cubes:
      - join_path: order_items
        includes:
          - name: total_sale_price
            meta:
              ai_context: >
                主收入指标。用户说"sales"就是指它，禁止直接对 sale_price 列求和。
```

三个必须记住的官方约束（都是踩过才知道的）：只有 **view 级和成员级**的 ai_context 会被 agent 消费（cube 级写了白写）；每条 **2000 字符上限，超长静默截断**；view 引入成员时可**覆盖**成员级 ai_context，用来做 view 局部同义词表。

这套机制的使用价值在于：**同义词表和口径优先级从 system prompt 搬进了语义层**，跟着数据模型走 Git 和 CI/CD——口径变更和填槽提示天然同步，不用改 prompt 发版。写法原则一条：写可执行的具体指令（"用户问 MRR 时用这个 measure"），不写空话（"这是重要指标"）。

---

## 5. 收束：设计与使用的对照表

| 槽位 | 承载的意图 | 核心设计目的 | 使用方式 |
|---|---|---|---|
| `measures`（必填） | 查什么 | 枚举消灭字段幻觉；选业务概念继承口径 | 从权限过滤后的 /meta 动态注入 enum |
| `dimensions` | 按什么拆 | 与指标分离对齐意图边界；view 白名单移出 join 决策 | 留空即总量 |
| `time_dimension` | 哪段/什么粒度 | 日期算术外包给引擎；粒度区分趋势 vs 总量；保预聚合命中 | 相对短语优先；对比用 compare_date_range |
| `dimension_filters` / `measure_filters` | 筛什么 | 结构上强制区分 WHERE/HAVING；operator 按类型受限 | 服务端合并回协议 filters；校验器兜底 |
| `order` + `limit` | 前几名 | limit 是资源安全阀 | 利用引擎默认排序；服务端夹逼上限 |
| `clarification_needed` | 问清楚 | 给"不填"以合法出口，杜绝强行凑数 | 触发反问而非执行 |
| （不存在的槽）timezone/权限/sql | — | 让越权与口径错误在结构上不可表达 | 服务端与语义层负责 |

一句话总结这套方法论：**设计槽位，是在给模型划定一个"只能做对、做错必被拦"的决策空间；使用槽位，是让每个决策沿着"召回 → 填槽 → 校验 → 编译 → 审计"的确定性流水线走完一生。** 模型负责理解人，Schema 负责约束机器，语义层负责数字的正确性——三者各守其位，查数 Agent 才立得住。

---

*本文基于 Cube 官方文档（数据建模 AI context、REST API 查询格式、Chat API agent-to-agent 集成）与个人项目实践整理。协议细节以官方文档为准。*
