> 本文由 AI 生成，在公开资料基础上结合笔者的思考与整理而成；内容力求准确严谨，但难免存在错误或疏漏，欢迎读者批评指正。

# Cube.dev NL2SQL 方案拆解：约束输出目标 + 语义层兜底，而非直接生成裸 SQL

主流 NL2SQL 让大模型「读 schema → 直接写 SQL」，在真实分析场景里往往会翻车：模型幻觉出不存在的字段、把 GMV 算成与业务口径对不上的数、甚至绕过权限读到越权数据。Cube.dev 走的是另一条路——**它根本不让 Agent 直连数仓写 SQL**。

Cube 官方文档写得很直白：

> *"Cube AI agents don't query the warehouse directly. They query the semantic layer using **Semantic SQL** — a Postgres-compatible interface that extends SQL with the `MEASURE` function. Every query passes through the semantic layer runtime, where it's **validated against the data model** and has **access policies applied deterministically** before reaching the warehouse."*

这句话就是整套方案的纲领，可拆成两个支柱：**约束输出目标**（Agent 只能产出对语义层的受治理查询）+ **语义层兜底**（口径、join、权限、缓存、校验在 runtime 被确定性地施加）。本文以 Cube 开源 `Cube Core` 的接口与 `cubejs-api-gateway` 源码为线索，逐层拆解这套机制到底怎么实现。

---

## 1. 范式之争：为什么不干脆让 LLM 写 SQL

Cube 对「没有语义层的 Text-to-SQL」给出了精准批判：

> *"Without a semantic layer, agents writing SQL against a warehouse end up with **inconsistent metrics** and **ungoverned access** — numbers that don't match how your business defines them."*

翻译成人话，直写 SQL 有三宗罪：

| 罪状 | 表现 | 根因 |
|------|------|------|
| **幻觉字段** | 编造 `orders.amout`、不存在的表 | 真实 schema 太大/太脏，模型记不准 |
| **口径漂移** | 同一个 GMV，模型每次 `SUM` 的范围/过滤不同 | 口径没有单一事实来源，散落在 SQL 里 |
| **越权失控** | 忘记带租户过滤、读到无权数据 | 权限靠模型「自觉」，而非系统强制 |

Cube 的解法不是「把 SQL 写得更小心」，而是**换掉产出目标**：让模型产出的根本不是一段 SQL，而是一次「对语义层成员的引用」。口径、join、权限、缓存全部交回语义层这个「单一事实来源」去确定性处理。

> **一句话纲领**：不约束模型「怎么写 SQL」，而是约束模型「只能写受限查询」，再用语义层把受限查询兜底成正确且受治理的 SQL。

---

## 2. 支柱一：约束输出目标——把「产出物」锁死

Cube 的「约束」不是一句 prompt 叮嘱，而是**接口层的结构性收窄**。它有四种面向 Agent 的接入面，每一种都把「可表达的范围」钉死在语义层内。

### 2.1 四条接入门

| 接入面 | 产出物 | 约束方式 |
|--------|--------|---------|
| **Semantic SQL**（Postgres 兼容） | 带 `MEASURE()` 的 SQL | 聚合口径被 `MEASURE` 函数托管，不能裸 `SUM` |
| **REST（JSON）Query** | `measures/dimensions/filters/timeDimensions/order/limit` | 只能引用语义层已定义成员 |
| **GraphQL** | 类型化 query | **动态生成的 schema**，未定义字段在类型层根本不存在 |
| **Meta API / MCP server** | 发现 + 调用 | 只暴露 **governed（受治理、有权限）** 的成员集合 |

其中 **Meta API** 的角色很关键，官方定位：

> *"**Meta API** — model introspection. Lets AI agents **discover what's queryable**."*

也就是说，Agent 能选的「候选集」不是它脑补的，而是从 Meta API / MCP 实际拉取的「真实可查、且有权限」的成员清单。这一点直接掐死了「幻觉字段」——**你能引用的，只有系统告诉你的。**

### 2.2 深挖一：`MEASURE` 函数如何锁住口径

Semantic SQL 的精髓是这个 `MEASURE` 函数：

```sql
-- Agent 能写的：引用受治理的度量
SELECT {Cubes.status} AS status, MEASURE({Orders.total_revenue}) AS rev
FROM {Orders}
GROUP BY 1

-- 而不是自己造口径：
SELECT status, SUM(amount) FROM orders GROUP BY status   -- ❌ 口径脱离模型
```

`MEASURE(Orders.total_revenue)` 里「total_revenue 到底怎么算」（`SUM(amount)`？要不要 `WHERE status='done'`？）**定义在模型里，不在 SQL 里**。Agent 换 100 种姿势写查询，`total_revenue` 永远是同一个数——口径漂移被结构性消灭。

但 Cube 并没有把模型变成「只会填 JSON」的死板管道。官方强调 Semantic SQL 保留了 SQL 的表达力：

> *"Semantic SQL gives agents the **full expressiveness of SQL** to build **ad-hoc derived calculations on top of governed metrics** — flexibility on a stable foundation, instead of one or the other."*

即：**口径（measure）被锁死，但你可以拿锁死的口径去做即席派生**（相除算占比、窗口排名、CASE 组合……）。「灵活性建立在稳定基座上，而非二选一」。

### 2.3 深挖二：GraphQL 动态 Schema（源码级最硬的约束）

最能体现「约束输出目标」的是 API Gateway 的 `makeSchema()`（[cubejs-api-gateway/src/graphql.ts](https://github.com/cube-js/cube/blob/master/packages/cubejs-api-gateway/src/graphql.ts) L534-757）。它**在运行时遍历你的数据模型，动态生成一整棵 GraphQL Schema**：

```typescript
// 伪化摘录（graphql.ts makeSchema）
for (const cubeName of Object.keys(metaConfig.cubes).sort()) {
  if (!hasMembers(metaConfig.cubes[cubeName])) continue;   // L544 无可见成员→跳过
  ...
  // 每个「可见」member 变成一个 GraphQL 字段 + 对应的 Where / OrderBy 输入类型
}
```

`hasMembers()` / `isVisible`（L544-550）先做**可见性/权限过滤**——`public: false` 或被 access policy 挡掉的成员，**压根不会出现在 schema 里**。

这意味着：Agent 若用 GraphQL，它**连语法层都无法引用一个不存在或无权的字段**。这是四种接入面里最硬的「输出目标约束」——不是运行时报错，而是**你写的查询根本构造不出来**。

### 2.4 深挖三：REST Query 的静态校验

REST query 提交后，API Gateway 会做一批**提交即拦**的静态校验（不落数据源）：

- **operator 按成员类型受限**：源码里同一成员类型只接受对应的 operator 集合（`graphql.ts` L40-88）：

  ```
  FloatFilter  : equals, gt, lt, gte, lte, set, notSet ...        // number 维度/度量
  StringFilter : equals, contains, startsWith, set, notSet ...    // string
  DateTimeFilter: inDateRange, beforeDate, afterDate ...          // time
  ```

  对 string 维度发 `gt`、对 time 维度发 `contains`，会被类型化 Where 输入直接拒绝。
- **数值须规范十进制**：官方明说 **Tesseract planner 拒绝** `+42`、`042`、`1,5`、`NaN`、`Infinity`、`true` 作为 filter 值。
- **行数封顶**：Row limit 默认**最大 50,000 行**（`CUBEJS_DB_QUERY_LIMIT` 可覆盖）。
- **成员存在性**：query 里的 `cube.member` 必须存在于 `/meta`，否则报 `Can't find member`。

> ⚠️ 注意：数值规范化校验**只在 Tesseract planner 生效**，legacy 校验器不报错、按 JS 宽松转换（见第 7 章坑 7）。

---

## 3. 支柱二：语义层兜底——查询提交后 runtime 确定性做了什么

「约束输出目标」管住了**入口**，「语义层兜底」管住了**从查询到 SQL 的每一段路**。Cube 官方把语义层架构概括为**四支柱：data modeling / access control / caching / APIs**。逐个看它如何兜底。

### 3.1 建模即事实来源（Data modeling）

模型是「知识图谱」，dataset-centric，两类对象：

- **Cubes**：业务实体（orders、customers），定义 measures（含 SQL 口径）、dimensions、joins（实体间连接路径）。
- **Views**：架在 cubes 之上、**curated / query-ready** 的数据集——**消费者（人和 Agent）实际交互的是 view**。

兜底点：measure 的 `sql`、dimension 表达式、join path **都定义在这里**。Agent 选 `orders.total_revenue` = 继承该 measure 的全部口径与 join 逻辑，模型/Agent **一个字都不用自己写**。view 还能进一步充当「合法成员组合的白名单」。

### 3.2 访问控制编译期注入（Access control）

这是「越权」问题的根治。官方：

> *"Access control **runs at the semantic layer**, so the same policies apply to every consumer... Define the rule **once**; it's **enforced everywhere**. Policies are code (Python or JavaScript) and range from row-level rules to fully tenant-aware models."*

具体机制（security context 文档）：

> *"Cube uses both the request **and security context claims in the JWT token** to **generate a SQL query, which includes row-level constraints** from the access control."*

即：身份/租户信息随 JWT 进来，Cube 在**生成 SQL 的那一刻**把行级过滤**拼进 WHERE**。Access policies 统管 **member-level、row-level、data masking**。Agent **无法在查询里「选择」绕过权限**——因为权限不是查询条件，而是编译产物的一部分。

### 3.3 缓存路由（Caching / 预聚合）

> *"Cube's caching is built on **pre-aggregations** — rollup tables declared in the data model and refreshed in the background, stored in **Cube Store**... When a query comes in, Cube's **aggregate awareness engine routes it to a matching pre-aggregation** when one exists."*

兜底点：性能与成本由「命中预聚合」保证，而不是让 Agent 每次都直扫大表。这里有个**极其典型的「兜底细节」**——`inDateRange` 的下推：

```typescript
// graphql.ts L407 注释原话
// Push down all inDateRange filters to time dimensions
// to leverage pre-aggregations.
// Note: filters on time dimensions don't take advantage of
// pre-aggregations granularity.
filters = filters.filter((f) => {
  if (f.operator === 'inDateRange' && !dateRangeFilters[f.member]) {
    dateRangeFilters[f.member] = f.values;   // 抽出来
    return false;                            // 从普通过滤里移除
  }
  return true;
});
```

Cube 主动把日期范围**从普通 filter 迁移到 `timeDimensions`**，因为普通 `inDateRange` 过滤会**绕过预聚合的粒度匹配**。这正是「语义层替你兜底性能」的实证：**你没意识到要做的优化，runtime 替你做了。**

### 3.4 末端改写：`query_rewrite`

查询执行前还可用 `query_rewrite` 钩子改写（queries 文档），作为服务端加固/兜底的最后一道（如强制注入某类条件）。

### 3.5 完整链路

Cube 官方自己画过一张链路图，这里转成文本（本文统一用文本图）：

```
┌──────────────┐  ① Definitions(模型/Meta API)  ┌──────────────┐
│ Semantic     │ ──────────────────────────────>│    Agent     │
│   layer      │                                │(LLM / 你的   │
│ (measures,   │<── ② 受治理查询 ───────────────│ 填槽层 /     │
│  joins,      │     Semantic SQL / query JSON  │  Cube AI)    │
│  policies)   │                                └──────────────┘
└──────┬───────┘
       │ ③ runtime: validated against data model
       │    + access policies applied deterministically
       │    + aggregate-awareness → pre-aggregation 命中
       ▼
┌──────────────┐  ④ Warehouse SQL(方言/引擎负责)  ┌──────────────┐
│ Semantic     │ ──────────────────────────────>│    Data      │
│ layer runtime│                                │  warehouse   │
└──────────────┘                                └──────────────┘
```

关键：**Agent 只走到 ②，③④ 全是语义层的确定性兜底**。裸 SQL 生成路线里由「模型」承担的第 ③④ 步（口径、join、权限、优化），在这里被**转移给了平台**。

---

## 4. 谁来产出「受治理查询」：三条路线并列

「约束输出目标」锁定了产出物的形状，但**谁把自然语言变成这个形状**，Cube 给了三条路：

| 路线 | 主体 | 可控/可审计性 | 适用 |
|------|------|--------------|------|
| **Analytics Chat / Chat API** | Cube Cloud 托管 AI（agentic 黑盒） | 低（内部 prompt/流程不可见） | 开箱即用、不想自研 |
| **MCP server** | 你自己的 Agent（Claude/ChatGPT/自研） | 中（你的 Agent，Cube 供 governed 成员） | 把 governed 指标接进任意 Agent |
| **自研填槽层** | 你定义 slot schema + 校验 | 高（全链路白盒） | 需要可审计、定向修复、精确干预 |

**路线一（Chat API）**：托管对话式分析，`chatId` 复用即多轮续聊，`sessionSettings` 传身份让 RLS 生效。官方对多 agent / auto routing / security context 都有参数，但**它内部是不是「intent + slot-filling」黑盒，Cube 不公开、也不开放给你定制**。

**路线二（MCP）**：官方 *"agents connect through Cube's MCP server or Chat API"*、*"Cube's MCP server exposes **governed** measures and dimensions to an agent"*。你的 Agent 通过 MCP 拿到受治理的成员清单，产出 Semantic SQL / query。

**路线三（自研填槽）**：这正是**本系列另一篇《AI 查数「槽位 Schema」设计》**在做的事——把「约束输出目标」**再往前推到 LLM 的 function schema**：让模型在吐字之前就只能填受限槽位，产出的仍是 Cube query JSON，交给 `/load` 执行。

> 三条路线共享同一套**语义层兜底**（第 3 章）。区别只在「约束」发生在哪一层：Chat 在云端黑盒、MCP 在你的 agent、自研槽位在你能逐字段审计的 schema。

---

## 5. 语义燃料：模型元数据怎么喂给 Agent

「约束输出目标」能成立，前提是大模型**真的理解每个成员的业务含义**。Cube 把这些「语义燃料」沉在模型元数据里（呼应第 2 章 Meta API 的 discovery）：

| 字段 | 作用 |
|------|------|
| `description` | 业务含义，直接进候选清单 |
| `meta.ai_context.instructions` | 口径/避坑说明（如「GMV 已含退款，勿再加」） |
| `format`（currency/…） | 约束值的格式 |
| `title` / `name` | 展示名与引用名 |

一个工程提醒（详见第 7 章坑 5）：`ai_context` **只在 view/member 级被消费，cube 级写了无效**；且单字段有 2000 字符上限、超出静默截断。**能写进 Schema 的语义，永远比写进巨型 system prompt 的更稳、更可审计。**

---

## 6. 这套方案的边界与代价

诚实地讲，「约束 + 兜底」不是银弹：

| 代价 | 说明 |
|------|------|
| **强依赖完备建模** | 没建进 cube/view 的字段，Agent 永远查不到——建模是前置重活 |
| **即席复杂逻辑受限** | 极端自定义多表逻辑、非模型内 join，靠 Semantic SQL 派生部分缓解，但仍受语义层表达边界约束 |
| **预聚合运维成本** | rollup 表要声明、刷新、存储（Cube Store），命中策略需调优 |
| **Cloud AI 层不可审计** | Analytics Chat 内部 agentic 流程是黑盒；要全链路可控得走 REST/MCP/自研 |
| **引擎/方言边界** | 最终 SQL 由下游引擎生成，函数/语法仍受该引擎与语义层能力约束 |

---

## 7. 踩坑复盘

**坑 1：以为 Agent 能查任意列。** 实际候选被 `public` / `isVisible` / access policy / Meta API 层层过滤。查不到某字段，先回模型确认它是否 public、是否在当前 view 暴露、是否被权限挡（`graphql.ts` `hasMembers` L544）。

**坑 2：`inDateRange` 写进普通 filters，绕过预聚合。** 官方与源码都点名：日期范围应走 `timeDimensions`，否则**吃不到预聚合的粒度匹配**，性能骤降（`graphql.ts` L407 的下推就是为了救这个）。这也是「先让模型把日期填进日期槽、再由工程层组装 timeDimensions」的硬理由。

**坑 3：在 Semantic SQL 里自己 `SUM`/造口径。** 绕开 `MEASURE()` 就等于绕开口径治理，回到 inconsistent metrics。聚合一律 `MEASURE()`，派生放在 measure 之外做。

**坑 4：security context 没随请求传。** RLS 依赖 JWT 的 security context claims 编译期注入；没传或传错，轻则数据为空、重则越权。Chat API 用 `sessionSettings` 传身份。

**坑 5：`ai_context` 写在 cube 级 / 超长。** 只有 **view 级和 member 级**被消费，cube 级白写；每字段 **2000 字符**上限且**静默截断**——超长说明该拆进 description 或文档了。

**坑 6：忽略默认行为。** ① Row limit 默认封顶 **50,000 行**，要更多得分页或调 `CUBEJS_DB_QUERY_LIMIT`；② **默认 order** 是「带 granularity 的时间维度升序 → 第一个 measure 降序」，即默认**时间序列优先**，想要「指标排行置顶」得显式指定排序。

**坑 7：以为非法数值一定被拦。** `+42`/`NaN` 这类**只有 Tesseract planner 校验报错**，legacy 校验器静默宽松转换。跨环境行为不一致，别把「没报错」当「被接受了」。

**坑 8：把 Cube Cloud Chat 当成可定制的 intent/slot 框架。** 它是托管 agentic 黑盒，不开放 intent 分类 / slot schema / 填槽循环的定制。需要这套可控性，走本文第 4 章「路线三：自研填槽层」。

---

## 8. 总结

| 要点 | 结论 |
|------|------|
| **范式** | 不做 Text-to-SQL，改做 **Text-to-Semantic-Query**：Agent 产出受限查询，不产出裸 SQL |
| **约束输出目标** | Semantic SQL(`MEASURE`) / REST / GraphQL(动态 schema) / Meta API(只给可查集)，四道门把「能表达的范围」钉死在语义层 |
| **语义层兜底** | 口径/join 来自模型；access policy 编译期注入 RLS；aggregate-awareness 命中预聚合；`query_rewrite` 末端改写 |
| **产出方三条路** | 托管 Chat API（黑盒） / MCP server（你的 agent） / 自研填槽层（白盒可控） |
| **前提** | 完备的 code-first 语义建模 + 写进元数据的「语义燃料」 |
| **代价** | 依赖建模、即席复杂逻辑受限、预聚合运维、Cloud AI 不可审计 |

> **设计哲学**：与其祈祷大模型「把 SQL 写对」，不如**剥夺它写 SQL 的权力**——让它只能在受治理的语义层上做选择题；剩下的口径、join、权限、性能，交给一个确定性的编译 runtime 兜底。**约束前移到接口，兜底后移到运行时，模型只管「选对成员」。**

---

## 参考资料

- Cube 官方文档 Introduction（Semantic SQL / 四支柱 / Meta API）：https://docs.cube.dev/docs/introduction
- Query Format 参考：https://docs.cube.dev/reference/core-data-apis/query-format
- Queries（Row limit / 预聚合 / query_rewrite）：https://docs.cube.dev/reference/core-data-apis/queries
- Security Context（RLS 编译期注入）：https://docs.cube.dev/docs/data-modeling/access-control/context
- Access Policies：https://docs.cube.dev/reference/data-modeling/data-access-policies
- Chat API：https://docs.cube.dev/reference/embed-apis/chat-api
- 语义层 for AI Agents：https://cube.dev/use-cases/semantic-layer
- 源码：cube-js/cube `packages/cubejs-api-gateway/src/graphql.ts`：https://github.com/cube-js/cube/blob/master/packages/cubejs-api-gateway/src/graphql.ts

---

## 相关阅读

- [别再让大模型直接写 SQL 了：Cube 语义层之上的 AI 查数槽位 Schema 设计](./别再让大模型直接写%20SQL%20了：Cube%20语义层之上的%20AI%20查数槽位%20Schema%20设计.md)（本文第 4 章「路线三」的展开）
