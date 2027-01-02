---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/"
sourceTitle: "Apache Ossie (incubating): The new name for Open Semantic Interchange"
sourceAuthor: "elise (Dremio Blog，原发于 Apache Ossie 官方博客)"
publishedAt: "2026-07-13"
translated: true
---

*Apache Ossie 目前正在 Apache 软件基金会（ASF）接受孵化。* 如果你一直在关注 Open Semantic Interchange 项目，那个面向语义层与本体的开放规范，有个重要更新。该项目以新名字被接纳进 Apache 孵化器，叫 **Apache Ossie (Incubating)**。

规范、社区和使命都没有改变，但名称、治理归属和长期发展方向发生了变化。

## 1. 为什么要改名？

你可能知道这个项目叫 Open Semantic Interchange，简称 OSI。社区再为孵化做准备，这也是项目开源历程中的下一步，社区决定将项目重命名为 **Ossie**，来避免与开源生态中其他共用 OSI 缩写的项目混淆。

吉祥物是一只袋鼠，它在数据技术栈中的各个系统之间蹦跳穿梭时，会把语义元数据装在育儿袋里。

今后：
- 项目名为 **Apache Ossie (Incubating)**；
- 以 "OSI" 作为项目名称的引用属于历史称谓；
- 定义指标、维度和关联关系的规范以及基于 YAML 的格式 **保持不变**；

如果你此前已经基于 Open Semantic Interchange 进行开发，不会有任何东西改变。只是名称变了，但规范没有变。

## 2. Ossie 是什么？

Ossie 是一项同时面向语义层和本体的开放规范。它定义了一种厂商中立的格式，用于表达业务指标、维度及其关联关系，也用来表达更广泛的业务概念与规则。它允许任何工具 —— 无论是 BI 平台、查询引擎还是 AI Agent —— 都能在 **不丢失含义** 的前提下消费和产出语义定义。

它解决的问题很直白：同一个业务概念（比如"月活跃用户"）在一个公司的 CRM、数仓和 BI 工具中，常常存在不一致的定义。当人类分析师或 AI Agent 执行查询时，不应该也不需要猜测哪个定义才是正确的。Ossie 提供了一种共享的、机器可读的格式，不只是编码数据，还有编码数据背后的 **意图与业务含义**。

## 3. 为什么选择 Apache 软件基金会？

将 Ossie 引入 Apache 软件基金会孵化，可确保它始终是一项没有单一控制实体的开放标准。鉴于 Ossie 的目标是实现语义数据的全行业标准化，确保其拥有厂商中立的运行基础至关重要。

在孵化期间，Ossie 采用公开邮件列表、基于 GitHub 的开发方式、规范变更走正式的讨论与投票流程，committer 身份通过贡献获得，而非由雇主归属决定。请注意，作为此次迁移的一部分，所有引用 Open Semantic Interchange 的邮件列表都将停用；社区成员应改用下方链接提供的 ASF 项目资源。

## 4. Ossie 背后的社区

Ossie 并非从单一公司项目起步，目前也不是由单一公司治理。自仓库于 2025 年 11 月开放以来：
- 来自 Snowflake、Dremio、Salesforce、Databricks、dbt Labs、RelationalAI、GoodData 和 Honeydew 的贡献者，已提交超过 100 次提交和 35 个已合并的 Pull Request。
- - 参与联盟已从 17 家启动合作伙伴增长至 [Ecosystem](https://ossie.apache.org/ecosystem/) 所示的规模。
- 三个工作组（Metric Language、Catalog 和 Ontology）设有专门负责人、会议和公开沟通渠道。
- 包括 Ossie 到 dbt Semantic Layer 转换器以及 Apache Polaris™ 转换器在内的实现已经合并。

## 5. 接下来做什么

Snowflake 是 Open Semantic Interchange 的创始组织之一。随着项目在 ASF 治理下发展，我们将继续作为 Apache Ossie 的活跃贡献者。与所有 Apache 项目一样，发展方向将由社区共同决定。Ossie 有一份[路线图](https://github.com/apache/ossie/blob/main/ROADMAP.md)。我们对以下几个方向感到兴奋，并希望与社区一起贡献提案：
- 增强规范的表达能力，以满足真实企业模型的需求，包括表达式语言规范、高级指标逻辑、窗口函数和复杂关联关系。
- 为更多平台和框架构建转换器，使采用 Ossie 不需要拆除已有系统。
- 制定可由任意引擎支持的标准化语义查询规范。
- 与 Apache Polaris 集成，使语义模型能够直接从目录中被发现。

以上内容都不是预先确定的。它们将与项目中的其他事项一样，经过相同的公开讨论和投票流程。

## 6. 参与进来

作为孵化的一部分，Ossie 正在迁移至 ASF 基础设施。无论你正在构建 AI Agent、BI 工具，还是需要理解业务上下文的查询引擎，Ossie 都是一个致力于让你不必独自解决语义互操作问题的社区。
- **[查看仓库](https://github.com/apache/ossie)** — 浏览规范、提 PR、贡献代码
- **[发起讨论](https://github.com/apache/ossie/discussions)** — 分享想法、提议特性、提问
- **[加入 Slack](https://join.slack.com/t/apache-ossie/shared_invite/zt-42zw4rflt-Gpve8_NFJq7AsdAQTY~SCg)** — 与贡献者直接交流
- **[订阅 dev@](mailto:dev-subscribe@ossie.apache.org)** — 主要的开发与社区讨论列表

> 本文原发布于 [Apache Ossie 官方博客](https://ossie.apache.org/updates/ossie-enters-apache-incubator/#get-involved)。