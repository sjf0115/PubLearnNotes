# Calcite 实战系列 2：CSV Adapter 实现 SQL 查询 CSV 文件

> **本篇定位**：「Calcite 实战入门」系列第二篇。系列难度递进——**内存表 → CSV 表 → Redis 表**，始终复用同一套电商数据集。上一篇《系列 1：内存表》把噪音全去掉，只留下 `getRowType` / `scan` 两个核心问题；本篇把数据从内存搬到文件，你会第一次看到 **声明式装配（`model.json` + `SchemaFactory`）**、**从文件头解析元数据**、以及 **亲手实现一个 `Enumerator` 逐行读文件**——这些正是内存表替你省掉的活儿。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **运行环境**：JDK 17 | **配套工程**：`com.calcite.example.adapter.csv`
> **实测承诺**：本篇所有代码与输出，均在 Calcite 1.42.0 + JDK 17 环境编译运行通过，且与内存表篇跑出**完全相同**的聚合结果。

---

## 1. 承上启下：CSV 比内存表多了哪三件事

内存表篇我们得到的结论是——接任何数据源都绕不开两个问题：**这张表长什么样（`getRowType`）**、**数据怎么一行行吐出来（`scan`）**。内存表里，列定义是代码写死的数组，数据是现成的 `List<Object[]>`，所以两个方法都短得离谱。把数据换成磁盘上的 CSV 文件，同样两个问题，难度立刻上了三个台阶：

| 维度 | 内存表（系列 1） | CSV 表（本篇） |
|---|---|---|
| 表从哪来 | 代码里 `new` 出 Schema 直接挂载 | `model.json` 声明 + `SchemaFactory` 反射创建 |
| 元数据（列/类型） | 硬编码的 `String[]` / `SqlTypeName[]` | **解析 CSV 文件头** `ID:int,NAME:string` |
| 数据怎么吐 | `Linq4j.enumerator(rows)` 一行搞定 | **自己实现 `Enumerator`** 逐行读文件 + 转类型 |
| 文本→对象 | 不存在（已是对象） | `RowConverter` 按列类型解析 |

本篇就围绕这三件事展开：**怎么用配置文件把 CSV 目录接进来、怎么从文件头还原表结构、怎么手写游标把文本行变成 Calcite 能消费的数据**。

## 2. 数据与元数据约定

沿用系列 1 的三张电商表（USERS / PRODUCTS / ORDERS），字段名、类型、数据完全一致，方便你和内存表横向对比。差别在于——现在数据落成了三个 CSV 文件，放在 `resources/ecommerce/` 目录下。Calcite 本身不知道一个 `.csv` 文件有哪些列、什么类型，所以我们约定：**每个 CSV 文件的第一行是元数据行，格式为 `字段名:字段类型,...`**（类似 Excel 表头），三个文件分别是：
```
# USERS.csv
ID:int,NAME:string,REGION:string,TENANT_ID:int
1,"张三","华东",100
2,"李四","华北",100
3,"王五","华南",200

# PRODUCTS.csv
ID:int,TITLE:string,CATEGORY:string,PRICE:decimal
10,"机械键盘","外设",399.00
11,"显示器","外设",1299.00
12,"咖啡豆","食品",89.00

# ORDERS.csv
ID:int,USER_ID:int,PRODUCT_ID:int,AMOUNT:decimal,ORDER_DATE:date,TENANT_ID:int
1000,1,10,399.00,2026-12-01,100
1001,1,12,178.00,2026-12-02,100
1002,2,11,1299.00,2026-12-03,100
1003,3,10,798.00,2026-12-04,200
```

两个关键约定：
- **表名 = 文件名**：`USERS.csv` → 表 `USERS`，`PRODUCTS.csv` → 表 `PRODUCTS`，`ORDERS.csv` → 表 `ORDERS`（由 Schema 扫描目录自动得到，见 5.2）；
- **列名与类型 = 文件头**：类型是自定义的简写 `int/string/long/float/double/decimal/date/char`，映射到 SQL 类型的活儿在 Table 里做（见 5.3）。

## 3. 环境准备

```xml
<!-- Calcite 核心 -->
<dependency>
    <groupId>org.apache.calcite</groupId>
    <artifactId>calcite-core</artifactId>
    <version>1.42.0</version>
</dependency>

<!-- CSV 解析：本示例用 opencsv 的 CSVReader -->
<dependency>
    <groupId>au.com.bytecode</groupId>
    <artifactId>opencsv</artifactId>
</dependency>
```

> `au.com.bytecode:opencsv` 是老版 opencsv（官方 CSV 示例沿用它），你也可以换成 `com.opencsv` 或任意 CSV 库，只影响 `CSVReader` 的读法，不影响 Calcite 接入结构。

## 4. 整体装配链路

先把「一条 SQL 打到 CSV 文件上，中间经过哪些角色」画清楚，后面逐段拆解就不迷路：
```mermaid
graph TB
    Model["model.json 配置"] --> Factory["SimpleCsvSchemaFactory 工厂"]
    Factory --> Schema["SimpleCsvSchema 扫描目录"]
    Schema --> Table["每个 CSV 文件一个 SimpleCsvTable"]
    Table --> RowType["getRowType 解析文件头得列与类型"]
    Table --> Scan["scan 返回 Enumerable"]
    Scan --> Enum["SimpleCsvEnumerator 逐行读文件"]
    Enum --> Conv["SimpleRowConverter 文本转类型"]
```

对比内存表篇：**多出来的是最左边三个节点（model.json / Factory / Schema 扫描）**，以及 `scan` 之下不再是一句 `Linq4j.enumerator`，而是 **要自己实现的 `Enumerator` + `RowConverter`**。

## 5. 核心实现

CSV Adapter 由六个类组成，职责单一、层层递进：

| 类 | 角色 | 对应 Calcite 接口 |
|---|---|---|
| `SimpleCsvSchemaFactory` | 按 operand 造 Schema | `SchemaFactory` |
| `SimpleCsvSchema` | 扫描目录、注册每张 CSV 表 | `AbstractSchema` |
| `SimpleCsvTable` | 一张表：文件头→rowType、scan→游标 | `AbstractTable` + `ScannableTable` |
| `SimpleCsvEnumerator` | 逐行读文件的游标 | `Enumerator` |
| `SimpleRowConverter` | 一行字符串→一行对象 | 继承 `AbstractRowConverter` |
| `ecommerce_model.json` | 声明式装配入口 | — |

### 5.1 声明式装配：model.json + SchemaFactory

内存表是「代码里 `root.add(...)` 命令式挂载」；CSV 走的是 **声明式**——用一份 JSON 描述 Schema，Calcite 启动时反射出工厂来创建它：
```json
{
  "version": "1.0",
  "defaultSchema": "SHOP",
  "schemas": [
    {
      "name": "SHOP",
      "type": "custom",
      "factory": "com.calcite.example.adapter.csv.SimpleCsvSchemaFactory",
      "operand": {
        "directory": "."
      }
    }
  ]
}
```
> `resources/ecommerce/model.json`

在分析 model 配置文件之前，先了解几个重要的概念：
- `Schema`：是 Table 和 Function 的命名空间，是一个可嵌套的结构。Schema 还可以有 subSchema，理论上可以无限嵌套。Schema 可以理解成传统关系型数据库中的 Database，Database 下面还有 Table。在 Calcite 中，顶层的 Schema 是 root，自定义的 Schema 是 root 的 subSchema，同时还可以设置 defaultSchema，类似传统关系型数据库中的默认数据库。
- `Table`：就是数据库中的表。在 Table 中描述了字段名以及相应的类型、表的统计信息，例如表有多少条记录等等。

默认情况下，数据模型的配置文件使用 JSON 文件格式存储的。配置文件描述了有多少个 Schema、每个 Schema 是如何创建的以及默认的 Schema 是什么：
- defaultSchema 属性设置默认数据库名，连接后未限定的表名都在 `SHOP` 下找；
- schemas 是数组类型，每一项代表一个 Schema 描述信息
  - name：定义了 Schema 的名称，在这命名为 `SHOP`（相当于 Database 名）。
  - type：由于类型是我们自己定义的，因此类型为 `custom`。自定义类型，需要一个 `factory` 来创建它。
  - factory：`SchemaFactory` 实现类的全限定名，表示创建 Schema 的工厂类，在这设置 CSV 文件的 Schema 工厂类路径为 `com.calcite.example.adapter.csv.SimpleCsvSchemaFactory`。
  - operand：传给工厂的自定义参数，这里是 CSV 所在目录 `.`，即 `model.json` 文件所在的目录 `resources/ecommerce/`。

> 这样 Calcite 就可以知道这些 CSV 文件长什么样子，要用什么方式去调用、解析。

工厂类只做一件事——把 `operand` 翻译成目录，再 `new` 出 Schema：
```java
public class SimpleCsvSchemaFactory implements SchemaFactory {
    // 单例模式
    public static final SimpleCsvSchemaFactory INSTANCE = new SimpleCsvSchemaFactory();
    private SimpleCsvSchemaFactory() {}

    @Override
    public Schema create(SchemaPlus parentSchema, String name, Map<String, Object> operand) {
        // 自定义参数：csv 路径
        final String directory = (String) operand.get("directory");
        // CSV 文件
        final File base = (File) operand.get(ModelHandler.ExtraOperand.BASE_DIRECTORY.camelName);
        File directoryFile = new File(directory);
        if (base != null && !directoryFile.isAbsolute()) {
            directoryFile = new File(base, directory);
        }
        // 创建 CsvSchema
        return new SimpleCsvSchema(directoryFile);
    }
}
```

`create` 三个入参：
- `parentSchema`：父 Schema（一般是 root）；
- `name`：model 里定义的 Schema 名（这里是 `SHOP`）；
- `operand`：model 里那段 `{"directory": "."}`，以 Map 传入。

> **一个易被忽略的健壮性设计**：`BASE_DIRECTORY` 是 Calcite 额外塞进 `operand` 的隐藏项，表示 model 文件所在目录。用它把相对目录拼成绝对路径，这样无论你从哪个工作目录启动程序，CSV 目录都能被正确定位。

### 5.2 SimpleCsvSchema：扫描目录，一文件一表

工厂只是把目录传进来，真正「有哪些表」由 Schema 决定。这里仍是系列 1 的标准姿势——继承 `AbstractSchema`、重写 `getTableMap()`，只不过表不再是硬编码，而是 **扫目录动态生成**：
```java
public class SimpleCsvSchema extends AbstractSchema {
    private final File directoryFile;

    public SimpleCsvSchema(File directoryFile) {
        super();
        this.directoryFile = directoryFile;
    }

    @Override
    protected Map<String, Table> getTableMap() {
        // 寻找指定目录下以 .csv 结尾的文件
        final Source baseSource = Sources.of(directoryFile);
        File[] files = directoryFile.listFiles((dir, name) -> {
            return name.endsWith(".csv");
        });
        if (files == null) {
            System.out.println("directory " + directoryFile + " not found");
            files = new File[0];
        }
        // 文件与 Table 映射
        final ImmutableMap.Builder<String, Table> builder = ImmutableMap.builder();
        for (File file : files) {
            Source source = Sources.of(file);
            final Source csvSource = source.trimOrNull(".csv");
            if (csvSource == null) {
                continue;
            }
            // 根据文件创建对应的 Table
            final Table table = new SimpleCsvTable(source);
            String tableName = csvSource.relative(baseSource).path();
            builder.put(tableName, table);
        }
        return builder.build();
    }
}
```

核心的逻辑就是 getTableMap 方法，用于创建出 Table 表。它会扫描指定路径下所有以 `.csv` 结尾的文件，将每个 CSV 文件映射成 Table 对象，最终以 map 形式返回(其中键为 CSV 文件路径，值为 Table 对象)：
- `listFiles((dir, name) -> name.endsWith(".csv"))`：只挑 CSV 文件，有多少个 `.csv` 就有多少张表——**表名不再是写死的，而是文件名的集合**；
- `source.trimOrNull(".csv")` 去掉扩展名，`relative(baseSource).path()` 得到相对目录的路径作为表名。对直接放在目录下的文件，表名就是去掉 `.csv` 的文件名（`USERS`、`PRODUCTS`、`ORDERS`）；
- 每个文件 `new SimpleCsvTable(source)`，塞进 `Map<表名, Table>` 返回。

> 对比内存表 4.2：那里 `getTableMap()` 直接返回 `ImmutableMap.of("USERS", ..., "PRODUCTS", ...)` 写死三张；这里是 **遍历目录动态填 Map**。同一个契约，两种喂法——这就是「静态内存源」与「动态文件源」的本质差异。

### 5.3 SimpleCsvTable：从文件头解析 rowType

一张 CSV 表怎么「知道自己长什么样」？靠解析文件头那一行。`SimpleCsvTable` 依旧继承 `AbstractTable` 实现 `ScannableTable`：
```java
public class SimpleCsvTable extends AbstractTable implements ScannableTable {
    protected final Source source;
    protected final @Nullable RelProtoDataType protoRowType;
    private @Nullable RelDataType rowType;   // 缓存，避免重复解析文件头

    SimpleCsvTable(Source source) {
        this.source = source;
        this.protoRowType = null;
    }

    @Override
    public RelDataType getRowType(RelDataTypeFactory typeFactory) {
        if (protoRowType != null) {
            return protoRowType.apply(typeFactory);
        }
        if (rowType == null) {                        // 懒加载 + 缓存
            rowType = getRelDataType((JavaTypeFactory) typeFactory, source);
        }
        return rowType;
    }

    @Override
    public Enumerable<@Nullable Object[]> scan(DataContext root) {
        // 拿到列类型，供逐行转换用
        JavaTypeFactory typeFactory = root.getTypeFactory();
        RelDataType rowType = getRelDataType(typeFactory, source);
        List<RelDataType> fieldTypes = rowType.getFieldList().stream()
                .map(RelDataTypeField::getType)
                .collect(Collectors.toList());
        final AtomicBoolean cancelFlag = DataContext.Variable.CANCEL_FLAG.get(root);
        return new AbstractEnumerable<@Nullable Object[]>() {
            @Override
            public Enumerator<@Nullable Object[]> enumerator() {
                return new SimpleCsvEnumerator<>(source, cancelFlag, fieldTypes); // 关键：自己写的游标
            }
        };
    }
}
```

**为什么 `getRowType` 要缓存 `rowType`？** 因为解析文件头要真的打开文件读一行，属于 IO 操作。校验阶段 Calcite 可能多次询问 rowType，缓存后只读一次。这也呼应系列 1 提到的「`AbstractSchema` 会缓存 `getTableMap()`」——Calcite 里这类元数据访问普遍是「算一次就 memoize」的。`getRelDataType` 是把文件头翻译成 SQL 类型的核心：
```java
private RelDataType getRelDataType(JavaTypeFactory typeFactory, Source source) {
    final List<RelDataType> types = new ArrayList<>();
    final List<String> names = new ArrayList<>();
    // 读取 Csv 文件头: 字段以及字段数据类型 格式例如 ID:int,NAME:string
    String[] fields = getCsvDataType(source);
    if (fields == null) {
        fields = new String[]{"EmptyFileHasNoColumns:boolean"};
    }
    for (String field : fields) {
        final String fieldName, fieldType;
        final RelDataType fieldSqlType;
        final int colon = field.indexOf(':');
        if (colon >= 0) {
            // 格式例如 ID:int,NAME:string
            // 字段名称
            fieldName = field.substring(0, colon);
            // 字段类型
            fieldType = field.substring(colon + 1).toLowerCase();
            // 文件头数据类型转换为 SQL 数据类型
            switch (fieldType) {
                case "string":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.VARCHAR);
                    break;
                case "char":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.CHAR);
                    break;
                case "int":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.INTEGER);
                    break;
                case "long":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.BIGINT);
                    break;
                case "float":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.REAL);
                    break;
                case "double":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.DOUBLE);
                    break;
                case "decimal":
                    // DECIMAL 需要指定精度与标度，否则默认标度为 0 会丢失小数位
                    fieldSqlType = typeFactory.createTypeWithNullability(typeFactory.createSqlType(SqlTypeName.DECIMAL, 10, 2), true);
                    break;
                case "date":
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.DATE);
                    break;
                default:
                    LOG.warn("Found unknown type: {} in file: {} for column: {}. Will assume the type of column is string.",
                            fieldType, source.path(), fieldName);
                    fieldSqlType = toNullableRelDataType(typeFactory, SqlTypeName.VARCHAR);
                    break;
            }
        } else {
            // 没有指定数据类型 格式例如 ID,NAME
            fieldName = field;
            fieldSqlType = typeFactory.createSqlType(SqlTypeName.VARCHAR);
        }
        names.add(fieldName);
        types.add(fieldSqlType);
    }
    if (names.isEmpty()) {
        names.add("line");
        types.add(typeFactory.createSqlType(SqlTypeName.VARCHAR));
    }
    return typeFactory.createStructType(Pair.zip(names, types));
}
```

和内存表 `getRowType` 的本质区别一目了然：内存表是「你告诉 Calcite 类型」，CSV 是「你 **从文本里读出** 类型再告诉 Calcite」。`getCsvDataType` 就是用 `CSVReader` 读第一行：
```java
// 获取 Csv 文件头中获取字段以及字段类型(需要在Csv文件中自定义)
private String[] getCsvDataType(Source source) {
    Objects.requireNonNull(source, "source");
    String[] fields = null;
    try (CSVReader reader = new CSVReader(source.reader())) {
        fields = reader.readNext();   // 第一行 = 元数据行
    } catch (IOException e) {
        e.printStackTrace();
    }
    return fields;
}
```

> **注意**：这里 `case "decimal"` 用的是 `createSqlType(DECIMAL, 10, 2)` 显式给了 `(精度=10, 标度=2)`。如果写 `createSqlType(DECIMAL)` 默认标度是 0，`399.00` 会变成 `399`，最后 `SUM` 出来就没有两位小数了。

### 5.4 SimpleCsvEnumerator：亲手实现游标

内存表篇里，`scan` 只需一句 `Linq4j.enumerator(rows)`，因为数据已是对象集合。**CSV 没这么幸运**——数据在磁盘上是一行行文本，你必须自己把「打开文件 → 跳表头 → 读一行 → 转类型 → 交给上层」这套游标逻辑写出来。这就是系列 1 结尾预告的那个时刻。`Enumerator` 是 linq4j 风格的迭代器，和 `Iterator` 最大的区别是「移动」和「取值」分离：
```java
public interface Enumerator<T> extends AutoCloseable {
    T current();        // 取当前行，不移动游标
    boolean moveNext(); // 移到下一行，成功返回 true
    void reset();       // 复位
    void close();       // 释放资源
}

public class SimpleCsvEnumerator<E> implements Enumerator<E> {

    private static final Logger LOG = LoggerFactory.getLogger(SimpleCsvEnumerator.class);
    // 用于读取 CSV 文件
    private final CSVReader reader;
    private final AtomicBoolean cancelFlag;
    private final AbstractRowConverter<E> rowConverter;
    private @Nullable E current;


    public SimpleCsvEnumerator(Source source, AtomicBoolean cancelFlag, List<RelDataType> fieldTypes) {
        this.cancelFlag = cancelFlag;
        this.rowConverter = (AbstractRowConverter<E>) converter(fieldTypes);
        try {
            this.reader = new CSVReader(source.reader());
            this.reader.readNext();
        } catch (IOException e) {
            throw new RuntimeException(e);
        }
    }

    @Override
    public E current() {
        return castNonNull(current);
    }

    @Override
    public boolean moveNext() {
        try {
            outer:
            for (;;) {
                if (cancelFlag.get()) {
                    return false;
                }
                // 读取一行记录
                final String[] row = reader.readNext();
                if (row == null) {
                    current = null;
                    reader.close();
                    return false;
                }
                // 读取出来的都是 String 需要转换为对应的数据类型
                current = rowConverter.convertRow(row);
                return true;
            }
        } catch (IOException e) {
            throw new RuntimeException(e);
        }
    }

    @Override
    public void reset() {
        throw new UnsupportedOperationException();
    }

    @Override
    public void close() {
        try {
            reader.close();
        } catch (IOException e) {
            throw new RuntimeException("Error closing CSV reader", e);
        }
    }

    private static AbstractRowConverter<?> converter(List<RelDataType> fieldTypes) {
        return new SimpleRowConverter(fieldTypes);
    }
}
```

三个设计点值得深挖：
- **构造函数里 `readNext()` 跳过表头**：`getRowType` 已经用文件头定义了列，这里游标要的是数据行。若忘了跳，第一条「数据」就会是那行 `ID:int,...`，直接类型转换报错。
- **`moveNext()` 才是干活的地方**：每调一次读一行；`reader.readNext()` 返回 `null` 表示读完了（返回 `false` 让上层结束）。返回 `true` 时把转换好的行存进 `current`，`current()` 只负责把它交出去、**不动游标**——这正是 `Enumerator` 与 `Iterator` 的分野。
- **`cancelFlag` 协作式取消**：查询可能被上层中断（超时、主动 cancel）。每轮 `moveNext` 先检查 `cancelFlag.get()`，为真就及时收尾返回 `false`，避免白读整个文件。这是「真·IO 数据源」必须考虑、而内存表（数据已在内存）不需要操心的东西。
- **`reset()` 抛 `UnsupportedOperationException`**：文件流没法「倒带」重新读。Calcite 若要重扫，会重新调用 `scan().enumerator()` 拿一个全新游标，而不是复用旧游标 reset。

### 5.5 SimpleRowConverter：文本 → 类型

游标读到的每行都是 `String[]`，必须按列类型转成 Calcite 认识的 Java 对象：
```java
public class SimpleRowConverter extends AbstractRowConverter<@Nullable Object[]> {
    private final List<RelDataType> fieldTypes;

    public SimpleRowConverter(List<RelDataType> fieldTypes) {
        this.fieldTypes = fieldTypes;
    }

    @Override
    public @Nullable Object[] convertRow(@Nullable String[] rows) {
        final @Nullable Object[] objects = new Object[fieldTypes.size()];
        for (int i = 0; i < fieldTypes.size(); i++) {
            objects[i] = convert(fieldTypes.get(i), rows[i]);
        }
        return objects;
    }
}
```
`SimpleRowConverter` 逐列调用父类的 `convert`。父类的 `convert` 按 `SqlTypeName` 分派，其中 **最该记住的是 DECIMAL 和 DATE**（正是系列 1 那张「内部类型表示约定」表在 CSV 侧的落地）：
```java
protected @Nullable Object convert(@Nullable RelDataType fieldType, @Nullable String string) {
    if (fieldType == null || string == null) {
        return string;
    }
    switch (fieldType.getSqlTypeName()) {
        case BOOLEAN:  return string.length() == 0 ? null : Boolean.parseBoolean(string);
        case INTEGER:  return string.length() == 0 ? null : Integer.parseInt(string);
        case BIGINT:   return string.length() == 0 ? null : Long.parseLong(string);
        case FLOAT:    return string.length() == 0 ? null : Float.parseFloat(string);
        case DOUBLE:   return string.length() == 0 ? null : Double.parseDouble(string);
        case DECIMAL:
            // Calcite 内部 DECIMAL 用 BigDecimal，不是 Double
            return string.length() == 0 ? null : new BigDecimal(string);
        case DATE:
            // Calcite 内部 DATE 用 int(epoch day)：距 1970-01-01 的天数
            return string.length() == 0 ? null : (int) LocalDate.parse(string).toEpochDay();
        case VARCHAR:
        default:       return string;   // 空串按原样返回
    }
}
```

对照系列 1 的结论：
- 内存表里 `AMOUNT` 我们直接放 `new BigDecimal("399.00")`；CSV 里则是把文本 `"399.00"` **解析成** `new BigDecimal(...)`——殊途同归，Calcite 内部都要求 DECIMAL 是 `BigDecimal`；
- 内存表里 `ORDER_DATE` 放的是 `(int) LocalDate.of(2026,12,1).toEpochDay()`；CSV 里则是把 `"2026-12-01"` **先 parse 再 toEpochDay** 转成 int。要是偷懒 `return string`（不转），`ORDER_DATE` 列在需要按天比较/函数计算时就会在执行期 `ClassCastException`。

## 6. 运行验证

有了 `model.json`，跑查询就不用再手动 `root.add(...)`——Calcite 启动时按 model 自动装配。用 `lex=MYSQL`（大小写宽松，呼应系列 1「全大写最省心」），SQL 与系列 1 一字不差：
```java
public class CsvEcommerceExample {
    public static void main(String[] args) throws Exception {
        Class.forName("org.apache.calcite.jdbc.Driver");
        Properties info = new Properties();
        info.setProperty("lex", "MYSQL");
        info.setProperty("model", getModelPath("ecommerce/model.json"));
        try (Connection connection = DriverManager.getConnection("jdbc:calcite:", info)) {
            String sql = """
                    SELECT p.CATEGORY, SUM(o.AMOUNT) AS TOTAL
                    FROM ORDERS o
                    JOIN PRODUCTS p
                    ON o.PRODUCT_ID = p.ID
                    GROUP BY p.CATEGORY ORDER BY TOTAL DESC
                    """;
            Statement statement = connection.createStatement();
            ResultSet rs = statement.executeQuery(sql);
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

    // 获取模型文件路径
    private static String getModelPath(String model) {
        Source source = Sources.of(CsvEcommerceExample.class.getResource("/" + model));
        return source.file().getAbsolutePath();
    }
}
```

因为 `defaultSchema=SHOP`，SQL 里 `FROM ORDERS` 会自动解析到 `SHOP.ORDERS`，无需 `setSchema`。**实测输出**（Calcite 1.42.0 + JDK 17）：
```
CATEGORY=外设, TOTAL=2496.00
CATEGORY=食品, TOTAL=178.00
```

**这与系列 1 内存表的输出分毫不差。** 数据从 JVM 里的 `List<Object[]>` 换成了磁盘上的三个 CSV 文件，聚合逻辑、结果、连 `TOTAL` 的两位小数都完全一致——差别全被 Calcite 上层算子和我们这套 Adapter 吸收了。这正是「把任何数据源变成 SQL 表」这句话的实感。

## 7. 一条 SQL 在 CSV 上经历了什么

```mermaid
graph TB
    SQL["SQL 字符串"] --> Parse["解析成 SqlNode"]
    Parse --> Validate["校验 getRowType 读文件头拿列与类型"]
    Validate --> Rel["转成 RelNode 逻辑计划"]
    Rel --> Opt["优化 生成 EnumerableTableScan"]
    Opt --> Exec["执行 调 scan 得 Enumerator"]
    Exec --> Read["moveNext 逐行读文件 + RowConverter 转类型"]
    Read --> Result["逐行产出 ResultSet"]
```

- **校验期调 `getRowType`**：此时只**读了文件头那一行**，拿到列名和类型，确认 `o.AMOUNT`、`p.CATEGORY` 合法——**数据行一行都没读**；
- **执行期调 `scan`**：物理计划里是 `EnumerableTableScan(table=[[SHOP, ORDERS]])`，执行时才 `new SimpleCsvEnumerator`，`moveNext` 一行行把文本读出来、`RowConverter` 转成对象，喂给上层 Join / Aggregate / Sort。

与内存表唯一的链路差异就在最后一步：内存表用现成的 `Linq4j.enumerator`，CSV 用**你自己写的游标**。JOIN、聚合、排序照样全部发生在 Calcite 侧——`SimpleCsvTable` 只实现了 `ScannableTable`，只提供「扫全表」。

## 8. 小结

- CSV Adapter = 内存表的两个核心问题（`getRowType`/`scan`）**外加三件事**：声明式 `model.json`+`SchemaFactory` 装配、从 **文件头解析元数据**、**自己实现 `Enumerator`** 逐行读文件。
- 装配链：`model.json` → `SimpleCsvSchemaFactory.create(operand)` → `SimpleCsvSchema.getTableMap`（扫目录一文件一表）→ `SimpleCsvTable` → `SimpleCsvEnumerator` → `SimpleRowConverter`。
- `Enumerator` 把「移动（`moveNext`）」和「取值（`current`）」拆开，靠 `cancelFlag` 协作取消、`close` 释放文件流、`reset` 不支持——这些都是真·IO 数据源才需要操心的。
- 系列 1 的类型约定在 CSV 侧变成 **解析责任**：文本 `"399.00"` → `BigDecimal`、`"2026-12-01"` → epoch-day int，且 DECIMAL 必须声明标度。
- **同一套数据、同一个查询，内存表与 CSV 跑出完全一致的 `外设=2496.00 / 食品=178.00`**——这就是 Adapter 抽象的威力。

**下一篇预告**：《Calcite 实战系列 3 / 使用 SQL 查询 Redis》——数据从文件换到 KV 存储。你会看到 `SchemaFactory` 如何携带连接参数、`Table` 如何把 Redis 的 key-value 映射成行、以及在 KV 这种「无法廉价全扫」的源上，**过滤下推（`FilterableTable`）为什么从『可选优化』变成『必做』**。

---

> 本篇代码与输出已于 Calcite 1.42.0 + JDK 17 实测通过，配套源码见 [com.calcite.example.adapter.csv](https://github.com/sjf0115/calcite-example/tree/main/calcite-core/src/main/java/com/calcite/example/adapter/csv) 包：`SimpleCsvSchemaFactory`、`SimpleCsvSchema`、`SimpleCsvTable`、`SimpleCsvEnumerator`、`SimpleRowConverter`、`AbstractRowConverter` 与入口 `CsvEcommerceExample`、`resources/ecommerce_model.json`、`resources/ecommerce/*.csv`。*
