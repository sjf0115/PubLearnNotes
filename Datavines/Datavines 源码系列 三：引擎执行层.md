# Datavines 源码实现系列（三）：引擎执行层 —— 同一份配置，如何落到 Local / Spark / Livy

> 前两篇我们讲完了"地基（SPI）"和"要算什么（校验模型）"。这一篇回答一个现实问题：一条规则被翻译成 SQL 之后，**到底在哪儿、用什么算力被执行？** 为什么同一份配置，既能在一台单机用 JDBC 跑完，也能提交成 `spark-submit` 到 Yarn 上跑？
>
> 本篇所有代码均已用真实源码核对，路径以仓库根目录为基准，关键结论标注了文件与行号。

（配图建议：引擎执行层总览 —— JobRunner 按 engineType 路由到 Local(进程内 JDBC) / Spark(spark-submit) / Livy(REST batch) 三条分支。用「宝玉文章插图」生成，全系列不用 Mermaid。）

---

## 一、引擎层要解决的核心矛盾

第 2 篇我们得到了一堆"带占位符的 SQL 模板"（`${table}`、`${column}`）。把它们变成"真正跑完并把结果落库"，中间隔着几个必须回答的问题：

1. **在哪跑**：单机 JDBC？还是提交到 Spark/Flink 集群？
2. **怎么组织**：一个作业往往有几十上百条指标 SQL，先算什么后算什么？结果怎么收拢？
3. **怎么终止**：用户点"取消"时，正在跑的 SQL / 已提交的远程任务怎么被中断？

Datavines 的答案是把"执行"抽象成一个 SPI 扩展点 `EngineExecutor`，不同引擎各实现一套。我们顺着**契约 → 路由 → 一种最简实现（Local）→ 一种提交式实现（Spark）** 的顺序拆。

---

## 二、契约：`EngineExecutor` 只有 7 个方法

`datavines-engine/datavines-engine-api/.../engine/EngineExecutor.java`，一个标了 `@SPI` 的接口：

```java
@SPI
public interface EngineExecutor {
    void init(JobExecutionRequest jobExecutionRequest, Logger logger, Configurations configurations) throws Exception;
    void execute() throws Exception;
    void after() throws Exception;
    void cancel() throws Exception;
    boolean isCancel() throws Exception;
    ProcessResult getProcessResult();
    JobExecutionRequest getTaskRequest();
}
```

这几个方法定义了所有引擎的**统一生命周期**：

- `init`：注入"这一次执行"的上下文——`jobExecutionRequest`（含配置、engineType、唯一 ID）、`logger`、`configurations`。
- `execute`：真正跑。
- `after`：收尾钩子（Local 基本是空实现，见下文）。
- `cancel` / `isCancel`：协作式取消（注意是"协作"，不是强杀——后面 Local 段落详解）。
- `getProcessResult` / `getTaskRequest`：把执行结果和请求回吐给调度层。

**为什么 `init` 要把 `jobExecutionRequest`、`logger` 存成字段？** 因为 `EngineExecutor` 是**有状态**的——它持有"某一次作业执行"的全部上下文。这一点直接决定了下一节的路由方式。

---

## 三、路由：`JobRunner` 用 `getNewPlugin(engineType)` 选引擎

真正的编排在 server 侧的 `datavines-server/.../dqc/executor/runner/JobRunner.java`。核心就几行（已核对行号）：

```java
// L63-68
PluginLoader.getPluginLoader(EngineExecutor.class)
           .getNewPlugin(jobExecutionRequest.getEngineType());   // ← 注意是 getNewPlugin
engineExecutor.init(jobExecutionRequest, taskLogger, configurations);
engineExecutor.execute();
engineExecutor.after();
...
// L110
engineExecutor.cancel();
```

这里有一个**与第 1 篇遥相呼应的关键决策**：选引擎用的是 `getNewPlugin` 而不是 `getOrCreatePlugin`。

回顾第 1 篇：`getOrCreatePlugin(name)` 是"同名全局单例"，`getNewPlugin(name)` 是"每次都 new 一个新实例"。`EngineExecutor` 在 `init` 里把 `jobExecutionRequest`、`logger` 写进了自身字段（见第二节）——**它是有状态的**。如果这里用单例，两个并发作业就会共用同一个 executor 实例，后一个 `init` 会把前一个的 `jobExecutionRequest` 直接覆盖，结果张冠李戴。所以必须 `getNewPlugin`，一个作业一个新 executor。

> 一句话记住这个设计：**"插件有没有状态"决定用哪个 SPI 取实例方法**。`EngineExecutor`（有状态）→ `getNewPlugin`；`ConnectorFactory`（无状态）→ 可以 `getOrCreatePlugin`。

`jobExecutionRequest.getEngineType()` 的取值就是 SPI 注册名：`local` / `spark` / `flink` / `livy`——它们分别对应各自 jar 在 `META-INF/plugins/io.datavines.engine.api.engine.EngineExecutor` 里注册的一行 `local=...LocalEngineExecutor`。路由完全是第 1 篇那套 SPI 机制，没有任何 if-else 硬编码引擎类。

---

## 四、两种执行范式：进程内 vs 外部提交

`EngineExecutor` 的实现分成两大流派，理解了这个分野，具体引擎就不难了：

| | Local 引擎 | Spark / Livy 引擎 |
|---|-----------|-------------------|
| 父类 | `AbstractEngineExecutor` | `AbstractYarnEngineExecutor` 等 |
| `execute()` 干什么 | **进程内**直接建 JDBC 连接逐条跑 | 拼一条命令行 / REST 请求，**提交给外部集群** |
| `buildCommand()` | 返回 `null`（不需要命令） | 返回 `spark-submit ...` 完整命令 |
| 取消方式 | 中断正在跑的 `Statement` | 杀子进程 / kill Yarn application |
| 算力 | 单机 | 分布式 |

Local 的 `buildCommand()` 直接 `return null`（源码 `LocalEngineExecutor` L73-76），而 Spark 的 `buildCommand()` 拼出一整套 `spark-submit` 参数——这一个方法就把两流派的区别点透了。下面各拆一侧。

---

## 五、Local 引擎（重点）：一条 SQL 一条 SQL 地串行跑

### 5.1 入口：`LocalEngineExecutor`

`datavines-engine/.../datavines-engine-local-executor/.../LocalEngineExecutor.java`：

```java
public class LocalEngineExecutor extends AbstractEngineExecutor {
    private LocalDataVinesBootstrap bootstrap;

    @Override
    public void init(JobExecutionRequest req, Logger logger, Configurations configurations) {
        Thread.currentThread().setName(...);      // 线程名 = 作业执行唯一 ID，便于日志定位
        this.jobExecutionRequest = req;
        this.logger = logger;
    }

    @Override
    public void execute() throws Exception {
        String[] args = new String[1];
        args[0] = jobExecutionRequest.getApplicationParameter();  // 整份作业配置（JSON）
        bootstrap = new LocalDataVinesBootstrap(this.logger);
        this.processResult = bootstrap.execute(args);             // 进程内直接跑
    }

    @Override
    public void cancel() throws Exception {
        if (bootstrap != null) { bootstrap.stop(); this.cancel = true; }  // 协作式停止
    }

    @Override
    protected String buildCommand() { return null; }   // Local 不需要命令行
}
```

关键：`execute` 把配置 JSON 交给 `LocalDataVinesBootstrap.execute(args)`，在**当前进程内**完成一切。`cancel` 调用 `bootstrap.stop()`——注意它只是置一个停止标志（`this.cancel = true`），并不是强杀线程，真正的中断发生在执行循环里的检查点。

### 5.2 编排：`LocalExecution.execute(sources, transforms, sinks)`

真正的主循环在 `datavines-engine-local-api/.../LocalExecution.java`。它 `implements Execution<LocalSource, LocalTransform, LocalSink>`，`execute` 方法把三类组件**按参数传入**（不是成员字段），然后走三段 `for`：

```java
@Override
public void execute(List<LocalSource> sources, List<LocalTransform> transforms, List<LocalSink> sinks) throws Exception {
    if (CollectionUtils.isEmpty(sources)) return;
    ...
    // 第一段：sources —— 建立连接、执行 preSql
    for (LocalSource localSource : sources) {
        switch (SourceType.of(localSource.getConfig().getString(PLUGIN_TYPE))) {
            case SOURCE:  ... setSourceConnection(...); checkTableExist(); executeScript(preSql, ...); break;
            case TARGET:  ... setTargetConnection(...); ...
            case METADATA:... setMetadataConnection(...);
        }
    }

    // 第二段：transforms —— 逐条指标 SQL 执行（串行核心）
    List<ResultList> taskResult = new ArrayList<>();
    List<ResultList> actualValue = new ArrayList<>();
    for (LocalTransform localTransform : transforms) {
        if (localRuntimeEnvironment.isStop()) { break; }      // ← 取消检查点
        switch (TransformType.of(localTransform.getConfig().getString(PLUGIN_TYPE))) {
            case ACTUAL_VALUE:
                ResultList a = localTransform.process(localRuntimeEnvironment);
                actualValue.add(a); taskResult.add(a); break;
            case EXPECTED_VALUE_FROM_SOURCE:
            case EXPECTED_VALUE_FROM_TARGET_SOURCE:
            case EXPECTED_VALUE_FROM_METADATA_SOURCE:
                taskResult.add(localTransform.process(localRuntimeEnvironment)); break;
        }
    }

    // 第三段：sinks —— 按类型落库
    for (LocalSink localSink : sinks) {
        if (localRuntimeEnvironment.isStop()) { break; }      // ← 取消检查点
        switch (SinkType.of(localSink.getConfig().getString(PLUGIN_TYPE))) {
            case ERROR_DATA:      localSink.output(null, env); break;
            case ACTUAL_VALUE:
            case PROFILE_VALUE:   localSink.output(actualValue, env); break;   // 探查落这里
            case VALIDATE_RESULT: localSink.output(taskResult, env); break;     // 校验结果落这里
        }
    }
    post(postSql);                 // 收尾：drop 临时视图等
    localRuntimeEnvironment.close();
}
```

这段代码信息量极大，逐点解读：

1. **三段 for、纯串行**：先把所有 source 的连接建好，再**一条一条**跑 transform，最后**一条一条**跑 sink。整个方法里没有任何线程池、并行流、`Future`——这就是"Local 引擎串行执行多指标 SQL"的最直接证据。
2. **连接是先建立、后复用的**：source 阶段把 `SOURCE/TARGET/METADATA` 三种连接放进 `localRuntimeEnvironment`，transform 阶段直接从 env 里取。这解释了第 2 篇里"期望值可能来自 metadata source"——因为这里就同时持有源库、目标库、元数据库三条连接。
3. **取消是协作式的**：`isStop()` 检查只在 transform / sink 的循环边界生效。也就是说，点取消不会打断"正在执行的那条 SQL"，而是要等它跑完、进下一个迭代时才 break。
4. **Sink 四大类型**（`ERROR_DATA / ACTUAL_VALUE / PROFILE_VALUE / VALIDATE_RESULT`）：质量校验走 `VALIDATE_RESULT`，数据探查走 `PROFILE_VALUE`（见第 5 篇），错误明细走 `ERROR_DATA`。**同一条 for 循环，靠 `PLUGIN_TYPE` 分流到不同落库目标**——这又是一次"用字符串名字做路由"，和第 1 篇的 SPI 思想一脉相承。

### 5.3 单条 transform：`SqlTransform` → `ActualValueExecutor`

上面 `localTransform.process(env)` 的真实实现（`datavines-engine-local-transform/.../sql/SqlTransform.java`）：

```java
@Override
public ResultList process(LocalRuntimeEnvironment env) throws DataVinesException {
    ResultList resultList = null;
    try {
        String sql = config.getString(SQL);            // 一个 transform 实例 = 一条 SQL
        String pluginType = config.getString(PLUGIN_TYPE);
        switch (TransformType.of(pluginType)){
            case ACTUAL_VALUE :
                resultList = new ActualValueExecutor().execute(env.getSourceConnection().getConnection(), config, env); break;
            case EXPECTED_VALUE_FROM_METADATA_SOURCE :
                resultList = new ExpectedValueExecutor().execute(env.getMetadataConnection().getConnection(), config, env); break;
            case EXPECTED_VALUE_FROM_SOURCE :
                ... env.getSourceConnection() ...
            case EXPECTED_VALUE_FROM_TARGET_SOURCE:
                ... env.getTargetConnection() ...
        }
    } catch (Exception e) {
        // 出错时 drop 掉失效数据视图，避免脏残留
        SqlUtils.dropView(config.getString(INVALIDATE_ITEMS_TABLE), env.getSourceConnection().getConnection());
        throw new DataVinesException("transform execute error: ", e);
    }
    return resultList;
}
```

**一个 `SqlTransform` 只对应一条 SQL**（`config.getString(SQL)`）。结合 5.2 的 for 循环，就能推出本篇最重要的结论：一个指标的取数 SQL 是列表里的一个 transform，N 个指标 = N 个 transform = 被 for 循环**串行**跑 N 次。

最底层的 `ActualValueExecutor.execute`（同目录）则是最朴素的一次 JDBC 调用：

```java
statement = connection.createStatement();
env.setCurrentStatement(statement);            // ← 记录当前 statement，供取消时打断
resultSet = statement.executeQuery(sql);
resultList = SqlUtils.getListFromResultSet(resultSet);
...
// 多行结果用 "@#@" join 成一个值（和第 2 篇 histogram 的分隔符呼应）
dataMap.put(key, String.join("@#@", valueList.toArray(new String[]{})));
...
finally { SqlUtils.closeResultSet(resultSet); SqlUtils.closeStatement(statement); env.setCurrentStatement(null); }
```

注意 `env.setCurrentStatement(statement)`：这是协作式取消能落地的关键——把"正在跑的 statement"登记到 env 上，取消路径可以调用它的 `.cancel()` 打断当前这条 SQL。而多行结果用 `@#@` 拼接，正是第 2 篇讲的"非数值结果编码"在 Java 侧的镜像。

### 5.4 串行带来的现实代价

因为是串行、单连接，Local 引擎跑"宽表全字段画像"时，耗时约等于所有指标 SQL 的**线性累加**。一张 50 列、每列 5 个指标的表 = 250 条 SQL 排队跑。这就是为什么第 5 篇复盘会强调：**大表探查/校验要谨慎评估是否切 Spark/Livy**，Local 只适合中小数据量。

---

## 六、Spark 引擎：把活儿变成一条 `spark-submit`

对比着看外部提交流派。`datavines-engine-spark-executor/.../SparkEngineExecutor.java`：

```java
public class SparkEngineExecutor extends AbstractYarnEngineExecutor {
    private static final String SPARK2_COMMAND = "${SPARK_HOME2}/bin/spark-submit";
    private Configurations configurations;

    @Override
    public void init(JobExecutionRequest req, Logger logger, Configurations configurations) {
        ...
        this.shellCommandProcess = new ShellCommandProcess(this::logHandle, logger, req, configurations);
        this.configurations = configurations;
    }

    @Override
    public void execute() throws Exception {
        this.processResult = shellCommandProcess.run(buildCommand());   // ← 跑命令，而非跑 SQL
        logger.info("process result: " + JSONUtils.toJsonString(this.processResult));
    }

    @Override
    protected String buildCommand() {
        SparkParameters p = JSONUtils.parseObject(jobExecutionRequest.getEngineParameter(), SparkParameters.class);
        String basePath = System.getProperty("user.dir").replace("/bin", "/libs");
        p.setMainJar(basePath + "/" + configurations.getString("data.quality.jar.name"));   // 主 jar
        String pluginDir = ... "/plugins/spark";
        if (FileUtils.isExist(pluginDir)) {
            List<String> filePathList = FileUtils.getFileList(pluginDir);
            // 把 plugins/spark 下所有 jar 自动拼进 --jars
            p.setJars(" --jars " + String.join(",", filePathList));
        }
        ...
    }
}
```

三个和 Local 截然不同的点：

1. **`execute` 跑的是命令，不是 SQL**：`shellCommandProcess.run(buildCommand())`。引擎本身不连数据库算指标，而是把整份作业配置打包成一个参数，提交 `spark-submit`，由集群上的 `data.quality.jar` 去执行（里面复用的正是第二篇的 MetricScript + 本层的编排）。
2. **`buildCommand` 做插件发现**：扫描 `plugins/spark` 目录，把该目录下所有 jar 自动拼进 `--jars`。这就是"加一个 connector/metric 只需往 plugins 目录丢 jar"在提交式引擎上的落地——和第 1 篇 classpath 扫描是同一思路的分布式版本。
3. **`ShellCommandProcess` + `logHandle`**：子进程的输出通过回调 `this::logHandle` 实时回传到作业日志，用户在界面能看到 spark-submit 的进度。取消则是杀这个子进程 / kill Yarn application。

> Livy 引擎属于同一"外部提交"流派，区别只是提交方式走 Livy 的 REST batch 接口而非本地 shell。**本节 Local/Spark 代码均已逐行核对；Livy 的 REST 细节本次未逐行直读，如需精确到方法，请以 `datavines-engine-livy-executor` 源码为准。** 这里保持诚实，不把没直读的东西写成"源码事实"。

---

## 七、把引擎层串起来看

一次 `engineType=local` 的作业执行，完整调用链是：

```
JobRunner
  → PluginLoader.getPluginLoader(EngineExecutor.class).getNewPlugin("local")   // 路由，新实例
  → engineExecutor.init(request, logger, configs)                             // 注入有状态上下文
  → engineExecutor.execute()
        → LocalEngineExecutor.execute()
              → LocalDataVinesBootstrap.execute([configJson])
                    → LocalExecution.execute(sources, transforms, sinks)
                          → for transforms: SqlTransform.process → ActualValueExecutor → JDBC executeQuery  (串行)
                          → for sinks:      LocalSink.output  (VALIDATE_RESULT / PROFILE_VALUE / ERROR_DATA)
  → engineExecutor.after()
```

而 `engineType=spark` 时，链路在 `engineExecutor.execute()` 处岔开：不再建 JDBC 连接，而是 `ShellCommandProcess.run("spark-submit ... --jars ... DataVinesSpark.jar 配置参数")`，把同样的活儿甩给集群。**上层 `JobRunner` 对此毫不知情——它只认 `EngineExecutor` 契约，这正是 SPI 抽象的价值。**

---

## 八、本篇踩坑复盘（正文结束后集中）

1. **别把 `getOrCreatePlugin` 用在 `EngineExecutor` 上**。第 3 节已述：executor 有状态（持有 `jobExecutionRequest`/`logger`），误用单例会导致并发作业互相覆盖上下文。这是本系列反复强调的"有状态 → `getNewPlugin`"最典型的落点。

2. **Local 的 `cancel` 是协作式的，不是强杀**。`isStop()` 只在 transform/sink 的循环边界检查；正在跑的那条 SQL 靠 `env.setCurrentStatement()` 登记的 statement 去打断。如果某条指标 SQL 本身卡死（比如源库长锁），取消会有延迟——排查"点了取消没立刻停"时先想到这里。

3. **Local 串行 = 宽表慢**。第 5.4 节，耗时线性累加。中小表用 Local 图省事，大表/宽表要果断切 Spark 或 Livy，不要把 Local 当万能。

4. **Sink 靠 `PLUGIN_TYPE` 分流，不是靠不同代码路径**。`VALIDATE_RESULT / PROFILE_VALUE / ERROR_DATA` 共用同一个 for 循环，只有拼 SQL 的目标表不同。改落库逻辑时务必三个 case 都检查，别只改校验漏了探查。

5. **提交式引擎的 `--jars` 来自目录扫描**。`buildCommand` 把 `plugins/spark` 下所有 jar 塞进 `--jars`。如果新加的 connector jar 没被带上，先确认它是不是被放进了对应引擎的 `plugins/<engine>` 目录，而不是想当然去改主 pom。

---

## 九、下一篇预告

引擎层解决了"怎么算、在哪算"。但作业**什么时候触发、多个作业如何排队、算完的结果如何判定通过与否、失败后如何告警**，还都在 Server 编排层。第 4 篇《Server 编排：作业模型、调度限流与结果告警》会拆开 Command 表驱动、`JobScheduler` 的按引擎限流、以及 `JobResultValidator` 如何复用第 2 篇的 Expected/Formula 做最终判定，并串一次"创建 → 调度 → 执行 → 落库 → 校验 → 告警"的完整链路。

---

*本篇所有代码均摘自仓库当前版本源码，路径与行号经 `nl`/`grep` 逐一核对。Livy 的 REST 细节未逐行直读，已在正文中明确标注。全系列不使用 Mermaid。*
