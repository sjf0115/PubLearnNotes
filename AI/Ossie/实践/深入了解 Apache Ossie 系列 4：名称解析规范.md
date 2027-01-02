---
title: "名称解析全景：三层名称、位置规则与解析实现"
series: "深入了解 Apache Ossie 系列 4-2"
basedOn: "Apache Ossie 核心规范 0.3.0.dev0 第 9 章（Name Resolution）与源码拆解系列 02/04/05/07"
lang: zh-CN
summary: "表达式里写 SUM(amount)，算的到底是什么？在 Apache Ossie 里，一个名字解析到什么，不取决于名字本身，而取决于它写在哪里。本文用一个贯穿全文的零售订单案例，把规范第 9 章的名称解析机制讲透：三层名称模型、位置规则表、同名消歧约定、解析边界与编译替换，并深入 ost 参考实现看解析规则如何落地。"
---

## 1. 摘要

- 在 Apache Ossie 中，**名称解析（Name Resolution）的结论只有一句话：一个名字指向什么，由它出现的位置决定，而不是由名字本身决定**。同一个 `amount`，写在字段表达式里指源列，写在数据集作用域指标里指字段，写在模型作用域指标里必须带限定符，否则直接非法。
- 模型里的名字分三层：**源列**（文档不声明，只有数据集自己能用）、**数据集字段**（数据集唯一的公开接口）、**指标**（数据集级与模型级，都建立在字段之上）。除数据集自己的字段和数据集级指标外，没有任何东西能穿透数据集直达源列。
- 规范第 9 章用一张"名称出现位置 → 指向对象"的规则表把边界钉死。这张表是名称解析的核心交付物，本文逐行精讲，并用一个统一的零售订单案例把每一行的合法/非法写法都演示一遍。
- 名称解析错误分两类：一类会被解析器拒绝（穿透源列、缺失限定符），另一类**语法完全合法但业务语义错误**（错键 join、同名歧义）。后者才是真正危险的一类，需要夹具数据来兜底。
- 本篇是[系列 4（status 个案篇）](深入了解%20Apache%20Ossie%20系列%204：名称解析，你说的到底是哪个%20status.md)的机制补全：那篇讲"两个同名 status 怎么选"，这篇讲"名称解析的完整规则体系"。

> 本文依据未发布的 `0.3.0.dev0` 核心规范快照撰写，规范仍处于 draft 阶段，语义可能随版本调整。

## 2. 一个问题：SUM(amount) 到底算的是什么？

先摆一个真实建模场景。零售数仓里有一张订单表 `sales.public.orders`，源列包括：

| 源列 | 含义 |
|---|---|
| `o_orderkey` | 订单编号 |
| `o_custkey` | 下单客户的编号 |
| `o_totalprice` | 订单总价 |
| `total_cents` | 订单总价（以分为单位的另一种表示） |
| `amount` | 订单金额（折前） |
| `discount` | 折扣 |

还有一张客户表 `sales.public.customers`，源列是 `c_id` 和 `region`。

按 Ossie 的建模方式，我们给 `orders` 数据集声明五个字段：把 `o_orderkey` 包装成 `order_id`、把 `o_custkey` 包装成 `customer_id`、把 `o_totalprice` 包装成 `total_amount`、把 `total_cents / 100.0` 包装成 `total_usd`，再声明一个**刻意与源列同名**的计算字段 `amount`（表达式为 `amount - discount`，即折后金额）。完整模型如下：

```yaml
version: 0.3.0.dev0
name: retail
datasets:
  - name: orders
    source: sales.public.orders   # 源列：o_orderkey, o_custkey, o_totalprice, total_cents, amount, discount
    primary_key: [order_id]       # 字段名，不是 o_orderkey
    fields:
      - name: order_id
        expression:
          sql: o_orderkey
      - name: customer_id
        expression:
          sql: o_custkey
      - name: total_amount
        expression:
          sql: o_totalprice
      - name: total_usd
        expression:
          sql: total_cents / 100.0
      - name: amount              # 与源列 amount 同名，语义却是折后金额
        expression:
          sql: amount - discount
    metrics:
      - name: order_count
        expression:
          sql: COUNT(order_id)
      - name: net_revenue
        expression:
          sql: SUM(amount)        # 裸名：解析到字段 amount，即折后金额
      - name: gross_revenue
        expression:
          sql: SUM(source.amount) # source 限定：解析到源列 amount，即折前金额
  - name: customers
    source: sales.public.customers
    fields:
      - name: id
        expression:
          sql: c_id
      - name: region
        expression:
          sql: region
relationships:
  - name: orders_to_customers
    from: orders
    to: customers
    from_columns: [customer_id]   # orders 的字段，不是 o_custkey
    to_columns: [id]              # customers 的字段
    cardinality: ManyToOne
metrics:
  - name: total_revenue
    expression:
      sql: SUM(orders.total_amount)   # 模型级：必须带数据集限定
  - name: revenue_per_customer
    expression:
      sql: SUM(orders.total_amount) / COUNT(DISTINCT customers.id)
```

现在问题来了。这份模型里 `amount` 这个名字出现了三次以上，`SUM(amount)` 这样的写法也出现在指标里——**它算的到底是折前的源列 `amount`，还是折后的字段 `amount`？**

答案是：取决于写在哪里。在字段 `amount` 自己的表达式里，`amount` 指源列；在数据集级指标 `net_revenue` 里，裸名 `amount` 指字段（折后）；想引用源列必须写 `SUM(source.amount)`（如 `gross_revenue`）。三个位置、三种解析结果，而这三处的写法**全部合法**——合法不等于同义。

这份模型就是全文的统一案例。接下来我们把规则一层层展开，每一层都用案例里的真实名字对照。

## 3. 三层名称模型：源列、字段、指标

规范第 9 章把模型里的名字划分为三层：

- **源列**：数据集 `source` 引用的表、视图或查询中的列（案例里的 `o_totalprice`、`amount`、`discount`）。文档本身不声明源列；如果 `source` 是度量关系（measure relation），它的部分列属于度量值，这类列**只能由数据集级指标在 `AGG` 内部引用**。
- **数据集字段**：在数据集 `fields` 中显式声明的字段（案例里的 `order_id`、`total_amount`、`amount`）。每个字段基于本数据集的源列定义，逻辑上和视图的 `SELECT` 列表一样：只能引用 `FROM` 子句对应的列。**数据集字段就是这个数据集对外的公开接口**。
- **指标**：分数据集级（`datasets[].metrics`，案例里的 `net_revenue`）和模型级（根节点 `metrics`，案例里的 `total_revenue`），二者都基于数据集字段定义。数据集级指标还可以用 `source.column` 直接访问本数据集的源列，并通过 `AGG(source.measure)` 对源度量列聚合。

```mermaid
graph TB
    subgraph 源列层["源列层 仅数据集内部可见"]
        S1["o_totalprice"]
        S2["amount"]
        S3["discount"]
    end
    subgraph 字段层["字段层 数据集的公开接口"]
        F1["total_amount"]
        F2["amount 折后"]
    end
    subgraph 指标层["指标层"]
        M1["数据集级 net_revenue"]
        M2["模型级 total_revenue"]
    end
    S1 --> F1
    S2 --> F2
    S3 --> F2
    F2 --> M1
    F1 --> M2
```

> *图 1：案例中三个名字的三层旅程*

这套分层最重要的推论是**不可穿透原则**：除数据集自己的字段和数据集级指标外，外部不能穿透数据集直接访问源列。具体到案例：

- 模型级指标写 `SUM(orders.o_totalprice)`——**非法**。`o_totalprice` 是源列，从未作为字段暴露；模型级指标只能引用 `orders.total_amount`。
- 关联关系写 `from_columns: [o_custkey]`——**非法**。`from_columns` 装的是字段名，应写 `customer_id`。
- 主键写 `primary_key: [o_orderkey]`——**非法**。键引用的也是字段名，应写 `order_id`。

穿透被禁止的另一个方向同样成立：**数据集没有声明任何字段时，键、关联关系、模型级指标都无法引用它**——因为公开接口是空的（但该数据集自己的数据集级指标仍可访问源列）。字段声明不是装饰，它是数据集参与模型其余部分的前提。

还有一条容易忽略的命名空间规则：**同一个数据集内，字段名和数据集级指标名共享一个命名空间**，合起来必须唯一。案例里 `orders` 的字段（`order_id`、`amount` 等）和指标（`net_revenue` 等）不能重名——因为它们都会以 `orders.xxx` 的形态被外部引用，重名会让限定名产生歧义。

## 4. 位置规则表：写在哪里，决定指向什么

三层模型落地成一张可执行的规则表。规范第 9 章的原文表格如下，右列补充了案例对照：

| 名称出现位置 | 指向对象 | 案例对照 |
|---|---|---|
| 字段表达式 `expression` | 同数据集源列，且不能是度量列 | `total_amount` 的表达式写 `o_totalprice` ✓；写 `total_revenue`（指标）✗ |
| `primary_key`、`unique_keys` | 同数据集字段 | `primary_key: [order_id]` ✓；`[o_orderkey]` ✗ |
| `relationships[].from_columns` | `from` 数据集的字段 | `from_columns: [customer_id]` ✓；`[o_custkey]` ✗ |
| `relationships[].to_columns` | `to` 数据集的字段 | `to_columns: [id]` ✓ |
| 数据集级指标表达式 | 裸名：本数据集字段；`source.column`：源列；`AGG` 内：源度量 `source.measure` | `SUM(amount)` → 字段；`SUM(source.amount)` → 源列 |
| 模型级指标表达式 | `dataset.field`：指定数据集的字段；`AGG` 内：数据集级指标 `dataset.metric` | `SUM(orders.total_amount)` ✓；裸名 `SUM(total_amount)` ✗ |

逐行展开几个关键点。

**第一行：字段表达式只看源列。** 字段表达式里的名字解析到同数据集的源列，不能引用其他字段（当前版本不支持字段引字段），也不能引用度量列——字段本身不是度量。案例里字段 `amount` 的表达式 `amount - discount` 引用了两个源列；如果试图写 `total_amount - discount`，`total_amount` 是字段不是源列，非法。

**第二至四行：键与关系列引用字段名。** 这里有一条大小写规则：不带引号的字段名解析时**大小写不敏感**。所以 `unique_keys: [[email, EMAIL]]` 等于把同一个字段命名两次，属于非法重复引用；两处 `unique_keys` 若以任意顺序、任意大小写命名同一组字段，属于冗余而非错误，校验器报 warning 不报 error。

**第五行：数据集级指标的三种引用形态。** 裸名一定是本数据集声明的字段；源列必须写 `source.column` 限定，且 `source` 限定符大小写不敏感（`source.amount` 与 `SOURCE.amount` 指向同一列）；源度量只能出现在 `AGG` 内部，写法 `AGG(source.measure)`。有一个微妙的例外：**`source` 并不是保留字**——如果某个数据集恰好声明了一个名叫 `source` 的字段，那么在这个数据集里裸名 `source` 指字段，该数据集的指标从此无法再引用源列。

**第六行：模型级指标必须带限定。** 即使全模型只有一个数据集含有某字段，模型级指标也不能省略数据集限定——`SUM(total_amount)` 非法，必须写 `SUM(orders.total_amount)`。模型级指标不能引用源列（`SUM(orders.source.amount)` 这种形态不存在）；复用数据集级指标的唯一方式是 `AGG(orders.net_revenue)`，且 `AGG` 调用不能附带 `FILTER (WHERE ...)` 子句。直接写 `orders.net_revenue`、对字段做 `AGG`、对模型级指标做 `AGG`，全部非法。

```mermaid
graph LR
    A["写下名字 amount"] --> B{"在哪个位置"}
    B --> C["字段表达式内<br/>解析到源列"]
    B --> D["数据集级指标内<br/>裸名解析到字段"]
    B --> E["数据集级指标内<br/>source 限定解析到源列"]
    B --> F["模型级指标内<br/>必须写 orders.amount"]
```

> *图 2：同一个名字的解析决策路径*

## 5. 同名碰撞与消歧约定

案例里最刁钻的构造，是字段 `amount` 与源列 `amount` 同名。规范为此给出了完整的消歧约定——**如果字段与源列同名**：

1. 在该数据集的**字段表达式内部**，这个名字指向**源列**；
2. 在**其他所有位置**，这个名字指向**字段**；
3. 数据集级指标仍可通过 `source.amount` 引用源列。

把案例中每个出现 `amount` 的位置逐一对照：

| 出现位置 | 写法 | 解析结果 |
|---|---|---|
| 字段 `amount` 的表达式 | `sql: amount - discount` | 源列 `amount` 减源列 `discount` |
| 数据集级指标 `net_revenue` | `SUM(amount)` | 字段 `amount`（折后金额） |
| 数据集级指标 `gross_revenue` | `SUM(source.amount)` | 源列 `amount`（折前金额） |
| 模型级指标（假设新增） | `SUM(orders.amount)` | 字段 `amount`（折后金额） |

第 1 条和第 2 条的组合值得玩味：字段 `amount` 的表达式引用源列 `amount`，这是**自引用式定义**，和视图 `SELECT amount - discount AS amount` 完全同构——定义处看的是底表，定义完成后对外暴露的是新语义。所以 `net_revenue` 算的是折后、`gross_revenue` 算的是折前，两个指标都合法，但业务含义不同。如果有人把 `gross_revenue` 里的 `source.` 前缀删掉，文档依然通过 schema 校验，数字却悄悄变了——这类错误只有语义校验器或夹具对照能抓住（第 8 节展开）。

**跨数据集的同名靠限定符区分。** 如果 `customers` 也声明了一个字段 `amount`（比如客户账户余额），模型级指标里 `orders.amount` 与 `customers.amount` 是两个不同的对象，限定符就是消歧手段；而在各自的数据集级指标里，裸名 `amount` 各指各的字段，互不干扰——数据集级指标的所有解析都限定在本数据集内部。

**大小写规范化是另一层消歧规则。** 表达式语言 `OSSIE_SQL_2026` 基于 ANSI SQL:2003，常规标识符大小写不敏感：`amount`、`Amount`、`AMOUNT` 是同一个名字。引号标识符则不同：常规 `amount` 规范化为大写 `AMOUNT`；`"AMOUNT"` 强制匹配规范化形式，仍命中同一列；而 `"amount"` 是精确小写匹配，**命不中**按常规 `amount` 建的列。规范因此建议：为了可移植，尽量用简单标识符，少用引号名。

## 6. 解析边界：不支持清单与编译替换

### 6.1 当前版本不支持的引用形态

规范第 9 章明确列出三条当前版本不支持的能力——写了就是非法，不是"不推荐"：

- **字段表达式引用其他字段**，无论同一数据集还是跨数据集。案例里字段 `total_usd` 只能从源列算（`total_cents / 100.0`），不能写 `total_amount / 100.0` 引用兄弟字段。
- **指标引用另一个指标**，唯一例外是模型级指标通过 `AGG(dataset.metric)` 复用数据集级指标。想基于 `net_revenue` 再算一个模型级比率，只能写 `AGG(orders.net_revenue) / COUNT(DISTINCT customers.id)`，不能写 `orders.net_revenue / ...`。
- **把另一个数据集作为 `source`**。数据集的 `source` 只能是表、视图、查询或度量关系，不能是模型内的另一个数据集。

这三条限制的动机是同一个：保持解析规则的**单层性**。名字只在"源列 → 字段 → 指标"单向一层内解析，不存在链式展开，任何消费方的解析器都不需要做递归替换。未来版本可能放开，但 `0.3.0.dev0` 的规则就是如此。

### 6.2 消费方的编译替换规则

名称解析不只服务校验，还服务**SQL 生成**。如果消费方直接针对源表生成 SQL（而不是针对语义层），规范规定了机械的替换规则：每个字段引用替换为该字段的表达式，每个 `source.column` 引用替换为原始列。用案例完整走一遍：

| 模型里的写法 | 编译产物（对 `sales.public.orders` 执行） |
|---|---|
| `SUM(orders.total_amount)` | `SUM(o_totalprice)` |
| `SUM(orders.amount)` | `SUM(amount - discount)` |
| `SUM(orders.total_usd)` | `SUM(total_cents / 100.0)` |
| 数据集级指标 `SUM(source.amount)` | `SUM(amount)` |

第二行是同名消歧在编译端的体现：字段引用 `orders.amount` 被替换成字段表达式 `amount - discount`，而表达式里的 `amount` 又落到源列——两层替换各按各的规则，结果不歧义。

对源度量的引用则走 `AGG` 通道：数据集级指标 `AGG(source.total_revenue)` 编译为在该数据集 `source` 上执行的 `AGG(total_revenue)`。这里还有一条**校验分工**规则（Metric Scoping 规则 9）：Ossie 文档本身不声明哪些源列是度量，所以文档校验只检查 `AGG` 的语法形式；生成 SQL 的消费方必须拒绝非法引用——在 `AGG` 外部访问度量列、对非度量列使用 `AGG`——并且**不得把 `AGG` 自动替换成普通聚合**，可以拒绝不支持的 source。

```mermaid
graph LR
    A["模型级引用<br/>SUM orders.total_amount"] --> B["字段引用替换为表达式<br/>SUM o_totalprice"]
    C["数据集级引用<br/>SUM source.amount"] --> D["source 限定剥除<br/>SUM amount"]
    B --> E["对源表执行的 SQL"]
    D --> E
```

> *图 3：两条编译替换路径*

## 7. 实现层：参考实现如何做名称解析

规范写了规则，参考实现（ossie 仓库的 Python SDK 与 ost 测试引擎）如何落地？以下结论均来自[源码拆解系列](../源码解读/)对 `0.3.0.dev0` 快照的精读。

**SDK 层：文档契约校验。** `python/src/ossie/models.py` 用 Pydantic 模型承载文档结构，键引用的大小写不敏感规则由挂在 `primary_key` 与每个 `unique_keys` 定义上的 `_distinct` AfterValidator 强制执行——重复命名同一字段（含大小写变体）在加载期即被拒绝。这是"把失败往上游推"的设计：脏文档在 `from_ossie_yaml` 阶段就死掉，不会流到解析器。

**Layer 3 lowering：名字解析的错误行序。** `ost/src/ossie_ost/lowering.py`（941 行）把宽表查询（只报维度、指标、过滤条件的 JSON 请求）lowering 成 Layer 2 查询。它的错误检查严格按规范第 8 节的表格行序执行：多过滤器、空查询、**名字解析（`_resolve`）**、维度指标错位、过滤器三类违规、模型指标三类违规、路径类错误，依次落在 `lower()`、`_resolve`、`_check_filter`、`_check_model_metrics`、`_check_paths` 里，`LoweringError` 的消息以错误码开头。错误行序是规范钉死的——合规实现可以拒绝查询，但不得改变错误优先级。

Layer 3 的引用有三种形态：`dataset.field`、`dataset.metric`、模型级指标裸名。值得注意的设计是：**由于 Layer 1 规定字段与数据集级指标共享命名空间，这三种引用天然无歧义**，标识符按 Layer 1 的规范化规则比较。换句话说，第 3 节那条"共享命名空间"规则不是形式主义——它正是消费端引用可以免限定消歧的前提。

**ost 展开器：保留字的解析纪律。** `ost/src/ossie_ost/expander.py` 处理 Layer 2 查询里的 `METRIC` 与 `AGG` 两个保留构造：`METRIC` 只在 `OSSIE_SQL_2026` 方言保留且只有调用形态保留——字段、指标、列、视图都可以叫 `metric`，限定调用 `main.metric(x)` 是普通数据库函数；`AGG(m)` 替换成指标的 sql 表达式，名字冲突用 `find_new_name` 加后缀解决。展开按"内层 SELECT 优先"的顺序遍历 AST，保证子查询与 CTE 的 measure 先被解析，外层才知道输入携带什么——这是解析顺序依赖的一个真实工程样本。

```mermaid
graph TB
    A["Ossie 模型文档"] --> B["SDK 加载校验<br/>_distinct 等 AfterValidator"]
    B --> C["Layer 3 lowering<br/>_resolve 名字解析"]
    C --> D["Layer 2 展开器<br/>METRIC 与 AGG 保留字处理"]
    D --> E["对源表执行的 SQL"]
```

> *图 4：名称解析在参考实现中的三道关卡*

## 8. 实操校验：用夹具把解析结果钉死

规则讲完了，但第 5 节埋了一个隐患：**删掉 `source.` 前缀、写错 join 键，这类错误语法上完全合法，schema 校验器照样放行**。抓它们的办法是夹具数据——刻意让每个数字互不相同，错误引用立刻显形。

给案例配一份最小夹具（3-4 行订单 + 2 个客户，客户 103 刻意缺失以演示未匹配）：

```sql
WITH orders(o_orderkey, o_custkey, o_totalprice, total_cents, amount, discount) AS (
  VALUES (1, 101, 500.00, 50000, 480, 30),
         (2, 102, 300.00, 30000, 300, 0),
         (3, 101, 200.00, 20000, 210, 10),
         (4, 103, 100.00, 10000, 90, 10)
),
customers(c_id, region) AS (
  VALUES (101, 'EAST'), (102, 'WEST')
)
SELECT
  SUM(o_totalprice)       AS total_revenue_expected,   -- 模型级 total_revenue：1100.00
  SUM(amount)             AS gross_revenue_expected,   -- source.amount 折前：1080
  SUM(amount - discount)  AS net_revenue_expected,     -- 字段 amount 折后：1030
  SUM(total_cents / 100.0) AS total_usd_expected       -- total_usd：1100.00
FROM orders;
```

四个期望值：**1100.00 / 1080 / 1030 / 1100.00**。三个互不相同的数字对应三种解析路径：`total_revenue` 走字段 `total_amount`（源列 `o_totalprice`），`gross_revenue` 走 `source.amount`（源列），`net_revenue` 走字段 `amount`（表达式 `amount - discount`）。任何一处解析写错，对应数字就会串位——比如把 `gross_revenue` 的 `source.` 删掉，它会算出 1030 而不是 1080。

再验证错键 join。把关联的 `from_columns` 从 `customer_id` 改成 `order_id`（订单编号对客户编号）——两个名字都是合法字段，解析器无法拒绝这个业务上错误的键：

```sql
WITH orders(o_orderkey, o_custkey, o_totalprice, total_cents, amount, discount) AS (
  VALUES (1, 101, 500.00, 50000, 480, 30),
         (2, 102, 300.00, 30000, 300, 0),
         (3, 101, 200.00, 20000, 210, 10),
         (4, 103, 100.00, 10000, 90, 10)
),
customers(c_id, region) AS (
  VALUES (101, 'EAST'), (102, 'WEST')
)
SELECT o.o_orderkey, c.region
FROM orders o
LEFT JOIN customers c ON o.o_orderkey = c.c_id   -- 错键：order_id 对 id
ORDER BY o.o_orderkey;
```

结果：4 行照样返回，`region` 全部为 null（订单编号 1-4 匹配不上客户编号 101-102）。**行数为 4 可能掩盖所有客户都未匹配的事实**——这就是为什么评审关联关系时要检查实际的连接值，而不是只看行数。顺带一提，夹具里客户 103 不存在，即使正确的键 `o.o_custkey = c.c_id` 也会让订单 4 的 region 为 null，这是数据问题而非模型问题，两者的 null 形态在夹具里可以区分开。

最后是校验分工的结论：**JSON Schema 校验器只能确认表达式里放的是一串字符串**，它对 `SUM(orders.o_totalprice)`、`SUM(total_amount)`（缺限定）、错键 join 全部放行。想抓住引用错误，要么用语义校验器解析引用，要么在支持该修订版本的读取器中编译表达式。一个实用的工程习惯：在合法示例旁边刻意留一个非法示例（比如 `SUM(orders.o_totalprice)`），观察你的工具链是否报错——这能立刻判断工具是真正在解析表达式，还是仅仅把它当文本存储。

## 9. 复盘：常见踩坑清单

把全文的坑集中列一遍，按危险程度排序：

1. **同名歧义静默出错**：字段与源列同名时，删掉或加上 `source.` 前缀会改变指标语义，但文档依然合法。防线：夹具对照（第 8 节的 1100/1080/1030 三数字法）；更根本的防线是建模时避免同名——给字段起 `net_amount` 这样的名字，歧义从源头消失。
2. **错键 join 语法合法**：`from_columns: [order_id]` 对 `to_columns: [id]`，名字都存在，解析器放行，业务全错。防线：检查 join 后的实际匹配值，别只看行数。
3. **穿透源列被解析器拒绝，但拒绝得不够早**：`SUM(orders.o_totalprice)`、`primary_key: [o_orderkey]` 这类错误，JSON Schema 校验器不报，要到语义校验或编译阶段才暴露。防线：CI 里跑语义校验器；工具链自检用"非法示例哨兵"。
4. **模型级指标缺限定**：`SUM(total_amount)` 即使全模型只有一个同名字段也非法。这条被拒绝得干脆，但转换器迁移时容易把数据集级写法原样搬到模型级。
5. **大小写与引号陷阱**：键引用大小写不敏感（`[email, EMAIL]` 是非法重复）；表达式里 `"amount"`（引号小写）命不中常规 `amount` 列。防线：遵循规范建议，用简单标识符，少用引号名。
6. **`AGG` 的三条纪律**：参数必须是对度量的单次引用（`AGG(a + b)` 非法）；不得带 `FILTER (WHERE ...)`；消费方不得把 `AGG` 替换成普通聚合。
7. **共享命名空间冲突**：同一数据集内字段名与数据集级指标名重名，SDK 加载期即拒绝——这条踩了会立刻报错，反而是最安全的一类。

## 10. 相关阅读

- [深入了解 Apache Ossie 系列 4：名称解析，你说的到底是哪个 status](深入了解%20Apache%20Ossie%20系列%204：名称解析，你说的到底是哪个%20status.md)——本篇的案例姊妹篇，跨数据集同名 `status` 的歧义个案
- [深入了解 Apache Ossie 系列 2：指标放在哪一层，数据集作用域 vs 模型作用域](深入了解%20Apache%20Ossie%20系列%202：指标放在哪一层，数据集作用域%20vs%20模型作用域.md)——指标作用域九条规则的完整展开
- [深入了解 Apache Ossie 系列 3：如何写出可移植的 SQL 表达式](深入了解%20Apache%20Ossie%20系列%203：如何写出可移植的%20SQL%20表达式？.md)——OSSIE_SQL_2026 标识符规范化与表达式纪律
- [Apache Ossie 模型规范](../原理/Apache%20Ossie%20模型规范.md)——第 9 章名称解析、第 6 章指标作用域的规则原文
- [Apache Ossie 源码拆解 02：语义模型格式与可移植表达式](../源码解读/Apache%20Ossie%20源码拆解%2002：语义模型格式与可移植表达式.md)——三层名字与九条 scoping 规则的源码级精读
- [Apache Ossie 源码拆解 05：Layer 3 宽表查询 Lowering 与自动 Join](../源码解读/Apache%20Ossie%20源码拆解%2005：Layer%203%20宽表查询%20Lowering%20与自动%20Join.md)——`lowering.py` 的 `_resolve` 与错误行序
- [Apache Ossie 源码拆解 07：ost 参考展开器与 SQL 测试引擎](../源码解读/Apache%20Ossie%20源码拆解%2007：ost%20参考展开器与%20SQL%20测试引擎.md)——保留字解析纪律与幂等测试工作流
