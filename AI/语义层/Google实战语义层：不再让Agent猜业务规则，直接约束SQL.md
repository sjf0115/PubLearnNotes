# Google实战语义层：不再让Agent猜业务规则，直接约束SQL！

> 来源：DataFun ｜ 2026年12月24日 20:00
> 原文：<https://mp.weixin.qq.com/s/_9N8hBFKxB80ivtbORDHtw>

![](https://mmbiz.qpic.cn/mmbiz_png/zHbzQPKIBPhTia191MRUMDiacXVJ4Y3YS8Xibicn0O9liacYp7Aia6iaYKqDSicvuWPKibvibUGXGET00pxW6Jiaicn07KRGjQ/640?wx_fmt=png&from=appmsg)

**导读** 数十台已经交付的冷水机，仍然出现在未来的备用库存里。这个隐藏在供应链计划中的错误，直到 Google 引入 Agent 进行跨系统核对才被发现。

12月22日，Google 披露了其内部数据中心供应链 AI 平台的建设实践。面对100多个数据源、十余套业务系统，Google 将权威数据源、业务规则、快照约束和计算逻辑封装为可版本化的语义契约，让 Agent 在统一的业务规则下访问数据。平台上线仅数周，便发现了原有计划系统未能识别的设备供应缺口。

**主要内容包括以下几个部分：**

1. 每个系统的数据都可能正确，供应链决策却错了
2. Google将业务规则写进语义契约
3. 模型负责理解，数据引擎负责计算
4. Google将同一套语义层开放给所有业务应用

---

## 01 每个系统的数据都可能正确，供应链决策却错了

数据中心建设需要大量**冷水机、发电机、变压器**等大型机电设备。这类设备的生产交付周期往往长达**9至12个月甚至更久**，一批设备没有按时交付，就可能影响整个数据中心机房的投产进度。

Google 对这些设备的管理涉及**100多个数据源**，分布在十余套运营、计划和商务系统中，包括 ERP 采购订单、供应商交付记录、工程物料清单（BOM）、采购合同和建设计划等。每套系统都在记录业务，但记录的是同一业务过程的不同侧面。

以冷水机供应为例，判断一个数据中心园区能否按期获得足够的设备，需要同时核对采购数量、供应商承诺交付数量、实际到货情况、可用备用库存和建设进度。采购系统显示有订单，供应商系统显示已经交付，计划系统却可能仍然将这些设备视为未来可用的备用资源。

这正是 Google 实际遇到的问题。一次上游计划数据同步遗漏了部分直接运往现场的设备记录，导致**数十台已经交付的冷水机被重复计入未来可用的备用库存**。计划系统高估了设备供应能力，真正的供应缺口被掩盖了。

供应链管理人员和计划人员借助 **ADK Agent**，将 ERP 采购订单、供应商收货记录、交付问题工单和计划数据放在一起核对。Agent 识别出尚未进入计划的供应缺口，并逐项列出相关设备，供业务人员核实。管理团队得以提前数月调整采购订单和备用设备分配。

这个案例暴露出企业 Data Agent 面临的一类典型问题：**数据分散在不同系统中，业务规则却横跨这些系统。** 如果 Agent 不知道已交付的设备不能再次计入可用库存，那么即使 SQL 语法完全正确，查询结果也可能无法支撑正确的业务决策。

## 02 Google将业务规则写进语义契约

传统 Text2SQL 系统通常将数据库 Schema、字段描述和少量业务规则交给大模型，由模型理解用户意图并生成 SQL。数据表较少时，这种方式容易实现。但当数据源扩展到100多个，模型需要同时理解不同系统的**字段关系、数据粒度、业务口径和数据版本**。任何一个环节判断失误，都可能造成错误关联、遗漏必要的组织过滤条件，或者混用不同时间的数据快照。

Google 将业务概念的识别放到了 SQL 生成之前，采用**概念优先的语义路由机制**。Agent 收到一个供应商交付问题时，首先识别问题涉及的业务概念，再从语义目录中获取与该概念对应的数据源和查询规则。

这些规则被组织为可版本化的**语义契约（Semantic Contracts）**，主要包括：

- **权威数据表**：明确不同业务概念应该使用哪些数据源。
- **强制过滤条件**：查询必须满足哪些业务范围限制。
- **数据快照约束**：确定查询使用哪个版本的数据。
- **数据源优先级**：定义多个系统存在重叠记录时的数据选择规则。
- **查询与计算规则**：规定跨渠道数据如何合并、统计和去重。

以供应商交付查询为例，Google 的语义契约规定，查询必须覆盖四种交付渠道，通过 **UNION ALL** 合并数据，再在服务端执行 **COUNT(DISTINCT site)** 完成站点去重。

如果将这些信息作为普通 Prompt 交给模型，模型仍然需要在每次执行时理解并遵守相关规则。语义契约则提前确定了查询所依赖的数据范围和计算方式。

| 对比维度 | 传统 Text2SQL | 语义契约架构 |
| --- | --- | --- |
| 查询入口 | 数据库 Schema | 业务概念 |
| 数据源选择 | 模型推断 | 权威数据源定义 |
| 业务规则 | Prompt 描述 | 可版本化契约 |
| 查询条件 | 模型生成 | 强制业务约束 |
| 数据版本 | 模型判断 | 快照约束 |
| 计算方式 | 模型生成计算逻辑 | 确定性计算规则 |

表1｜传统 Text2SQL 与语义契约架构的六个维度对比

传统数据字典告诉模型有哪些表、有哪些字段，以及字段代表什么含义。语义契约进一步定义了这些数据应该在什么场景下被使用、哪些记录应该参与计算，以及跨系统查询必须遵守哪些业务规则。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAzR01Y2MZIkQbWfCSYDXP8O5oRkYSU7y8pYRnxHySAoq8YFtOXKBesVoY5VFHkibkkNUO4yXsZUiaLj4R6ASu3mamz8NAVuy1wRE/640?wx_fmt=png&from=appmsg)

图1｜传统 RAG + Text2SQL 与概念优先架构的对比：前者把 Schema 直接塞进 Prompt、由模型推断关联与规则，后者在入口用 IAM 收窄范围、用语义契约路由查询

对于企业而言，这些规则往往已经存在，只是分散在业务系统、工程代码、指标文档和人员经验中。Google 将它们集中沉淀到语义目录中，让 Agent 在执行查询之前就能获得明确的业务约束。

## 03 模型负责理解，数据引擎负责计算

拿到语义契约之后，Agent 仍然需要生成 SQL。模型生成的 SQL 是否符合契约要求，需要独立的执行机制进行校验。Google 在模型与数据引擎之间增加了**查询校验环节**，针对供应链中的结构化交易数据和非结构化合同设计了两条执行路径。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAyCJRP2tWyhOMVnclaibmDD6W6WsEzOqicFCJ7rDw10T3PNj6t5s4DKF34OBAPT2txCoYnPxUmdYmobib586jGMibX3TicqlZta6icm8/640?wx_fmt=png&from=appmsg)

图2｜平台整体架构：中间为身份、Agent 与校验平面（两级 IAM → ADK 编排器 → 概念优先语义路由 → sqlglot AST 校验），右侧为受治理的数据与执行平面

第一条路径处理结构化交易数据。Agent 生成的 GoogleSQL 在进入 BigQuery 或 Spanner 之前，需要经过基于 **SQLGlot** 的 **AST 解析与校验**。AST 即抽象语法树，它能够解析 SQL 的实际语法结构，使系统可以检查和处理字段限定、数据快照约束，以及语法和 Schema 异常，并在必要时触发查询修复与重试。语义契约提供业务规则，AST 校验机制则进一步控制 SQL 的实际执行。

第二条路径处理采购合同等非结构化数据。例如，分析采购合同中的付款条件，需要从大量合同中识别相关条款，提取付款触发条件、付款比例和付款期限。Google 使用 ADK 编排并行 **Map-Reduce** 检索流程，先缩小候选合同范围，再将文档分配给并行 Agent，从中提取所需字段与具体合同条款，形成结构化 JSON，最终由 Python 程序完成结果汇总和校验。

这套架构明确了模型与计算引擎的任务分工：**模型负责理解业务意图、解析合同和提取信息；SQL 负责结构化数据查询、统计和去重；Python 负责汇总、差异计算和结果校验。**

能够通过确定性程序完成的计算，就交给确定性程序处理。

这对供应链和财务类 Agent 尤其重要。金额、数量、时间和交付条件都可能直接影响业务决策，模型在自然语言中给出一个看似合理的估算，无法替代准确的计算结果。

权限管理同样需要独立于模型。Google 在请求入口部署了与企业 SSO 集成的**两级 IAM 权限控制**，用户的权限由服务端确定，**模型无法自主选择权限等级**。业务人员通过聊天界面访问数据，开发人员通过 MCP 调用数据工具，都需要经过相同的治理边界。查询结果还需要保留数据来源、快照日期和具体合同条款，供业务人员追溯和核查。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAxsCbx9FnBlmicLqeEaR5dgTrQiargt38Nbaibe6dUJlWWPhBfnB85wTFp3lzLGU9PbrfjFYthtGoSiabUzHicckeWhnrfJMmdWdzO4/640?wx_fmt=png&from=appmsg)

图3｜两级 IAM 访问模型：运营层（低权限）屏蔽商业定价，商业层（高权限）可查看已执行合同、应计价率表与财务对账数据

## 04 Google将同一套语义层开放给所有业务应用

如果语义契约只服务于一个供应链聊天助手，其价值仍然局限在单个应用中。Google 进一步通过 **Remote MCP**，将 ADK 语义目录、Schema 查询能力和受治理的 SQL 工具开放给开发人员。

业务人员使用 Agent 查询设备供应情况、识别计划异常；工程师则可以在 AI 辅助开发环境中，利用相同的能力构建看板、告警工具和业务工作流。两类用户**共享同一套数据定义、业务规则和权限机制**。

![](https://mmbiz.qpic.cn/mmbiz_png/x9zuJeYhAAybRPuXrYB6uWBe9By4MoF9ZSGNhCdZpxOhsJRF1ekYib4WR8cTaPicVicfXsoTkw2icQRTyOJRVLYQ0iafh6icuMxSEcSmlT5fRDxHc/640?wx_fmt=png&from=appmsg)

图4｜从传统多团队接力（按月交付）到受治理的自助式开发（按天到周交付）：业务方与 AI 编程 Agent 共用同一套语义层与 MCP 平台

Google 的数据中心设备成本建模，就是建立在这套架构上的另一个应用。过去，分析人员需要手动展开多层工程 BOM，再将供应商提供的整体报价与合同中的单项价格逐一核对。

基于受治理的数据层，业务团队构建了 **BOM 定价引擎**。选择一个顶层装配件后，系统可以获取权威物料清单中的组件数量，匹配合同约定的费率，并在采购订单发布前识别遗漏的物料项目。其他团队还可以在同一数据层上构建区域供应链看板、异常预警和审批辅助工具。

对于企业 Data Agent 建设而言，这种复用能力很重要。如果每个 Agent 都需要重新学习数据库结构、指标口径和业务规则，那么即使使用相同的模型，不同应用也可能对同一个业务问题给出不同答案。

企业可以从高价值业务领域入手，在语义层中逐步沉淀核心概念、权威数据源、数据关联规则、指标计算逻辑和权限约束，再将这些能力提供给不同 Agent 和业务应用。

回到 Google 的冷水机案例，识别供应缺口，需要 Agent 理解采购、交付和备用库存之间的业务关系，还需要按照统一规则核对不同系统的数据。模型能力可以不断提升，但一台已经交付的冷水机是否还能计入备用库存，**始终需要由企业自己的业务规则来决定**。

\#语义层 #DataAgent #Google

## 参考来源

Google Developers Blog，2026年12月22日：How Google Builds a Data Center Supply Chain AI Platform with ADK and MCP。

## 往期推荐

- [DeepSeek对Harness大动刀：模型分工、上下文重试、子Agent重构！](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785947&idx=1&sn=f5e7b346fedaab902f77fd6a04eca3ab&scene=21#wechat_redirect)
- [本体+Harness一线技术实战大公开！](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785947&idx=2&sn=1dc6fdb486425a984ff4c76b4d0b48ed&scene=21#wechat_redirect)
- [GitHub让Data Agent向人类学SQL，向自己的失败学经验！](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785932&idx=1&sn=4f1954b2862a15895ca2df9b979e3dcc&scene=21#wechat_redirect)
- [不推翻存量数仓，如何补齐Agent的本体层？](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785919&idx=1&sn=d8cc4a28a77f20cdeab79369f23511f7&scene=21#wechat_redirect)
- [Agent自进化的最大隐患，藏在评测机制里！](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785910&idx=1&sn=7d97d7a11a2b64c7081acc205eadcb7b&scene=21#wechat_redirect)
- [OpenAI、Anthropic酝酿天价合作，企业AI竞争不再公平？](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785886&idx=1&sn=7c59a285e13a52435f2b1e04a986df09&scene=21#wechat_redirect)
- [Anthropic的Agent防线被测了861次，735次直接放行](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785894&idx=1&sn=215ba07b457fe62709f7e123336a8e56&scene=21#wechat_redirect)
- [Palantir CEO年终放话：人人都在抄本体，却没抄到核心！](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785875&idx=1&sn=7643bce3af97dcc63a84ee556c516711&scene=21#wechat_redirect)
- [从Codex到Personal Agent：小红书hi harness架构演进与踩坑](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785863&idx=1&sn=824a8493a262e67ea4f1f6421e0ccd16&scene=21#wechat_redirect)
- [本体到位，Harness护航，Agent上岗｜Agentic AI Summit上海站2026圆满落幕](https://mp.weixin.qq.com/s?__biz=MzU1NTMyOTI4Mw==&mid=2247785855&idx=1&sn=4800a148d504c4966304e30bce8f8edb&scene=21#wechat_redirect)
