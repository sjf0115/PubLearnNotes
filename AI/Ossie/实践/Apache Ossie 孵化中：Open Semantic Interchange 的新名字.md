---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/"
sourceTitle: "Apache Ossie (incubating): The new name for Open Semantic Interchange"
sourceAuthor: "elise (Dremio Blog，原发于 Apache Ossie 官方博客)"
publishedAt: "2026-07-13"
translated: true
---

# Apache Ossie（孵化中）：Open Semantic Interchange 改名了

*Apache Ossie 目前正在 Apache 软件基金会（ASF）接受孵化。*

如果你一直在关注 Open Semantic Interchange 项目——那个面向语义层与本体的开放规范——有个重要更新：该项目已以新名字被接纳进 Apache 孵化器，叫 **Apache Ossie (Incubating)**。

规范、社区和使命都没变，但名字、治理归属和长期发展轨迹变了。

## 为什么要改名？

你可能知道这个项目叫 Open Semantic Interchange，缩写 OSI。在为孵化——这个项目开源旅程的下一站——做准备时，社区决定把项目改名为 "Ossie"，以避免与开源生态里其他同样使用 OSI 缩写的项目产生混淆。

吉祥物是一只袋鼠，育儿袋里装着语义元数据，在数据栈的各个系统之间蹦跳穿梭。

往后：

- 项目名为 **Apache Ossie (Incubating)**；
- 把 "OSI" 当项目名使用的提法仅作历史保留；
- 规范，以及那套基于 YAML 的指标、维度、关系定义格式，**保持不变**。

如果你一直在 Open Semantic Interchange 上做建设，什么都不会坏。名字改了，规范没改。

## Ossie 是什么？

Ossie 是一份同时覆盖语义层与本体的开放规范。它定义了一种厂商中立（vendor-neutral）的格式，用来表达业务指标、维度及其关系，也用来表达更广泛的业务概念与规则。它让任何工具——无论是 BI 平台、查询引擎还是 AI 智能体——都能在**不丢失含义**的前提下消费和产出语义定义。

它解决的问题很直白：同一个业务概念（比如"月活跃用户"）在一个组织的 CRM、数仓和 BI 工具里常常定义得不一致。当人类分析师或 AI 智能体跑一条查询时，他不应该去猜哪个定义才是对的。Ossie 提供一份共享的、机器可读的格式，编码的不只是数据，还有数据背后的**意图与业务含义**。

## 为什么选择 Apache 软件基金会？

在 ASF 孵化 Ossie，能确保它保持为一个没有单一控制方的开放标准。既然 Ossie 的目标是为语义数据提供全行业的标准化，一块厂商中立的操作阵地就至关重要。

孵化期间，Ossie 的运作方式是：公开的邮件列表、基于 GitHub 的开发、规范变更走正式的讨论与投票流程、committer 身份凭贡献赢得而非凭雇主头衔。注意，作为过渡的一部分，所有指向 Open Semantic Interchange 的旧邮件列表都将退役，社区成员应改用下文链接的 ASF 项目资源。

## Ossie 背后的社区

Ossie 从起步就不是单公司项目，如今也确实不按单公司治理。自 2025 年 11 月仓库开放以来：

- 来自 Snowflake、Dremio、Salesforce、Databricks、dbt Labs、RelationalAI、GoodData 和 Honeydew 贡献者的 **100 多次提交、35 个已合并 PR** 已落入主干；
- 参与阵营从 **17 家创始伙伴扩展到 [50 多家组织](https://ossie.apache.org/#get-involved)**；
- 三个工作组（Metric Language、Catalog、Ontology）各有专职负责人、例会和公开频道；
- 实现侧已有 Ossie 到 dbt Semantic Layer 的转换器、以及一个 Apache Polaris™ 转换器完成合并。

## 接下来做什么

Snowflake 是 Open Semantic Interchange 的创始组织之一，项目转入 ASF 治理后，我们会继续作为活跃贡献者参与 Apache Ossie。

和所有 Apache 项目一样，方向由社区共同决定。Ossie 有一份[潜力满满的路线图](https://github.com/apache/ossie/blob/main/ROADMAP.md)，其中几个方向让我们格外兴奋，也期待与社区协作提交提案：

- 深化规范的表达力，以满足真实企业模型的需求，包括表达式语言规范、高级指标逻辑、窗口函数和复杂关系；
- 为更多平台和框架构建转换器，让采纳 Ossie 不必推倒你已有的东西；
- 一份任何引擎都能支持的标准化语义查询规范；
- 与 Apache Polaris 集成，让语义模型可以直接从 catalog 被发现。

这一切都不是内定的。它们会和项目里的一切一样，走同一套公开讨论与投票流程。

## 参与进来

Ossie 正在作为孵化的组成部分迁移到 ASF 基础设施上。无论你是在做 AI 智能体、BI 工具，还是需要理解业务上下文的查询引擎，Ossie 就是那个努力让你不必独自死磕语义互操作性的社区。

- **[查看仓库](https://github.com/apache/ossie)** — 浏览规范、提 PR、贡献代码
- **[发起讨论](https://github.com/apache/ossie/discussions)** — 分享想法、提议特性、提问
- **[加入 Slack](https://join.slack.com/t/apache-ossie/shared_invite/zt-42zw4rflt-Gpve8_NFJq7AsdAQTY~SCg)** — 与贡献者直接交流
- **[订阅 dev@](mailto:dev-subscribe@ossie.apache.org)** — 主要的开发与社区讨论列表

> 本文原发布于 [Apache Ossie 官方博客](https://ossie.apache.org/updates/ossie-enters-apache-incubator/#get-involved)。
