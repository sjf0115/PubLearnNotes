# 深入理解 Apache Calcite（十四）：场景五 · SQL 方言转换与流式前端 —— 迁移工具、双跑校验与 Flink 视角，兼系列收官

> **本篇在总图中的位置**：①②③ + **反向 unparse**（RelNode→SQL）；流式前端地图；全系列收官。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **场景篇模板**：需求 → 两条路线 → Step-by-Step → 双跑校验 → 流式地图 → 收官

---

## 1. 生产背景

**场景 A（主体）**：引擎迁移——公司从 Hive 迁到新引擎（Spark/ODPS/Trino），存量 5000 个 ETL SQL 任务要批量转换。函数名差异（`date_format` vs `format_datetime`）、语法差异（`LATERAL VIEW explode` vs `UNNEST`）、类型系统差异（Hive STRING 无长度 vs VARCHAR(n)）、隐式转换差异（Hive 字符串转数字宽容 vs Trino 严格）——手工改 5000 个任务不现实，正则替换语义盲。

**场景 B（地图级）**：平台要同时支持批查询与流查询两个前端。Calcite 的流式 SQL 扩展（STREAM/窗口）与 Flink 的分工范式，是"自建流前端 vs 直接用 Flink SQL"决策的认知基础。

本篇 A 做深（完整迁移工具+双跑校验），B 做广（地图+决策表），最后全系列收官。

## 2. 实战拆解 A：方言转换与迁移

### 2.1 两条转换路线对比

| 路线 | 原理 | 优点 | 缺点 | 适用 |
|---|---|---|---|---|
| **文本级** | 正则/AST 表面替换（函数名映射、关键字替换） | 快、不需要元数据、不要求 SQL 能 validate | **语义盲**：类型不兼容发现不了、隐式转换差异不知道、嵌套形态漏改 | 简单函数名映射、紧急批量粗转 |
| **语义级** | parse→validate→RelNode→目标 SqlDialect unparse（或 RelToSqlConverter） | **语义归一**：函数经操作符体系统一、类型不兼容在 validate 暴露、IR 规范化消除语法形态差异 | 要求元数据齐全（哑表）、validate 失败的 SQL 转不了、unparse 可能丢 hint/注释 | 生产主路径 |

**生产推荐：语义级为主 + 文本级兜底**。语义级转换率目标 85%+（依 SQL 形态与元数据覆盖率），剩余走文本级粗转+人工工单——**输出"自动转换率+人工清单"而非追求 100%**（诚实的迁移工具比"假装全自动"的工具更可信）。

### 2.2 核心机制走读：SqlDialect 与 RelToSqlConverter

**SqlDialect 家族**（`sql/dialect/`）：每个方言一个子类，覆写 unparse 差异点：

```
SqlDialect（基类：引号/大小写/通用 unparse）
├── HiveSqlDialect      ← Hive：反引号引用；LATERAL VIEW；COLLECT_LIST
├── SparkSqlDialect     ← Spark：与 Hive 相近但有差异（如 TIMESTAMP 语义）
├── MysqlSqlDialect     ← 反引号、LIMIT 语法、函数名
├── PostgresqlSqlDialect← 双引号、::类型转换、ARRAY 语法
├── BigQuerySqlDialect  ← 反引号、SAFE_CAST、STRUCT 语法
├── TrinoSqlDialect / PrestoSqlDialect ← 双引号、UNNEST、format_datetime
└── ...（20+ 方言）
```

差异点举例（`SqlDialect#unparseCall` 覆写）：

- 函数名映射：`SqlStdOperatorTable.SUBSTRING` 在 MySQL unparse 为 `SUBSTRING(x FROM 1 FOR 2)`，标准 SQL 为 `SUBSTRING(x, 1, 2)`；
- 类型转换：PostgreSQL `CAST(x AS INTEGER)` 可 unparse 为 `x::INTEGER`（配置项）；
- LIMIT：MySQL `LIMIT n` vs 标准 `FETCH NEXT n ROWS ONLY` vs Trino `LIMIT n`；
- 引号：`identifierQuoteString`（`"` / `` ` `` / 无）。

**RelToSqlConverter**（`rel/rel2sql/`）：从 RelNode 反向生成 SqlNode，再经 SqlDialect unparse 为 SQL 文本。这是"IR→SQL"的官方通道——**第 5 篇 SqlToRelConverter 的逆过程**。

```
RelNode 树 ─RelToSqlConverter→ SqlNode 树 ─SqlDialect.unparse→ 目标方言 SQL 文本
```

为什么经 IR 中转而不是 SqlNode→SqlNode 直转？**IR 是规范化的**：别名消除、子查询去关联、表达式归一——直转要处理无数语法形态，IR 中转后只需面对少数算子。代价：unparse 出来的 SQL 形态可能与原始不同（子查询变 JOIN、别名重命名）——**语义等价但文本不等价**，双跑校验（第 2.5 节）是正确性裁判。

### 2.3 Step 1：转换器实现

```java
package com.example.calcite.migrate;

public class DialectConverter {
  private final FrameworkConfig sourceConfig;   // 源方言 Lex/Conformance + 哑元数据
  private final SqlDialect targetDialect;       // 目标方言
  private final FunctionMapping funcMapping;    // 高频函数对照表（补充 SqlDialect 未覆盖的）

  public ConvertResult convert(String sql) {
    try {
      // ── 语义级主路径 ──
      Planner planner = Frameworks.getPlanner(sourceConfig);
      SqlNode parsed = planner.parse(sql);                    // ① 源方言解析
      SqlNode validated = planner.validate(parsed);           // ② 类型检查在此暴露不兼容！
      RelRoot root = planner.rel(validated);                  // ③ IR 规范化
      RelNode rel = root.rel;

      // 函数规范化：源方言特有函数 → 标准操作符（funcMapping 在 SqlNode 层预处理，
      // 或注册源函数为 SqlOperator 使 validate 通过，unparse 时目标方言自然输出对应形态）
      // RelToSqlConverter：IR → 目标 SqlNode
      RelToSqlConverter converter = new RelToSqlConverter(targetDialect);
      SqlNode targetSqlNode = converter.visitRoot(rel).asStatement();
      String targetSql = targetSqlNode.toSqlString(targetDialect).getSql();

      planner.close();
      return ConvertResult.semantic(targetSql, collectWarnings(validated));
    } catch (SqlParseException | ValidationException e) {
      // ── 文本级兜底 ──
      String coarse = TextLevelConverter.convert(sql, funcMapping);
      return ConvertResult.textFallback(coarse, e.getMessage());   // 标记需人工复核
    }
  }
}
```

**函数映射表设计**（高频函数对照，补充 SqlDialect 未覆盖的 UDF/方言函数）：

| Hive/源 | 标准操作符 | Trino/目标 | 语义注意 |
|---|---|---|---|
| `date_format(ts, 'yyyy-MM-dd')` | DATE_FORMAT（注册 SqlFunction） | `format_datetime(ts, 'yyyy-MM-dd')` | 格式串语法差异（Java SimpleDateFormat vs Joda） |
| `add_months(d, n)` | ADD_MONTHS | `date_add('month', n, d)` | 参数顺序不同 |
| `nvl(a, b)` | COALESCE（标准） | `COALESCE(a, b)` | 语义等价 |
| `collect_set(x)` | COLLECT_SET（注册） | `array_agg(DISTINCT x)` | 返回类型 ARRAY |
| `get_json_object(s, '$.k')` | JSON_VALUE（标准 SQL:2016） | `json_extract_scalar(s, '$.k')` | 路径语法/返回类型 |
| `LATERAL VIEW explode(arr) t AS x` | UNNEST（IR 层 Correlate/Uncollect） | `CROSS JOIN UNNEST(arr) AS t(x)` | **语法形态差异大，IR 中转自动归一** |

**注册源方言函数为 SqlOperator**（第 4 篇姿势 2）使 validate 通过：`HiveFuncTable` 把 `date_format` 等注册为 SqlFunction（参数类型/返回类型按 Hive 语义），unparse 时目标 SqlDialect 输出对应形态（或 funcMapping 在 SqlNode 层替换操作符）。**LATERAL VIEW 的 IR 归一是语义级路线的最大收益**：源 parser 把 LATERAL VIEW 转为 Correlate+Uncollect，RelToSqlConverter 对目标方言 unparse 为 CROSS JOIN UNNEST——**不需要写任何 LATERAL VIEW→UNNEST 的文本替换规则**。

### 2.4 Step 2：20 个真实形态 SQL 用例（落地时逐类配断言）

| # | 形态 | 转换要点 | 限制 |
|---|---|---|---|
| 1~5 | 基础 SELECT/JOIN/聚合 | 直转 | 无 |
| 6 | `LATERAL VIEW explode` | IR 归一→UNNEST | 源 parser 须支持（babel/Hive 配置） |
| 7 | `GROUPING SETS/CUBE/ROLLUP` | IR Aggregate groupSets→目标 unparse | 目标引擎须支持 |
| 8 | `DISTRIBUTE BY/SORT BY` | Hive 特有→目标无等价 | **不可自动转换→人工清单** |
| 9 | `TRANSFORM ... USING 'script'` | Hive Streaming→无等价 | 人工清单 |
| 10 | 窗口函数 ROWS/RANGE | IR Window→目标 unparse | 框架语义差异（如 NULL 排序）需校验 |
| 11 | `INSERT OVERWRITE ... PARTITION` | 剥壳（第 11 篇）+目标 INSERT 语法 | 分区语法差异 |
| 12 | UDF `my_udf(x)` | 黑盒：函数名保留+标记 | 目标引擎须部署同名 UDF |
| 13 | 隐式转换 `string_col > 100` | validate 插入 CAST→目标显式 CAST | **语义差异暴露点**：Hive 宽容 vs Trino 严格→转换后显式 CAST 保证一致 |
| 14 | `SELECT *` | 哑元数据展开→显式列清单 | 元数据须完整 |
| 15 | CTE 多次引用 | IR 内联→目标 WITH 或子查询 | 形态变化但语义等价 |
| 16 | 相关子查询 | 去关联→JOIN | 形态变化，双跑校验 |
| 17 | `UNION`（去重）vs `UNION ALL` | IR Union(all 标志)→目标对应 | 无 |
| 18 | 日期字面量/时区 | TIMESTAMP 语义差异 | 双跑校验覆盖 |
| 19 | NULL 排序（ASC NULLS FIRST/LAST） | 方言默认不同→显式 NULLS 子句 | **语义不等价风险**：Hive ASC 默认 NULLS LAST? Trino NULLS LAST? 须查版本行为并显式化 |
| 20 | 除零行为 | Hive 返回 NULL vs Trino 报错 | **不可自动等价→人工清单+双跑标记** |

**不可自动转换项清单化**（第 8/9/12/20 类）：输出结构化清单 `{sql_id, 原因, 建议人工动作, 风险等级}`——**迁移工具的交付物是"转换结果+人工工单"，不是"100% 自动"的承诺**。

### 2.5 Step 3：双跑校验流水线（正确性的最终裁判）

语义级转换保证"IR 等价"，但**目标引擎的执行语义可能与源不同**（NULL 排序/除零/隐式转换/时区）——IR 等价≠执行结果等价。双跑校验是迁移灰度的安全带：

```
转换后 SQL ──┐
             ├─ 采样数据集（生产抽样/构造边界数据）
源 SQL ──────┤
             ├─ 源引擎执行 → 结果集 A
             └─ 目标引擎执行 → 结果集 B
                   └─ 比对器:
                       ├─ 排序无关比对（多重集相等，除非查询含 ORDER BY）
                       ├─ 浮点容差（1e-9 相对误差）
                       ├─ NULL 对齐（NULL==NULL 视为相等）
                       ├─ DECIMAL 精度对齐（scale 统一）
                       └─ diff 报告分级:
                           MATCH / FLOAT_TOLERANCE / NULL_ORDER_DIFF / SEMANTIC_DIFF / ERROR
```

**采样数据须覆盖边界**：NULL 值、空串、除零、跨时区日期、大小写变体、DECIMAL 精度边界——**双跑的价值在边界数据，不在正常数据**（正常数据大概率 MATCH，边界才暴露语义差异）。

**灰度切流架构**：

```
阶段1: 全量双跑（不切流），统计 MATCH 率 → 目标 99%+
阶段2: SEMANTIC_DIFF 项人工修复 → 复跑
阶段3: 按任务分批切流（低风险先切），每批切后监控产出一致性
阶段4: 全量切流，源引擎保留回滚能力 N 天
```

### 2.6 坑与排查

1. **unparse 丢失 hint/注释**：RelToSqlConverter 不保留 SqlNode 的注释/hint（IR 里没有）——业务 hint（如 `/*+ MAPJOIN */`）丢失→目标引擎性能退化。对策：hint 提取为结构化元数据，转换后按目标引擎 hint 语法重新注入（文本级后处理）。
2. **保留字转义差异**：源方言非保留字在目标是保留字（如 `value` 在 Trino 是保留字）→unparse 须加引号。SqlDialect 的 `identifierQuoteString`+保留字表处理，但**自定义函数名/别名撞目标保留字**要测试覆盖。
3. **往返不等价检测**：parse→unparse→parse 语义漂移（第 3 篇往返一致性实验的迁移版）——转换后 SQL 再 parse 回 IR，与源 IR 做 digest/结构比对（允许形态差异，检查语义关键项：表/列/谓词/聚合）。**自动化漂移检测器**是迁移工具的质量组件。
4. **validate 失败率过高**：元数据覆盖率不足（第 11 篇同款问题）→语义级转换率低。运营：补元数据+babel 宽容解析+文本级兜底分级。
5. **目标引擎版本差异**：SqlDialect 对应的是"通用方言"，你的目标引擎版本可能有行为差异（如 Trino 某版本改了 NULL 排序默认）——双跑校验用**实际目标引擎版本**执行，不信任 SqlDialect 的"理论语义"。

## 3. 实战拆解 B：流式 SQL 前端（地图级）

### 3.1 Calcite 的流式扩展

Calcite core 内置流式 SQL 支持（`sql/SqlWindow`、`rel/core/Window`、`STREAM` 关键字）：

```sql
-- 流表声明（STREAM 关键字标记关系为流）
SELECT STREAM * FROM orders;

-- 滚动窗口聚合（TUMBLE）
SELECT STREAM
  TUMBLE_START(order_time, INTERVAL '1' HOUR) AS window_start,
  SUM(amount) AS hourly_total
FROM orders
GROUP BY TUMBLE(order_time, INTERVAL '1' HOUR);

-- 滑动窗口（HOP）/ 会话窗口（SESSION）类似
```

机制要点：

- **STREAM 标记**：`SqlSelect.isStream()` / RelNode 的 `LogicalTableScan` 标记流表；流表有 **rowtime 列**（事件时间属性，水印语义）；
- **窗口函数**：`TUMBLE/HOP/SESSION` 是 SqlOperator（第 3 篇函数体系），validate 检查 rowtime 列合法性；SqlToRel 转为 `LogicalWindow`（窗口分组算子）；
- **流式约束**：流上的聚合必须是窗口聚合（无界 GROUP BY 在流上语义不明确——状态无限增长）；validate/conformance 检查这些约束；
- **Calcite 只做前端+优化框架**：窗口算子的**物理执行（状态管理/水印/迟到数据/撤回）不在 Calcite**——交给流引擎。

### 3.2 Flink 的分工范式："用框架不用实现"

Flink SQL 是 Calcite 流式扩展的**顶级生产示范**：

| 层 | Calcite 提供 | Flink 替换/扩展 |
|---|---|---|
| Parse | SqlParser 骨架 | 扩展 DDL（CREATE TABLE WITH connector 属性）、MATCH_RECOGNIZE（CEP） |
| Validate | 类型/函数框架 | 自有类型系统（TIMESTAMP_LTZ/RAW）、connector 元数据、changelog 语义检查 |
| SqlToRel | 转换框架 | StreamSqlToRelConverter：流表标记、rowtime 属性传播 |
| Optimize | Hep/Volcano 框架+规则 | **StreamPhysicalRel 体系**（StreamExecCalc/Join/Aggregate/Window...）、**changelog trait**（INSERT_ONLY/RETRACT/UPSERT）、流批一体规则、状态 TTL 推导 |
| Execute | Enumerable（不用） | **完全自有运行时**：状态后端/水印/Checkpoint/撤回流 |

**关键洞察**：Flink 长期维护 Calcite **fork**（flink-table-planner 模块内嵌修改版 Calcite），因为流式语义（changelog/撤回/状态）需要深入修改 validate/optimize 的内部行为——**这不是"配置扩展"能做到的，是"框架级 fork"**。第 3 篇"fork Parser.jj 维护成本高"的警告在 Flink 这里成了"不得不 fork 整个 planner"的现实——**流式语义的深度决定了扩展的深度**。

**changelog trait 的启示**（第 8 篇 trait 体系的流式扩展）：Flink 在 Convention/Collation/Distribution 之外加了 **ChangelogMode trait**（INSERT_ONLY / RETRACT / UPSERT），优化器按 changelog 语义协商算子（如 RETRACT 流上的 Aggregate 需要状态+撤回输出）——**trait 体系的可扩展性在此兑现**：自定义 TraitDef 即可把新物理属性纳入协商。

### 3.3 决策表：自建流前端 vs 直接用 Flink SQL

| 你的需求 | 推荐 | 理由 |
|---|---|---|
| 标准流式 SQL（窗口聚合/流 Join/CEP） | **直接用 Flink SQL** | 状态/水印/容错/撤回是巨大工程，Flink 已做好；自建=重造 Flink |
| 私有流前端语法+自有流运行时 | Calcite 前端+优化框架，执行自有 | 学 Flink 裁剪姿势，但 changelog/状态语义要自己定义（fork 深度大） |
| 批流一体统一入口（批查询走联邦引擎，流查询走 Flink） | **网关层路由**：批→第 10 篇引擎，流→Flink SQL 服务 | 不造统一 planner，两套引擎各擅胜场；SQL 方言差异在网关层归一（本篇 A 的转换器复用） |
| 流式血缘/审计（不执行） | Calcite 前三段+流式语法解析 | 第 11 篇血缘的流式版：窗口/rowtime 列的血缘边 |

**诚实结论**：绝大多数团队**不应该自建流式执行引擎**。Calcite 流式前端的价值在"统一 SQL 入口的语法/语义层"与"静态分析"，执行交给 Flink/Beam——**第 1 篇"执行层几乎没人用 Calcite 自带"的规律在流式场景更极端**。

## 4. 系列收官

### 4.1 生态借鉴速览（各 ~300 字，点到关键类）

**Hive CBO**：只要优化器（第 1 篇裁剪表）。Hive 自有 Parser/AST→`HiveConvertletTable` 转 RelNode→Calcite Hep/Volcano 优化→`HiveRelOptRules` 翻译回 Hive 算子。定制统计：`HiveRelMdRowCount`/`HiveRelMdSelectivity` 从 Hive Metastore 统计（列 NDV/直方图）喂给 CBO——**第 8 篇"自定义 MetadataProvider"的生产范例**。启示：优化器可以完全脱离原引擎的前端/执行独立使用。

**Apache Drill**：几乎全链路+自有 Convention（`DrillConvention`/`DrillRel`）。执行引擎是分布式 MPP，Calcite 优化到 Drill 物理算子后交给 Drill 运行时。启示：**第 8 篇自定义 Convention 三件套的分布式版**——你的自研存储引擎可以照此接入。

**Kylin/Phoenix**：优化器当路由器（第 13 篇加速的"预计算版"/"索引版"）。Kylin 用规则把查询改写到 Cube 预计算结果（`KylinRelOptRules`/OLAPToRelConverter）；Phoenix 用规则把查询路由到 HBase 二级索引/覆盖索引（`IndexUtil`/`PhoenixRules`）。启示：**第 7 篇规则+第 13 篇改写的"路由"用法**——优化器不只是"让查询更快"，还能"让查询走另一条路"。

### 4.2 二次开发决策清单（终极版）

```
新需求来了，扩展点在哪？
│
├─ 新函数/操作符？ ──────────────→ 注册 SqlOperator/UDF（第4篇）── 不动语法
├─ 新语句语法？ ─────────────────→ 自定义 Parser（第3篇）── 先问"能否伪装成函数"
├─ 兼容既有方言？ ───────────────→ babel parser（第3篇）── 别自己攒
├─ SQL 规范校验/审计？ ──────────→ validate 后 SqlNode 巡检（第4/12篇 L1L2）
├─ 列级血缘/影响分析？ ──────────→ 前三段 + getColumnOrigins（第11篇）── 不执行！
├─ 行级权限/列脱敏/强制改写？ ───→ ③后④前 RelShuttle（第5/12篇 L3）
├─ 新数据源接入？ ───────────────→ Table 四路线（第6篇）── 下推深度按能力选
├─ 确定性优化变换（下推/裁剪）？ → HepPlanner + RelOptRule（第7篇）
├─ 代价优化/物理化/join重排？ ──→ VolcanoPlanner + Convention + 统计（第8篇）
├─ 物化视图/预计算路由？ ────────→ RelOptMaterialization + Lattice（第13篇）
├─ 执行引擎替换？ ───────────────→ 自定义 Convention + 物理算子（第8/9篇，学 Drill/Flink）
├─ JDBC 服务化？ ────────────────→ Avatica Server + Schema（第9/10篇）
├─ 方言转换/迁移？ ──────────────→ 前三段 + RelToSqlConverter + SqlDialect（第14篇A）
├─ 流式前端？ ───────────────────→ Calcite 流式扩展 + Flink 执行（第14篇B）── 别自建流执行
└─ 只用前三段不执行？ ───────────→ Planner 前缀组合（第2篇）── 血缘/审计/转换的共同底座
```

### 4.3 社区参与与进阶

- **源码阅读顺序**：第 2 篇五阶段断点走读→第 5 篇 IR→第 7/8 篇优化器→按需深入 adapter/metadata；
- **JIRA/邮件列表**：dev@calcite.apache.org 订阅；JIRA（issues.apache.org/jira/projects/CALCITE）搜历史 issue——**你遇到的坑大概率有人踩过**；
- **第一个 PR 建议切入点**：文档修正/测试补充/小函数添加（`SqlStdOperatorTable`+`SqlLibrary`）/adapter 小改进——避开优化器核心（review 周期长、正确性要求极高）；
- **版本升级策略**：跟 latest release（1.42.0 基准），升级前跑 plan 回归测试集（第 10 篇）——**优化器行为可能随版本变化，plan diff 是安全带**。

### 4.4 全系列终极架构图 + 知识地图

```
                        ┌──────────────────────────────────────────┐
                        │           Apache Calcite 1.42.0           │
                        │                                          │
  SQL 文本 ──① Parse──▶ SqlNode ──② Validate──▶ SqlNode(语义)       │
              [第3篇]              [第4篇]                          │
                        │                    │                     │
                        │              ③ SqlToRel                  │
                        │              [第5篇]                      │
                        │                    ▼                     │
                        │              RelNode/RexNode (IR)        │
                        │                    │                     │
                        │         ┌──────────┼──────────┐          │
                        │         ▼          ▼          ▼          │
                        │    ④ Optimize   静态分析    强制改写       │
                        │    [第7/8篇]   [第11篇]    [第12篇]       │
                        │    Hep+Volcano  血缘       安全网关       │
                        │         │          │          │          │
                        │         ▼          │          ▼          │
                        │    物理 RelNode    │     改写后 IR        │
                        │         │          │          │          │
                        │    ⑤ Execute ◀────┘──────────┘          │
                        │    [第9篇]                               │
                        │    Enumerable/Avatica                    │
                        │         │                                │
                        └─────────┼────────────────────────────────┘
                                  ▼
                    ┌─────────────────────────────┐
                    │      生产场景 (Part III)      │
                    │  10 联邦引擎（全链路）         │
                    │  11 血缘（前三段，不执行）     │
                    │  12 安全网关（③后④前改写）    │
                    │  13 查询加速（④高级应用）     │
                    │  14 方言转换（前三段+反向）    │
                    │      流式前端（地图+Flink）    │
                    └─────────────────────────────┘
```

**十篇知识地图一句话版**：

1. 为什么是 Calcite：五阶段流水线+生态裁剪+选型
2. 最小内核：三姿势+五阶段产物+Planner 操作面板
3. Parser：SqlNode 家族+JavaCC 生成链+方言三旋钮+扩展决策
4. Validator：Scope/Namespace/deriveType+UDF 三姿势+规范校验
5. IR：RelNode 不可变+RexInputRef 序号+去关联+Shuttle 改写
6. Adapter：四路线+下推契约+统计+联邦
7. RBO：operand 匹配+Hep DAG+规则三律+排查清单
8. CBO：RelSet/RelSubset+trait 协商+代价+统计+Convention 三件套
9. 执行：Janino 代码生成+物化点+DataContext+Avatica
10. 联邦引擎：两段优化+执行保护+容量边界+事故复盘
11. 血缘：getColumnOrigins+哑元数据+降级链+平台化
12. 安全网关：三道防线+DynamicParam+脱敏+顺序契约+红队
13. 加速：substitution 五条件+AVG 陷阱+水位+命中率+安全联动
14. 迁移+流式+收官：语义级转换+双跑校验+Flink 范式+决策树

## 5. 小结

1. 方言转换：语义级（parse→validate→IR→RelToSqlConverter→目标 SqlDialect）为主+文本级兜底；IR 归一自动处理 LATERAL VIEW→UNNEST 等形态差异；
2. 不可自动转换项清单化（DISTRIBUTE BY/TRANSFORM/UDF/除零语义）；**交付"转换率+人工工单"而非 100% 承诺**；
3. 双跑校验是正确性最终裁判：排序无关/浮点容差/NULL 对齐/边界数据覆盖；灰度四阶段切流；
4. 流式前端：Calcite 做语法/语义/优化框架，执行交 Flink；changelog trait 是 trait 体系可扩展性的生产范例；**绝大多数团队不应自建流执行引擎**；
5. 生态启示：Hive 只要优化器、Drill 全链路+自有 Convention、Kylin/Phoenix 优化器当路由器——**Calcite 的价值在"可裁剪"，不在"全都要"**；
6. 二次开发决策树：14 个扩展点对应 14 篇，新需求按形态路由；**"只用前三段不执行"是血缘/审计/转换的共同底座**。

**验收自测（全系列终极三题）**：

1. 你的团队要做"列级血缘+行级权限+方言迁移"三合一平台，最少需要 Calcite 五阶段中的哪几段？哪些场景需要 ④⑤，哪些不需要？画出各场景的流水线截取图。
2. Hive→Trino 迁移中 `SELECT string_col > 100 FROM t` 语义级转换后变成什么？为什么双跑校验仍可能发现差异？
3. 你要给自研分布式存储引擎接 SQL 能力，应该学 Drill 还是 Flink 的裁剪姿势？决策依据是什么？

---

*源码引用基于 calcite-1.42.0（类存在性与 API 签名已实测核对）：`sql/dialect/`（HiveSqlDialect/SparkSqlDialect/TrinoSqlDialect/PrestoSqlDialect 等 30+ 方言）、`rel/rel2sql/RelToSqlConverter.java`（`new RelToSqlConverter(SqlDialect)` → `visitRoot(rel).asStatement()` → `toSqlString(dialect)`）、`sql/SqlWindow.java`、`rel/core/Window.java`；Flink 参考：flink-table-planner 模块 StreamPhysicalRel/ChangelogMode trait（非 Calcite 仓库，版本以 Flink 发布为准）。转换器端到端运行依赖哑元数据与目标引擎，本篇未实跑全量用例，落地时以双跑校验为准。*

**全系列完。** 感谢阅读。愿你在自己的系统里，把这条五阶段流水线用出花来。
