# Apache Ossie 源码拆解 01：语义交换标准与四层架构

> 系列：Apache Ossie 源码拆解（8 篇）· 第 01 篇
> 事实锚点：本地 `ossie-main` 仓库副本，规范版本 `0.3.0.dev0`（来自 `python/src/ossie/models.py` 的 `OssieVersion = Literal["0.3.0.dev0"]`）。该副本无 Git 元数据，本文所有源码引用均使用仓库内相对路径，不锚定远端 commit。
> 本篇回答一个问题：Ossie 到底标准化了什么，又没有提供什么。

## 一、语义碎片化：同一个 KPI 的多套定义

先看一个数据团队都熟悉的场景。"活跃用户数"这个指标，在 BI 报表里是 `COUNT(DISTINCT user_id)` 加一个近 30 天过滤；在 AI Agent 生成的 SQL 里可能变成 `COUNT(user_id)` 加自然日过滤；在另一个团队的 dbt 模型里又叠加了渠道条件。三个数字都对不上，但每个工具都声称自己算的是"活跃用户"。

`docs/index.md` 把这类问题归纳为四种症状：

- **Metric Drift**：同一 KPI 在不同看板和平台中定义不同，数字互相矛盾，侵蚀对数据的信任；
- **Manual Translation**：模型在系统间迁移时，团队要人工对齐语义定义，昂贵且易错；
- **AI Hallucinations**：AI Agent 面对互相冲突或不完整的业务逻辑，产出的答案建立在不可靠的定义之上；
- **Integration Debt**：每接入一个新工具都要写一套点对点连接器，形成脆弱的集成网。

注意第四点和前三点的区别：前三点是"定义不一致"，第四点是"格式不互通"。一个只解决格式问题的标准（比如统一 JSON Schema）能缓解集成债，但治不了指标漂移——因为两个工具就算读同一份文件，也可能用不同的聚合语义算出不同的数。Ossie 的设计正是同时瞄准这两类问题：既定义交换格式，也定义查询语义。这是理解它四层架构的钥匙。

## 二、Ossie 的定位：交换标准，不是语义层产品

Apache Ossie（incubating），前身是 **Open Semantic Interchange（OSI）**。`README.md` 对它的定义是：一个协作性的开源努力，目标是标准化数据分析、AI 与 BI 生态中语义模型的**交换与使用**，建立一份 vendor-agnostic 的公共语义模型规范。

这句话里最容易误读的是"语义层"三个字。dbt Semantic Layer、Cube、AtScale 是语义层**产品**：它们托管模型、接收查询、返回结果。Ossie 不是这类产品。它提供的是：

1. **一份 JSON/YAML 规范**：任何工具都能读写的语义模型格式，一个文档恰好一个模型；
2. **一套可移植查询语义**：工具如何查询 Ossie 模型中的指标，并且"从每一个实现该规范的引擎得到相同答案"（`README.md` 原文：gets the same answer from every engine that implements it）；
3. **配套工具链**：Python SDK、校验器、合规测试套件、参考展开实现。

`docs/index.md` 的 FAQ 说得很直白：Parquet/Arrow 解决数据格式，ODBC/JDBC 解决查询接口，Hive Metastore/OpenMetadata 解决目录元数据，Ossie 专注的是坐在原始数据之上的**语义层**——业务含义、指标定义、关系——并且与这些标准互补而非替代。

### 与语义层产品到底差在哪

把 Ossie 和 dbt Semantic Layer、Cube、AtScale、BI 内置语义模型放在一起对比，差异不在功能清单，而在“谁拥有语义”：

| 维度 | 语义层产品（dbt SL / Cube / AtScale 等） | Apache Ossie |
|---|---|---|
| 形态 | 托管服务或引擎，接收查询、返回结果 | 规范 + 文档契约 + 验证工具，不托管查询 |
| 指标定义 | 各产品私有格式，互不兼容 | 中立 JSON/YAML，一个文档一个模型 |
| 查询语义 | 产品自定义，跨产品结果可能不一致 | Layer 2/3 规范定义，合规引擎结果一致 |
| 厂商特性 | 与产品能力绑定 | `nonportable_extensions` 携带，round-trip 保留 |
| 采纳方式 | 整体迁移到该产品 | 分层独立采纳，可只做交换或只做查询 |

语义层产品把语义锁在自己的引擎里：换一个工具，就要重新定义一遍指标。Ossie 把语义变成可携带的文档，工具只是文档的消费方。这也解释了为什么名单上的竞品公司愿意共同参与：它们竞争的是引擎与体验，而交换格式中立化对每家都有利——自己的模型能进出整个生态，而不是被锁在别人的格式里。对 AI Agent 场景尤其如此：Agent 需要一份稳定、可校验、带 `ai_context` 注解的业务定义作为 grounding，而不是每个工具各说各话。

### Hub-and-Spoke：为什么值得做交换标准

`docs/index.md` 给出了集成成本的算术：N 个厂商点对点互联需要 N×(N-1) 个转换器；以 Ossie 为枢纽，每个厂商只需一进一出两个转换器，共 2×N 个，就免费获得与所有其他厂商的互操作。典型工作流是六步：Author（在 dbt 等工具或直接写 YAML）→ Import（厂商转换器导入，私有元数据存入 `nonportable_extensions`）→ Validate（schema + 校验脚本）→ Exchange（经 Git、目录或同步 API 共享）→ Export（消费方转换器导出为原生格式）→ Round-Trip（下游修改可导回，元数据无损保留）。

参与组织超过 50 家，名单里同时出现 Snowflake、Databricks、dbt Labs、Cube、AtScale、GoodData、Salesforce、ThoughtSpot——这些在语义层市场上互为竞品的公司，共同押注的是一个中立交换格式，而不是某一家引擎。

### 版本与文档形态

当前规范版本是 `0.3.0.dev0`，`docs/index.md` 注明最近一次正式发布是 `0.1.1`，`core-spec/spec.md` 顶部标注 DRAFT——0.3.0 发布前 schema 仍可能变化。本系列全部以 `0.3.0.dev0` 为锚点。

一个容易踩的形态细节：模型属性直接位于文档根部，与 `version` 平级，**没有** `semantic_model` 包装层。`examples/minimal.yaml` 是最小完整示例：

```yaml
version: "0.3.0.dev0"
name: minimal
description: The smallest useful Ossie semantic model
datasets:
  - name: orders
    description: One row per order
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        description: Unique order identifier
        expression:
          sql: order_id
        datatype: Integer
metrics:
  - name: order_count
    description: Number of orders
    expression:
      sql: COUNT(orders.order_id)
```

一个数据集、一个字段、一个主键、一个模型级指标。`version`、`name`、非空 `datasets` 是独立文档的三个必填项（`core-spec/spec.md`）。批量交换请用多个独立文档——规范明确不定义 bundle 格式，也不定义跨模型引用。

## 三、四层架构：各管一件事

`core-spec/spec_layers.md` 是四层架构的总纲（Informational，本身不定义 normative 要求）。四层分工如下：

| 层 | 名称 | 职责 | 规范文件 | 状态 |
|---|---|---|---|---|
| 1 | Model Definition | 模型格式 + 模型内使用的可移植表达式语言 | `core-spec/spec.md`、`core-spec/expression_language.md` | DRAFT |
| 2 | Relational Query Interface | SQL 原生查询：measure 列类型 + `AGG()`，无重复聚合，保留完整 SQL 不变量 | `core-spec/relational_semantics.md` | draft |
| 3 | Wide Table Query Interface | 声明式宽表查询：dimensions/metrics/filter，引擎决定 join | `core-spec/wide_table_semantics.md` | draft |
| 4 | Ontology | 高阶语义与知识图谱概念，独立工作流 | `ontology/ontology.md` | 独立 workstream |

![Ossie 四层架构总览](imgs/ossie-01-layers.svg)

### Layer 1：模型是什么

Layer 1 定义模型格式（datasets、relationships、fields、metrics）和写模型用的表达式语言。它建立的保证是：**Ossie 模型中的表达式在任何合规引擎上求值结果相同**。一次编写，处处部署，不用重写表达式。

两个边界要记牢。第一，Layer 1 是**定义**关注点，不是查询关注点——它不规定消费方用什么查询语言访问已部署的模型，那是 Layer 2/3 各自的事。第二，Layer 1 表达式只在**单一 relation 上**等价于普通 SQL 表达式；跨多数据集如何求值，Layer 1 不定义，由 Layer 2/3 定义。

可移植性的载体是表达式对象的顶层 `sql` 字段，使用 `OSSIE_SQL_2026`——这是规范唯一定义了语义的表达式语言。`nonportable_dialects` 里的方言条目（哪怕标签写着 `ANSI_SQL`）对 Ossie 都是 opaque 的：规范不定义如何求值，实现可以忽略。一个只有方言条目的表达式可以合法，但不可移植。这条边界后面每一篇都会反复用到。

### Layer 2：SQL 原生，指标算对

Layer 2 面向会写 SQL 的消费方：BI 工具、notebook、SQL 生成器。查询语言就是 Layer 1 表达式语言加上 SQL 的关系构造（join、group by、filter、CTE、排序），再补三样东西：measure 列类型、查询内定义 measure 的方式、求值函数 `AGG()`。

它建立的保证是：**无论怎么查询，measure 都不会被重复求值**。fan-out（join 扇出复制行）和 chasm trap（多事实表共享维度形成的陷阱）这两类经典聚合错误，在这个接口下不可能发生。同时它保留完整 SQL 不变量——消费方不用放弃任何 SQL 保证就能接入。

直观感受一下形态（细节留到 04 篇）：数据集作为 SQL relation 暴露，消费方写普通 SQL，只是用 `AGG()` 代替裸聚合：

```sql
SELECT c.region, AGG(o.total_sales)
FROM orders o JOIN customers c ON o.customer_id = c.customer_id
GROUP BY c.region
```

join 把订单行复制了多少份不重要——`AGG` 按 measure 的源行身份去重，每个源行只贡献一次。

### Layer 3：声明式，引擎选 join

Layer 3 面向不写 SQL 的消费方：ad-hoc 用户、AI Agent、没有自己数据模型的 BI 工具。多表模型被暴露为**一个 flat object**，消费方只给三样东西：dimensions、metrics、一个 filter。哪些数据集要 join、按什么顺序、用什么 join 类型，全部由层内规则决定。

它用显式查询控制换取简单性。指标正确性直接继承 Layer 2：一个宽表查询被定义为等价于某个 SQL measures 查询（join 与 filter 选择是启发式的），因此同样的无重复求值保证成立。而且两层查询的是同一个模型——Layer 3 表达不了的问题，可以退回 Layer 2 用 SQL 回答，不需要改模型。

### Layer 4：概念层，独立工作流

Layer 4 覆盖 SQL 不自然表达的高阶语义：实体、概念关系、知识图谱构造。它由 Ontology 工作组（`#ossie-ontology-wg`）驱动，是与 Layer 2/3 **平行的独立 workstream**，不是查询接口的附属装饰。

为什么需要它？`ROADMAP.md` 的表述很清楚：Ossie 已经解决**结构互操作**（任何工具都能读写同一格式的模型），但还没解决**概念互操作**——不同模型可能用不同名字、不同结构描述同一个业务概念。本体层让组织独立于数据物理位置定义规范概念（Customer、Order、Product），再把各语义模型映射回共享定义。Palantir、Goldman Sachs Legend 这类基于本体的语义表示，正是这一层的对标场景。

## 四、层间组合：正确性如何向下传递

四层不是四个孤立规范，组合关系里有三个关键设计。

**第一，每层可独立采纳。** 只需要 SQL measures 的工具可以只采纳 Layer 2，不必背上 Layer 3 的多表 join 语义。提供方可以支持一个或两个查询接口层，合规程度也可以不同。分层让部分采纳成为 coherent 的选择，而不是 all-or-nothing。

**第二，Layer 3 的语义由等价 Layer 2 查询定义。** 这是整个架构最精巧的一笔：宽表查询的含义不是重新发明一套求值规则，而是"等价于某个 Layer 2 SQL measures 查询"。于是无重复聚合的正确性保证从 Layer 2 **流向** Layer 3——用声明式接口的消费方，和手写 SQL 的消费方拿到同样的保证。

但要注意 `spec_layers.md` 的精确措辞：**Layer 2 是 Layer 3 的语义目标，不是必需的执行路径**。实现不必把 Layer 3 查询翻译成 Layer 2 SQL 文本，只须返回与等价 Layer 2 查询相同的结果。换句话说，规范约束的是结果等价，不是实现策略。仓库里的 ost 参考实现恰好选择了"lowering 成 SQL 再展开"的路径，但那是它的一种实现，不是规范要求所有引擎都这么做。

**第三，分层是社区争论的产物，不是先验设计。** `spec_layers.md` 的 Background 一节记录了这段历史：2026 年 5 月 Justin Talbot 提出分层查询接口；8 月的邮件列表讨论中，Justin Talbot 与 Chris Eubank 指出 PR #246 把 normative 的正确性保证（无重复聚合）和 opinionated 的选择（join 路径、filter 传播、join 类型）捆在一起，会让 BI 厂商的采纳变成 all-or-nothing，主张拆成两层；随后 Chris Eubank 与 Justin Talbot 分别提议以 SQL with measures 作为宽表接口之下的 SQL 原生层；9 月 PR #354（Layer 2 规范）宣布，社区收敛到混合分层模型。Layer 2 的 measure 模型则扎根于 Hyde 与 Fremlin 的论文 *Measures in SQL*（arXiv:2406.00251）。

这段历史值得写进博文，因为它解释了"为什么是四层而不是一个格式加一个 API"：正确性保证必须能被单独采纳，启发式选择必须能被单独拒绝，概念互操作必须能独立演进。一个大一统接口做不到这三件事。

## 五、仓库构成：规范、SDK、工具链与参考实现

仓库顶层目录与职责如下（`README.md` 的清单加上实际目录核对）：

| 目录 | 职责 | 系列对应篇 |
|---|---|---|
| `core-spec/` | 核心规范 `spec.md`、两个查询接口规范、层总览 `spec_layers.md`、机器可读 schema（`spec.yaml`、`ossie-schema.json`）、表达式语法 | 02、04、05 |
| `ontology/` | 本体规范 `ontology.md` 与 schema（`ontology.json`、`mapping.json`） | 06 |
| `python/` | Python SDK：Pydantic v2 模型，解析、校验、序列化三类 Ossie 文档 | 03 |
| `validation/` | 校验工具 `validate.py`：schema + 语义检查 + 可移植性报告 | 08 |
| `compliance/` | 合规测试：表达式合法/非法用例、转换器可移植性 fixtures 与 grader、Layer 2/3 查询用例 | 08 |
| `ost/` | `.ost` 脚本测试运行器与参考展开/lowering 实现（DuckDB 执行） | 07 |
| `extensions/` | 方言与厂商 token 的社区注册表 | 08 |
| `examples/` | 示例：minimal、完整 TPC-DS 模型、flights/people/SAP Business Partner 本体与映射 | 02、06 |
| `bi-sql-examples/` | BI 工具生成的 SQL 查询形态，Ossie 要支持的目标形状 | 04、05 参考 |
| `rest/` | REST API OpenAPI 规范（Beta，见下） | 本篇提及 |
| `docs/`、`dev/`、`scripts/` | 项目文档、开发工具、规范类型定义生成等仓库工具 | — |

两个 README 清单之外的发现值得单独说明。

**`ost/` 不是生产服务。** 它是 `.ost` 脚本的测试运行器加参考实现：parser 解析脚本命令，Catalog 把模型暴露为 relation，expander 用 sqlglot AST 把 `AGG()` 展开为可执行 SQL，lowering 把 Layer 3 JSON 查询降为 Layer 2 SQL，runner 用 DuckDB 执行并做表格比对。它的价值是把规范变成可回归、可跨实现比对的测试，而不是对外提供语义查询服务。07 篇专门拆它。

**`rest/openapi.yaml` 是 Beta 规范，不是已实现服务。** 这份 OpenAPI 3.1.0 文档（API 版本 `0.1.0`，标注 Beta、可能不兼容变更）定义了一个标准 REST API，用于生产、消费和编排 Ossie 语义模型：设计上是让 metadata/data catalog 去实现，让查询引擎、BI 工具、AI Agent 去消费，客户端无需知道服务端实现。路径包括无版本的 `GET /config`（发现服务端支持的 API 版本）、`/v1/models`、`/v1/models/{name}`、`/v1/validate`。模型文档以 `application/vnd.ossie+json` 媒体类型交换，带 `version` 参数指明规范线（如 `version="0.3"`）；YAML 仍是编写格式，客户端本地转换后再调 API。注意：仓库里只有这份 API 规范，没有对应的服务端实现——它和 ROADMAP 里的 catalog 集成属于同一方向。

## 六、生态边界：什么不在本仓库，什么还没实现

写 Ossie 最容易犯的错误是把愿景当现状。三条边界必须划清。

**边界一：转换器在独立仓库。** Ossie ↔ dbt、GoodData、Polaris、Salesforce 等格式的参考转换器不在本仓库，而在 [apache/ossie-converters](https://github.com/apache/ossie-converters)。本仓库的 `compliance/portability/` 提供的是检验转换器保真度的 fixtures 和 grader，不是转换器本身。SDK 是转换器的共享基础，但 SDK 不做格式转换。

**边界二：ROADMAP 不等于已实现。** `ROADMAP.md` 分三类：Current Efforts（有活跃工作组）、Future Efforts（规划中的工作组）、Enhancements（增量改进）。其中 catalog 集成与独立 semantic service/registry、标准语义查询语言与 reference engine、logical datasets（查询定义的逻辑数据集）、维度层级与时间语义标准化、AI context 的 verified queries 等，都是方向而非现状。尤其"Semantic Query Language & Reference Engine"一节描述的 reference compiler、执行计划映射，不能与 ost 参考实现混为一谈——后者是测试基建，前者是未来产物。

**边界三：draft 层的保证范围。** Layer 2/3 规范都标注 draft，`spec_layers.md` 本身是 Informational。引用它们的保证时，要说明这是规范定义的目标语义，合规程度由各实现自行声明（compliance 套件允许部分支持，但不支持时必须明确拒绝，不能静默近似——08 篇展开）。

反过来，已经落地的能力也要说够：Layer 1 格式与表达式语言有完整 schema 和校验器；SDK 能严格加载/序列化三类文档；validation 能做 schema、语义、可移植性三层检查；compliance 有四套测试（expressions、portability、query、wide_table）；ost 能端到端执行 Layer 2/3 查询用例。这是一个"规范 + 契约 + 验证"齐备、但执行引擎留给生态的项目。

## 七、系列阅读地图

本系列 8 篇按"模型是什么 → 文档如何可靠加载 → 指标如何算对 → 声明式查询如何 lowering → 业务概念如何对齐 → 实现如何被验证"推进：

- **01（本篇）**：定位与四层架构，建立全局地图；
- **02 Layer 1**：datasets/fields/metrics/relationships 建模，`sql` 与 `nonportable_dialects` 的可移植边界，metric scoping；
- **03 Python SDK**：Pydantic v2 文档契约，严格加载拒绝项，round-trip 的工程代价；
- **04 Layer 2**：measure 类型纪律、`METRIC`/`AGG` 对偶、row identity 如何消灭 fan-out 与 chasm trap；
- **05 Layer 3**：关系图与有向 step、metric components、branch stitching、`E_AMBIGUOUS_PATH`；
- **06 Layer 4**：EntityType/ValueType、概念关系、独立 mapping document 与跨模型概念对齐；
- **07 ost**：parser/Catalog/expander/lowering/runner 协作，golden output 与测试哲学；
- **08 校验合规**：validate.py 三层检查、M0–M8 可移植性阶梯、grader 结果词表、生态边界收束。

建议顺序阅读：02 的模型与表达式是后续所有查询语义的基础，04 的指标正确性是 05 的前提，07 把 04/05 的规范落成可执行链路，08 收束整个系列的质量保证。

## 小结

回到开篇的问题。Ossie 提供的是：一份中立的语义模型交换格式（Layer 1）、两套可独立采纳且正确性可传递的查询语义（Layer 2/3）、一个独立演进的概念互操作层（Layer 4），以及让这一切可验证的 SDK、校验器、合规套件和参考实现。Ossie 不提供的是：生产查询引擎、托管语义服务、格式转换器（在独立仓库）、以及 ROADMAP 上尚未落地的 catalog 集成与 reference engine。

一句话概括这个项目的工程气质：**它把"语义一致"拆成可独立采纳、可机器验证的规范层，而不是再造一个大一统语义层产品。** 下一篇进入 Layer 1，看一个 Ossie 模型如何用 datasets、fields、metrics、relationships 描述业务，以及可移植表达式如何在 `sql` 与 `nonportable_dialects` 之间划界。

---

**本篇源码锚点**：`README.md`、`core-spec/spec_layers.md`、`core-spec/spec.md`（Goals / Semantic Model / Enumerations）、`docs/index.md`（问题定义、hub-and-spoke、版本策略、FAQ）、`ROADMAP.md`、`examples/minimal.yaml`、`examples/README.md`、`rest/openapi.yaml`、`python/src/ossie/models.py`（`OssieVersion`）。

**版本锚点**：`0.3.0.dev0`（最近正式发布 `0.1.1`）。仓库副本无 Git 元数据，未锚定远端 commit；后续若锚定，需统一补充 commit 级链接。

**导航**：[系列导读](README.md) · 下一篇：[02-Layer1：语义模型格式与可移植表达式](02-Layer1：语义模型格式与可移植表达式.md)
