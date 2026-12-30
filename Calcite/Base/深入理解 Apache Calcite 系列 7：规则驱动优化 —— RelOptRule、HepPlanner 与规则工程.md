# 深入理解 Apache Calcite（七）：规则驱动优化 —— RelOptRule、HepPlanner 与规则工程

> **本篇在总图中的位置**：④ Optimize 上半场。RelNode → RelNode 的确定性等价变换。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **实战**：分区裁剪规则 + 规则调试方法论

---

## 1. 两种优化范式，两个 Planner

查询优化有两类工作：

- **确定性变换**：谓词下推、列裁剪、常量折叠、子查询展开——几乎总是更好，不需要"算代价再决定"，按固定策略反复应用直到不变。这是 **RBO（Rule-Based Optimization）**，Calcite 的 **HepPlanner**（Hep = Heuristic）。
- **选择性变换**：JOIN 顺序（N 张表有 N! 量级排列）、JOIN 算法（hash/nested-loop/merge）、是否走索引/物化视图——"哪个更好"取决于数据规模与统计，必须**搜索+代价比较**。这是 **CBO（Cost-Based Optimization）**，**VolcanoPlanner**（第 8 篇）。

生产典型编排：**先 Hep 后 Volcano**。Hep 做规范化预处理（下推/裁剪/合并，缩小搜索空间），Volcano 做物理化与 join 重排。为什么不全部交给 Volcano？规则在 Volcano 里也会跑，但确定性变换在 Hep 里跑**更快更可控**（无搜索开销、顺序可编排）；反过来 Hep 做不了 join 重排的代价权衡。第 10 篇给出两段式编排完整配置。

## 2. RelOptRule 解剖

一条规则 = **模式（operand 树）+ 变换（onMatch）**。本质是"在计划树上做模式匹配，命中则产出等价新子树"。

### 2.1 operand：匹配模式

```java
// 经典写法：匹配 "Filter 在 Join 之上"
operand(LogicalFilter.class,
    operand(LogicalJoin.class, any()))
```

- `operand(Class, ...children)`：节点类型必须匹配（含子类），children 逐位匹配 inputs；
- `any()`：通配任意子树；`leaf()`：要求无输入；`operand(Class, Convention, ...)`：还可限定 Convention；
- 匹配是**自顶向下在整棵计划上滑动**的：每个节点都尝试作为模式根。

1.24+ 推荐 **RelRule.Config 风格**（Immutable 配置，规则实例与配置分离）：

```java
public interface MyRuleConfig extends RelRule.Config {
  MyRuleConfig DEFAULT = ImmutableMyRuleConfig.builder()
      .withOperandSupplier(b -> b.operand(LogicalFilter.class)
          .oneInput(b2 -> b2.operand(LogicalJoin.class).anyInputs()))
      .withDescription("MyFilterJoinRule")
      .build();
}
```

新旧写法都要认识：CoreRules 里大量规则已是 Config 风格（`CoreRules.FILTER_INTO_JOIN` 实际是 `FilterIntoJoinRule.Config.DEFAULT.toRule()`），老代码/博客多为经典写法。

### 2.2 onMatch 与 transformTo：等价性契约

```java
@Override public void onMatch(RelOptRuleCall call) {
  LogicalFilter filter = call.rel(0);   // 模式根
  LogicalJoin join = call.rel(1);       // 第一层子节点
  // ... 构造等价新子树 newRel ...
  call.transformTo(newRel);             // 声明等价！
}
```

**transformTo 的契约：新子树与原子树语义完全等价**——行集合相同（含重数）、rowType 兼容（列名列序类型一致或可映射）。违反契约=优化器产出错误结果，且**极难排查**（错误只在特定数据下显现）。两条铁律：

1. 不确定等价就**别 transform**（规则可以选择不产出）；
2. rowType 变化必须提供映射（`call.transformTo(newRel, Collections.singletonMap(old, new))` 的 hints，或保证字段名一致让 planner 自动映射）。

### 2.3 规则的"不触发"是常态

onMatch 里经常要做的第一件事是**检查前置条件然后 return**：谓词是否可下推（引用了哪侧的列）、是否含不可翻译函数、是否确定性……CoreRules 的规则大多一半代码在做条件检查。理解这点，第 7 节排查清单就不神秘了。

## 3. 四个内置规则精读

选四个代表，覆盖四类变换。每个给 before/after 与触发条件。

### 3.1 FilterIntoJoinRule（下推类）

```
before: Filter(cond) ─ Join(left, right, joinCond)
after:  Join(Filter(condL)─left, Filter(condR)─right, joinCond)   // cond 按引用列拆分
```

条件：cond 可分解为"只引用左侧列"与"只引用右侧列"的合取项（`JoinPushExpressionsRule`/`RexUtil` 协助分解）；引用两侧列的项留在 Join 上方或并入 joinCond（依配置）。**注意**：外连接的下推有语义限制——LEFT JOIN 的右表谓词下推会把"不匹配补 NULL 行"过滤掉，等价性被破坏！规则内部按 joinType 区分可下推侧（读 `FilterJoinRule#perform` 的 joinType 分支）。**这是"等价性契约"最生动的教材**。

### 3.2 ProjectMergeRule（合并类）

```
before: Project(exprs1) ─ Project(exprs2) ─ X
after:  Project(exprs1 ∘ exprs2) ─ X        // 表达式复合：把 exprs2 代入 exprs1 的 InputRef
```

条件：上层 Project 不含"阻止合并"的形态（如含子查询/某些窗口）。复合用 `RexUtil.compose`/`RexPermuteInputsShuttle`——**第 5 篇序号重映射工具在这里实战**。合并收益：少一层算子、表达式可进一步常量折叠。

### 3.3 AggregateProjectMergeRule（裁剪类）

```
before: Aggregate(group={k}, agg=SUM(v)) ─ Project(k:=a, v:=b*2) ─ X
after:  Aggregate(group={a}, agg=SUM(b*2)) ─ X     // Project 被吸收进 Aggregate 的表达式
```

条件：Project 的表达式可安全内联（不含聚合/子查询）；group key 与 agg 参数同步替换。收益：消除一层、给后续下推创造条件。

### 3.4 JoinCommuteRule（重排类，Hep 里少用）

交换 Join 两侧（inner 可交换；outer 需换 joinType 并调整谓词）。**在 Hep 里单独用它容易死循环**（换过去又换回来）——它主要作为 Volcano 搜索空间的生成器（第 8 篇）。这里列它是为了说明：**不是所有规则都适合 Hep**，规则与 Planner 要配对。

## 4. HepPlanner 走读

### 4.1 数据结构：DAG 而非树

HepPlanner 把 RelNode 树转成 **HepRelVertex 图**：每个顶点包一个 RelNode，边指向输入顶点。**相同 digest 的子树共享顶点**（公共子图消除，CTE 多次引用/自 join 场景收益大）。规则匹配在图上跑，transformTo 替换顶点内容并触发邻居重新匹配。

### 4.2 匹配循环与 fixpoint

```
HepPlanner.findBestExp:
  for each HepInstruction (程序指令序列):
    HepMatchOrder order = ARBITRARY / DEPTH_FIRST / TOP_DOWN / BOTTOM_UP / TOPOLOGICAL
    按 order 遍历顶点 × 规则集:
      匹配成功 → onMatch → transformTo → 图更新 → 继续
    until 一轮无任何变换 (fixpoint) 或达到 matchLimit
```

要点：

- **fixpoint**：反复应用直到不变。规则不幂等（A→B→A→B...）就死循环——`matchLimit`（默认无上限！）是最后防线，生产建议显式设置；
- **matchOrder 影响结果与效率**：BOTTOM_UP 先处理叶子（下推类规则常用，先让底层就位）；TOP_DOWN 相反；TOPOLOGICAL 按依赖序。**同一规则集不同 order 可能产出不同 plan**（都等价，但形态/后续 Volcano 搜索空间不同）；
- `HepProgramBuilder` 编排多段指令：

```java
HepProgram program = new HepProgramBuilder()
    .addMatchOrder(HepMatchOrder.BOTTOM_UP)
    .addRuleInstance(CoreRules.FILTER_INTO_JOIN)
    .addRuleInstance(CoreRules.PROJECT_MERGE)
    .addMatchLimit(1000)                      // 防死循环
    .build();
HepPlanner hep = new HepPlanner(program);
hep.setRoot(logical);
RelNode out = hep.findBestExp();
```

**实验**：同一查询用 BOTTOM_UP vs TOP_DOWN 跑 FILTER_INTO_JOIN+PROJECT_MERGE，diff 两个 plan。你会直观理解"程序序是 Hep 的编程接口"。

### 4.3 Hep 与 Volcano 的接口差异

Hep：`setRoot` + `findBestExp`，无 Convention 概念（纯逻辑变换为主，也可跑物理规则但不做 trait 协商）。Volcano：register + trait 要求 + 代价搜索（第 8 篇）。**Programs.of / Programs.hep / Programs.standard** 是 tools 层的封装，第 2 篇姿势 B 用的就是它。

## 5. 实战：分区裁剪规则

需求：`ORDERS` 按 `ORDER_DATE` 分区存储（每天一个文件/分区）。查询带 `ORDER_DATE = DATE '2026-12-01'` 时，只读对应分区——**把 Filter 里的分区常量"吃进" Scan**。

### 5.1 设计

- 自定义 `PartitionedOrdersScan extends TableScan`：携带 `List<Integer> partitions`（epoch day），执行期只读这些分区；
- 规则模式：`LogicalFilter ─ PartitionedOrdersScan(全分区)`；
- onMatch：提取 `ORDER_DATE = 常量`（或 IN 常量列表）→ 新 Scan(指定分区)；**残余谓词**（非分区条件）保留为上层 Filter；
- 等价性：分区列谓词被 Scan 精确满足（分区内数据必然满足该谓词）→ 可移除；其余谓词必须保留。

### 5.2 实现（Config 风格）

```java
package com.example.calcite.rule;

import org.apache.calcite.plan.*;
import org.apache.calcite.rel.RelNode;
import org.apache.calcite.rel.core.TableScan;
import org.apache.calcite.rel.logical.LogicalFilter;
import org.apache.calcite.rex.*;
import org.apache.calcite.sql.fun.SqlStdOperatorTable;
import org.apache.calcite.tools.RelBuilder;
import org.apache.calcite.util.ImmutableBitSet;
import com.google.common.collect.ImmutableList;

import java.util.*;

public class PartitionPruneRule extends RelRule<PartitionPruneRule.Config> {

  protected PartitionPruneRule(Config config) { super(config); }

  @Override public void onMatch(RelOptRuleCall call) {
    LogicalFilter filter = call.rel(0);
    PartitionedOrdersScan scan = call.rel(1);
    if (!scan.isFullScan()) return;                    // 已裁剪过 → 不重复触发（幂等）

    int dateIdx = scan.getRowType().getField("ORDER_DATE", true, false).getIndex();
    List<Integer> partitions = new ArrayList<>();
    List<RexNode> residual = new ArrayList<>();

    for (RexNode conj : RexUtil.flattenAnd(
        org.apache.calcite.rex.RexUtil.composeConjunction(
            scan.getCluster().getRexBuilder(),
            ImmutableList.of(filter.getCondition())))) {
      Integer p = extractPartition(conj, dateIdx);     // = 常量 / IN 列表 → 分区值
      if (p != null) partitions.add(p);
      else residual.add(conj);                          // 非分区谓词保留
    }
    if (partitions.isEmpty()) return;                   // 没吃到分区 → 不 transform

    RelNode newScan = scan.prune(partitions);           // copy 出带分区的新 Scan
    RelBuilder rb = call.builder();
    RelNode result = residual.isEmpty() ? newScan
        : rb.push(newScan).filter(rb.and(residual)).build();
    call.transformTo(result);                           // rowType 不变 ✔ 等价 ✔
  }

  /** 只认 ORDER_DATE = 字面量（生产可扩展 IN/BETWEEN/范围→分区集合） */
  private Integer extractPartition(RexNode node, int dateIdx) {
    if (!(node instanceof RexCall)) return null;
    RexCall c = (RexCall) node;
    if (c.getOperator() != SqlStdOperatorTable.EQUALS) return null;
    RexNode l = c.getOperands().get(0), r = c.getOperands().get(1);
    if (l instanceof RexInputRef && ((RexInputRef) l).getIndex() == dateIdx
        && r instanceof RexLiteral) {
      Object v = ((RexLiteral) r).getValue();
      return v instanceof Number ? ((Number) v).intValue() : null;  // DATE=epoch day
    }
    return null;
  }

  public interface Config extends RelRule.Config {
    Config DEFAULT = ImmutablePartitionPruneRule.Config.builder()
        .withOperandSupplier(b -> b.operand(LogicalFilter.class)
            .oneInput(b2 -> b2.operand(PartitionedOrdersScan.class).noInputs()))
        .withDescription("PartitionPruneRule")
        .build();
    @Override default PartitionPruneRule toRule() { return new PartitionPruneRule(this); }
  }
}
```

`PartitionedOrdersScan` 要点：继承 `TableScan`（或 LogicalTableScan），`prune` 用 copy 造新实例（第 5 篇不可变模型）；`isFullScan()` 判断分区列表是否全集——**幂等守卫**，防止 fixpoint 反复触发。执行侧：对应的 Enumerable/Bindable 实现按 partitions 读文件（第 9 篇接线；本篇先用 MemoryTable 数据按日期分组模拟分区）。

### 5.3 单测（plan 文本断言）

```java
@Test public void pruneSinglePartition() {
  RelNode plan = buildQuery("SELECT ID FROM ORDERS WHERE ORDER_DATE = DATE '2026-12-01' AND AMOUNT > 100");
  RelNode out = hepOptimize(plan, PartitionPruneRule.Config.DEFAULT.toRule());
  String s = RelOptUtil.toString(out);
  assertTrue(s.contains("PartitionedOrdersScan(partitions=[[2026-12-01]])"));
  assertTrue(s.contains("AMOUNT"));        // 残余谓词保留
  assertFalse(s.contains("ORDER_DATE =")); // 分区谓词已被吃进 Scan
}
@Test public void noPartitionPredicate_noTransform() { /* plan 不变 */ }
@Test public void idempotent_secondRun_noChange() { /* 跑两遍 fixpoint，第二遍零变换 */ }
```

**黄金用例**：裁剪前后对同一数据执行，结果集必须一致（等价性的运行时验证）。

## 6. 规则工程三律

1. **幂等**：规则对自身的产物不应再次触发（守卫条件/产物形态区分）。违反→Hep fixpoint 死循环、Volcano 规则队列爆炸。守卫写法：检查"已处理标记"（如 isFullScan、已含目标形态）。
2. **等价**：行集合+rowType 语义不变。外连接下推、NULL 语义、聚合上卷（第 13 篇 AVG 陷阱）是三大等价性雷区。**每个规则配"变换前后结果一致"的数据级单测**。
3. **收敛**：规则集整体要朝"更规范/更小"方向走。编排经验序：**展开（子查询/视图）→ 下推（Filter/Project）→ 合并（Merge 类）→ 裁剪（Aggregate/列）**。逆序（先合并后下推）可能互相抵消：Merge 把 Filter 吃进 Calc 后，下推规则再也匹配不到 Filter。**规则编排顺序是 Hep 的核心编程内容**。

违反三律的事故形态：死循环（CPU 100% 优化不收敛）、结果错行（外连接下推）、plan 越优化越大（规则互相 undo）。

## 7. 调试方法论："规则为什么没触发"排查清单

按命中率排序：

```
规则未触发
├─ 1. operand 类型不匹配？
│     计划里是 EnumerableFilter 而你匹配 LogicalFilter（已被物理化）
│     → 在物理化之前的 Hep 阶段跑；或 operand 用父类 Filter.class
├─ 2. 树形不匹配？
│     Filter 和 Join 之间隔了一层 Project（非常常见！SqlToRel 产物就有）
│     → operand 加中间层，或先跑 PROJECT_MERGE/下推让形态就位
├─ 3. onMatch 前置条件 return 了？
│     断点/日志打在 onMatch 入口与每个 return 分支
├─ 4. 程序序问题？
│     规则跑在 BOTTOM_UP 但依赖上层先变换 → 换 order 或分多段 program
├─ 5. fixpoint 提前收敛？
│     前序规则把形态改掉了（如 Filter 被吸收进 Calc）→ 调整编排顺序
└─ 6. Convention/trait 限定不符？
      operand 限定了 Convention.NONE 但节点已是别的 convention
```

工具：

- `HepPlanner` 构造时传 `RelOptPlanner.Listener`/日志：`org.apache.calcite.plan` 包 DEBUG 日志可见每次 match/transform；
- **RuleMatchVisualizer**（`plan/visualizer/`，1.26+）：导出规则匹配过程的 JSON/图，配合官方 visualizer 页面看"哪条规则在哪个节点命中/未命中"；
- 土办法但极有效：onMatch 入口 `System.out.println("match: " + call.rels[0].getDigest())`，每个 return 前打原因。

## 8. 坑与排查

1. **transformTo 后引用旧节点**：旧子树可能已被替换/共享，继续用旧引用构造后续变换=污染。规范：onMatch 内一次性构造完毕再 transformTo。
2. **Hep 顺序敏感**：同一规则集换个 addRuleInstance 顺序结果不同——不是 bug 是特性，**编排要有明确意图并写注释**，配 plan 回归测试锁住。
3. **公共子图消除的副作用**：共享顶点被一处 transform 影响所有引用者——语义等价所以正确，但调试时"改一处动全身"容易迷惑；必要时 `HepProgramBuilder.addCommonSubGraphElimination(false)`（视版本 API）关闭做对照实验。
4. **matchLimit 不设=裸奔**：自定义规则上线前必须设 limit 并监控触顶告警。
5. **Config 风格 toRule 每次 new**：`Config.DEFAULT.toRule()` 每次调用产生新实例；规则实例无状态可复用，但别在 onMatch 里存可变状态（并发/复用污染）。

## 9. 小结

1. RBO=确定性变换按序反复到 fixpoint（Hep）；CBO=搜索+代价（Volcano）；生产先 Hep 后 Volcano；
2. 规则=operand 模式+onMatch 变换；**transformTo 即等价性承诺**，外连接下推是契约雷区；
3. Hep 在 DAG 上跑，matchOrder/matchLimit/程序分段是它的编程接口；
4. 规则工程三律：幂等、等价、收敛；编排经验序：展开→下推→合并→裁剪；
5. "不触发"六步排查清单 + RuleMatchVisualizer，把玄学变工程。

**验收自测**：

1. 为什么 LEFT JOIN 右表上的 Filter 不能随意下推？构造一个下推后结果变化的数据例子。
2. 你的规则 operand 是 `Filter→Join`，但实际 plan 是 `Filter→Project→Join`，给出两种修法并比较优劣。
3. 分区裁剪规则如何保证幂等？如果不保证，Hep 会发生什么？

**下一篇预告**：《代价驱动优化》——全系列技术制高点：VolcanoPlanner 的 MEMO/RelSet/RelSubset、trait 协商、统计与代价，以及把 REST Adapter 升级为完整 Convention 接入 CBO。

---

*源码引用基于 calcite-1.42.0：`plan/RelOptRule.java`、`plan/RelRule.java`、`plan/RelOptRuleCall.java`、`plan/hep/HepPlanner.java`、`plan/hep/HepProgram*.java`、`rel/rules/CoreRules.java`、`rel/rules/FilterJoinRule.java`、`rel/rules/ProjectMergeRule.java`、`plan/visualizer/`。HepProgramBuilder（addMatchOrder/addRuleInstance/addMatchLimit）、HepMatchOrder 枚举、CoreRules 规则字段、Hep BOTTOM_UP 下推效果（Filter 落入 Join 左支）均已实测运行验证；分区裁剪规则为完整代码示例，落地时配 plan 断言单测。*
