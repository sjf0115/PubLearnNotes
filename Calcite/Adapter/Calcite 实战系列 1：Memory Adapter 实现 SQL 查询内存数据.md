# Calcite 实战 内存表 Memory Adapter 实现 SQL 查询

> **本篇定位**：这是「Calcite 实战入门」系列的第一篇。整个系列按难度递进——**内存表 → CSV 表 → Redis 表**，用同一套电商数据集，一步步把「任意数据源变成可查询的 SQL 表」这件事讲透。
> **难度**：★ 入门 | **基准版本**：Calcite 1.42.0 | **运行环境**：JDK 17 | **配套工程**：`com.calcite.example.adapter.memory`

---

## 1. 为什么从内存表开始

很多人第一次接触 Calcite，都会被官方那个 `calcite-example-csv` 示例劝退：又是 `model.json`、又是 `SchemaFactory`、又是 `Enumerator`，一堆概念糊在一起，根本分不清哪个是 Calcite 的核心、哪个只是 CSV 这个特定数据源的适配细节。

内存表的价值就在于 **把噪音全部去掉**。数据不放文件、不放数据库，直接放在 JVM 内存里的一个 `List<Object[]>`。这样一来：
- 不需要配置文件（`model.json`），因为数据源就在代码里；
- 不需要 `SchemaFactory`，因为 Schema 直接 `new` 出来挂上去；
- 不需要自己写 `Enumerator` 去解析文件流，因为数据已经是现成的对象数组。

剩下的，就是 Calcite 接入任何数据源都绕不开的 **两个真正的核心问题**：
- **这张表长什么样？**（列名、列类型）—— 由 `getRowType` 回答；
- **怎么把数据一行行吐出来？**（全表扫描）—— 由 `scan` 回答。

把这两个问题在内存表上想明白，后面 CSV、Redis 无非是「换一种方式读数据」而已。所以内存表是整个系列的地基。

## 2. 先理解 Calcite 的三层数据模型

在写代码之前，必须先建立 Calcite 的世界观。Calcite 把「一个可查询的数据源」抽象成三层结构，这套结构对标我们熟悉的关系型数据库：
```mermaid
graph TB
    Root["Root Schema 根命名空间"] --> Demo["DEMO Schema 相当于 Database"]
    Demo --> Users["USERS Table 相当于表"]
    Demo --> Products["PRODUCTS Table"]
    Demo --> Orders["ORDERS Table"]
    Users --> RowType["getRowType 列名与列类型"]
    Users --> Scan["scan 全表扫描吐数据"]
```

三层的职责：
- **Schema**：Table 和 Function 的命名空间，可以理解成传统数据库里的 **Database**。Schema 可以嵌套，顶层是 root，我们自定义的 `DEMO` 是 root 的 subSchema。
- **Table**：就是数据库里的 **表**。它要描述自己有哪些列、每列什么类型（元数据），还要能提供数据本身。
- **Adapter**：把某个具体数据源（内存、CSV、Redis、MySQL……）适配成 Calcite 的 Schema + Table 的那套代码，统称 Adapter。内存表就是最简单的一个 Adapter。

Calcite 为这三层都提供了「半成品」基类，我们只需继承并填空：

| 层次 | 接口 | Calcite 提供的基类 | 我们要实现的核心方法 |
|---|---|---|---|
| Schema | `Schema` | `AbstractSchema` | `getTableMap()` |
| Table | `Table` | `AbstractTable` | `getRowType()` |
| 可扫描表 | `ScannableTable` | 无（接口） | `scan()` |

## 3. 环境准备

### 3.1 Maven 依赖

内存表只依赖 Calcite 核心包，不需要任何第三方数据源库：
```xml
<dependency>
    <groupId>org.apache.calcite</groupId>
    <artifactId>calcite-core</artifactId>
    <version>1.42.0</version>
</dependency>
```

> Calcite 1.42.0 要求 JDK 8+。本篇示例用到了 Java 17 的文本块（`"""`）书写多行 SQL，因此实测环境为 JDK 17。若你用 JDK 8，把 SQL 改成普通字符串拼接即可。

### 3.2 贯穿全系列的电商数据集

下面这三张表，从内存表到 CSV、Redis 会一直复用，字段名、类型、数据都保持一致，方便你横向对比不同 Adapter 的实现差异：
```
USERS(ID INT, NAME VARCHAR, REGION VARCHAR, TENANT_ID INT)
    (1, '张三', '华东', 100)
    (2, '李四', '华北', 100)
    (3, '王五', '华南', 200)

PRODUCTS(ID INT, TITLE VARCHAR, CATEGORY VARCHAR, PRICE DECIMAL)
    (10, '机械键盘', '外设', 399.00)
    (11, '显示器',   '外设', 1299.00)
    (12, '咖啡豆',   '食品', 89.00)

ORDERS(ID INT, USER_ID INT, PRODUCT_ID INT, AMOUNT DECIMAL, ORDER_DATE DATE, TENANT_ID INT)
    (1000, 1, 10, 399.00,  2026-12-01, 100)
    (1001, 1, 12, 178.00,  2026-12-02, 100)
    (1002, 2, 11, 1299.00, 2026-12-03, 100)
    (1003, 3, 10, 798.00,  2026-12-04, 200)
```

## 4. 核心实现

整个内存表 Adapter 只有两个类：`MemoryTable`（一张表怎么定义、怎么扫）和 `MemorySchema`（一个真正的 `AbstractSchema`，声明这三张表）。我们从最核心的 `MemoryTable` 开始。

### 4.1 MemoryTable：一张内存表

> 表

`MemoryTable` 继承 `AbstractTable`、实现 `ScannableTable`。前者帮我们搞定表元数据的默认实现，后者声明「这张表支持全表扫描」：
```java
public class MemoryTable extends AbstractTable implements ScannableTable {
    private final String[] fieldNames;      // 列名
    private final SqlTypeName[] fieldTypes; // 列类型
    private final List<Object[]> rows;      // 数据：每个 Object[] 是一行

    public MemoryTable(String[] fieldNames, SqlTypeName[] fieldTypes, List<Object[]> rows) {
        this.fieldNames = fieldNames;
        this.fieldTypes = fieldTypes;
        this.rows = rows;
    }

    @Override
    public RelDataType getRowType(RelDataTypeFactory typeFactory) {
        RelDataTypeFactory.Builder b = typeFactory.builder();
        for (int i = 0; i < fieldNames.length; i++) {
            b.add(fieldNames[i], fieldTypes[i]);
        }
        return b.build();
    }

    @Override
    public Enumerable<Object[]> scan(DataContext root) {
        return new AbstractEnumerable<Object[]>() {
            @Override public Enumerator<Object[]> enumerator() {
                return Linq4j.enumerator(rows);
            }
        };
    }
}
```

代码很短，但每一行都对应一个关键概念，我们逐段拆开。

#### 4.1.1 三个成员变量：表的全部内容

内存表的「数据源」就是这三个字段：
- `fieldNames`：列名数组，例如 `{"ID", "NAME", "REGION", "TENANT_ID"}`；
- `fieldTypes`：与列名一一对应的 SQL 类型数组，用 Calcite 的 `SqlTypeName` 枚举表示；
- `rows`：真正的数据，`List<Object[]>`，每个 `Object[]` 就是一行记录，数组长度必须等于列数。

这就是内存表和 CSV/Redis 表最本质的区别：**数据已经是结构化的 Java 对象了**，不用做任何解析。CSV 表要把文本行按类型解析成对象，Redis 表要把字节流反序列化成对象，而内存表直接用现成的 `Object[]`。

#### 4.1.2 getRowType：告诉 Calcite「这张表长什么样」

`getRowType` 是 Calcite 在 **校验（validate）阶段** 调用的。当 SQL 里出现 `SELECT o.AMOUNT FROM ORDERS o`，Calcite 必须先知道 `ORDERS` 有哪些列、`AMOUNT` 是什么类型，才能判断这条 SQL 语义是否合法、`SUM(AMOUNT)` 能不能做。

实现上用 `RelDataTypeFactory.Builder` 逐列 `add(列名, 类型)`，最后 `build()` 出一个 `RelDataType`（关系代数里的行类型）：
```java
RelDataTypeFactory.Builder b = typeFactory.builder();
for (int i = 0; i < fieldNames.length; i++) {
    b.add(fieldNames[i], fieldTypes[i]);
}
return b.build();
```

这里有个值得深挖的点：**为什么参数是 `SqlTypeName` 而不是完整的 `RelDataType`？** `Builder.add(String, SqlTypeName)` 是一个便捷重载，内部会用 `typeFactory` 把 `SqlTypeName` 包装成带默认精度、默认可空性的 `RelDataType`。如果需要精确控制（比如 `DECIMAL(10,2)`、`VARCHAR(20)`、`NOT NULL`），则要改用 `add(String, RelDataType)`，自己先 `typeFactory.createSqlType(...)` 构造完整类型。内存表为了简洁用了前者，够用了。

> 对比一下：`AbstractTable` 已经默认实现了 `getStatistic()`（返回未知统计信息）和 `getJdbcTableType()`（返回 TABLE）。所以继承 `AbstractTable` 后，我们 **只需要实现 `getRowType` 一个方法** 就能满足 `Table` 接口的全部要求。这也是官方推荐继承 `AbstractTable` 而非直接实现 `Table` 的原因。

#### 4.1.3 scan：告诉 Calcite「怎么把数据吐出来」

`scan` 是 `ScannableTable` 接口的唯一方法，也是 **执行阶段** 真正读数据的入口。它返回一个 `Enumerable<Object[]>`——这是 Calcite 内置的 linq4j 库提供的「可枚举」抽象，类似 Java 的 `Iterable`，但为查询执行做了优化。
```java
return new AbstractEnumerable<Object[]>() {
    @Override public Enumerator<Object[]> enumerator() {
        return Linq4j.enumerator(rows);
    }
};
```

拆解这三层：
- **`Enumerable<Object[]>`**：一次全表扫描的「数据源句柄」。它本身不含数据，而是能反复产出 `Enumerator`。
- **`enumerator()`**：每次查询执行时调用，返回一个游标 `Enumerator`。
- **`Linq4j.enumerator(rows)`**：linq4j 提供的工具方法，把一个 `List` 直接包装成 `Enumerator`。因为内存表的数据本来就是 `List<Object[]>`，所以这一行就够了——**完全不用自己写游标逻辑**。

`Enumerator` 是 linq4j 风格的迭代器，和 Java 的 `Iterator` 有个关键区别：
```java
public interface Enumerator<T> extends AutoCloseable {
    T current();        // 返回游标当前所指记录，不移动游标
    boolean moveNext(); // 游标移到下一条，成功返回 true
    void reset();       // 游标复位
    void close();       // 释放资源
}
```

`Iterator.next()` 是「移动 + 取值」二合一，而 `Enumerator` 把「移动」（`moveNext`）和「取值」（`current`）拆开了。`Linq4j.enumerator(rows)` 已经帮我们实现好了这套游标逻辑，所以内存表坐享其成。到了 CSV 篇，你会看到我们要 **自己实现 `Enumerator`**，在 `moveNext` 里读一行文件、解析一行数据——那才是真正体会这套迭代器设计的时刻。

#### 4.1.4 关键：Calcite 内部的数据类型表示约定

`rows` 里放的 `Object[]`，每个元素的 Java 类型 **必须严格匹配** `getRowType` 声明的 `SqlTypeName`，否则执行期会抛 `ClassCastException`。Calcite 内部有一套自己的类型表示约定，几个容易踩的点：

| SqlTypeName | 期望的 Java 类型 | 说明 |
|---|---|---|
| `INTEGER` | `Integer` | |
| `BIGINT` | `Long` | |
| `VARCHAR` / `CHAR` | `String` | |
| `DECIMAL` | `BigDecimal` | 不是 `Double`！ |
| `DATE` | `Integer`（epoch day） | 从 1970-01-01 起的 **天数**，不是 `java.sql.Date` |
| `TIMESTAMP` | `Long`（epoch millis） | 从 1970-01-01 起的 **毫秒数** |
| `BOOLEAN` | `Boolean` | |

这解释了数据集里两处看起来「奇怪」的写法：
- `PRICE`、`AMOUNT` 声明为 `DECIMAL`，数据用 `new BigDecimal("399.00")` 而不是 `399.0`；
- `ORDER_DATE` 声明为 `DATE`，数据用 `(int) LocalDate.of(2026, 12, 1).toEpochDay()` 转成天数整数。

如果给 `DATE` 列喂一个 `java.sql.Date` 对象，编译能过、校验能过，但执行到 `scan` 时会炸。这是内存表最隐蔽的坑，务必记住。

### 4.2 MemorySchema：一个真正的 AbstractSchema

有了 `MemoryTable`，接下来把 USERS、PRODUCTS、ORDERS 三张表组织成一个 Schema。这里采用与 CSV、Redis 篇完全一致的标准姿势：**继承 `AbstractSchema`、重写 `getTableMap()`，由它返回「表名 → 表」的映射**。这样 `MemorySchema` 本身就是一个货真价实的 Schema 实例，挂到 root 下即可被 SQL 识别：
```java
public class MemorySchema extends AbstractSchema {

    @Override
    protected Map<String, Table> getTableMap() {
        // 1. USERS 表
        MemoryTable usersTable = new MemoryTable(
                new String[]{"ID", "NAME", "REGION", "TENANT_ID"},
                new SqlTypeName[]{
                        SqlTypeName.INTEGER, SqlTypeName.VARCHAR,
                        SqlTypeName.VARCHAR, SqlTypeName.INTEGER
                },
                Arrays.asList(
                        new Object[]{1, "张三", "华东", 100},
                        new Object[]{2, "李四", "华北", 100},
                        new Object[]{3, "王五", "华南", 200})
        );

        // 2. PRODUCTS 表
        MemoryTable productsTable = new MemoryTable(
                new String[]{"ID", "TITLE", "CATEGORY", "PRICE"},
                new SqlTypeName[]{
                        SqlTypeName.INTEGER, SqlTypeName.VARCHAR,
                        SqlTypeName.VARCHAR, SqlTypeName.DECIMAL
                },
                Arrays.asList(
                        new Object[]{10, "机械键盘", "外设", new BigDecimal("399.00")},
                        new Object[]{11, "显示器", "外设", new BigDecimal("1299.00")},
                        new Object[]{12, "咖啡豆", "食品", new BigDecimal("89.00")})
        );

        // 3. ORDERS 表
        MemoryTable ordersTable = new MemoryTable(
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
        );

        return ImmutableMap.of(
                "USERS", usersTable,
                "PRODUCTS", productsTable,
                "ORDERS", ordersTable
        );
    }
}
```

`getTableMap()` 是 `AbstractSchema` 的核心契约：Calcite 在解析 `DEMO.ORDERS` 这类表引用时，会调用 Schema 的 `getTable(name)`，而 `AbstractSchema` 默认就是拿 `getTableMap()` 返回的 Map 来查表。我们把三张 `MemoryTable` 放进这个 Map，表就“存在”了。

> 为什么不用 `SchemaPlus.add("USERS", table)` 那种命令式写法？两种都合法：命令式适合运行时动态建表、临时测试；而 **声明式 `getTableMap()` 才是“写一个 Adapter”的标准形态** ——它让 Schema 自包含、可被 `model.json` + `SchemaFactory` 引用（CSV 篇正是如此）。为了让内存表、CSV、Redis 三篇保持同一种心智模型，这里统一走声明式。

装配时有三个必须注意的细节：
- **细节一：注册子 Schema 用 `root.add("DEMO", new MemorySchema())`。** `SchemaPlus` 没有 `addSubSchema(String)` 方法。`add(String name, Schema schema)` 会把子 Schema 挂上去并返回挂好的 `SchemaPlus`。表由 `MemorySchema.getTableMap()` 提供，无需再手动 `add` 表。
- **细节二：`AbstractSchema` 是可继承的具体基类。** 在 Calcite 1.42.0 中 `AbstractSchema` 是带公有无参构造的具体类，我们继承它只需重写 `getTableMap()` 这一个方法即可获得一个可用 Schema；其余方法（`getSubSchema`、`getFunctionNames` 等）都有默认实现。
- **细节三：表名、字段名、Schema 名全部大写注册。** Calcite 默认的 Lex（词法风格）是 ORACLE，未加引号的标识符会被转成大写再匹配。全大写注册在各种 Lex 下都最省心。查询时用 `conn.setSchema("DEMO")` 把默认 Schema 切到 DEMO，就能直接裸写 `ORDERS` 而不必写 `DEMO.ORDERS`。

## 5. 运行验证

装配好之后，用 JDBC 方式跑一条真实的聚合查询。这也是最常见的使用姿势——`DriverManager` 拿连接、注册表、切 Schema、执行 SQL：
```java
public class MemoryExample {
    public static void main(String[] args) throws Exception {
        // 1. 加载 Calcite JDBC 驱动
        Class.forName("org.apache.calcite.jdbc.Driver");
        Properties info = new Properties();
        info.setProperty("lex", "MYSQL"); // 用 MySQL 词法风格，大小写更宽松
        Connection connection = DriverManager.getConnection("jdbc:calcite:", info);

        // 2. 拿到 root schema，把内存表 Schema 挂成 DEMO 子 schema（表由 getTableMap 提供）
        // 根 Schema：root
        SchemaPlus root = connection.unwrap(CalciteConnection.class).getRootSchema();
        // 加载子 Schema：DEMO
        root.add("DEMO", new MemorySchema());
        // 类似 Use DEMO
        connection.setSchema("DEMO");

        // 3. 执行一条 JOIN + 聚合 + 排序的 SQL
        String sql = """
                SELECT p.CATEGORY, SUM(o.AMOUNT) AS TOTAL
                FROM ORDERS o
                JOIN PRODUCTS p
                ON o.PRODUCT_ID = p.ID
                GROUP BY p.CATEGORY ORDER BY TOTAL DESC
                """;
        Statement statement = connection.createStatement();
        ResultSet rs = statement.executeQuery(sql);

        // 4. 遍历打印结果
        while (rs.next()) {
            StringBuilder sb = new StringBuilder();
            int n = rs.getMetaData().getColumnCount();
            for (int i = 1; i <= n; i++) {
                String columnName = rs.getMetaData().getColumnLabel(i);
                Object columnValue = rs.getObject(i);
                sb.append(i > 1 ? ", " : "").append(columnName).append("=").append(columnValue);
            }
            System.out.println(sb);
        }
    }
}
```
这条 SQL 做的事：把订单表 ORDERS 按 `PRODUCT_ID` 关联商品表 PRODUCTS，按商品类目 `CATEGORY` 分组求订单金额 `AMOUNT` 的合计，再按合计倒序。

**实测输出**（Calcite 1.42.0 + JDK 17）：
```
CATEGORY=外设, TOTAL=2496.00
CATEGORY=食品, TOTAL=178.00
```

我们手工核对一下这个结果，确认 Calcite 算得没错：
- 关联后四条订单：`(1000→机械键盘/外设, 399)`、`(1001→咖啡豆/食品, 178)`、`(1002→显示器/外设, 1299)`、`(1003→机械键盘/外设, 798)`；
- 外设 = 399 + 1299 + 798 = **2496.00**；
- 食品 = 178 = **178.00**；
- 按 TOTAL 倒序：外设在前，食品在后。

结果完全正确。至此，一个能跑 JOIN、聚合、排序的内存表 SQL 引擎就完整跑通了——**而底层数据只是一个 JVM 里的 `List<Object[]>`**。

> 完整代码：[MemoryExample](https://github.com/sjf0115/calcite-example/blob/main/calcite-core/src/main/java/com/calcite/example/adapter/memory/MemoryExample.java)

## 6. 一条 SQL 在内存表上经历了什么

跑通之后，值得回头看看这条 SQL 在 Calcite 内部是怎么落到我们那两个方法上的。整个链路可以分成「校验期」和「执行期」两段：
```mermaid
graph TB
    SQL["SQL 字符串"] --> Parse["解析成 SqlNode 语法树"]
    Parse --> Validate["校验 调用 getRowType 拿列名与类型"]
    Validate --> Rel["转成 RelNode 逻辑计划"]
    Rel --> Opt["优化 生成 Enumerable 物理计划"]
    Opt --> Exec["执行 调用 scan 拿 Enumerator"]
    Exec --> Result["逐行产出 ResultSet"]
```

关键在于我们的两个方法分别在哪一步被调用：
- **`getRowType` 在校验期被调用**：Calcite 要确认 `o.AMOUNT`、`p.CATEGORY` 这些列存在、`SUM(AMOUNT)` 类型合法。此时 **一行数据都还没读**。
- **`scan` 在执行期被调用**：物理计划里会有一个 `EnumerableTableScan(table=[[DEMO, ORDERS]])` 节点，执行到它时才调用 `scan()` 拿到 `Enumerator`，把 `List<Object[]>` 的数据一行行喂给上层的 Join、Aggregate、Sort 算子。

这里体现了 Calcite 一个重要的设计：**内存表只负责「全表扫描」，不负责过滤、聚合、关联**。你可能注意到 SQL 里的 `JOIN`、`GROUP BY`、`ORDER BY` 都没有出现在 `MemoryTable` 的任何代码里——这些全部由 Calcite 的上层算子在拿到全表数据后完成。`ScannableTable` 顾名思义，只提供「扫全表」这一个能力，剩下的交给引擎。

> 这也引出了后续优化的空间：如果数据源本身能下推过滤（比如 Redis 按 key 前缀、MySQL 按 WHERE），就该实现 `FilterableTable` / `ProjectableFilterableTable` 甚至自定义规则，让数据源少吐点数据。但那是进阶话题，内存表阶段先把 `ScannableTable` 这条最基础的路走通。

## 7. 小结

- 内存表是理解 Calcite Adapter 的最佳起点：去掉配置文件、SchemaFactory、自定义 Enumerator 这些噪音，只留下 **两个核心问题**——表长什么样（`getRowType`）、数据怎么吐（`scan`）。
- 一张内存表 = 继承 `AbstractTable` + 实现 `ScannableTable`：`getRowType` 用 `RelDataTypeFactory.Builder` 声明列名列类型；`scan` 用 `Linq4j.enumerator(rows)` 把 `List<Object[]>` 包成 `Enumerable`。
- Schema 采用标准 Adapter 姿势：继承 `AbstractSchema` 重写 `getTableMap()` 返回「表名 → 表」映射，再 `root.add("DEMO", new MemorySchema())` 挂载，表名/字段名全大写最省心。
- `ScannableTable` 只提供全表扫描，JOIN / 聚合 / 排序全由 Calcite 上层算子完成——这是理解后续「过滤下推」优化的前提。
- 最容易踩的坑是 **内部类型表示约定**：DATE 是 int、TIMESTAMP 是 long、DECIMAL 是 BigDecimal，喂错类型执行期必炸。

**验收自测**：
1. 如果把 `PRODUCTS.PRICE` 的类型从 `DECIMAL` 改成 `VARCHAR`，再执行 `SELECT SUM(PRICE) FROM PRODUCTS`，会在哪个阶段报什么错？
2. `scan` 方法返回的 `Enumerable` 和它 `enumerator()` 产出的 `Enumerator` 是什么关系？为什么内存表不用自己实现 `Enumerator`？
3. 内存表只实现了 `ScannableTable`。如果想让 `WHERE REGION = '华东'` 的过滤在数据源侧完成（少吐数据），应该改实现哪个接口？

**下一篇预告**：《Calcite 实战系列 2：CSV Adapter 实现 SQL 查询 CSV 文件》——数据从内存搬到文件。你会看到 `model.json` 配置文件、`SchemaFactory`、以及 **自己手写 `Enumerator` 逐行解析 CSV** 的完整过程，体会内存表帮你省掉的那些活儿到底有多重要。

---

*本篇全部代码与输出已于 Calcite 1.42.0 + JDK 17 环境实测编译运行通过。配套源码见工程 `com.calcite.example.adapter.memory` 包下的 `MemoryTable`、`MemorySchema`、`MemoryJdbcExample`。*
