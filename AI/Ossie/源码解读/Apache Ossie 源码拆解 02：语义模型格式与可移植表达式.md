# Apache Ossie 源码拆解 02：语义模型格式与可移植表达式

> 系列：Apache Ossie 源码拆解（8 篇）· 第 02 篇
> 事实锚点：本地 `ossie-main` 仓库副本，规范版本 `0.3.0.dev0`。仓库无 Git 元数据，源码引用使用仓库内相对路径。
> 本篇核心问题：一个 Ossie 模型如何描述 datasets、fields、metrics、relationships？表达式如何在可移植与厂商特化之间划界？

## 一、从最小模型到文档契约

01 篇展示过 `examples/minimal.yaml`：一个数据集、一个字段、一个主键、一个模型级指标。本篇从这个最小骨架出发，逐层拆开 Layer 1 的两份规范——模型格式 `core-spec/spec.md` 与表达式语言 `core-spec/expression_language.md`。

先明确文档形态的硬约束。每个 JSON/YAML 文档恰好一个语义模型；独立文档必须含 `version`、`name`、非空 `datasets` 三项。模型属性直接位于根部，与 `version` 平级。这是 `0.3.0.dev0` 的 breaking change：早期版本用 `semantic_model` 数组包装，当前 schema 只接受扁平形态，数组和对象包装都不接受。迁移规则写得很细：单模型把属性移到根部；多模型拆成多个文档逐个校验；空数组不能产出合法文档；拆分时不得静默只取第一个模型或覆盖文件。同批 breaking 还有两个改名：`custom_extensions` → `nonportable_extensions`（`data` 从 JSON 编码字符串变为对象），表达式里的 `dialects` → `nonportable_dialects`。旧名一律不接受。

根结构一览（`spec.md` Semantic Model 一节）：

| 字段 | 必填 | 说明 |
|---|---|---|
| `version` / `name` | 是 | 规范版本；模型唯一标识 |
| `datasets` | 是 | 逻辑数据集数组，至少一个 |
| `relationships` | 否 | 数据集间的等值连接定义 |
| `metrics` | 否 | 模型级指标，可跨数据集 |
| `ai_context` | 否 | 字符串或结构化对象（instructions/synonyms/examples） |
| `nonportable_extensions` | 否 | 厂商私有元数据 |

## 二、Dataset：source、键与命名空间

### source 的两种形态

`source` 是字符串或带 `kind` 的对象（`examples/dataset_sources.yaml` 演示了三种写法）：

```yaml
source: sales.public.orders            # 字符串：表、视图或查询，解释由消费方决定
source:
  kind: table
  identifier: [prod, sales, eu.customers]  # 按部分命名，outermost first
```

结构化形态目前只定义了 `table` 一种 kind。`identifier` 是非空字符串的有序列表，最后一项是表或视图名，前面的位置不暗示特定的 catalog/schema 层级；**部分内部的 `.` 是字面量**——上例的 `eu.customers` 是一个名字，不是两层。消费方遇到不支持的 kind 必须拒绝（MUST reject）。字符串 source 的语义则完全交给消费方：它可以是表引用，也可以是一段查询。

### 键：每个字段只命名一次

`primary_key` 是字段名数组，`unique_keys` 是数组的数组。0.3.0.dev0 收紧了规则：键是它命名字段的集合，每个字段只能出现一次。由于未加引号的字段名大小写不敏感，`[email, EMAIL]` 等于把同一字段命名两次，非法。两个 `unique_keys` 定义若以任意顺序、任意大小写命名同一组字段，属于冗余而非非法——校验器报 warning。SDK 侧对应 `python/src/ossie/models.py` 的 `_distinct` AfterValidator，挂在 `primary_key` 与每个 `unique_keys` 定义上。

注意键引用的是**字段名**而非 source 列名。`examples/renamed_fields.yaml` 专门演示这一点：source 列叫 `o_orderkey`，字段叫 `order_id`，`primary_key: [order_id]` 写的是字段。

### 数据集内的共享命名空间

一个容易踩的规则：**同一数据集内，字段名与数据集级指标名共享一个命名空间**，两者合起来必须唯一（Metric Scoping 规则 4）。字段是数据集的公共接口，数据集级指标也从这个接口被引用（`dataset.metric`），所以不能重名。

## 三、Field 与 Metric：表达式、类型与元数据

Field 的必填项只有 `name` 和 `expression`。可选属性里有两个值得展开。

**datatype 与 is_time：类型与角色分离。** `datatype` 声明逻辑值类型，枚举共 10 个：`String`、`Integer`、`Decimal`、`Float`、`Boolean`、`Date`、`Time`、`DateTime`、`DateTimeTz`、`Opaque`。`dimension.is_time` 是时间角色标记，与类型独立。默认规则：未显式设置时，`datatype` 为 `Date`/`Time`/`DateTime`/`DateTimeTz` 之一则 `is_time` 默认 `true`，否则 `false`；显式设置永远优先。于是审计时间戳 `created_at` 可以 `datatype: DateTime` 加 `is_time: false` 退出时间轴；整数年份 `d_year` 可以 `datatype: Integer` 加 `is_time: true` 充当时间维度。规范注明这一分离借鉴了 Snowflake Semantic Views 与 LookML `dimension_group` 的先例。

**extended_metadata：不改结果的元数据。** 字段或指标可挂 `extended_metadata`，实现不得因它改变查询结果（MUST NOT）。五个属性按适用对象划分：`group_labels`（字段/指标，分组标签，不构成层级或钻取路径）、`hidden`（字段/指标，建议从字段列表隐藏，但仍可按名查询——**不是访问控制**）、`desired_direction`（仅指标，`higher_is_better`/`lower_is_better`/`neutral`）、`default_aggregation`（仅字段，sum/avg/min/max/count/count_distinct/median/stddev/variance/none）、`default_time_granularity`（仅字段，day/week/month/quarter/year/auto）。把 `desired_direction` 挂到字段上是 schema 错误。`display_name` 同理只是展示名，引用一律用 `name`。

Metric 的结构与 Field 几乎相同（name/expression 必填，datatype、ai_context、extended_metadata 可选），差别全在表达式能引用什么——这是下一节的主题。

## 四、Expression Object：可移植与不可移植的双轨

表达式对象是 Layer 1 可移植性保证的载体：

```yaml
expression:
  sql: LOWER(email)                 # 唯一可移植形式，OSSIE_SQL_2026
  nonportable_dialects:
    - dialect: SNOWFLAKE
      expression: LOWER(email)::VARCHAR
    - dialect: BIGQUERY
      expression: SAFE_CAST(LOWER(email) AS STRING)
```

规则只有几条，但每条都关键：

1. 顶层 `sql` 与 `nonportable_dialects` **至少其一**，各自可独立存在。SDK 的 `OssieExpression._require_sql_or_nonportable_dialects` 校验器强制这一点。
2. 顶层 `sql` 是**唯一**可移植形式，使用 `OSSIE_SQL_2026`——规范唯一定义了语义的表达式语言。
3. `nonportable_dialects` 的每个条目对 Ossie 都是 opaque：`dialect` 是自由字符串，规范不定义如何求值，实现可以忽略。**哪怕标签写着 `ANSI_SQL` 也不例外**。0.3.0.dev0 明确移除了"OSSIE_SQL_2026 方言条目可作可移植形式"的旧规则。
4. 方言条目的价值是转换器 round-trip 保真，不是可移植保证。

`examples/renamed_fields.yaml` 是一个刻意的反例教材：所有表达式都只有 `ANSI_SQL` 方言条目、没有顶层 `sql`。文档合法，但整体不可移植——消费方若只认 `sql`，这份模型就没有可求值的表达式。

## 五、Metric Scoping：九条规则划清引用边界

指标分两种 scope，结构相同，引用规则不同：

| | 数据集级（`datasets[].metrics`） | 模型级（根部 `metrics`） |
|---|---|---|
| 表达式引用 | 本数据集字段（单段名）；source 列（`source.column`）；`AGG(source.measure)` | 任意数据集字段（`dataset.field`）；`AGG(dataset.metric)` |
| 跨数据集 | 否 | 是，经由 relationships |
| 被引用方式 | `dataset.metric` | `metric` |

把 `spec.md` 的九条规则压缩成五组要点：

**单段名与 source 限定符（规则 1–3）。** 数据集级指标里，无限定名必须是本数据集声明的字段；source 列必须写 `source.column`，`source` 限定符大小写不敏感。即使数据集声明了同名 `amount` 字段，`source.amount` 仍指 source 列。`source` 不是保留字：若数据集恰好声明了名为 `source` 的字段，该名字指字段，这个数据集的指标就无法再引用 source 列。

**共享命名空间（规则 4）。** 见第二节。

**模型级的限定与 AGG（规则 5–6）。** 模型级指标必须用 `dataset.field` 多段名，即使只有一个数据集有该字段也不能省略限定；不能引用 source 列。引用数据集级指标的唯一方式是 `AGG(dataset.metric)`，参数必须是单个 `dataset.metric` 引用，且不得带 `FILTER (WHERE ...)`。裸 `orders.total_revenue`、对字段调 AGG、对模型级指标调 AGG，都非法。

**source measure 与派生 measure（规则 7–8）。** 当数据集的 `source` 是 measure relation 时，数据集级指标可用 `AGG(source.measure)` 求值 source 的 measure，同样不得带 FILTER。`SUM(source.total_revenue)`、`AGG(字段)`、`AGG(指标)` 都非法；source 不是 measure relation 时根本不能调 AGG。调了 AGG 的数据集级指标是**派生 measure**：AGG 调用把 source measure 组合进指标，但不在定义处求值——source measure 在消费查询求值该指标时才求值，保留自己的源行与 row identity，因此无重复保证逐层传递。这正是 04 篇的主题在 Layer 1 的投影。

**校验分工（规则 9）。** Ossie 文档不声明哪些 source 列是 measure，所以文档校验只检查 AGG 调用的**形式**。对 source 生成 SQL 的消费方必须拒绝：在 AGG 之外引用 source measure 的指标或字段、对非 measure 列调 AGG（包括 source 根本没有 measure 时）。消费方不得把 AGG 替换成普通聚合。

什么算 measure relation？`spec.md` 给出四个条件：单一行多重集（分组结果不依赖选了哪些 measure）；每个 measure 可按每个非 measure 列分组过滤；measure 聚合的行在定义处固定、row identity 不被查询改变；join 后每个 measure 在每组内每行至多聚合一次。一个重要的排除项：**Layer 3 宽表不是 measure relation**——它返回的组依赖所求值的指标，条件 1 不成立。带数据集级指标的 Ossie 数据集，其 relation 则是 measure relation。

## 六、Relationships：等值连接与 cardinality

关系定义两个数据集间的等值条件：`name`、`from`、`to`、`from_columns`、`to_columns` 必填。三个易错点：

- `from_columns`/`to_columns` 装的是**字段名**，不是 source 列名；
- 两数组字段数必须相等，且顺序一一对应（复合键按位置配对）；
- 文档键是 `from`，Python SDK 字段名是 `from_dataset`（`Field(..., alias="from")`）。文档输入写 `from_dataset` 会被拒绝——03 篇展开这个双契约。

`cardinality` 可选，三个值：`ManyToOne`（默认，每个 from 行至多匹配一个 to 行）、`OneToMany`（每个 to 行至多匹配一个 from 行）、`OneToOne`（两者同时成立）。规范强调它是 **informational**：不暗示参照完整性、不决定 join 类型、不决定 filter 传播。多对多不支持。0.3.0.dev0 新增此字段时特别提醒：假定 from 一定是多方的消费方必须读它。

## 七、Name Resolution：三层名字，各管各的

模型有三层名字：source 列（文档不声明）、数据集字段（公共接口）、指标。除数据集自己的字段和数据集级指标外，**没有任何东西能穿透数据集直达 source 列**。不声明字段的数据集，对键、关系、模型级指标不暴露任何东西。

`spec.md` 用一组反例把边界钉死（source 列 `o_totalprice`，字段 `total_amount`）：

- `SUM(orders.o_totalprice)`、`from_columns: [o_custkey]` 非法——source 列不是字段；
- 模型级指标里 `SUM(total_usd)` 非法——必须写 `SUM(orders.total_usd)`；
- 数据集级指标里 `SUM(o_totalprice)` 非法——无限定名必须是字段，source 列要写 `SUM(source.o_totalprice)`。

对 source 表生成 SQL 的消费方负责替换：字段引用换成字段表达式，`source.column` 换成 `column`。例如 `SUM(orders.total_amount)` 编译为对 `sales.public.orders` 的 `SUM(o_totalprice)`。

本版本明确不支持三件事：字段表达式引用其他字段；指标引用其他指标（唯一例外是模型级 `AGG(dataset.metric)`）；数据集以另一个数据集为 source。未来版本可能加，但现在写了就是非法。

## 八、OSSIE_SQL_2026：把引擎差异钉死

表达式语言基于 **ANSI SQL:2003 Core**，另要求可选特性 T612（聚合 `FILTER (WHERE ...)`）。标识符遵循 ANSI SQL 命名，上限 128 字符——很多引擎支持更长名字，但这个长度对绝大多数厂商都安全。常规标识符与函数名大小写不敏感：`id`、`Id`、`iD` 是同一个名字，`SUM`、`sum`、`Sum` 是同一个函数。引号用双引号，规则值得背下来：常规 `id` 规范化为大写 `ID`；`"ID"` 强制匹配到规范化形式，仍命中 `id` 列；而 `"id"` 是精确小写匹配，**命不中**按 `id` 建的列。所谓规范化标识符，就是常规名转大写、引号名剥引号并还原转义，之后可以做大小写敏感的精确比对。规范因此建议：为了可移植，尽量用简单标识符，少用引号名。

支持的构造：算术/比较/逻辑运算、BETWEEN、IN（仅值列表）、LIKE/ILIKE、IS NULL、CASE、聚合、窗口、标量函数。**不支持**：SELECT/FROM/JOIN（交给语义层）、GROUP BY（交给粒度）、WHERE（用 filter）、子查询、CTE、集合运算、DDL/DML。

真正体现"可移植"功力的是那些引擎各行其是的语义，规范逐一钉死：

- **数值**：`ROUND(x, d)` 平局半远离零——`ROUND(2.5, 0)=3`、`ROUND(-2.5, 0)=-3`、`ROUND(0.125, 2)=0.13`（DECIMAL 精确，二进制浮点平局尽力而为）；`/` 是真除法，`5/2=2.5`，整除要显式写 `TRUNC(x/y, 0)` 或 `FLOOR(x/y)`。
- **日期差**：`DATEDIFF(part, start, end)` 数**跨越的边界**，不是经过的整单位——`DATEDIFF(month, DATE '2015-12-31', DATE '2016-01-01')=1`，而 `DATEDIFF(month, DATE '2026-01-01', DATE '2026-01-31')=0`。周一起算周。要经过时间就用更小 part 再除。
- **星期编号**：`EXTRACT`/`DATE_PART` 的 DAYOFWEEK 用 ISO 8601，周一 1、周日 7。
- **GREATEST/LEAST**：按 SQL:2023 可选特性 T054，任一参数 NULL 则结果 NULL（不是跳过 NULL）。
- **窗口 NULL 位置**：ORDER BY 省略子句时，ASC 默认 NULLS LAST、DESC 默认 NULLS FIRST。引擎不支持该子句时，实现要在每个排序项前插 `CASE WHEN expr IS NULL THEN 1 ELSE 0 END` 排序键；插不了就必须报错，不得输出 NULL 位置不同的 SQL。
- **FILTER**：除 AGG 外所有聚合必须支持；谓词只能引用与聚合同数据集的字段；FILTER 作用于聚合输入而非查询 WHERE，不得在改变组成员时改写为查询级 WHERE。对忽略 NULL 的聚合，FILTER 等价于无 ELSE 的 CASE——`ELSE 0` 会污染 AVG/MIN/MAX/COUNT。

钉死语义只完成了一半工作，另一半是**给默认行为不同的引擎一条等价重写路径**。规范不只说"结果必须是什么"，还给出转换器可以直接发射的等价表达式：

- 引擎默认整除时，`x / y` 改写为 `CAST(x AS DECIMAL(p, s)) / y`——只要引擎的 DECIMAL 运算保持在 DECIMAL 内就是精确的；退而求其次用 `CAST(x AS DOUBLE) / y`，但超过 2^53 的整数会丢精度。
- 引擎的 ROUND 是银行家舍入（half-to-even）或没有双参数形式时，令 `y = ABS(x) * f`（`d=2` 时 `f` 写成精确字面量 `100`），改写为 `SIGN(x) * (FLOOR(y) + CASE WHEN y - FLOOR(y) >= 0.5 THEN 1 ELSE 0 END) / f`。这个公式刻意**先取小数部分再判断**，而不是常见的 `FLOOR(y + 0.5)`——后者对大浮点数和恰好略低于平局的值会错误进位。
- 参数形态差异也要重写：例如 SQLite 的 `TRUNC` 只收一个参数、`ROUND` 忽略负的 `d`，面向这类引擎的转换器必须连调用形式一起改。

这解释了为什么合规报告（08 篇）里会有 REWRITTEN 这个判定：表达式文本变了，但语义被等价重写保住了，仍然算可移植。

合规分三级：REQUIRED 必须支持（核心聚合、统计、百分位、条件聚合、日期/字符串/数学/条件/窗口/CAST 等），RECOMMENDED 应当支持（近似聚合 APPROX_COUNT_DISTINCT/APPROX_PERCENTILE、正则、TRY_CAST、三角函数），MAY 通过方言扩展。近似聚合的算法由提供方决定（HyperLogLog、t-digest 之类），规范只给典型误差参考。

两个保留名要特别记住：**AGG** 保留给 measure 求值，任何大小写都保留，表达式中不得赋予其他含义；本版本只允许两种调用（`AGG(dataset.metric)` 与 `AGG(source.measure)`），都不带 FILTER。**METRIC** 保留给 measure 定义，但 `OSSIE_SQL_2026` 表达式**不得调用** METRIC——数据集级指标的 `expression` 是 METRIC 的操作数而非调用：指标 `total_revenue` 写 `SUM(amount)`，等价于 Layer 2 查询里的 `METRIC(SUM(amount)) AS total_revenue`；在模型里写 `METRIC(SUM(amount))` 反而非法。保留的只是函数名，字段、指标、列仍可叫 `agg` 或 `metric`。

## 九、示例进阶：TPC-DS 与窗口指标

`examples/tpcds_semantic_model.yaml`（610 行）是完整参考模型：5 个数据集（store_sales、date_dim、customer、item、store）、4 个关系、8 个模型级指标。四个关系全部从事实表 store_sales 出发指向四张维表，是教科书式的星型结构：每条关系只写一对键字段（如 `ss_sold_date_sk` 对 `d_date_sk`），不写 `cardinality`，于是全部落到默认的 ManyToOne——事实表是多方，维表是一方。这也印证了第六节的提醒：消费方不能因为"看起来像星型"就硬编码方向，而应读默认值背后的语义。值得细看的有三处。

跨数据集比率 `customer_lifetime_value`：`SUM(store_sales.ss_ext_sales_price) / COUNT(DISTINCT customer.c_customer_sk)`。`store_productivity` 则用 `NULLIF(SUM(store.s_number_employees), 0)` 做除零保护——两个事实来源的指标相除，正是 05 篇 branch lowering 要处理的形状（规范注释直接指向 wide_table_semantics.md 附录 B.6）。

三个窗口指标展示了表达式语言的分析能力：`cumulative_sales` 用 `SUM(SUM(...)) OVER (ORDER BY date_dim.d_date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)` 做累计；`brand_rank_in_store` 用 `RANK() OVER (PARTITION BY store.s_store_sk ORDER BY SUM(...) DESC)`；`monthly_sales_change` 用 `LAG(SUM(...), 1) OVER (ORDER BY d_year, d_moy)` 做环比。注释点明：窗口包裹聚合，描述里的粒度就是查询应提供的 GROUP BY。

模型尾部挂着 SALESFORCE 与 DBT 两个 `nonportable_extensions` 块，携带 Tableau workbook、CRM 同步、dbt 项目路径等私有状态——核心语义不依赖它们，但 round-trip 必须保留。

## 十、ai_context 与版本迁移

`ai_context` 是 Layer 1 面向 AI 消费方的挂载点，模型、数据集、关系、字段、指标五级都可以挂。它可以是一个简单字符串（如 `"orders, purchases, sales"`），也可以是结构化对象，规范推荐三个键：`instructions`（给 AI 的使用说明）、`synonyms`（别名与同义词数组）、`examples`（示例问题数组）。TPC-DS 模型里每个指标都挂了 synonyms——`customer_lifetime_value` 的别名是 CLV/LTV/customer value，自然语言问数系统靠这些词把用户口语映射到指标名。注意它和 `extended_metadata` 的分工：前者服务理解与召回，后者服务展示与默认行为，两者都不改变查询结果。

版本迁移方面，`spec.md` 的 Version History 有几条对消费方很关键的信息。`0.3.0.dev0` 是未发布的开发版，**schema 仍可变，不要在生产依赖它**；它直接取代 `0.2.0.dev0`，中间没有 0.2.0 正式发布，声明旧版本号的文档必须改声明 `0.3.0.dev0`。最近一次正式发布是 0.1.1（2025-12-11）。本轮 breaking 的完整清单——扁平化、两个改名、OSSIE_SQL_2026 方言条目降级为 opaque、DATEDIFF/ROUND/除法/DAYOFWEEK 语义钉死——都附有迁移指引，重大变更的动机与影响记录在 `docs/spec_changes.md`。值得注意的是语义钉死也被列为 breaking：早期版本没规定这些行为，同一份旧文档在不同引擎上可能算出不同数字，现在规范替所有引擎做了选择，默认不同的引擎必须走等价重写。

## 小结

Layer 1 的设计可以概括成三句话：文档形态极简（一文档一模型，根部三必填）；引用边界极严（三层名字、九条 scoping 规则、字段与指标共享命名空间）；引擎差异极小化（ROUND、除法、DATEDIFF、星期编号、NULL 排序逐一钉死，钉不死的留给 opaque 方言）。可移植不是"支持很多方言"，而是"只有一种形式有定义，其余都是携带品"。

下一篇进入 Python SDK，看这些规范如何变成可执行的文档契约：为什么一个 Pydantic 模型需要自定义加载器，为什么 `model_validate` 比 `from_ossie_yaml` 宽松，以及 round-trip 安全的工程代价。

---

**本篇源码锚点**：`core-spec/spec.md`（Semantic Model / Datasets / Relationships / Fields / Metrics / Metric Scoping / Name Resolution / Extended Metadata / Non-portable Extensions / Version History）、`core-spec/expression_language.md`（Namespacing / SQL Subset / Aggregation / Numeric Semantics / Date Difference / Window NULL Placement / Compliance Levels）、`examples/minimal.yaml`、`examples/dataset_sources.yaml`、`examples/renamed_fields.yaml`、`examples/tpcds_semantic_model.yaml`、`docs/spec_changes.md`、`python/src/ossie/models.py`（`OssieExpression`、`OssieDataset`、`OssieRelationship`、`_distinct`）。

**版本锚点**：`0.3.0.dev0`。

**导航**：[系列导读](README.md) · 上一篇：[01-总览](01-总览：语义交换标准与四层架构.md) · 下一篇：[03-PythonSDK：文档契约与RoundTrip](03-PythonSDK：文档契约与RoundTrip.md)
