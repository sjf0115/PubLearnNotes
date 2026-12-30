# Calcite 实战系列 3：Redis Adapter 实现 SQL 查询 Redis

> **本篇定位**：「Calcite 实战入门」系列第三篇，也是三部曲的**收官之作**。系列难度一路递进——**内存表 → CSV 表 → Redis 表**，每一篇都在上一篇的地基上加一层真实的复杂度。到 Redis 这里，数据源从「有结构的行」退化成了「一堆 Key-Value」：Calcite 既不知道有哪些表，也不知道某个 value 该拆成几列。于是本篇要解决三件新事：**`SchemaFactory` 如何携带连接参数**、**KV 的 value 如何按 `raw/csv/json` 映射成一行行记录**、以及**为什么在这种源上「全量拉取 + 无法廉价过滤」会成为隐患**。
> **难度**：★★★ 进阶 | **基准版本**：Calcite 1.42.0 | **运行环境**：JDK 17 | **配套工程**：`com.calcite.example.adapter.redis`
> **运行前提（诚实声明）**：与前两篇「实测输出一致」不同，Redis 是外部服务，本环境未部署 Redis，因此本篇代码已通过 **JDK 17 编译校验**，但运行示例需要你**本地起一个 Redis 并按文中命令造数**。文中查询输出由源码逻辑推导给出，非编造的"实测"。

---

## 1. 承上启下：Redis 比 CSV 又多了哪几件事

前两篇得到的结论没变——接任何数据源都绕不开 **`getRowType`（表长什么样）** 和 **`scan`（数据怎么吐）** 这两个核心问题。但内存表和 CSV 至少都是「天生有行有列」的数据源，Redis 不一样，它是一个 **KV 存储**，这带来了几个本质差异：

| 维度 | CSV 表（系列 2） | Redis 表（本篇） |
|---|---|---|
| SchemaFactory 携带的参数 | 一个 `directory` 目录 | **连接参数** `host/port/database/password` |
| 表从哪来 | **扫目录**，一个 `.csv` 一张表 | KV 无法枚举「表」，**必须在 model 里显式声明** |
| 列/类型从哪来 | 解析 CSV **文件头** | 解析 model 里的 **`fields` 声明** |
| 一行数据长什么样 | 文件里天然是逗号分隔的一行 | 一个 value 要按 **`raw/csv/json`** 规则**拆**成一行 |
| 一个「表」对应几种 Redis 结构 | 不涉及 | **string/list/set/zset/hash** 读法各不同 |
| `Enumerator` 怎么产出 | **流式懒读**，`moveNext` 读一行 | **一次性全量拉进内存**再包成游标 |

一句话概括这次跃迁：**CSV 篇是「文件里已经有表，你去读」；Redis 篇是「只有一堆键值，你负责把键值『造』成表」。** 造表的过程（声明字段 + 选编码格式 + 选数据类型），正是本篇的核心。

## 2. 数据与映射约定：把 KV「造」成行

Redis 里没有「表」和「列」的概念，只有 key 和 value。我们要做的第一件事，是约定 **一个 key（或一类 key）对应一张表，一个 value 对应表里的一行**。而「一个 value 怎么切成多列」由三种 **dataFormat** 决定：

| dataFormat | value 的形态 | 怎么切成列 | 典型用法 |
|---|---|---|---|
| `raw` | 任意字符串 | **不切**，整个 value = 一列（列名固定为 `key`） | 只想把 value 原样取出 |
| `csv` | `1001:Lucy` | 按 `keyDelimiter`（默认 `:`）**split**，下标顺序对应各列 | 定长分隔的紧凑记录 |
| `json` | `{"id":"1001","name":"Lucy"}` | 按每个字段的 `mapping`（JSON 里的键名）取值 | 结构化对象 |

本篇示例用一张学生表来演示三种格式（源码里对应的 model 是 `custom_redis_model.json`）：

```
# csv 格式：一个 LIST，每个元素是一条 "id:name"
127.0.0.1:6379> LPUSH students_csv "1001:Lucy"
127.0.0.1:6379> LPUSH students_csv "1002:Tom"

# json 格式：一个 LIST，每个元素是一个 JSON 对象串
127.0.0.1:6379> LPUSH students_json '{"id":"1001","name":"Lucy"}'
127.0.0.1:6379> LPUSH students_json '{"id":"1002","name":"Tom"}'

# raw 格式：把整个 value 原样当作一列（列名固定为 key），常用于「一条 key 一个整体值」的场景
# 例如一张表就是一个 HASH / 单个 key，value 不再拆分
```

这里还有一个**正交**的维度——**value 本身存在哪种 Redis 数据结构里**。同一个 `students_csv` 名字，可能是：
- 一个 **LIST**（`LPUSH` 进去多条）→ 用 `LRANGE key 0 -1` 读出多行；
- 一批 **STRING** 键（`key` 当作模式匹配）→ 用 `KEYS pattern` 找到一批 key 再逐个 `GET`；
- 一个 **SET / ZSET / HASH** → 用 `SMEMBERS / ZRANGE / HVALS` 读多个 value。

所以 Redis Adapter 的映射其实是**两级分发**：**先用「数据类型」决定怎么把多个 value 捞出来，再用「dataFormat」决定每个 value 怎么切成一行多列**。理解了这条双维度主线，后面的源码就都是它的落地。

## 3. 环境准备

```xml
<!-- Calcite 核心 -->
<dependency>
    <groupId>org.apache.calcite</groupId>
    <artifactId>calcite-core</artifactId>
    <version>1.42.0</version>
</dependency>

<!-- Redis 客户端：本篇用 Jedis -->
<dependency>
    <groupId>redis.clients</groupId>
    <artifactId>jedis</artifactId>
    <version>4.0.1</version>
</dependency>

<!-- JSON 解析：dataFormat=json 时用到 Jackson -->
<!-- （calcite-core 已传递依赖 jackson-databind，通常无需显式声明） -->
```

> 官方还有个现成的 `calcite-redis` 模块（`org.apache.calcite.adapter.redis.RedisSchemaFactory`）。但和内存表/CSV 篇一样，本篇**从零手写一套自定义 Redis Adapter**（放在 `com.calcite.example.adapter.redis` 包下），这样才能看清每一步的血肉，而不是把黑盒换一个地方。

## 4. 整体装配链路

先把「一条 SQL 打到 Redis 上，中间经过哪些角色」画清楚：

```mermaid
graph TB
    Model["model.json 声明 Schema 与表"] --> Factory["RedisSchemaFactory 携带连接参数"]
    Factory --> Schema["RedisSchema 按声明造表"]
    Schema --> Table["RedisTable 一张 KV 表"]
    Table --> RowType["getRowType 由 fields 推出列"]
    Table --> Scan["scan 返回 Enumerable"]
    Scan --> Enum["RedisEnumerator 构造时全量读"]
    Enum --> Pool["RedisJedisManager 连接池"]
    Enum --> Proc["RedisDataProcess 读值并切行"]
    Proc --> Format["raw csv json 三种解析"]
```

对比 CSV 篇：**多出来的是右侧这条「连接 + 读值 + 切行」的链**（`RedisJedisManager` / `RedisDataProcess` / `Format`），以及最左边 `SchemaFactory` 携带的从「目录」变成了「连接参数」。`RedisSchema / RedisTable` 的骨架角色则和 CSV 篇一一对应。

`RedisAdapter` 由下面这些类组成，职责单一：

| 类 | 角色 | 对应 Calcite 接口 |
|---|---|---|
| `RedisSchemaFactory` | 按 operand（连接参数 + 表声明）造 Schema | `SchemaFactory` |
| `RedisTableFactory` | 按 operand（字段声明）造单张表 | `TableFactory` |
| `RedisSchema` | 按 model 声明注册每张表、解析字段 | `AbstractSchema` |
| `RedisTable` | 一张表：fields→rowType、scan→游标 | `AbstractTable` + `ScannableTable` |
| `RedisEnumerator` | 全量读完 Redis 再包成游标 | `Enumerator` |
| `RedisJedisManager` | 用连接池管理 Jedis 连接 | — |
| `RedisDataProcess` | **按数据类型读值 + 按 dataFormat 切行** | — |
| `RedisDataType` / `RedisDataFormat` | 两个维度的枚举 | — |
| `RedisConfig` / `RedisTableField` | 连接配置 / 字段声明的 POJO | — |
| `custom_redis_model.json` | 声明式装配入口 | — |

## 5. 核心实现

### 5.1 声明式装配：model.json + 两个工厂

内存表是命令式 `root.add(...)`；CSV 用 `model.json` 声明 Schema。Redis 沿用声明式，但 **operand 里装的是连接信息**，而且 **表也写在 model 里**（因为 KV 没法像扫目录那样自动发现表）：

```json
{
  "version": "1.0",
  "defaultSchema": "test",
  "schemas": [
    {
      "type": "custom",
      "name": "test",
      "factory": "com.calcite.example.adapter.redis.RedisSchemaFactory",
      "operand": {
        "host": "localhost",
        "port": 6379,
        "database": 0,
        "password": ""
      },
      "tables": [
        {
          "name": "students_csv",
          "factory": "com.calcite.example.adapter.redis.RedisTableFactory",
          "operand": {
            "dataFormat": "csv",
            "keyDelimiter": ":",
            "fields": [
              { "name": "id",   "type": "varchar", "mapping": 0 },
              { "name": "name", "type": "varchar", "mapping": 1 }
            ]
          }
        }
      ]
    }
  ]
}
```

> `resources/redis/custom_redis_model.json`

和 CSV 篇的 model 比，多了两处关键东西：
- **Schema 级 `operand` 是连接参数**：`host/port/database/password`，告诉 Adapter「去哪连」；
- **`tables` 数组显式声明每张表**：每张表又是一个小模型——自己的 `factory`、`dataFormat`、`keyDelimiter` 和 `fields`。**字段名、类型、以及「从 value 的哪里取」全靠这段声明**，因为 Redis value 本身不带表头。

**Schema 工厂**只做一件事——把连接参数和表声明读出来，`new` 出 Schema：

```java
public class RedisSchemaFactory implements SchemaFactory {
    public RedisSchemaFactory() {}

    @Override
    public Schema create(SchemaPlus parentSchema, String name, Map<String, Object> operand) {
        Object tablesOp   = operand.get("tables");
        Object hostOp      = operand.get("host");
        Object portOp      = operand.get("port");
        Object databaseOp  = operand.get("database");
        Object passwordOp  = operand.get("password");

        Preconditions.checkArgument(tablesOp  != null, "tables must be specified");
        Preconditions.checkArgument(hostOp    != null, "host must be specified");
        Preconditions.checkArgument(portOp    != null, "port must be specified");
        Preconditions.checkArgument(databaseOp!= null, "database must be specified");

        List<Map<String, Object>> tables = (List) tablesOp;
        String host      = hostOp.toString();
        int port         = Integer.parseInt(portOp.toString());
        int database     = Integer.parseInt(databaseOp.toString());
        String password  = passwordOp == null ? null : passwordOp.toString();
        return new RedisSchema(host, port, database, password, tables);
    }
}
```

对比 CSV 的 `SimpleCsvSchemaFactory`：那里从 operand 里抠的是一个 `directory`，还要处理 `BASE_DIRECTORY` 相对路径；这里抠的是连接四件套，**并用 `Preconditions` 强制要求 host/port/database 必填**——因为连不上就什么都查不了，提前失败比运行期报错友好。

**表工厂** `RedisTableFactory` 则配合 model 里每张表的 `factory` 字段：

```java
public class RedisTableFactory implements TableFactory {
    public static final RedisTableFactory INSTANCE = new RedisTableFactory();
    private RedisTableFactory() {}

    @Override
    public Table create(SchemaPlus schema, String tableName, Map operand, @Nullable RelDataType rowType) {
        final RedisSchema redisSchema = schema.unwrap(RedisSchema.class);
        final RelProtoDataType protoRowType = rowType != null ? RelDataTypeImpl.proto(rowType) : null;
        return RedisTable.of(redisSchema, tableName, operand, protoRowType);
    }
}
```

它做的事很薄：把 Calcite 传进来的 `SchemaPlus` 还原成我们的 `RedisSchema`，再委托 `RedisTable.of(...)` 造表。**为什么表也能有自己的 factory？** 因为 Calcite 的 model 解析支持「Schema 内嵌 tables，每张表各自指定 factory」，`RedisTableFactory` 就是把这段 per-table 的 operand 接到 `RedisTable` 上的桥。

### 5.2 RedisSchema：按声明造表 + 缓存

`RedisSchema` 仍是系列一以贯之的标准姿势——继承 `AbstractSchema`、重写 `getTableMap()`。差别在于：**表不再来自目录，而是来自 model 的 `tables` 声明**：

```java
public class RedisSchema extends AbstractSchema {
    public final String host;
    public final int port;
    public final int database;
    public final String password;
    public final List<Map<String, Object>> tables;
    private Map<String, Table> tableMap = null;

    RedisSchema(String host, int port, int database, String password, List<Map<String, Object>> tables) {
        this.host = host; this.port = port; this.database = database;
        this.password = password; this.tables = tables;
    }

    @Override
    protected Map<String, Table> getTableMap() {
        // 把 model 里的每张表声明反序列化成 JsonCustomTable，取其 name
        JsonCustomTable[] jsonCustomTables = new JsonCustomTable[tables.size()];
        Set<String> tableNames = Arrays.stream(tables.toArray(jsonCustomTables))
                .map(e -> e.name)
                .collect(Collectors.toSet());
        // 表名 -> Table，用 Guava Cache 懒加载并缓存
        tableMap = Maps.asMap(
                ImmutableSet.copyOf(tableNames),
                CacheBuilder.newBuilder().build(CacheLoader.from(this::createTable))
        );
        return tableMap;
    }

    private Table createTable(String tableName) {
        RedisConfig redisConfig = new RedisConfig(host, port, database, password);
        return RedisTable.of(RedisSchema.this, tableName, redisConfig, null);
    }
}
```

拆解三个点：
- **`tables` 是 model 解析出的原始声明**（`List<Map>`），这里把它转成 `JsonCustomTable[]` 再抽出每张表的 `name`。**「有哪些表」= model 声明了哪些 name**，这是 Redis 与 CSV（扫目录得到表名）最本质的不同。
- **`Maps.asMap(keys, CacheLoader)` + Guava Cache**：不是一次性 new 出所有 Table，而是「表名集合 + 按名字懒加载并缓存」的视图。第一次访问 `students_csv` 才真正 `createTable`，之后复用——**呼应系列 1 说的「元数据访问普遍算一次就 memoize」**。
- **`createTable` 把连接四件套打包成 `RedisConfig`** 传给每张表：表后面读 Redis 时，就知道连哪台、进哪个 db。

`RedisSchema` 还有一个供 Table 反查字段声明的方法 `getTableField(tableName)`——把 model 里那张表的 `dataFormat / fields / keyDelimiter` 抠出来，封装成 `RedisTableField`：

```java
public RedisTableField getTableField(String tableName) {
    RedisTableField tableFieldInfo = new RedisTableField();
    List<LinkedHashMap<String, Object>> fields = new ArrayList<>();
    Map<String, Object> map;
    String dataFormat = "";
    String keyDelimiter = "";
    for (int i = 0; i < this.tables.size(); i++) {
        JsonCustomTable jsonCustomTable = (JsonCustomTable) this.tables.get(i);
        if (jsonCustomTable.name.equals(tableName)) {
            map = jsonCustomTable.operand;
            if (map.get("dataFormat") == null) { throw new RuntimeException("dataFormat is null"); }
            if (map.get("fields") == null)      { throw new RuntimeException("fields is null"); }
            dataFormat = map.get("dataFormat").toString();
            fields = (List<LinkedHashMap<String, Object>>) map.get("fields");
            if (map.get("keyDelimiter") != null) { keyDelimiter = map.get("keyDelimiter").toString(); }
            break;
        }
    }
    tableFieldInfo.setTableName(tableName);
    tableFieldInfo.setDataFormat(dataFormat);
    tableFieldInfo.setFields(fields);
    if (StringUtils.isNotEmpty(keyDelimiter)) { tableFieldInfo.setKeyDelimiter(keyDelimiter); }
    return tableFieldInfo;
}
```

它就是「按表名从 model 声明里查它的字段蓝图」。`RedisTableField` 只是个承载 POJO（`tableName / dataFormat / fields / keyDelimiter`，其中 `keyDelimiter` 默认 `:`），不展开。

### 5.3 RedisTable：从 fields 推出 rowType

`RedisTable` 依旧继承 `AbstractTable` 实现 `ScannableTable`，与 CSV 篇同构：

```java
public class RedisTable extends AbstractTable implements ScannableTable {
    final RedisSchema schema;
    final String tableName;
    final RelProtoDataType protoRowType;
    final ImmutableMap<String, Object> allFields;
    final String dataFormat;
    final RedisConfig redisConfig;

    // 构造略 ...

    @Override
    public Enumerable<Object[]> scan(DataContext root) {
        return new AbstractEnumerable<Object[]>() {
            @Override public Enumerator<Object[]> enumerator() {
                return new RedisEnumerator(redisConfig, schema, tableName);
            }
        };
    }

    @Override
    public RelDataType getRowType(RelDataTypeFactory typeFactory) {
        if (protoRowType != null) {
            return protoRowType.apply(typeFactory);
        }
        final List<RelDataType> types = new ArrayList<>(allFields.size());
        final List<String> names = new ArrayList<>(allFields.size());
        for (Object key : allFields.keySet()) {
            final RelDataType type = typeFactory.createJavaType(allFields.get(key).getClass());
            names.add(key.toString());
            types.add(type);
        }
        return typeFactory.createStructType(Pair.zip(names, types));
    }

    // of(...)：Schema 造表入口，先拿字段蓝图再推 rowType
    static Table of(RedisSchema schema, String tableName, RedisConfig redisConfig, RelProtoDataType protoRowType) {
        RedisTableField tableField = schema.getTableField(tableName);
        String dataFormat = tableField.getDataFormat();
        Map<String, Object> allFields = deduceRowType(tableField);
        return new RedisTable(schema, tableName, protoRowType, allFields, dataFormat, redisConfig);
    }
    static Table of(RedisSchema schema, String tableName, Map operand, RelProtoDataType protoRowType) {
        RedisConfig redisConfig = new RedisConfig(schema.host, schema.port, schema.database, schema.password);
        return of(schema, tableName, redisConfig, protoRowType);
    }

    // 由 fields 推出「列名 -> 类型」
    static Map<String, Object> deduceRowType(RedisTableField tableField) {
        final Map<String, Object> fieldBuilder = new LinkedHashMap<>();
        String dataFormat = tableField.getDataFormat();
        RedisDataFormat redisDataFormat = RedisDataFormat.fromTypeName(dataFormat);
        assert redisDataFormat != null;
        if (redisDataFormat == RedisDataFormat.RAW) {
            fieldBuilder.put("key", "key");                 // raw：只有一列 key
        } else {
            for (LinkedHashMap<String, Object> field : tableField.getFields()) {
                fieldBuilder.put(field.get("name").toString(), field.get("type").toString());
            }
        }
        return fieldBuilder;
    }
}
```

**`getRowType` 的列从哪来？** 不再像 CSV 那样读文件头，而是读 model 声明的 `fields`。`deduceRowType` 先生成一张「列名 → 类型」的表：
- `raw` 格式只放**一列 `key`**（整个 value 就是一列），呼应官方「raw 只使用一个字段键」；
- `csv/json` 则把 `fields` 里声明的每个 `name → type` 放进去。

> **一个必须知道实现局限（也是很好的进阶切口）**：`getRowType` 里用的是 `typeFactory.createJavaType(allFields.get(key).getClass())`。而 `allFields` 的 value 是**类型名字符串本身**（如 `"int"`、`"varchar"`），它的 `.getClass()` 永远是 `String.class`——于是**不管你在 model 里声明 `int` 还是 `varchar`，最终所有列都被推断成了 VARCHAR**。这和 CSV 篇「用 switch 把文件头类型映射到 `SqlTypeName`」相比是一处退化：数值列在这里会以字符串形态参与运算，`WHERE score > 100` 可能退化成字符串比较。**改进方向**正是照搬 CSV 的 `getRelDataType`：读 `field.get("type")` 的字符串，再 `switch` 成 `INTEGER/BIGINT/DECIMAL/...`。本篇为保持与既有示例源码一致，原样呈现，复盘里再展开。

### 5.4 RedisEnumerator + RedisJedisManager：全量拉取再包游标

这是本篇和 CSV 篇**分野最大**的一处。CSV 的游标是「`moveNext` 时才读文件的一行」；而 Redis 的 `RedisEnumerator` 在**构造函数里就把整张表的数据一次性读完**，再用 `Linq4j.enumerator(objs)` 包成一个内存游标：

```java
public class RedisEnumerator implements Enumerator<Object[]> {
    private final Enumerator<Object[]> enumerator;

    RedisEnumerator(RedisConfig config, RedisSchema schema, String tableName) {
        RedisTableField tableField = schema.getTableField(tableName);
        RedisJedisManager redisManager = new RedisJedisManager(config);
        // 拿到一个 Jedis 连接（用完自动归还）
        try (Jedis jedis = redisManager.getResource()) {
            if (StringUtils.isNotEmpty(config.getPassword())) {
                jedis.auth(config.getPassword());
            }
            RedisDataProcess dataProcess = new RedisDataProcess(jedis, tableField);
            List<Object[]> objs = dataProcess.read();          // 关键：一次性读完
            enumerator = Linq4j.enumerator(objs);              // 再包成内存游标
        }
    }

    @Override public Object[] current()  { return enumerator.current(); }
    @Override public boolean moveNext()  { return enumerator.moveNext(); }
    @Override public void reset()        { enumerator.reset(); }
    @Override public void close()        { enumerator.close(); }
}
```

- **为什么能像内存表一样直接用 `Linq4j.enumerator`？** 因为 `dataProcess.read()` 已经把结果收集成了一个 `List<Object[]>`——**数据一旦进了内存，游标就不再需要「边读边产出」**。所以 Redis 篇反而「退回」到了内存表那种 `Linq4j.enumerator` 写法，只不过这个 `List` 是运行时从 Redis 拉回来的。
- **`try (Jedis jedis = ...)` 的归还语义**：Jedis 连接是**池化资源**，`close()` 不是真关闭而是**归还连接池**。这也是为什么在构造期就要 `try-with-resources` 包住——读完全量立刻归还，不会长期占着连接。
- **`cancelFlag` 不见了**：CSV 篇我们每读一行都检查 `cancelFlag`。这里因为是「构造期一次性读完」，没有逐行拉取的过程，所以没有协作取消的插入点——这本身也是一个可讨论的取舍（复盘会讲）。

连接从哪来？`RedisJedisManager` 用 Guava `LoadingCache` 按 host 缓存 `JedisPool`：

```java
public class RedisJedisManager implements AutoCloseable {
    private final LoadingCache<String, JedisPool> jedisPoolCache;
    private final JedisPoolConfig jedisPoolConfig;
    // maxTotal/maxIdle/minIdle 用 commons-pool2 默认值，timeout 用 Protocol.DEFAULT_TIMEOUT
    private final String host; private final String password; private final int port; private final int database;

    public RedisJedisManager(RedisConfig config) {
        this(config.getHost(), config.getPort(), config.getDatabase(), config.getPassword());
    }

    public RedisJedisManager(String host, int port, int database, String password) {
        JedisPoolConfig jedisPoolConfig = new JedisPoolConfig();
        jedisPoolConfig.setMaxTotal(maxTotal);
        jedisPoolConfig.setMaxIdle(maxIdle);
        jedisPoolConfig.setMinIdle(minIdle);
        // ... 赋值 host/port/database/password
        this.jedisPoolConfig = jedisPoolConfig;
        // 按 host 缓存连接池，移除时销毁
        this.jedisPoolCache = CacheBuilder.newBuilder()
                .removalListener(new JedisPoolRemovalListener())
                .build(CacheLoader.from(this::createConsumer));
    }

    public Jedis getResource() {
        return getJedisPool().getResource();
    }

    private JedisPool createConsumer() {
        String pwd = password;
        if (StringUtils.isEmpty(pwd)) { pwd = null; }   // 空串密码转 null，避免 auth 报错
        return new JedisPool(jedisPoolConfig, host, port, timeout, pwd, database);
    }
    // JedisPoolRemovalListener 在缓存项被移除时 destroy 掉连接池；close() 里 invalidateAll()
}
```

几个工程细节：
- **连接池按 host 缓存**：同一个 Redis 主机复用同一个 `JedisPool`，避免每次查询建池。`removalListener` 保证池被淘汰时 `destroy()` 释放底层 socket。
- **空密码 → null**：`password` 在 model 里常写成 `""`，但 Jedis 传空串会尝试 `AUTH` 从而报错，所以这里显式把空串转成 `null`。这是一个很容易踩的小坑。

### 5.5 RedisDataProcess：数据类型 × 编码格式的两级分发

这是「把 KV 造成行」真正落地的地方，也是本篇最该吃透的类。它先记住这张表的 `fields / dataFormat / keyDelimiter`，再在 `read()` 里做**第一级分发——按 Redis 数据类型取多个 value**：

```java
public List<Object[]> read() {
    List<Object[]> objs = new ArrayList<>();
    switch (dataType) {                     // dataType 来自 jedis.type(表名)
        case STRING:     return parse(jedis.keys(tableName));   // 把表名当 key 模式
        case LIST:       return parse(jedis.lrange(tableName, 0, -1));
        case SET:        return parse(jedis.smembers(tableName));
        case SORTED_SET: return parse(jedis.zrange(tableName, 0, -1));
        case HASH:       return parse(jedis.hvals(tableName));
        default:         return objs;
    }
}
```

不同结构读出的是「一堆 value」：LIST 的每个元素、SET 的成员、ZSET 的 member、HASH 的 value 值、或 `KEYS` 匹配到的每个 key。拿到这批 value 后，`parse()` 做**第二级分发——按 dataFormat 把每个 value 切成一行多列**：

```java
private List<Object[]> parse(Iterable<String> values) {
    List<Object[]> objs = new ArrayList<>();
    for (String value : values) {
        if (dataType == RedisDataType.STRING) {
            value = jedis.get(value);       // STRING 时，value 其实是 key，要再 GET 一次
        }
        switch (redisDataFormat) {
            case RAW:  objs.add(new Object[]{value}); break;   // 整值 = 一行一列
            case JSON: objs.add(parseJson(value));    break;   // 按 mapping 字段名取
            case CSV:  objs.add(parseCsv(value));     break;   // 按 keyDelimiter 切
            default:   break;
        }
    }
    return objs;
}

private Object[] parseJson(String value) {
    Object[] arr = new Object[fields.size()];
    JsonNode jsonNode = objectMapper.readTree(value);
    for (int i = 0; i < arr.length; i++) {
        Object obj = fields.get(i).get("mapping");           // json 的 mapping = JSON 里的键名
        arr[i] = (obj == null) ? "" : jsonNode.findValue(obj.toString());
    }
    return arr;
}

private Object[] parseCsv(String value) {
    String[] values = value.split(keyDelimiter);             // 按分隔符切开
    Object[] arr = new Object[fields.size()];
    assert values.length == arr.length;                      // 列数必须和声明一致
    for (int i = 0; i < arr.length; i++) { arr[i] = values[i]; }
    return arr;
}
```

把三种格式对齐看，`mapping` 的含义就清楚了：
- **csv**：`parseCsv` 直接用 `split` 后的**下标顺序**填列，model 里的 `mapping: 0/1` 其实是「第几列」的语义标注（本实现按下标取，不真正读 mapping）；
- **json**：`parseJson` 用 `mapping` 当**JSON 里的键名**，`jsonNode.findValue("id")` 取字段；
- **raw**：`parse` 直接 `new Object[]{value}`，一列到底。

两个藏在源码里的坑，值得单独拎出来（复盘详述）：
1. `parseCsv` 的 `assert values.length == arr.length`：一旦某条 value 切出来的段数 ≠ 声明列数（比如少个冒号、多了分隔符），**直接断言失败**（生产若关了 `-ea` 则会数组越界）。
2. **STRING 类型下的 `jedis.keys(tableName)`**：这里把「表名」当成**键模式**去 `KEYS` 全库匹配。`KEYS` 是**阻塞式全键空间扫描**，在生产 Redis 上是高危命令——数据量一大就会把 Redis 卡住。

## 6. 运行验证

> ⚠️ 本节需要你本地有一个 Redis（`redis-cli` 可连 `127.0.0.1:6379`）。先把第 2 节的 `students_csv` 造进去，再运行入口类。

入口类 `RedisSQLExample` 加载 `custom_redis_model.json`，查一张 csv 格式表：

```java
public class RedisSQLExample {
    public static void main(String[] args) throws Exception {
        Class.forName("org.apache.calcite.jdbc.Driver");
        Properties info = new Properties();
        info.setProperty("lex", "java");                                   // 小写敏感，表名要精确匹配
        info.setProperty("model", getModelPath("redis/custom_redis_model.json"));
        try (Connection connection = DriverManager.getConnection("jdbc:calcite:", info)) {
            String sql = "select * from test.students_csv";
            Statement statement = connection.createStatement();
            ResultSet rs = statement.executeQuery(sql);
            while (rs.next()) {
                StringBuilder sb = new StringBuilder();
                int n = rs.getMetaData().getColumnCount();
                for (int i = 1; i <= n; i++) {
                    sb.append(i > 1 ? ", " : "")
                      .append(rs.getMetaData().getColumnLabel(i)).append("=").append(rs.getObject(i));
                }
                System.out.println(sb);
            }
        }
    }
    private static String getModelPath(String model) {
        return Sources.of(RedisSQLExample.class.getResource("/" + model)).file().getAbsolutePath();
    }
}
```

因为 model 里 `fields` 声明的列名就是小写 `id / name`，且入口用 `lex=java`（大小写敏感），所以列标签原样是小写。按源码推导的输出（list 逆序读出，csv 按 `:` 切成两列）：

```
id=1002, name=Tom
id=1001, name=Lucy
```

> 注意 `LPUSH` 是往列表头插，`LRANGE 0 -1` 从头读，所以 `1002` 在 `1001` 前面；这也说明**用 LIST 存数据时行序取决于你的读写方向**，别默认它等于插入顺序。

**呼应场景一（联邦查询）**：Redis 最大的价值不是单查，而是**和其它源 JOIN**。`MySQLRedisExample` 就把 MySQL 的用户表和 Redis 的分数表连了起来：

```java
String sql = "SELECT a.id, a.name, b.score, a.age, a.email " +
             "FROM mysql.tb_user AS a " +
             "JOIN redis.user_score AS b ON a.id = b.id";
```

`mysql_redis_user_model.json` 里同时声明了两个 Schema：`mysql`（用官方 `JdbcSchema$Factory`）和 `redis`（用我们的 `RedisSchemaFactory`）。一条 SQL 跨 MySQL 与 Redis，正是系列 1「联邦查询引擎」场景的真实落地——**MySQL 负责权威数据，Redis 负责高频/实时数据，Calcite 在中间把它们缝合**。

## 7. 一条 SQL 在 Redis 上经历了什么

```mermaid
graph TB
    SQL["SQL 字符串"] --> Parse["解析成 SqlNode"]
    Parse --> Validate["校验 getRowType 读 fields 声明 不连 Redis"]
    Validate --> Rel["转成 RelNode 逻辑计划"]
    Rel --> Opt["优化 生成 EnumerableTableScan"]
    Opt --> Exec["执行 调 scan 构造 RedisEnumerator"]
    Exec --> Connect["构造期连 Redis 全量读 value"]
    Connect --> Cut["按 dataFormat 切成行"]
    Cut --> Result["包成 Linq4j 游标逐行产出 ResultSet"]
```

和前两篇对照着看这条链，重点全在**时机**：
- **校验期调 `getRowType`**：此时**根本不连 Redis**，只是读 model 里 `fields` 声明出的列名/类型。所以哪怕 Redis 挂了，`SELECT` 的列校验也能先过——元数据是「声明」出来的，不是「探测」出来的。
- **执行期才连 Redis**：物理计划里的 `EnumerableTableScan(table=[[test, students_csv]])` 执行时，才 `new RedisEnumerator`，在**构造的那一刻**就把全表 value 拉回来切成行。

**与 CSV 链路的最大区别**就在「读多少、何时读」：CSV 是执行期逐行 `moveNext` 边读边吐（流式，内存占用恒定）；Redis 是**执行期一开始就全量载入**（`read()` 读完再包游标），行数和 value 大小直接决定内存峰值。这也是把过滤下推看得格外重要的根因——见复盘。

## 8. 踩坑集中复盘

把本篇最容易咬人的点集中放这里，现象 → 原因 → 解法：

1. **`KEYS` 全库扫描是生产大忌**
   - *现象*：`STRING` 类型的表，数据一多查询就变慢，甚至整个 Redis 卡顿。
   - *原因*：`RedisDataProcess.read()` 对 STRING 走的是 `jedis.keys(tableName)`，`KEYS` 是 O(N) 阻塞命令，会扫描**整个 keyspace**。
   - *解法*：改用 `SCAN` 增量游标遍历；或干脆把「一张表」设计成一个 LIST/SET/HASH（`LRANGE/SMEMBERS/HVALS` 只扫单个 key），避免全局模式匹配。

2. **所有列被推断成 VARCHAR**
   - *现象*：`int` 列做 `SUM`/`> 100` 时行为不对，结果像在做字符串比较。
   - *原因*：`RedisTable.getRowType` 用 `createJavaType(typeName.getClass())`，取的是「类型名**字符串**」的 Java 类（永远 `String`）。
   - *解法*：像 CSV 篇 `getRelDataType` 那样，按 `field.get("type")` 的文本 `switch` 到 `INTEGER/BIGINT/DECIMAL/DATE`，再 `createSqlType(...)`。

3. **csv 的列数必须严格对齐**
   - *现象*：某条 value 少一个冒号，查询直接抛 `AssertionError` 或数组越界。
   - *原因*：`parseCsv` 里 `assert values.length == arr.length`，切出来的段数必须等于声明列数。
   - *解法*：保证 value 与 `fields` 声明同构；或把不定长字段放最后一列并自行容错。

4. **空密码要转 null**
   - *现象*：model 里 `"password": ""`，连接时报 auth 相关错误。
   - *原因*：Jedis 传空串会触发 `AUTH`。`RedisJedisManager.createConsumer` 已把空串转 `null`，但你若自改要注意。

5. **Lex 与标识符大小写**
   - *现象*：明明 model 里有 `students_csv`，查询却报找不到表。
   - *原因*：入口用了 `lex=java`（大小写**敏感**），`select * from test.students_csv` 必须和声明的表名**逐字符一致**；若换 `lex=MYSQL` 且表名小写，又可能因隐式大写而找不到。
   - *解法*：延续系列 1 的经验——要么全大写声明 + `lex=MYSQL`，要么严格保持大小写与 Lex 规则一致。

6. **`Enumerator` 是「全量载入」不是「流式」**
   - *现象*：查一张百万条 value 的表，JVM 内存瞬间被打爆。
   - *原因*：`RedisEnumerator` 在构造期 `read()` 把全部行收进 `List<Object[]>`。
   - *解法*：若要流式，应在 `moveNext` 里配合 `SCAN` 分批拉取（工程量接近 CSV 篇的游标）；更根本的是**下推过滤**——见下条。

7. **过滤下推：为什么在 KV 源上从「可选优化」变成「必做」**
   - 系列 1、2 里 `FilterableTable` 是「锦上添花」：内存表/CSV 反正都在本地，全扫代价可控。但 Redis 的 `scan` 是**跨网络全量拉取**，`SELECT ... WHERE id = '1001'` 若不下推，会把整张表几十万个 value 全 `GET` 回 Calcite 再过滤，网络和内存都是灾难。
   - **理想做法**：让 `RedisTable` 实现 `FilterableTable`（甚至 `TranslatableTable`），把等值条件翻译成 Redis 的**直接 key 访问**（`GET id:1001`）或 `SCAN MATCH` 前缀，只回吐命中的行。本篇的示例为保持简单只做到 `ScannableTable`，**但这正是你把它用于生产前必须补的一课**。

## 9. 小结与系列回顾

**本篇要点**：
- Redis Adapter 的核心是「**把 KV 造成表**」：SchemaFactory 携带**连接参数**，表**在 model 里显式声明**，`getRowType` 由 `fields` 声明推出，value 经 **数据类型（string/list/set/zset/hash）× 编码格式（raw/csv/json）** 两级分发切成行。
- `RedisEnumerator` 是**全量载入**（`read()` 读成 `List<Object[]>` 再 `Linq4j.enumerator` 包游标），与 CSV 的流式懒读相反——这带来便利（复用内存表游标），也带来内存与下推的隐患。
- `getRowType` 不连 Redis（读声明），`scan` 才连；`KEYS` 全扫、列被推断成 VARCHAR、缺 `FilterableTable` 下推，是这套「教学版」实现最该警惕的三处。
- 跨源 JOIN（`MySQLRedisExample`）让 Redis 篇回扣了系列 1 的「联邦查询」承诺：**MySQL 权威数据 × Redis 实时数据，Calcite 一条 SQL 缝合**。

**三部曲回顾**——同一件事「把数据源变成 SQL 表」，三篇由浅入深：

| | 系列 1 内存表 | 系列 2 CSV | 系列 3 Redis |
|---|---|---|---|
| 装配方式 | 命令式 `root.add` | 声明式 model + SchemaFactory | 声明式 model + 连接参数 + per-table factory |
| 元数据来源 | 代码写死 | 解析文件头 | model 的 fields 声明 |
| 数据读取 | `Linq4j.enumerator` 现成 | **自己写流式 `Enumerator`** | 全量拉取后包游标 |
| 新学的核心 | `getRowType` / `scan` 两问 | 声明装配 / 文本→类型 | KV→行 / 连接池 / 下推必要性 |

三篇走下来，你手里已经有了「**接入一个异构数据源**」的完整心智模型。往后无论接 MongoDB、ES 还是自研存储，套路都是这一套：`SchemaFactory` 建 Schema → `AbstractSchema.getTableMap` 定表 → `Table.getRowType` 定列 → `scan/FilterableTable` 吐数据。

**验收自测**：
1. 为什么 Redis 篇的表必须在 `model.json` 里显式声明，而 CSV 篇可以扫目录自动发现？
2. `dataFormat` 的 `raw/csv/json` 分别在什么场景下用？`mapping` 字段在 csv 和 json 下的含义有何不同？
3. `RedisEnumerator` 用「全量载入再包游标」和 CSV 的「流式 `moveNext`」各有什么利弊？数据量大时你倾向哪种？
4. 系列 1 说「过滤下推是后续优化」，为什么到了 Redis 篇它从可选变成必做？该实现哪个接口？

**下一步**：实战三部曲到这里收官。想继续深挖原理，回到「深入理解 Apache Calcite」理论系列——尤其《系列 6：Schema 与 Adapter 体系》《系列 6+：Schema 的六种装配姿势与选型》把本篇的装配姿势放进全景里对比；《系列 7/8》讲规则与代价优化，正是让本篇「下推」真正落地的引擎。

---

> 本篇配套源码见工程 `com.calcite.example.adapter.redis` 包：`RedisSchemaFactory`、`RedisTableFactory`、`RedisSchema`、`RedisTable`、`RedisEnumerator`、`RedisJedisManager`、`RedisDataProcess`、`RedisDataFormat`、`RedisDataType`、`RedisConfig`、`RedisTableField`，入口 `RedisSQLExample` / `MySQLRedisExample`，及 `resources/redis/*.json`。*代码已于 Calcite 1.42.0 + JDK 17 编译校验；运行需本地部署 Redis。*
