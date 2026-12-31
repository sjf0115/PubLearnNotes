---
sourceUrl: "https://www.dremio.com/blog/semantic-layer-the-definitive-guide/"
sourceTitle: "Semantic layer: The definitive guide for AI and BI"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-05-01"
translated: true
---

# 语义层：面向 AI 与 BI 的终极指南

"语义层"（semantic layer）这个词在数据行业的词汇表里已经存在超过 35 年。它最早出现在 Business Objects 1991 年的一份专利申请书里，此后在三代数据架构的更迭中被反复发明、抛弃、再发明。

今天，它站在行业里最具影响力的架构争论的中心：语义层到底应该是一个独立产品、外挂到你的技术栈上，还是应该成为那个已经管理着你数据的平台的原生能力？

本指南覆盖完整脉络：语义层是什么、从何而来、如何分裂成两条对立的架构路线，以及每条路线对 AI 生成答案的准确性意味着什么。

**内容要点：**

- 语义层把物理数据（表、列、join、过滤）映射成人们实际使用的业务术语（营收、流失率），让每个 BI 工具、笔记本和 AI 智能体都基于同一份定义工作。
- 语义层在 1990 年代诞生于各家 BI 工具的私有功能，在自助式 BI 时代一度沉寂，如今以独立产品（AtScale、Cube、dbt）或数据平台原生功能的形态回归。
- AI 智能体需要语义层提供三样东西：业务上下文、访问规则、快速执行。独立服务往往要依赖其他系统来执行和鉴权，因此团队需要验证每个系统应用的是不是同一套定义和策略。
- 现已并入 SAP 的 Dremio 把 AI 语义层构建进 Agentic Lakehouse；Apache Ossie（孵化中）则定义了一种可移植格式，让支持它的工具之间可以共享语义模型。

![数据源经语义层流向 BI 仪表盘、AI 智能体、笔记本与 Excel](https://www.dremio.com/wp-content/uploads/2026/12/semantic-layer-raw-data-flow-to-dashboards-and-ai-agents.webp)

## 什么是语义层？

语义层是一层抽象：把数据的物理结构（表名、列名、join 逻辑、过滤条件）映射成人们真正使用的业务术语（营收、流失率、活跃客户、获客成本）。它位于原始数据与数据的每一个消费方之间——BI 仪表盘、AI 智能体、Python 笔记本、Excel 表格、自定义应用。

语义层有三大核心职能：

### 1. 指标一致性

营收是语义层的经典案例。财务团队说"营收"时，指的是扣除退款后的确认收入；销售团队说"营收"时，指的是包含待定订单的合同额。没有语义层，两个团队各写各的 SQL、得到不同的数字，然后花两周争论哪块仪表盘是对的。语义层把一个"营收"定义**一次**、放在**一处**，所有下游消费方都使用这份定义。

### 2. 访问治理

语义层控制谁能看到什么。查询客户数据的营销分析师不该看到社保号；区域经理只应看到本区域的数据。这些规则（行级安全、列遮蔽、基于角色的访问控制）在语义层定义，并且无论用哪个工具查询都会被一致地执行。

### 3. 查询抽象

业务用户和 AI 智能体不应该知道"客户流失率"需要 join 三张表、过滤掉测试账号、计算 90 天滚动窗口、再除以上期活跃客户数。语义层把这些逻辑封装进一个可复用的定义。消费方只要问"流失率"，就能拿到正确答案。

## 语义层的演化史

语义层始于 1990 年代的私有 BI 工具，与 [OLAP 立方体](https://www.dremio.com/wiki/olap-cube/)并行发展，又在 2010 年代自助式 BI 工具接管市场时几乎消亡。每一个阶段都解释了数据架构师今天仍在面对的选择：业务定义归谁所有，哪些工具能读取它们。

### 起源：Business Objects，1991

语义层的发明是为了解决一个简单问题：业务用户不会写 SQL。

1991 年，Business Objects 为一种"使用语义动态对象的关系数据库访问系统"申请了专利，产品功能叫 "Universes"。运作方式如下：数据架构师构建一个元数据模型，把物理数据库表和 join 路径映射成业务友好的对象（"客户""产品""销售金额"）。报表制作者随后拖拽这些对象即可生成查询，完全不用碰 SQL。

这是一次重大进步。在 Universes 之前，从关系数据库出一份报表，要么需要懂模式的开发者，要么需要愿意学 SQL 的业务用户。Business Objects 把这个需求彻底消除了。

### 每个 BI 工具里的私有语义层

IBM 的 Cognos 随后推出了 "Framework Manager"，作用相同：把物理数据库映射成逻辑的、业务友好的模型。SAP 在 SAP BW 之上构建了 InfoProvider 和 BEx 查询。微软引入了 SQL Server Analysis Services。

1990 年代的每一家企业级 BI 厂商都做了某个版本的 BI 语义层。但它们共享同一个根本局限：**语义层是私有的，被锁死在单一厂商的 BI 工具里。**你在 Business Objects Universes 里建的指标，带不到 Cognos；你在 SSAS 里建的模型，Tableau 读不了。语义层存在，但每座都是围墙花园。

### OLAP 立方体：隐式的语义层

与关系型语义层并行发展的是 OLAP（在线分析处理）立方体。SQL Server Analysis Services、Cognos TM1、Oracle Essbase 这类产品把数据预计算成多维结构：维度（客户、产品、时间）、度量（营收、数量、利润）、层级（年 > 季 > 月 > 日）。

立方体本身就充当了语义层。业务用户不查表，而是浏览维度；不写 SQL，而是用 MDX（多维表达式），或者干脆点透视表界面。业务逻辑被烤进了立方体的结构里。

OLAP 立方体在它那个时代表现得很好。预计算聚合让分析查询在 2000 年代初的硬件上也能秒级返回。但它有三个致命弱点：

1. **僵化。**新增一个维度或改一个层级就要重建立方体，大数据集一重建就是几个小时。业务需求变得比立方体重建的速度快。
2. **成本。**立方体存储预聚合的数据副本。对大型组织来说，这意味着在昂贵的存储上维护太字节级的冗余预计算数据。
3. **专精。**运维 OLAP 立方体需要专门技能（MDX、立方体设计、聚合策略），多数数据团队并不具备。

当 Snowflake、BigQuery、Redshift 这类云数仓把原始算力变得廉价而快速后，预聚合的必要性下降了。你可以直接对明细数据跑分析查询并秒级拿到结果。立方体的头号卖点——靠预计算换速度——不再独一无二。

### 自助式时代与语义层的失落

2010 年代带来了剧变。Tableau、Power BI 这样的自助式 BI 工具直连数据库，把语义层整个绕了过去。当时的宣传口径是"数据民主化"：让每个分析师直接触达数据，他们自会找到自己的洞察。

对小团队，这行得通。对分析师超过个位数的组织，这制造了一个行业称之为"指标漂移"（metric drift）的问题。没有中心化的语义层，每个分析师各写各的 SQL，每条查询内嵌各自的业务逻辑。营收被五个不同的人用五种方式计算，没人能说清哪个数字才对。

对指标漂移的第一个回应来自 Looker：2012 年推出 LookML。LookML 是一个代码化的语义层：你在类 YAML 的版本管理文件里定义指标、维度和关系。这是一次有意义的进化，因为它把语义逻辑从 BI 工具的私有格式里剥离了出来。但 LookML 仍然绑死在 Looker 生态里——如果你的主力 BI 工具是 Tableau 或 Power BI，LookML 帮不上忙。

**要点：**

- 跳过语义层并不会消除对它的需要，只会把问题摊派到每个团队、每块仪表盘上，让它更难被发现、更难被修复。

## 现代的复兴：两条分岔的路

到 2020 年，语义层回来了。但它以两种根本不同的架构形态回归，两者之间的选择对你的数据平台运作方式有重大后果。

- **路线 1：语义层作为独立产品。**AtScale、Cube、dbt（通过 MetricFlow）把语义层做成独立服务，架在数仓和 BI 工具之间。你要单独部署它、单独运维它，再把它集成进现有栈。
- **路线 2：语义层作为平台功能。**Dremio 把语义层直接集成进它的查询引擎和数据目录。没有单独的服务要部署——语义层就是存储、治理、查询你数据的那个平台的原生能力。

两条路都能解决指标一致性问题。区别在于**怎么解决**、对运维提出什么要求、以及向 [AI 驱动分析](https://www.dremio.com/agenticai/)延伸时走多远。

### 路线 1：语义层作为独立产品

AtScale、Cube、dbt 代表了[语义层产品](https://www.dremio.com/blog/semantic-layer-tools/)的三种思路。在 [dbt Labs 的 2025 年度分析工程调研](https://www.getdbt.com/resources/state-of-analytics-engineering-2025)中，27% 的受访者表示计划在未来一年加大对语义层工具的投入。

#### AtScale

AtScale 自我定位为大企业的"通用语义层"。它在多个数仓（Snowflake、BigQuery、Databricks）之上创建一层虚拟化，向 BI 工具呈现统一的语义模型。最强项是原生 MDX 与 DAX 兼容，这让重度依赖 Excel 或 SQL Server Analysis Services (SSAS) 的组织觉得格外顺手。

当你的数据散落在多个数仓、又需要一份跨全部数仓生效的单一语义模型时，AtScale 表现出色。代价是基础设施复杂度和许可证成本：AtScale 需要专属基础设施，其企业级定价也反映了这一定位。

#### Cube

[Cube](https://cube.dev/) 是一个开源、API 优先的语义层，面向构建数据应用的开发者。它暴露 REST、GraphQL 和 SQL API；Cube 还为其符合条件的 Cube Cloud 套餐中的 Excel [MDX 访问](https://docs.cube.dev/reference/core-data-apis/mdx-api)（预览）和面向 Power BI 的 [DAX API](https://docs.cube.dev/reference/core-data-apis/dax-api) 提供了文档。Cube 的预聚合引擎通过预计算结果并缓存，能让复杂查询实现亚秒级响应。

当你的主要消费方是自定义应用而非 BI 工具时，Cube 最拿手。代价是运维开销：Cube 作为独立服务器运行，需要自己的基础设施，还得具备设计预聚合策略的专业经验才能达到最优性能。

#### dbt 语义层（MetricFlow）

dbt 语义层由 MetricFlow 驱动（2023 年从 Transform 收购而来），让团队在现有 dbt 项目里用 YAML 文件把指标定义为代码。指标纳入版本管理、经 pull request 评审、与 dbt 转换逻辑一起部署。

如果你的团队本来就是 dbt 用户、希望指标与转换逻辑在同一套 Git 工作流里管理，dbt 语义层如鱼得水。代价是：它的托管服务层依赖 dbt 平台（原 dbt Cloud），查询执行则交给你的数据平台。在企业版套餐上，dbt 提供了在你的数据平台内做[结果缓存与声明式缓存](https://docs.getdbt.com/docs/use-dbt-semantic-layer/sl-cache)的能力。如果你打算支撑嵌入式分析，请先用预期负载压测并发。

### 独立产品的结构性代价

三个独立产品共享同一个架构局限：它们是独立的一层基础设施，必须与你的数据目录、治理系统、查询引擎逐一集成。

这意味着：

- **又一个要运维的服务。**你的团队要负责它的配置、监控和升级。
- **策略集成。**要映射身份体系，并验证语义层与底层数据平台执行的是不是同一套预期的访问规则。
- **查询执行。**独立语义层通常把大多数查询委托给外部数仓或引擎。Cube 可以让符合条件的查询直接由预聚合结果服务。
- **模型变更。**schema 与策略更新时，需要与依赖它们的语义模型协调联动。

对于单一数仓、DevOps 实践成熟、且主用例恰好匹配其中某个产品的团队，独立语义层运转良好。但对于跨多数据源管理联邦数据的团队，或者构建 AI 驱动分析的团队，"定义"与"执行"之间的裂缝会制造随时间不断叠加的摩擦。

### 路线 2：语义层作为平台功能

另一种选择，是把语义层建在管理数据目录、治理访问、执行查询的同一个平台内部。这正是现已并入 SAP 的 Dremio 在 [Agentic Lakehouse](https://www.dremio.com/blog/the-ai-foundation-of-the-agentic-lakehouse/) 中采取的路。

在 Dremio 里，语义层不是你外挂上去的独立产品，而是一组原生能力（视图、wiki、标签、血缘、知识图谱），与 [Open Catalog](https://www.dremio.com/platform/open-catalog/)（基于 Apache Polaris）、MPP 查询引擎（基于 Apache Arrow）、治理体系（细粒度访问控制、行级安全、列遮蔽）深度集成。

在这个设计里，用户和智能体查询同一批视图和数据集时，由查询平台直接应用配置好的访问规则。

## Dremio 的语义层如何运作

Dremio 的 [AI 语义层](https://www.dremio.com/ai-semantic-layer/)由五个协同工作的组件构成：视图、wiki、标签、血缘、知识图谱，其上再叠加语义搜索。

### 视图（虚拟数据集）

视图是地基。视图是由 SQL 定义的虚拟数据集，封装业务逻辑：join、过滤、计算、转换。SQL 写一次，所有消费方（BI 工具、AI 智能体、Python 笔记本）都查视图而不是原始表。

Dremio 推荐三层视图架构：

- **准备层（Preparation layer）。**每张源表一个视图。负责类型转换、列重命名、空值处理——把原始数据 1:1 映射成干净规整的形态。
- **业务层（Business layer）。**共享业务逻辑所在。"活跃客户"（近 90 天至少下过一单、剔除测试账号的客户）、"营收"（order\_amount 减去退款，以美元计）等所有需要唯一定义的指标都在这里定义。
- **应用层（Application layer）。**为特定消费方定制的数据集。营销仪表盘视图把客户画像和营销活动效果 join 起来；AI 智能体视图则暴露最常被询问的指标，并配齐列级文档。

因为视图是虚拟的，它们不复制也不搬运数据。它们在查询时对底层数据执行，借助 Dremio 的[联邦查询引擎](https://www.dremio.com/blog/why-agentic-analytics-requires-federation-virtualization-and-the-lakehouse-how-dremio-delivers/)从 S3、PostgreSQL、Snowflake、MongoDB 或任何已接入的数据源取数。底层数据一变，视图立即反映。

### Wiki

Wiki 是以 Markdown 编写的文档，直接挂在空间、数据源、文件夹、表、视图和列上。它服务两类读者：浏览目录的人类分析师，以及生成 SQL 的 AI 智能体。

一个叫 `analytics.customer_health` 的视图，它的 wiki 可能长这样：

```markdown
## Customer Health Score

Composite metric combining purchase frequency, support ticket volume,
and NPS survey responses over the trailing 90 days.

**Owner:** Customer Success team
**Refresh:** Updated daily by the ETL pipeline
**Filters:** Excludes test accounts (account_type != 'test')
**Churn definition:** Score below 30 for two consecutive months
```

Dremio 还能自动生成 wiki 内容：平台采样表数据、分析列分布，用[生成式 AI](https://www.dremio.com/generative-ai/)产出上下文丰富的描述。对于人工给几百张表写文档不切实际的大型数据资产，这一点尤其有价值。

### 标签

标签为数据资产分类，并帮助人们通过[语义搜索](https://www.dremio.com/blog/unlocking-the-power-of-ai-enabled-semantic-search-in-dremio/)找到它们。用 Finance、PII 这类标签标识数据，然后**另行**配置并测试访问规则。

和 wiki 一样，标签也可以由 AI 建议。Dremio 分析列名、数据模式和内容，推荐 contains-email、likely-PII 这样的标签。

### 血缘

Dremio 自动追踪数据从源到视图再到消费方的流转。你能看到哪些原始表喂给了哪些业务视图，哪些仪表盘或 AI 查询在消费这些视图。

血缘对影响分析至关重要。改动源表 schema 之前，你可以追踪所有下游依赖，精确预知会弄坏什么。没有自动化血缘，这类分析只能靠人工逐条读 SQL 定义，然后祈祷自己没漏。

### 知识图谱

知识图谱是 Dremio 数据语义层最新的成员。它在单个 wiki 和标签之上运作，构建一张由实体关系、指标定义、使用模式连成的关联图。

[知识图谱](https://www.dremio.com/wiki/knowledge-graph/)从三个方向发力：

1. **模式检测。**它分析全组织的查询模式，发现隐式定义。如果 80% 引用"活跃客户"的查询都用了同一个 WHERE 子句（`last_order_date > CURRENT_DATE - INTERVAL '90' DAY AND account_type != 'test'`），知识图谱就会把这个模式作为候选定义呈现出来。
2. **用户自定义上下文。**你可以用结构化的 markdown 文件提供业务上下文。这些文件定义实体、关系和业务规则，由知识图谱摄取并供 AI 智能体使用。
3. **关系映射。**知识图谱连接相关实体（客户关联订单、订单包含产品、产品归属品类），并把这些关系暴露给 AI 智能体，让多表 SQL 生成得更准。

### 语义搜索

语义搜索让用户和 AI 智能体能用自然语言发现数据资产。不用再翻 schema 树找那张叫 `dwh_fact_cust_ord_line_item` 的表——直接搜"按产品品类划分的客户订单"，就能找到相关视图，附带它的 wiki 文档和标签。

语义搜索为 wiki、标签、列名、表描述和视图定义建立索引。它是人类探索和 AI 智能体数据发现共同的入口。

## 语义层架构如何影响 AI 智能体

还是 dbt Labs 那份调研，30% 的受访者表示已经在用 AI 以自然语言提问数据，其中约三分之一用到了语义层。共享定义给了智能体一个有文档支撑的指标可查——当"churn"这类词存在多个貌似都对的含义时，这一点至关重要。

### AI 智能体回答业务问题需要什么

一个收到"上季度各区域客户流失率是多少？"这个问题的 AI 智能体，需要三样东西才能给出准确回答：

1. **上下文。**"流失率"在本组织指什么？数据在哪张表？哪些列相关？该加什么过滤？语义层的 wiki、标签、视图和知识图谱提供这些上下文。
2. **访问权限。**这个用户能看流失数据吗？有没有基于角色的行级过滤？有没有列被遮蔽？这些规则由治理系统执行。
3. **执行速度。**用户期望秒级回答而不是几分钟。查询引擎必须快到足以支撑交互式使用。

### 独立架构与一体化架构的分野

在独立语义层架构中，该服务提供业务上下文，而执行通常委托给数仓或查询引擎；访问控制则可能散落在服务、目录或数仓里。你需要测试智能体拿到的是不是与其他客户端相同的结果和相同的限制。

在 Dremio 的架构中，三者同处一地。[AI Agent](https://www.dremio.com/ai-agent/) 从语义层读取 wiki、标签和视图定义，生成遵守治理规则的 SQL，再在内置 MPP 引擎上执行查询。整个闭环发生在同一个受治理的平台之内。

### 外部 AI 工具如何通过 MCP 接入

Dremio 的 [MCP Server](https://docs.dremio.com/current/developer/mcp-server/) 把这一切延伸到外部 AI 工具。ChatGPT、Claude Desktop 或任何支持 Model Context Protocol 的自定义智能体都能连上 Dremio，穿过同一个受治理的语义层查询。外部 AI 智能体获得同样的业务上下文、遵守同样的治理规则、享受同样快的查询执行——与内置 AI Agent 无异。

语义层教会 AI 你的业务语言，让它生成正确的 SQL，而不是泛泛的 SQL。

## 平台 vs 产品：并排对比

| 维度 | 独立产品（AtScale、Cube、dbt） | 平台一体化（Dremio） |
| --- | --- | --- |
| **基础设施** | 需单独部署的服务器或服务 | 内置于平台 |
| **治理** | 必须与外部目录和数仓集成 | 原生 FGAC、行级安全、列遮蔽 |
| **查询执行** | 依赖外部数仓或引擎 | 内置 MPP 引擎（Apache Arrow） |
| **指标定义** | YAML 文件、代码或 GUI 建模 | 目录中的 SQL 视图 |
| **AI 就绪度** | 需要单独的 MCP 适配器或 API 集成 | 原生 AI Agent + MCP Server |
| **数据访问** | 单一数仓，或需自建联邦 | 跨 30+ 数据源的联邦查询 |
| **性能优化** | 预聚合（Cube）或依赖数仓（dbt） | [Reflections](https://www.dremio.com/blog/5-ways-dremio-reflections-outsmart-traditional-materialized-views/)（自主、透明的加速） |
| **同步延迟** | 定义变更与生效之间可能存在滞后 | 实时；定义与执行同属一个系统 |
| **适合** | 单一数仓、工具体验有特定诉求的团队 | 数据源多样、AI 驱动分析或多引擎需求的团队 |

### 独立产品何时合适

- 你只用一个数仓，主要诉求就是 BI 指标口径一致。
- 你的团队已在用 dbt，希望指标与转换逻辑并管。
- 你在做嵌入式分析，想要 Cube 的预聚合。
- 你依赖 Excel 和 MDX，想要 AtScale 的原生 MDX 与 DAX 支持。

### 平台路线何时合适

- 你的数据散落在多个来源（S3、PostgreSQL、Snowflake、MongoDB），需要联邦访问。
- 你希望治理规则一次定义、处处生效——包括对 AI 智能体。
- 你在构建或规划 AI 驱动分析（AI Agent、MCP、自然语言查询）。
- 你想甩掉运维一个独立语义层产品的开销。
- 你需要语义层、目录、查询引擎作为一个统一的受治理系统运转。

## 如何构建语义层：一套实操框架

如果你从零开始，或想从临时起意的指标乱象迁移出来，这里有一套构建语义层的实操框架：

- **第 1 步：找出你的 Top 10 指标。**不必第一天就把所有指标收进语义层。从造成最多困惑的指标开始：营收、流失、活跃用户、获客成本、NPS——就是那些两个团队两套 SQL、两个数字的指标。
- **第 2 步：搭起分层视图架构。**为每个指标在 Dremio 里建三层视图栈。准备层视图清洗源数据；业务层视图编码协商一致的逻辑；应用层视图为特定消费方裁剪输出。
- **第 3 步：补上 wiki 和标签。**给每个视图及其列写文档：指标的含义、归谁负责、怎么计算、加了什么过滤。给列打上 PII、Finance、Approved 这样的标签。
- **第 4 步：配置治理。**应用细粒度访问控制（FGAC）：多租户数据的行级安全、敏感字段的列遮蔽、视图的基于角色的访问。这些规则在查询时对每个消费方生效，包括 AI 智能体。
- **第 5 步：接上 AI 接口。**为团队启用 [Dremio AI Agent](https://www.dremio.com/blog/5-steps-to-supercharge-your-analytics-with-dremios-ai-agent-and-apache-iceberg/)，为外部 AI 工具搭好 MCP Server。你在第 3 步写下的 wiki 和标签，就是让 AI 生成 SQL 足够准确的上下文。
- **第 6 步：扩张。**加入下一批 10 个指标；为复杂实体关系构建知识图谱定义；让 Autonomous Reflections 从查询模式中自主学习、自动加速最高频的查询。

## 用 Dremio 构建你的语义层

现已并入 SAP 的 Dremio 把 AI 语义层构建进 Agentic Lakehouse。指标定义、访问规则、查询执行运行在同一个平台里，你的 BI 工具和 AI 智能体读到的是同一份受治理的定义。

平台运行在开放标准之上：表用 Apache Iceberg，目录用 Apache Polaris，可被其他引擎和工具读取的语义模型用 Apache Ossie（孵化中）。[Zero-ETL 联邦](https://www.dremio.com/platform/intelligent-query-engine/federation/)在数据原地取数，Dremio 的 MCP server 把 Claude、ChatGPT 这类智能体连到同一份定义上。

想规划一个你的 AI 智能体用得起来的语义层，请下载这些免费的 Dremio 指南：

- [免费下载《Agentic AI for Dummies》](https://hello.dremio.com/wp-resources-agentic-ai-for-dummies-reg.html)
- [免费下载《The Architecture Your AI Analytics Agent Actually Needs》](https://hello.dremio.com/wp-resources-agentic-analytics-guide-reg.html)

关于在现有数据源上构建语义层（零数据搬运、原生 AI 智能体支持），可以[联系 Dremio 团队](https://www.dremio.com/contact/)。

## 常见问题

### 语义层如何工作？

数据语义层把业务术语映射到表、join、过滤和计算。当仪表盘或 AI 智能体索要净营收时，它用的是同一份经批准的算法，查询引擎则针对调用者应用访问策略。如果销售需要另一个度量（比如签单营收），就单独定义它。

### 语义层需要什么条件？

从可靠的源数据、稳定的主键、协商一致的定义开始。为每个指标记录：负责人、粒度、计算方式、维度、过滤条件。选好一个查询引擎和一种你的 BI 工具或智能体能用的接口，然后在上线前用代表性结果和权限做测试。

### 什么时候该用语义层？

当多个团队或多个工具在计算同一批指标、当仪表盘互相打架、当 AI 智能体需要业务上下文和受治理的访问时，就该用了。从几个已经造成混乱的度量入手，对照已知结果验证它们。

### 语义层能替代数仓吗？

数仓上的语义层定义的是"如何解释和查询数据"。数仓或湖仓仍然负责存数据、供算力。有些平台把两种能力合为一体，让团队在一处管理定义和访问。

### 什么是 Apache Ossie（孵化中）？

[Apache Ossie（孵化中）](https://ossie.apache.org/updates/ossie-enters-apache-incubator/)就是原 Open Semantic Interchange 进入 Apache 孵化器后的项目。它的开放 YAML 规范描述指标、维度、关系和业务概念，让实现该规范的工具之间可以交换语义模型。查询执行和访问策略，仍由各运行时自行负责。

### 有开源的语义层吗？

有。[Cube Core](https://github.com/cube-js/cube) 和 [MetricFlow](https://github.com/dbt-labs/metricflow) 就是开源例子。一个开源语义层也可以采用 Apache Ossie（孵化中）这样的可移植规范。至于部署后能用到哪些服务 API、缓存和治理功能，需要另行确认。
