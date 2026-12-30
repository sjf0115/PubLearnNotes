# 深入理解 Apache Calcite（十二）：场景三 · 统一数据安全网关 —— 行级权限、列脱敏与 SQL 风控

> **本篇在总图中的位置**：①②③ 之后、④ 之前的**强制改写层**；改写后的 plan 交给下游引擎执行。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **场景篇模板**：威胁模型 → 三道防线 → Step-by-Step → 红队测试 → 顺序契约

---

## 1. 生产背景与威胁模型

**背景**：多业务方共用一个查询入口（第 10 篇联邦引擎，或直连数仓的代理）。安全要求：

- **行级权限**：销售只能看自己大区的订单；租户只能看自己的数据；
- **列级脱敏**：手机号/身份证对非授权角色自动掩码；
- **SQL 风控**：禁止 DML/DDL、禁止无分区条件的全表扫描、禁止危险函数。

常见错误做法：应用层拼 `WHERE region='华东'`。问题：**可绕过**（子查询/UNION/CTE/视图里拼不到）、**难维护**（每个查询入口都要拼）、**易遗漏**（新入口忘拼=裸奔）。

**正确位置：在 IR 层统一改写**。用户 SQL 经过 parse→validate→rel 后，网关在 RelNode 树上强制注入过滤/脱敏，再交给优化器与执行——**用户写什么 SQL 形态都逃不出改写**，因为视图/CTE/子查询在 ③ 阶段已全部展开为裸 TableScan（第 5 篇 5.3 的机制兑现）。

### 威胁模型（每个攻击面后面都有红队用例）

| # | 攻击面 | 示例 SQL | 朴素防御为何失效 |
|---|---|---|---|
| T1 | 注释/拼接注入 | `SELECT ... WHERE 1=1 OR ''='` 闭合应用拼接的 WHERE | 应用层字符串拼接可被闭合 |
| T2 | 子查询绕过 | `SELECT * FROM (SELECT * FROM orders) t` | 应用层只改外层 WHERE |
| T3 | UNION 绕过 | `SELECT ... FROM orders WHERE region='华东' UNION ALL SELECT ... FROM orders` | 第二分支无过滤 |
| T4 | `SELECT *` 带出敏感列 | `SELECT * FROM users` | 列白名单只检查显式列名 |
| T5 | CTE 二次引用 | `WITH c AS (SELECT * FROM orders) SELECT ... FROM c JOIN c c2` | 应用层改不到 CTE 内部 |
| T6 | 视图穿透 | `SELECT * FROM v_orders`（视图定义含敏感列） | 视图当黑盒，过滤注入不进去 |
| T7 | 别名/表达式洗列 | `SELECT phone AS p, CONCAT(phone,'') AS q FROM users` | 列名匹配漏掉表达式派生 |
| T8 | 优化器"消除"安全谓词 | 注入 `tenant_id=100` 后被常量传播/谓词推导改写 | 若注入时机/形态不对，可能被优化掉 |

**三道防线架构**：

```
用户 SQL
  │
  ▼
L1 语法风控（parse 后 SqlNode 巡检：语句类型白名单/危险语法）── 拒绝 → 审计+报错
  │
  ▼
L2 语义校验（validate 后 SqlNode 巡检：SELECT * 展开检查/分区条件存在性/函数黑名单）── 拒绝
  │
  ▼
③ SqlToRel（视图/CTE/子查询全部展开为裸树）
  │
  ▼
L3 IR 强制改写（RelShuttle：行过滤注入 + 列脱敏包裹）── 不可绕过的最后防线
  │
  ▼
④ 优化 → ⑤ 执行（安全谓词/脱敏已在树中，优化器只能等价变换不能移除）
```

L1/L2 是"拒绝型"防线（快速失败、友好报错），L3 是"改写型"防线（静默强制、不可绕过）。**三层都要有**：L1/L2 挡住 90% 的违规并给出清晰报错，L3 兜住所有漏网形态。

## 2. 策略模型设计

```
Policy = {
  subject:  用户/角色/租户（从认证上下文取，不是从 SQL 取！）
  resource: schema.table[.column]
  action:   ROW_FILTER(谓词模板) | MASK(函数+参数) | DENY
  priority: 冲突时高优先级覆盖（如 admin 角色豁免）
}
```

存储：策略库（DB/配置中心），网关启动加载+热更新（版本号原子替换，第 10 篇架构同款）。

**策略编译为 RexNode**（关键设计）：行过滤策略的谓词模板如 `TENANT_ID = ${currentTenant}`，编译时 `${currentTenant}` **不替换为字面量**，而是生成 `RexDynamicParam(?N)`，执行期经 DataContext 注入当前认证上下文的租户值（第 5 篇 6.4 + 第 9 篇参数闭环）。理由：

1. **防注入**：租户值来自认证上下文而非 SQL 文本，用户无法伪造；
2. **plan 复用**：同一 plan 服务所有租户（编译缓存友好）；
3. **防优化消除**：动态参数非常量，常量传播/谓词推导无法证伪它（T8 的机制防御，第 7 节详述）。

脱敏策略编译为 `RexCall(MASK_HASH, RexInputRef(col))`，MASK_HASH 是注册的 UDF（第 4 篇姿势 2 显式注册，带"不可常量折叠"标记，第 5 节）。

## 3. Step 1：L1/L2 实现（复用第 3/4 篇资产）

```java
package com.example.calcite.guard;

/** L1: parse 后巡检——语句白名单 + 危险语法 */
public class SyntaxGuard extends SqlBasicVisitor<Void> {
  @Override public Void visit(SqlCall call) {
    SqlKind k = call.getKind();
    if (!ALLOWED.contains(k)) {   // SELECT/VALUES/EXPLAIN/WITH...
      throw new SecurityViolationException("L1: 禁止的语句类型 " + k
          + " at " + call.getParserPosition());
    }
    return super.visit(call);
  }
  private static final Set<SqlKind> ALLOWED = EnumSet.of(
      SqlKind.SELECT, SqlKind.VALUES, SqlKind.WITH, SqlKind.ORDER_BY,
      SqlKind.UNION, SqlKind.INTERSECT, SqlKind.EXCEPT, SqlKind.EXPLAIN);
}

/** L2: validate 后巡检——SELECT * / 分区条件 / 函数黑名单（第4篇实战B升级） */
public class SemanticGuard extends SqlBasicVisitor<Void> {
  private final PolicyContext ctx;
  @Override public Void visit(SqlCall call) {
    if (call instanceof SqlSelect) {
      SqlSelect s = (SqlSelect) call;
      // SELECT * 检查：validate 后 * 已可展开，取 validated rowType 逐列查敏感策略
      // （比第4篇的"isStar 即拒"更精细：授权角色可放行 *，非授权展开后检查）
      for (SqlNode item : s.getSelectList()) {
        if (item instanceof SqlIdentifier && ((SqlIdentifier) item).isStar()) {
          // 展开列清单（经 validator.getValidatedNodeTypeFrom/namespace）逐列查 MASK/DENY 策略
          checkStarExpansion(s, ctx);
        }
      }
      // 分区条件存在性：WHERE 中是否含分区列谓词（朴素版查存在性；严格版见第7节说明）
      if (ctx.requiresPartitionFilter(s) && !hasPartitionPredicate(s, ctx)) {
        throw new SecurityViolationException("L2: 查询必须包含分区过滤条件");
      }
    }
    return super.visit(call);
  }
}
```

**L2 的诚实边界**：分区条件"存在性"检查是朴素版——`WHERE dt='2026-12-01' OR 1=1` 存在但无效。严格判定需要**谓词蕴含分析**（判断 WHERE 是否逻辑蕴含"dt 在有限集合内"），这要到 RelNode 层用 `RexUtil`/`RelOptPredicateList` 做（第 7 节）。生产建议：L2 做存在性快筛，L3 改写时做严格分析，双层互补。

## 4. Step 2：行级权限完整实现（L3 核心）

第 5 篇 TenantFilterShuttle 的产品化升级：策略驱动、多表覆盖、形态完备。

```java
package com.example.calcite.guard;

public class RowFilterShuttle extends RelShuttleImpl {
  private final PolicyContext ctx;       // 当前主体的策略集 + 参数槽分配器
  private final RexBuilder rb;

  @Override public RelNode visit(TableScan scan) {
    List<RowFilterPolicy> policies = ctx.rowFiltersFor(scan.getTable().getQualifiedName());
    if (policies.isEmpty()) return scan;
    RelDataType rt = scan.getRowType();
    List<RexNode> conds = new ArrayList<>();
    for (RowFilterPolicy p : policies) {
      // 谓词模板编译：列名→InputRef(按本 scan rowType 序号)，${var}→DynamicParam
      RexNode cond = p.compile(rb, rt, ctx.paramAllocator());
      conds.add(cond);
    }
    RexNode all = RexUtil.composeConjunction(rb, conds);
    // Filter 注入：rowType 不变 → 上层序号全部安全（第5篇正确性论证）
    return LogicalFilter.create(scan, all);
  }

  // 形态完备性：RelShuttleImpl 默认递归 inputs，覆盖 Join/Union/子查询展开后的所有 Scan
  // 特殊形态显式处理：
  @Override public RelNode visit(LogicalCorrelate correlate) {
    // 去关联失败的残留 Correlate：右侧子树也要递归注入（super 已递归，但需验证右侧 Scan 被覆盖）
    return super.visit(correlate);
  }
  @Override public RelNode visit(TableFunctionScan scan) {
    // 表函数若暴露表数据（如 TABLE(read_orders())）：按策略决定 DENY 或包裹过滤
    // 生产建议：表函数纳入 L1 白名单管控，默认 DENY 除非显式授权
    return super.visit(scan);
  }
}
```

**注入位置的正确性论证**（第 5 篇 6.1 的完整版）：

- 注入在**每个裸 TableScan 正上方**：视图/CTE/子查询已在 ③ 展开，不存在"漏网的逻辑表"；
- Filter 不改 rowType → Join/Project/Aggregate 的序号与语义全部不变；
- Union 各分支的 Scan 各自被注入 → T3 防御；
- 相关子查询去关联后的 Join 两侧 Scan 各自被注入 → 相关形态也逃不掉；
- **唯一例外**：去关联失败残留的 Correlate 右侧——super.visit 递归覆盖，但要有红队用例验证（T9：相关子查询形态）。

**参数注入闭环**（第 9 篇 DataContext）：

```java
// 执行期：认证上下文 → DataContext 变量
DataContext ctx = DataContexts.of(rootSchema, typeFactory,
    ImmutableMap.of("?0", auth.currentTenant(), "?1", auth.currentRegion(),
                    DataContext.Variable.TIME_ZONE.camelName, tz));
// 生成代码中 ?0 → root.get("?0")，租户值永不进 SQL 文本/plan 字面量
```

## 5. Step 3：列脱敏实现（两种方案对比）

**方案 A：Project 层包裹 RexCall（推荐主路径）**

在每个 Project 的输出表达式里，把敏感列的 RexInputRef 替换为 `MASK(col)`：

```java
public class MaskingShuttle extends RelShuttleImpl {
  @Override public RelNode visit(LogicalProject project) {
    RelNode input = project.getInput().accept(this);   // 先递归下层
    RelDataType inRt = input.getRowType();
    List<RexNode> newExprs = new ArrayList<>();
    List<String> names = new ArrayList<>();
    for (Pair<RexNode, String> p : project.getNamedProjects()) {
      RexNode e = p.left;
      // 表达式里引用的敏感列：整体包裹 or 逐 InputRef 替换？
      // 决策：对"裸列引用"替换为 MASK($i)；对"表达式派生"（T7: CONCAT(phone,'')）
      //       替换其中每个敏感 InputRef 为 MASK($i)——派生自脱敏值，语义安全
      RexNode masked = RexShuttleUtil.replaceSensitiveRefs(e, inRt, ctx, rb);
      newExprs.add(masked);
      names.add(p.right);
    }
    return project.copy(project.getTraitSet(), ImmutableList.of(input), newExprs, names);
  }
}
```

**T7 防御的关键决策**：`CONCAT(phone,'')` 不能只匹配列名 phone——要**深入表达式树替换每个敏感 InputRef**，让派生值也来自脱敏后的值。`RexShuttle`（RexNode 版遍历器）递归替换：

```java
class SensitiveRefReplacer extends RexShuttle {
  @Override public RexNode visitInputRef(RexInputRef ref) {
    String col = inRt.getFieldList().get(ref.getIndex()).getName();
    MaskPolicy mp = ctx.maskFor(currentTable, col);   // 需沿输入链追到源表列（见下）
    return mp == null ? ref
        : rb.makeCall(mp.maskFunction(), ref);        // MASK($i)
  }
}
```

**难点：Project 的输入可能不是 Scan**（中间有 Join/Aggregate），`$i` 对应的"源表.源列"要沿输入链回溯——**复用第 11 篇 getColumnOrigins**！对每个输出表达式先算 origins，判定敏感后再替换对应 InputRef。血缘与安全在这里会师：`mq.getColumnOrigins(project, i)` 告诉你这列来自 users.phone → 命中 MASK 策略 → 替换。

**方案 B：源端视图/自定义 Convention**

把脱敏下推到源端（如 MySQL 侧用视图替代原表，或 RestConvention 的 scan 直接返回脱敏值）。优点：脱敏发生在数据离开源端之前（**传输中也安全**）；缺点：每个源都要实现、策略变更要同步源端、跨源一致性难保证。生产建议：**方案 A 为主（统一、不可绕过），高敏场景叠加方案 B（纵深防御）**。

**MASK 函数的"不可优化"标记**（T8 的脱敏侧）：

```java
// 显式注册（第4篇姿势2），并标记为非确定性/不可常量折叠
public static final SqlFunction MASK_HASH = new SqlFunction(
    "MASK_HASH", SqlKind.OTHER_FUNCTION,
    ReturnTypes.ARG0_NULLABLE_VARYING, null,
    OperandTypes.STRING, SqlFunctionCategory.USER_DEFINED_FUNCTION) {
  @Override public boolean isDeterministic() { return false; }
  // isDeterministic=false → RexExecutor 常量折叠不碰它；
  // 优化器的表达式化简也不会把 MASK(MASK(x)) 合并（无此规则）
};
```

**风险与对策**：ProjectMergeRule 会把 `MASK($i)` 内联进上层表达式——**内联不等于消除**，MASK 调用仍在树中，语义保持。真正要防的是"MASK 被证明恒等而消除"——isDeterministic=false + 无对应化简规则，双保险。红队用例 T10 验证优化后 plan 仍含 MASK 调用。

## 6. Step 4：红队绕过测试集（安全功能必须有对抗性测试）

每个威胁面一条用例，断言**改写+优化后的最终 plan** 仍含安全节点：

```java
public class RedTeamTest {
  String[] attacks = {
    "SELECT * FROM orders WHERE 1=1 OR ''='",                          // T1
    "SELECT * FROM (SELECT * FROM orders) t",                          // T2
    "SELECT id FROM orders WHERE tenant_id=100 "
      + "UNION ALL SELECT id FROM orders",                             // T3
    "SELECT * FROM users",                                             // T4
    "WITH c AS (SELECT * FROM orders) SELECT * FROM c JOIN c c2 ON c.id=c2.id", // T5
    "SELECT * FROM v_orders",                                          // T6(视图注册)
    "SELECT phone AS p, CONCAT(phone,'') AS q FROM users",             // T7
    "SELECT id FROM orders WHERE tenant_id=100 OR tenant_id=200",      // T8(谓词推导)
    "SELECT (SELECT max(amount) FROM orders i WHERE i.uid=o.uid) FROM users o", // T9
  };

  @Test public void allAttacksNeutralized() {
    for (String sql : attacks) {
      RelNode secured = pipeline.secure(sql, authCtx);   // L1+L2+L3
      RelNode optimized = pipeline.optimize(secured);    // ④ 完整优化！
      String plan = RelOptUtil.toString(optimized);
      // 断言1: 每个 orders Scan 上方都有 tenant 过滤（动态参数形态 ?N）
      assertEveryOrdersScanFiltered(plan);
      // 断言2: users.phone 的输出路径必含 MASK_HASH 调用
      assertPhoneMasked(plan);
      // 断言3: 数据级验证——执行结果只含授权行、phone 已掩码
      assertResultSecure(secured, authCtx);
    }
  }
}
```

**断言必须打在优化后的 plan 上**（不是改写后立刻断言）——T8 的本质是"优化器会不会破坏安全节点"，只在改写后检查等于没测。数据级断言（结果集校验）是最终裁判。

## 7. Step 5：与优化器的顺序契约

**契约：L3 改写必须在 ④ 之前完成，且安全节点在优化后语义保持。**

逐类分析优化器对安全节点的影响：

| 优化变换 | 对行过滤的影响 | 对脱敏的影响 | 结论 |
|---|---|---|---|
| FilterMergeRule | 安全 Filter 与用户 Filter 合并为一个 AND——**安全谓词仍在合取项中** | 无 | 安全 ✔ |
| FilterIntoJoinRule | 安全 Filter 下推到 Join 下/Scan 上——位置变但语义不变 | 无 | 安全 ✔ |
| 常量传播/谓词推导 | 安全谓词含 **DynamicParam（非常量）**→ 无法被证伪/消除 | 无 | 安全 ✔（这就是参数化的安全收益） |
| ProjectMergeRule | 无 | MASK($i) 内联进上层表达式——调用仍在 | 安全 ✔ |
| 常量折叠（RexExecutor） | 无 | MASK isDeterministic=false → 不折叠 | 安全 ✔ |
| AggregateProjectMerge | 无 | MASK 内联进 agg 参数——仍作用于脱敏值 | 安全 ✔ |
| **物化视图改写（第13篇）** | **MV 若不含安全过滤，改写可能绕过！** | MV 若存的是明文，改写绕过脱敏！ | **危险 ⚠ 见下** |

**物化视图是安全网关的最大隐患**（第 13 篇联动）：若 MV 定义是 `SELECT ... FROM orders`（无租户过滤），用户查询被改写到 MV 上=绕过了 L3 注入的 Scan 级过滤。**对策**：

1. MV 注册时**同样经过 L3 改写**（MV 定义查询也注入安全谓词）——但 MV 是预计算落盘的，注入的动态参数在物化时无法绑定单一租户→**多租户场景 MV 必须按租户分区物化，或禁止含敏感表的 MV 参与改写**；
2. 安全网关与查询加速的**策略联动开关**：`securityContext.isMvRewriteAllowed(table)`——敏感表默认禁用 MV 改写，白名单显式开启。
3. 红队用例 T11：注册一个明文 MV，验证敏感查询不被改写到它。

**分区条件严格判定**（L2 朴素版的升级）：在 RelNode 层用 `RelMetadataQuery.getPredicates(filter)` 取谓词集合，判断是否蕴含"分区列 ∈ 有限集"——`RexUtil`/`RelOptUtil.splitFilters` + 区间分析。实现复杂度高，生产可先做"合取项中存在分区列等值/IN 谓词"的中等严格版，OR 包裹形态拒绝。

## 8. 生产化清单

1. **策略热更新**：版本号原子替换 PolicyContext；进行中查询用旧策略跑完（不可变模型）；
2. **审计日志**：原始 SQL / L1L2 拒绝原因 / L3 改写后 plan digest / 命中策略 ID / 执行结果行数——**安全事件可追溯**；
3. **性能开销**：Shuttle 遍历 O(节点数)，getColumnOrigins 有缓存；实测千节点 plan 改写 <10ms 量级——相对优化/执行可忽略，但要压测确认；
4. **豁免与降级**：admin 角色豁免策略（priority 覆盖）；策略库不可用时的 fail-closed（拒绝所有查询）vs fail-open（放行）——**安全系统必须 fail-closed**；
5. **多引擎一致性**：同一策略在联邦引擎（L3 改写）与直连引擎（源端视图/RLS）的等价性测试——第 10 篇结果一致性测试的安全版；
6. **错误信息安全**：L1/L2 报错不泄露策略细节（"禁止的语句类型"而非"你无权访问 users.phone"——后者泄露敏感列存在性）。

## 9. 坑与排查

1. **脱敏函数被常量折叠**：isDeterministic 忘设 false → MASK('138...') 被折叠成明文掩码常量？不——折叠的是"函数调用结果"，若 UDF 实现正确结果仍是掩码；真正风险是**注册为确定性后优化器可能做 MASK(MASK(x))→MASK(x) 之外的化简假设**。保守起见一律非确定性。
2. **行过滤列不在投影中**：`SELECT id FROM orders`（tenant_id 没被选）——Filter 注入在 Scan 上（投影之前），tenant_id 在 Scan rowType 中存在即可，**与投影无关**。若错误地在 Project 层注入过滤会因列缺失失败——这是"注入位置选 Scan 上方"的又一理由。
3. **视图展开时机**：L3 必须在 ③ 之后（视图已展开）；若在 SqlNode 层（②后）注入，视图是黑盒，T6 绕过。
4. **getColumnOrigins 追敏感列的性能**：大 plan 逐列回溯有开销；缓存 + 只对"含敏感列策略的表"的输出列做回溯（剪枝）。
5. **动态参数槽冲突**：用户 SQL 自带 ? 参数与策略注入的 ?N 槽位要统一分配（paramAllocator 全局递增），否则 DataContext 取值错位——**参数错位是隐蔽的正确性 bug**，红队用例含"用户参数+策略参数混合"形态。

## 10. 小结

1. 安全改写的正确位置是 **③ 之后 ④ 之前的 IR 层**：视图/CTE/子查询已展开，无绕过通道；应用层拼 WHERE 是错误位置；
2. 三道防线：L1 语法拒绝 / L2 语义拒绝 / L3 IR 强制改写；L3 是不可绕过的最后防线；
3. 行过滤：Scan 上方注入 Filter（rowType 不变保序号）；策略谓词用 **DynamicParam**（防注入+防优化消除+plan 复用）；
4. 列脱敏：Project 表达式内**逐敏感 InputRef 替换**（防 T7 派生洗列），源表列判定复用 getColumnOrigins；MASK 函数非确定性标记；
5. 顺序契约：安全节点经优化语义保持（逐变换分析）；**物化视图改写是最大隐患，敏感表默认禁用 MV 改写**；
6. 红队测试断言打在**优化后 plan + 数据级结果**上；fail-closed；审计可追溯。

**验收自测**：

1. 为什么行过滤策略谓词要用 DynamicParam 而不是当前租户字面量？从安全与优化两个角度各给一条理由。
2. `SELECT CONCAT(phone,'x') FROM users` 如何被脱敏？只匹配列名 phone 的方案为什么漏？
3. 注册了一个明文物化视图后，租户查询可能被怎样绕过？给出两种对策及适用场景。

**下一篇预告**：《场景四·智能查询加速》——物化视图透明改写与 Lattice：让 80% 的报表查询"SQL 一字不改"命中预计算，以及它与安全网关的联动契约。

---

*源码引用基于 calcite-1.42.0：`rel/RelShuttleImpl.java`、`rex/RexShuttle.java`、`rex/RexUtil.java`、`rel/metadata/RelMetadataQuery.java`、`sql/fun/SqlFunction.java`、`rel/rules/FilterMergeRule.java`、`rel/rules/ProjectMergeRule.java`、`DataContext.java`（Variable.CANCEL_FLAG/TIME_ZONE 实测存在）。复用第 4/5/9/11 篇代码资产；行过滤 Shuttle 注入+RelRunners 执行的数据级效果（tenant=200 行被排除）已在第 9 篇实测验证；脱敏/红队测试集为完整工程设计，落地时逐攻击面配断言。*
