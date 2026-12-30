# 深入理解 Apache Calcite（九）：执行引擎与 Avatica —— 从 Plan 到 ResultSet

> **本篇在总图中的位置**：⑤ Execute 段深挖 + 对外服务化。物理 RelNode → Java 代码 → 结果流；以及 JDBC 门面。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **实战**：打印生成代码 + Avatica JDBC 服务化

---

## 1. Convention=ENUMERABLE 的含义

第 8 篇物理化把逻辑树变成 `Enumerable*` 算子树。Enumerable 是什么？来自 **calcite-linq4j**（Calcite 的 LINQ 风格集合库）：

```java
public interface Enumerable<T> extends Iterable<T> {
  Enumerator<T> enumerator();          // 可多次枚举（区别于一次性 Iterator）
  // 以及一堆 LINQ 风格组合子: select/where/join/groupBy/orderBy...
}
public interface Enumerator<T> {
  T current(); boolean moveNext(); void reset(); void close();
}
```

每个 Enumerable 算子 = 一个"行的流水线变换"：TableScan 产出行流，Filter 筛行，Project 变行，Join 合并两个流，Aggregate 消费流产出分组结果。**执行 = 把这棵算子树翻译成嵌套的 Enumerable 调用链，再编译成 Java 跑**。这就是"迭代器代数"：关系代数的每个算子都有迭代器语义的实现。

与 Java Iterator/Stream 的关系：Enumerator 是"可重置的 Iterator"（join 内侧需要反复枚举）；Enumerable 比 Stream 多了"表达式树表示"（Queryable 路线）与"可被代码生成整体编译"的能力。

## 2. 两条执行路线与 Janino

`EnumerableInterpretable.toBindable` 是入口：

```
物理 RelNode 树
  └─ EnumerableRelImplementor.visitRoot
       ├─ 每个算子 implement() → 生成 Java 代码片段（BlockStatement）
       ├─ 组装成完整类: public class Baz implements Bindable { public Enumerator bind(DataContext) {...} }
       └─ Janino 运行时编译 → Class → 实例化 → bind(dataContext) → Enumerator → ResultSet
```

**Janino** 是轻量级 Java 编译器（编译内存中的源码字符串为字节码），Calcite 用它把生成的查询代码即时编译——**每条不同的 SQL 生成一个专属类**，热点查询的循环/表达式是原生 Java 字节码性能，而非解释开销。编译结果有缓存（`EnumerableInterpretable` 内部 cache，key 含 plan digest 与类型信息），同构查询复用。

**打印生成代码**（本篇第一个实验，强烈建议跑）：

```java
// 方式1: 连接属性
Properties info = new Properties();
info.setProperty("fun", "standard");
// 通过 CalcitePrepare 的 debug 输出或日志 org.apache.calcite.adapter.enumerable DEBUG
// 方式2: 直接调 implementor（二次开发常用）
EnumerableRelImplementor implementor = new EnumerableRelImplementor(rexBuilder, params);
ClassDeclaration expr = implementor.visitRoot(enumerableRel);
String code = JavaUtils.toString(expr.toJava());   // linq4j 表达式树 → Java 源码
System.out.println(code);
```

对第 2 篇那条 JOIN+聚合查询，生成代码形如（节选，真实输出更长）：

```java
public org.apache.calcite.linq4j.Enumerator bind(org.apache.calcite.DataContext root) {
  final org.apache.calcite.linq4j.Enumerable _inputEnumerable =
      ((org.apache.calcite.schema.ScannableTable) root.getRootSchema()
          .getSubSchema("DEMO").getTable("ORDERS").unwrap(...)).scan(root);
  final org.apache.calcite.linq4j.Enumerable _inputEnumerable0 = ...PRODUCTS...;
  // hash join: build 侧物化成 Map，probe 侧流式探测
  final java.util.Map _map = new java.util.HashMap();
  ... // 建表循环
  return new org.apache.calcite.linq4j.AbstractEnumerable() {
    public Enumerator enumerator() {
      return new Enumerator() {
        public Object current() {
          // Project 表达式: 直接 Java 算术/比较，RexNode 已编译成表达式
          return new Object[]{ category, amount };
        }
        public boolean moveNext() { ...probe 循环 + 过滤条件 amount > 100... }
      };
    }
  };
}
```

**"plan 即程序"**：读这段代码，你能逐行对应回物理算子——HashJoin 的 build/probe 两个循环、Filter 的 if、Project 的数组构造。第 5 篇的 RexNode 在这里变成了裸 Java 表达式。

## 3. EnumerableRelImplementor 与 RexToLixTranslator

走读两层翻译：

**算子层**：每个 `EnumerableRel.implement(implementor, pref, results)` 返回代码块。看 `EnumerableHashJoin#implement`：生成"build 侧枚举→HashMap 填充→probe 侧枚举→查表→输出拼接行"的语句序列；`EnumerableAggregate#implement`：生成"按 group key 累积 accumulator（SUM 是 BigDecimal 累加、COUNT 是 long++）→枚举完输出分组结果"。**聚合的 accumulator 模式**解释了为什么 Aggregate 是物化点（必须消费完输入才能产出）。

**表达式层**：`RexToLixTranslator` 把 RexNode 翻译成 linq4j 表达式树（再转 Java）：

```
RexCall(>, RexInputRef($3), RexLiteral(100))
  → 表达式:  greaterThan( inputRow[3], constant(100) )
  → Java:    ((java.math.BigDecimal) row[3]).compareTo(new BigDecimal("100")) > 0
```

类型决定翻译形态：INTEGER 用 `int` 比较、DECIMAL 用 compareTo、VARCHAR 用 String.compareTo、NULL 语义生成三值逻辑分支（AND/OR 的 NULL 传播！）。**`EnumerableCalc` 算子 = 一堆 RexNode 的打包编译**——第 2 篇 plan 里 Filter+Project 合并成 Calc，就是这层翻译的产物：一个算子内联完成过滤+投影+表达式计算，少一层迭代开销。

## 4. 关键算子与内存边界

| 算子 | 实现要点 | 物化点？ | 复杂度 |
|---|---|---|---|
| EnumerableTableScan | 调 Table.scan 拿 Enumerator | 否（流式） | O(n) |
| EnumerableCalc/Filter/Project | 逐行表达式计算 | 否 | O(n) |
| **EnumerableHashJoin** | build 侧全量进 HashMap，probe 流式 | **build 侧物化** | O(L+R)，内存 O(build 侧) |
| EnumerableNestedLoopJoin | 内侧反复枚举（Enumerator.reset） | 否（但内侧重复拉数！） | O(L×R) |
| **EnumerableAggregate** | accumulator map 按 group key 累积 | **全量物化**（分组状态） | O(n)，内存 O(分组数) |
| **EnumerableSort** | 全量收集→排序→输出 | **全量物化** | O(n log n)，内存 O(n) |
| EnumerableUnion/MergeUnion | 流式拼接/归并 | 否/半 | O(n) |

**三个物化点：HashJoin build 侧、Aggregate 分组状态、Sort 全量**。这就是第 10 篇容量模型的基础：**查询的内存峰值 ≈ 最大物化点的行数×行宽**。推论：

- 大表 JOIN 大表：build 侧选小表（CBO 的职责，统计缺失会选错——第 8 篇事故链）；
- 高基数 GROUP BY（如按 user_id 聚合亿级行）：分组状态≈全量物化，单机引擎危险区；
- ORDER BY 无 LIMIT：全量排序物化；有 LIMIT 时 TopN 优化（`EnumerableSort` 带 fetch 用堆）可大幅降内存——**LIMIT 不只是少返回行，还改变算子实现**。

NestedLoopJoin 的内侧重复枚举对 REST Adapter 是灾难（第 6 篇坑 5：每枚举一次=一轮 HTTP）——CBO 应选 HashJoin，选不选取决于统计与代价。

## 5. 运行时上下文：Bindable / DataContext

生成类实现 `Bindable`：`Enumerator bind(DataContext root)`。DataContext 是运行时注入点：

```java
public interface DataContext {
  SchemaPlus getRootSchema();
  RelDataTypeFactory getTypeFactory();
  QueryProvider getQueryProvider();
  Object get(String name);    // 变量槽: "utcTimestamp"/"timeZone"/"currentTimestamp"/自定义
  // 动态参数: 生成代码里以 root.get("?0") 取值
}
```

**动态参数闭环**（第 5 篇 6.4 的兑现）：`RexDynamicParam(?0)` 翻译为 `root.get("?0")`；JDBC PreparedStatement.setObject(1, tenantId) 经 Avatica → Bindable 参数数组 → DataContext。**plan 编译一次，参数每次注入**——租户过滤/日期范围等高频变量走参数而非字面量，既防注入又复用编译缓存。

时区：`DataContext.Variable.TIME_ZONE` 影响 TIMESTAMP 字面量与 CURRENT_TIMESTAMP 翻译；联邦跨源时区不一致是隐蔽 bug 源（第 6 篇坑 2 的执行侧根源）。

取消与超时：`DataContext.Variable.CANCEL_FLAG`（AtomicBoolean）——生成代码在循环里周期性检查，置 true 则抛异常终止。**第 10 篇超时取消就靠它**：网关线程超时后 set flag，执行循环自行退出。

`RelRunners.run(relNode)`（`org.apache.calcite.tools.RelRunners`，1.42.0 实测 API）：绕过 SQL 文本直接执行 RelNode 的旁路，返回 `PreparedStatement`。调试规则产物、程序化查询管道（第 10/13 篇）常用。**实测注意**：传入**逻辑 plan**（内部走完整 prepare 流水线）最稳；传入已在别的 planner 里优化过的物理 plan 可能因表引用/Convention 状态不匹配报 `CannotPlanException`——跨 planner 复用节点要当心（第 4 篇坑 4 同源）。

## 6. Avatica 架构：JDBC 门面与远程服务

Avatica 是独立子项目（org.apache.calcite.avatica），职责：**把"Meta 接口"包装成标准 JDBC**。

```
本地模式:  JDBC Client ─ Avatica Driver ─ LocalService ─ Meta(=CalcitePrepareImpl) ─ 五阶段+执行
远程模式:  JDBC Client ─ Avatica Driver ─ HTTP(protobuf/JSON) ─ Avatica Server ─ LocalService ─ Meta ─ ...
```

核心抽象：

- `Meta`：数据库元操作接口（createStatement/prepare/execute/fetch/getTables...）。Calcite 的实现是 `CalciteMetaImpl`（内部走 Planner 流水线）；
- `ConnectionHandle`/`StatementHandle`/`Signature`/`Frame`：句柄与结果帧——**远程模式下客户端与服务端只传句柄+数据帧**，状态在服务端；
- wire protocol：protobuf（高效）或 JSON（调试友好），`AvaticaConnection` 序列化调用。

**这意味着：你实现自己的 Meta（或提供自己的 Schema/Planner 配置），就得到一个自定义数据库的 JDBC 驱动**——本地嵌入或远程服务，同一套代码。第 10 篇联邦引擎的服务化就是"Avatica Server + 我们的联邦 Schema"。

## 7. 实战：JDBC 服务化

### 7.1 启动 Avatica Server 暴露联邦 Schema

```java
package com.example.calcite.server;

import org.apache.calcite.avatica.server.HttpServer;
import org.apache.calcite.avatica.remote.Driver.Serialization;
import org.apache.calcite.avatica.remote.LocalService;
import org.apache.calcite.jdbc.CalciteConnection;
import org.apache.calcite.jdbc.CalciteMetaImpl;
import java.sql.Connection;
import java.sql.DriverManager;
import java.util.Properties;

public class FederatedJdbcServer {
  public static void main(String[] args) throws Exception {
    // 1) 建一个本地 Calcite 连接，装配联邦 schema（第6篇 SchemaAssembly）
    Properties info = new Properties();
    info.setProperty("lex", "MYSQL");
    Connection conn = DriverManager.getConnection("jdbc:calcite:", info);
    CalciteConnection cc = conn.unwrap(CalciteConnection.class);
    SchemaAssembly.assembleInto(cc.getRootSchema());   // DEMO+API+MYSQL

    // 2) CalciteMetaImpl 包装该连接 → LocalService → HttpServer
    //    （CalciteMetaImpl 构造器接收 CalciteConnectionImpl，unwrap 即可）
    CalciteMetaImpl meta = new CalciteMetaImpl(
        conn.unwrap(org.apache.calcite.jdbc.CalciteConnectionImpl.class));
    HttpServer server = new HttpServer.Builder()
        .withPort(8765)
        .withHandler(new LocalService(meta), Serialization.PROTOBUF)
        .build();
    server.start();
    System.out.println("JDBC URL: jdbc:avatica:remote:url=http://localhost:8765;serialization=PROTOBUF");
    server.join();
  }
}
```

（Builder/LocalService/CalciteMetaImpl 签名已按 avatica 1.28.0 + calcite 1.42.0 实测核对；`SchemaAssembly.assembleInto` 为第 6 篇装配逻辑的封装。服务端持有连接与 schema，客户端只传 SQL——**远程模式下 model.json 在客户端无效**，第 9 节坑 4。）

### 7.2 外部客户端连通

```bash
# sqlline（Calcite 自带 CLI）
sqlline -u "jdbc:avatica:remote:url=http://localhost:8765;serialization=PROTOBUF" \
        -n "" -p "" -e "SELECT u.REGION, SUM(o.AMOUNT) FROM DEMO.USERS u JOIN API.ORDERS o ON o.USER_ID=u.ID GROUP BY u.REGION"
```

DBeaver：新建 Avatica 驱动（驱动类 `org.apache.calcite.avatica.remote.Driver`），URL 同上，即可浏览 schema/执行查询。**你的联邦引擎此刻已是一个"数据库产品"的门面**。

### 7.3 RelRunner 旁路演示

```java
// 第5篇 Shuttle 产物（逻辑 plan），直接执行——1.42.0 实测通过
RelNode secured = logical.accept(new TenantFilterShuttle(100));
PreparedStatement ps = org.apache.calcite.tools.RelRunners.run(secured);
ResultSet rs = ps.executeQuery();   // 无需 SQL 文本；实测输出: 外设=1698.00, 食品=178.00
```

**这是"IR 即接口"的终极体现**：安全网关（第 12 篇）可以完全绕开 SQL 层，在 IR 上改写后直接执行。实测验证：tenant=100 注入后，tenant=200 的订单（798.00）被正确排除，外设合计从 2496 降为 1698——**改写真实生效，不是只改了 plan 文本**。

## 8. 性能与边界

- **编译缓存**：同构 plan 复用生成类；参数字面量化会破坏复用（第 5 篇动态参数的另一收益）；
- **流式 vs 物化**：无 Sort/Agg/HashJoin 的查询全程流式，内存 O(1) 行缓冲——大结果集扫描导出可行；含物化点则受第 4 节内存模型约束；
- **单进程量级**：经验上汇合点百万行级、秒到分钟级延迟是舒适区（第 10 篇压测给量化数据）；亿级 join/高基数聚合应路由到分布式引擎；
- **何时交给 Flink/Spark**：Calcite 优化到逻辑/物理计划后，把 plan 翻译给分布式引擎执行（Flink 姿势，第 14 篇）——Calcite 当"前端+优化器"，执行完全委托。

## 9. 坑与排查

1. **Janino 编译报错**：生成代码报错栈含 `org.codehaus.janino`——打开生成代码打印（第 2 节）定位到具体表达式；常见诱因：自定义 RexNode 翻译不支持（如某 UDF 没走 ScalarFunction 反射约定）、类型映射缺口。
2. **64KB 方法体超限**：超长 IN 列表/超多列 Project 生成的单方法字节码超 JVM 64KB 上限 → `Method code too large`。对策：拆分表达式（Calcite 内部有分割逻辑，自定义算子 implement 时要自行分块）、IN 列表改临时表 join。
3. **参数类型不匹配**：setObject 传 java.util.Date 而内部要 long epoch millis——Avatica 有转换层但自定义 DataContext 变量要自己保证类型（第 4 篇映射表）。
4. **远程序列化**：自定义类型/UDF 返回非标准类型 → Frame 序列化失败；远程模式下 Schema 装配在服务端，客户端 model.json 无效——**配置归属要分清**。
5. **Enumerator 忘记 close**：REST/JDBC 源的Enumerator 持有连接/HTTP 资源，生成代码正常路径会 close，但异常路径（取消/超时）要确保 finally 关闭——自定义 Adapter 的 scan 实现要幂等可重入且资源安全。

## 10. 小结

1. ENUMERABLE=linq4j 迭代器代数；执行=算子树→Java 代码→Janino 编译→bind(DataContext)；**plan 即程序**，打印生成代码是最好的学习法；
2. 两层翻译：算子 implement（结构）+ RexToLixTranslator（表达式，含 NULL 三值逻辑）；Calc=表达式打包内联；
3. 三个物化点（HashJoin build/Aggregate 状态/Sort 全量）决定内存峰值；LIMIT 改变 Sort 实现（TopN）；
4. DataContext 注入参数/时区/取消标志——第 5 篇租户参数与第 10 篇超时在此闭环；RelRunners.run 直接执行 IR；
5. Avatica=Meta→JDBC 门面，本地/远程同构；服务化=Server+你的 Schema；性能边界：百万行级汇合舒适区，之上路由分布式。

**验收自测**：

1. 为什么 Aggregate 必须物化而 Filter 可以流式？从算子语义（输出何时可确定）论证。
2. 租户 ID 用字面量烧进 plan vs 用 ?0 动态参数，对编译缓存与安全各有什么影响？
3. 远程 Avatica 模式下，客户端传 model.json 有用吗？Schema 装配应该发生在哪一端？

**下一篇预告**：Part III 开张——《场景一·联邦查询引擎》：把前九篇全部机制合拢成 mini-federation，从需求边界到压测上线的完整工程闭环。

---

*源码引用基于 calcite-1.42.0：`adapter/enumerable/EnumerableInterpretable.java`、`EnumerableRelImplementor.java`、`RexToLixTranslator.java`、`EnumerableHashJoin.java`、`EnumerableAggregate.java`、`EnumerableSort.java`、`linq4j/Enumerable.java`、`DataContext.java`、`tools/RelRunners.java`；avatica 1.28.0：`Meta.java`、`LocalService.java`、`server/HttpServer.java`、`remote/Driver.java`。RelRunners 旁路执行（含租户过滤数据级验证）与 Avatica API 签名已实测核对；HttpServer 端到端启动需 avatica-server 依赖，本篇未实跑服务进程。*
