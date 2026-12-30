# 深入理解 Apache Calcite（十三）：场景四 · 智能查询加速 —— 物化视图改写、预计算路由与多级缓存

> **本篇在总图中的位置**：④ Optimize 的高级应用——优化器不只是"下推+重排"，还能把查询"偷换"到预计算结果上。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **场景篇模板**：原理 → 机制走读 → Step-by-Step → 一致性 → 命中率运营

---

## 1. 生产背景与加速原理总览

**背景**：报表平台 80% 查询是"同一张订单大宽表的不同维度聚合"——按天/按周/按品类/按大区，WHERE 条件各异。直查明细表每次扫千万行，慢且贵。Kylin/QuickBI 加速的本质：**预计算常用聚合，让优化器自动把明细查询改写到预计算结果上**——用户 SQL 一字不改，透明命中。

Calcite 内置了这套机制的开源实现：**materialized view rewriting**（物化视图改写）与 **Lattice**（星型模型自动聚合路由）。本篇把它做成报表平台的三级加速底座。

**两种加速范式**：

| 范式 | 原理 | 泛化能力 | 实现复杂度 |
|---|---|---|---|
| **结果缓存** | SQL+参数指纹 → 缓存结果集 | 弱：SQL 文本/参数变即 miss | 低 |
| **查询改写** | 逻辑等价替换：明细查询 → 预计算表查询 | **强：不同 WHERE/GROUP BY 也能命中（上卷/补偿过滤）** | 高（Calcite 已内置） |

生产两者叠加：缓存挡"完全相同的重复查询"，改写挡"形态不同但语义可归约的查询"。本篇主讲改写（Calcite 的独特价值），缓存作为第一级路由。

## 2. 核心机制走读：RelOptMaterialization 与 SubstitutionVisitor

### 2.1 注册与触发

```java
// 物化视图定义：一条 SQL（其结果已预计算落盘为某张表）
// 1.42.0 实测构造器签名：(tableRel, queryRel, starRelOptTable, qualifiedTableName)
RelOptMaterialization mv = new RelOptMaterialization(
    mvTableRel,          // 预计算结果表的 RelNode（TableScan on mv_table）
    mvQueryRel,          // MV 定义查询的 RelNode（SELECT ... GROUP BY day, category）
    null,                // starRelOptTable（非星型 MV 传 null）
    ImmutableList.of("DEMO", "MV1_TABLE"));  // qualifiedTableName（限定名列表）
// 注册到 RelOptPlanner（注意：tools.Planner 门面无此方法，须拿到底层 planner）
relOptPlanner.addMaterialization(mv);
```

两个实测要点：

- **`addMaterialization` 在 `RelOptPlanner` 接口上**（VolcanoPlanner/HepPlanner 均实现），不在 `tools.Planner` 门面。经 Frameworks 流水线时，从 `rel.getCluster().getPlanner()` 取底层 planner 注册；或走 model.json `materializations` 声明式注册（第 6 篇）。
- 构造器第 3 参是 `RelOptTable starRelOptTable`（星型模型用），第 4 参是 `List<String> qualifiedTableName`——**不是"分区列"**（老博客常见误传）。

优化时 `MaterializedViewRule` 家族（`rel/rules/materialize/`，含 MaterializedViewProjectAggregateRule / MaterializedViewFilterScanRule 等，Hep/Volcano 均可挂）触发：把**用户查询的 RelNode** 与**每个 MV 定义查询的 RelNode** 做匹配——`SubstitutionVisitor`（`plan/SubstitutionVisitor.java`）自底向上尝试"用 MV 的 Scan 替换用户查询的子树"。

### 2.2 SubstitutionVisitor：算子替换匹配

核心思想：**如果用户查询的某个子树与 MV 定义查询"结构匹配且语义可补偿"，就把该子树替换为 MV 表扫描 + 补偿算子**。

```
用户查询:  Aggregate(month, SUM(amount)) ─ Filter(region='华东') ─ Join(orders, products)
MV 定义:   Aggregate(day, category, SUM(amount), COUNT(*)) ─ Join(orders, products)

匹配过程（自底向上）:
  1. Join 子树匹配 ✔（同表同条件）
  2. MV 的 Aggregate 输出 (day, category, sum, count) 能否"导出"用户需要的 (month, sum)？
     - month = 上卷(day) ✔（day→month 是函数依赖，需日期函数支持）
     - SUM(amount) = 上卷(MV 的 sum) ✔（SUM 可上卷：SUM of SUMs）
     - region='华东' 过滤：MV 无 region 维度 → 不可补偿 ✘（除非 MV 含 region）
  3. 若 MV 含 region 维度：Filter(region='华东') 可在 MV Scan 之上补偿 ✔
  替换结果: Aggregate(month, SUM(sum)) ─ Filter(region='华东') ─ TableScan(mv_table)
```

### 2.3 命中条件精读（"为什么我的查询没命中"的答案全在这）

| 条件 | 规则 | 不命中例 |
|---|---|---|
| **Join 图匹配** | 用户查询的 Join 子树须与 MV 定义的 Join 子树匹配（同表、同连接条件；用户多 Join 的表若 MV 没有→不匹配） | MV 只含 orders，用户 JOIN 了 users |
| **谓词蕴含** | 用户 WHERE 须比 MV WHERE **更严或相等**（MV 已过滤的范围，用户不能查超出）；更严的部分在 MV Scan 上补偿过滤 | MV WHERE amount>0，用户查 amount>-100（超出 MV 范围） |
| **分组上卷** | MV 分组列 ⊇ 用户分组列（或用户分组列是 MV 分组列的函数依赖，如 day→month） | MV 按 category 聚合，用户按 user_id 聚合（更细，不可上卷） |
| **聚合可上卷** | SUM/COUNT/MIN/MAX 可上卷；**AVG 不可直接上卷**（需 MV 存 SUM+COUNT，查询侧 SUM(sum)/SUM(count) 重算）；**COUNT(DISTINCT x) 不可上卷**（不同分组的 distinct 值可能重叠） | MV 存 AVG(amount)，用户按月 AVG → 错误结果（平均的平均≠总平均） |
| **投影可导出** | 用户 SELECT 的每列须能从 MV 输出列导出（直传/上卷/表达式） | 用户 SELECT amount（明细列），MV 只有聚合值 |

**AVG 陷阱的完整论证**（生产事故高发区）：

```
MV: 按 day 存 AVG(amount) = [day1: 100, day2: 200]
用户: 按月 AVG(amount)
错误改写: AVG(MV.avg) = (100+200)/2 = 150
正确结果: 若 day1 有 1 行 amount=100，day2 有 9 行 amount=200 → 总平均 = (100+1800)/10 = 190
```

**平均的平均 ≠ 总平均**（权重不同）。正确做法：MV 定义存 `SUM(amount) AS s, COUNT(*) AS c`，改写后用户 AVG = `SUM(s)/SUM(c)`。Calcite 的 `MaterializedViewRule` 对 AVG 的处理：**默认不匹配含 AVG 的 MV**（保守安全）；AVG→SUM/COUNT 的拆解由 `CoreRules.AGGREGATE_REDUCE_FUNCTIONS`（AggregateReduceFunctionsRule，实测存在）完成——生产编排里先跑该规则把 AVG 拆成 SUM+COUNT，再让 MV 改写匹配（版本间行为有差异，**上线前必须用数据级测试验证你的版本行为**）。

**COUNT(DISTINCT) 不可上卷**：day1 的 distinct users={A,B}，day2={B,C}，按月 distinct={A,B,C}=3，但 SUM(各天 distinct count)=2+2=4≠3。MV 若存 COUNT(DISTINCT user_id) 按天，按月查询不可命中——**要么 MV 存明细 distinct 集合（HLL 近似），要么该查询回明细**。

## 3. Step 1：物化视图注册

```java
package com.example.calcite.accel;

public class MvRegistry {
  public static void register(Planner planner, SchemaPlus root) throws Exception {
    // MV1: 订单宽表按 (day, category, region) 预聚合
    // 预计算表 MV1_TABLE 已由离线任务落盘（Spark/Flink 每日跑 MV 定义 SQL）
    String mvSql =
        "SELECT o.ORDER_DATE AS DAY, p.CATEGORY, u.REGION, "
      + "       SUM(o.AMOUNT) AS S, COUNT(*) AS C "
      + "FROM ORDERS o JOIN PRODUCTS p ON o.PRODUCT_ID=p.ID "
      + "JOIN USERS u ON o.USER_ID=u.ID "
      + "GROUP BY o.ORDER_DATE, p.CATEGORY, u.REGION";

    FrameworkConfig cfg = ...;   // 含 MV1_TABLE 的 schema
    Planner mvPlanner = Frameworks.getPlanner(cfg);
    RelNode mvQuery = mvPlanner.rel(mvPlanner.validate(mvPlanner.parse(mvSql))).rel;
    RelNode mvTable = RelBuilder.create(cfg).scan("MV1_TABLE").build();

    // 注册到底层 RelOptPlanner（1.42.0 实测签名）
    mvQuery.getCluster().getPlanner().addMaterialization(
        new RelOptMaterialization(mvTable, mvQuery, null,
            ImmutableList.of("DEMO", "MV1_TABLE")));
  }
}
```

**MV 表可以是真表（预计算落盘）也可以是内存聚合表**（第 2 篇 MemoryTable 装预计算结果，开发期免离线任务）。生产是真表 + 离线刷新管道（第 7 节一致性）。

model.json 声明式注册（`materializations` 数组）亦可，代码注册更灵活（动态增删 MV）。

## 4. Step 2：四类查询命中演示（订单宽表三级加速）

数据：orders 千万行级（测试用内存/CSV 模拟），MV1_TABLE 按 (day, category, region) 聚合后千行级。

| 查询 | SQL 形态 | 命中类型 | 改写后 plan 要点 |
|---|---|---|---|
| Q1 精确命中 | `SELECT DAY, CATEGORY, SUM(AMOUNT) FROM 宽表 GROUP BY DAY, CATEGORY`（region 无过滤） | 精确（分组列 ⊇，聚合可上卷 SUM of S） | `Aggregate(DAY,CATEGORY,SUM(S)) ─ TableScan(MV1_TABLE)` |
| Q2 上卷命中 | `SELECT CATEGORY, SUM(AMOUNT) FROM 宽表 GROUP BY CATEGORY` | 上卷（day/region 被卷掉） | `Aggregate(CATEGORY,SUM(S)) ─ TableScan(MV1_TABLE)` |
| Q3 补偿过滤 | `SELECT DAY, SUM(AMOUNT) FROM 宽表 WHERE REGION='华东' GROUP BY DAY` | 补偿（MV 含 region 维度，Scan 上加 Filter） | `Aggregate(DAY,SUM(S)) ─ Filter(REGION='华东') ─ TableScan(MV1_TABLE)` |
| Q4 不命中 | `SELECT USER_ID, SUM(AMOUNT) FROM 宽表 GROUP BY USER_ID` | 不命中（user_id 比 MV 分组更细） | 原明细 plan（千万行扫描） |

**plan diff 实证**（断言写法，落地时在你的 MV 数据集上跑）：

```java
RelNode q2plan = optimize("SELECT CATEGORY, SUM(AMOUNT) ... GROUP BY CATEGORY");
assertTrue(RelOptUtil.toString(q2plan).contains("MV1_TABLE"));   // 命中 MV
assertFalse(RelOptUtil.toString(q2plan).contains("LogicalTableScan(table=[[ORDERS]])"));

RelNode q4plan = optimize("SELECT USER_ID, SUM(AMOUNT) ... GROUP BY USER_ID");
assertTrue(RelOptUtil.toString(q4plan).contains("ORDERS"));      // 回明细
```

**数据级黄金断言**：Q1~Q3 改写前后结果集一致（SUM 精度对齐）；Q4 走明细结果正确。**AVG 变体单独测**：MV 存 S/C，用户 AVG 查询若命中须验证 SUM(S)/SUM(C) 重算正确；若你的版本不命中 AVG→确认回明细（保守安全）。

## 5. Step 3：Lattice 与星型模型

**Lattice**：声明星型模型的 join 关系与 measures，Calcite 自动推荐/路由聚合 tile（Kylin cube 的 Calcite 原生对应物）。**1.42.0 实测：Lattice 在 `org.apache.calcite.materialize` 包，经 `Lattice.builder(CalciteSchema, sql)` 构建**（无公开多参构造器，老博客的 `new Lattice(...)` 写法编译不过）：

```java
// model.json 声明式（推荐，lattices 数组）或代码构建：
Lattice lattice = Lattice.builder(calciteSchema,
        "SELECT * FROM ORDERS o JOIN PRODUCTS p ON o.PRODUCT_ID=p.ID "
      + "JOIN USERS u ON o.USER_ID=u.ID")
    .auto(true)              // 自动推荐聚合 tile
    .algorithm(true)         // 贪心算法选 tile
    .rowCountEstimate(10000)
    .build();
// 列/measure 经 builder 的 resolveColumn/addMeasure 或 model.json 的 lattices 配置声明
// 注册：rootSchema.add("orders_star", lattice)（SchemaPlus.add(String, Lattice) 重载，实测存在）
```

`LatticeSuggester` 分析查询日志（或 lattice 声明）推荐高频聚合组合；`Lattice.getTiles()` 返回推荐的 tile（每个 tile 是一个 MV 定义）。**按需物化**：tile 被推荐后由离线管道物化，注册为 RelOptMaterialization——**Lattice 是"MV 推荐器"，改写仍走第 2 节机制**。

适用边界：星型/雪花模型（事实表+维度表）效果好；任意 join 图/非聚合查询不适用。生产建议：**先手工注册高频 MV（第 3 节），Lattice 作为"MV 推荐闭环"的辅助**（第 8 节运营），不要一上来全自动。

## 6. Step 4：多级路由架构

```
用户查询
  │
  ▼
L0 结果缓存: key = 归一化 plan digest + 参数值 + 数据版本水位
  ├─ hit → 直接返回缓存结果（附 stale 标记，见第7节）
  └─ miss ↓
L1 MV 改写: relOptPlanner.addMaterialization(...) + MaterializedViewRule 家族
  ├─ 命中 → 执行改写后 plan（扫 MV 表，千行级）
  └─ 不命中 ↓
L2 明细直查: 原 plan（第10篇联邦引擎，千万行级）
```

**缓存 key 为什么用"归一化 plan digest"而不是 SQL 文本**：

```sql
-- 这三条 SQL 语义相同，文本不同：
SELECT category, SUM(amount) FROM orders GROUP BY category
select CATEGORY, sum(AMOUNT) from ORDERS group by CATEGORY
SELECT category AS c, SUM(amount) AS s FROM orders GROUP BY category
```

SQL 文本指纹→三条各缓存一份（浪费+miss 率高）。**归一化 plan digest**（parse→validate→rel→trim 后的 RelNode digest，第 5 篇）→三条同一 key。常量参数化：`WHERE day='2026-12-01'` 的字面量提取为参数槽，digest 含参数占位、key 含参数值——**同构不同参的查询共享 plan 编译缓存，结果缓存按参数值区分**。

**数据版本水位**：缓存 key 须含源表数据版本（分区水位/更新时间戳），否则明细更新后缓存返回旧数据（第 7 节）。

## 7. Step 5：一致性与失效（加速系统的生命线）

**MV 数据新鲜度**：

```
MV1_TABLE 由离线任务每日 T+1 刷新（物化截至昨日的 orders）
今日查询 WHERE DAY >= 今日 → MV 不含今日数据 → 谓词蕴含检查应判不命中（MV 范围不覆盖）
```

**关键**：MV 定义查询若含 `WHERE ORDER_DATE < CURRENT_DATE`，则谓词蕴含自动处理（用户查今日→超出 MV 范围→不命中→回明细）。**但 CURRENT_DATE 是运行时变量**，MV 定义物化时的"昨日"与查询时的"今日"要一致——生产做法：MV 定义用**显式分区水位**（`WHERE ORDER_DATE <= '${watermark}'`），物化时绑定水位值，注册时把水位作为 MV 的"数据范围"元数据；改写时谓词蕴含检查用水位比较。**水位管理是 MV 加速的核心运维**。

**失效策略分级**：

| 业务容忍度 | 策略 | 实现 |
|---|---|---|
| 强一致（财务对账） | MV 水位落后即禁用该 MV 改写 | 注册时检查水位，落后→不 addMaterialization |
| 准实时（运营看板） | stale-while-revalidate：返回 MV 结果+stale 标记，后台异步刷新 | 缓存层附 stale 标记；MV 刷新管道独立调度 |
| 离线分析（T+1 报表） | MV 即权威，无需实时 | 正常 T+1 刷新 |

**明细更新后的 MV 增量刷新**：全量重算贵；增量=只物化变更分区（orders 按天分区→只重算变更天的 MV 行）。MV 表也按天分区，增量替换对应分区。**增量正确性前提**：聚合可增量（SUM/COUNT 可：新分区 SUM 替换旧分区 SUM；COUNT(DISTINCT) 不可增量→全量或 HLL）。

## 8. 命中率运营：不命中诊断与 MV 推荐闭环

**不命中原因诊断器**（改写失败时分类记录）：

```java
public enum MissReason {
  JOIN_GRAPH_MISMATCH,      // 用户 Join 了 MV 没有的表
  PREDICATE_NOT_CONTAINED,  // 用户 WHERE 超出 MV 范围
  GROUP_NOT_ROLLUP,         // 用户分组比 MV 更细
  AGG_NOT_ROLLUP,           // AVG/COUNT DISTINCT 不可上卷
  PROJECT_NOT_DERIVABLE,    // 用户要明细列
  SECURITY_MV_DISABLED,     // 第12篇：敏感表禁用 MV 改写
  MV_STALE                  // 水位落后禁用
}
```

诊断实现：SubstitutionVisitor 匹配失败时记录失败算子与原因（Calcite 内部日志/自定义 MaterializedViewRule 包装捕获）；按原因分类统计→**运营看板**。

**MV 推荐闭环**：

```
查询日志 → 不命中原因统计 → 高频 GROUP_NOT_ROLLUP 的 (表,分组列,聚合) 组合
  → LatticeSuggester / 手工评估 → 新增 MV 定义 → 离线物化 → 注册 → 命中率提升
```

**命中率是加速系统的核心 KPI**：报表场景目标 80%+（第 1 节背景）；按查询形态/表/时段分维度监控；命中率下降→诊断器定位→MV 补充或失效修复。

## 9. 与安全网关的联动契约（第 12 篇 T11 的兑现）

**敏感表默认禁用 MV 改写**：

```java
// 注册 MV 前检查
if (securityContext.containsSensitiveTable(mvQueryRel)) {
  if (!securityContext.isMvRewriteExplicitlyAllowed(mvName)) {
    log.info("MV {} 含敏感表，安全策略禁用改写", mvName);
    return;   // 不 addMaterialization
  }
  // 显式允许的：MV 定义须已经过 L3 改写（按租户分区物化），且改写时注入对应租户过滤
}
```

**红队用例 T11**（第 12 篇测试集扩展）：注册明文 MV1_TABLE（含 orders 明文 amount），租户查询 `SELECT SUM(AMOUNT) FROM orders WHERE tenant_id=100`——断言**不被改写到 MV**（plan 仍含 orders Scan + tenant 过滤），结果只含授权租户数据。

**若业务确需敏感表加速**：MV 按租户分区物化（每个租户一份预计算），注册时 MV 定义含 `tenant_id=${param}`，改写时补偿过滤绑定当前租户——**MV 加速与安全改写在"按租户物化"上达成和解**，但运维复杂度显著上升，需业务显式审批。

## 10. 坑与排查

1. **AVG 上卷陷阱**（第 2.3 节）：上线前数据级测试你的版本对 AVG MV 的行为；保守策略=MV 一律存 SUM+COUNT，不存 AVG。
2. **时区/NULL 语义导致改写不等价**：MV 物化时 TIMESTAMP 按 UTC 截断 day，查询按东八区 day→分组边界不同→结果错。MV 定义与查询的时区/NULL 处理须一致（第 9 篇 DataContext 时区）；数据级测试覆盖跨时区边界日期。
3. **MV 定义与查询的 Lex 不一致**：MV 用 ORACLE Lex（大写）注册，查询用 MYSQL Lex→列名匹配失败→不命中。统一 Lex/大小写归一（第 11 篇坑 3 同款）。
4. **Volcano 中改写规则与 Convention 规则的先后**：MaterializedViewRule 须在物理化之前跑（逻辑层匹配）；若挂在 Volcano 里与 Enumerable 规则混排，可能 MV 匹配时子树已物理化→operand 失配。**生产编排：Hep 段挂 MaterializedViewRule（逻辑改写），Volcano 段做物理化**（第 10 篇两段式的扩展）。
5. **MV 表统计缺失**：MV1_TABLE 不给 rowCount→CBO 不知道它比明细小→可能不选 MV plan（代价比较失真）。MV 注册时同步给统计（行数=聚合后行数，远小于明细）——**统计是改写收益被 CBO 看见的前提**。

## 11. 小结

1. 加速两范式：结果缓存（弱泛化）+ 查询改写（强泛化，Calcite 内置）；生产三级路由 L0 缓存→L1 MV→L2 明细；
2. 改写机制：RelOptMaterialization 注册 + SubstitutionVisitor 自底向上算子替换；命中五条件：Join 图/谓词蕴含/分组上卷/聚合可上卷/投影可导出；
3. **AVG 与 COUNT(DISTINCT) 不可直接上卷**——MV 存 SUM+COUNT 重算 AVG；数据级测试验证版本行为；
4. Lattice=星型模型 MV 推荐器，改写仍走 substitution；先手工 MV 再 Lattice 辅助；
5. 一致性生命线：水位管理（谓词蕴含用显式水位）、失效分级（强一致禁用/准实时 stale-while-revalidate/T+1 权威）、增量刷新前提（聚合可增量）；
6. 命中率运营：不命中诊断器七类原因→MV 推荐闭环；**敏感表默认禁用 MV 改写**（第 12 篇联动），确需加速则按租户物化；
7. 缓存 key 用归一化 plan digest+参数值+数据水位，不用 SQL 文本。

**验收自测**：

1. MV 按 (day, category) 存 SUM+COUNT，用户查 `SELECT category, AVG(amount) GROUP BY category`——改写后表达式是什么？为什么不能 AVG(MV.avg)？
2. 用户 WHERE 比 MV WHERE 更宽（MV amount>0，用户 amount>-100）为什么不能命中？谓词蕴含的方向是什么？
3. 敏感表 orders 注册了明文 MV，租户查询如何被绕过？给出默认对策与"确需加速"的和解方案。

**下一篇预告**：《场景五·方言转换与流式前端》——最后一个场景：语义级 SQL 迁移工具+双跑校验，Flink"用框架不用实现"的分工范式，以及全系列收官决策树。

---

*源码引用基于 calcite-1.42.0（包路径已实测核对）：`plan/RelOptMaterialization.java`、`plan/RelOptMaterializations.java`、`plan/SubstitutionVisitor.java`、`rel/rules/materialize/MaterializedViewRule.java`（及 ProjectAggregate/FilterScan 等子类）、`rel/rules/AggregateReduceFunctionsRule.java`、`materialize/Lattice.java`（builder 构建）、`materialize/LatticeSuggester.java`。MV 注册/Lattice API 签名已核对；端到端改写命中依赖预计算数据集，本篇未实跑，落地时以数据级断言验证。*
