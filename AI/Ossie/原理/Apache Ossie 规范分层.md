> 译文来源：Apache Ossie 官方仓库 `core-spec/spec_layers.md`（英文）· 译于 2026-12-19
> 原文地址：https://github.com/apache/ossie/blob/main/core-spec/spec_layers.md
> 译法：简体中文 · 精翻 · 技术读者 · 直译风格，结构与措辞尽量忠于原文。

# Ossie 规范分层

**状态：** 陈述性 / 架构总览（草案）。
**贡献者：** Justin Talbot、Will Pugh、Chris Eubank。

---

## 概述

本文档是一份陈述性的架构总览。它描述各 Ossie 规范如何彼此契合，并链接到每一层的规范。它本身并不定义规范性（normative）要求；那些要求写在各层的规范之中。

Ossie 划分为四个规范层，每一层解决一个不同的关注点：

| 层 | 名称 | 角色 |
|-------|------|------|
| 1 | 模型定义 | 模型定义：Ossie 模型格式，以及其中使用的表达式语言 |
| 2 | 关系型查询接口 | 查询接口：SQL 原生、无重复的度量求值、完整的 SQL 不变式 |
| 3 | 宽表查询接口 | 查询接口：声明式扁平对象查询、启发式 JOIN 解析 |
| 4 | 本体 | 本体工作流：更高层的语义与知识图谱概念 |

第 1 层定义一个 Ossie 模型 *是什么* ——模型格式，以及作者用来撰写它的表达式语言。第 2 层和第 3 层是坐落于已部署模型之上的查询接口；二者的差别在于对消费者所要求的 SQL 知识的多少。第 4 层是一条独立的工作流，涵盖 SQL 无法自然表达的本体论概念。

每一层都可独立采用。第 2 层与第 3 层可以组合：宽表查询（第 3 层）的含义由等价的 SQL 度量查询（第 2 层）定义，因此正确性保证得以贯通。

---

## 各层

### 第 1 层 —— 模型定义

第 1 层定义一个 Ossie 模型*是什么*。它涵盖两项相关的规范：

**模型格式**（[`spec.md`](spec.md)）：Ossie 模型文件的结构——数据集（datasets）、关系（relationships）、字段（fields）与度量（metrics）。这就是交换格式：允许语义模型定义在各工具之间迁移的公共 schema。

**表达式语言**（[`expression_language.md`](expression_language.md)）：用于在模型文件中撰写度量定义、计算字段与过滤谓词的、可移植的 SQL 表达式子集。第 1 层确立如下保证：**Ossie 模型中的表达式在任何相符（conforming）引擎上求值结果一致。** 一次撰写的模型可以部署到任何地方，而无需重写其表达式。

二者共同定义了 Ossie 的撰写层（authoring layer）。第 1 层是模型*定义*层面的关注点，而非查询层面的关注点。它并不规定消费者针对已部署模型所使用的查询语言——那是留给第 2 层和第 3 层各自决定的事。

在单个关系（relation）之上，第 1 层表达式的含义等同于等价 SQL 表达式的含义。第 1 层并不定义表达式如何跨含多个数据集的模型求值；那由第 2 层和第 3 层定义。

### 第 2 层 —— 关系型查询接口

第 2 层是针对 Ossie 模型的 SQL 原生查询接口。它的查询语言是第 1 层表达式语言，再扩展以 SQL 的关系型构造：JOIN、GROUP BY、过滤、CTE、排序等。在此之上，它加入一小组针对度量的扩展：一种度量列类型、一种在查询内定义度量的方式，以及用于求值某个度量的 `AGG()` 函数。

第 2 层确立如下保证：**无论以何种方式查询，度量都在不产生重复的情况下被求值。** 通过此接口查询度量时，fan-out（扇出）与 chasm-trap（深渊陷阱）错误都不会发生。模型的数据集以 SQL 关系的形式暴露；消费者用普通 SQL 查询它们，以 `AGG()` 取代原始聚合。

本层保留完整的 SQL 不变式。生成 SQL、在 notebook 中嵌入 SQL、或构建于关系代数之上的工具，都可以使用第 2 层而不放弃任何 SQL 保证。

**规范：** [`relational_semantics.md`](relational_semantics.md)

### 第 3 层 —— 宽表查询接口

第 3 层是针对 Ossie 模型的声明式查询接口。它把一个多表模型作为单个扁平对象（flat object）暴露。消费者指定维度、度量与一个过滤条件；本层负责解析出应当 JOIN 哪些数据集、以何种顺序、以及使用何种 JOIN 类型。消费者无需生成任何 SQL。

此接口以显式的查询控制换取简洁，使其适用于临时取数用户（ad-hoc users）、AI Agent，以及没有自带数据模型的 BI 工具。度量的正确性继承自第 2 层：宽表查询被定义为等价于一个 SQL 度量查询（附带启发式的 JOIN 与过滤选择），因此同样的无重复求值保证依然成立。第 2 层与第 3 层查询的是同一个模型，因此第 3 层无法表达的一个问题，可以在不改动模型的情况下于第 2 层得到解答。

**规范：** [`wide_table_semantics.md`](wide_table_semantics.md)

### 第 4 层 —— 本体

第 4 层涵盖更高层的语义概念——实体、关系，以及 SQL 无法自然表示的知识图谱构造。它由 Ossie 本体工作组（`#ossie-ontology-wg`）定义，是与第 2、3 层查询接口相独立的一条工作流。

**规范：** [`../ontology/ontology.md`](../ontology/ontology.md)

---

## 组合

第 2 层与第 3 层可以组合：宽表（第 3 层）查询的含义，由一个等价的 SQL 度量（第 2 层）查询定义，附带启发式的 JOIN 与过滤选择。这意味着正确性保证从第 2 层贯穿至第 3 层——使用声明式接口的消费者，与直接撰写 SQL 的消费者，获得同样的无重复度量求值。

第 2 层是第 3 层的语义目标（semantic target），而非必需的执行路径。一个实现不必把第 3 层查询翻译为第 2 层 SQL 文本；它只需返回与等价第 2 层查询相同的结果。

提供方（Providers）可以支持其中一个查询接口层，或两者都支持，并处于不同的合规级别。分层模型使部分采用（partial adoption）依然自洽：一个只需要 SQL 度量的工具可以采用第 2 层，而不承担第 3 层的宽表 JOIN 语义。

---

## 背景与已有工作

分层方案由 Justin Talbot 在 [*OSI Layered Query Interface*](https://docs.google.com/document/d/1FOtRNBu6UqA2yeOwUa4jt1r2v45BWQJqS5_BTk34a1c/edit)（2026 年 5 月）中提出，并由 Will Pugh 在 [*Proposed Semantics Priorities*](https://docs.google.com/document/d/1EgG5vOlJSubm01S1AGMJ4MKcMcjxBhJHenGKWMr849E/edit)（2026 年 8 月）中完善。Will 的文档引入了四层框架（新增了本体层），澄清了宽表接口与 SQL 相符接口之间的关系，并提出了一份跨层定义语义的优先级排序。

支撑第 2 层的度量模型，根基于 Hyde 与 Fremlin 的 [*Measures in SQL*](https://doi.org/10.48550/arXiv.2406.00251)（arXiv:2406.00251）。

### 邮件列表讨论

以下 `dev@ossie.apache.org` 邮件线程追溯了分层模型如何形成并收敛：

- **[Ossie Foundational Semantics](https://lists.apache.org/thread/qo2fx0hl0cvlzn9q1ob9z7v7g81syj88)**（Will Pugh，2026 年 7 月）。Will 提出了一份涵盖宽表查询接口的基础语义规范（PR #246），并向社区征求反馈以及通往参考实现的路径。

- **[[DISCUSS] PRs #246 (Foundational Semantics) and #237 (Compliance Suite)](https://lists.apache.org/thread/mqlbbb4ndhb0qo9sf2yn60fb9tlzv59t)**（Justin Talbot 与 Chris Eubank，2026 年 8 月）。提出了如下担忧：PR #246 把规范性的正确性保证（无重复聚合）与带倾向性的选择（JOIN 路径、过滤传播、JOIN 类型）捆绑在一起，使得对 BI 厂商而言采用与否变成全有或全无（all-or-nothing）。主张把两者分离为不同的层。

- **[[DISCUSS] SQL with measures as the Ossie BI / semantic layer interface](https://lists.apache.org/thread/0td2v8n2llqxyqw0r6w51fkt8klp8x5w)**（Chris Eubank，2026 年 8 月）与 **[[DISCUSS] Ossie BI / semantic layer interface based on SQL with measures](https://lists.apache.org/thread/q95or2395khvs21nzmwkmwy1vpdgjy87)**（Justin Talbot，2026 年 8 月）。提出把带度量的 SQL（*Measures in SQL* 模型）作为宽表接口之下一个更低的、SQL 原生的层，让精通 SQL 的 BI 工具无需承担多表 JOIN 语义即可采用 Ossie。

- **[[DISCUSS] Relational Query Interface spec (core-spec)](https://lists.apache.org/thread/b3nty67729wm5vc3ylnp8phgtxl90n4t)**（Justin Talbot，2026 年 9 月）。宣布了 PR #354，即第 2 层规范。

- **[[DISCUSS] Landing Ossie semantics and compliance suites](https://lists.apache.org/thread/1jhvnw8vg5fgtct347t62ycc2zkrox6l)**（Chris Eubank，2026 年 9 月）。总结了收敛过程：工作组讨论最终确立了混合的分层模型，第 3 层（PR #246）与第 2 层（PR #354）作为两份独立的规范都构建于第 1 层之上，且第 3 层的输出可以用第 2 层的原语来表达。
