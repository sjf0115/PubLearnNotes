# 让 Agent "看懂"业务数据：本体（Ontology）在搜索运营中的探索与实践

> 作者：美团技术团队 | 发布日期：2026-12-10 | 原文链接：https://mp.weixin.qq.com/s/SvlB7S5g4CHPgn5EADGwfg

**全文速读**

本文分享美团在服务零售搜索运营 Agent 中引入本体（Ontology）的探索与实践：通过实体、关系与指标口径建模，让 Agent 理解业务数据，能够自主完成取数、异动诊断、归因分析等任务；同时搭建面向长程任务的分层评测体系，以评测驱动本体持续优化。

---

## 一、背景与问题

**搜索运营是通过「识别机会 → 制定策略 → 闭环落地」实现搜索流量增长与转化的系统性工作**。在服务零售业务中，搜索是主要的流量来源，搜索运营横跨匹配优化、热点承接、供给牵引、体验优化四大运营场景，闭环动作是否精准，几乎完全取决于对搜索数据的理解和反应速度。过去，从盯盘取数、异动分析到配置干预、效果回收，每个环节都要找人提需：日百万级长尾词只能盯百级 Top 词，异动分析靠手写 SQL、响应时效以周计，干预动作横跨多个职能、耗时数天。并且，服务零售存在「行业多、需求分散、供给非标、搜索长尾词多、数据量大」的特点——日均搜索量极大、搜索结果数据及链路日志日新增 TB 级、单表存储上百字段；存在以下三类核心问题：

- **数据分散**：数据资产分散在多个数据域，各表归属、命名规范各异，取数前先靠口口相传定位「哪张表、哪个字段、什么粒度」，查找成本远超分析本身。
- **口径不统一**：同一指标在美团/服务零售/行业口径间过滤条件、计算逻辑各异，同一时间切片产出不一致，大量时间耗在「对数」核验上。
- **依赖经验**：从「指标变动」到「业务归因」之间是方法论真空，无标准拆解路径与排查优先级，分析质量取决于执行者个人，不可控、不可复现。

Agent 能力的引入，让「自然语言 → 取数 → 分析 → 报告」的完整链路第一次具备在搜索运营场景落地的可能，但初次落地并不顺利。Agent 不会取数，和新人不会取数本质是同一个问题：误选语义相近的字段、凭猜测跨表 JOIN、口径不明时自行推导——缺的是资深分析师脑中的领域知识。将这套知识结构化补齐（即下文的本体建设）之后，链路才真正跑通，单次分析从周级压缩到分钟级。

知识问题解决后，主要矛盾随即转向输出侧——幻觉难控。算错指标、混淆口径、误判日期，甚至查询失败后仍输出看似完整的结论，这类错误不报错、不留痕，只有数字悄悄偏了。知识供给解决「AI 知不知道该怎么做」，幻觉治理解决「结果可不可信」，后者无法靠提示词消除，必须由确定性校验与独立复核兜底。而无论是让 Agent「知道该怎么做」，还是让结果「可信、可校验」，前提是同一件事：把领域知识从个人经验固化为 Agent 可读、可复用的结构化资产——业界已有经过验证的路径，即**本体论（Ontology）**。

## 二、什么是本体论

### 2.1 从概念定义到业务建模

本体（Ontology）源于哲学，关注「什么存在、存在的事物如何被理解和组织」。1993 年 Tom Gruber 给出知识工程领域的经典定义：**本体是对概念化的显式规范说明**——即把领域中的核心概念、属性、关系与规则明确定义下来，让隐含于经验的知识可描述、可共享、可复用。将这一思想推向企业级数据应用的代表是 Palantir：其早期发展源于军事情报整合场景——不同机构掌握分散信息，却难以关联成可靠线索；单纯汇集数据不够，关键在于理解数据背后的业务含义及其关联。Palantir Foundry 的 Ontology 正是沿此思路，**将底层数据映射为业务对象，以属性描述特征、以关系连接对象、以动作表达业务操作，使数据整合从物理汇集升级为对业务语义与对象关系的统一建模**。

2023 年 Palantir 推出 Artificial Intelligence Platform（人工智能平台） <sup>[1]</sup> 后，本体进一步成为连接大语言模型与企业业务系统的重要基础：它为 AI 提供明确的业务概念、对象关系与操作边界，使模型不再仅依赖自然语言和数据库结构进行推断，而能在更清晰的业务语境中开展分析与执行任务。

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DyGxhotN8POU2GDhoF8saWzGg6EctDOoZ7NPeEPuJLmQFVpZMwxywicNaiazExNkdy5gUw9tDicqHib5gJUUUj0lhUfEKuqiaCrml1w/640?wx_fmt=png&from=appmsg)

### 2.2 AI 数据分析的发展趋势：从 Text-to-SQL 到语义驱动

AI 数据分析并不存在一套公认的标准阶段划分。结合 Text-to-SQL 研究进展、语义层产品实践与企业级本体架构诞生的时段，将其归纳为五个阶段，以呈现技术关注点如何从查询生成，逐步扩展到业务语义建模与 Agent 化执行。各阶段在时间上存在交叠，并非严格的线性替代关系。

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DwpibF23NvjcRMia4CLy5NfwjrFGAJic24jms7KxcYmp3efnzPh4pCpmictiaHMjMbfv8fpqPvruw56YsxibXlYxytxJqMPpb6MsCE6k/640?wx_fmt=png&from=appmsg)

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0Dzjz7CntGzV3hoqcuzAUdjZrq2M3yMBAUVGqNe03GB82vm9Cz3V0NzQGFcyaObuLsI4u6ZSGEPbOeXIxI5ibpRJibSjehcjS7JCg/640?wx_fmt=png&from=appmsg)

## 三、搜索运营本体的设计与建模

### 3.1 从数据基建到本体建模

**📌 环节01：数据基建**

**解释说明**：围绕搜索链路持续扩充物理表，基于原始召排日志加工扩展搜索侧主体数据。

**建设难点**

① 链路数据缺失、埋点解析复杂，意图理解、召回排序、用户展示曝光等环节的日志分散在不同链路，关键日志和用户行为等业务数据存在缺口。即使拿到原始日志，也需要解析大量埋点字段、还原事件含义，并建立不同环节之间的关联，才能追踪一次搜索从请求到召回、排序的完整过程。

② 数据粒度与指标口径难对齐，用户行为、召排事件与商户供给分属不同数据体系，跨表关联容易造成重复或统计失真，必须先厘清关联逻辑和口径边界。

③ 数据量大、建设周期长，多领域数据往往需要运行时拼接和聚合，每新增一个分析场景，都可能需要重新梳理数据来源、解析字段、校准口径并编写查询逻辑，数据源建设耗时长。

**建设结果**

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0DweSpYosm3lx8aWGvZIxXNzG91Btl1JpEyicPW8lrOhJo7ibS7f6Bm7TZjA1K5g5WHyFV8xMTJI3uXek7do1GKT2vZqXwUOzAgMg/640?wx_fmt=png&from=appmsg)

**📌 环节02：实体抽象**

**解释说明**：对用户搜索过程进行拆解，在搜索域中对需求（物理世界、用户）、供需匹配（用户行为轨迹、搜索事件、召排事件、搜索词、分词）、供给（商户、商品）三个环节的核心要素进行抽象，识别出核心业务实体，定义标准口径。

**建设难点**：

实体边界难以界定，业务抽象需要在完整性与可维护性之间取得平衡。 抽象过粗，整条搜索链路可能被压缩成「一次搜索行为」，用户需求、搜索词、召排请求与商户供给之间的差异被抹平，无法发挥跨表关联与链路追踪的价值；抽象过细，将每个字段、改写结果乃至界面组件都定义为独立实体，又会导致实体数量膨胀、关系网络复杂，增加维护成本。

因此，需要沿着真实业务链路逐一判断概念是否值得独立建模，最终形成「物理世界 → 用户 → 用户行为轨迹 → 搜索事件 → 搜索词 → 搜索词分词 → 召排请求 → 商户 → 商品」的核心实体链路。判断标准不只是数据是否独立存在，更要看业务分析需要关联什么、追踪什么。

**建设结果**：

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0Dz3QspdsEtBJEdBeWMMRL2z0yjYuuuayyGgpB8kGCUbPr9yf4SbFib1DCD8FEDk4ib5qiaQ8eUOLianZA8niakVheHnic5sgjAkC6TFU/640?wx_fmt=png&from=appmsg)

**📌 环节03：关系建模**

**解释说明**：实体之间的关系沿用户行为链路自然展开，构成完整的数据血缘图谱。每条关系都注册了明确的关联关系和适用场景，Agent 按图索路即可生成正确的跨表查询，无需猜测关联逻辑。

**建设难点**：

关系的核心是明确「通过什么关联、在什么粒度下关联、什么场景下适用」，而非简单地把两张表 JOIN 起来。同一业务实体可能分布在多张表中，不同数据源的主键、数据粒度和统计口径也不一致。关联键未去重，可能导致行数膨胀、指标重复计算；关联路径或过滤条件选错，则可能混淆业务口径，例如将不同维度体系混用，或遗漏有效性过滤。因此，需要为每条关系明确关联键、适用场景与必要约束，让 Agent 不仅知道哪些表可以关联，还知道什么情况下该关联、如何关联，以及哪些关联方式会导致结果失真。

**建设结果**：

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0Dw9EXVXlj4kmfTsqtydYEAYJABq3CaTdnXw5UlB9euT98NEREafs4jODOoVLjexfmHePbv0Vfa3KGOORkPiazH9bNCgiaT4p8Xd4/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

### 3.2 基于运营本体的 Agent 建设

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DwicRmInV43BD3qKvjtw1WaAVpQhR2WA7zw33aMQLicPAztWeVmRqb1SkXvicUgBNcUWq4z3AycBoSGUkicAH7NqLFcZUkK3fynTPA/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

① **实体与关系建模**：让数据可寻：沿用户行为链路设计了核心实体与实体关系，每条关系都声明了关联键与适用场景，并挂载物理表索引。Agent 按「摘要速查 → 意图匹配 → 按需加载」三级查找，每次只加载 1–2 个文件，即可沿关系网络生成正确的跨表 SQL——覆盖 90% 以上的高频问题，无需猜测表间关联。

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0DzbqjUhB64ia0tRcun8Wyr0YvKQMB0iaSgGcIAj3LWFBqMlK3zfqLkQt5SE2JDhXAD3KCmZD7OSHJpAs2wGPBOsRcQmcp14nGDbI/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

② **指标与口径注册**：让数据可信：标准指标统一注册，覆盖搜索核心指标、搜索运营配置指标、竞争分析指标等。每个指标声明统一的计算表达式、分子分母各自的来源表与过滤条件、可直接执行的标准 SQL 模板和生效状态；平台、行业、BU、城市等级等维度枚举统一管理。

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DyDpbuoc2LNbDNXVW29AYRcp5BialNAe5ibrLPjUKiaiaZIEYkwKibbicgJhp6Ca8Ilth7ypfvByrQytPfgLicIKcYQiaXp51Y1kYp0VL4/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

③ **分析流程与函数沉淀**：让经验可复用：将分散于个人经验和零散文档中的分析方法沉淀为标准化模板与 Workflow，形成两条路径：已有分析报告时，自动解析 SQL、对齐标准字段并补全口径约束；面对新场景时，由 Agent 引导完成分析，再将执行轨迹提炼为可复用模板。进一步将高频分析从 Prompt 驱动的临场发挥固化为代码驱动的工作流，通过标准化参数、固定执行步骤和脚本真实取数，减少 SQL 错误、步骤遗漏与数字幻觉。最终形成「分析实践 → 模板沉淀 → 注册复用 → 反馈迭代」的闭环，将个人经验转化为可复用、可校验、执行稳定的组织级资产。

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DxcvdntV5KgXZKre7wuGL6QKO7uevcXLSCqTOZGSoDKkKia6mXdpUuVgrdIGiaXnyic5JMGPghAB8ialUVbHIC1TmibKkXdL3xRrf5s/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

④ **任务状态与流程编排**：让长程任务执行可靠：基于评测发现，数据分析的风险集中体现在数字幻觉与日期幻觉：模型可能算错指标、混淆统计口径、误判日期与星期，也可能在查询失败或数据降级后仍然输出看似完整的结论。仅靠 Prompt 中的规则约定，难以保证每次分析都严格执行。因此，Agent 侧将质量管控从「要求模型遵守规范」升级为「脚本硬门禁 + 独立验证」，让分析过程有记录、计算有依据、交付有检查。

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0DyaHGvLgs3PUtjLTDrU7f1jAt1j5OPlh5wJaSxFV4yt16pH8Efqj7MCIGKBvCXZz1OWZBbKRLa9KPwloO4RiaibOHJicwIMicJvS8g/640?wx_fmt=png&from=appmsg)

**一是建立全程落盘与确定性校验机制**：分析过程中每次查询结果/报告均会以文件形式存储进沙箱目录，状态清单文件（manifest.json）实时记录每条查询的执行状态；在此基础上设置五项约束：（1）查询完成后立即登记状态，避免漏报失败；（2）日期窗口由脚本计算并标注星期，避免日期错误与口径漂移；（3）指标通过计算脚本执行，并校验计算口径；（4）报告数字统一引用落盘表格，禁止手动填写；（5）输出报告前统一检查查询失败、降级和维度删减是否如实披露，不通过则拦截交付。

**二是引入独立 Verifier Agent，进行对抗性审查**： 脚本门禁能检查执行状态与计算规范，却难以识别数字正确但结论错误的情况；在同一个 trace（执行轨迹）上下文中让同一个模型自我检查，也容易沿用此前的错误判断。因此引入独立子 Agent，不接收生成侧的推理过程与结论，只读取落盘数据和报告，独立重算并核对数字、日期窗口、分组标准与指标口径。失败时列出具体问题，并直接触发最终门禁，拦截不合格报告，并返回分析 Agent 修改。

### 3.3 语义层的消融实验

为量化语义层的实际贡献，我们开展了消融实验：设置有语义层与无语义层两组，基于线上真实提问评测集各执行两轮。结果显示，有语义层组的任务完成率从 31.7% 提升至 85%（+53.3pp，约 2.7 倍），pass@2（至少一轮通过）从 40% 提升至 96.7%（+56.7pp），pass^2（两轮均通过）从 23.3% 提升至 73.3%（+50.0pp），幻觉率从 38.3% 降至 8.3%（-30.0pp）。机制上，语义层为文件加载、分析步骤和工具调用提供明确指引，减少了模型临场发挥带来的数值与日期幻觉。这表明语义层不仅约束模型，更能引导其沿正确路径开展分析；而按需加载机制，则是在保障质量与深度的同时控制冗余开销的关键。

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0DzPG7l3rNVibo4Yx1NgIHBLQ6Da4C2UickkkgpZOcvtCQNEOL4Px7arKamQApQh3P9gmG9Id59ELakZGgCyjVgajqQu88bhOFxaU/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

## 四、运营本体的评测建设

### 4.1 长工作流程 Agent 评测难点

数据分析 Agent 属于推理决策型 Agent，其评测与短程对话有本质差异：从评估 query → answer（回答是否正确），扩展为评估 prompt → `expect_behavior` → trajectory（整条执行轨迹是否符合预期）——不仅看最终报告是否交付，还要审视过程中是否加载了正确的分析模板、SQL 口径是否正确、必跑步骤是否遗漏。从业务视角，评测主要面临三个难点：

- **生成类任务无标准答案**：SQL 生成、分析深度、归因充分性、建议可执行性等没有唯一正确答案，难以用规则自动评估，指标对齐困难。
- **长程任务错误逐级放大**：从需求理解、数据选择、SQL 生成到归因结论，任一环节出错都会传导至后续；最终报告看似合理，也可能建立在错误数据或口径上——不能只看结果，更要看过程。
- **评测集难以兼顾覆盖度与代表性**：任务横跨不同业务场景、指标口径与复杂程度，真实需求还包含大量模糊输入与长尾问题；有限样本很难同时覆盖主流任务、边界条件与失败模式，容易出现「评测集表现良好、真实场景泛化不足」的情况。

### 4.2 评测集及评测标准的制定

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0DzPm1lMIg7o1toZqtZSaP8oAD2NB8lRy05HTkEgmrpX3utA6ibjFvEN6eYMAjqqqBfANrjxhGpoKCquUZmpCibljDkDflJtaicAqk/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

（1）**评测集的制定**：评测集均来源于线上用户真实提问，保留真实提问的原始模糊性，并参考线上问题分布抽取，分为固定流程类与探索类两类，同时按 L1–L3 标注难度：固定流程类对应已固化的工作流场景，验证路由与步骤执行的确定性；探索类覆盖无固定工作流的开放分析，并按难度分为三层——L1 封闭型取数考察口径理解与基础取数能力，L2 半开放分析考察取数编排与综合分析能力，L3 开放型探索考察框架设计与结论深度，是难度天花板。每条 query 标注「难度 + 分析大类 + 分析类型」，使评测结果可按类型与难度聚合定位短板。

（2）**评测指标体系分层设计**：按护栏、算法、过程、结果四类指标构建，所有指标尽量二元化，便于聚合与机评。护栏指标是发布门禁，必须通过；算法指标衡量原子能力，如路由准确率、工具参数正确率；过程指标检查执行轨迹是否符合预期，如 `expect_behavior` 关键行为召回率；结果指标评估最终交付质量，如任务完成率、Rubric 评分。数据分析 Agent 的核心结果指标采用五维 Rubric（SQL 与口径正确性、分析方案与执行合理性、归因深度与量化支撑、运营建议与行动闭环、交付规范性），综合评分 0–4 分。

### 4.3 评测流程

**分层评测：评过程，不只评产物**。长程 Agent 的评估对象从「一段回答」扩展到「产物、环境状态和执行轨迹」。按 Skill → Agent → 工作流分层：建设时自底向上逐层准出，排障时自上而下逐层下钻。离线评测集每条 case 用任务描述加「预期行为」断言，冷启动时 AI 生成用例、真实环境回放、人工兜底，30–50 条用例约 3 天可以稳定；能用规则就不用 LLM 评分，开放质量用校准后的 Rubric 机评。

![](https://mmecoa.qpic.cn/mmecoa_png/V95GN2mm0Dw3PU0bLdDholFhfMiaYTibDKOFNRbZyRN2zfdM89ia0vb4w0ns76077qX5gksLqWEwrYFFc3qjdp93SJMf4pGsy5w7icTzn9Sh9JY/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

线上 Session 每天回流，按「规则粗筛 → LLM 精判 → 人工仲裁」三层漏斗判分，仲裁结论沉淀为规则、更新 Rubric 或加入回归集；归因按二级标签把零散 badcase 聚成问题簇，再按「影响面 × 严重度 × 可修复性」排优先级。

![](https://mmecoa.qpic.cn/sz_mmecoa_png/V95GN2mm0Dyf5P70VHPeDzMLFTYdUEearZ7uMLwmBt22yIicoThH0o86S75kiaNuNU3viaUEibDNLE4EUt9BGeicvWTEuia5627Z5fktGK3rYWAyw/640?wx_fmt=png&from=appmsg&tp=webp&wxfrom=10005&wx_lazy=1)

## 五、总结与展望

本文以搜索运营为切入点，但本体的方法论并不局限于单一业务域。实体、关系、指标口径与物理数据表，共同回答了一个核心问题：如何让 Agent 理解一个领域的业务概念。

目前，这套框架正向服务零售的其他分析域扩展，包括经营分析（货架、频道页、猜你喜欢等场景）、用户分析（商户会员体系）及商业化等领域。扩展的关键是「增实体、留骨架」：保留本体结构、Skill 分层架构、防幻觉机制与评测框架，通过新增业务实体、指标口径和分析模板复用既有能力。但从单领域走向多领域，挑战也随之升级。如何理解跨域意图、完成领域路由，并建立不同领域间的语义关联，将是下一阶段的重点。

## 注释

[1] Artificial Intelligence Platform（人工智能平台）：Palantir 面向企业的分析产品 [https://www.palantir.com/platforms/aip/](https://www.palantir.com/platforms/aip/)

[2] 传统 BI、OLAP、指标体系、SQL 查询： [https://doi.org/10.1145/152610.152611](https://doi.org/10.1145/152610.152611)

[3] Seq2SQL、SQLNet、RAT-SQL、Spider 基准： [https://link.springer.com/article/10.1007/s00778-022-00776-8](https://link.springer.com/article/10.1007/s00778-022-00776-8)

[4] GPT-4、SQLCoder、Vanna 等： [https://dl.acm.org/doi/10.1145/3737873](https://dl.acm.org/doi/10.1145/3737873)

[5] Looker： [https://docs.cloud.google.com/looker/docs/what-is-lookml](https://docs.cloud.google.com/looker/docs/what-is-lookml)

[6] Palantir Foundry Ontology： [https://www.palantir.com/docs/foundry/ontology/](https://www.palantir.com/docs/foundry/ontology/)

[7] Snowflake Semantic Views： [https://docs.snowflake.com/en/user-guide/views-semantic/overview](https://docs.snowflake.com/en/user-guide/views-semantic/overview)

[8] Databricks Unity Catalog Business Semantics： [https://docs.databricks.com/aws/en/genie/genie-ontology](https://docs.databricks.com/aws/en/genie/genie-ontology)

[9] ThoughtSpot： [https://docs.thoughtspot.com/cloud/26.9.0.cl/semantic-layer](https://docs.thoughtspot.com/cloud/26.9.0.cl/semantic-layer)

## 推荐阅读

- [从代码生成到可信交付：美团 AIDE 数据研发 Agent 实践](https://mp.weixin.qq.com/s?__biz=MjM5NjQ5MTI5OA==&mid=2651783815&idx=1&sn=e7d2e59a709c1cfd0cd38983f33c49e2&scene=21#wechat_redirect)
- [从模仿到自我纠错：Keeta 客服模型的 RSI 实践](https://mp.weixin.qq.com/s?__biz=MjM5NjQ5MTI5OA==&mid=2651783786&idx=1&sn=d28007c681b2973c8383caf5b9c71b61&scene=21#wechat_redirect)
- [《Agent 评测白皮书》业务实践篇：商家 AI 助手的评测与优化闭环实践](https://mp.weixin.qq.com/s?__biz=MjM5NjQ5MTI5OA==&mid=2651783747&idx=1&sn=d697bb242a34232160d2cc7f0cf71a9d&scene=21#wechat_redirect)
