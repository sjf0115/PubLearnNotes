# 深入理解 Apache Calcite 系列 6+：Schema 的六种装配姿势与选型

> **本篇定位**：这是「系列 6：Schema 与 Adapter 体系」的**姊妹选型篇**。系列 6 纵向讲透「怎么写一个 Adapter、Table 的能力阶梯与下推」；本篇横向铺开「把表接进 Calcite 到底有几种入口、各自适合什么场景、该选哪个」。两篇配合：先读本篇建立全景与选型直觉，再进系列 6 抠实现细节。
> **难度**：★ 入门偏进阶 | **基准版本**：Calcite 1.42.0 | **运行环境**：JDK 8+（示例用 JDK 17 验证）| **本篇 API 均已 javap 核对 1.42.0 真实签名**

---

## 1. 先把一个困惑说清楚

几乎每个刚入门 Calcite 的人，都会在同一个地方卡住：**「我手上有一批数据，到底怎么让它变成 SQL 能查的表？」**

翻开不同资料，你会看到完全不同的写法——有人 `rootSchema.add(...)` 直接塞表；有人写一个继承 `AbstractSchema` 的类；有人甩出一个 `model.json`；有人用 `JdbcSchema.create` 把整个 MySQL 库映射进来；还有人根本不建连接，直接用 `Frameworks.getPlanner(...)`。

它们**不是互相替代的「哪个才对」，而是站在不同维度上的不同入口**。选错不是报错，而是「用重型武器做轻活」或「该声明式的却写死了代码，没法交付」。

本篇的目标只有一个：把这六种姿势放进**同一张地图**，讲清每种「解决什么问题、代价是什么、什么时候选它」，最后给你一张可以直接对号入座的决策流程图。

> **边界声明**：本篇只讲「装配入口与选型」，每种姿势给到**最小可运行骨架**为止。至于 Adapter 内部怎么写、`ScannableTable` 到 `TranslatableTable` 的能力阶梯、谓词下推契约——那是**系列 6** 的主场，本篇只指路不重复。

## 2. 一张坐标系：六个入口到底在比什么

六种姿势看似零散，其实落在两条正交的轴上：

- **横轴｜装配时机**：纯代码动态装配（程序运行时 `add`） ↔ 声明式配置装配（`model.json`，改配置不改代码）。
- **纵轴｜数据来源**：程序内存里的 Java 对象 ↔ 外部数据源（文件、真实数据库、自定义协议）。

```mermaid
graph TB
    subgraph 程序内数据
        A1[命令式 add 动态塞表]
        A2[ReflectiveSchema 反射对象字段]
    end
    subgraph 自定义Schema
        B1[AbstractSchema 加 getTableMap]
        B2[model.json 加 SchemaFactory]
    end
    subgraph 外部真实数据源
        C1[JdbcSchema 映射整库]
    end
    subgraph 引导入口轴
        D1[Frameworks API 无JDBC建规划器]
    end
```

关键认知：**前五种是「怎么把 Schema/表挂到 root 下」，彼此基本互斥、按场景选一个；第六种 Frameworks 是「用什么入口启动 Calcite」，它和前五者可正交组合**。很多人把 Frameworks 也当成「装配方式」，其实是混淆了两个维度——这一层区分，正是选型清晰的起点。

## 3. 六种姿势逐一拆解

### 3.1 姿势一：命令式注册 `SchemaPlus.add(...)`

最直接的写法——拿到 root，手动把表（甚至空 Schema）一个个 `add` 进去：

```java
Connection conn = DriverManager.getConnection("jdbc:calcite:", props);
SchemaPlus root = conn.unwrap(CalciteConnection.class).getRootSchema();

// 建一个子 schema 当命名空间，再往里塞表
SchemaPlus demo = root.add("DEMO", new AbstractSchema());
demo.add("ORDERS", new MyMemoryTable(...));
demo.add("USERS",   new MyMemoryTable(...));
conn.setSchema("DEMO");
```

**它在解决什么**：运行时**动态**决定有哪些表——表来自一个循环、一个配置中心、或用户临时上传的数据。你不需要提前知道表的清单。

- ✅ 优点：零配置文件，最灵活，控制流完全在代码里；
- ❌ 代价：表结构**写死在 Java 代码**，改一张表要重新编译，无法交给非开发角色运维；
- 🎯 典型场景：单元测试、一次性脚本、程序内动态生成的临时表。

> **两个必踩的点**：① `SchemaPlus` **没有 `addSubSchema(String)` 方法**（1.42.0 实测，网上老博客常误传），建子命名空间就 `add(name, new AbstractSchema())`；② `add(name, schema)` 返回的是**挂好之后的 `SchemaPlus`**，可以链式继续 `.add(table)`。

### 3.2 姿势二：自定义 Schema —— `AbstractSchema` + `getTableMap()`

把「我有哪些表」这件事**封装进一个 Schema 类**，重写 `getTableMap()` 返回「表名 → Table」映射：

```java
public class MemorySchema extends AbstractSchema {
    @Override
    protected Map<String, Table> getTableMap() {
        return ImmutableMap.of(
            "USERS",    usersTable(),
            "PRODUCTS", productsTable(),
            "ORDERS",   ordersTable()
        );
    }
    // usersTable()/productsTable()/ordersTable() 各自 new 一张 MemoryTable
}

// 装配时只需一行
root.add("DEMO", new MemorySchema());
```

**它在解决什么**：表逻辑**内聚成一个可复用、可自描述的单元**。Schema 自己知道从哪扫表、怎么建表，外面只管挂载。

- ✅ 优点：`MemorySchema` 是货真价实的 `Schema` 实例，自包含、可单测、可被 `model.json` 的 `SchemaFactory` 直接 new 出来（见姿势三）；
- ❌ 代价：表集合若在运行期会变，要注意 `AbstractSchema` 会**懒加载缓存一次** `getTableMap()` 结果（详见第 5 节坑）；
- 🎯 典型场景：**「写一个 Adapter」的标准形态**。内存表、CSV 篇的 `SimpleCsvSchema` 都是这个路子。

> 这正是系列内存表实战里 `MemorySchema` 的最终形态——从「静态工具类」纠正为「重写 `getTableMap` 的真 Schema」。三种实战（内存 / CSV / Redis）都统一用它。

### 3.3 姿势三：声明式 `model.json` + `SchemaFactory`

把 Schema 的定义**外置到 JSON**，Calcite 启动时按 `factory` 反射出 `SchemaFactory` 来造 Schema：

```json
{
  "version": "1.0",
  "defaultSchema": "CSV",
  "schemas": [
    { "name": "CSV", "type": "custom",
      "factory": "com.calcite.example.adapter.csv.SimpleCsvSchemaFactory",
      "operand": { "directory": "/data/csv" } },
    { "name": "MYSQL", "type": "jdbc",
      "jdbcUrl": "jdbc:mysql://host:3306/db", "jdbcUser": "u", "jdbcPassword": "p" }
  ]
}
```

```java
public class SimpleCsvSchemaFactory implements SchemaFactory {
    @Override
    public Schema create(SchemaPlus parentSchema, String name,
                         Map<String, Object> operand) {
        String dir = (String) operand.get("directory");   // 读 operand
        return new SimpleCsvSchema(new File(dir));        // 复用姿势二的 Schema
    }
}
```

加载：`DriverManager.getConnection("jdbc:calcite:model=/path/model.json")`。

**它在解决什么**：**部署期解耦**——运维只改 JSON（目录、连接串、参数），不碰代码、不重编译。`SchemaFactory` 只是把「operand → Schema」的桥梁，Schema 本体仍是姿势二那个 `getTableMap` 类。

- `model.json` 还有其它 `type`：`jdbc`（直接映射真实库，等价姿势五）、`view`（内联一段 SQL 当虚拟表）、以及 `functions` 注册 UDF；
- ✅ 优点：声明式、可交付、多 Schema 一次配好（联邦天然友好）；
- ❌ 代价：JSON 与类名耦合，改结构要同时动两处；
- 🎯 典型场景：**生产级 Adapter 的交付形态**、联邦查询的多源装配。

> **姿势二 vs 姿势三** 常被对立，其实**姿势三是姿势二的「外置开关」**：先有 `Schema` 类，再包一层 `SchemaFactory` 就能被 JSON 引用。CSV 实战把这条链路讲得最完整。

### 3.4 姿势四：`ReflectiveSchema` —— 把 Java 对象反射成表

不想写任何 Table 类？把一个**普通对象的公开字段**直接反射成表：

```java
public class SalesData {
    // 数组字段 = 一张表；元素类的公开字段/方法 = 列
    public Order[] orders = { new Order(1, 99.0), new Order(2, 50.0) };
    public List<User> users = loadUsers();
}

SchemaPlus root = Frameworks.createRootSchema(true);
root.add("SALES", new ReflectiveSchema(new SalesData()));
// 现在可以： SELECT * FROM SALES.ORDERS
```

> ⚠️ 注意包名：`ReflectiveSchema` 在 **`org.apache.calcite.adapter.java`**，不是 `org.apache.calcite.schema.impl`（构造 `ReflectiveSchema(Object target)`，本身 `extends AbstractSchema`）。另有 `ReflectiveSchema.Factory` 可配合 `model.json` 使用。

**它在解决什么**：**已有内存对象/集合**，想零成本用 SQL 查询它们（尤其做聚合、JOIN），不愿为每个集合手写 `Table`。

- ✅ 优点：几乎零代码，字段即列；
- ❌ 代价：靠反射、约定强（公开字段/方法名决定列），复杂数据形状不如自定义 Table 可控；
- 🎯 典型场景：把 DAO 返回的 POJO 列表、缓存对象、字典表临时变成可查询表。

### 3.5 姿势五：`JdbcSchema` —— 零代码映射一个真实库

对已存在的 MySQL / PostgreSQL 等，**不需要写任何 Adapter**，一个工厂方法把整库表结构镜像进来：

```java
DataSource ds = ...; // HikariCP / Druid 等
SchemaPlus root = Frameworks.createRootSchema(true);
root.add("MYSQL", JdbcSchema.create(root, "MYSQL", ds, null, null));
// catalog/schema 传 null 表示默认；也可指定库名做精细映射
```

> 真实签名（1.42.0 已核对）：`JdbcSchema.create(SchemaPlus parent, String name, DataSource ds, String catalog, String schema)`，另有接受 `SqlDialectFactory` 与 `Map` 的重载。

**它在解决什么**：**接入标准 JDBC 数据源**，且拿到的 `JdbcTable` 是 `TranslatableTable`——谓词、投影、甚至 JOIN 能被**下推**成目标库方言 SQL 在源端执行（机制见系列 6 §4.1）。这是联邦查询的主力。

- ✅ 优点：整库表自动可见、下推能力强、几乎不写代码；
- ❌ 代价：依赖目标库连接与方言，谓词翻译有白名单限制（系列 6 的坑）；
- 🎯 典型场景：把既有业务库直接纳入 Calcite 做联邦查询 / 统一入口。

### 3.6 姿势六：`Frameworks` API —— 不走 JDBC 的程序化入口

前五种决定「表从哪来」，而这一种决定「**用什么方式启动 Calcite 的规划流水线**」。`Frameworks` 让你**绕开 JDBC Driver**，纯程序化地拿到一个 `Planner`，走完 parse → validate → convert：

```java
SchemaPlus root = Frameworks.createRootSchema(true);
root.add("DEMO", new MemorySchema());   // 表仍来自姿势二

FrameworkConfig config = Frameworks.newConfigBuilder()
    .defaultSchema(root.getSubSchema("DEMO"))
    // .parserConfig(SqlParser.config()...)  .ruleSets(...)   可选自定义
    .build();

try (Planner planner = Frameworks.getPlanner(config)) {
    SqlNode parsed = planner.parse("SELECT CATEGORY, SUM(AMOUNT) t FROM ORDERS GROUP BY CATEGORY");
    SqlNode validated = planner.validate(parsed);
    RelNode rel = planner.convert(validated);   // 拿到逻辑计划，可编程接管后续优化
}
```

**它在解决什么**：**你要把 Calcite 嵌入自己的系统**做 SQL→关系代数、做优化、做改写（如系列 5/7/8/13 的场景），而不是把它当数据库连接用。`Frameworks.createRootSchema(true)` 建 root，再叠加姿势一~五往裡挂表。

- ✅ 优点：完全掌控流水线（可只 parse、可自定义规则集/成本）；
- ❌ 代价：拿不到 `ResultSet`——它是「规划器」不是「执行器」，要执行得自己接引擎或转回 JDBC/Enumerable；
- 🎯 典型场景：SQL 分析工具、计划改写、自建执行链路、集成测试。

> 一句话：**Frameworks 是「引擎盖打开」的入口，JDBC Driver 是「即插即用」的入口**，二者可选其一作总入口，再组合姿势一~五喂数据。

## 4. 六种姿势横向对比

| 姿势 | 需配置文件 | 需写代码量 | 数据来源 | 下推能力 | 交付友好度 | 典型场景 |
|---|---|---|---|---|---|---|
| ① 命令式 add | 否 | 极少 | 内存/动态 | 取决于所挂 Table | 低（写死代码） | 测试/脚本/临时表 |
| ② AbstractSchema+getTableMap | 否 | 一个 Schema 类 | 自定义 | 取决于 Table | 中 | 写 Adapter 的标准形态 |
| ③ model.json+SchemaFactory | **是** | Factory+Schema | 自定义 | 取决于 Table | **高**（运维改 JSON） | 生产交付/联邦多源 |
| ④ ReflectiveSchema | 否 | 只写 POJO | 内存对象 | 无（全扫） | 低 | POJO/集合临时查 |
| ⑤ JdbcSchema | 否（或 model 的 jdbc 段） | 几乎零 | 真实数据库 | **强（Translatable）** | 高 | 接入既有库/联邦 |
| ⑥ Frameworks API | 否 | 规划代码 | 组合①~⑤ | N/A（只规划） | —— | 嵌入系统/计划改写 |

**「下推能力」这一列全取决于 Table 实现的接口**（`ScannableTable`→`TranslatableTable`，见系列 6 §3），**和你选哪种装配姿势无关**。换装配方式不会让你自动获得谓词下推——这是最容易产生的错觉。

## 5. 决策流程图：对号入座

```mermaid
graph TB
    Q0{手上是什么数据} --> Q1[内存里的 Java 对象或集合]
    Q0 --> Q2[文件 或 自定义协议]
    Q0 --> Q3[已存在的 JDBC 数据库]
    Q1 --> Q1a{只是想临时查几张}
    Q1a -->|是| P1[姿势一 命令式 add]
    Q1a -->|已有 POJO 想直接查| P4[姿势四 ReflectiveSchema]
    Q2 --> Q2a{要不要交给运维改配置不重编译}
    Q2a -->|要 生产交付| P3[姿势三 model.json 加 SchemaFactory]
    Q2a -->|不 自用封装| P2[姿势二 AbstractSchema 加 getTableMap]
    Q3 --> P5[姿势五 JdbcSchema 映射整库]
    P2 --> P3
    Q0 --> Q4{总入口怎么启动 Calcite}
    Q4 -->|当数据库连接用| E1[JDBC Driver]
    Q4 -->|嵌入系统自己接管计划| P6[姿势六 Frameworks API]
    P6 -.组合.-> P1
    P6 -.组合.-> P2
    P6 -.组合.-> P5
```

用法：**先按「数据来源」选 ①~⑤ 喂表，再按「怎么启动」决定要不要叠 ⑥**。

## 6. 三条贯穿所有姿势的坑

**坑一｜标识符大小写由 Lex 决定，不由装配姿势决定。** 装配时你 `add("DEMO", ...)` 写的是 `DEMO`，但查询时 `select * from demo` 能否匹配，取决于连接属性 `lex`（`ORACLE` 默认转大写、`MYSQL` 大小写不敏感、`JAVA` 保留大小写）。**最省心：装配与查询统一大写**，或显式设 `lex=MYSQL`。六种姿势都逃不过这条。

**坑二｜`AbstractSchema` 会缓存 `getTableMap()`，动态表要当心。** 姿势二/三/四底层都是 `AbstractSchema`：首次访问时算一次 `getTableMap()` 并 memoize。若底层数据源**运行期会增删表**（比如目录里不断冒新 CSV），要么自建失效机制，要么改用姿势一命令式 `add` 动态挂，别指望重写 `getTableMap` 每次自动重算。

**坑三｜装配姿势 ≠ 查询能力。** 再次强调第 4 节：能不能下推、支不支持 JOIN/聚合，是**你挂进去的 Table 实现了哪个接口**说了算。用 `model.json` 声明式装配一个 `ScannableTable`，照样是全量拉回 Calcite 侧再算。选装配方式解决「怎么接进来」，选 Table 接口解决「能推多少」，两件事分开想。

## 7. 和系列其它篇的关系

- 想**动手写第一个 Adapter** → 先看实战《内存表》《CSV Adapter》两篇（姿势一、二、三的完整落地）；
- 想搞懂**下推与能力阶梯、JdbcSchema 内部机制** → 系列 6 正文；
- 想**接 Redis** → 实战《使用 SQL 查询 Redis》；
- 想**多源联邦** → 系列 10《联邦查询引擎》（姿势三 + 姿势五的组合主场）；
- 想**把 Calcite 嵌进自己的分析系统** → 姿势六 + 系列 5/7/8。

## 8. 小结

1. 六种入口分两个维度：**①~⑤ 是「表怎么挂进来」，⑥ 是「Calcite 怎么启动」**，后者可与前者正交组合。
2. 命令式 `add` 图灵活、`getTableMap` 图内聚、`model.json`+`SchemaFactory` 图交付，三者是递进而非对立——**姿势三只是姿势二的声明式开关**。
3. `ReflectiveSchema` 用反射消灭样板 Table 代码，`JdbcSchema` 用一行映射整个真实库并保留下推能力。
4. 最大的错觉是把「装配方式」和「查询/下推能力」混为一谈：**下推由 Table 接口决定，与装配姿势无关**。
5. 选型口诀：**临时测试用①；自封装 Adapter 用②；要交付让运维改配置用③；查现成对象用④；接既有库用⑤；嵌入系统接管计划用⑥。**

**自测三问**：

1. 你要做一个能被非开发同事通过改配置接入不同目录的 CSV 查询服务，应选哪两种姿势组合？（答：③ model.json + ② getTableMap）
2. 用 `JdbcSchema` 接了一个 MySQL，`WHERE` 一定能在 MySQL 端执行吗？还差什么？（答：差 Table 是 `TranslatableTable` 且谓词在可翻译白名单内，见系列 6）
3. `ReflectiveSchema` 把一个对象字段变成表，列名从哪来？改列名要不要写 Table 类？（答：来自元素类的公开字段/方法名；要精细控制就得回到姿势二自定义 Table）

---

*本篇 API 签名（`ReflectiveSchema`、`JdbcSchema.create`、`Frameworks.*`）均于 Calcite 1.42.0 用 javap 核对；`SchemaPlus` 无 `addSubSchema`、`AbstractSchema` 缓存 `getTableMap` 亦为该版本实测。*
