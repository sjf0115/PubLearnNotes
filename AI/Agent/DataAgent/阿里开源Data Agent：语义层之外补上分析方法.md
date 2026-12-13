---
title: "阿里开源Data Agent：语义层之外补上分析方法"
url: "https://mp.weixin.qq.com/s/Ztli_azayTwRQAWBi7M7EA"
author: "DataFun"
date: "2026-10-17"
source: "微信公众号"
---

# 阿里开源Data Agent：语义层之外补上分析方法

**导读** 过去做 Data Agent，通常先补两块能力。一块是 Semantic Layer、Metadata、Knowledge Graph，把"收入""有效用户""转化率"这些业务概念映射到正确的指标、字段和数据表；另一块是 SQL、Python、Tool Calling 和 Agent Runtime，让模型真的能把数据查出来、算出来，再生成图表和报告。但数据找对了、SQL 也写对了，不等于分析做对了。

**主要内容包括以下几个部分：**

1. Data Agent 会查数之后，另一个问题才浮出来
2. Facts、Methodology、Execution，被正式拆成三套资产
3. Skill-Hub 管的不是 Tool，而是一套"分析 SOP"
4. 只补 Semantic Layer，Agent 还是不会分析
5. Data Agent Stack，可能还要继续往外拆"智能"

---

今年 7 月，阿里巴巴团队在技术报告《QwenPaw-Data: Bridging Facts, Methodology, and Execution for Autonomous Enterprise Data Analytics》中把这个问题单独提了出来：企业数据分析除了可靠的 Facts 和可以运行任务的 Execution，中间还缺一层 Methodology——分析方法。Semantic Layer 能告诉 Agent 数据是什么意思，却不能告诉它接下来应该怎么分析。QwenPaw-Data 因此被拆成 DataBridge、Skill-Hub 和 Host 三个协作系统，分别回答"应该相信什么事实""应该怎么分析""应该怎么执行"。

这套架构 8 月进入开源版本，9 月更新到 0.3.x，具体版本更新见来源。比这些功能更值得看的，是中间的 Skill-Hub。它试图解决的不是"Agent 会不会调工具"，而是一个过去经常被塞进 Prompt 或交给模型临场推理的问题：企业里那些已经被分析师反复验证过的分析方法，到底应该放在哪里？

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAwb7nf0D1qZvMLY9wLM4fMqicHpJBOAxtyP0SuBKLB8YxqqE8bdta6vYsUFY0yllEibSdQI4Nl45EyqM5RNbV74jye6g0jRJo5RI/640?from=appmsg&tp=webp&wxfrom=5&wx_lazy=1#imgIndex=1)

## 1. Data Agent 会查数之后，另一个问题才浮出来

QwenPaw-Data 的论文用了一个看上去很普通的问题来解释这种差异：“分析产品 X 的有效用户平均 GAAP value。”如果只把它当成 Text-to-SQL 问题，Agent 首先要找到“有效用户”和“GAAP value”对应的数据表和字段，然后生成 SQL，计算出一个数字。这部分已经是今天很多 Data Agent 重点解决的问题。麻烦在得到数字之后才真正开始：假设平均值出现明显变化，接下来应该看哪些维度？先比较趋势还是先做异常检测？该按用户类型、地区还是渠道下钻？发现某个维度贡献最大以后，是继续拆二级维度，还是去寻找业务事件？哪些变化只是相关，哪些证据足以进入最终归因？这些动作并不存在于 Schema 里。知道“收入”对应哪个 Metric，也不会自动告诉 Agent 应该怎样完成一次收入异常分析。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAyD3sibmh392yMNzHh7cTQ8WhYXwwmFR20ugm31oPDSok7HYxzJBgCIh1RrzibyfLNz1oHsgIaiakV2Oia2nvhibINLzLNc3fltnBlk/640?from=appmsg&tp=webp&wxfrom=5&wx_lazy=1#imgIndex=2)

论文因此把企业数据分析面临的问题分成三类：首先是把 **业务概念绑定到正确数据上的 Semantic Grounding**；其次是把 **分析过程变成可以复现的 Methodology**；最后才是支持 SQL、Python、Artifact 和长链路任务的 Runtime。这个区别很重要。Semantic Layer 主要解决的是事实的约束：这个指标是什么、来自哪里、可以沿哪些维度分析；Methodology 约束的是分析过程：拿到这些事实以后，下一步应该做什么，做到什么程度才算完成。过去这两类知识很容易混在一起，很多系统把指标定义、业务知识、分析指南甚至 Prompt 一起塞给模型，然后依赖模型在运行时决定分析路径。QwenPaw-Data 选择把它们拆开，因为团队认为两者的变化速度和复用范围都不一样：Schema、Metric 和业务实体是强领域相关、会频繁变化的事实；异常检测、漏斗分析、留存分析、维度下钻等方法，则相对稳定，也可能跨不同业务复用。这也是 QwenPaw-Data 最值得讨论的地方：Data Agent 开始把“怎么分析”从模型的一次性推理里拿出来。

## 2. Facts、Methodology、Execution，被正式拆成三套资产

按照 QwenPaw-Data 的设计，最下面的 DataBridge 管 Facts。它并不只是一个传统意义上的 Schema Catalog，而是组织了三类图：Metadata Graph 管数据库、表、列、Metric、Dimension 和 Lineage；Knowledge Graph 管业务实体、指标定义、规则、事件和组织上下文；Trace Graph 则继续保存历史任务、计划、Tool Call、中间产物、用户反馈和修正记录。所以当用户提出"有效用户的 GAAP value"时，DataBridge 要做的不是把整个数据库 Schema 塞进 Context，而是先把"有效用户"绑定到当前有效的业务规则，再找到 GAAP Metric 对应的物理表和字段，只把这个任务真正需要的语义证据交出去。论文报告，在其测试条件下，这种做法相比让 LLM 自己在原始 Schema 中探索，平均减少约 42% 的 Context Token 消耗。这是作者在其内部环境中的测量结果，并不能直接外推到其他企业的数据仓库规模和模型配置。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAydtVmLOKeLvEqhcMX0EQMz6q7BEkhguV9icjM1ePKxhX9yhicznqMiakl36jNst8qO0Rwu3jU60RSrics3iaXEHL0PkSFMxpg9ibyAw/640?from=appmsg&tp=webp&wxfrom=5&wx_lazy=1#imgIndex=3)

另一头的 Host 管 Execution。Skill-Hub 给出方法，DataBridge 给出证据，Host 才是系统里实际执行任务的主体。它把分析流程展开成 DAG，将可以并行的分支调度出去，再调用 SQL、Python、文件和报告工具，并把 SQL、查询结果、图表、代码和报告保存为可追踪的 Artifact。任务失败或用户中途修改计划时，它还可以依靠 DAG 状态和 Checkpoint 对部分节点进行重试、回滚或继续执行，而不是整条分析重新开始。夹在两者中间的 Skill-Hub，则专门管理 Methodology。三个模块形成了非常清楚的分工：DataBridge 告诉 Agent 什么是真的；Skill-Hub 告诉它应该怎样分析；Host 负责真的把分析跑完。论文甚至明确强调，Skill-Hub 自己并不执行任务。它输出的是 Skill Specification、Reference 和 Script，Host 读取这些方法资产，再结合 DataBridge 返回的当前业务事实生成实际执行 DAG。到这里，过去笼统归因于模型能力的问题，被拆成了可以分别建设和治理的系统工程问题。

## 3. Skill-Hub 管的不是 Tool，而是一套"分析 SOP"

Skill-Hub 里的 Skill，不是工具列表。它更接近分析团队积累下来的 SOP。QwenPaw-Data 把 Skill 分成四层：最上面的 L0 Routing 先判断用户到底在做 Metadata Query、Data Query、BI Analysis、Data Exploration、Statistical Modeling 还是 Report Generation；L1 Planning 再把任务拆成分析计划，需要哪些指标、应该选择哪些分析视角、向 DataBridge 请求哪些证据；到了 L2 Workflow，才开始出现完整的方法流程，例如 Metric Analysis、Cohort Analysis、Conversion Analysis 和 Retention Analysis；最下面的 L3 Atomic 则继续拆成异常检测、维度下钻、归因、聚类、对比、漏斗、留存率计算、LTV、可视化和报告生成等可以重复调用的小动作。

![](https://mmbiz.qpic.cn/sz_mmbiz_png/x9zuJeYhAAw7XACyArVCfHbOgYKibQZS1NtND488Lfz0bYVTbxgYv8hdVP1t9kE0FuIYPlHRsz4f1LYV7uQqfwgbPfTdbn8BLaXmNiapXQMiaI/640?from=appmsg&tp=webp&wxfrom=5&wx_lazy=1#imgIndex=4)

更关键的是，一个 Skill 并不只是一段 Prompt。Skill Specification 会规定适用任务、输入输出、需要什么语义证据、执行步骤、依赖关系、分支条件、Revision Point 和 Quality Expectation；Reference 可以保存报告格式、可视化规范以及针对不同业务类型的分析指南；稳定的计算过程则可以直接做成 Script，例如统计计算、Metric 计算和报告辅助函数，不必每次都让模型重新生成代码。于是，过去可能是"用户提问 → LLM 看 Schema → LLM 临时决定怎么分析 → 调工具 → 输出结果"，现在被拆成了另一种链路："用户提问 → DataBridge 提供当前有效的事实 → Skill-Hub 提供经过固化的方法 → Host 把两者组合成 DAG → SQL/Python 执行 → 保存 Artifact → 检查分析过程 → 输出报告"。

这里还有一个容易被忽略的设计：Skill-Hub 会根据当前 Skill、Reference、预期 Artifact 和任务 Context 动态生成检查项，由 Reflection Subagent 去检查证据是否取齐、关键假设有没有说明、中间结果是否生成、下钻维度是否符合任务目标、最终结论是否能够回链到支撑它的数据。团队把它称为一种"soft verification"。这个词比"自动验证分析正确性"准确得多，因为它并不能证明最终业务结论一定正确，它能检查的是：该走的分析步骤有没有走，证据和产物有没有留下，结论能不能被复核。这恰好对应数据分析和 Coding Agent 很大的不同。代码至少有编译器、单元测试、静态检查和运行日志提供相对明确的反馈；很多开放式 BI 分析不存在一个 Test Suite，可以自动证明"归因结论正确"。在这种场景下，把成熟方法固化下来，再检查 Agent 是否遵循这些方法，本身就成为一种工程上的约束手段。

![](https://mmbiz.qpic.cn/mmbiz_png/x9zuJeYhAAz5ib8CInnHy8b5vgdiaWZiacmqShRxOcr5icRlfCdic61hyu5dbmLxiamOH7XEEjNUtUCMF7FUYHBy78MPPd6BibP0bLiaiaTtq7oL5DcI/640?from=appmsg&tp=webp&wxfrom=5&wx_lazy=1#imgIndex=5)

## 4. 只补 Semantic Layer，Agent 还是不会分析

QwenPaw-Data 对 Methodology 的重视并不只停留在架构图上。论文还报告了一组内部生产 BI 任务上的组件消融实验。团队使用同一个底层 LLM，在相同的一批开放式分析请求上，分别测试通用 Agent、只加入 Skill-Hub、只加入 DataBridge，以及两个模块同时加入后的结果。

| 配置 | 分析广度 | 分析深度 | 报告质量 | Artifact 完整度 |
|------|---------|---------|---------|----------------|
| 通用 Agent | 27.35 | 25.21 | 35.64 | 36.94 |
| + Skill-Hub | 66.32 | 48.46 | 47.03 | 85.90 |
| + DataBridge | 36.59 | 29.39 | 37.84 | 32.43 |
| DataBridge + Skill-Hub | 79.63 | 62.60 | 58.09 | 86.04 |

*表1｜四组配置在分析广度、分析深度、报告质量与 Artifact 完整度上的对比*

只补 DataBridge 的结果最出人意料。把正确的 Metric、Dimension、Schema 和业务语义交给 Agent 后，分析广度从 27.35 提高到 36.59，深度从 25.21 提高到 29.39，变化存在，但远没有想象中大；Artifact 完整度甚至从 36.94 降到了 32.43。只加入 Skill-Hub 后，分析广度却到了 66.32，深度达到 48.46，Artifact 完整度达到 85.90。论文对此的解释是，Skill-Hub 会推动 Agent 按完整分析流程逐层执行，而其中的 Runtime Skill 还规定了中间产物的保存方式。不过缺少 DataBridge 后，模型仍然可能不知道应该沿哪个正确指标和维度继续下钻，所以深度和报告质量仍然受到限制。

两个组件同时存在时，四个指标才达到这一组实验里的最高值。这组结果不能被解读成 "Methodology 比 Semantic Layer 更重要"。首先，这批任务来自阿里内部业务，原始 workload 没有公开；其次，消融实验使用的是业务用户提供的 checkpoints，再由 LLM-as-a-judge 评分，并非全部由确定性的 ground truth 验证；Skill-Hub 本身还包含 Runtime Skill，因此 85.90 的 Artifact 完整度也不能全部归因于"分析方法"。但它至少支持一个更窄、也更有价值的判断：在这套系统和这批企业 BI 任务中，给 Agent 正确的数据语义仍然不够，显式的方法约束对分析完整性产生了明显作用。论文的另一组内部评估也能提供旁证。作者报告，他们在一个内部业务线部署 QwenPaw-Data 后，对 29 个有标准答案的客观查询取得约 96.5% 的正确率；另外 37 个开放式分析任务每个需要约 15 分钟到 1 小时执行，业务用户给 QwenPaw-Data 的平均满意度为 78.3，而使用相同底层 LLM 和固定请求参数的通用 Agent 为 34.1。这些依旧属于团队披露的内部结果，应当看成该架构有效性的项目证据，而不是对所有 Data Agent 的普遍性能承诺。

## 5. Data Agent Stack，可能还要继续往外拆"智能"

过去讨论 Data Agent Stack，很容易把它概括成 LLM + Semantic Layer + Tools。如果沿着 QwenPaw-Data 的思路继续拆，这个表达已经不够细了。Semantic Layer 解决的是 Facts：业务对象是什么、Metric 怎么定义、Dimension 有哪些、数据在哪里；Skill-Hub 解决的是 Methodology：遇到一个问题应该沿怎样的步骤分析、什么情况下继续下钻、需要生成哪些证据、怎样才算把任务做完整；Host 则解决 Runtime：谁执行 SQL、谁运行 Python、Subagent 怎样协作、Artifact 怎样传递、失败后从哪里恢复。这样的拆法，价值并不在于一定要照搬 QwenPaw-Data 的三个模块，而在于它改变了一个很常见的系统边界：以前被默认属于模型"推理能力"的一部分内容，也开始有机会变成模型之外可管理的软件资产。

分析师积累多年的经验，以前可能散落在 Wiki、SQL 模板、BI 看板、培训文档以及人的脑子里。把这些东西做成 Methodology Layer 后，工程团队就可以开始问一些过去很难问的问题：哪些分析流程应该统一？哪些方法可以跨业务复用？Skill 修改后怎样回归测试？用户反馈什么时候只是一次性需求，什么时候应该沉淀成新的方法版本？QwenPaw-Data 已经进一步设计了 Skill Evolution，但它并没有让一次用户反馈直接修改全局 Skill。线上反馈和历史 Trace 首先形成 Candidate Revision，经过 Review、Evaluation 和 Versioning 后才会成为新的 Skill 版本，并且保留修改原因和回滚信息。方法可以进化，但进化本身也要被治理。

当然，QwenPaw-Data 现在还远不能代表一个已经成熟的企业标准。论文把跨领域 Skill Transfer、更强的人机协同和运行时置信度判断都列在 Future Work 中；公开仓库也明确写着，当前项目主要面向 local-first、single-user 部署，现有 API Key 授权并不是多用户身份和 RBAC 系统，默认 Docker Workspace 也不能被视作 hardened sandbox。资源限制、网络策略和更完整的企业级隔离仍在路线图上。所以现在讨论它，重点不是判断 QwenPaw-Data 是否已经成为企业 Data Agent 的标准答案，而是看清一个边界正在往哪里移动。当 Metric、Schema 和 Tool 已经被做成基础设施之后，QwenPaw-Data 提出的下一步，是把企业"通常怎样分析一个问题"也做成可以编排、验证、版本化和持续维护的系统资产。

---

**参考来源**

- [QwenPaw-Data: Bridging Facts, Methodology, and Execution for Autonomous Enterprise Data Analytics (Technical Report)](https://arxiv.org/abs/2507.13258)
- [QwenPaw-Data GitHub Repository / README](https://github.com/QwenLM/QwenPaw-Data)
- [QwenPaw-Data CHANGELOG](https://github.com/QwenLM/QwenPaw-Data/blob/main/CHANGELOG.md)
