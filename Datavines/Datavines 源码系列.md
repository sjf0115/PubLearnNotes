# Datavines 源码实现系列 · 总目录

> 以 Datavines 实现者视角撰写的一套源码级深度技术博客，讲清"为什么这么设计、代码怎么写、坑在哪里"。全系列共 5 篇，循序渐进，踩坑与调试细节统一集中在第 5 篇末尾复盘。

---

## 一、系列定位与写作约定

- **读者**：想搞懂 Datavines 内部机制、或要基于它做二次开发（新数据源/新指标/新引擎）的工程师。
- **深度**：源码级。每个关键结论都给出真实类/方法与仓库内路径，核心逻辑逐段拆解 + 原理解释，不做 API 罗列。
- **叙事**：按"底座 → 能力 → 引擎 → 编排 → 专题"的实现顺序推进，模拟一个人从零搭建 Datavines 的决策路径。
- **复盘**：所有异常处理、调试坑、代码与脚本不一致等问题，集中放在第 5 篇末尾，正文只讲"正常怎么跑通"。
- **配图**：每篇用「宝玉文章插图」技能生成 2-4 张（架构总览、决策流程、加载/执行时序、模块依赖等），全系列不使用 Mermaid。
- **代码基准**：片段均摘自仓库当前源码，路径以仓库根目录为基准。

---

## 二、核心知识地图（全系列要讲透的主线）

一句话主线：Datavines 的所有模块都在服务同一个模型 —— **`实际值(Actual) vs 期望值(Expected) → 结果公式(ResultFormula) → 阈值判定 → 告警`**。

四条可扩展轴（贯穿 5 篇）：

1. **Connector** —— 去哪儿、用什么方言算实际值；
2. **Metric / Expected / ResultFormula** —— 实际值算什么、期望值从哪来、怎么比出结论；
3. **Engine** —— 在哪儿算（Local/Spark/Flink/Livy）、算完怎么落库；
4. **Server** —— 什么时候算（调度）、算完怎么处理（校验/告警）。

底座是一个自研 SPI 框架 `datavines-spi`，用"接口 + 名字"把上面四条轴解耦。

---

## 三、分篇目录

### 第 1 篇 · 全景架构与 SPI 插件底座  ✅ 已完成
`01-overview-and-spi.md`

**核心问题**：整座房子由哪些模块组成？支撑"一切皆可插拔"的地基是怎么实现的？

**主要内容**：
- 第一性模型：实际值 vs 期望值 vs 结果公式；
- 14 个 Maven 模块按"底座/能力/编排/接入"四层分类与依赖方向；
- `datavines-spi` 源码拆解：`@SPI`、`Holder`、`PluginLoader` 三级缓存；
- `getPluginLoader` 三重准入校验；`META-INF/plugins/接口全名` 加载约定；`name=impl` 解析、多别名、重名冲突；
- **重点**：`getOrCreatePlugin`（同名单例）vs `getNewPlugin`（每次新建）——"插件有无状态决定用哪个"；
- 一次插件加载的完整旅程；为什么不直接用 JDK `ServiceLoader`。

**关键源码**：`datavines-spi/.../PluginLoader.java`、`SPI.java`、`Prioritized.java`、`Holder.java`、根 `pom.xml`。

**配图计划**：分层架构总览图；SPI 加载流程（资源扫描 → name=impl 解析 → 缓存）。

---

### 第 2 篇 · 校验模型：Connector 方言、Metric 指标与 Expected/ResultFormula
`02-connector-metric-expected-formula.md`

**核心问题**：一条"数据质量规则"在代码里是如何被拆成"去哪算、算什么、跟什么比、怎么算分"的？

**主要内容**：
- Connector 侧：`MetricScript` 如何为同一指标生成不同方言 SQL（`histogramActualValue` 的 MySQL `limit 50` / Oracle `rownum<=50` / SQLServer `OFFSET FETCH` 对比）；
- Metric 侧：`SqlMetric` 抽象、`getActualValue()` 委托 `ConnectorFactory.getMetricScript()`；`ColumnAvg`、`ColumnHistogram`（LIST 结果类型、`\001` 分隔 value/count、`@#@` 分隔条目、Top50→展示 Top10）；
- `DataVinesDataType`：列类型（NUMERIC/STRING/DATE_TIME）→ 指标列表映射（当前打开文件）；
- Expected 侧：`fix_value`/`none`/`last_Nd_avg`/`table_total_rows` 三类来源；`getExecuteSql` 复用 MetricScript；`isNeedDefaultDatasource`；
- ResultFormula 侧：`Count`/`Diff`/`Percentage`/`DiffPercentage`，`getResult`（参与判定）vs `getScore`（健康分）+ `MetricDirectionType`；
- 组合：三者如何拼出"波动率<X%""空值数=0""两表行数一致"等校验语义。

**关键源码**：`datavines-connector-api/.../MetricScript.java`、各 `*MetricScript`、`datavines-metric-plugins/.../ColumnAvg.java`/`ColumnHistogram.java`、`datavines-common/.../DataVinesDataType.java`、`datavines-metric-expected-plugins/*`、`datavines-metric-result-formula-plugins/*`。

**配图计划**：校验模型数据流图；方言适配对比图；Expected×Formula 组合矩阵。

---

### 第 3 篇 · 引擎执行层：从接口抽象到 Local/Spark/Livy
`03-engine-execution.md`

**核心问题**：同一份作业配置，如何被"翻译并执行"到完全不同的计算引擎上？

**主要内容**：
- Engine 抽象接口族：`EngineExecutor`(init/execute/after/cancel/getProcessResult)、`RuntimeEnvironment`、`Execution`、`Component`/`Plugin`、`EngineConstants`；
- 配置构建：`BaseJobConfigurationBuilder` 的 `engineType + "_" + type` 命名路由；sink 阶段质量检查 vs 探查的落库差异；
- **Local 引擎**（重点）：`LocalEngineExecutor → LocalRuntimeEnvironment.getExecution() → LocalExecution.execute()`；`BaseTransform` 逐条 SQL；`LocalSink/BaseJdbcSink`；结论——**多指标 SQL 串行、单 Connection 顺序执行**；
- **Spark/Livy 引擎**：`SparkEngineExecutor` 拼 `spark-submit`、Yarn 取消、`ShellCommandProcess` 脚本执行与日志回传；Livy REST batch、`livy.task.jars`；
- **引擎路由与生命周期**：`JobRunner` 按 `engineType` 选执行器、`buildJobExecutionUniqueId`（platform_engine_id）、init/execute/after 与结果回填。

**关键源码**：`datavines-engine-api/*`、`datavines-engine-config/.../BaseJobConfigurationBuilder.java`、`datavines-engine-local-api/.../LocalExecution.java`/`LocalRuntimeEnvironment.java`、`datavines-engine-core/.../BaseTransform.java`、`local-connector-jdbc/.../BaseJdbcSink.java`、`datavines-engine-spark-executor`、`datavines-engine-livy-executor`、`datavines-server/.../dqc/executor/runner/JobRunner.java`。

**配图计划**：引擎接口关系图；Local 执行链路时序；四引擎路由与提交方式对比。

---

### 第 4 篇 · Server 编排：作业模型、调度限流与结果告警
`04-server-schedule-alert.md`

**核心问题**：作业从"创建"到"跑完告警"，Server 端是如何编排的？分布式下怎么限流与容错？

**主要内容**：
- 领域模型：`Job`/`JobExecution`/`Command`/`JobSchedule`/`JobExecutionResult`/`ErrorDataRecord`；
- Command 表驱动执行：`executeJob` 落一条 command，`JobScheduler` 轮询取；
- 调度与限流：`executionOutOfThreshold`（`{engine}.execution.threshold × totalSlot`）、CPU/内存闸门 `OSUtils.checkResource`；
- 定时：Quartz 调度、DATA_PROFILE schedule 与作业关联；
- 结果校验与评分：`JobResultValidator` 按 `engineType + expectedType` 取 ExpectedValue 复核、通过/失败判定、`dv_audit_validate_result`；
- 通知插件体系：`datavines-notification-plugins`（email/dingtalk/lark/wecombot）注册与分发、notification-core；
- 端到端串一次：创建 → 调度 → 选引擎 → 执行 → 落结果 → 校验 → 告警。

**关键源码**：`datavines-server/.../dqc/coordinator/runner/JobScheduler.java`、`JobExecuteManager.java`、`dqc/coordinator/validator/JobResultValidator.java`、`repository/service/impl/JobExecutionServiceImpl.java`、`JobServiceImpl.java`、`datavines-notification/*`。

**配图计划**：作业端到端时序图；Command 驱动 + 调度限流状态流转；通知分发架构。

---

### 第 5 篇 · 数据探查（Data Profile）专题 + 全系列复盘
`05-data-profile-and-retrospective.md`

**核心问题**：数据探查是怎么"复用质量引擎"实现的？以及——回头看，这一路有哪些设计权衡与真实的坑？

**主要内容（探查专题）**：
- 三层复用：指标层（column_*）+ 引擎层（ConfigBuilder/EngineExecutor）+ 方言层（MetricScript）；
- 入口 `executeDataProfileJob`：`table_row_count` 作分母、逐列按类型展开 `metricList`、主键列跳过 histogram；
- 引擎选型：`profile.execute.engine`（默认 local，出厂即 local）、`engineParameter()` 对 spark/livy 的分支；
- 快照与批次：`data_date` 天级批次、`getCurrentTableRecords` 取 `ORDER BY data_date DESC` 最新、`getEntityProfileByUUID(uuid, dataDate)` 只捞一批；写入侧 `dataDate()` 取 execute_date/当天；
- 展示层：`DataProfileService.getColumnProfile` 分组回填、比率现算、histogram 反解析。

**主要内容（全系列复盘，集中于此）**：
1. **建表脚本落后于代码**：`dv_catalog_entity_profile` 实际建表脚本字段为 `uuid/entity_instance_uuid/metric`、无 `data_date`、无唯一键；而实体/查询/写入用的是 `entity_uuid/metric_name/data_date` + `INSERT ... ON DUPLICATE KEY UPDATE`。没有唯一键，upsert 退化为纯 insert，历史批次会堆积；`WHERE data_date=?` 会报列不存在；
2. **Local 串行 vs Spark 分布式**：宽表探查在 local 下耗时线性累加，需按数据量选引擎；
3. **`save_mode=append` 与 SQL upsert 的语义冲突**；
4. **`getOrCreatePlugin` vs `getNewPlugin` 误用导致的并发状态覆盖**（回指第 1 篇）；
5. **工具检索结果会串位/幻觉**：本系列所有结论均以 `sed/grep/直读原文` 复核为准。

**关键源码**：`CatalogEntityInstanceServiceImpl.executeDataProfileJob`、`DataProfileService.java`、`CatalogEntityProfileServiceImpl.java`、`CatalogEntityProfile.java`、`MetricConstants.java(PROFILE_COLUMN_LIST)`、`SinkSqlBuilder.getProfileValueSql`、`BaseLocalConfigurationBuilder.java`、`scripts/sql/datavines-mysql.sql`。

**配图计划**：探查三层复用架构图；data_date 快照取数流程；复盘问题对照图。

---

## 四、篇章依赖关系

```
第1篇(底座/SPI)
   └─> 第2篇(校验模型: Connector/Metric/Expected/Formula)
          └─> 第3篇(引擎执行: 承载第2篇生成的 SQL)
                 └─> 第4篇(Server 编排: 调度并运行第3篇的引擎)
                        └─> 第5篇(探查专题 + 复盘: 复用 2/3/4 全部机制)
```

建议顺序阅读；每篇也可独立成文。

---

## 五、交付节奏

- 目录（本文件）→ 你审阅确认篇目与深度；
- 之后逐篇撰写，每篇完成即单独交付，便于中途调整口径、篇幅与配图风格；
- 第 1 篇已完成（`01-overview-and-spi.md`），待你反馈后进入第 2 篇。
