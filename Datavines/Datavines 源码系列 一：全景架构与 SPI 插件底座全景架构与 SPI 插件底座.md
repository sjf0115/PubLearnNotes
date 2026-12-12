# Datavines 源码实现系列（一）：全景架构与 SPI 插件底座

> 我是 Datavines 的实现者。这个系列会用最"内部人"的视角，把 Datavines 从底座到引擎、从指标到调度的实现细节一层层拆开。不讲怎么点界面，只讲代码为什么这么写、当初绕过了哪些坑。
>
> 第一篇，我们先把整座房子立起来：它由哪些模块组成、核心抽象是什么，以及支撑"一切皆可插拔"的那块基石——`datavines-spi`。

（配图建议：一张分层架构总览图，从 UI → Server → Runner/Engine → Connector/Metric → SPI 底座。用「宝玉文章插图」生成，风格统一。）

---

## 一、先想清楚：Datavines 到底在做一件什么事

抛开所有工程细节，Datavines 做的是一件非常朴素的事：**拿一个"实际算出来的值"，去和一个"期望值"比，判断数据是否健康。**

比如：

- 某张表今天有多少行？（实际值）—— 期望它是 100 万（期望值）—— 偏差超过 10% 就告警（结果公式 + 阈值）。
- 某个字段有多少空值？（实际值）—— 期望是 0（期望值）—— 只要不为 0 就算失败。
- 两张表做对账，金额合计对不对得上？（实际值来自 A 表，期望值来自 B 表）。

这个 `实际值 vs 期望值 → 公式计算 → 阈值判定` 的模型，就是整个 Datavines 的"第一性原理"。后面你会看到，所有的模块设计，本质上都是在为这个模型服务：

- **Connector** 负责"去哪儿把实际值算出来"（连数据库、生成方言 SQL）；
- **Metric** 负责"实际值具体怎么算"（count、avg、null、histogram……）；
- **Expected / ResultFormula** 负责"期望值从哪来、两者怎么运算成结论"；
- **Engine** 负责"在哪儿算、算完怎么落库"（本地 JDBC、Spark、Flink、Livy）；
- **Server** 负责"什么时候算、算完要不要告警"。

一个开源的数据质量平台，最难的不是把某一个功能做出来，而是**让这四五个维度都能独立扩展**：今天想接一个新数据库，不能要求你把引擎也改一遍；明天想加一个新指标，不能要求你把所有方言 SQL 都补一遍。

**这就引出了 Datavines 的第二个设计支柱：一切皆可插拔，而插拔的地基就是一个自研的 SPI 框架。**

---

## 二、模块全景：14 个 Maven 模块是怎么分工的

从根 `pom.xml` 的 `<modules>` 可以看到 Datavines 的顶层切分：

```xml
<module>datavines-common</module>
<module>datavines-engine</module>
<module>datavines-cli</module>
<module>datavines-connector</module>
<module>datavines-ui</module>
<module>datavines-client</module>
<module>datavines-metric</module>
<module>datavines-notification</module>
<module>datavines-spi</module>
<module>datavines-dist</module>
<module>datavines-server</module>
<module>datavines-registry</module>
<module>datavines-core</module>
<module>datavines-runner</module>
```

我习惯把它们按"职责层次"分四类来记，而不是按目录顺序：

| 层次 | 模块 | 职责 |
|------|------|------|
| **底座层** | `datavines-spi` | 插件加载框架，被几乎所有模块依赖 |
| | `datavines-common` | 公共实体、配置、工具、枚举（如 `DataVinesDataType`） |
| | `datavines-core` | 框架级核心（上下文、Web 基础、通用配置） |
| **能力层** | `datavines-connector` | 数据源抽象 + 15+ 方言插件（MySQL/ClickHouse/Hive/Oracle/…） |
| | `datavines-metric` | 指标插件 + 期望值插件 + 结果公式插件 |
| | `datavines-engine` | 执行引擎抽象 + Local/Spark/Flink/Livy 四套实现 |
| **编排层** | `datavines-server` | 作业/调度/执行编排、Web API、元数据目录、结果校验与告警 |
| | `datavines-runner` | 独立作业执行入口 |
| | `datavines-registry` | 执行节点的注册发现（分布式） |
| **接入层** | `datavines-ui` | 前端 |
| | `datavines-client` | HTTP / 编程式客户端 |
| | `datavines-cli` | 命令行 |
| | `datavines-dist` | 打包分发 |

一个关键的依赖方向：**能力层（connector/metric/engine）都依赖 `datavines-spi`，但彼此之间尽量不直接依赖。** 它们通过"接口 + SPI 名字"来解耦。比如引擎要算一个指标的实际值，它不会 `new ColumnAvg()`，而是 `PluginLoader.getPluginLoader(SqlMetric.class).getNewPlugin("column_avg")`。这就是为什么后面加一个指标、加一个数据库，可以做到"改一处、加一个 jar"。

---

## 三、SPI 底座：`datavines-spi` 只有 6 个类

整个插件框架小得惊人，一共只有 6 个文件：

```
datavines-spi/src/main/java/io/datavines/spi/
├── PluginLoader.java     (486 行，核心)
├── SPI.java              (注解)
├── Prioritized.java      (优先级接口)
└── utils/
    ├── ClassUtils.java
    ├── Holder.java
    └── UnsafeStringWriter.java
```

它脱胎于 Dubbo 的 `ExtensionLoader`，但做了大幅裁剪——我们不需要 Dubbo 的自适应扩展（`@Adaptive`）、IoC 自动注入、AOT 包装那一套，我们只需要"按名字加载一个接口实现，并且缓存住"。下面逐层拆。

### 3.1 `@SPI`：一个纯粹的标记注解

```java
@Documented
@Retention(RetentionPolicy.RUNTIME)
@Target({ElementType.TYPE})
public @interface SPI {
    String value() default "";
}
```

运行时保留、只能打在类型上。它的作用只有一个：**给 `PluginLoader` 一个"准入许可"**。任何接口想被当作扩展点加载，必须标 `@SPI`。你会在 `ConnectorFactory`、`SqlMetric`、`ExpectedValue`、`ResultFormula`、`EngineExecutor`、`JobConfigurationBuilder` 这些接口上反复看到它。

### 3.2 `Holder`：给 volatile 变量穿个外套

```java
public class Holder<T> {
    private volatile T value;
    public void set(T value) { this.value = value; }
    public T get() { return value; }
}
```

`volatile` 保证多线程下读到的永远是最新值。`PluginLoader` 用它来持有"已加载的 class 映射表"和"每个名字对应的实例"。这是实现无锁/双检锁缓存的基础构件。

### 3.3 `PluginLoader` 的缓存结构：读懂这 5 个字段就读懂了它

```java
// 全局：接口类型 -> 该类型的加载器（一个接口一个 loader）
private static final ConcurrentMap<Class<?>, PluginLoader<?>> PLUGIN_LOADERS = new ConcurrentHashMap<>(64);

// 全局：实现类 -> 实例（注意 key 是 Class，不是名字）
private static final ConcurrentMap<Class<?>, Object> PLUGIN_INSTANCES = new ConcurrentHashMap<>(64);

// 每个 loader 内部：类 -> 名字（反向映射，给 getPluginName 用）
private final ConcurrentMap<Class<?>, String> cachedNames = new ConcurrentHashMap<>();

// 每个 loader 内部：名字 -> 实现类（懒加载后填充）
private final Holder<Map<String, Class<?>>> cachedClasses = new Holder<>();

// 每个 loader 内部：名字 -> 实例持有器（getOrCreatePlugin 的单例缓存）
private final ConcurrentMap<String, Holder<Object>> cachedInstances = new ConcurrentHashMap<>();
```

这里有一个**非常值得注意的设计细节**：`PLUGIN_INSTANCES` 的 key 是 **`Class`**，而 `cachedInstances` 的 key 是 **`String`（名字）**。这直接决定了 `getNewPlugin` 和 `getOrCreatePlugin` 两种取实例语义的差异——我们先按下，放到 3.6 讲。

### 3.4 准入门槛：`getPluginLoader`

```java
public static <T> PluginLoader<T> getPluginLoader(Class<T> type) {
    if (type == null) throw new IllegalArgumentException("Plugin type == null");
    if (!type.isInterface()) throw new IllegalArgumentException("... is not an interface!");
    if (!withPluginAnnotation(type)) throw new IllegalArgumentException("... NOT annotated with @SPI!");

    PluginLoader<T> loader = (PluginLoader<T>) PLUGIN_LOADERS.get(type);
    if (loader == null) {
        PLUGIN_LOADERS.putIfAbsent(type, new PluginLoader<T>(type));
        loader = (PluginLoader<T>) PLUGIN_LOADERS.get(type);
    }
    return loader;
}
```

三重校验：**非空、必须是接口、必须标 `@SPI`**。任何一条不满足直接抛异常——这让"用错扩展点"在第一次加载时就暴露，而不是等到 `newInstance` 时才报一个诡异的 `ClassCastException`。

拿到 loader 那段用了 `putIfAbsent` + 再 `get`，是并发 Map 的标准双重检查写法，保证同一个接口在全进程只有一个 `PluginLoader` 实例（进而共享同一份缓存）。

### 3.5 加载约定：`META-INF/plugins/接口全限定名`

核心路径在这里：

```java
private static final String PLUGIN_DIR = "META-INF/plugins/";
private static final Pattern NAME_SEPARATOR = Pattern.compile("\\s*[,]+\\s*");

private Map<String, Class<?>> loadPluginClasses() {
    Map<String, Class<?>> pluginClasses = new HashMap<>();
    loadDirectory(pluginClasses, type.getName());   // 文件名 = 接口全限定名
    return pluginClasses;
}
```

也就是说，一个插件 jar 里要放一个文本文件，**文件名就是它扩展的接口全限定名**，内容是一行行的 `名字=实现类全限定名`：

```properties
# 文件路径：META-INF/plugins/io.datavines.connector.api.ConnectorFactory
mysql=io.datavines.connector.plugin.MySQLConnectorFactory
clickhouse=io.datavines.connector.plugin.ClickHouseConnectorFactory
```

`loadResource` 逐行解析这个文件：

```java
while ((line = reader.readLine()) != null) {
    final int ci = line.indexOf('#');
    if (ci >= 0) line = line.substring(0, ci);   // 支持行内 # 注释
    line = line.trim();
    if (!line.isEmpty()) {
        String name = null;
        int i = line.indexOf('=');
        if (i > 0) {
            name = line.substring(0, i).trim();  // = 左边是插件名
            line = line.substring(i + 1).trim(); // = 右边是实现类
        }
        if (!line.isEmpty()) {
            loadClass(pluginClasses, resourceUrl, Class.forName(line, true, classLoader), name);
        }
    }
}
```

注意它和 JDK 原生 `ServiceLoader` 的最大区别之一：**支持 `key=value` 形式的显式命名**。原生 SPI 只能给你一串实现类、按类型遍历；而 Datavines 需要的是"给我一个叫 `mysql` 的工厂"，所以必须自己写解析器。

`loadClass` 里还有两个细节：

```java
if (!type.isAssignableFrom(clazz)) {
    throw new IllegalStateException("... is not subtype of interface."); // 类型安全校验
}
if (StringUtils.isEmpty(name)) {
    name = findAnnotationName(clazz);  // 没写名字就自动推导
}
String[] names = NAME_SEPARATOR.split(name);  // 一个类可以挂多个别名
for (String n : names) {
    cacheName(clazz, n);
    saveInPluginClass(pluginClasses, clazz, n);
}
```

- **自动命名兜底** `findAnnotationName`：如果配置文件里只写了类名没写 `名字=`，它用"类名去掉接口后缀再小写"当默认名（比如实现 `SqlMetric` 的类叫 `ColumnAvg`，去掉后缀 + 小写能得到一个默认键）。
- **一个实现类挂多个名字**：`NAME_SEPARATOR` 按逗号切分，`mysql,mariadb=MySQLConnectorFactory` 这样两个键都指向同一个类。
- **重名即冲突**：`saveInPluginClass` 里如果发现同一个名字已经映射到另一个不同的类，直接抛异常并打印 duplicate 信息——把"插件打架"这种问题在启动阶段就炸出来。

### 3.6 全篇最重要的一处区别：`getOrCreatePlugin` vs `getNewPlugin`

这两个方法看起来都是"按名字拿实例"，语义却完全不同，用错会踩大坑：

```java
// 语义：同名全局单例（懒加载 + 双检锁）
public T getOrCreatePlugin(String name) {
    final Holder<Object> holder = getOrCreateHolder(name);
    Object instance = holder.get();
    if (instance == null) {
        synchronized (pluginLock) {
            instance = holder.get();
            if (instance == null) {
                instance = createPlugin(name);
                holder.set(instance);
            }
        }
    }
    return (T) instance;
}

// 语义：每次都 new 一个新对象
public T getNewPlugin(String name){
    Class<?> clazz = getPluginClasses().get(name);
    if (clazz == null) throw findException(name);
    T instance = (T) clazz.newInstance();     // 关键：直接 newInstance
    PLUGIN_INSTANCES.putIfAbsent(clazz, instance);
    return instance;
}
```

- `getOrCreatePlugin`：走 `cachedInstances`（名字→实例）双检锁，**同一个名字只会创建一个实例**，是"无状态复用"的场景用的。比如按 `connectorType` 拿 `ConnectorFactory`（`getOrCreatePlugin("mysql")`），工厂是无状态的，复用没问题。
- `getNewPlugin`：每次 `newInstance()`，**返回一个全新的实例**。典型用法是 `JobRunner` 取 `EngineExecutor`——`getNewPlugin(engineType)`。为什么？因为 `EngineExecutor` 里要持有 `init(request, logger, config)` 传进去的**一次执行的上下文**（jobExecutionRequest、logger、各种可变状态）。如果这里用单例，两个并发作业就会共用同一个 executor、互相把对方的 request 覆盖掉。

> 这就是 3.3 里那句"缓存 key 一个是 Class、一个是 String"的现实意义：`getOrCreatePlugin` 以"名字"为单位复用，天然要求实现类无状态；而有状态的组件必须走 `getNewPlugin`，用新实例换隔离性。选哪个方法，本质是在问自己一句——**这个插件到底有没有状态？**

### 3.7 可枚举与优先级：`getSupportedPlugins` / `getSupportedPluginInstances`

```java
public Set<String> getSupportedPlugins() {
    return Collections.unmodifiableSet(new TreeSet<>(getPluginClasses().keySet()));
}

public Set<T> getSupportedPluginInstances() {
    ...
    for (String name : supportedPlugins) instances.add(getOrCreatePlugin(name));
    instances.sort(Prioritized.COMPARATOR);   // 按优先级排序
    return new LinkedHashSet<>(instances);
}
```

`getSupportedPlugins()` 返回全部已注册的名字（TreeSet 保证有序）——前端"可选指标列表""可选引擎列表""可选告警渠道列表"基本都来自这里。`Prioritized` 接口（`getPriority()` + 一个把实现了 `Prioritized` 的对象排在前面的 `COMPARATOR`）让多个实现在枚举时能按优先级排列，为将来"同类插件择优"留了口子。

`getSupportedPlugins` 还有个隐藏用途：**能力探测**。还记得我们前几轮聊到的 `checkJobExecutionParameter` 吗？它想校验"某引擎是否支持某指标"，思路正是拼一个 `engineType + "_" + metricType` 的名字，然后去 `getSupportedPlugins()` 里 `contains`——用 SPI 的名字表当成一张"能力矩阵"来查。

---

## 四、串起来看：一次插件加载的完整旅程

我们把上面零件拼成一个具体场景——假设 Server 端要为某个作业选执行引擎（真实代码在 `JobRunner` 里）：

```java
engineExecutor = PluginLoader
        .getPluginLoader(EngineExecutor.class)      // 1. 拿到 EngineExecutor 这个扩展点的 loader（必须 @SPI）
        .getNewPlugin(jobExecutionRequest.getEngineType()); // 2. 按 "local"/"spark" 新建一个执行器
engineExecutor.init(jobExecutionRequest, taskLogger, configurations);
engineExecutor.execute();
```

背后发生的事：

1. `getPluginLoader(EngineExecutor.class)`：校验 `EngineExecutor` 是接口且标了 `@SPI`，从全局 `PLUGIN_LOADERS` 里拿到（或创建）对应 loader。
2. `getNewPlugin("local")`：
   - 触发 `getPluginClasses()`（首次会 `loadPluginClasses`）→ 读 `META-INF/plugins/io.datavines.engine.api.engine.EngineExecutor` 这个资源文件；
   - 由于 local/spark/flink 各自的 jar 都会提供同名资源文件，`classLoader.getResources(...)` 会拿到**多个 URL**，`loadDirectory` 里的 `while (urls.hasMoreElements())` 逐个 `loadResource` 合并进同一张 `name -> Class` 表——**这就是插件"分布式注册、集中加载"的关键：谁在自己 jar 的 `META-INF/plugins/` 下放一条，就自动进表，loader 无需感知对方存在。**
   - 命中 `local` 对应的 `Class`，`newInstance()` 造一个新执行器实例返回。
3. 调用方只管 `init/execute/after`，完全不知道也不需要知道 `LocalEngineExecutor` 这个类名。

一次加一个引擎，只需要新 jar 里实现接口 + 放一条 `xxx=实现类` 的配置 + 让 jar 出现在 classpath，**核心代码零改动**。这就是 SPI 底座兑现的承诺。

---

## 五、为什么不直接用 JDK 的 `ServiceLoader`

这是面试和 code review 里一定会被问到的点，我直接摊开对比：

| 能力 | JDK `ServiceLoader` | Datavines `PluginLoader` |
|------|---------------------|--------------------------|
| 按**名字**取单个实现 | ❌ 只能全量遍历 | ✅ `getPlugin("mysql")` |
| 配置文件格式 | 只写实现类全名 | `name=impl`，可显式命名、可多别名 |
| 缓存 | 无（每次重新加载） | 三级缓存，类映射 + 实例复用 |
| 单例 vs 新建 | 无此区分 | `getOrCreatePlugin` / `getNewPlugin` 双语义 |
| 优先级 | 无 | `Prioritized` 支持排序 |
| 能力枚举 | 部分 | `getSupportedPlugins()` 当能力矩阵 |
| 加载失败诊断 | 一般 | `findException` 聚合每个类的加载异常并回显 |

一句话：**Datavines 的核心诉求是"按名字路由"**（engineType / connectorType / metricType / expectedType 都是字符串 key），而 JDK 原生 SPI 是"按类型发现"，根本对不上，所以必须自研。

---

## 六、小结

- Datavines 的世界观是一个模型：`实际值 vs 期望值 → 公式 → 阈值`；所有模块都是它的某个维度的实现。
- 14 个模块按"底座 / 能力 / 编排 / 接入"分层，能力层之间靠"接口 + SPI 名字"解耦，几乎不互相直接依赖。
- `datavines-spi` 用 6 个类实现了一个"按名字加载 + 缓存 + 单例/新建双语义"的插件框架，是 Dubbo `ExtensionLoader` 的精简实用版。
- 最该记住的一条工程判断：**插件有没有状态，决定了你该用 `getOrCreatePlugin` 还是 `getNewPlugin`**。用错它就是并发 bug。

## 下一篇预告

地基讲完，下一篇进入能力层的第一块——**Connector 体系（上）：`ConnectorFactory` 与数据源抽象**。我们会拆开 `getConnector/getDialect/getMetricScript/getConnectorParameterConverter/getConfigBuilder` 这套五件套是怎么组织一个数据源的，以及 `BaseJdbcDataSourceInfo` 如何用模板方法把"拼一个 JDBC URL"这件脏活收敛成每个库只需实现 `getAddress/getDriverClass/getSeparator` 三小段。

---

*（本篇所有代码均摘自仓库当前版本源码，路径以仓库根目录为基准。文中配图位置建议用「宝玉文章插图」技能生成，全系列不使用 Mermaid。）*
