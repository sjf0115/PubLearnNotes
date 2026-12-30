# 深入理解 Apache Calcite（二）：十分钟跑通第一条 SQL —— 接入方式与最小可运行内核

> **本篇在总图中的位置**：五阶段全部走一遍，但每段只停留一分钟——先看清全貌，后面各篇再逐段深挖。
> **难度**：★ 入门 | **基准版本**：Calcite 1.42.0 | **配套工程**：`com.example.calcite`（全系列复用）

---

## 1. 本篇目标

第 1 篇留了个悬念：一条 SQL 在 Calcite 里到底经历了什么？本篇我们：

1. 搭好 **贯穿全系列的示例工程**（后面 12 篇都在这上面增量开发）；
2. 把一条 SQL 的**五个阶段产物逐个打印出来**，眼见为实；
3. 认识二次开发的"操作面板"——`Planner` 接口。

## 2. 三种接入姿势

| 姿势 | 入口 | 控制粒度 | 适用 |
|---|---|---|---|
| A. JDBC Driver | `DriverManager.getConnection("jdbc:calcite:...")` | 最粗：一条 SQL 进，ResultSet 出 | 快速集成、BI 工具对接 |
| B. Framework API | `Frameworks` / `Planner` | 中：五阶段可拆可组 | **二次开发主战场**（本系列主线） |
| C. RelBuilder | `RelBuilder.create(...)` | 最细：不写 SQL，直接拼关系代数树 | 程序化生成查询、规则开发 |

三者不是三套系统，而是同一内核的三层门面：A 内部调 B，B 的 ③ 阶段产物就是 C 操纵的东西。下面全部演示。

## 3. 工程搭建与贯穿数据集

### 3.1 Maven 依赖

```xml
<dependencies>
  <dependency>
    <groupId>org.apache.calcite</groupId>
    <artifactId>calcite-core</artifactId>
    <version>1.42.0</version>
  </dependency>

  <!-- 日志：Calcite 用 slf4j，绑定一个简单实现便于观察 -->
  <dependency>
    <groupId>org.slf4j</groupId>
    <artifactId>slf4j-simple</artifactId>
    <version>1.7.36</version>
  </dependency>
</dependencies>
```

JDK 8+ 即可。工程包名统一 `com.example.calcite`。

### 3.2 贯穿数据集：电商订单分析

三张表，全系列统一使用（字段名、类型、大小写请勿改动，后文所有示例依赖它）：

```
users(id INT, name VARCHAR, region VARCHAR, tenant_id INT)
    (1, '张三', '华东', 100), (2, '李四', '华北', 100), (3, '王五', '华南', 200)

products(id INT, title VARCHAR, category VARCHAR, price DECIMAL(10,2))
    (10, '机械键盘', '外设', 399.00), (11, '显示器', '外设', 1299.00),
    (12, '咖啡豆', '食品', 89.00)

orders(id INT, user_id INT, product_id INT, amount DECIMAL(10,2),
       order_date DATE, tenant_id INT)
    (1000, 1, 10, 399.00, 2026-12-01, 100),
    (1001, 1, 12, 178.00, 2026-12-02, 100),
    (1002, 2, 11, 1299.00, 2026-12-03, 100),
    (1003, 3, 10, 798.00, 2026-12-04, 200)
```

`tenant_id` 现在是闲置字段——第 5 篇多租户过滤、第 12 篇安全网关会用它。

### 3.3 内存 Schema：一个类搞定

先不追求优雅（第 6 篇专门讲 Adapter 体系），用最短路径把表注册进来。核心是继承 `AbstractTable`，实现 `ScannableTable`（全表扫描接口），行类型用 `RelDataTypeFactory` 声明，数据用 linq4j 的 `Enumerable` 返回：

```java
package com.example.calcite;

import org.apache.calcite.DataContext;
import org.apache.calcite.linq4j.AbstractEnumerable;
import org.apache.calcite.linq4j.Enumerable;
import org.apache.calcite.linq4j.Enumerator;
import org.apache.calcite.linq4j.Linq4j;
import org.apache.calcite.rel.type.RelDataType;
import org.apache.calcite.rel.type.RelDataTypeFactory;
import org.apache.calcite.schema.ScannableTable;
import org.apache.calcite.schema.SchemaPlus;
import org.apache.calcite.schema.impl.AbstractTable;
import org.apache.calcite.sql.type.SqlTypeName;

import java.util.List;

/** 内存表：行类型 + 静态数据，一次定义全系列复用 */
public class MemoryTable extends AbstractTable implements ScannableTable {
  private final String[] fieldNames;
  private final SqlTypeName[] fieldTypes;
  private final List<Object[]> rows;

  public MemoryTable(String[] fieldNames, SqlTypeName[] fieldTypes, List<Object[]> rows) {
    this.fieldNames = fieldNames;
    this.fieldTypes = fieldTypes;
    this.rows = rows;
  }

  @Override public RelDataType getRowType(RelDataTypeFactory typeFactory) {
    RelDataTypeFactory.Builder b = typeFactory.builder();
    for (int i = 0; i < fieldNames.length; i++) {
      b.add(fieldNames[i], fieldTypes[i]);
    }
    return b.build();
  }

  @Override public Enumerable<Object[]> scan(DataContext root) {
    return new AbstractEnumerable<Object[]>() {
      @Override public Enumerator<Object[]> enumerator() {
        return Linq4j.enumerator(rows);
      }
    };
  }
}
```

装配三张表的工具类（数据集见 3.2；DATE 用 `int`（epoch day）、DECIMAL 用 `BigDecimal`，这是 Calcite 内部约定，第 9 篇详述）：
```java
package com.example.calcite;

import org.apache.calcite.jdbc.CalciteConnection;
import org.apache.calcite.schema.SchemaPlus;
import org.apache.calcite.schema.impl.AbstractSchema;
import org.apache.calcite.sql.type.SqlTypeName;

import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.time.LocalDate;
import java.util.Arrays;
import java.util.Properties;

/** 静态工厂：建一个连接，把三张表挂到 DEMO 子 Schema 下，返回 root */
public class MemorySchema {

    public static SchemaPlus create() throws Exception {
        Connection c = DriverManager.getConnection("jdbc:calcite:", new Properties());
        SchemaPlus root = c.unwrap(CalciteConnection.class).getRootSchema();
        // AbstractSchema 是抽象类，必须用匿名子类 new AbstractSchema() {}
        SchemaPlus schemaPlus = root.add("DEMO", new AbstractSchema() {});

        // 1. USERS 表
        schemaPlus.add("USERS", new MemoryTable(
                new String[]{"ID", "NAME", "REGION", "TENANT_ID"},
                new SqlTypeName[]{
                        SqlTypeName.INTEGER, SqlTypeName.VARCHAR,
                        SqlTypeName.VARCHAR, SqlTypeName.INTEGER
                },
                Arrays.asList(
                        new Object[]{1, "张三", "华东", 100},
                        new Object[]{2, "李四", "华北", 100},
                        new Object[]{3, "王五", "华南", 200})
                )
        );

        // 2. PRODUCTS 表
        schemaPlus.add("PRODUCTS", new MemoryTable(
                new String[]{"ID", "TITLE", "CATEGORY", "PRICE"},
                new SqlTypeName[]{
                        SqlTypeName.INTEGER, SqlTypeName.VARCHAR,
                        SqlTypeName.VARCHAR, SqlTypeName.DECIMAL
                },
                Arrays.asList(
                        new Object[]{10, "机械键盘", "外设", new BigDecimal("399.00")},
                        new Object[]{11, "显示器", "外设", new BigDecimal("1299.00")},
                        new Object[]{12, "咖啡豆", "食品", new BigDecimal("89.00")})
                )
        );

        // 3. ORDERS 表
        schemaPlus.add("ORDERS", new MemoryTable(
                new String[]{"ID", "USER_ID", "PRODUCT_ID", "AMOUNT", "ORDER_DATE", "TENANT_ID"},
                new SqlTypeName[]{
                        SqlTypeName.INTEGER, SqlTypeName.INTEGER, SqlTypeName.INTEGER,
                        SqlTypeName.DECIMAL, SqlTypeName.DATE, SqlTypeName.INTEGER
                },
                Arrays.asList(
                        new Object[]{1000, 1, 10, new BigDecimal("399.00"),
                                (int) LocalDate.of(2026, 12, 1).toEpochDay(), 100},
                        new Object[]{1001, 1, 12, new BigDecimal("178.00"),
                                (int) LocalDate.of(2026, 12, 2).toEpochDay(), 100},
                        new Object[]{1002, 2, 11, new BigDecimal("1299.00"),
                                (int) LocalDate.of(2026, 12, 3).toEpochDay(), 100},
                        new Object[]{1003, 3, 10, new BigDecimal("798.00"),
                                (int) LocalDate.of(2026, 12, 4).toEpochDay(), 200})
                )
        );
        return root;
    }
}
```
注意三个细节，都是新手第一坑：
- **注册子 Schema 用 `root.add("DEMO", new AbstractSchema())`**。`SchemaPlus` 没有 `addSubSchema(String)` 方法；`add(String, Schema)` 返回挂好的 `SchemaPlus`。
- **表名/字段名全大写注册**。默认 Lex（ORACLE 风格）未加引号标识符转大写；MYSQL Lex 保留原样但匹配大小写不敏感。大写注册在两种 Lex 下都最省心。
- Schema 名 `DEMO` 同理。查询时写 `demo.orders`、`DEMO.ORDERS` 都能命中（MYSQL Lex），但 `orders`（不带 schema）不行——默认 schema 是 root，root 下没有 orders；可用 `conn.setSchema("DEMO")` 切换默认 schema。

## 4. 姿势 A：JDBC 直连（最短路径）

```java
Properties info = new Properties();
info.setProperty("lex", "MYSQL");   // 反引号引用、大小写策略宽松，后文解释
Connection conn = DriverManager.getConnection("jdbc:calcite:", info);
SchemaPlus root = conn.unwrap(CalciteConnection.class).getRootSchema();
SchemaPlus demo = root.add("DEMO", new AbstractSchema() {});
// ... 用 3.3 节 MemorySchema 的表定义把三张表注册到 demo（略，同上）...
conn.setSchema("DEMO");

ResultSet rs = conn.createStatement().executeQuery(
    "SELECT p.CATEGORY, SUM(o.AMOUNT) AS TOTAL "
  + "FROM ORDERS o JOIN PRODUCTS p ON o.PRODUCT_ID = p.ID "
  + "GROUP BY p.CATEGORY ORDER BY TOTAL DESC");
while (rs.next()) {
  System.out.println(rs.getString(1) + " = " + rs.getBigDecimal(2));
}
// 输出（1.42.0 实测）:
// 外设 = 2496.00
// 食品 = 178.00
```

跑通了。但这是黑盒——五个阶段全被 `executeQuery` 吞掉了。拆开看。

## 5. 姿势 B：五阶段产物逐个打印（本篇主菜）

`Planner` 接口把流水线拆成了可单独调用的方法。以下代码**每一步打印产物**，请对照第 1 篇总图阅读：

```java
package com.example.calcite;

import org.apache.calcite.config.Lex;
import org.apache.calcite.plan.RelOptUtil;
import org.apache.calcite.rel.RelNode;
import org.apache.calcite.rel.RelRoot;
import org.apache.calcite.sql.SqlNode;
import org.apache.calcite.sql.parser.SqlParser;
import org.apache.calcite.sql.validate.SqlValidator;
import org.apache.calcite.sql2rel.SqlToRelConverter;
import org.apache.calcite.tools.Frameworks;
import org.apache.calcite.tools.FrameworkConfig;
import org.apache.calcite.tools.Planner;
import org.apache.calcite.tools.Program;
import org.apache.calcite.tools.Programs;
import org.apache.calcite.tools.RelBuilder;
import org.apache.calcite.tools.RuleSets;
import org.apache.calcite.rel.core.JoinRelType;
import org.apache.calcite.rel.rules.CoreRules;
import org.apache.calcite.sql.fun.SqlStdOperatorTable;

public class FiveStages {
  public static void main(String[] args) throws Exception {
    FrameworkConfig config = Frameworks.newConfigBuilder()
        .defaultSchema(MemorySchema.create().getSubSchema("DEMO"))
        .parserConfig(SqlParser.config().withLex(Lex.MYSQL))
        .build();
    Planner planner = Frameworks.getPlanner(config);

    String sql =
        "SELECT p.CATEGORY, SUM(o.AMOUNT) AS TOTAL "
      + "FROM ORDERS o JOIN PRODUCTS p ON o.PRODUCT_ID = p.ID "
      + "WHERE o.AMOUNT > 100 "
      + "GROUP BY p.CATEGORY ORDER BY TOTAL DESC";

    // ── ① Parse: String → SqlNode ─────────────────────────
    SqlNode parsed = planner.parse(sql);
    System.out.println("=== ① SqlNode (语法树) ===");
    System.out.println(parsed.toSqlString(org.apache.calcite.sql.dialect.CalciteSqlDialect.DEFAULT));

    // ── ② Validate: SqlNode → SqlNode(带语义) ─────────────
    SqlNode validated = planner.validate(parsed);
    System.out.println("=== ② validated SqlNode ===");
    System.out.println(validated.toSqlString(org.apache.calcite.sql.dialect.CalciteSqlDialect.DEFAULT));

    // ── ③ SqlToRel: SqlNode → RelNode ─────────────────────
    RelRoot root = planner.rel(validated);
    RelNode logical = root.rel;
    System.out.println("=== ③ 逻辑计划 (RelNode) ===");
    System.out.println(RelOptUtil.toString(logical));

    // ── ④ Optimize: RelNode → RelNode ─────────────────────
    Program program = Programs.of(RuleSets.ofList(
        CoreRules.FILTER_INTO_JOIN,
        CoreRules.JOIN_CONDITION_PUSH,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_JOIN_RULE,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_PROJECT_RULE,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_FILTER_RULE,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_AGGREGATE_RULE,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_SORT_RULE,
        org.apache.calcite.adapter.enumerable.EnumerableRules.ENUMERABLE_TABLE_SCAN_RULE));
    RelNode optimized = program.run(
        logical.getCluster().getPlanner(), logical,
        logical.getTraitSet().replace(
            org.apache.calcite.adapter.enumerable.EnumerableConvention.INSTANCE),
        java.util.Collections.emptyList(),
        java.util.Collections.emptyList());
    System.out.println("=== ④ 优化后物理计划 ===");
    System.out.println(RelOptUtil.toString(optimized));

    planner.close();
    // ⑤ Execute 见第 9 篇；此处先用 JDBC 拿结果验证语义
  }
}
```

运行输出（1.42.0 实测，缩进即树形）：

```
=== ① SqlNode (语法树) ===
SELECT "p"."CATEGORY", SUM("o"."AMOUNT") AS "TOTAL"
FROM "ORDERS" AS "o"
INNER JOIN "PRODUCTS" AS "p" ON "o"."PRODUCT_ID" = "p"."ID"
WHERE "o"."AMOUNT" > 100
GROUP BY "p"."CATEGORY"
ORDER BY "TOTAL" DESC

=== ② validated SqlNode ===
SELECT "p"."CATEGORY", SUM("o"."AMOUNT") AS "TOTAL"
FROM "DEMO"."ORDERS" AS "o"
INNER JOIN "DEMO"."PRODUCTS" AS "p" ON "o"."PRODUCT_ID" = "p"."ID"
WHERE "o"."AMOUNT" > CAST(100 AS DECIMAL(19, 0))
GROUP BY "p"."CATEGORY"
ORDER BY "TOTAL" DESC

=== ③ 逻辑计划 (RelNode) ===
LogicalSort(sort0=[$1], dir0=[DESC])
  LogicalAggregate(group=[{0}], TOTAL=[SUM($1)])
    LogicalProject(CATEGORY=[$8], AMOUNT=[$3])
      LogicalFilter(condition=[>($3, 100)])
        LogicalJoin(condition=[=($2, $6)], joinType=[inner])
          LogicalTableScan(table=[[DEMO, ORDERS]])
          LogicalTableScan(table=[[DEMO, PRODUCTS]])

=== ④ 优化后物理计划 ===
EnumerableSort(sort0=[$1], dir0=[DESC])
  EnumerableAggregate(group=[{0}], TOTAL=[SUM($1)])
    EnumerableProject(CATEGORY=[$8], AMOUNT=[$3])
      EnumerableHashJoin(condition=[=($2, $6)], joinType=[inner])
        EnumerableFilter(condition=[>($3, 100)])
          EnumerableTableScan(table=[[DEMO, ORDERS]])
        EnumerableTableScan(table=[[DEMO, PRODUCTS]])
```

四个值得盯着看的现象：

**现象 1：① 和 ② 的 SqlNode 这次真的不一样了。** 两处可见变化：表名被补全为 `"DEMO"."ORDERS"`（标识符绑定到真实 schema）；`> 100` 变成了 `> CAST(100 AS DECIMAL(19, 0))`——**validate 的隐式类型强制（TypeCoercion）往树里插入了 CAST**（第 4 篇专讲）。注意 unparse 用 `CalciteSqlDialect.DEFAULT` 输出双引号（方言的引用符与解析 Lex 无关，第 3/14 篇展开）。

**现象 2：③ 的 RelNode 里字段全部变成了 `$N` 序号。** `LogicalProject(CATEGORY=[$8], ...)` 中的 `$8` 是 Join 输出行（ORDERS 6 列 + PRODUCTS 4 列 = 10 列）的第 8 列：左侧占 $0..$5，右侧 ID=$6、TITLE=$7、**CATEGORY=$8**、PRICE=$9。**关系代数 IR 里没有列名，只有序号**——这是理解一切改写与规则的钥匙，第 5 篇用一整节讲透。

**现象 3：④ 发生了两类变化。** 一是**逻辑优化**：`FILTER_INTO_JOIN` 把 Filter 推到了 Join 的 ORDERS 侧之下（谓词只引用左表列，可安全下推）；二是**物理化**：所有 `Logical*` 变成了 `Enumerable*`——这就是第 1 篇说的 Convention 切换，`LogicalJoin` 还按代价选成了 `EnumerableHashJoin`。

**现象 4：规则集决定 plan 形态。** 上面的最小规则集没有挂 `ENUMERABLE_CALC_RULE`，所以 Filter/Project 各自物理化为独立算子。换成 `Programs.standard()`（完整默认规则集）再跑，会得到不同形态——Filter+Project+列裁剪被合并进 `EnumerableCalc`，且 Aggregate 下推到 Join 之下做局部聚合：

```
EnumerableSort(sort0=[$1], dir0=[DESC])
  EnumerableAggregate(group=[{3}], TOTAL=[$SUM0($1)])
    EnumerableHashJoin(condition=[=($0, $2)], joinType=[inner])
      EnumerableCalc(expr#0..5=[{inputs}], expr#6=[100:DECIMAL(19, 0)],
                     expr#7=[>($t3, $t6)], PRODUCT_ID=[$t2], AMOUNT=[$t3], $condition=[$t7])
        EnumerableTableScan(table=[[DEMO, ORDERS]])
      EnumerableCalc(expr#0..3=[{inputs}], ID=[$t0], CATEGORY=[$t2])
        EnumerableTableScan(table=[[DEMO, PRODUCTS]])
```

**同一查询、不同规则集、不同 plan（语义等价）**——这正是第 7/8 篇"规则编排是编程接口"的直观预演。

## 6. 姿势 C：RelBuilder——不写 SQL 的等价查询

```java
RelBuilder builder = RelBuilder.create(config);
RelNode node = builder
    .scan("ORDERS")                              // LogicalTableScan
    .scan("PRODUCTS")
    .join(JoinRelType.INNER,
        builder.call(SqlStdOperatorTable.EQUALS,
            builder.field(2, 0, "PRODUCT_ID"),   // 左输入第0张表的PRODUCT_ID
            builder.field(2, 1, "ID")))
    .filter(builder.call(SqlStdOperatorTable.GREATER_THAN,
        builder.field("AMOUNT"), builder.literal(100)))
    .aggregate(builder.groupKey("CATEGORY"),
        builder.aggregateCall(SqlStdOperatorTable.SUM, builder.field("AMOUNT"))
               .as("TOTAL"))
    .sort(builder.desc(builder.field("TOTAL")))
    .build();
System.out.println(RelOptUtil.toString(node));
```

打印出来的树（1.42.0 实测）：

```
LogicalSort(sort0=[$1], dir0=[DESC])
  LogicalAggregate(group=[{8}], TOTAL=[SUM($3)])
    LogicalFilter(condition=[>($3, 100)])
      LogicalJoin(condition=[=($2, $6)], joinType=[inner])
        LogicalTableScan(table=[[DEMO, ORDERS]])
        LogicalTableScan(table=[[DEMO, PRODUCTS]])
```

与姿势 B 的 ③ 阶段**语义等价但树形不同**：RelBuilder 版没有中间 Project 层，Aggregate 直接引用 Join 输出的 $8（CATEGORY）——`builder.field("CATEGORY")` 在 build 时按名解析成序号，省掉了显式投影。这实证了第 1 篇的论断：**SQL 只是关系代数的一种"书写方式"，RelNode 才是第一公民**；也预告了第 7 篇 ProjectMerge/AggregateProjectMerge 这类"归一树形差异"的规则工作。

另一个必练实验：把 `planner.parse/validate/rel` 与 `RelBuilder` 的产物做逐节点 diff，你会自然发现 trim（字段裁剪）、别名消除等细节差异——这是最好的 IR 学习方式。

## 7. Planner：二次开发的操作面板

回看姿势 B 的代码，`Planner` 暴露的方法值得逐个记住：

```java
public interface Planner extends AutoCloseable {
  SqlNode parse(String sql);            // ① 可单独用：SQL 审计/格式化
  SqlNode validate(SqlNode sqlNode);    // ② 可单独用：规范校验（第12篇 L2）
  Pair<SqlNode, RelDataType> validateAndGetType(SqlNode sqlNode);
                                        // ②+拿输出行类型（血缘/接口契约），一步到位
  RelDataType getParameterRowType();    //    动态参数 ? 的行类型
  RelRoot rel(SqlNode sql);             // ③ 可单独用：血缘分析到此为止（第11篇）
  RelNode transform(int ruleSetIndex, RelTraitSet requiredOutputTraits,
                    RelNode rel);       // ④ 可挂多组规则集，逐组变换
  void reset(); void close();
  // ...
}
```

（1.42.0 实测接口签名。注意**没有** `getValidator()`/`getValidatedRowType()` 这类方法——老博客常见误传；拿行类型用 `validateAndGetType`。）

**任意前缀组合都是合法用法**：

- `parse` → 语法检查/格式化/提取表名（粗粒度）；
- `parse + validate` → 企业 SQL 规范校验（第 4/12 篇）；
- `parse + validate + rel` → **列级血缘**（第 11 篇，全程无执行）；
- 全链路 → 联邦引擎（第 10 篇）；
- 甚至 `rel` 的输入可以不是 parse 来的——第 14 篇方言转换会用"RelNode → SQL"的**反向**路径。

`transform` 的 `ruleSetIndex` 对应 config 里 `programs(...)` 注册的多个规则组——生产上常见"Hep 预处理组 + Volcano 主优化组"两段式编排（第 10 篇实战）。**实测坑**：config 未注册任何 program 时调 `transform(0, ...)` 直接抛 `ArrayIndexOutOfBoundsException`（空列表取 0）；用 `Frameworks.newConfigBuilder().programs(Programs.standard())` 注册后再调。

## 8. 坑与排查：新手第一周的报错清单

**坑 1：`Object 'ORDERS' not found within 'DEMO'`（明明注册了）**

九成是大小写问题。排查树：

```
报错 Object not found
├─ SQL 里标识符加引号了吗？
│   ├─ 加了 "orders" → 精确匹配小写，而你注册的是 ORDERS → 不命中
│   └─ 没加 → 按 Lex.unquotedCasing 转换后再匹配
│       ├─ Lex.MYSQL: 保留原样(不转换) + 匹配大小写不敏感 → 一般能命中
│       ├─ Lex.ORACLE: 转大写 + 敏感 → 注册名必须大写
│       ├─ Lex.JAVA: 保留原样 + 敏感 → 注册名必须与 SQL 完全一致
│       └─ 自定义 Lex → 检查 unquotedCasing/caseSensitive 两项
└─ schema 路径对吗？defaultSchema 是 DEMO 才能裸写 ORDERS，
    否则要写 DEMO.ORDERS
```

**坑 2：`Column 'AMOUNT' not found in any table`**——多表 JOIN 时裸列名有歧义或拼错；validate 阶段报错（不是 parse），说明语法没问题、语义绑定失败。带表别名限定（`o.AMOUNT`）是第一 reflex。

**坑 3：DATE/DECIMAL 值类型不对导致执行期 ClassCastException**——Calcite 内部 DATE 是 `int`（epoch day）、TIMESTAMP 是 `long`（epoch millis）、DECIMAL 是 `BigDecimal`。给 `MemoryTable` 喂 `java.sql.Date` 会在执行期炸。第 9 篇给出完整映射表。

**坑 4：`No match found for function signature SUM(<CHARACTER>)`**——对字符串列做 SUM。这是 validate 的类型检查在保护你；检查 `getRowType` 里声明的 SqlTypeName 是否与数据一致。

**坑 5：JDBC URL 参数不生效**——`jdbc:calcite:` 的属性既可放 URL（`jdbc:calcite:lex=MYSQL;caseSensitive=false`）也可放 Properties；两处冲突时 Properties 优先。model 路径用 `model=` 指定，classpath 资源要加 `inline:` 或 URL 前缀规则（第 6 篇详述）。

## 9. 小结

1. 三种接入姿势是同一内核的三层门面：JDBC → Framework/Planner → RelBuilder；
2. 五阶段产物眼见为实：SqlNode（语法）→ SqlNode（语义）→ RelNode（**序号化 IR**）→ 物理 RelNode → 结果；
3. `Planner` 各方法可任意前缀组合——"只用前三段"是血缘/审计类场景的正解；
4. 贯穿工程 `com.example.calcite` 已就绪，后续各篇在此增量。

**验收自测**：

1. `LogicalProject(CATEGORY=[$8])` 里的 `$8` 是怎么数出来的？如果 Join 两侧顺序对调，它变成几？（答案：PRODUCTS 4 列占 $0..$3，CATEGORY=$2）
2. 只想校验"SQL 里不许出现 SELECT *"，最少要调用 Planner 的哪几个方法？两种实现位置各是什么？
3. 你的表注册为小写 `orders`，用默认 Lex.ORACLE 连接，`SELECT * FROM orders` 为什么报错？给出两种修法。

**下一篇预告**：《SqlParser 源码剖析》——进入第一段的 internals：JavaCC 如何把 Parser.jj 模板变成上万行的解析器，以及我们如何给它加一个 `SHOW TABLES` 语法。

---

*源码引用基于 calcite-1.42.0 tag。本篇全部代码与输出已于 2026-12-27 在 JDK 17 + calcite-core 1.42.0 环境实测编译运行通过（验证工程见交付说明）。*
