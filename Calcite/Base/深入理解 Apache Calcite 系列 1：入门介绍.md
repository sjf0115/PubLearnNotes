# 深入理解 Apache Calcite 系列 1：入门介绍

> **本篇定位**：这是「深入理解 Apache Calcite」系列的第一篇，也是入门使用 Calcite 的起点。不涉及源码深挖，目标是让你在 30 分钟内建立起对 Calcite 的完整认知地图——**它是什么、能用来做什么、有哪些绕不开的核心概念**。
> **难度**：★ 入门 | **基准版本**：Apache Calcite 1.42.0 | **核心参考**：Calcite 官网文档（Background / Algebra / Adapter）

---

## 1. 从一个真实的痛点说起

假设你在一家公司做数据平台。业务的数据散落在各处：
- 交易数据在 **MySQL**；
- 用户画像由算法团队通过 **REST 接口** 提供；
- 运营同学每天上传一堆 **CSV** 文件到对象存储；
- 埋点日志进了 **Kafka / Elasticsearch**。

某天业务方提了个"简单"需求：**给我一个统一的 SQL 入口，让我能把这几类数据 JOIN 起来一起查。**

你评估了一下要从零自研的工作量：

| 要造的轮子 | 复杂度 | 说明 |
|---|---|---|
| SQL 解析器 Parser | 高 | SELECT/JOIN/子查询/窗口函数/CTE…… SQL 语法之庞大远超直觉 |
| 语义校验 Validator | 高 | 表列名解析、作用域、类型推导、隐式转换、函数重载决议 |
| 查询优化器 Optimizer | 极高 | 谓词下推、列裁剪、JOIN 重排、子查询去关联、基于代价的估算——数据库领域几十年的精华 |
| 执行引擎 | 中 | 单机不难，难在把优化后的计划正确翻译成算子 |
| 多数据源适配 | 中 | 每接一个源都要处理类型映射与语法差异 |

一个团队闷头做半年，大概率只能得到一个"支持简单 SELECT 的玩具"。而 **Apache Calcite 要做的，就是把上面前三个最贵的轮子，做成一个工业级、可插拔、久经生产考验的开源框架直接送给你。** 你只需要做两件事：把你的数据源"注册"进来，把你的执行方式"插"进去。

## 2. Calcite 是什么

先看官方文档（Background 一节）的定义，这段话是理解 Calcite 的钥匙：

> Apache Calcite is a dynamic data management framework. It contains many of the pieces that comprise a typical database management system, but omits some key functions: **storage of data, algorithms to process data, and a repository for storing metadata**.

Apache Calcite 是一个 **动态数据管理框架**。它具备很多典型数据库管理系统的功能，比如SQL解析、SQL校验、SQL查询优化、SQL生成以及数据连接查询等，但 **刻意省略** 了几个关键功能，比如 Calcite 并不存储相关的元数据和基本数据，不完全包含相关处理数据的算法等。正因为“不绑定数据存储”，Calcite 非常适合作为一个中间层，连接上层应用与底层各种数据源或计算引擎，提供统一的 SQL 查询能力。

上述信息量很大，我们拆开看。官网首页把 Calcite 的能力提炼成三大支柱：
- **Standard SQL（标准 SQL）**：工业级的 SQL 解析器、校验器和 JDBC 驱动。
- **Query optimization（查询优化）**：用关系代数表示查询，用规则做变换，用代价模型做优化。
- **Any data, anywhere（任意数据、任意位置）**：连接第三方数据源、浏览元数据，并通过"把计算下推到数据所在地"来优化。

### 2.1 Calcite 是

- 一个工业级的 **SQL 解析器**（支持标准 SQL 及大量方言特性，且语法可扩展）；
- 一个完整的 **SQL 语义校验器**（名字解析、类型系统、函数体系）；
- 一套 **关系代数中间表示（IR）**——所有查询最终都变成一棵关系算子树；
- 两个 **查询优化器**：规则驱动的 `HepPlanner`（RBO）与代价驱动的 `VolcanoPlanner`（CBO），内置数百条优化规则；
- 一个可选的 **单机执行引擎**（基于 Java 代码生成）和一个 **JDBC 服务框架**（子项目 Avatica）。

### 2.2 Calcite 不是

- **不是数据库**：它没有存储层，不管数据放哪、怎么持久化。官方原话是 "Calcite intentionally stays out of the business of storing and processing data"（Calcite 刻意不参与存储和处理数据的生意）。
- **不是分布式计算引擎**：它不做 shuffle、不做资源调度、不管容错。
- **不是开箱即用的查询产品**：它是框架（framework），不是产品（product），需要你做集成开发。

一句话记住它：**Calcite 是一个"没有存储的数据库前半截"**——从 SQL 文本到优化后的执行计划，这一段它全包了；计划之后怎么执行、数据从哪来，留给你插。这个"留白"恰恰是它的设计精髓，也是它能撑起半个大数据生态的原因。官方还有句更形象的表述：*"It is also a perfect foundation for building a database: just add data."*（它也是构建数据库的完美地基：你只需加上数据。）


## 3. Calcite 主要功能

Calcite 的主要功能我们上面其实已经提到了，主要有以下功能：
- SQL 解析
  - Calcite 可以将一条 SQL 语句解析成抽象语法树（AST）。Calcite 会先把它解析成结构化的语法树，后续再基于这棵树做校验和优化。
- SQL 校验
  - 解析完成后，Calcite 会对 SQL 进行合法性检查，主要包括两方面：
    - 语法层面：SQL 写法是否符合规范
    - 语义层面：结合元数据，检查表、字段、函数等是否真实存在
- SQL 查询优化
  - 这是 Calcite 非常核心的部分。
  - 它会把 SQL 转换成关系代数表达式，然后通过一系列优化规则，生成更高效的执行计划。
- SQL 生成
  - 一方面能把优化后的物理计划通过代码生成变成可执行的 Java 程序（自带单机引擎）；另一方面也能把关系代数反向输出（unparse）成符合 MySQL 或 Oracle 等不同数据库方言规则的 SQL 语句。
- 对接多种数据源
  - Calcite 可以通过适配器的方式连接不同的数据源，比如：传统关系型数据库、内存中的数据、文件数据等。
  - 对上层使用者来说，可以用统一的 SQL 方式去查询，而不需要关心底层数据具体存放在哪里、格式是什么。

## 4. Calcite 的应用场景

正因为"前端强、后端留白"，Calcite 的用法远比想象中灵活。以下是几类典型场景：

```mermaid
graph TB
    Calcite["Apache Calcite 框架"] --> S1["场景一 联邦查询引擎"]
    Calcite --> S2["场景二 SQL on Anything"]
    Calcite --> S3["场景三 给其他系统当优化器"]
    Calcite --> S4["场景四 SQL 静态分析"]
    Calcite --> S5["场景五 SQL 方言转换"]
```

**场景一：联邦查询引擎（Federated Query）**
把 MySQL、CSV、Redis、ES 等异构数据源注册到同一个 Calcite 实例下，用户用一条标准 SQL 就能跨源 JOIN、聚合。Calcite 负责解析、校验、优化，甚至能用自带执行引擎跑完。这是最直接、最完整的用法（全链路五个阶段都用上）。

**场景二：SQL-on-Anything（给任意数据加 SQL 能力）**
你有一个自研存储、一个 NoSQL、一个对象存储里的文件……只要写一个 **Adapter** 告诉 Calcite "哪些数据算表、怎么读"，它立刻就能被 SQL 查询。官方的 `example/csv`（CSV Adapter）就是最好的模板。

**场景三：给其他系统当查询优化器**
这是 Calcite 最被广泛采用的姿势。很多成熟引擎自带前端，但优化器不够强，于是外挂 Calcite 的 CBO。**Hive 的 CBO、Flink 的 SQL 层、Drill、Kylin、Phoenix** 等都建立在 Calcite 之上——它们几乎都不使用 Calcite 自带的执行引擎，而是把优化后的计划翻译成自己的物理算子。

**场景四：SQL 静态分析（血缘、审计、风控）**
这是最被低估的用法。Calcite 的**前三个阶段（解析、校验、转关系代数）不需要执行任何数据**，就能拿到一条 SQL 的完整语义结构。因此可以做**列级血缘分析**、SQL 规范校验、权限拦截与改写、变更影响分析。很多团队为此自研正则解析器，走了大弯路——正则方案在列级准确性上会死得很难看。

**场景五：SQL 方言转换 / 迁移**
借助 Calcite 的解析与"反向输出"（RelNode → SQL）能力，可以把一种方言的 SQL 转成另一种方言，用于数据库迁移工具、双跑校验等。

> **一个关键认知**：用 Calcite **不等于**用它的执行引擎，甚至**不等于执行 SQL**。血缘分析、方言转换这类场景只用前几段就停了。理解这一点，你才能看懂为什么那么多不跑 SQL 的系统也在用 Calcite。

### 4.1 谁在用 Calcite

Calcite 最惊人的成绩单是它的"下游用户"。同样是基于 Calcite，各家的裁剪姿势截然不同：

| 项目 | 用了 Calcite 的哪部分 | 说明 |
|---|---|---|
| Apache Flink | 前端 + 优化器 | 执行换成自己的流/批物理算子 |
| Apache Hive | 优化器（CBO） | 自带前端，外挂 Calcite 做代价优化 |
| Apache Drill | 前端 + 优化器 | 分布式执行自己实现 |
| Apache Kylin | 前端 + 优化器 | OLAP  cube 查询 |
| Apache Phoenix | 前端 + 优化器 | HBase 之上的 SQL 层 |
| Apache Beam | SQL 层 | 统一批流 |

看出规律了吗？**执行层几乎没人用 Calcite 自带的**——分布式执行不是它的目标；**优化器是最受欢迎的部件**；**前端三件套是静态分析的金矿**。

下面这张信息图把各主流项目在五阶段上的裁剪姿势做了逐格对比，与上表互为印证：

![](img-calcite-series-introduction-2.png)

## 5. 核心架构：五阶段流水线

Calcite 处理一条 SQL 的主干路径是一条 **五阶段流水线**。请把这张图记下来，它是整个系列的地图，后续每一篇都会回到这里高亮其中一段深入：

```mermaid
graph LR
    SQL["SQL 文本"] --> Parse["一 解析 Parse"]
    Parse --> SqlNode["SqlNode 语法树"]
    SqlNode --> Validate["二 校验 Validate"]
    Validate --> Validated["带语义的 SqlNode"]
    Validated --> Convert["三 转换 SqlToRel"]
    Convert --> RelNode["RelNode 关系代数树"]
    RelNode --> Optimize["四 优化 Optimize"]
    Optimize --> Physical["物理执行计划"]
    Physical --> Execute["五 执行 Execute"]
    Execute --> Result["查询结果"]
```

五个阶段的关键产物：

| 阶段 | 入口 API | 输入 → 输出 | 一句话职责 |
|---|---|---|---|
| ① Parse 解析 | `SqlParser` | String → **SqlNode** | 把文本变成语法树，只管语法不管语义 |
| ② Validate 校验 | `SqlValidator` | SqlNode → SqlNode | 绑定表/列、推导类型、展开 `*`、检查语义合法性 |
| ③ SqlToRel 转换 | `SqlToRelConverter` | SqlNode → **RelNode** | 翻译成关系代数：Filter/Project/Join/Aggregate |
| ④ Optimize 优化 | `HepPlanner` / `VolcanoPlanner` | RelNode → RelNode | 等价变换求更优计划；逻辑算子 → 物理算子 |
| ⑤ Execute 执行 | `EnumerableInterpretable` 等 | RelNode → 结果 | 默认单机代码生成执行；**可整体替换为你自己的引擎** |

下面这张信息图是同一张总图的图解版，标注了每个阶段的输入、输出与中间产物，建议对照阅读：

![](img-calcite-series-introduction-1.png)

两个对整个系列至关重要的设计事实：

- **事实一：每个阶段都能单独使用、任意组合。** `Planner` 接口把 parse/validate/rel/transform 拆成了独立方法。你可以只 parse 不执行（做 SQL 审计），只走到 ③ 就停（做血缘分析），或跳过 ①② 直接用 API 构造 RelNode（程序化生成查询）。
- **事实二：④ 和 ⑤ 之间靠 Convention（约定）解耦。** 优化器输出的物理算子属于哪个"执行体系"是可插拔的：Calcite 自带的叫 `ENUMERABLE`（单机 Java 执行），Flink 有自己的流/批物理算子体系，Drill 有自己的分布式算子体系。优化器只负责"把逻辑树变换成目标体系的物理树"，怎么执行不归它管。

## 6. 重要概念全解

这一节是本篇的重点。Calcite 的概念看似繁多，其实可以分成**四层**来理解。先建立分层地图，再逐个拆解：

```mermaid
graph TB
    subgraph L1["元数据层 描述数据长什么样"]
        Schema["Schema 命名空间"]
        Table["Table 表"]
        Model["Model 模型配置"]
        Adapter["Adapter 适配器"]
    end
    subgraph L2["表示层 描述查询长什么样"]
        SqlNode["SqlNode 语法树"]
        RelNode["RelNode 关系算子树"]
        RexNode["RexNode 行内表达式"]
    end
    subgraph L3["优化层 描述怎么变优"]
        Rule["RelOptRule 规则"]
        Planner["Planner 优化器"]
        Convention["Convention 与 Trait"]
    end
    subgraph L4["执行与服务层 描述怎么跑出结果"]
        Enumerable["Enumerable 迭代执行"]
        Avatica["Avatica JDBC 服务"]
        Dialect["SqlDialect 方言"]
    end
    Schema --> Table
    Adapter --> Schema
    Model --> Adapter
    SqlNode --> RelNode
    RelNode --> RexNode
    RelNode --> Planner
    Rule --> Planner
    Convention --> Planner
    Planner --> Enumerable
    Enumerable --> Avatica
```

### 6.1 元数据层：描述"数据长什么样"

**Schema（模式 / 命名空间）**
Table 和 Function 的命名空间，可类比传统数据库里的 **Database**。Schema 可以嵌套，顶层是 root，自定义 Schema 是 root 的 subSchema。官方 Background 示例中 `rootSchema.add("hr", schema)` 就是把一个名为 `hr` 的子 Schema 挂到根下。

**Table（表）**
数据库里的表。它要描述自己有哪些列、每列什么类型（元数据），还要能提供数据本身。Calcite 用 `getRowType()` 描述结构、用 `scan()` 提供数据。

**Adapter（适配器）**
把某个具体数据源（内存、CSV、JDBC、Redis、MongoDB……）适配成 Calcite 的 Schema + Table 的那套代码。这是接入新数据源的核心工作。官方提供了多个 Adapter 范例，其中 `example/csv` 是学写 Adapter 的最佳教材。

**Model（模型配置）**
用 JSON 文件声明"有哪些 Schema、每个 Schema 用什么工厂创建、默认 Schema 是谁"。连接串 `jdbc:calcite:model=model.json` 就是加载模型文件。当然也可以像例子那样纯代码注册，不用 JSON。

**SchemaFactory（模式工厂）**
在 Model 里通过 `factory` 字段指定，负责根据配置参数创建出 Schema 实例。写自定义 Adapter 时通常要实现它。

### 6.2 表示层：描述"查询长什么样"

**SqlNode（SQL 语法树节点）**
① 解析阶段的产物，是 SQL 文本的树形表示。`SELECT`、`FROM`、`WHERE` 各对应一种 SqlNode。它只反映**语法**，不含语义（不知道表是否存在、列是什么类型）。

**RelNode（关系算子节点）**
③ 转换阶段的产物，也是 Calcite 的**核心 IR（中间表示）**。官方 Algebra 文档开宗明义：*"Relational algebra is at the heart of Calcite. Every query is represented as a tree of relational operators."*（关系代数是 Calcite 的核心，每个查询都表示为一棵关系算子树。）常见的 RelNode 有 `TableScan`（扫描）、`Filter`（过滤）、`Project`（投影）、`Join`（连接）、`Aggregate`（聚合）、`Sort`（排序）。以 `Logical` 开头的（如 `LogicalTableScan`）是逻辑算子，优化后变成物理算子（如 `EnumerableTableScan`）。

一个关键的表示细节：RelNode 里**列用序号 `$N` 引用，而不是列名**。例如官方例子里 `LogicalProject(DEPTNO=[$7], ENAME=[$1])` 表示"取输入的第 7 列当作 DEPTNO、第 1 列当作 ENAME"。理解"关系代数 IR 里没有列名只有序号"，是看懂一切改写与规则的钥匙。

**RexNode（行表达式节点）**
RelNode 描述"算子之间的关系"，RexNode 描述"一行内部的表达式"，是 IR 的另一半。比如 `Filter` 的条件 `age > 18`、`Project` 的计算 `price * 0.9` 都是 RexNode。记忆口诀：**RelNode 管行与行、算子与算子；RexNode 管一行之内的字段运算。**

**RelBuilder（关系代数构建器）**
不写 SQL、直接用 API 拼 RelNode 树的工具。官方 Algebra 文档用它演示：`builder.scan("EMP").project(builder.field("DEPTNO"), builder.field("ENAME")).build()` 就构造出了等价于 `SELECT deptno, ename FROM emp` 的关系树。适合程序化生成查询、规则开发。

### 6.3 优化层：描述"怎么把查询变优"

**RelOptRule（优化规则）**
优化器的最小工作单位。官方定义：*"Planner rules transform expression trees using mathematical identities that preserve semantics."*（规划规则用保持语义的数学恒等式来变换表达式树。）例如"把 Filter 推进 Inner Join 的某一侧"就是一条规则。Calcite 内置数百条规则，你也可以注册自己的规则、算子、代价模型和统计信息。

**Planner（优化器 / 规划器）**
驱动规则、搜索最优计划的引擎。Calcite 提供两种：

- **HepPlanner**：规则驱动（RBO），按顺序启发式地应用规则，快但不看代价；
- **VolcanoPlanner**：代价驱动（CBO），基于 Volcano/Cascades 框架，用代价模型在多个等价计划中搜索最优解。

官方描述优化过程：*"Calcite optimizes queries by repeatedly applying planner rules... A cost model guides the process."*（Calcite 通过反复应用规则来优化查询，代价模型引导整个过程。）

**Convention（约定）与 Trait（特征）**
Trait 是 RelNode 的"物理属性标签"，Convention 是最重要的一种 Trait，表示"这个算子由哪套执行体系来实现"。优化过程本质上就是把逻辑算子（`Convention.NONE`）逐步转换成目标 Convention 的物理算子（如 `EnumerableConvention`）。第 5 节"事实二"说的解耦就靠它。

**Cost Model & Statistics（代价模型与统计信息）**
CBO 判断"哪个计划更优"的依据。统计信息包括表行数、列的选择性、直方图等，代价模型据此估算每个算子的开销。这两者同样是可扩展的。

### 6.4 执行与服务层：描述"怎么跑出结果"

**Enumerable / Enumerator（可枚举 / 迭代器）**
Calcite 自带的单机执行引擎基于 **linq4j**（一个 LINQ 风格的 Java 集合查询库）。`Enumerable` 是数据源句柄，`Enumerator` 是游标式迭代器（`moveNext()` 移动、`current()` 取值）。默认执行引擎会把物理计划编译成 Java 代码，用这套迭代器逐行产出结果。

**Avatica（JDBC 服务框架）**
Calcite 的子项目，提供 JDBC 驱动框架和 wire protocol，让你能把 Calcite 做成一个**远程 JDBC 服务**——客户端用标准 JDBC 连接，服务端用 Calcite 处理。支持本地和远程两种驱动。

**SqlDialect（SQL 方言）**
描述某个数据库/引擎的 SQL 语法风格（标识符引用符、类型名、函数差异等）。它既用于解析（把哪种方言的 SQL 读进来），也用于"反向输出"（把 RelNode 再 unparse 成某种方言的 SQL 字符串），是方言转换场景的基础。

**Lex（词法风格）**
控制标识符大小写、引用符号等词法策略，如 `JAVA`、`MYSQL`、`ORACLE`。官方示例 `info.setProperty("lex", "JAVA")` 就是在设置它。这是新手"表明明注册了却找不到"报错的高频原因。

### 6.5 概念速查表

| 概念 | 层次 | 一句话理解 |
|---|---|---|
| Schema | 元数据 | 命名空间，类比 Database |
| Table | 元数据 | 表，`getRowType` 描述结构、`scan` 提供数据 |
| Adapter | 元数据 | 把某数据源适配成 Schema+Table 的代码 |
| Model | 元数据 | JSON 声明有哪些 Schema、如何创建 |
| SchemaFactory | 元数据 | 按配置创建 Schema 的工厂 |
| SqlNode | 表示 | SQL 语法树，只含语法 |
| RelNode | 表示 | 关系算子树，核心 IR，列用 `$N` 序号 |
| RexNode | 表示 | 行内表达式，IR 的另一半 |
| RelBuilder | 表示 | 不写 SQL 直接拼 RelNode |
| RelOptRule | 优化 | 保持语义的树变换规则 |
| Planner | 优化 | 驱动规则搜索最优计划：HepPlanner/VolcanoPlanner |
| Convention/Trait | 优化 | 物理属性标签，解耦优化与执行 |
| Cost/Statistics | 优化 | CBO 的代价依据 |
| Enumerable/Enumerator | 执行 | linq4j 的迭代执行 |
| Avatica | 服务 | JDBC 服务框架 |
| SqlDialect | 服务 | SQL 方言风格 |
| Lex | 服务 | 词法策略，管大小写与引用符 |

## 7. 模块地图：源码从哪看起

如果你想进一步深入，拉下源码（`git clone https://github.com/apache/calcite && git checkout calcite-1.42.0`）会看到几十个模块。别慌，核心的只有这几个：

| 模块 | 职责 |
|---|---|
| **calcite-core** | 五阶段全部核心：解析、校验、转换、优化、默认执行引擎 |
| **calcite-linq4j** | LINQ 风格的 Java 集合查询库，执行引擎的地基 |
| **calcite-server** | DDL/DML 语法扩展（CREATE TABLE / INSERT），Parser 扩展的官方范例 |
| **calcite-babel** | "巴别塔"超宽容 Parser，一种解析器兼容多方言语法 |
| **avatica**（子项目） | JDBC 驱动框架、wire protocol |
| calcite-csv / file / mongodb / druid / elasticsearch / redis / kafka … | 官方 Adapter 范例，**学写 Adapter 的最佳教材** |

`calcite-core` 内部按流水线阶段分包，和第 5 节的总图一一对应：

```
core/src/main/java/org/apache/calcite/
├── sql/            ← ① SqlNode 家族、SqlParser、SqlOperator、方言(SqlDialect)
│   ├── validate/   ← ② SqlValidatorImpl、Scope、Namespace
│   ├── fun/        ←    函数/操作符定义与类型推导
│   └── type/       ←    类型系统
├── sql2rel/        ← ③ SqlToRelConverter、RelDecorrelator
├── rel/            ←    RelNode 家族（IR 本体）
│   ├── core/       ←    LogicalFilter/Project/Join/Aggregate...
│   ├── rules/      ← ④ 数百条优化规则
│   ├── metadata/   ←    RelMetadataQuery：行数/选择性/列血缘等元数据
│   └── type/       ←    RelDataType（行类型）
├── rex/            ←    RexNode：行内表达式（IR 的另一半）
├── plan/           ← ④ HepPlanner、VolcanoPlanner、RelOptRule、Trait
├── adapter/        ←    Schema/Table 抽象与 JDBC adapter
│   └── enumerable/ ← ⑤ 默认执行引擎（代码生成）
├── prepare/        ←    PlannerImpl：把五阶段串起来的"总装车间"
└── tools/          ←    Frameworks/RelBuilder 等开发者门面
```

读源码建议：**不要从第一行顺读**，而是沿着一条 SQL 的执行路径打断点单步走。生成代码（Parser 由 JavaCC 生成、执行代码由 Janino 生成）看模板不看生成物。

## 8. 选型决策：你的项目该不该用 Calcite

概念和架构都清楚了，最后回答一个现实问题：**我的项目到底该不该引入 Calcite？** 三个问题依次问自己：

**Q1：你需要"自己的 SQL 入口"吗？**（自定义方言 / 函数 / 数据源 / 权限语义）
- 不需要，标准引擎够用 → 直接用 MySQL / Trino / Flink，别引入框架复杂度。
- 需要 → 继续。

**Q2：你需要动到"优化器"这一层吗？**（自定义下推、改写、路由、代价）
- 只需要解析 / 校验 / 分析 SQL（血缘、审计、转换）→ Calcite 几乎是唯一靠谱的开源选择，且只用前三段，集成成本低。
- 需要完整查询能力 → 继续。

**Q3：你的执行形态是什么？**
- 单机、中小数据量汇合（比如联邦查询网关）→ Calcite 全链路（含自带执行引擎）可行，容量边界见第 10 篇。
- 分布式大数据量 → 用 Calcite 前端 + 优化器，执行交给 Flink / Spark / 自有引擎（学 Flink 的裁剪姿势），或评估 Trino 这类成品。

**反面清单——这些情况不要用 Calcite：**
- 只想跑标准 SQL 查标准数据库：成品引擎更省事；
- 团队没有 Java 栈且不愿投入学习曲线：Calcite 的学习曲线真实存在（这也是本系列存在的意义）；
- 需求只是"正则提取 SQL 里的表名"这种粗粒度任务且能接受误差：杀鸡不必用牛刀——但如果要**列级**准确性，正则方案会死得很难看（第 11 篇有错例展示）。

## 9. 小结与阅读路线

本篇要点：

1. Calcite = **SQL 前端 + 关系代数 IR + 可插拔优化器 + 可插拔执行**，不管存储与分布式；官方定义是"动态数据管理框架"。
2. 五阶段流水线（Parse → Validate → SqlToRel → Optimize → Execute）是全系列的地图。
3. 核心概念分四层：**元数据层**、**表示层**、**优化层**、**执行服务层**。
4. 各阶段可独立使用：**不执行 SQL 也能用 Calcite**（血缘 / 审计 / 转换）。
5. 生态繁荣的秘密是 **Convention 解耦**：优化器与执行引擎各自可替换。

按你的目标选择后续阅读路线：

```
入门接入路线：  本篇 → 2 十分钟跑通第一条 SQL → 6 Schema 与 Adapter 体系 → 9 执行引擎 → 10 联邦查询
内核理解路线：  本篇 → 3 SqlParser → 4 SqlValidator → 5 SqlToRelConverter → 关系代数 IR
优化器二开路线：关系代数 IR → 7 规则驱动优化 → 8 代价驱动优化 → 13 物化视图改写
数据平台路线：  本篇 → 关系代数 IR → 11 列级血缘 → 12 数据安全网关
迁移工具路线：  本篇 → 3 → 4 → 14 方言转换
```

**验收自测**（能答上来再往下读）：

1. 官方说 Calcite "省略了三个关键功能"，具体是哪三个？为什么这种"留白"反而是优势？
2. `SqlNode`、`RelNode`、`RexNode` 分别表示什么？在哪几个阶段产生？
3. 为什么说"做列级血缘分析不需要 Calcite 的执行引擎"？会用到五阶段中的哪几段？
4. Hive 和 Flink 都基于 Calcite，各自用了哪几段？差异的本质是什么？

**下一篇预告**：《深入理解 Apache Calcite 系列 2：十分钟跑通第一条 SQL》——搭建贯穿全系列的示例工程，把本篇的悬念拆开：一条 SQL 的五个阶段产物，逐个打印出来看，眼见为实。

---

*本篇核心概念与官方定义均参考 Apache Calcite 官网文档（Background / Algebra / Adapter 章节），基准版本 Apache Calcite 1.42.0。*
