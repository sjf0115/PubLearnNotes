## 1. 概述

Ossie 有两层需要表达式语言：
- **本体层**：该层位于逻辑层之上，更贴近 OWL、RelationalAI 的 (Py)Rel、高盛 Legend 这类建模语言。
- **逻辑层**：直接对接数据库与物理层，和传统 BI 语义模型对齐。

本提案只针对 **逻辑层**。理想情况下本体层也可以复用这套表达式语言，但这会作为独立提案另行处理。

本文定义所有兼容 Ossie 的实现 **必须支持** 的 SQL 表达式子集。目标是提供一套跨所有 Ossie 实现可移植的表达式语言；同时允许厂商通过方言扩展，暴露数据库独有的增强能力。它专门面向逻辑层的表达式：指标、字段、过滤条件等。未来，任意关联表达式也计划使用这套表达式语言。

本文定义可移植的 Ossie 标准方言。实现方还可以附带非可移植的厂商方言；方言如何接入规范、如何从标准方言映射，参见【方言扩展】章节。

后续还会扩展该语言，以支持子查询、粒度计算等能力，但每一项都单独走提案流程。

### 1.1 模型声明 vs 查询

这套表达式语言的范围是 **声明模型**：编写逻辑层的指标、字段、过滤条件。它并不定义查询接口，二者是分开的：
- **声明**：使用表达式定义模型本身，本文约束的就是声明阶段。
- **查询**：针对已声明好的模型执行查询、返回结果；查询接口由其他文档单独定义。

因此，本文定义的表达式只用于模型声明：在这里新增方言，不代表 Ossie 支持用该方言执行查询。

### 1.2 设计原则

1. **可移植性**：核心函数在所有实现上行为一致。
2. **易于上手**：基于广泛使用的 SQL 语法与语义。
3. **面向分析场景**：优先覆盖 BI 和数据分析高频函数。
4. **可扩展**：厂商方言可以在核心之上扩展能力。

### 1.3 YAML 变更点

1. 将 `OSSIE_SQL_2026` 注册为规范内的方言，对应这份语言规范。
2. 如果没有显式指定方言，默认使用 `OSSIE_SQL_2026`。

### 1.4 标准参考

核心语言基于 **ANSI SQL:2003 核心标准（ISO/IEC 9075-2:2003）**，选择它的原因：
- 在各类 SQL 引擎中广泛落地；
- 语义定义清晰；
- 支持现代分析能力（窗口函数）。

该语言还要求支持 SQL:2003 的可选特性 T612：聚合的 `FILTER (WHERE ...)`，它不属于核心标准。参见【条件聚合（必选）】。

## 2. 命名空间与标识符解析

标识符规则和标准 SQL 保持一致：
- 字段：`<SQL 标识符>`
- 字段表达式：字段 | 字段 `.` 字段

Ossie 规范目前包含三个命名空间，决定每个值的可见范围与唯一性。字段/指标的定义位置决定它所属的命名空间，进而决定其他字段引用它的方式。

所有标识符必须是合法名称，遵循 ANSI SQL 命名规范，标识符长度上限 128 字符。很多数据库支持更长名称，但 128 是适配绝大多数厂商的安全值。

普通标识符（不加引号）大小写不敏感。例如标识符 `id` 可以匹配 `Id`、`iD`。带引号标识符和不带引号标识符的对比行为由数据库决定；追求可移植性时，尽量使用简单标识符。

函数名同样大小写不敏感：`SUM`、`sum`、`Sum` 指向同一个函数。

Ossie 方言的引号遵循 ANSI SQL：使用双引号 `"`。在字段表达式、YAML 内的标识符都按这个规则解析；部分数据库使用其他转义符。对接这类库有两种选择：使用对应厂商方言写表达式，或者写标准 Ossie 方言，再由转换器翻译成目标本地方言。

### 对比表

| 在 SQL 中写 | 等价于 | 是否匹配建表列 `id` |
| --- | --- | --- |
| id | ID | 是（标准行为） |
| Id | ID | 是（标准行为） |
| "ID" | ID | 是（归一化为统一大小写匹配） |
| "id" | id | 否（引号要求精确匹配小写） |

文档里会提到**归一化标识符**：把标识符处理成统一形式，方便大小写敏感、精确匹配：

- 普通标识符转为大写；
- 带引号标识符去掉引号、转义字符还原。

### 命名空间

命名空间决定表达式中标识符的查找方式。标识符支持多段，用 `.` 分隔，例如 `dataset.field`，和 SQL 习惯一致。

标识符指向什么，取决于表达式所在位置：

- **字段表达式**：标识符指向该数据集源表的列。字段表达式不能引用其他字段，也不能引用源的度量列。
- **数据集作用域指标表达式**：无限定标识符指向本数据集声明的字段，即使源表有同名列；`source.column` 形式指向数据集源表的列，`source` 限定符大小写不敏感。如果数据集内部定义了名为 `source` 的字段，则指标不能再通过 `source` 引用源表列。在 `AGG` 内部，`source.measure` 指向源的度量列；这是引用源度量的唯一方式。
- **模型作用域指标表达式**：标识符必须带限定。`dataset.field` 指向该数据集声明字段，不是源表原生列。在 `AGG` 内部，`dataset.metric` 指向该数据集作用域指标；`AGG(dataset.metric)` 是引用指标的唯一写法。

详见核心规范里的【名称解析】。

## SQL 语言子集

### 支持的 SQL 构造

Ossie 表达式在任意表达式中支持下面这些构造：

| 构造 | 说明 |
| --- | --- |
| 列与指标引用 | 区分本体模型和语义模型；语义模型参见名称解析，本体规则后续文档定义 |
| 算术运算符 | `+`、`-`、`*`、`/`（真除法）、`%`（取模） |
| 比较运算符 | `=`、`<>`、`!=`、`<`、`>`、`<=`、`>=` |
| 逻辑运算符 | `AND`、`OR`、`NOT` |
| `BETWEEN` | `x BETWEEN a AND b` |
| `IN` / `NOT IN` | `x IN (a,b,c)`，只支持常量列表，不支持子查询 |
| `LIKE` / `ILIKE` | 模式匹配 |
| `IS NULL` / `IS NOT NULL` | 空值判断 |
| `CASE WHEN` | 条件分支 |
| 聚合函数 | 核心聚合函数 |
| 窗口函数 | 核心支持的窗口函数 |
| 标量函数 | 见下方函数分类 |
| 括号 | 表达式分组 |

### 表达式中不支持的构造

| 构造 | 原因 |
| --- | --- |
| `SELECT` / `FROM` / `JOIN` | 由语义层处理 |
| `GROUP BY` | 由粒度规范控制 |
| `WHERE` | 使用 filter 属性替代 |
| 子查询 | 改用字段引用，过滤场景可用 `EXISTS_IN()` |
| CTE | 改用字段引用 |
| `UNION` / `INTERSECT` / `EXCEPT` | 不属于表达式范畴 |
| DDL 语句 | 超出范围 |
| DML 语句 | 超出范围 |
| 在指标外写 `AGG(...)` | 保留给后续版本；指标只能在规范指定形式下调用 `AGG` |
| `METRIC(...)` | 保留用于指标定义，见下文 |

### 运算符优先级（从高到低）

1. 括号 `()`
2. 一元运算符：`+`、`-`
3. 乘除取模：`*`、`/`、`%`
4. 加减：`+`、`-`
5. 比较：`=`、`<>`、`!=`、`<`、`>`、`<=`、`>=`、`LIKE`、`ILIKE`、`IN`、`BETWEEN`、`IS NULL`、`IS DISTINCT FROM`
6. 逻辑非 `NOT`
7. `AND`
8. `OR`

## 聚合函数

### 核心聚合函数（必选）

| 函数 | 语法 | 说明 | 可分解性 |
| --- | --- | --- | --- |
| `SUM` | `SUM(expr)` | 求和 | 可分配 |
| `COUNT` | `COUNT(expr)` | 非空值计数 | 可分配 |
| `COUNT(*)` | `COUNT(*)` | 全部行数 | 可分配 |
| `COUNT(DISTINCT expr)` | `COUNT(DISTINCT expr)` | 去重计数 | 整体型 |
| `AVG` | `AVG(expr)` | 算术平均值 | 代数型 |
| `MIN` | `MIN(expr)` | 最小值 | 可分配 |
| `MAX` | `MAX(expr)` | 最大值 | 可分配 |

### 统计聚合（必选）

| 函数 | 语法 | 说明 | 可分解性 |
| --- | --- | --- | --- |
| `STDDEV` | `STDDEV(expr)` | 样本标准差 | 代数型 |
| `STDDEV_POP` | `STDDEV_POP(expr)` | 总体标准差 | 代数型 |
| `STDDEV_SAMP` | `STDDEV_SAMP(expr)` | 样本标准差（STDDEV 别名） | 代数型 |
| `VARIANCE` | `VARIANCE(expr)` | 样本方差 | 代数型 |
| `VAR_POP` | `VAR_POP(expr)` | 总体方差 | 代数型 |
| `VAR_SAMP` | `VAR_SAMP(expr)` | 样本方差（VARIANCE 别名） | 代数型 |

### 分位数函数（必选）

| 函数 | 语法 | 说明 | 可分解性 |
| --- | --- | --- | --- |
| `MEDIAN` | `MEDIAN(expr)` | 中位数（50 分位数） | 整体型 |
| `PERCENTILE_CONT` | `PERCENTILE_CONT(p) WITHIN GROUP (ORDER BY expr)` | 连续分位数（插值） | 整体型 |
| `PERCENTILE_DISC` | `PERCENTILE_DISC(p) WITHIN GROUP (ORDER BY expr)` | 离散分位数（取已有值） | 整体型 |

`p` 取值范围 0～1，例如 0.5 代表中位数，0.75 代表 75 分位数。

### 近似聚合（推荐实现）

近似聚合牺牲精确性换取大数据场景更高性能，使用可合并的概率草图算法，适合分布式计算。

| 函数 | 语法 | 说明 | 典型误差 |
| --- | --- | --- | --- |
| `APPROX_COUNT_DISTINCT` | `APPROX_COUNT_DISTINCT(expr)` | 近似去重计数（HyperLogLog 等） | ~2% |
| `APPROX_PERCENTILE` | `APPROX_PERCENTILE(expr, p)` | 近似分位数（t-digest 等） | ~1% |

```
APPROX_COUNT_DISTINCT(customer_id)
APPROX_PERCENTILE(amount, 0.5)
APPROX_PERCENTILE(response_time, 0.95)
```

不同引擎对近似聚合支持情况不一样，非标准化映射见扩展文档。

### 条件聚合（必选）

`SUM`、`COUNT` 支持 `DISTINCT`；除 `AGG` 之外，所有聚合都支持过滤聚合。

```
SUM(DISTINCT amount)
COUNT(DISTINCT customer_id)

-- CASE 写法
SUM(CASE WHEN status = 'completed' THEN amount END)
COUNT(CASE WHEN status = 'completed' THEN 1 END)

-- FILTER 写法
SUM(amount) FILTER (WHERE status = 'completed')
COUNT(*) FILTER (WHERE status = 'completed')
```

#### `FILTER (WHERE ...)`（必选）

除 `AGG` 外，每个聚合函数都支持后置修饰 `FILTER (WHERE <predicate>)`。`AGG` 不允许带 `FILTER`。

语义遵循 SQL:2003 T612：聚合只计算满足条件的行。它作用在聚合输入，不是查询级别的 `WHERE`，不会移除分组。转换器/引擎不能把它改写为查询 `WHERE`，否则会改变分组结果。

`FILTER` 是聚合表达式的修饰符，不是独立的 `WHERE` 子句；条件只能引用和聚合参数同数据集的字段。引擎可以等价改写，但结果必须和标准语义一致。

>
> 非规范说明：对于忽略 NULL 的聚合，`FILTER` 等价于不带 `ELSE` 的 CASE；不要写 `ELSE 0`，否则会破坏平均值、最值、计数等结果。该等价关系不适用于不忽略 NULL 的聚合（如 `ARRAY_AGG`）。

### 度量求值：`AGG`

Ossie SQL 保留函数名 `AGG`，用于求值度量：度量列保存聚合定义，而不是单行值。关系查询接口文档定义度量与 `AGG` 的合法参数。在 `OSSIE_SQL_2026` 中，实现方不能给 `AGG` 赋予其他含义；其他方言不受该限制。函数名大小写不敏感，`agg`、`Agg` 同样被保留。

本版本定义两种 `AGG` 用法，都出现在指标中：

- 模型作用域指标：`AGG(orders.total_revenue)`，用来求值数据集作用域指标，参数只能是 `dataset.metric`。
- 数据集作用域指标：当源是度量关系时，`AGG(source.total_revenue)` 求值源上的度量；参数只能是 `source.measure`。度量会在查询执行时计算，不是在指标定义时直接算出。

两种场景都不能带 `FILTER`。在后续版本规范定义之前，`OSSIE_SQL_2026` 不能在其他地方调用 `AGG`。

**兼容性说明**：早期版本没有保留 `AGG`，旧表达式可能把它用作别的函数。升级时要么改名，要么放到厂商方言中。保留函数名不禁止字段、指标、列命名为 `agg`。

### 指标定义：`METRIC`（保留关键字）

Ossie SQL 保留 `METRIC` 用于定义度量。`METRIC(e)` 标记聚合表达式 `e` 为度量：保留表达式不立即求值，结果是度量列而不是普通值。`METRIC` 和 `AGG` 配对：`METRIC` 产出度量，`AGG` 消费度量。关系查询接口定义 `METRIC`。

`OSSIE_SQL_2026` 表达式中不能给 `METRIC` 赋予其他含义；保留范围仅限 `OSSIE_SQL_2026`，厂商方言、数据库本身不受限制。`METRIC()` 属于第二层查询构造，这里只预留名称。大小写不敏感。

`OSSIE_SQL_2026` 表达式里不能直接调用 `METRIC`。数据集指标的表达式本身就是 `METRIC` 的入参，指标列表已经标记它是度量。例如数据集指标 `total_revenue` 表达式写 `SUM(amount)`，等价于第二层 `METRIC(SUM(amount)) AS total_revenue`；直接写 `METRIC(SUM(amount))` 是非法表达式。

**兼容性说明**：早期版本没有保留 `METRIC`，旧表达式可能把它用作别的函数。升级时改名或迁移到厂商方言。保留的只是函数名；字段、指标、列仍然可以命名为 `metric`。

### 可分解性参考（多阶段聚合）

| 分类 | 函数 |
| --- | --- |
| 可分配 | SUM、COUNT、MIN、MAX |
| 代数型 | AVG、STDDEV、VARIANCE |
| 整体型 | MEDIAN、PERCENTILE、COUNT DISTINCT |
| 草图近似 | APPROX_COUNT_DISTINCT、APPROX_PERCENTILE |

## 日期时间函数

### 当前日期时间（必选）

| 函数 | 语法 | 返回类型 | 说明 |
| --- | --- | --- | --- |
| `CURRENT_DATE` | `CURRENT_DATE` / `CURRENT_DATE()` | DATE | 当前日期 |
| `CURRENT_TIMESTAMP` | `CURRENT_TIMESTAMP` / `CURRENT_TIMESTAMP()` | TIMESTAMP | 当前时间戳 |
| `CURRENT_TIME` | `CURRENT_TIME` / `CURRENT_TIME()` | TIME | 当前时间 |

### 时间提取（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `YEAR` | `YEAR(date_expr)` | 提取年份 |
| `QUARTER` | `QUARTER(date_expr)` | 季度 1–4 |
| `MONTH` | `MONTH(date_expr)` | 月份 1–12 |
| `DAY` | `DAY(date_expr)` | 月内日期 1–31 |
| `DAYOFYEAR` | `DAYOFYEAR(date_expr)` | 年内天数 1–366 |
| `HOUR` | `HOUR(timestamp_expr)` | 小时 0–23 |
| `MINUTE` | `MINUTE(timestamp_expr)` | 分钟 0–59 |
| `SECOND` | `SECOND(timestamp_expr)` | 秒 0–59 |

### 等价提取语法（必选）

```
EXTRACT(YEAR FROM date_expr)
EXTRACT(MONTH FROM date_expr)
EXTRACT(DAY FROM date_expr)

DATE_PART('year', date_expr)
DATE_PART('month', date_expr)
DATE_PART('day', date_expr)
```

支持的时间粒度：`YEAR`、`QUARTER`、`MONTH`、`WEEK`、`DAY`、`DAYOFWEEK`、`DAYOFYEAR`、`HOUR`、`MINUTE`、`SECOND`、`MILLISECOND`。

`DAYOFWEEK` 遵循 ISO 8601：周一为 1，周日为 7，和会话时区无关。

### 日期截断（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `DATE_TRUNC` | `DATE_TRUNC(part, date_expr)` | 截断到指定粒度 |

支持粒度：`'year'`、`'quarter'`、`'month'`、`'week'`、`'day'`、`'hour'`、`'minute'`、`'second'`。

```
DATE_TRUNC('month', order_date)
DATE_TRUNC('quarter', order_date)
DATE_TRUNC('week', order_date)
```

### 日期运算（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `DATEADD` | `DATEADD(part, amount, date_expr)` | 时间增量 |
| `DATEDIFF` | `DATEDIFF(part, start_date, end_date)` | 跨粒度边界计数 |

```
DATEADD(day, 7, order_date)
DATEADD(month, -1, order_date)
DATEADD(year, 1, order_date)

DATEDIFF(day, start_date, end_date)
DATEDIFF(month, start_date, end_date)
DATEDIFF(year, start_date, end_date)
```

### 日期差值规则

`DATEDIFF` 统计从起始到结束跨过多少个粒度边界：先把两个时间截断到目标粒度，再比较。

- `DATEDIFF(month, DATE '2015-12-31', DATE '2016-01-01')` = 1
- `DATEDIFF(year, DATE '2015-12-31', DATE '2016-01-01')` = 1
- `DATEDIFF(month, DATE '2026-01-01', DATE '2026-01-31')` = 0
- `DATEDIFF(day, TIMESTAMP_NTZ '2026-01-01 23:59:59', TIMESTAMP_NTZ '2026-01-02 00:00:01')` = 1
- 结束时间更早时结果为负。

等价于两个截断值之间完整粒度单元数量。周边界和 `DATE_TRUNC('week')` 一致，周一为一周起点。

`part` 是 `year`、`quarter`、`month`、`week`、`day`、`hour`、`minute`、`second`；`DATEDIFF` 的粒度不加引号，`DATE_TRUNC` 的粒度是字符串字面量。

需要精确时长时，选用更小粒度计算，例如 `DATEDIFF(second, start_ts, end_ts) / 86400.0`。

不同引擎原生 `DATEDIFF` 计数逻辑不一样，等价转换见扩展文档。

### 日期时间构造（必选）

使用 ANSI 类型字面量或 `CAST` 构造 DATE / TIME / TIMESTAMP。ISO-8601 字符串跨引擎行为一致，是推荐的可移植写法。

| 形式 | 语法 | 说明 |
| --- | --- | --- |
| 类型字面量 | `DATE '2024-01-15'` | 日期 |
| 类型字面量 | `TIMESTAMP_NTZ '2024-01-15 10:30:00'` | 无时区墙钟时间戳 |
| 类型字面量 | `TIME '10:30:00'` | 时间 |
| 转换 | `CAST('2024-01-15' AS DATE)` | 解析 ISO 字符串 |
| 转换 | `CAST('2024-01-15 10:30:00' AS TIMESTAMP_NTZ)` | 解析时间戳 |
| 转换 | `CAST('10:30:00' AS TIME)` | 解析时间 |
| `TO_DATE` | `TO_DATE(string)` | 解析 ISO 字符串为日期 |
| `TO_TIMESTAMP` | `TO_TIMESTAMP(string)` | 解析 ISO 字符串为时间戳 |

### 带格式串解析（实验性）

带显式格式串的解析在各引擎差异很大，目前标记为实验性。规范目标是后续把 `format` 参数限制为一套可移植核心格式符；优先使用单参数 ISO 形式。

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `TO_DATE` | `TO_DATE(string, format)` | 按格式解析日期 |
| `TO_TIMESTAMP` | `TO_TIMESTAMP(string, format)` | 按格式解析时间戳 |

### 日期格式化（实验性）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `TO_CHAR` | `TO_CHAR(date_expr, format)` | 日期转为字符串 |

Ossie 定义一套跨引擎可用的格式符：

| 符号 | 含义 |
| --- | --- |
| `YYYY` | 4 位年份 |
| `YY` | 2 位年份 |
| `MM` | 月份 01–12 |
| `MON` | 月份缩写 |
| `MONTH` | 完整月份名称 |
| `DD` | 月内日期 01–31 |
| `DY` | 星期缩写 |
| `DAY` | 完整星期名称 |
| `HH24` | 24 小时制 |
| `HH12`（`HH`） | 12 小时制 |
| `MI` | 分钟 |
| `SS` | 秒 |
| `AM` / `PM` | 上下午标记 |

名称类符号（`MON`、`MONTH`、`DY`、`DAY`、`AM`/`PM`）受引擎/会话语言区域影响，输出文本不保证跨引擎完全一致。秒小数部分差异大，视为方言扩展。

## 字符串函数

### 字符串处理（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `CONCAT` | `CONCAT(str1, str2, ...)` | 拼接 |
| `\|\|` | `str1 \|\| str2` | 拼接运算符 |
| `LENGTH` | `LENGTH(str)` | 字符长度 |
| `LOWER` | `LOWER(str)` | 转小写 |
| `UPPER` | `UPPER(str)` | 转大写 |
| `TRIM` | `TRIM(str)` | 首尾空白 |
| `LTRIM` | `LTRIM(str)` | 左侧空白 |
| `RTRIM` | `RTRIM(str)` | 右侧空白 |
| `LEFT` | `LEFT(str, n)` | 前 n 字符 |
| `RIGHT` | `RIGHT(str, n)` | 后 n 字符 |
| `SUBSTRING` | `SUBSTRING(str, start, length)` | 截取子串 |
| `REPLACE` | `REPLACE(str, from, to)` | 替换 |
| `SPLIT_PART` | `SPLIT_PART(str, delimiter, part)` | 按分隔符取片段 |

### 字符串搜索（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `POSITION` | `POSITION(substr IN str)` | 子串位置，从 1 开始 |
| `CHARINDEX` | `CHARINDEX(substr, str)` | POSITION 别名 |
| `CONTAINS` | `CONTAINS(str, substr)` | 是否包含 |
| `STARTSWITH` | `STARTSWITH(str, prefix)` | 是否以指定前缀开头 |
| `ENDSWITH` | `ENDSWITH(str, suffix)` | 是否以指定后缀结尾 |

### 模式匹配（必选）

| 模式 | 语法 | 说明 |
| --- | --- | --- |
| `LIKE` | `str LIKE pattern` | 大小写敏感匹配 |
| `ILIKE` | `str ILIKE pattern` | 大小写不敏感匹配 |
| `REGEXP_LIKE` | `REGEXP_LIKE(str, pattern)` | 正则匹配 |

`LIKE` 通配符：`%` 匹配任意字符序列，`_` 匹配单个字符。

### 正则扩展（推荐）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `REGEXP_EXTRACT` | `REGEXP_EXTRACT(str, pattern)` | 提取第一个匹配结果 |
| `REGEXP_REPLACE` | `REGEXP_REPLACE(str, pattern, replacement)` | 替换匹配内容 |
| `REGEXP_COUNT` | `REGEXP_COUNT(str, pattern)` | 匹配次数 |

## 数学函数

### 基础数学（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `ABS` | `ABS(x)` | 绝对值 |
| `ROUND` | `ROUND(x, d)` | 四舍五入；中点远离零 |
| `FLOOR` | `FLOOR(x)` | 向下取整 |
| `CEIL` / `CEILING` | `CEIL(x)` | 向上取整 |
| `TRUNC` / `TRUNCATE` | `TRUNC(x, d)` | 截断小数 |
| `MOD` | `MOD(x, y)` | 取模 |
| `SIGN` | `SIGN(x)` | 符号：-1、0、1 |

### 数值语义

两个规则由规范固定，避免跨引擎结果不一致：

1. `ROUND(x, d)`：中点远离零。`ROUND(2.5,0)=3`，`ROUND(-2.5,0)=-3`；对 DECIMAL 精确生效；二进制浮点数受存储值限制，尽力保证。
2. `/` 是真除法：`5 / 2 = 2.5`。整数除法要显式写 `TRUNC(x / y, 0)` 或 `FLOOR(x / y)`。

引擎默认行为不一致时，转换器要改写为等价表达式。

### 高级数学（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `POWER` | `POWER(x, y)` | 幂运算 |
| `SQRT` | `SQRT(x)` | 平方根 |
| `EXP` | `EXP(x)` | e 的 x 次方 |
| `LN` | `LN(x)` | 自然对数 |
| `LOG` | `LOG(base, x)` | 指定底数对数 |
| `LOG10` | `LOG10(x)` | 常用对数 |

### 三角函数（推荐）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `SIN` | `SIN(x)` | 正弦（弧度） |
| `COS` | `COS(x)` | 余弦 |
| `TAN` | `TAN(x)` | 正切 |
| `ASIN` | `ASIN(x)` | 反正弦 |
| `ACOS` | `ACOS(x)` | 反余弦 |
| `ATAN` | `ATAN(x)` | 反正切 |
| `ATAN2` | `ATAN2(y, x)` | 二参数反正切 |
| `RADIANS` | `RADIANS(degrees)` | 角度转弧度 |
| `DEGREES` | `DEGREES(radians)` | 弧度转角度 |
| `PI` | `PI()` | π |

### 比较函数（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `GREATEST` | `GREATEST(x, y, ...)` | 参数最大值 |
| `LEAST` | `LEAST(x, y, ...)` | 参数最小值 |

遵循 SQL:2023 T054：任意参数为 NULL 时结果为 NULL。

## 条件函数

### CASE 表达式（必选）

```
-- 搜索型 CASE
CASE
  WHEN condition1 THEN result1
  WHEN condition2 THEN result2
  ELSE default_result
END

-- 简单 CASE
CASE expression
  WHEN value1 THEN result1
  WHEN value2 THEN result2
  ELSE default_result
END
```

### 条件工具函数（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `IF` | `IF(condition, true_result, false_result)` | 三元分支 |
| `IFF` | `IFF(condition, true_result, false_result)` | IF 别名 |
| `NULLIF` | `NULLIF(expr1, expr2)` | 相等返回 NULL |
| `COALESCE` | `COALESCE(expr1, expr2, ...)` | 第一个非空值 |
| `IFNULL` | `IFNULL(expr, default)` | 双参数 COALESCE 别名 |
| `NVL` | `NVL(expr, default)` | 双参数 COALESCE 别名 |
| `NVL2` | `NVL2(expr, not_null_result, null_result)` | 区分空/非空返回不同值 |
| `ZEROIFNULL` | `ZEROIFNULL(expr)` | 空转为 0 |
| `NULLIFZERO` | `NULLIFZERO(expr)` | 0 转为 NULL |

### 布尔（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| 布尔字面量 | `TRUE`、`FALSE` | 布尔值 |
| `NOT` | `NOT expr` | 逻辑非 |
| `AND` | `expr1 AND expr2` | 逻辑与 |
| `OR` | `expr1 OR expr2` | 逻辑或 |

## 窗口函数

窗口函数基于 `OVER()` 定义窗口帧，行为对齐 ANSI SQL。后续查询接口文档会约束窗口函数允许出现的位置。

### 语法

```
function_name(args) OVER (
  [PARTITION BY partition_expr, ...]
  [ORDER BY order_expr [ASC|DESC] [NULLS {FIRST|LAST}], ...]
  [frame_clause]
)
```

排序项包含三部分：排序表达式、升降序、NULL 放置策略。

`OSSIE_SQL_2026` 标准：没有显式指定时，`ASC` 下 NULL 放最后，`DESC` 下 NULL 放最前面；引擎原生行为不一致时，转换器要补写 `NULLS FIRST` / `NULLS LAST`，或者报错。

帧子句支持：

- `ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`
- `ROWS BETWEEN n PRECEDING AND CURRENT ROW`
- `ROWS BETWEEN n PRECEDING AND n FOLLOWING`
- `RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW`

### 排名窗口函数（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `ROW_NUMBER` | `ROW_NUMBER() OVER (...)` | 行号 |
| `RANK` | `RANK() OVER (...)` | 带空位排名 |
| `DENSE_RANK` | `DENSE_RANK() OVER (...)` | 无空位排名 |
| `NTILE` | `NTILE(n) OVER (...)` | 分桶 |
| `PERCENT_RANK` | `PERCENT_RANK() OVER (...)` | 相对排名 0–1 |
| `CUME_DIST` | `CUME_DIST() OVER (...)` | 累积分布 |

### 偏移窗口函数（必选）

| 函数 | 语法 | 说明 |
| --- | --- | --- |
| `LAG` | `LAG(expr, offset, default) OVER (...)` | 上一行 |
| `LEAD` | `LEAD(expr, offset, default) OVER (...)` | 下一行 |
| `FIRST_VALUE` | `FIRST_VALUE(expr) OVER (...)` | 窗口第一个值 |
| `LAST_VALUE` | `LAST_VALUE(expr) OVER (...)` | 窗口最后一个值 |
| `NTH_VALUE` | `NTH_VALUE(expr, n) OVER (...)` | 第 n 个值 |

### 窗口聚合（必选）

所有标准聚合函数都可以作为窗口函数：

```
SUM(amount) OVER (ORDER BY order_date)
AVG(amount) OVER (ORDER BY order_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)
SUM(amount) OVER (PARTITION BY region)
amount / SUM(amount) OVER () * 100
```

## 类型转换

### CAST（必选）

```
CAST(expression AS target_type)
```

支持目标类型：`VARCHAR` / `STRING`、`INTEGER` / `INT` / `BIGINT`、`DECIMAL` / `NUMERIC`、`FLOAT` / `DOUBLE`、`BOOLEAN`、`DATE`、`TIMESTAMP`、`TIMESTAMP_NTZ`、`TIME`。

### TRY_CAST（推荐）

```
TRY_CAST(expression AS target_type)
```

转换失败返回 NULL，不抛出异常。

### 空安全比较

```
a = b                     -- 任意一边为 NULL 则结果为 NULL
a IS NOT DISTINCT FROM b  -- 两边都为 NULL 也视为相等
a IS DISTINCT FROM b      -- 一边 NULL 一边非 NULL 判定为不同
```

## 方言扩展

Ossie 实现方可以通过方言扩展支持额外函数。使用方言扩展时，表达式必须显式指定方言。

Ossie 标准方言必须支持；其他方言可以忽略。同一条表达式多个方言版本行为不一定一致，实现方要有确定的选择逻辑。`dialect` 是自由字符串，核心规范不枚举全部方言；非标准化目录见扩展文档。

### 声明方言表达式

标准可移植写法放在 `sql`，厂商变体放在 `nonportable_dialects`：

```
expression:
  sql: DATE_TRUNC('month', order_date)
  nonportable_dialects:
    - dialect: SNOWFLAKE
      expression: DATE_TRUNC('month', order_date)
    - dialect: BIGQUERY
      expression: DATE_TRUNC(order_date, MONTH)
```

标准方言到厂商方言映射见扩展文档。厂商可以扩展能力，但默认策略是透传未知内容。

## 窗口 ORDER BY 的 NULL 放置规则

Ossie 标准：`ASC` 默认 `NULLS LAST`，`DESC` 默认 `NULLS FIRST`。

- 引擎原生支持 `NULLS FIRST` / `NULLS LAST`，直接输出；原生默认已经匹配且不能被会话修改时，可以省略。
- 引擎不支持该语法时，自动插入排序辅助 `CASE` 表达式实现同样顺序；原生已经匹配时可省略。
- 如果引擎无法插入辅助排序键，必须报错，不能输出不符合标准顺序的 SQL。

各引擎原生默认行为见扩展文档。

## 合规等级

- **MUST（核心必选）**：规范标记为 REQUIRED 的全部函数，是最小可移植基线。
- **SHOULD（推荐）**：标记为 RECOMMENDED 的分析函数，尽量实现。
- **MAY（扩展）**：方言扩展新增函数，需要文档说明。

## ANTLR4 文法

机器可读的 ANTLR4 文法放在 `grammar/` 目录，是工具辅助；文法和本文不一致时，以本文为准。

## 版本历史

| 版本 | 日期 | 变更 |
| --- | --- | --- |
| 0.2.0.dev | 2026-07-15 | 初始草案 |
| 0.2.0.dev | 2026-10-29 | 函数名大小写不敏感；保留 `AGG`；旧表达式重命名或迁移到厂商方言 |
| 0.3.0.dev0 | 2026-11-06 | 允许模型指标通过 `AGG(dataset.metric)` 引用数据集指标 |
| 0.3.0.dev0 | 2026-11-20 | 源为度量关系时，数据集指标允许 `AGG(source.measure)` |
| 0.3.0.dev0 | 2026-11-26 | 保留 `METRIC` 用于指标定义 |

## 参考文档

- SQL:2003（ISO/IEC 9075-2:2003）
- SQL:2023（ISO/IEC 9075-2:2023）

如果你需要，我可以把这份规范整理成一份**要点速查表（适合做 Ossie 表达式引擎校验、解析器开发）**。
