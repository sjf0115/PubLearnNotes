# 深入理解 Apache Calcite（八）：代价驱动优化 —— VolcanoPlanner、Trait 体系与统计信息

> **本篇在总图中的位置**：④ Optimize 下半场，全系列技术制高点。逻辑 RelNode → 目标 Convention 的物理 RelNode，按代价择优。
> **难度**：★★★ 硬核 | **基准版本**：Calcite 1.42.0 | **实战**：REST Adapter 升级完整 Convention 接入 CBO

---

## 1. Volcano/Cascades：30 分钟白话版

读 Calcite 实现前，先把论文思想压缩成四个概念（Goetz Graefe 的 Volcano/Cascades 优化器框架）：

**（1）MEMO：把"所有候选计划"压缩存储。** 三张表 JOIN 有 12 种 join 顺序，每种还有算法变体——候选计划指数级，但**子结构大量重复**。MEMO 用"等价集合"共享子结构：`Join(A,B)` 这个子计划不管出现在哪个候选里，只存一份。

**（2）Group（等价类）：逻辑等价的节点归一组。** `Join(A,B)` 与 `Join(B,A)`（inner）逻辑等价 → 同组。组的代表是"逻辑表达式"，组内每个具体节点是一个候选实现。

**（3）规则生成候选，代价选择候选。** 规则（JoinCommute/JoinAssociate/物理化规则）不断往组里添加新候选；每个候选有代价（自身代价+输入最优代价）；搜索目标是"根组在满足物理要求下的最小代价候选"。

**（4）自顶向下 + 分支限界。** 从根开始，带着"代价上限"和"物理属性要求"（排序/分布/Convention）向下递归求各输入的最优实现；超过上限的分支直接剪掉。物理属性不满足时插入 enforcer（如 Sort）或选择天然满足的候选（如有序索引扫描）。

**玩具手推**：`A ⨝ B ⨝ C`，rowCount A=100, B=10000, C=10。
- 候选 1：(A⨝B)⨝C，中间结果 ~1000 行；候选 2：(A⨝C)⨝B，中间结果 ~10 行。
- 代价模型粗估"处理行数"：候选 2 明显更小 → 选 (A⨝C)⨝B。
- 若要求输出按 A.x 排序：候选 2 的 hash join 不保序 → 加 Sort（enforcer，代价+排序成本）；若 A 有按 x 有序的扫描且用 merge join 可保序 → 可能更优。**这就是 trait 协商的雏形**。

Calcite 的 VolcanoPlanner 是这个框架的工程实现（带大量实用简化）。下面对着源码把四个概念落地。

## 2. VolcanoPlanner 走读（放慢节奏）

### 2.1 RelSet vs RelSubset：最容易混淆的概念，专图讲透

```
RelSet（等价类 = 论文的 group）
  │  "这些节点逻辑上等价"
  ├── RelSubset #1 [convention=NONE]        ← 逻辑候选们
  │     ├── LogicalJoin(A,B)
  │     └── LogicalJoin(B,A)
  ├── RelSubset #2 [convention=ENUMERABLE]  ← 同一等价类的"可枚举执行"候选们
  │     ├── EnumerableHashJoin(A,B)
  │     └── EnumerableNestedLoopJoin(B,A)
  └── RelSubset #3 [convention=ENUMERABLE, collation=[x ASC]]
        └── EnumerableMergeJoin(...)        ← 还满足排序要求的候选
```

- **RelSet = 逻辑等价类**：里面所有节点（无论物理形态）代表同一个结果。
- **RelSubset = RelSet 内按 trait 组合分的子集**："这个等价类中，满足某组物理属性的候选集合"。**每个 subset 维护自己的 best（最小代价节点）与 bestCost**。

为什么要 subset？因为"最优"是**相对物理要求**的：根要 ENUMERABLE+无序，和某个父节点要 ENUMERABLE+按 x 有序，最优候选可能不同。subset 让"同一等价类在不同要求下的最优"各自缓存。

**读 dump 的口诀**：`Set#N` 是等价类，`Subset#N.type` 看 trait；`*` 标记 best。第 7 节给 dump 实例。

### 2.2 register：节点如何入组

```
planner.setRoot(rel) / changeTraits / ensureRegistered:
  register(rel):
    1. 递归注册 inputs
    2. 算 digest → mapDigestToRel 查重
       ├─ 已存在 → 返回已有节点（共享！DAG 由此形成）
       └─ 新节点 → 找等价 RelSet:
            - 由"等价推断"（如 JoinCommute 的 transformTo 带 equivalence hints）
            - 或新建 RelSet
    3. 节点加入 set，按 traitSet 归入/新建 RelSubset
    4. 触发规则队列：以该节点为根的模式匹配入队
```

要点：**digest 判重是共享与收敛的基础**（第 5 篇 digest 概念在此兑现）；`transformTo(newRel, equivalences)` 的第二个参数告诉 planner"新旧节点等价"，从而归入同一 set——**自定义规则若不提供等价信息，planner 可能把等价计划当不同组，搜索空间浪费甚至找不到最优**。CoreRules 的规则都正确处理了这点；自己写"重排类"规则时要留心。

### 2.3 RuleQueue：规则调度的优先级

规则匹配事件（节点×规则）进 `RuleQueue`，按 **importance** 排序弹出执行。importance 由节点在"当前最优计划路径"上的重要性传播计算（根最重要，越靠近根/越可能在最优路径上的节点越优先）。效果：**先优化大概率有用的分支**，配合代价上限剪枝，避免在垃圾分支上浪费规则应用。

`VolcanoPlanner` 的 `ruleQueue` 可通过 `dump` 观察；规则应用次数上限由 `cancel`/迭代控制。**规则爆炸**（候选组合失控）时 importance 剪枝是第一道闸，第二道是你自己的规则守卫（第 7 篇幂等律）。

### 2.4 findBestExp：自顶向下收敛

```
findBestExp():
  循环:
    1. 从 RuleQueue 弹规则应用 → transformTo → 新候选入组 → 更新各 subset 代价
    2. 代价传播: 节点 bestCost = selfCost + Σ inputs 在"所需 trait subset"下的 bestCost
       （自顶向下递归，带 costLimit 剪枝；输入要求由父节点 computeRequiredTraits 决定）
    3. 直到根 subset 的 best 收敛且队列无高价值规则
  返回根 subset.best（物理树）
```

**"infinite cost" 死局**：某 subset 找不到任何满足 trait 的候选 → bestCost=∞ → 向上传染 → 根无解。经典报错：

```
There are not enough rules to produce a node with desired properties:
convention=ENUMERABLE, sort=[...]
```

三种病因（第 8 节详述）：缺物理化规则、缺 enforcer（Sort/Exchange 类规则）、trait 要求不可满足（如要求分布但没有分布算子）。

## 3. 代价模型

`RelOptCost` 三元组：**rowCount（处理行数）+ cpu + io**。默认实现 `VolcanoCost`：

```
节点代价 = computeSelfCost(planner, mq) + Σ 输入子集的最优代价
```

`computeSelfCost` 由各物理算子实现。看两个典型：

```java
// EnumerableTableScan: 代价 ≈ 行数（扫多少行）
mq.getRowCount(this)  → makeCost(rowCount, rowCount, 0)

// EnumerableHashJoin: build 侧物化 + probe 侧流式
// selfCost ≈ leftRowCount + rightRowCount（建哈希表+探测）
// 而 NestedLoopJoin ≈ leftRowCount * rightRowCount（乘积！）
```

**这就是"统计缺失=灾难"的机制**：rowCount 全靠 `RelMetadataQuery`（第 5 节），你的 REST 表不给统计 → 默认 100 行 → hash/nlj 代价差不多、join 顺序乱选。默认公式"不准但够用"的含义：它不模拟真实 CPU/IO 硬件，但**相对大小关系**通常正确（乘积 vs 加和、大表 vs 小表），足以选出合理 plan。何时必须自定义 CostFactory：你的执行体系代价结构根本不同（如分布式 shuffle 主导、内存受限、源端 API 按调用次数计费）——实现 `RelOptCostFactory` 并在 planner 构造时传入。

## 4. Trait 体系与协商

Trait = 物理属性。三个内置 TraitDef：

| Trait | 含义 | 典型值 |
|---|---|---|
| **Convention** | 属于哪个执行体系（"品牌"） | NONE(逻辑)/ENUMERABLE/JDBC/自定义 |
| **RelCollation** | 输出排序 | [x ASC, y DESC] / EMPTY |
| **RelDistribution** | 数据分布 | SINGLETON/HASH(x)/ANY |

（Flink 还加了 changelog mode 等自定义 trait——第 14 篇。）

**协商机制**：父节点声明"我需要输入满足 trait T"（`computeRequiredTraits`/trait 替换），planner 在输入等价类的 subset 里找满足 T 的候选：

```
Sort 要求输入 convention=ENUMERABLE（无排序要求，自己负责排）
  → 找 ENUMERABLE subset 的 best
Join(merge) 要求两侧 collation=[k ASC]
  → 找 ENUMERABLE+collation subset:
     ├─ 有天然有序的候选（如索引扫描）→ 直接用
     └─ 没有 → AbstractConverter 展开: 插入 EnumerableSort（enforcer）
        Sort 的代价计入该候选总代价 → 与其他候选比价
```

`AbstractConverter` 是"占位的可转换节点"：register 时若目标 subset 无候选，planner 放入 converter，规则队列随后用 **ConverterRule** 把它展开成真实物理节点（可能带 enforcer）。**ConverterRule 是 Convention 切换的桥梁**：

```java
// EnumerableConverterRule: 任意逻辑节点 → Enumerable 物理版（经对应规则）
// JdbcToEnumerableConverterRule: Jdbc 物理子树 → Enumerable（把 JDBC 结果拉回 Calcite 侧）
```

第 6 篇联邦 plan 里 `JdbcToEnumerableConverter` 就是它——**跨 Convention 边界必有 Converter**，读 plan 找汇合点就看它。

## 5. RelMetadataQuery：统计与元数据全景

`RelMetadataQuery`（经 `rel.getCluster().getMetadataQuery()` 获取）是优化器的"情报部门"，按算子类型分派到 `RelMd*` provider：

| 元数据 | Provider | 用途 | 关键公式/行为 |
|---|---|---|---|
| rowCount | RelMdRowCount | 代价基础 | Scan=Table.getStatistic（缺省 100）；Filter=输入×selectivity；Join=左×右×joinSelectivity；Aggregate=分组数估计 |
| selectivity | RelMdSelectivity | Filter/Join 选择性 | `=`: 1/max(NDV左,NDV右)（无 NDV 时默认 0.1 量级）；`>`/`<`: 默认 0.5 量级；AND 乘积、OR 容斥 |
| uniqueKeys | RelMdUniqueKeys | 聚合裁剪/去重消除 | 主键/唯一约束传播 |
| **columnOrigins** | **RelMdColumnOrigins** | **列级血缘（第 11 篇主角）** | Project:表达式引用的输入列递归回溯；Join:序号映射到两侧；Union:各分支对齐列并集；Aggregate:group 列回溯、agg 参数回溯；TableScan:落到 (表,列) |
| columnUniqueness/minMax/predicates... | 各 RelMd* | 高级优化 | 按需 |

**实验：统计缺失的影响**（第 6 篇 REST 表）：

```java
// 不实现 getStatistic: mq.getRowCount(restScan) = 100.0
// 实现返回 4_000_000: join 顺序/算法选择立刻改变
// 用 RelOptUtil.toString(plan, ALL_ATTRIBUTES) + explain(METADATA) 打印前后 plan diff
```

自定义统计：实现 `MetadataProvider`（反射注册 RelMd 风格方法）或 `RelMetadataProvider` 链（`ChainedRelMetadataProvider`），替换/增强默认 provider——Hive CBO 的 `HiveRelMd*` 就是这么干的（第 14 篇）。

## 6. 实战：REST Adapter 升级完整 Convention

承接第 6 篇路线③的 RestOrdersTable，升级为路线④：让 Volcano **按代价决定**把 Filter/Project 推给 REST 侧。

### 6.1 三件套 + 表改造

```java
// 1) Convention 定义（携带 RestClient 标识，同"源"才合并下推——学 JdbcConvention）
public class RestConvention extends Convention.Impl {
  public static final RestConvention INSTANCE =
      new RestConvention("REST", RestRel.class);
  private RestConvention(String name, Class<? extends RelNode> relClass) {
    super(name, relClass);
  }
}

// 2) 表改为 TranslatableTable
public class RestOrdersTable extends AbstractTable implements TranslatableTable {
  @Override public RelNode toRel(RelOptTable.ToRelContext ctx, RelOptTable table) {
    return RestTableScan.create(ctx.getCluster(), table);   // 初始: 全扫物理节点
  }
}

// 3) 物理 Scan：携带下推状态 + computeSelfCost 体现下推收益
public class RestTableScan extends TableScan implements RestRel {
  final ImmutableList<RexNode> pushedFilters;   // 已下推谓词
  final int[] pushedProjects;                    // 已下推投影(null=全列)

  @Override public RelOptCost computeSelfCost(RelOptPlanner planner, RelMetadataQuery mq) {
    double rows = mq.getRowCount(this);
    double selectivity = pushedFilters.isEmpty() ? 1.0
        : estimateSelectivity(pushedFilters, mq);            // 下推后返回行数更少
    double cols = pushedProjects == null ? getRowType().getFieldCount()
        : pushedProjects.length;
    // 代价 ≈ 网络传输行数×列数 + API 调用基础成本
    return planner.getCostFactory().makeCost(
        rows * selectivity * cols, rows * selectivity, 0);
  }
  // copy/prune 方法：造带新下推状态的新实例（不可变模型）
}
```

### 6.2 规则集

```java
// Filter 下推: LogicalFilter + RestTableScan → RestTableScan(filters+=可翻译谓词)
//   白名单翻译逻辑复用第6篇；不可翻译的谓词保留为上层 Filter
public class RestFilterRule extends RelRule<RestFilterRule.Config> {
  @Override public void onMatch(RelOptRuleCall call) {
    Filter filter = call.rel(0); RestTableScan scan = call.rel(1);
    // 拆分可下推/残余；若无可下推项 return（幂等守卫：scan 已含该谓词也 return）
    RestTableScan newScan = scan.withFilters(translatable);
    RelNode result = residual.isEmpty() ? newScan
        : filter.copy(filter.getTraitSet(), ImmutableList.of(newScan)); // 残余保留
    call.transformTo(result);
  }
}
// Project 下推: RestProjectRule 同理
// Converter: 逻辑→Rest 的入口规则
public class RestTableScanConverterRule extends ConverterRule { /* LogicalTableScan(REST表)→RestTableScan */ }
// Rest→Enumerable 的边界 Converter（把 REST 结果拉回 Calcite 执行体系）
public class RestToEnumerableConverterRule extends ConverterRule { /* ... */ }
public class RestToEnumerableConverter extends AbstractConverter implements EnumerableRel {
  // implement(): 生成"调用 RestClient 拉数(带下推参数) → Enumerable"的代码（第9篇接线）
}
```

### 6.3 接入 Volcano 与对比

```java
VolcanoPlanner planner = new VolcanoPlanner();
planner.addRelTraitDef(ConventionTraitDef.INSTANCE);
for (RelOptRule r : ImmutableList.of(
    RestTableScanConverterRule.INSTANCE, RestFilterRule.Config.DEFAULT.toRule(),
    RestProjectRule.Config.DEFAULT.toRule(), RestToEnumerableConverterRule.INSTANCE,
    CoreRules.FILTER_INTO_JOIN,
    EnumerableRules.ENUMERABLE_JOIN_RULE, EnumerableRules.ENUMERABLE_PROJECT_RULE,
    EnumerableRules.ENUMERABLE_FILTER_RULE, EnumerableRules.ENUMERABLE_AGGREGATE_RULE,
    EnumerableRules.ENUMERABLE_TABLE_SCAN_RULE /*内存表用*/)) {
  planner.addRule(r);
}
planner.setRoot(logicalPlan);
RelNode best = planner.findBestExp();
```

**Hep vs Volcano plan diff 实验**：同一查询（REST 表 400 万行统计 + 内存 USERS 3 行），Hep 版（第 6 篇路线③）Filter 留在 Calcite 侧执行期传参；Volcano 版 Filter 被 RestFilterRule 吃进 RestTableScan、且 join 顺序把小表 USERS 放 build 侧。**代价数字用 explain(METADATA) 打印出来对照**——这是"CBO 按代价决策"的直观实证。

## 7. CBO 调试

**dump 读法**（`((VolcanoPlanner)planner).dump(PrintWriter)` 或日志）：

```
Root: rel#7:Subset#3.ENUMERABLE.[]
Set#0: {LogicalTableScan(ORDERS), RestTableScan(ORDERS, filters=[=($1,1)])}
  Subset#0.NONE: best=LogicalTableScan cost=4000000
  Subset#0.REST: best=RestTableScan(filters) cost=40000   ← 下推后代价降两个量级
Set#1: {LogicalJoin(...), LogicalJoin(commuted), EnumerableHashJoin(...), ...}
  Subset#1.ENUMERABLE.[]: *best=EnumerableHashJoin(USERS, RestToEnumerableConverter(...))
```

看三件事：等价类里有哪些候选（规则有没有生成）、各 subset 的 best 与代价（统计对不对）、根 best 的物理树（trait 满不满足）。

**"代价对不上/选错 join 序"排查**：统计缺失（第 5 节实验）→ selectivity 估算偏差（等值谓词 NDV 未知）→ computeSelfCost 公式没体现你的真实成本 → 规则没生成更优候选（第 7 篇排查清单复用）。

## 8. 坑与排查

1. **"There are not enough rules..." 三种病因**：
   - 缺物理化规则：某逻辑算子（如 LogicalWindow）没有对应 Enumerable 规则 → 补规则或改写查询避开；
   - 缺 Converter：跨 Convention 边界没有 XxxToEnumerableConverterRule → 补；
   - trait 不可满足：要求 collation 但没有 Sort 规则/enforcer → 加 EnumerableRules.ENUMERABLE_SORT_RULE；要求 distribution 但单机体系根本没有分布算子 → 别声明该 trait。
   报错信息会列出缺失的 trait 与"最接近的候选"，**对着最接近候选找差的那个 trait** 是最快定位法。
2. **规则爆炸**：JoinAssociate+JoinCommute 全开且表多 → 候选组合爆炸、优化耗时飙升。对策：限制 join 重排规则只对 inner/小表数开启、设 `planner.setCancelFlag`/迭代上限、Hep 预处理先裁剪。
3. **digest 冲突/等价误判**：自定义节点 digest 没包含关键状态（如 pushedFilters）→ 不同下推状态被当同一节点共享，**结果错误**。规范：digest 必须覆盖全部语义相关字段（copy 时同步）。
4. **统计默认值陷阱**：100 行兜底 + 0.1 选择性兜底叠加，误差可达数个量级。生产 Adapter 的 rowCount 是底线，NDV 是进阶。
5. **metadata 缓存失效**：RelMetadataQuery 有缓存；plan 变换后旧缓存可能过期——planner 内部会清，但你在规则里手动查 mq 时注意用当前节点的 cluster query，别缓存跨变换复用。

## 9. 小结

1. Volcano=MEMO 等价类搜索：**RelSet 逻辑等价、RelSubset 按 trait 分组各自择优**；digest 判重共享，RuleQueue 按 importance 调度，findBestExp 自顶向下带界剪枝；
2. 代价=rowCount/cpu/io 三元组，computeSelfCost+输入最优代价递归；默认公式重"相对关系"轻绝对精度；
3. Trait 协商：Convention/Collation/Distribution；不满足→Converter/enforcer 展开并计价；**跨 Convention 边界必有 Converter**；
4. RelMetadataQuery 是情报部门：rowCount/selectivity 决定代价，**columnOrigins 是第 11 篇血缘的主角**；统计缺失=plan 灾难；
5. 自定义 Convention 三件套：物理 Scan(带 cost)+下推规则+ConverterRule；"not enough rules" 按缺失 trait 定位。

**验收自测**：

1. 同一 RelSet 里为什么会有多个 RelSubset？举一个"两个 subset 的 best 不同"的具体场景。
2. REST 表不给统计时 join 顺序可能怎么错？给出从 getStatistic 到 computeSelfCost 到 findBestExp 的完整影响链。
3. 报错 "not enough rules ... convention=ENUMERABLE, sort=[0]"，你的快速定位三步是什么？

**下一篇预告**：《执行引擎与 Avatica》——物理 plan 如何变成 Java 代码跑起来：Janino 代码生成走读、算子内存边界、DataContext 参数闭环，以及把整个工程包装成 JDBC 服务。

---

*源码引用基于 calcite-1.42.0：`plan/volcano/VolcanoPlanner.java`、`RelSet.java`、`RelSubset.java`、`RuleQueue.java`、`plan/RelOptCost*.java`、`rel/trait/`（ConventionTraitDef/RelCollationTraitDef/RelDistributionTraitDef）、`rel/metadata/RelMd*.java`、`adapter/enumerable/EnumerableRules.java`、`adapter/jdbc/JdbcToEnumerableConverterRule.java`。VolcanoPlanner（addMaterialization/addRelTraitDef/findBestExp/dump）、trait 类、RelMd* provider、EnumerableRules 字段均已实测核对存在；自定义 RestConvention 三件套为完整代码示例，端到端 CBO 对比落地时实跑。*
