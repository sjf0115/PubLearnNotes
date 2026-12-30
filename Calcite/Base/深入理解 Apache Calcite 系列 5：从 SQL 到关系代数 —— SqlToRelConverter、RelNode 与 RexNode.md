# 深入理解 Apache Calcite（五）：从 SQL 到关系代数 —— SqlToRelConverter、RelNode 与 RexNode

> **本篇在总图中的位置**：③ SqlToRel 段深挖，同时解剖贯穿 ④⑤ 的 IR 本体。**全系列枢纽**：后面 9 篇全部建立在本篇之上。
> **难度**：★★★ 硬核 | **基准版本**：Calcite 1.42.0

---

## 1. 为什么需要关系代数 IR

SqlNode 适合"面向人"的操作（unparse 回 SQL、语法巡检），但不适合"面向机器"的变换：

- `WHERE a>1 AND b<2` 与 `WHERE b<2 AND a>1` 是两棵不同的 SqlNode 树，却是同一个查询；
- 优化器要做"把 Filter 推进 Join""合并两个 Project"这类**结构性变换**，在语法树上做要处理无数语法形态（子查询/别名/HAVING/ORDER BY...），在代数树上只需面对少数几种规范算子。

关系代数把查询归一为五种基本运算的复合：

| 代数 | 含义 | Calcite 逻辑算子 |
|---|---|---|
| σ (selection) | 选行 | `LogicalFilter` |
| π (projection) | 选列/算表达式 | `LogicalProject` |
| ⋈ (join) | 连接 | `LogicalJoin` |
| γ (grouping) | 分组聚合 | `LogicalAggregate` |
| 扫描 | 读源 | `LogicalTableScan` |

外加 Sort/Union/Values/Correlate/Window 等扩展算子。**SqlToRelConverter 的职责就是把任意 SQL 形态归一到这棵算子树**。

## 2. RelNode 解剖

### 2.1 一个 RelNode 携带什么

```java
public interface RelNode {
  List<RelNode> getInputs();          // 子节点（树/DAG 结构）
  RelDataType getRowType();           // 本算子输出的行类型（列名+类型）
  RelTraitSet getTraitSet();          // 物理属性：Convention/排序/分布（第8篇）
  RelOptCluster getCluster();         // 共享上下文：planner/typeFactory/rexBuilder
  String getDigest();                 // 规范化描述（含序号表达式），等价判重的依据
  RelNode copy(RelTraitSet, List<RelNode>);  // 复制并替换 trait/inputs
  <R> R accept(RelShuttle<R>);        // 遍历/改写入口
}
```

### 2.2 最重要的心智模型：不可变 + copy = 造新树

**RelNode 是不可变的（immutable）**。所有"改写"都不是原地修改，而是**构造新节点、复用未变的子树**：

```java
// "给 Filter 换个条件"的正确姿势：
RelNode newFilter = filter.copy(filter.getTraitSet(),
    filter.getInputs());  // copy 后再经工厂/规则构造带新 condition 的节点
// 实际开发中用 LogicalFilter.create(input, newCondition) 或 RelBuilder
```

为什么这样设计？因为 VolcanoPlanner 要把**同一子树共享在多个候选计划里**（DAG），原地修改会污染所有候选。记住口诀：**改写 = 造新树，旧树永远还在**。第 7 篇规则 `transformTo`、第 8 篇 RelSet 注册、本篇 Shuttle 实战，全部服从这个模型。

`digest` 是节点的规范化字符串（如 `LogicalFilter(condition=[>($3,100)])`），Volcano 用它判重：digest 相同 = 同一节点。**这也是 plan 回归测试的断言对象**（第 7/10 篇）。

### 2.3 逻辑算子 vs 物理算子

`LogicalFilter`（Convention.NONE，"还没决定怎么执行"）与 `EnumerableFilter`/`JdbcFilter`（具体执行体系的物理实现）是**同一代数的不同 Convention**。③ 阶段只产 Logical；④ 阶段做物理化。第 8 篇 Convention 详解，这里先建立"逻辑/物理两层"的概念。

## 3. RexNode 解剖：行内表达式

RelNode 描述"行的流动"，**RexNode（Row EXpression）描述"一行之内怎么算"**：Filter 的 condition、Project 的每个表达式、Join 的 on、Aggregate 的 aggCall 参数，都是 RexNode。

```
RexNode
├── RexInputRef   —— 引用输入行的第 $i 列（类型随 rowType）
├── RexLiteral    —— 常量
├── RexCall       —— 操作符调用：op + operands（AND/+/CAST/SUM...）
├── RexSubQuery   —— 子查询表达式（IN/EXISTS/标量，去关联前的形态）
├── RexCorrelVariable —— 相关变量 $cor0（去关联的靶子）
└── RexDynamicParam   —— ? 参数
```

### 3.1 RexInputRef：全系列最重要的一个概念

**RexInputRef 按序号引用"本算子的输入行"的列，没有列名。** 序号怎么数？看第 2 篇那棵树（1.42.0 实测输出）：

```
LogicalProject(CATEGORY=[$8], AMOUNT=[$3])      ← 输入是 Filter 的输出(10列)
  LogicalFilter(condition=[>($3, 100)])          ← 输入是 Join 的输出(10列)
    LogicalJoin(condition=[=($2, $6)], ...)      ← 输出 = 左6列 + 右4列
      LogicalTableScan(ORDERS)                   ← 输出6列: $0=ID $1=USER_ID $2=PRODUCT_ID
                                                 ←          $3=AMOUNT $4=ORDER_DATE $5=TENANT_ID
      LogicalTableScan(PRODUCTS)                 ← 输出4列: $0=ID $1=TITLE $2=CATEGORY $3=PRICE
```

Join 输出的 10 列编号：左表 6 列占 $0..$5，右表 4 列顺延为 **$6=ID, $7=TITLE, $8=CATEGORY, $9=PRICE**。所以 Project 取 CATEGORY 用 `$8`、Join 条件 `o.PRODUCT_ID = p.ID` 是 `=($2, $6)`——每个序号都能沿输入链数出来，严丝合缝。

再看第 2 篇"现象 4"里 `Programs.standard()` 的优化后 plan：`EnumerableHashJoin(condition=[=($0, $2)])`——序号变了！因为 Calc 算子做了**列裁剪**：ORDERS 侧只输出 PRODUCT_ID($0)、AMOUNT($1)，PRODUCTS 侧只输出 ID($0)、CATEGORY($1)，Join 输出变成 4 列，条件序号随之重排。这正是要点：

> **序号是"相对当前输入 rowType"的，上游任何裁剪/重排都会让下游序号全部变化。**

所以：

- 读 plan 时，每个 `$i` 都要**沿着输入链向下数**，不能跨节点想当然；
- **改写树时，凡是在某节点下方增删列，其上方所有 RexInputRef 都要重新映射**——这是自定义改写的第一大坑，也是 Shuttle 实战的核心难点；
- 工具：`RelOptUtil.permutation` / `RexUtil.shift` / `RexPermuteInputsShuttle` 做序号平移；`RelOptUtil.toString(plan, ALL_ATTRIBUTES)` 打印每层 rowType 辅助数数。

**实验**（强烈建议动手）：把第 2 篇查询的 Join 两侧对调，打印新 plan，观察 condition 从 `=($2,$6)` 变成什么、Project 的 CATEGORY 序号变成什么。十分钟实验胜过千言。

### 3.2 RexBuilder / RexUtil

造表达式一律经 `RexBuilder`（cluster 里有共享实例）：

```java
RexBuilder rb = cluster.getRexBuilder();
RexNode cond = rb.makeCall(SqlStdOperatorTable.EQUALS,
    rb.makeInputRef(typeFactory.createSqlType(SqlTypeName.INTEGER), 5), // $5
    rb.makeLiteral(100));                                               // 常量
```

注意 `makeCall` 会做**类型检查与推导**（与 validator 同一套操作符策略），类型不匹配直接抛——这是"改写也要语义正确"的第一道闸。`RexUtil` 提供 compose/分解 AND（`RexUtil.flattenAnd`）、常量折叠（`RexExecutor`）、等价判断等工具箱。

## 4. SqlToRelConverter 走读

入口 `convertQuery(top)`，主干：

```
convertQuery
└─ convertQueryRecursive
   ├─ SqlSelect → convertSelect
   │   ├─ convertFrom      → FROM 子树（TableScan/Join/子查询递归/UNNEST...）
   │   │    └─ 注册到 bb（Blackboard）
   │   ├─ convertWhere     → LogicalFilter（WHERE 表达式经 convertExpression → RexNode）
   │   ├─ convertAgg       → 有 GROUP BY/聚合时: LogicalAggregate + 上层 Project
   │   ├─ convertSelectList→ LogicalProject（selectList 每项 → RexNode）
   │   ├─ HAVING           → Aggregate 之上的 Filter
   │   └─ convertOrder     → LogicalSort（+fetch/offset → Sort 的 fetch 属性）
   ├─ SqlJoin → convertJoin（ON → RexNode；USING/NATURAL 展开成 EQUALS 链）
   ├─ SqlSetOperator → LogicalUnion/Intersect/Minus
   └─ SqlWith → CTE 内联展开（默认）或保留（config 可配）
```

**Blackboard（草稿板）**：convertSelect 过程中，FROM/WHERE/GROUP/SELECT 各子句的产物先放在 bb 的槽位里（`bb.setRoot`, `bb.where`, ...），最后 `bb.getRoot()` 组装。为什么需要草稿板？因为子句间有相互依赖（SELECT 别名可被 GROUP BY 引用〔依 conformance〕、聚合需要把 selectList 里的聚合调用"下沉"再"上提"），一次性递归组装很难写对，草稿板允许**多趟处理**。

表达式转换 `convertExpression`：SqlIdentifier（已 fullyQualify）→ 在 bb 当前输入 rowType 里找列号 → **RexInputRef**；SqlBasicCall → RexCall；SqlLiteral → RexLiteral。**"列名→序号"的惊险一跃就发生在这里**。

## 5. 难点专题：子查询去关联

### 5.1 三条展开路径

**（a）非相关 IN**：`WHERE x IN (SELECT y FROM t)` → convertWhere 时生成 `RexSubQuery(IN, ...)`，随后 `convertSubQuery` 把它变成 **LogicalJoin(joinType=semi)**：

```
before: Filter(condition=[IN($1, {LogicalProject...t})])
after:  Join(condition=[=($1,$6)], joinType=[semi])
          ├─ 原左输入
          └─ t 的 Project(y)
```

semi join 语义：左行只要在右侧有匹配就输出一次（不放大、不带右列）——正是 IN 的语义。NOT IN → anti join（注意 NULL 语义差异，Calcite 会加 NULL 保护谓词，读 plan 时别惊讶多出来的 IS NULL 分支）。

**（b）EXISTS** → semi join（condition=true 或相关条件）；NOT EXISTS → anti。

**（c）相关子查询**：`WHERE o.amount > (SELECT AVG(amount) FROM orders i WHERE i.user_id = o.user_id)`——子查询里引用了外层的 `o`。转换时外层行被抽象为 **RexCorrelVariable `$cor0`**，子查询树里出现 `$cor0.USER_ID`，整体挂在 `LogicalCorrelate` 下：

```
LogicalCorrelate(correlation=[$cor0], joinType=[left], requiredColumns=[{1}])
  ├─ orders o
  └─ LogicalAggregate(AVG) ← Filter(i.user_id = $cor0.user_id) ← orders i
```

Correlate 的执行语义是"左侧每行驱动右侧执行一次"——**逐行嵌套循环，性能灾难**。于是有了去关联。

### 5.2 RelDecorrelator：把 Correlate 变 Join

`RelDecorrelator.decorrelateQuery`（SqlToRelConverter 默认 `config.isDecorrelationEnabled=true` 自动调用）核心思想：**把"外层每行驱动一次"改成"一次 JOIN + 按相关键分组"**：

```
before: Correlate($cor0) [o ⨝ 每行算一次 AVG(i where i.user_id=o.user_id)]
after:  LogicalJoin(condition=[=($1, $6)], joinType=[left])
          ├─ orders o
          └─ LogicalAggregate(group=[{USER_ID}], AVG=[AVG(AMOUNT)])
               └─ orders i
        + 上层 Project 处理"无匹配时 AVG 应为 NULL/标量子查询空值语义"
```

走读要点（`RelDecorrelator#decorrelateRel` 对各算子的分派）：

- Filter 里的相关谓词**上提为 Join condition**；
- Aggregate 的相关分组键**补进 group set**（这是"每行一算"变"分组一算"的关键）；
- 无匹配行的语义补偿：COUNT 要补 0、AVG/SUM 保持 NULL——`createMapForCount`/null 保护逻辑，读 after plan 时那些 CASE/COALESCE 就是它；
- 去不掉的形态（如相关 LIMIT、某些 EXISTS+OR）保留 Correlate——**看到 plan 里残留 Correlate 就要警觉性能**（第 10 篇慢查询案例）。

**实验**：构造上述相关 AVG 查询，`planner.rel` 后打印 plan，确认 Correlate 已变 Join+Aggregate；再构造一个去不掉的形态（相关子查询带 LIMIT），观察残留。

### 5.3 视图与 CTE

视图（`Table` 实现 `TranslatableTable` 或注册为 `ViewTable`）在 convertFrom 时**内联展开**为其定义查询的 RelNode 子树——所以优化器看到的是展开后的裸表，谓词能穿透视图下推。CTE 默认同样内联（多次引用=多份拷贝，公共子图由 Hep/Volcano 的 sub-graph elimination 再合并）。**第 12 篇安全网关要注意：策略注入发生在展开后的每个裸 TableScan 上，视图不会成为绕过通道**——这是"IR 层改写不可绕过"的机制基础。

## 6. 实战：多租户自动过滤（RelShuttle）

需求：所有查询自动加 `tenant_id = ?`，用户 SQL 无感知、不可绕过。第 12 篇会升级为完整安全网关，本篇先做对核心。

### 6.1 设计

在**每个含 TENANT_ID 列的 TableScan 之上**注入 Filter。两个正确性要点：

1. **序号不变性**：Filter 不改变行类型（输出=输入），所以其上方所有 RexInputRef **无需重映射**——选 Filter 而不是 Project 注入，就是为了避开序号地狱；
2. **谓词位置**：必须在 Scan 正上方（而非整树顶端），否则 Join 右侧表没被过滤、或过滤列在 Join 输出中序号已变。

### 6.2 实现

```java
package com.example.calcite.tenant;

import org.apache.calcite.rel.RelNode;
import org.apache.calcite.rel.core.TableScan;
import org.apache.calcite.rel.logical.LogicalFilter;
import org.apache.calcite.rel.type.RelDataType;
import org.apache.calcite.rex.RexBuilder;
import org.apache.calcite.rex.RexNode;
import org.apache.calcite.sql.fun.SqlStdOperatorTable;
import org.apache.calcite.plan.RelOptUtil;
import org.apache.calcite.rel.RelShuttleImpl;

public class TenantFilterShuttle extends RelShuttleImpl {
  private final int tenantId;   // 生产中改为 RexDynamicParam + DataContext 注入，见6.4

  public TenantFilterShuttle(int tenantId) { this.tenantId = tenantId; }

  @Override public RelNode visit(TableScan scan) {
    RelDataType rowType = scan.getRowType();
    int idx = rowType.getField("TENANT_ID", true, false) != null
        ? rowType.getField("TENANT_ID", true, false).getIndex() : -1;
    if (idx < 0) {
      return scan;   // 无租户列的表(如 PRODUCTS 字典表)不注入
    }
    RexBuilder rb = scan.getCluster().getRexBuilder();
    RexNode cond = rb.makeCall(SqlStdOperatorTable.EQUALS,
        rb.makeInputRef(rowType.getFieldList().get(idx).getType(), idx),
        rb.makeLiteral(tenantId,
            scan.getCluster().getTypeFactory().createSqlType(
                org.apache.calcite.sql.type.SqlTypeName.INTEGER), true));
    // Filter 输出 rowType == 输入 rowType：上层序号全部不变 ✔
    return LogicalFilter.create(scan, cond);
  }
}

// 使用：③ 之后、④ 之前
RelRoot root = planner.rel(validated);
RelNode secured = root.rel.accept(new TenantFilterShuttle(100));
System.out.println(RelOptUtil.toString(secured));
```

打印（对照第 2 篇查询）：

```
LogicalSort(...)
  LogicalAggregate(...)
    LogicalProject(...)
      LogicalFilter(condition=[>($3,100)])
        LogicalJoin(condition=[=($2,$6)], joinType=[inner])
          LogicalFilter(condition=[=($5,100)])      ← ORDERS 被注入($5=TENANT_ID)
            LogicalTableScan(table=[[DEMO, ORDERS]])
          LogicalTableScan(table=[[DEMO, PRODUCTS]]) ← 无租户列，不注入
```

Join 输出仍是 10 列、序号不变，上层 `>($3,100)`、`=($2,$6)` 全部无需改动——**这就是"选对注入算子"的威力**。

### 6.3 单测（plan 文本断言）

```java
String plan = RelOptUtil.toString(secured);
assertTrue(plan.contains("LogicalFilter(condition=[=($5, 100)])"));
// 对抗用例：UNION 两分支都要被注入
RelNode unionQuery = ...; // SELECT ... FROM ORDERS UNION ALL SELECT ... FROM ORDERS
String p2 = RelOptUtil.toString(unionQuery.accept(new TenantFilterShuttle(100)));
assertEquals(2, countOccurrences(p2, "=($5, 100)"));
```

### 6.4 生产化一步：参数动态绑定

硬编码 tenantId 会把租户值烧进 plan（缓存复用出错 + 拼接注入风险）。正确姿势：`rb.makeDynamicParam(type, 0)` 生成 `?0`，执行时经 `DataContext`/Bindable 参数数组传入当前租户（第 9 篇讲 Bindable 参数机制；第 12 篇给出完整闭环）。**plan 与租户值解耦**，同一 plan 可服务所有租户。

### 6.5 遗留问题（第 12 篇解决）

- 子查询/CTE 展开后的多个 Scan：Shuttle 递归天然覆盖 ✔（RelShuttleImpl 默认遍历 inputs）；
- 但 **Correlate 右侧、TableFunctionScan、含 TENANT_ID 的视图**等形态需要专门处理；
- 优化器会不会把安全 Filter"优化掉"？（谓词推导/常量传播）——顺序契约与不可消除性论证在第 12 篇。

## 7. RelBuilder 对照与调试工具箱

RelBuilder 手写等价查询（第 2 篇姿势 C）与 convertQuery 产物 diff，重点观察：

- `builder.filter` 放在 join 后 vs SQL WHERE 转出来的 Filter 位置——语义等价但树形不同，**优化器的第一类工作就是归一这类差异**；
- `builder.project` 显式列 vs SQL selectList：注意 `builder.field("AMOUNT")` 按名解析发生在 build 时（内部帮你数序号），**RelBuilder 是"带名字服务的 IR 编辑器"**，手写改写时优先用它而不是裸造节点。

调试三件套：

```java
RelOptUtil.toString(rel);                                   // 基本树
RelOptUtil.toString(rel, SqlExplainLevel.ALL_ATTRIBUTES);   // 含 rowType/trait/digest
rel.explain(new RelWriterImpl(pw, ALL_ATTRIBUTES, true));   // 含 metadata(行数估计等)
```

## 8. 坑与排查

1. **序号错位（第一大病）**：在 Scan 下加列/删列后忘了 remap 上层。症状：执行期 ClassCastException 或结果串列。修法：注入用 Filter（不改 rowType）；必须改 rowType 时用 `RexPermuteInputsShuttle` + `RelOptUtil.permutation` 全量重映射，并写 plan 断言测试。
2. **makeCall 类型不匹配**：`rb.makeLiteral(100)` 默认 INTEGER，与 DECIMAL 列比较可能推导失败或隐式 CAST 改变语义。规范：literal 显式给目标列类型（见 6.2 写法）。
3. **忘了 trim**：convertQuery 默认做字段裁剪（`config.isTrimUnusedFields()`），你构造的"多余列"可能被裁掉导致序号与预期不同。对照实验时统一开关。
4. **Correlate 残留**：plan 里见到 LogicalCorrelate = 存在逐行执行子查询，数据量大时是性能事故预备役。改写查询或确认去关联失败原因。
5. **digest 不等于语义等价**：digest 相同必等价，但**等价不一定 digest 相同**（表达式顺序/别名差异）。判等用 RexUtil/RelOptUtil 工具或规范化后再比。

## 9. 小结

1. 双 IR：**RelNode 管行的流动（算子树），RexNode 管行内计算（表达式）**；
2. **不可变 + copy=造新树** 是一切改写的心智模型；digest 是判重与回归测试的锚点；
3. **RexInputRef 序号相对当前输入**——读 plan 沿输入链数，改写时"不改 rowType 的注入"最安全；
4. SqlToRelConverter 经 Blackboard 多趟组装；子查询三路径（semi/anti join、Correlate→去关联）；视图/CTE 内联展开是"改写不可绕过"的机制基础；
5. 多租户 Shuttle 实战：Filter 注入保序号 + 动态参数解耦 plan 与租户值。

**验收自测**：

1. Join 左 6 列右 4 列，右侧第 2 列在 Join 输出中是 `$几`？若上游 Project 裁掉左侧 2 列，它变成 `$几`？
2. 为什么租户过滤注入选 Filter 而不是在 Project 里加条件？从 rowType 与序号角度论证。
3. 相关子查询去关联后，Aggregate 的 group set 发生了什么变化？为什么必须这样变？

**下一篇预告**：《Schema 与 Adapter 体系》——IR 之下的数据从哪来：四条 Table 实现路线、REST Adapter 实战与三源联邦查询。

---

*源码引用基于 calcite-1.42.0：`sql2rel/SqlToRelConverter.java`、`sql2rel/RelDecorrelator.java`、`rel/RelNode.java`、`rex/RexBuilder.java`、`rex/RexUtil.java`、`rel/RelShuttleImpl.java`、`tools/RelBuilder.java`。第 3.1 节 plan 与第 6 节 Shuttle 代码/输出已实测运行验证（注入后 ORDERS 侧 `=($5, 100)`，上层序号不变）。*
