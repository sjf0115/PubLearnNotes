# 深入理解 Apache Calcite（一）：为什么是 Calcite —— 一个"没有存储的数据库"如何撑起半个大数据生态

> **本篇在总图中的位置**：全图鸟瞰。后续每一篇都会回到这张五阶段流水线图，高亮其中一段深入。
> **难度**：★ 入门 | **基准版本**：Apache Calcite 1.42.0 | **阅读时间**：约 20 分钟

---

## 1. 从一个真实的痛点说起

假设你在一家中型互联网公司做数据平台。公司里的数据散落在各处：
- 交易数据在 **MySQL**；
- 用户画像由算法团队通过 **REST 接口** 提供；
- 运营同学每天上传一堆 **CSV** 到对象存储。

现在业务方提了一个"简单"的需求：**给我一个统一的 SQL 入口，让我能把这三类数据 JOIN 起来查。** 你评估了一下自研的工作量：

| 要造的轮子 | 复杂度估算 | 备注 |
|---|---|---|
| SQL 解析器（Parser） | 高 | SELECT/JOIN/子查询/窗口函数/CTE……SQL 语法之庞大远超直觉，MySQL 的 yacc 文件上万行 |
| 语义检查（Validator） | 高 | 表/列名解析、作用域、类型推导、隐式转换、函数重载决议 |
| 查询优化器 | 极高 | 谓词下推、列裁剪、JOIN 重排、子查询去关联、基于统计的代价估算——数据库领域几十年积累的精华 |
| 执行引擎 | 中 | 单机版倒不难，难的是把优化后的计划正确翻译成算子 |
| 各方言适配 | 中 | 每接一个源都要处理类型映射与语法差异 |

一个五人团队做半年，大概率只能得到一个"支持简单 SELECT 的玩具"。而 JOIN 重排做不好、谓词推不下去，查询性能会难看到没法上线。

**这正是 Apache Calcite 要解决的问题：把上面前三个最贵的轮子，做成一个高质量、可插拔、久经生产考验的开源框架，送给你。** 你只需要做两件事：把你的数据源"注册"进来，把你的执行方式"插"进去。

## 2. Calcite 是什么，不是什么

官方对 Calcite 的定义是：**a dynamic data management framework（动态数据管理框架）**。这个说法有点抽象，我们把它拆开：

**Calcite 是：**
- 一个工业级的 **SQL 解析器**（支持标准 SQL 及大量方言特性，可扩展语法）；
- 一个完整的 **SQL 语义校验器**（名字解析、类型系统、函数体系）；
- 一套 **关系代数中间表示（IR）**——所有查询最终都变成一棵关系算子树；
- 两个 **查询优化器**：规则驱动的 HepPlanner（RBO）与代价驱动的 VolcanoPlanner（CBO），内置数百条优化规则；
- 一个可选的 **单机执行引擎**（基于 Java 代码生成）和一个 **JDBC 服务框架**（Avatica）。

**Calcite 不是：**
- **不是数据库**——它没有存储层，不管数据放哪、怎么持久化；
- **不是分布式计算引擎**——它不做 shuffle、不做调度、不管容错；
- **不是开箱即用的查询服务**——它是框架（framework），不是产品（product），需要你做集成开发。

一句话记住它：**Calcite 是一个"没有存储的数据库前半截"**——从 SQL 文本到优化后的执行计划，这一段它全包了；计划之后怎么执行、数据从哪来，留给你插。这个"留白"恰恰是它的设计精髓，也是它能撑起半个大数据生态的原因。

## 3. 开胃菜：30 行代码的联邦查询

先感受一下"留白"插上东西之后的效果。下面这段代码在两个内存表上执行了一条 JOIN + 聚合查询：
```java
// 依赖: org.apache.calcite:calcite-core:1.42.0
Connection conn = DriverManager.getConnection("jdbc:calcite:model=model.json");
ResultSet rs = conn.createStatement().executeQuery(
    "SELECT p.category, SUM(o.amount) AS total "
  + "FROM orders o JOIN products p ON o.product_id = p.id "
  + "GROUP BY p.category ORDER BY total DESC");
while (rs.next()) {
  System.out.println(rs.getString(1) + " = " + rs.getBigDecimal(2));
}
```

`model.json` 里声明了表来自哪里（可以是 CSV、JDBC、你自己的 Java 类）。换成 REST 数据源？只需要换一个 Table 实现类，**SQL、优化器、执行框架一行都不用改**。它是怎么做到的？这条 SQL 在 Calcite 内部经历了什么？——记住这个悬念，第 2 篇我们把每个阶段的中间产物打印出来看。

## 4. 核心架构：五阶段流水线（全系列总图）

Calcite 处理一条 SQL 的主干路径如下。**请把这张图记下来，它是整个系列的地图**：

![](img-calcite-series-introduction-1.png)

五个阶段的关键产物：

| 阶段 | 入口 API | 输入 → 输出 | 一句话职责 |
|---|---|---|---|
| ① Parse | `SqlParser.parseQuery` | String → **SqlNode** | 把文本变成语法树，只管语法不管语义 |
| ② Validate | `SqlValidator.validate` | SqlNode → SqlNode | 绑定表/列、推导类型、展开 `*`、检查语义合法性 |
| ③ SqlToRel | `SqlToRelConverter.convertQuery` | SqlNode → **RelNode** | 翻译成关系代数：Filter/Project/Join/Aggregate |
| ④ Optimize | `HepPlanner` / `VolcanoPlanner` | RelNode → RelNode | 等价变换求更优计划；逻辑算子 → 物理算子 |
| ⑤ Execute | `EnumerableInterpretable` 等 | RelNode → 结果 | 默认单机代码生成执行；**可整体替换为你自己的引擎** |

两个对本系列至关重要的设计事实：
- **事实一：每个阶段都可以单独使用、任意组合。** `Planner` 接口把 parse/validate/rel/transform 拆成了独立方法。你可以只 parse 不执行（做 SQL 审计），只走到 ③ 就停（做血缘分析），或者跳过 ①② 直接用 API 构造 RelNode（程序化生成查询）。**"用 Calcite 不等于用它的执行引擎"，甚至"不等于执行 SQL"。**
- **事实二：④ 和 ⑤ 之间靠 Convention（约定）解耦。** 优化器输出的物理算子属于哪个"执行体系"是可插拔的：Calcite 自带的叫 `ENUMERABLE`（单机 Java 执行），Flink 定义了自己的流/批物理算子体系，Drill 定义了自己的分布式算子体系。优化器只负责"把逻辑树变换成目标体系的物理树"，怎么执行不归它管。

## 5. 生态版图：大家都用了哪一段？

Calcite 最惊人的成绩单是它的"下游用户"。同样是基于 Calcite，各家的裁剪姿势截然不同：

![](img-calcite-series-introduction-2.png)

看出规律了吗？

- **执行层几乎没人用 Calcite 自带的**——分布式执行不是它的目标，各家都有自己的运行时；
- **优化器是最受欢迎的部件**——连 Hive 这种自带完整前端的项目，也要外挂 Calcite 的 CBO；
- **前端三件套（①②③）是"静态分析"的金矿**——不执行任何东西，就能拿到一条 SQL 的完整语义结构。

这也预告了本系列 Part III 的五个生产场景各自"截取"流水线的哪一段：

```
场景                ①Parse  ②Validate  ③SqlToRel  ④Optimize  ⑤Execute
─────────────────────────────────────────────────────────────────────
联邦查询引擎(10)      ✓        ✓          ✓           ✓          ✓  全链路
列级血缘分析(11)      ✓        ✓          ✓           ✗          ✗  只用前三段！
数据安全网关(12)      ✓        ✓          ✓        (改写后交给下游)   拦截+改写
查询加速(13)         ✓        ✓          ✓           ✓          ✓  重优化器
方言转换(14)         ✓        ✓          ✓        (可选)       ✗  前三段+反向unparse
```

**血缘分析和方言转换根本不需要执行 SQL**——这是 Calcite 最被低估的两类生产用法，很多团队为此自研正则解析器，走了大弯路。

## 6. 模块地图与源码导读

拉下源码（`git clone https://github.com/apache/calcite && git checkout calcite-1.42.0`），你会看到几十个模块。别慌，核心的只有这几个：

| 模块 | 职责 | 本系列出场篇目 |
|---|---|---|
| **calcite-core** | 五阶段全部核心：sql/、sql/validate/、sql2rel/、rel/、plan/、adapter/enumerable/ | 3–14 几乎所有篇 |
| **calcite-linq4j** | LINQ 风格的 Java 集合查询库：Enumerable/Enumerator/表达式树，执行引擎的地基 | 9 |
| **calcite-server** | DDL/DML 语法扩展（CREATE TABLE/INSERT），Parser 扩展的官方范例 | 3、11 |
| **calcite-babel** | "巴别塔"超宽容 Parser：一种解析器兼容多方言语法 | 11、14 |
| **avatica**（独立子项目） | JDBC 驱动框架：本地/远程 JDBC、wire protocol | 2、9、10 |
| calcite-csv / file / mongodb / druid / elasticsearch / redis / kafka… | 官方 Adapter 范例与实用适配器，**学写 Adapter 的最佳教材** | 6 |

core 模块内部按流水线阶段分包，和总图一一对应：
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

读源码建议：不要从第一行顺读，**沿着一条 SQL 的执行路径打断点单步走**（第 2 篇给出断点清单）。生成代码（Parser 由 JavaCC 生成、执行代码由 Janino 生成）看模板不看生成物。

## 7. 选型决策：你的项目该不该用 Calcite？

三个问题依次问自己：

**Q1：你需要"自己的 SQL 入口"吗？**（自定义方言/函数/数据源/权限语义）
- 不需要，标准引擎够用 → 直接用 MySQL/Trino/Flink，别引入框架复杂度。
- 需要 → 继续。

**Q2：你需要动到"优化器"这一层吗？**（自定义下推、改写、路由、代价）
- 只需要解析/校验/分析 SQL（血缘、审计、转换）→ Calcite 几乎是唯一靠谱的开源选择，且只用前三段，集成成本低。
- 需要完整查询能力 → 继续。

**Q3：你的执行形态是什么？**
- 单机、中小数据量汇合（比如联邦查询网关）→ Calcite 全链路（含自带执行引擎）可行，见第 10 篇容量边界。
- 分布式大数据量 → 用 Calcite 前端+优化器，执行交给 Flink/Spark/自有引擎（学 Flink 的裁剪姿势），或评估 Trino 这类成品。

反面清单——这些情况 **不要** 用 Calcite：
- 只想跑标准 SQL 查标准数据库：成品引擎更省事；
- 团队没有 Java 栈且不愿投入学习曲线：Calcite 的学习曲线真实存在（这也是本系列存在的意义）；
- 需求只是"正则提取 SQL 里的表名"这种粗粒度任务且能接受误差：杀鸡不必用牛刀——但如果要**列级**准确性，正则方案会死得很难看（第 11 篇有错例展示）。

## 8. 小结与阅读路线

本篇要点：
1. Calcite = SQL 前端 + 关系代数 IR + 可插拔优化器 + 可插拔执行，**不管存储与分布式**；
2. 五阶段流水线（Parse→Validate→SqlToRel→Optimize→Execute）是全系列的地图；
3. 各阶段可独立使用：**不执行 SQL 也能用 Calcite**（血缘/审计/转换）；
4. 生态繁荣的秘密是 Convention 解耦：优化器与执行引擎各自可替换。

按你的目标选择路线：

```
入门接入路线：  1 → 2 → 6 → 9 → 10       （能接入、能写 Adapter、能上联邦引擎）
内核理解路线：  1 → 2 → 3 → 4 → 5         （前端全链路）
优化器二开路线：5 → 7 → 8 → 13            （需先懂 IR）
数据平台路线：  2 → 5 → 11 → 12           （血缘+安全，可跳过优化器深水区）
迁移工具路线：  2 → 3 → 4 → 14            （方言转换）
```

**验收自测**（能答上来再往下读）：

1. Hive 和 Flink 都基于 Calcite，它们各自用了五阶段中的哪几段？差异的本质是什么？
2. 为什么说"做列级血缘分析不需要 Calcite 的执行引擎"？需要用到哪些阶段的产物？
3. 你的系统要支持一种私有 SQL 方言并下推到自研存储，应该替换/扩展五阶段中的哪些环节？

**下一篇预告**：《十分钟跑通第一条 SQL》——搭建贯穿全系列的示例工程，把本篇的悬念拆开：一条 SQL 的五个阶段产物，我们逐个打印出来看。

---

*系列基准版本：Apache Calcite 1.42.0（2026-05-31 发布）。源码引用均以 `calcite-1.42.0` tag 为准。*
