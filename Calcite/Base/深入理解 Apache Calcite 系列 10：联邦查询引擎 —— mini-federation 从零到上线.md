# 深入理解 Apache Calcite（十）：场景一 · 联邦查询引擎 —— mini-federation 从零到上线

> **本篇在总图中的位置**：五阶段全链路的第一次工程合拢。Part I/II 的所有机制在此组装成产品。
> **难度**：★★★ 硬核 | **基准版本**：Calcite 1.42.0 | **场景篇模板**：需求边界 → 架构 → Step-by-Step → 生产化 → 压测与边界 → 事故复盘

---

## 1. 生产背景与需求边界

**背景**：交易数据在 MySQL，订单服务提供 REST 查询接口，运营 CSV 在对象存储。BI 与业务方要一个统一 SQL 入口做跨源分析。评估结论：Trino 集群运维成本高、数据量级用不上分布式；自研 Parser+优化器不现实——**Calcite 全链路是"轻量联邦引擎"的最佳底座**。

**需求边界（先写清楚不做什么，比做什么更重要）**：

| 维度 | 目标 | 非目标 |
|---|---|---|
|  workload | 只读分析查询（SELECT） | 写入/DDL/事务 |
| 数据量 | 汇合点 ≤ 百万行级，源端可下推过滤大表 | 亿级跨源 shuffle |
| 延迟 | 秒级~分钟级 | 亚秒级高并发点查（那是 OLTP 的事） |
| 并发 | 数十并发查询 | 数千 QPS |
| 可用性 | 无状态多实例 + 负载均衡 | 分布式容错/查询断点续跑 |

**容量模型先行**（第 9 篇物化点理论的工程化）：

```
单查询内存峰值 ≈ max( HashJoin build侧行数×行宽,
                      Aggregate 分组数×状态宽,
                      Sort 行数×行宽 )
实例内存预算 = 并发数 × 单查询峰值 × 安全系数(1.5)
```

例：build 侧 50 万行×200B ≈ 100MB，8 并发 ≈ 1.2GB——4GB 堆的实例舒适。**超过模型的查询不是"慢"，是 OOM 事故**，所以第 5 步的执行保护不是可选项。

## 2. 架构设计

```
                    ┌────────────────────────────────────────────┐
BI/DBeaver/应用 ──JDBC──▶ Avatica Server (无状态, N 实例, LB)      │
                    │  └─ 查询网关层: 认证/审计/超时/行数熔断        │
                    │      └─ Planner 流水线                       │
                    │          ① parse (Lex.MYSQL)                 │
                    │          ② validate (联邦 CatalogReader)     │
                    │          ③ rel (+ TenantShuttle, 第12篇接入) │
                    │          ④ 两段式优化: Hep 预处理 → Volcano   │
                    │          ⑤ Enumerable 执行 (DataContext 注入)│
                    │ 联邦 Schema:                                 │
                    │   MYSQL ─ JdbcSchema(连接池, JdbcConvention) │
                    │   API   ─ RestOrdersTable(RestConvention)    │
                    │   FILES ─ CsvSchema(对象存储挂载)             │
                    └────────────────────────────────────────────┘
```

工程模块（`com.example.calcite.federation`）：

```
federation/
├── schema/     SchemaAssembly（三源装配+缓存刷新）
├── pipeline/   QueryPipeline（五阶段编排+两段优化）
├── guard/      ExecutionGuard（熔断/超时/审计）
├── server/     FederatedServer（Avatica 启动器）
└── FederatedMain
```

## 3. Step 1：数据源装配

复用第 6 篇资产，增量是**连接池与元数据缓存治理**：

```java
public class SchemaAssembly {
  public static SchemaPlus assemble(FederationConfig cfg) throws Exception {
    Connection c = DriverManager.getConnection("jdbc:calcite:", props(cfg));
    SchemaPlus root = c.unwrap(CalciteConnection.class).getRootSchema();

    // MySQL: HikariCP 连接池 → JdbcSchema（第6篇；池大小=并发×每查询源端连接数）
    HikariDataSource ds = hikari(cfg.mysql());          // maxPoolSize=20, timeout=30s
    JdbcSchema.create(root, "MYSQL", ds, null, null);

    // REST: 带超时/重试/熔断的 client（第6篇 RestClient 生产版）
    root.add("API", new AbstractSchema()).add("ORDERS",
        new RestOrdersTable(resilientClient(cfg.rest())));   // timeout=10s, 行数熔断=100k

    // CSV: 对象存储同步到本地目录后 CsvSchemaFactory（或自定义 FileAdapter）
    root.add("FILES", csvSchema(cfg.csvDir()));   // csvSchema 返回 Schema

    // 内存字典表（第2篇 DEMO）按需
    return root;
  }
}
```

治理要点：

- **元数据缓存**：JdbcSchema 内部缓存表结构；MySQL DDL 变更后需重建 schema。生产做法：SchemaAssembly 持版本号，定时（或监听 DDL 事件）重建 rootSchema 并原子替换引用——**查询用旧 schema 跑完，新查询用新 schema**，不做原地 mutate（不可变模型贯穿到架构层）。
- **凭据**：cfg 从环境变量/密钥服务读，model.json 不落明文。
- **统计信息**：MySQL 表 rowCount 从 information_schema.TABLES.TABLE_ROWS 定期采集喂给 JdbcTable 统计（默认 JdbcTable 不给行数！第 8 篇坑）；REST 表用接口 total；CSV 用文件行数估计。**这一步不做，第 4 步的 CBO 是瞎子**。

## 4. Step 2：两段式优化流水线

```java
public class QueryPipeline {
  private final FrameworkConfig config;

  public QueryPipeline(SchemaPlus root) {
    this.config = Frameworks.newConfigBuilder()
        .defaultSchema(root)
        .parserConfig(SqlParser.config().withLex(Lex.MYSQL)
            .withConformance(SqlConformanceEnum.LENIENT))
        .programs(
            // ── 段1: Hep 预处理（确定性变换，缩小搜索空间）──
            Programs.hep(ImmutableList.of(
                CoreRules.FILTER_INTO_JOIN,          // 谓词下推
                CoreRules.JOIN_CONDITION_PUSH,
                CoreRules.PROJECT_MERGE,             // 合并
                CoreRules.FILTER_MERGE,
                CoreRules.AGGREGATE_PROJECT_MERGE,   // 裁剪
                CoreRules.PROJECT_REMOVE,            // 恒等投影消除
                PartitionPruneRule.Config.DEFAULT.toRule()),  // 第7篇分区裁剪
                false, null),
            // ── 段2: Volcano 主优化（物理化+代价搜索）──
            Programs.of(RuleSets.ofList(ImmutableList.copyOf(Iterables.concat(
                // Convention 下推规则（第8篇三件套）
                ImmutableList.of(
                    RestTableScanConverterRule.INSTANCE,
                    RestFilterRule.Config.DEFAULT.toRule(),
                    RestProjectRule.Config.DEFAULT.toRule(),
                    RestToEnumerableConverterRule.INSTANCE),
                // JDBC 下推全家桶（1.42.0 实测方法名是 rules，不是 rulesOf）
                JdbcRules.rules(JdbcConvention.of(dialect, expression, "MYSQL")),
                ImmutableList.of(
                    // join 重排（CBO 专属）
                    CoreRules.JOIN_COMMUTE, CoreRules.JOIN_ASSOCIATE,
                    // Enumerable 物理化
                    EnumerableRules.ENUMERABLE_JOIN_RULE,
                    EnumerableRules.ENUMERABLE_MERGE_JOIN_RULE,
                    EnumerableRules.ENUMERABLE_PROJECT_RULE,
                    EnumerableRules.ENUMERABLE_FILTER_RULE,
                    EnumerableRules.ENUMERABLE_AGGREGATE_RULE,
                    EnumerableRules.ENUMERABLE_SORT_RULE,
                    EnumerableRules.ENUMERABLE_TABLE_SCAN_RULE,
                    EnumerableRules.ENUMERABLE_CALC_RULE,
                    EnumerableRules.ENUMERABLE_UNION_RULE)))))
        .build();
  }

  public RelNode optimize(String sql, int tenantId) throws Exception {
    Planner planner = Frameworks.getPlanner(config);
    SqlNode parsed = planner.parse(sql);
    SqlNode validated = planner.validate(parsed);
    RelRoot root = planner.rel(validated);
    RelNode secured = root.rel.accept(new TenantFilterShuttle(tenantId)); // 第5篇(动态参数版)
    RelNode hep = planner.transform(0, secured.getTraitSet(), secured);   // 段1
    RelNode best = planner.transform(1,
        hep.getTraitSet().replace(EnumerableConvention.INSTANCE), hep);   // 段2
    planner.close();
    return best;
  }
}
```

**编排理由**（第 7 篇收敛律的实战）：段 1 先把 Filter 推到 Join 下、合并冗余层、裁剪分区——**给 Volcano 一个"小而规范"的输入**，join 重排搜索空间显著缩小；段 2 再做物理化与代价权衡。顺序反了（先 Volcano 后 Hep）会在已物理化的树上跑逻辑规则，operand 大面积失配（第 7 篇排查清单第 1 条）。

**API 实测注**：`Programs.hep(Iterable<RelOptRule>, boolean, RelMetadataProvider)`、`JdbcRules.rules(JdbcConvention)`、`JdbcConvention.of(SqlDialect, Expression, String)`、`RuleSets.ofList(Iterable)` 均按 1.42.0 签名核对；`programs(...)` 注册后 `transform(0/1, ...)` 才可用（未注册时抛 ArrayIndexOutOfBounds，第 2 篇坑）。 dialect/expression 从 JdbcSchema 装配处取（`JdbcSchema.createDialect(dataSource)`）。

**安全顺序契约**：TenantShuttle 在 ③ 之后、④ 之前——优化器看到的已是带租户过滤的树，且 Filter 不会被"优化掉"（谓词含动态参数非常量，常量传播/谓词推导无法证伪它；第 12 篇完整论证）。

## 5. Step 3：执行保护

```java
public class ExecutionGuard {
  /** 行数熔断：给无 LIMIT 的查询注入上限（在 IR 上做，用户不可绕过） */
  public static RelNode capRows(RelNode rel, long maxRows) {
    RelBuilder rb = RelBuilder.create(...);
    return rb.push(rel).limit(0, (int) maxRows).build();   // Sort(fetch=maxRows)
    // 注意：这会改变语义(截断)！必须配合"截断标记"返回给客户端（见下）
  }

  /** 超时取消：DataContext CANCEL_FLAG（第9篇机制） */
  public static ResultSet executeWithTimeout(RelNode plan, DataContext ctx,
      long timeoutMs, ExecutorService pool) throws Exception {
    AtomicBoolean cancel = (AtomicBoolean) ctx.get(DataContext.Variable.CANCEL_FLAG.camelName);
    Future<ResultSet> f = pool.submit(() -> runnerPrepare(plan, ctx).executeQuery());
    try {
      return f.get(timeoutMs, TimeUnit.MILLISECONDS);
    } catch (TimeoutException e) {
      cancel.set(true);            // 生成代码循环内自检退出（第9篇）
      f.cancel(true);
      throw new QueryTimeoutException("查询超时 " + timeoutMs + "ms，已取消");
    }
  }
}
```

设计决策记录：

- **行数熔断的语义坦白**：截断必须告知客户端（Avatica 层加 warning 或自定义状态码），否则用户拿截断结果做 SUM 会得出错误结论——**保护装置不能静默改变语义**。更优雅的替代：预估行数（mq.getRowCount 根节点）超阈值直接**拒绝**并提示加过滤/走重引擎，不截断。
- **超时双保险**：CANCEL_FLAG 让执行循环优雅退出（释放源端连接）；Future.cancel 兜底中断。REST/JDBC Adapter 的 Enumerator.close 必须幂等（第 9 篇坑 5）。
- **慢查询日志**：记录 SQL/各阶段耗时/plan digest/源端请求参数/汇合行数——第 9 节事故复盘的数据来源。

## 6. Step 4：服务化与多实例

第 9 篇 Avatica Server 直接复用，增量是**无状态水平扩展**：

- Avatica 的 ConnectionHandle/StatementHandle 状态默认在服务端内存——**多实例要么会话粘滞（LB sticky），要么把 Meta 状态外置**（自定义 Meta 包装把 statement 状态放 Redis）。中小规模推荐粘滞：简单，实例挂了客户端重连重跑（只读查询无副作用，重跑安全）。
- 每实例独立 SchemaAssembly（连接池各自持有）；元数据刷新各实例独立触发，版本号为最终一致。
- 健康检查：Avatica Server 无内置 health endpoint，包一层 HTTP servlet 暴露 `/health`（检查三源连通性）。

## 7. 端到端演示：一条 SQL 的完整旅程

```sql
SELECT u.REGION, p.CATEGORY, SUM(o.AMOUNT) AS TOTAL
FROM DEMO.USERS u
JOIN API.ORDERS o ON o.USER_ID = u.ID
JOIN MYSQL.PRODUCTS p ON p.ID = o.PRODUCT_ID
WHERE o.ORDER_DATE >= DATE '2026-12-01' AND o.AMOUNT > 100
GROUP BY u.REGION, p.CATEGORY
ORDER BY TOTAL DESC LIMIT 20
```

五阶段产物对照（每段标注生效机制）：

```
① SqlNode: 三表 JOIN 语法树（第3篇：Lex.MYSQL 解析）
② validated: 列绑定/类型推导/隐式 CAST（第4篇：三大支柱）
③ 逻辑计划:
   LogicalSort(fetch=20)
     LogicalAggregate(group={REGION,CATEGORY}, TOTAL=SUM)
       LogicalProject(...)
         LogicalFilter(ORDER_DATE>=... AND AMOUNT>100)
           LogicalJoin ⨝ LogicalJoin ⨝ 三个 TableScan
   + TenantShuttle: ORDERS Scan 上注入 TENANT_ID=?0（第5篇：序号不变性）
④ 段1 Hep 后:
   Filter 拆分下推: ORDER_DATE/AMOUNT 谓词落到 ORDERS 侧（第7篇 FilterIntoJoin）
   ProjectMerge: 冗余投影层消除
   段2 Volcano 后:
   EnumerableSort(fetch=20)                    ← TopN 堆实现（第9篇：LIMIT 改变算子）
     EnumerableAggregate(group=2, SUM)
       EnumerableHashJoin(p.ID=o.PRODUCT_ID)   ← build 侧=PRODUCTS(小表,统计驱动,第8篇)
         JdbcToEnumerableConverter             ← Convention 边界（第8篇）
           JdbcProject(JdbcFilter(JdbcTableScan(MYSQL.PRODUCTS)))  ← MySQL 侧裁剪+过滤
         EnumerableHashJoin(o.USER_ID=u.ID)    ← build 侧=USERS(3行!)
           EnumerableTableScan(DEMO.USERS)
           RestToEnumerableConverter
             RestTableScan(filters=[ORDER_DATE>=, AMOUNT>100, TENANT_ID=?0],
                           projects=[USER_ID,PRODUCT_ID,AMOUNT])  ← REST 下推(第8篇三件套)
⑤ 执行: Janino 编译生成类（第9篇），DataContext 注入 ?0=tenantId、时区、cancel flag
   REST 实际请求: /orders?min_amount=100&start_date=2026-12-01&tenant_id=100&fields=...
   MySQL 实际 SQL: SELECT ID, CATEGORY FROM PRODUCTS WHERE ...（抓包验证）
   结果: 20 行，TOTAL DESC
```

**讲解练习**：对着这份 dump，把每个算子归属到第 N 篇的机制——这是全系列知识的"期末综合题"。（本篇为架构级实战拆解，REST/MySQL 真实数据源与压测数字依环境而异，文中 plan 为机制示意；核心流水线代码——Planner 编排、TenantShuttle、RelRunners 执行——已在第 2/5/9 篇实测跑通。）

## 8. 质量体系

三层测试（第 7 篇单测思路的产品化）：

1. **plan 回归**：核心查询集（20~50 条覆盖 join 形态/下推/裁剪/TopN）的 expected plan 文本入库；每次升级 Calcite 版本/改规则集跑 diff。**plan 变化不等于错误，但必须人工评审**——这是优化器二开的安全带。
2. **规则单测**：每条自定义规则的触发/不触发/幂等/等价四用例（第 7 篇模板）。
3. **结果一致性**：同一查询在"全下推 plan"与"禁下推 plan（规则集全关，纯 Enumerable）"下结果集必须一致（排序无关比对+DECIMAL 精度对齐）——**下推语义错译的自动化探测器**（第 6 篇坑 1 的测试化）。

## 9. 压测与容量边界

压测方法（JMH/脚本骨架，按你的数据源落地）：

- 数据集梯度：REST 源 1 万/10 万/100 万行 × USERS 3 行 × PRODUCTS 1 千行；
- 查询形态：纯扫描/单 join/双 join+聚合/TopN/无 LIMIT 大结果；
- 观测：P50/P99 延迟、堆峰值（GC 日志）、源端请求数、编译缓存命中率。

经验结论形态（具体数字依硬件，给量级）：

| 汇合规模 | 延迟量级 | 内存量级 | 判定 |
|---|---|---|---|
| 1 万行 join+agg | 百 ms | 数十 MB | 舒适 |
| 100 万行 join+agg | 秒级 | 数百 MB | 可行，需统计准确+build 侧选对 |
| 1000 万行汇合 | 十秒级+ | GB 级 | **路由重引擎**（Trino/Flink） |
| 高基数 GROUP BY（百万分组） | 分钟级 | GB 级 | 路由重引擎 |

**路由决策表**（网关层实现：优化后取 `mq.getRowCount(root)` 与分组数估计，超阈值拒绝并提示）：

```
预估汇合行数 > 500万 或 分组数 > 50万 或 无下推可用(源不支持) → 拒绝/路由
预估超时风险(源端API限速×页数) → 提示加过滤
其余 → 本引擎执行
```

**诚实的边界声明**：mini-federation 是"中小数据量的联邦便利层"，不是 Trino 替代品。它的价值在**轻量、可嵌入、可深度定制（安全/血缘/加速）**——第 11~13 篇的场景正是叠加在这个底座上的。

## 10. 事故形态复盘（三则）

**事故 A：REST 源慢导致线程池打满。** 现象：某日 REST 接口 P99 从 200ms 劣化到 8s，联邦引擎查询线程全部阻塞在 HTTP 读，新查询排队，健康检查超时实例被摘除。根因：RestClient 超时设 30s 且无熔断，执行线程与源端慢调用同步绑定。修复：client 超时降到 5s+重试 1 次+熔断器（失败率>50% 快速失败）；查询级超时（第 5 步）独立于源端超时；**教训：联邦引擎的可用性=最弱源的可用性，必须隔离**。

**事故 B：统计缺失选错 join 序。** 现象：MySQL PRODUCTS 表从 1 千行涨到 800 万行后，某双 join 查询从 2s 劣化到 120s 且堆飙升。根因：JdbcTable 默认不给 rowCount（第 8 篇坑），CBO 一直把 PRODUCTS 当 100 行小表放 build 侧——800 万行进 HashMap。修复：Step 1 的统计采集上线；**教训：统计信息是 CBO 的眼睛，Adapter 上线 checklist 必含"统计从哪来、多久刷新"**。

**事故 C：下推语义错译结果不一致。** 现象：BI 报表某维度汇总值与 MySQL 直查差 3%。根因：MySQL 列 collation 为 ci（大小写不敏感），`CATEGORY='外设'` 的等值谓词被 JdbcFilterRule 下推后匹配行为与 Calcite 侧不一致（含尾空格/大小写变体行）。修复：collation 敏感谓词加入下推黑名单（第 6 篇坑 1）；结果一致性测试（第 8 节）纳入 CI；**教训：下推白名单不仅要问"源端能不能执行"，还要问"源端语义是否等价"**。

## 11. 小结

1. 联邦引擎=Calcite 全链路+三源 Adapter+网关保护；**需求边界与容量模型先于代码**；
2. 两段式优化（Hep 规范化→Volcano 物理化）是生产标准编排，顺序有明确理由；
3. 执行保护三件套：行数熔断（语义坦白）、超时取消（CANCEL_FLAG+Future 双保险）、慢查询日志；
4. 无状态服务化：Avatica+会话粘滞/状态外置；元数据刷新走版本化原子替换；
5. 质量三层：plan 回归/规则单测/结果一致性；压测定边界，超界路由重引擎；
6. 三则事故对应三条铁律：隔离最弱源、统计是 CBO 的眼睛、下推要语义等价。

**验收自测**：

1. 为什么 TenantShuttle 必须在两段优化之前？放到 Volcano 之后会有什么问题（从 operand 匹配与安全两个角度）？
2. 行数熔断用 LIMIT 截断有什么语义风险？给出更优雅的替代方案及其依赖的元数据。
3. 你的 REST 源 P99 劣化 10 倍，联邦引擎哪些参数/机制能防止雪崩？列出至少三层。

**下一篇预告**：《场景二·SQL 静态分析平台》——换一个完全不同的用法：**不执行任何 SQL**，只用前三段做列级血缘与影响分析，数据平台最高频也最被低估的 Calcite 场景。

---

*源码引用基于 calcite-1.42.0：`tools/Frameworks.java`、`tools/Programs.java`、`adapter/jdbc/JdbcRules.java`（rules 方法）、`adapter/jdbc/JdbcConvention.java`（of 方法）、`DataContext.Variable`、avatica `server/HttpServer.java`。本篇复用第 2/5/6/7/8/9 篇代码资产，增量见各 Step；API 签名已实测核对，端到端联邦执行依赖真实 REST/MySQL 源，未在本系列验证环境实跑。*
