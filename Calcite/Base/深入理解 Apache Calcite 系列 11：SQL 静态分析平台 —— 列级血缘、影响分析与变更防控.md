# 深入理解 Apache Calcite（十一）：场景二 · SQL 静态分析平台 —— 列级血缘、影响分析与变更防控

> **本篇在总图中的位置**：只用 ①②③ 前三段，④⑤ 完全不碰。**不执行任何 SQL**。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **场景篇模板**：需求 → 机制 → Step-by-Step → 脏现实 → 平台化

---

## 1. 生产背景与需求定义

**背景**：数据平台每天跑数千个 ETL 任务。三个高频痛点：

- **变更防控**：上游要改 `orders.amount` 的口径/类型，不知道会波及哪些下游任务与报表；
- **口径追溯**：监管/审计问"这张报表的 `total_amount` 字段到底来自哪些上游列、经过什么变换"；
- **资产盘点**：哪些表没人用（可下线）、哪些列被高频引用（重点保障）。

三个痛点指向同一个基础设施：**列级血缘（column-level lineage）**——边集 `(目标表.目标列 ← 源表.源列, 变换表达式)`。表级血缘是列级血缘按表聚合的粗化视图。

**关键认知（本篇的灵魂）**：血缘分析只需要 **Parse → Validate → SqlToRel** 三段。拿到 RelNode 树后，用 `RelMetadataQuery.getColumnOrigins` 回溯每个输出列的来源——**全程不需要一行真实数据，不需要执行引擎，不需要优化器**。第 2 篇"Planner 可任意前缀组合"、第 4 篇"CatalogReader 只要 rowType"两个伏笔在此兑现。

很多团队为此自研正则/ANTLR 裸解析器，然后在别名、子查询、`SELECT *`、UNION 上逐个翻车——下面先看翻车现场。

## 2. 为什么正则/裸 AST 方案会死

**错例 1：别名与 `*`**

```sql
INSERT INTO report
SELECT * FROM (SELECT o.*, u.region AS r FROM orders o JOIN users u ON o.uid=u.id) t
```

正则提取表名能拿到 orders/users，但 `report` 的每一列来自谁？`*` 展开需要**两张表的完整列清单与顺序**（元数据），`o.*` 与 `u.region` 的拼接顺序决定目标列对齐——裸 AST 没有语义绑定，做不到。

**错例 2：UNION 对齐**

```sql
INSERT INTO tgt SELECT a, b FROM t1 UNION ALL SELECT x, y FROM t2
```

tgt 第 1 列 ← t1.a **和** t2.x（按位置对齐，不是按名字！）。裸 AST 要自己实现 UNION 列对齐规则；Calcite 的 SetopNamespace + RelMdColumnOrigins 已经做对了。

**错例 3：表达式与子查询**

```sql
SELECT (SELECT max(amount) FROM orders i WHERE i.uid=o.uid) AS peak FROM users o
```

`peak ← orders.amount`（相关子查询去关联后是 Aggregate+Join）。正则面对嵌套子查询直接失效；裸 AST 要自己写去关联才能追到 amount——**RelDecorrelator 已经替你写了**（第 5 篇）。

结论：**列级血缘的准确性依赖"绑定语义后的 IR"**，这正是 Calcite 前三段的产物。自研等于重写 validator+sql2rel+decorrelator，成本与正确性风险都不划算。

## 3. 核心机制走读：getColumnOrigins

### 3.1 API 与语义

```java
RelMetadataQuery mq = rel.getCluster().getMetadataQuery();
// 对输出行类型的第 i 列，回溯其来源
Set<RelColumnOrigin> origins = mq.getColumnOrigins(rel, i);
// RelColumnOrigin: { RelOptTable originTable, int originColumnOrdinal, boolean isDerived }
```

`isDerived=true` 表示该列**经过表达式变换**（非直传）——口径追溯时"直接引用"与"加工派生"要区分展示。

### 3.2 RelMdColumnOrigins 各算子回溯规则

| 算子 | 回溯规则 | 要点 |
|---|---|---|
| **TableScan** | 第 i 列 → (本表, i)，isDerived=false | 递归终点 |
| **Project** | 第 i 个表达式：RexInputRef($k) → 递归输入第 k 列；RexCall → 收集**所有** InputRef 的来源并集，isDerived=true；RexLiteral → 空集（常量列无来源） | 表达式血缘=多对多 |
| **Join** | 第 i 列：i < 左宽 → 左输入第 i 列；否则 → 右输入第 i-左宽 列 | **序号映射**（第 5 篇 RexInputRef 知识的直接应用） |
| **Union** | 第 i 列 → 各分支第 i 列来源的**并集** | 按位置对齐 |
| **Aggregate** | group 列 → 输入对应列；agg 输出列 → aggCall 参数引用的输入列来源（isDerived=true） | SUM(amount) ← amount |
| **Filter/Sort** | 直传输入第 i 列 | 不改行形状 |
| **Correlate** | 左侧直传 + 右侧按变量引用回溯 | 去关联后通常已变 Join |
| **TableFunctionScan/Values** | 特殊处理（UDF 黑盒/字面量） | 见第 8 节降级 |

**口径决策点（产品层面要先定）**：

- **Filter 列算不算血缘？** `WHERE region='华东'` 的 region 没出现在输出列里，但它**影响了结果行集**。getColumnOrigins 默认只追"输出列的数据来源"，不含"过滤影响列"。审计场景往往两者都要——额外遍历 Filter/Join condition 的 RexInputRef 收集"影响列"边（标记 edgeType=FILTER）。**这是产品口径，不是框架默认**，要显式实现。
- **常量列**：`SELECT 1 AS flag` 无来源，血缘图上标"常量"而非漏掉。
- **`*` 展开**：依赖元数据完整（第 4 篇 Namespace 惰性展开）——哑表必须给全 rowType。

### 3.3 为什么必须在 ③ 之后而不是 ② 之后

validate 后的 SqlNode 虽有语义，但**子查询未去关联、`*` 未物化成列清单、UNION 对齐未规范**——在 SqlNode 上追列要自己处理这些形态。RelNode 是**规范化后的代数树**，getColumnOrigins 的算子分派规则才能统一覆盖。③ 是血缘的"最小充分阶段"。

## 4. Step 1：元数据底座（哑表 Schema）

血缘平台要解析**全公司所有表**的 SQL，但不可能连所有真实数据源。方案：**只含 rowType 的哑表**（第 4 篇 CatalogReader 只要结构的兑现）：

```java
package com.example.calcite.lineage;

/** 哑表：只有结构，scan 抛异常（血缘场景绝不会被调用——调用即 bug） */
public class DummyTable extends AbstractTable implements ScannableTable {
  private final RelDataType rowType;   // 从元数据中心同步
  public DummyTable(RelDataType rowType) { this.rowType = rowType; }
  @Override public RelDataType getRowType(RelDataTypeFactory tf) { return rowType; }
  @Override public Enumerable<Object[]> scan(DataContext root) {
    throw new UnsupportedOperationException("血缘分析不应执行扫描");
  }
}
```

元数据同步管道：

```
Hive Metastore / DataWorks 元数据 / information_schema
   └─ 定时全量+增量同步 → 血缘元数据库(表/列/类型/分区列)
        └─ SchemaAssembler: 按 catalog.db.table 层级建 SchemaPlus 树
             └─ 类型映射: 源类型 → SqlTypeName（第4篇映射表；Hive STRING→VARCHAR,
                ODPS DATETIME→TIMESTAMP, DECIMAL 精度保留）
```

**缺表缺列的容忍策略**（脏现实第一关）：

- 缺表：注册"占位哑表"（rowType=单列 `__unknown__ ANY`）+ 记录告警；SQL 能 validate 过（列引用会失败→走第 8 节降级链）；
- 缺列：`SELECT *` 展不开→该查询降级表级血缘；显式列引用缺列→validate 报错→降级；
- **元数据覆盖率是血缘平台的第一 KPI**：覆盖率 95% 时列级血缘可用率约 90%+（经验值，依 SQL 形态分布），要持续运营补全。

## 5. Step 2：INSERT 语句与多方言适配

ETL SQL 主流形态是 `INSERT INTO/OVERWRITE tgt [PARTITION(...)] SELECT ...`。Calcite core 默认 Parser **不支持 INSERT**（第 3 篇：那是 calcite-server 的扩展）。两条路：

**路线 A：引入 calcite-server parser**（官方 DDL/DML 扩展，第 3 篇生成链的成品）：

```java
SqlParser.Config cfg = SqlParser.config()
    .withParserFactory(org.apache.calcite.sql.parser.ddl.SqlDdlParserImpl::new)
    .withLex(Lex.MYSQL).withConformance(SqlConformanceEnum.LENIENT);
SqlNode stmt = SqlParser.create(sql, cfg).parseStmt();
// SqlInsert: getTargetTable() / getSource()
```

注意 calcite-server 的 INSERT 语法与 Hive/ODPS 仍有差异（PARTITION 子句、OVERWRITE、多路 INSERT）——**方言缺口走路线 B 兜底**。

**路线 B：剥离 INSERT 壳（生产推荐的主路径）**：ETL 血缘只关心 SELECT 部分与目标表名，用**轻量正则/前缀匹配剥壳**（这里用正则是安全的——只切固定前缀，不解析 SELECT 内部）：

```java
public class InsertStripper {
  // 匹配 INSERT INTO|OVERWRITE [TABLE] tgt [PARTITION(...)] [(colList)]
  private static final Pattern HEAD = Pattern.compile(
      "^\\s*INSERT\\s+(INTO|OVERWRITE)\\s+(?:TABLE\\s+)?([\\w.`\"]+)"
    + "(?:\\s*PARTITION\\s*\\([^)]*\\))?(?:\\s*\\(([^)]*)\\))?\\s*",
      Pattern.CASE_INSENSITIVE);

  public static InsertParts strip(String sql) {
    Matcher m = HEAD.matcher(sql);
    if (!m.find()) return null;                     // 非 INSERT → 纯查询血缘
    String target = m.group(2);
    String colList = m.group(3);                    // 显式目标列清单(可空)
    String select = sql.substring(m.end());
    return new InsertParts(target, parseColList(colList), select);
  }
}
```

剥壳后：目标列清单（有显式 colList 用之；否则用目标哑表的 rowType 列序）与 SELECT 输出列**按位置对齐**——INSERT 的列对齐语义与 UNION 相同（第 3.2 节）。

**多方言适配**：Hive/Spark/ODPS 的 Lex 与 Conformance 组合（第 3 篇三件套）；`LATERAL VIEW explode`、`DISTRIBUTE BY` 等 Hive 特有语法 core parser 不认——**babel parser**（第 3 篇决策清单的成品）做宽容解析，或按任务引擎类型路由到对应 parser 配置。生产建议：任务元数据里记录引擎类型→parser 配置映射表，babel 兜底。

## 6. Step 3：血缘提取器完整实现

```java
package com.example.calcite.lineage;

import org.apache.calcite.plan.RelOptTable;
import org.apache.calcite.rel.RelNode;
import org.apache.calcite.rel.RelRoot;
import org.apache.calcite.rel.metadata.RelColumnOrigin;
import org.apache.calcite.rel.metadata.RelMetadataQuery;
import org.apache.calcite.rel.type.RelDataTypeField;
import org.apache.calcite.sql.SqlNode;
import org.apache.calcite.tools.*;
import java.util.*;

public class LineageExtractor {
  private final FrameworkConfig config;   // 哑元数据 schema + 方言 parser 配置

  public List<LineageEdge> extract(String etlSql) throws Exception {
    InsertParts parts = InsertStripper.strip(etlSql);
    String selectSql = parts != null ? parts.select : etlSql;
    String targetTable = parts != null ? parts.target : null;
    List<String> targetCols = parts != null ? parts.targetCols : null;

    Planner planner = Frameworks.getPlanner(config);
    SqlNode parsed = planner.parse(selectSql);          // ①
    SqlNode validated = planner.validate(parsed);       // ②
    RelRoot root = planner.rel(validated);              // ③ 到此为止！不优化不执行
    RelNode rel = root.rel;
    RelMetadataQuery mq = rel.getCluster().getMetadataQuery();

    List<RelDataTypeField> outFields = rel.getRowType().getFieldList();
    List<LineageEdge> edges = new ArrayList<>();
    for (int i = 0; i < outFields.size(); i++) {
      String tgtCol = targetCols != null && i < targetCols.size()
          ? targetCols.get(i) : outFields.get(i).getName();
      Set<RelColumnOrigin> origins = mq.getColumnOrigins(rel, i);
      if (origins == null || origins.isEmpty()) {
        edges.add(LineageEdge.constant(targetTable, tgtCol));   // 常量列
        continue;
      }
      for (RelColumnOrigin o : origins) {
        RelOptTable t = o.getOriginTable();
        String srcTable = String.join(".", t.getQualifiedName());
        String srcCol = t.getRowType().getFieldList()
            .get(o.getOriginColumnOrdinal()).getName();
        edges.add(new LineageEdge(targetTable, tgtCol, srcTable, srcCol,
            o.isDerived() ? EdgeType.DERIVED : EdgeType.DIRECT));
      }
    }
    // 影响列（口径决策：Filter/Join condition 引用的列，标记 FILTER 边）
    edges.addAll(FilterColumnCollector.collect(rel, targetTable));
    planner.close();
    return edges;
  }
}
```

`FilterColumnCollector`：RelShuttleImpl 遍历 Filter/Join，收集 condition 里 RexInputRef 沿输入链回溯到 TableScan 的列（复用 getColumnOrigins 对"condition 虚拟列"的回溯，或手动沿 Join 序号映射下钻——第 5 篇知识）。

### 六个测试用例逐一验证（落地时逐例配断言）

| # | SQL 形态 | 期望边集要点 |
|---|---|---|
| 1 | 直传 `SELECT a, b FROM t` | tgt.a←t.a(DIRECT), tgt.b←t.b(DIRECT) |
| 2 | JOIN+表达式 `SELECT o.amount*u.rate AS x FROM o JOIN u` | tgt.x←o.amount(DERIVED), tgt.x←u.rate(DERIVED) |
| 3 | 嵌套子查询+`*` | `*` 按元数据展开，逐列对齐 |
| 4 | UNION ALL | 目标每列←两分支对应列并集 |
| 5 | CTE `WITH c AS (...) SELECT ... FROM c` | CTE 内联后追到底表 |
| 6 | 相关子查询聚合 | 去关联后追到 orders.amount（第 5 篇机制） |

**黄金断言**：每条用例的边集与人工标注一致；`SELECT *` 用例在"缺列元数据"下正确降级而非产出错误边。

## 7. Step 4：平台化架构

```
任务调度系统(Airflow/DolphinScheduler/DataWorks)
   └─ SQL 变更事件 / 每日全量扫描
        └─ 血缘提取服务(本篇 Extractor, 无状态多实例)
             ├─ 成功 → 边集入库(图数据库/关系表: src_table,src_col,tgt_table,tgt_col,type,expr,task_id,version)
             └─ 失败 → 降级链(第8节) + 人工工单
        └─ 血缘图服务
             ├─ 影响分析 API: 给定(表,列) → 反向 BFS 下游闭包(带任务/报表归属)
             ├─ 口径追溯 API: 给定报表字段 → 正向路径+变换表达式
             └─ 变更防控钩子: DDL 工单提交时自动跑影响分析, 波及>阈值需审批
```

**增量更新**：SQL 文本 hash 为 key 缓存边集；任务 SQL 变更→重提取→**按 task_id 整组替换旧边**（不做边级 diff，简单且正确）；表结构变更（元数据事件）→触发引用该表的 SQL 重提取（`*` 展开结果可能变）。

**血缘可视化数据结构**：节点=表.列（可折叠到表级），边=type+expr；前端按 DAG 布局（血缘图天然无环——有环说明 SQL 互相引用成环，要告警）。

## 8. 脏现实处理：降级链与黑盒

**解析失败降级链**（覆盖率运营的核心）：

```
引擎专属 parser(Hive/Spark/ODPS 配置)
  └─ 失败 → babel parser(宽容多方言)
       └─ 失败 → 表级粗血缘(正则提表名+INSERT目标, 标记 granularity=TABLE, confidence=LOW)
            └─ 仍失败 → 人工工单(附原始SQL与报错)
```

**降级必须打标**：血缘图上表级边与列级边视觉区分，影响分析 API 返回 confidence——**宁可粗而诚实，不可细而错误**。

**黑盒标注**：

- **UDF**：`my_udf(a,b)` 的输出列来源={a,b}（getColumnOrigins 对 RexCall 收集 InputRef 天然覆盖），但**变换语义未知**→expr 字段记函数名，口径追溯标"UDF 黑盒"；若 UDF 内部还查表（如 lookup 函数）→静态分析看不到，标"可能含隐式依赖"；
- **临时表/会话变量**：`CREATE TEMP TABLE t AS ...; INSERT ... SELECT FROM t`——多语句脚本要**按语句序贯提取**，临时表注册为"中间哑表"（rowType=前句 SELECT 的输出类型，第 4 篇 getValidatedRowType），血缘经它中转；
- **动态 SQL**（拼接/参数化表名）：静态分析天花板，标"运行时确定"，与运行时血缘互补（第 9 节）。

## 9. 精度与召回：静态分析的天花板

诚实声明：**静态血缘 ≠ 完整血缘**。看不到的部分：

- 运行时才确定的分支（IF/CASE 控制流选择不同 SQL、动态拼接）；
- 跨系统数据搬运（DataX/Sqoop 同步任务、API 写入）——SQL 之外的边；
- UDF/存储过程内部逻辑。

**互补架构**：静态血缘（本篇，覆盖 SQL 任务，T+1 批量）+ 运行时血缘（Spark Listener/Flink lineage hook/引擎审计日志，覆盖实际执行路径）→ 合并去重，冲突时运行时优先（它反映真实发生）。静态血缘的价值：**执行前就能做影响分析**（变更防控必须在执行前！运行时血缘只能事后追溯）——两者是时序互补，不是替代。

## 10. 坑与排查

1. **Aggregate 分组列 vs 聚合列**：group 列 isDerived=false（直传），agg 列 true——展示口径别混；COUNT(*) 无参数→来源为空集（它依赖"行存在性"而非某列），产品上标"行计数"特殊边。
2. **`*` 展开依赖元数据完整性**：缺列时 validate 可能过（占位 ANY 列）但展开列数不对→**边集错位比报错更危险**。防线：展开后列数与目标列数对齐校验，不齐即降级。
3. **大小写归一**：源系统表名大小写混杂（Hive 小写/Oracle 大写），血缘图节点 key 必须统一归一（建议全小写+保留原始名展示），否则同一表裂成两个节点。
4. **getColumnOrigins 返回 null**：某些算子（自定义 RelNode/未覆盖形态）provider 返回 null——按"未知"降级处理，别 NPE 也别当空集（空集=常量，语义不同）。
5. **CTE 多次引用**：内联后多份拷贝，边集去重（src+tgt+type 为 key）；性能上注意大 CTE 多次引用的树膨胀（第 7 篇公共子图消除在血缘场景不需要——不优化）。

## 11. 小结

1. 列级血缘=前三段+getColumnOrigins，**零执行零数据**；正则/裸 AST 在别名/`*`/UNION/子查询上必然翻车；
2. RelMdColumnOrigins 按算子分派回溯：Project 表达式并集、Join 序号映射、Union 位置对齐、Aggregate 参数回溯；isDerived 区分直传/派生；
3. 哑表 Schema（只要 rowType）+ 元数据同步是底座；INSERT 剥壳+方言 parser 路由+babel 兜底；
4. 平台化：边集入库、增量按 task 整组替换、影响分析反向 BFS、变更防控钩子；
5. 脏现实降级链必须打标（TABLE/LOW confidence）；静态血缘与运行时血缘时序互补；
6. 口径决策（Filter 影响列/常量列/UDF 黑盒）是产品问题，框架默认不替你做。

**验收自测**：

1. 为什么血缘提取到 ③ 就停？如果多跑了 ④ 优化，getColumnOrigins 的结果可能受什么影响（提示：ProjectMerge/常量折叠）？
2. `SELECT a+b AS x FROM t UNION ALL SELECT c FROM s`（列数不齐）validate 会怎样？列数齐时 tgt.x 的边集是什么？
3. 元数据缺一张表时，你的降级链如何保证"不产出错误列级边"？给出对齐校验的具体位置。

**下一篇预告**：《场景三·统一数据安全网关》——同样在 IR 层做文章，但目标从"分析"变"强制"：行级权限、列脱敏、SQL 风控三道防线，以及一套红队绕过测试集。

---

*源码引用基于 calcite-1.42.0：`rel/metadata/RelMetadataQuery.java`（getColumnOrigins 实测）、`RelMdColumnOrigins.java`、`RelColumnOrigin.java`（getOriginTable/getOriginColumnOrdinal/isDerived 实测）、`sql/parser/ddl/SqlDdlParserImpl.java`（calcite-server 模块）、babel parser、`tools/Planner.java`。核心血缘提取链路已实测：JOIN+聚合查询输出 CATEGORY←DEMO.PRODUCTS.CATEGORY(derived=false)、TOTAL←DEMO.ORDERS.AMOUNT(derived=true)，与文中机制完全一致；INSERT 剥壳/平台化/降级链为工程设计，落地时配六用例断言。*
