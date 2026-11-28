# Auto Ontology 源码解析 02｜Catalog 摄取与多源连接器：把 10 种引擎压成一份 DataFrame 契约

> 系列第 2 篇。上一篇搭好了全局骨架，这一篇进入 Generate 阶段的第一站：元数据是怎么从五花八门的数据库里被抽出来、归一化、校验、再嵌入进 pgvector 的。核心看点有两个——`connectors/` 如何用一套"DataFrame 契约"抹平 10 种引擎的差异，以及 `catalog/` 的摄取流水线在哪些地方"故意失败"来保证语义层不出脏数据。

---

## 一、为什么连接器抽象是整套系统的地基

Auto Ontology 要连 10 种引擎：PostgreSQL、MySQL、Databricks、Snowflake、ClickHouse、Trino、Apache Kyuubi、HeavyDB、DuckDB、SQLite。这些引擎的差异极大——命名空间层级不同（两级 `schema.table` vs 三级 `catalog.schema.table`）、`information_schema` 的字段格式不同、有的能查历史 SQL 有的不能、有的支持语句超时有的驱动默认 900 秒才超时。

如果每个下游模块都要处理这些差异，代码会迅速腐化。所以 `connectors/base.py` 定义的抽象基类 `SQLDatabase` 做的第一件事，就是**把契约统一到 DataFrame 上**。它的类文档写得很直白：

> The contract is expressed entirely in terms of DataFrames with named columns rather than typed row objects, because the ingestion pipeline feeds them straight into pandas.

也就是说，连接器不返回"类型化的行对象"，而是返回**带约定列名的 pandas DataFrame**。为什么这么选？因为摄取流水线本来就要把元数据喂给 pandas 做归一化和批量处理，用 DataFrame 做接口能省掉一层转换。代价是契约靠"列名约定"而非类型系统来保证——所以基类特别强调：**每个方法的 docstring 都列出调用方依赖的列，缺列的连接器会在摄取时（而非导入时）失败**。

抽象方法一览（这就是每个连接器必须实现的"最小面"）：

| 方法 | 必需列 | 说明 |
| --- | --- | --- |
| `execute(sql, parameters)` | — | 执行 SQL 返回 DataFrame |
| `get_tables()` | `table_schema`, `table_name`（可选 `table_type`） | 不报 type 的默认按 `base table` 处理 |
| `get_columns()` | `table_schema`, `table_name`, `column_name`, `data_type`, `is_nullable` | 见下方"布尔陷阱" |
| `get_queries(hours=24)` | `end_time`, `query_text` | 无历史则返回带这两列的空表 |
| `get_views()` | `table_schema`, `table_name`, `view_definition` | |
| `get_pks()` | `table_schema`, `table_name`, `column_name`, `ordinal_position` | |
| `get_fks()` | `...`, `referenced_schema/table/column` | |
| `dialect`（property） | — | 必须是 sqlglot 认识的方言名 |
| `database_name`（property） | — | 问答路由靠它 |

> 【配图位 1】连接器契约：10 种引擎 → `SQLDatabase` ABC → 统一的 DataFrame 输出，下游 catalog 只面对一种形状。

---

## 二、三个"魔鬼在细节"的契约点

读源码时，最值得停下来的是那些**用注释反复强调、一旦搞错就静默出错**的地方。基类里有三处这样的设计。

### 1. `is_nullable` 必须是布尔，不能是 `'YES'/'NO'`

`get_columns()` 的 docstring 专门警告：

> `is_nullable` must be a **boolean**, not the `'YES'`/`'NO'` text that `information_schema` reports ... Both strings are truthy, so a connector that leaks them makes every column read as nullable.

这是个极隐蔽的坑：`information_schema` 返回的 `'YES'/'NO'` 字符串**在 Python 里都是真值**（非空字符串），如果连接器直接把原始文本透传，那么"每一列都会被当成可空"。正确做法是在 SQL 查询里就转（`is_nullable = 'YES'`）或在驱动循环里转。而"缺失或 null"被定义为"无法判定"，catalog 存 NULL，调用方按可空处理。

### 2. `qualify()`：三级命名空间必须重写，否则探测静默失败

`qualify(schema, table)` 默认返回两级 `schema.table`，基类把它做成**具体方法而非抽象方法**——因为对"连接即绑定某个 database"的引擎，两级默认是对的。但对 Kyuubi、Trino、Databricks 这种三级命名空间引擎，**必须重写以补上绑定的 catalog**，否则：

> a bare `schema.table` resolves against the session's default catalog, where the tables do not exist, and every profiling probe fails with TABLE_OR_VIEW_NOT_FOUND -- **silently**, since the caller treats a failed probe as "no profile available".

"静默"两个字是关键——探测失败的表会被当成"没有 profile"，于是采样、distinct 值这些每表 pass 的输入全都悄悄丢失，本体质量下降却没有任何报错。基类还特意提醒：**不要在调用点用 `database_name` 自己拼限定名**，因为它在那三个连接器上指 catalog、在其余连接器上指 database，语义不一致；限定规则属于连接器自己。

### 3. `StatementTimeout`：区分"引擎自己的超时"和"调用方的超时"

`supports_statement_timeout` 这个类属性决定 `execute(timeout_s=...)` 的超时上限是否"可自由施加"。注释解释了为什么"有 timeout_s 参数还不够"：Databricks 有这个参数，但在它上面遵守超时意味着**每条语句都开一个新 session**，在摄取时开销远大于超时本身省下的时间，所以 Databricks 干脆不设这个 flag。

更精妙的是 `_OWN_CAP_FRACTION = 0.9` 这个阈值。当一个语句在远小于调用方上限（不到 90%）时就被取消，说明**这不是调用方的上限触发的，而是引擎自己有个更低的 warehouse/account 级超时**。这时错误信息会明确告诉用户："去调数据库或 warehouse 上的限制，调 Agent Settings 里的没用"。这种"从时间差反推超时来源"的诊断设计，能省下大量无效的排查。

---

## 三、注册表与方言契约：scheme 不是 dialect

`connectors/registry.py` 里的 `CONNECTOR_REGISTRY` 是"连接串 scheme → 连接器类"的映射：

```python
CONNECTOR_REGISTRY = {
    "postgres": PostgresDatabase, "postgresql": PostgresDatabase,
    "mysql": MySQLDatabase, "databricks": DatabricksDatabase,
    "duckdb": DuckDBDatabase, "snowflake": SnowflakeDatabase,
    "clickhouse": ClickHouseDatabase, "heavydb": HeavyDBDatabase,
    "kyuubi": KyuubiDatabase, "sqlite": SQLiteDatabase, "trino": TrinoDatabase,
}
```

这里有一条**被测试强制执行的方言契约**，注释写得非常清楚：

> Every connector here MUST expose a `dialect` that sqlglot recognises ... sqlglot raises on an unknown dialect *name* before it ever looks at the SQL — so a bad name is a hard error, not a silent fall back to the generic parser.

也就是说，调用方会把 `connector.dialect` 直接喂给 `sqlglot.parse_one(read=...)`，中间没有翻译层。sqlglot 对未知方言名是**硬报错**（而不是回落到通用解析器），所以方言名写错会立刻炸。对于 sqlglot 没有对应方言的引擎，必须自己映射到最接近的那个——比如 `HeavyDBDatabase.dialect` 报的是 `"postgres"`。`test_registry_dialects.py` 专门守这条线。

注释还点破一个易混点：**registry 的 key 是连接串 scheme，不是方言名**。`postgresql`、`heavydb`、`kyuubi` 都是合法 key，但没有一个是 sqlglot 方言名。

`create_connector()` 的解析逻辑也值得一看：

```python
connector_type = scheme.split("+", 1)[0].lower()   # 支持 sqlalchemy 风格的 scheme+driver
connector_class = CONNECTOR_REGISTRY.get(connector_type)
```

它把 `scheme` 按 `+` 切开取前半段，兼容 `postgresql+psycopg` 这类 SQLAlchemy 风格写法。此外两个"过滤器"的作用域不同：

- **`schemas` 允许列表**：只有 Databricks/Snowflake/Kyuubi/Trino 支持（在构造时传入），其余连接器忽略。它只在**摄取的 introspection 阶段**生效，对只执行 SQL 的检索阶段是惰性的。
- **`table_filter`（正则 allow/deny）**：**对每个连接器都生效**，因为它不是在每个驱动里实现的，而是**集中在一处强制执行**（下面会讲）。它被挂在实例属性上而非塞进构造函数——注释说明这是为了"每个连接器都必须遵守，但没有一个需要为此新增构造参数"。

### 连接器的两种获取路径：共享缓存 vs 按用户联邦

`get_connectors()` 返回**缓存的**连接器列表，供调度器和摄取复用。它有一条硬约束：**每个连接器的 `database_name` 必须在列表里唯一**——因为问答阶段是靠 `database_name` 路由到执行连接器的（`connector_routing`）。重复的名字会打警告，提示用 Snowflake 的 `metadata_database` 或不同物理库来消歧。

另一条路径 `get_connectors_for_subject_token()` 处理**"以登录用户身份认证"的联邦连接**：这类连接存储的 PAT 会被换用调用方 SSO JWT 兑换出来的 token，于是 SQL 跑在该用户的 Unity Catalog 授权下。关键是它**fail-closed**——联邦连接拿不到可用的 subject token 时直接抛错，绝不回落到存储的 PAT，否则查询会以 PAT 更大的权限静默执行。

还有个日志安全细节 `_redact()`：连接串里带 PAT/token，**原始值绝不能进日志**；它会把密码替换成 `***`，还会把 Kyuubi 上传的 truststore（base64 keystore，动辄几百 KB）折叠成 `<keystore>`，避免每次连接器失败都把它整段打出来。

> 【配图位 2】连接器加载：CONNECTION_STRINGS / Settings → build_connection_string → create_connector（scheme 路由 + schema/table 过滤）→ 缓存；以及 SSO 联邦的按用户兑换路径。

---

## 四、Catalog 抽取：一处过滤，一处"故意失败"

元数据抽取的入口是 `catalog/extract.py` 的 `create_dataframe()`。它把连接器的六个 `get_*` 结果拉齐，然后做两件关键的事：

```python
tables, columns, views = table_filter.apply(
    tables, columns, views,
    getattr(connector, "table_filter", None) or table_filter.TableFilter(),
)
_validate_relation_column_coverage(tables, columns)
```

**第一件：集中式表过滤。** 上一条讲的 `table_filter` 就是在这里生效的——`create_dataframe` 是"每个连接器的所有关系都会流经的单点"，所以过滤对 10 种引擎行为完全一致，无需各驱动自己实现。这是"把横切关注点收敛到唯一入口"的教科书做法。

**第二件：列覆盖校验，fail closed。** `_validate_relation_column_coverage` 强制一条连接器契约：

> **never report a relation in `get_tables()`/`get_views()` that `get_columns()` has no rows for.**

为什么这么严？因为一张"有表名、零列"的表，从下游看和"完整抽取"是**无法区分的**：catalog 照样落库，检索照样把这张表推给 Agent，而每一条打到它上面的生成查询都会失败。满足契约是连接器的责任（Kyuubi 的 `_introspect` 和 Databricks 的 `_describe_pass` 会把无法描述的关系从两个 DataFrame 里同时丢弃，并在"整个 scope 失败"而非"单个关系失败"时抛错）；而这个校验函数是**兜底**——把"静默的不完整 catalog"变成"落库前的响亮失败"。

抽取完还要归一化：`normalize_tables` / `normalize_columns`（处理 `is_nullable` 布尔化、`table_type` 缺省等），再拼成 `data` dict（`database_name/tables/columns/views/pks/fks/queries`）交给写入路径。整条链路刻意做成"直线函数"——`catalog/ingest.py` 的 `ingest_catalog` 注释说明，它就是个普通函数而非 operator 类，"这样这里没有任何东西需要去实现某个库的 ABC"，保持存储无关、库无关。

---

## 五、query history 与 sqlglot：结构化的 SQL 理解

`get_queries()` 抽回来的历史 SQL 不是拿来直接存的，而是要被**结构化解析**——这是后面语义编译"从历史查询里提 SQL 属性"的原料。解析主力是 `catalog/parsers/sqlglot_extractor.py`，它的策略值得学习：

> sqlglot parses the full query into an AST, then the `qualify` optimizer pass annotates every `Column` node with its resolved source table by propagating schema information through CTEs and subquery scopes.

拆开来看三层：

1. **AST 解析**：`sqlglot.parse_one` 把整条 SQL 解析成语法树。
2. **qualify 优化 pass**：把每个 `Column` 节点标注上它解析后的源表——即便穿过 CTE、子查询作用域也能追踪。
3. **alias 预pass**：先建 `alias → table` 映射，让 `SELECT o.id FROM orders AS o` 里的 `o.id` 能透明还原成 `orders.id`。qualify 之后仍未解析的列，再去 `all_schemas`（catalog 元数据）里查，只有在该查询源表范围内**唯一匹配**时才归因。

解析产物是三类结构化对象：`TableMatch`（表 + 它被引用的列 + 归属 schema）、`JoinPair`（两个已解析列之间的 join 条件，含 operator）、`UnionPair`（UNION/INTERSECT/EXCEPT 里按位置对齐的两列，代表集合操作隐含的语义等价）。这些正是后续推断语义外键、桥表关系的重要线索。

存储侧还有个性能细节，在 `catalog/query_stats.py` 的 `get_candidate_sql_ids`：在昂贵的 sqlglot 结构比较之前，先用**五道结构门**粗筛——相同表集合、相同叶子列集合、相同 AST 节点数、相同 join 数、相同 union 数，只有全部通过的候选才值得做精细比较。这是典型的"用廉价特征先剪枝、把昂贵计算留给少数候选"。

同文件里还诚实记录了一个**"没人能读到"的字段**：`get_sql_counters` 返回的按月计数，写入端产出的 key 是 `count_{month}_{year}`，而所有读取端匹配的是 `count_monthly_YYYY_MM`——**格式对不上，导致这些月度计数实际上没有任何读取方能消费**。store 因此忽略第二个返回值，只是为了让两个后端保持相同签名。这种"把已知缺陷写进注释而非假装它不存在"的做法，是可维护代码库的标志。

---

## 六、嵌入 pgvector：run_ingest 的流式写入与"惰性重置"

摄取的总入口是 `ingestion_service/ingest.py` 的 `run_ingest(connector)`。它的 docstring 把三步说得很清楚：catalog 写入 → 构造嵌入行 → 嵌入。但真正的工程含量在两个地方。

### 1. `_shared_connection`：一次连接跑完整个抽取

```python
@contextmanager
def _shared_connection(connector):
    reuse = getattr(connector, "reuse_connection", None)
    if reuse is None:
        yield; return
    with reuse():
        yield
```

注释给了实测数据：introspection 是"每表一条语句"，而在 Databricks 上**开一次连接既是最慢的一步（~0.9s）、又是最容易挂的一步（实测能挂几分钟、有时根本不返回）**。把"每语句一次"改成"每次运行一次"，同时消除了主要成本和主要失败模式。没有这个 hook 的连接器则原样使用。

### 2. 嵌入是长杆，所以流式写 + 惰性重置

`run_ingest` 的注释直言：

> Embedding is the long pole — minutes of remote round trips against tens of seconds for everything else.

所以嵌入结果**按 chunk 边到边写进 pgvector**，而不是先缓冲成一个大 DataFrame。好处有三：峰值内存只占一个 chunk、写入与下一个 chunk 的嵌入重叠、"跑到第三分钟才失败"时前面的 catalog 大部分已经落库。

而 `data_vdb` 的重置是**惰性的**——只在"第一个真的有内容可写的 chunk"到来时才 `reset=True`：

```python
if data_vdb is None:
    # Resetting up front would delete the live catalog and then spend minutes
    # embedding, so a failed embed — a bad key, a dead endpoint — would leave
    # retrieval with nothing instead of with the previous run's rows.
    data_vdb = get_data_vdb(database_name=database_name, reset=True)
```

如果一上来就 reset，等于"先删掉线上 catalog，再花几分钟嵌入"，一旦嵌入失败（key 错、endpoint 死），检索就什么都没有了；惰性重置保证失败时至少还留着上一轮的行。

另外，PII 检测（`is_pii_detection_enabled()`）默认关闭，且被刻意做成**不让 catalog 摄取依赖它**——`_run_pii_detection` 用 `try/except` 包住，失败只记日志、下轮重试未处理的列，绝不拖垮主摄取流程。这是"可选增强不应成为主链路单点"的正确姿态（PII 检测本身在第 07 篇细讲）。

> 【配图位 3】run_ingest 数据流：共享连接 → ingest_catalog（抽取+归一+校验+写库）→ PII（可选，失败降级）→ CatalogEmbeddingRowsOp → batch_embed_chunks 流式写 pgvector（惰性 reset）。

---

## 七、本篇复盘：连接器与摄取层的坑清单

1. **`is_nullable` 透传 `'YES'/'NO'` 文本**：两个字符串都是真值，会让所有列被当成可空。务必在 SQL 或驱动层转成真布尔。
2. **三级命名空间引擎忘了重写 `qualify()`**：profiling 探测会以 TABLE_OR_VIEW_NOT_FOUND **静默失败**，采样/distinct 全丢，本体质量下降却无报错。排查"某库术语描述特别差"时优先看这里。
3. **方言名写错或用了非 sqlglot 方言**：sqlglot 对未知方言名硬报错；无对应方言的引擎（如 HeavyDB）必须映射到最接近的（`postgres`）。
4. **`database_name` 重复**：问答按 `database_name` 路由执行连接器，重名会导致路由歧义。用 `metadata_database` 或不同物理库消歧。
5. **联邦连接拿不到 SSO token**：设计是 fail-closed 直接抛错，不要期待它回落到存储 PAT——这是有意的权限安全边界。
6. **连接器列出了表却没有列**：`_validate_relation_column_coverage` 会在落库前抛 `IncompleteCatalogExtractionError`。自定义连接器时要保证"报了关系就一定有列描述"，否则整批摄取失败。
7. **月度 SQL 计数读了个寂寞**：`count_{month}_{year}`（写）与 `count_monthly_YYYY_MM`（读）格式不匹配，别指望用它做"按月的查询热度"分析——目前没有任何读取方能消费。
8. **连接串进日志泄密**：走 `_redact()` 而非直接打印；Kyuubi truststore 也要折叠，否则日志会被几百 KB 的 base64 淹没。

---

下一篇（第 03 篇）进入语义编译的**每表 Pass**：`semantic/visit_enter.py` 的 `process_table` 如何采样、`date_format.py` 如何推断日期格式、`fk_suggester.py` 如何用 LLM 找外键候选与 junction 表、`term_extractor.py` 如何给表命名术语，以及 `deterministic.py` 如何生成列描述。
