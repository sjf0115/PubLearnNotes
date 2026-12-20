# 营收 650 还是 350？一个例子看懂 Gravitino 2.0 语义模型

> 来源：微信公众号「Apache Gravitino」 · 原作者：Mark Hoerth（Datastrato 产品负责人）· 2026年12月11日
> 原文链接：https://mp.weixin.qq.com/s/dio5KLFoK63uFLxgQi0khQ
> 本文译自 Datastrato 官网博客，英文原文见文末「阅读原文」及参考链接。

Mark Hoerth *2026年12月11日 17:58*

本文译自 Datastrato 官网博客，原作者 Mark Hoerth。英文原文见文末「阅读原文」。

2026 年 12 月

Apache Gravitino™ 2.0 将 Apache Ossie (incubating) 的语义模型和本体纳入 catalog 治理，作为业务语义层的一部分。本体支持处于实验阶段。本文用一个小例子走完整个流程，从零售语义模型出发，编译出 SQL，再为模型定义本体，并展示 Agent 如何使用这三者。例子中，一种常见的手写 JOIN 算得 EAST 地区营收为 650，而通过 Ossie 编译得到的查询给出了正确结果 350。Apache Ossie<sup>[1]</sup> · Gravitino 2.0 业务语义层<sup>[2]</sup>

## 为什么需要统一口径

用三个工具查上季度营收，有时会得到三个数字。每个工具都会自己编写 SQL、选择关联条件并应用过滤条件。Agent 每次收到问题都会重新生成 SQL，让这种差异更容易出现。Apache Ossie 把业务口径写成一份开放格式的定义，供引擎、BI 工具和 Agent 共用。

Ossie 的前身是 Open Semantic Interchange（OSI），由 Snowflake、Salesforce、dbt Labs 等发起。规范以 Apache 2.0 许可证发布，项目于 2026 年 6 月以 Apache Ossie (incubating) 的身份进入 Apache 孵化器。

Ossie 规范分为以下几层。Ossie 分层规范<sup>[3]</sup>

| Ossie 层级 | 定义内容 | 示例 |
| --- | --- | --- |
| 第 1 层（语义模型） | 用一份 YAML 文件定义数据集、字段、关系和指标 | 净营收只统计已完成的订单 |
| 第 2 层和第 3 层（语义查询） | 按名称指定指标、维度和过滤条件 | 按地区查询净营收 |
| 第 4 层（本体） | 业务概念及其关系，以及它们到语义模型的映射 | `Order` 由 `Customer` 下单 |

Gravitino 2.0 将语义模型和本体与所描述的数据一同纳入 catalog，按其他 catalog 对象的方式治理，并通过 MCP 提供给 Agent。采用 Apache 许可证的编译器可以将第 3 层的查询转换为 SQL。语义模型采用 Ossie 0.2 草案格式，本体采用 0.3 草案格式。

## 用语义模型统一定义指标

语义模型是 Ossie 的第 1 层，其他层都建立在它之上。查询只能引用模型中定义的指标，本体也只能将概念映射到模型声明的数据集。

下面是一个小型零售业务的完整模型。订单在湖仓的 Iceberg 表中，客户在使用 PostgreSQL 的 CRM 中，模型会读取这两处数据。

```yaml
version: "0.2.0.dev0"
name: retail_sales
datasets:
  - name: orders
    source: lakehouse.sales.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: order_id
      - name: customer_id
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: cust_key
      - name: amount
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: net_cents / 100.0
      - name: status
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: status
  - name: customers
    source: crm.public.customers
    fields:
      - name: customer_id
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: id
      - name: region
        expression:
          dialects:
            - dialect: ANSI_SQL
              expression: sales_region
relationships:
  - { name: orders_to_customers, from: orders, to: customers,
      from_columns: [customer_id], to_columns: [customer_id] }
metrics:
  - name: net_revenue
    expression:
      dialects:
        - dialect: ANSI_SQL
          expression: SUM(orders.amount) FILTER (WHERE orders.status = 'completed')
    ai_context: { synonyms: [sales, income] }
  - name: revenue_per_customer
    expression:
      dialects:
        - dialect: ANSI_SQL
          expression: SUM(orders.amount) / COUNT(DISTINCT customers.customer_id)
```

文件的各部分分工如下。

| 部分 | 内容 | 示例 |
| --- | --- | --- |
| 数据集 | 模型读取的表，以 catalog、schema 和表名指定 | `lakehouse.sales.orders`、`crm.public.customers` |
| 字段 | 在列上定义的具名表达式 | `cust_key` 对应 `customer_id`，金额单位由美分换算为美元 |
| 关系 | 一次声明、供各查询复用的关联键 | 订单通过 `customer_id` 关联客户 |
| 指标 | 带过滤条件的聚合计算 | `net_revenue` 只统计已完成的订单 |
| AI 上下文 | 帮助 Agent 选对指标的同义词和指令 | 用户问「sales」时，Agent 可以找到 `net_revenue` |

### 模型也是 catalog 对象

在 Gravitino 2.0 中，语义模型存放在 schema 中，和它描述的表一样由 catalog 管理。下面将前面的文件导入 `sales` catalog 的 `mart` schema。

```bash
curl -X POST -H "Accept: application/vnd.gravitino.v1+json" \
  -H "Content-Type: application/yaml" --data-binary @retail_sales.ossie.yaml \
  http://localhost:8090/api/metalakes/example/catalogs/sales/schemas/mart/semantic-models/ossie
```

导入时，Gravitino 会检查每个数据集在 metalake 中是否对应实际存在的表或视图。只要有一个无法解析，就会拒绝导入。向同一模型的 `/ossie` 路径发送 GET 请求，可以将它重新导出为 Ossie 文档。也可以通过原生 REST API、Java 和 Python 客户端，以及 Gravitino MCP Server 访问模型。Gravitino MCP Server 文档<sup>[4]</sup>

作为 catalog 对象，模型具备以下能力。

- **所有者和授权。** 创建、使用和修改模型分别有独立权限。
- **标签和策略。** 可以为模型分类，通过标签关联策略。
- **业务域、术语表和知识库。** 可以将模型加入业务域、将术语绑定到模型的指标，并把知识库文章关联到模型。
- **指标发现。** 一次调用就能列出一个 schema 下所有模型的指标。Agent 无需事先知道 `net_revenue` 属于哪个模型。

```bash
curl -X GET -H "Accept: application/vnd.gravitino.v1+json" \
  'http://localhost:8090/api/metalakes/example/catalogs/sales/schemas/mart/semantic-model-metrics?details=true'
```

读取模型不授予底层表的访问权限。执行 SQL 时，数据源上的权限仍然生效。

## 按名称请求指标，生成 SQL

调用方只需提供指标和维度的名称。Datastrato Ossie 编译器会读取模型，生成 SQL，包括所需的关联键和列名。编译器采用 Apache 许可证，通过独立仓库发布。Ossie 编译器仓库<sup>[5]</sup>

```bash
semantic-query-compiler compile \
  --model retail_sales.ossie.yaml \
  --dialect trino \
  --metrics net_revenue \
  --dimensions customers.region
```

编译器从模型取出三项信息。关联条件来自 `orders_to_customers` 关系，物理列 `cust_key` 和 `sales_region` 来自字段定义，「只统计已完成订单」的过滤条件来自指标定义。下面是它为 Trino 生成的 SQL。

```sql
SELECT r.region,
       SUM(o.net_cents / 100.0)
         FILTER (WHERE o.status = 'completed')
         AS net_revenue
FROM lakehouse.sales.orders AS o
LEFT JOIN (
  SELECT DISTINCT id AS customer_id,
         sales_region AS region
  FROM crm.public.customers
) AS r ON o.cust_key = r.customer_id
GROUP BY r.region
```

同一个请求，不论来自仪表板、Notebook 还是 Agent，每次都编译成同一条 SQL。

### 每笔订单只统计一次

上面 SQL 中的 `SELECT DISTINCT` 用于去重。模型规定每笔订单对应一位客户，实际数据却可能有重复。假设 CRM 中的客户 C1 出现两次，一条来自迁移，另一条来自重新导入，两条记录都属于 EAST 地区。手写关联查询常见的写法如下。

```sql
SELECT c.sales_region, SUM(o.net_cents / 100.0)
FROM lakehouse.sales.orders o
LEFT JOIN crm.public.customers c
  ON o.cust_key = c.id
WHERE o.status = 'completed'
GROUP BY c.sales_region
```

C1 的两条客户记录会分别与 C1 的每笔订单匹配，导致每笔订单被统计两次。编译器先对客户和地区的组合去重，再执行关联，因此每笔订单只统计一次。

| 地区 | 手写 JOIN | 从模型编译 |
| --- | --- | --- |
| EAST | 650 | 350 |
| WEST | 300 | 300 |

手写查询将 EAST 地区的结果多算了 300，结果本身看不出这个问题。编译后的查询在有这类重复记录时仍能算出正确结果。

Explain 用模型里的名称（而不是物理列名）展示编译器选的计划。

```text
Branch orders
  Join orders_to_customers (LEFT) to customers
    Look up distinct (customer_id, region)
  Aggregate orders.net_revenue
Output region, net_revenue
```

工程师审核 Agent 的答案时，可以直接从计划中看出用了哪些关联、在哪里去重，无需反推 SQL。

## 用本体描述业务概念

语义模型描述数据，包括数据集、列和指标。本体描述业务中的各类事物，以及这些事物之间的关系。术语表帮助人理解一个词的含义，本体则告诉软件可以据此推导出什么结论。

本体包含三个部分。

- **概念。** 业务中的一类事物，例如 `Customer` 或 `Order`。概念可以是实体类型，也可以是订单编号、金额等值类型。
- **关系。** 有名称的关联，可以双向解读。例如，`Order` 由 `Customer` 下单，而 `Customer` 可以下单多笔 `Order`。
- **继承。** 一个概念可以是另一个概念的子类。例如，高级客户属于 `Customer`，因此会继承 `Customer` 的所有关系。

### 定义本体

在 Gravitino 2.0 中，本体属于 metalake，可以由其中的各个 catalog 和语义模型共用。下面的销售本体定义了两个概念和它们之间的关系。

```yaml
version: 0.3.0.dev0
name: Sales
ontology:
  - concept: Customer
    type: EntityType
    identify_by: [id]
    relationships:
      - name: id
        roles: [concept: Integer]
        multiplicity: OneToOne
        verbalizes: ["{Customer} has id {Integer}"]
  - concept: Order
    type: EntityType
    identify_by: [nr]
    relationships:
      - name: nr
        roles: [concept: Integer]
        multiplicity: OneToOne
        verbalizes: ["{Order} has number {Integer}"]
      - name: placed_by
        roles: [concept: Customer]
        multiplicity: ManyToOne
        verbalizes: ["{Order} is placed by {Customer}"]
```

这份文件规定，每位 `Customer` 恰好有一个 ID，每笔 `Order` 恰好有一个编号，每笔 `Order` 由一位 `Customer` 下单，而一位 `Customer` 可以下达多笔 `Order`。文件中的字段各有用途。

| 字段 | 含义 | 示例 |
| --- | --- | --- |
| `concept` | 为一类业务事物命名 | `Customer`、`Order` |
| `type` | `EntityType` 表示用某个值标识的现实事物，例如用 ID 标识的客户。`ValueType` 表示值本身，例如订单编号或金额 | `Customer` 和 `Order` 都是实体类型 |
| `identify_by` | 指定用哪条关系区分同一概念的不同实例，作用类似于表中的主键 | `Customer` 通过 ID 标识，`Order` 通过编号标识 |
| `relationships` | 概念参与的各项具名关系 | `id`、`nr`、`placed_by` |
| `roles` | 列出关系的另一端。`Integer` 是 Ossie 的内置值类型之一 | `Order` 由 `Customer` 下单 |
| `multiplicity` | 表示关系的基数。`ManyToOne` 表示每笔 `Order` 至多对应一位 `Customer`。`OneToOne` 表示两个方向都至多对应一个实例 | 每笔订单对应一位客户，每笔订单有一个编号，一个编号也只对应一笔订单 |
| `verbalizes` | 用句子表述关系，花括号内是概念名称 | `"{Order} is placed by {Customer}"` |

对 Agent 来说，其中三个字段尤其有用。`verbalizes` 让语言模型可以直接用自然语言理解关系，不必去猜字段名。`multiplicity` 告诉软件哪些结论成立，例如每笔订单只对应一位客户，这是防止 JOIN 重复统计订单所依据的关系。`identify_by` 说明如何在不同系统的模型中识别同一位 `Customer`，这样两个模型就可以映射到同一个概念。

### 将本体映射到语义模型

本体独立于具体的表。每个语义模型将自己的字段映射到本体概念。这里的 `retail_sales` 声明了 `Customer` 和 `Order` 的数据分别来自哪里，以及哪个字段对应「由客户下单」的关系。

```yaml
version: 0.3.0.dev0
name: retail_mapping
ontology_ref: { name: Sales }
semantic_model_ref: { name: retail_sales }
concept_mappings:
  - concept: Customer
    object_mappings:
      - expression: customers.customer_id
  - concept: Order
    link_mappings:
      - object_mapping: { expression: orders.order_id }
        children:
          - object_mapping:
              concept: Customer
              expression: orders.customer_id
            relationship: placed_by
```

映射将概念关联到对应的数据。

| 字段 | 作用 | 示例 |
| --- | --- | --- |
| `ontology_ref`、`semantic_model_ref` | 指定关联的本体和语义模型 | `Sales` 和 `retail_sales` |
| `object_mappings` | 指定用于标识概念实例的字段 | `customers.customer_id` 的每个值标识一位 `Customer` |
| `link_mappings` | 指定承载概念间关系的字段 | `orders.order_id` 的每个值标识一笔 `Order` |
| `children` 与 `relationship` | 使用同一行的另一个字段补全关系 | 通过 `placed_by` 将该 `Order` 关联到 `orders.customer_id` 标识的 `Customer` |

映射在既有语义模型和数据之上补充了业务含义。`orders.customer_id` 既是关联到 `customers` 的列，也标识下单这笔订单的 `Customer`。

另一个模型也可以将自己的字段映射到相同的 `Customer` 和 `Order`，例如基于另一个数据仓库构建的退货模型。原本独立设计的模型由此可以共用一套业务词汇。

### Gravitino 会检查什么

- **引用的名称必须存在。** 映射所用的概念、标识符和关系都必须能在本体中找到。
- **保护正在使用的映射。** 如果修改本体会破坏现有映射，Gravitino 会拒绝修改，并在错误中列出受影响的映射。因此，重命名 `Order` 时，引用它的模型不会在没有提示的情况下失去映射。
- **分别控制权限。** 创建、使用和修改本体各有独立权限。

Gravitino 2.0 的本体支持处于实验阶段，基于 Ossie 0.3 本体草案。Ossie 规范仍在演进，Gravitino 会继续跟进。团队已经可以着手梳理和建模自己的业务概念，随着规范完善积累实践经验。

## Agent 如何使用这些定义

用户用业务语言向 Agent 查询各地区的营收。Agent 分四步处理，由 Gravitino MCP 工具和编译器提供支持。

| 步骤 | Agent 做什么 | 使用什么 |
| --- | --- | --- |
| 1、接收问题 | 接收以 `Order` 和 `Customer` 等业务概念描述的问题 | 用户提示词 |
| 2、寻找模型 | 查询哪些语义模型映射了 `Order` 和 `Customer`。Gravitino 只返回调用者有权查看的映射 | `list_mappings_by_ontology`、`load_ontology_mapping` |
| 3、选择指标 | 选择 `retail_sales`，按 `customers.region` 查询 `net_revenue` | `load_semantic_model`、`list_metric_infos` |
| 4、编译 | 生成一条 SQL，关联条件来自模型 | Ossie 编译器 |

在 2.0 中，Agent 先从概念找到语义模型，再编译指标查询。目前还不支持直接编译用概念表达的查询。

MCP Server 通过 HTTP 运行或部署在 Gravitino MCP Gateway 后面时，每次 MCP 调用都以用户身份执行。因此，Agent 只能看到该用户有权访问的模型、映射和指标。Gravitino MCP Gateway<sup>[6]</sup>

需要完整 OWL 推理的团队可以继续在 Apache Jena 中执行推理，再通过 IRI 将各个 Ossie 概念与 Gravitino 关联起来。Apache Gravitino 2.0 的发版博客介绍了这种接法，并演示了 Jena 的推理结果如何触发列掩码。Apache Jena 与 Gravitino<sup>[7]</sup> · Apache Gravitino 2.0 发版博客<sup>[8]</sup>

## 动手试试

- Apache Gravitino 2.0：github.com/apache/gravitino
- Ossie 编译器：github.com/datastrato/gravitino-ossie-compiler
- 语义模型文档：gravitino.apache.org/docs/2.0.0/semantic-models
- 本体与映射文档：gravitino.apache.org/docs/2.0.0/ontologies-and-mappings
- Apache Ossie：github.com/apache/ossie

Mark Hoerth 是 Datastrato 的产品负责人。Apache Gravitino 最初由 Datastrato 创建。

![图片](https://mmbiz.qpic.cn/mmbiz_jpg/1AyoRkSmpBOxhhceAaZ3zpf5Ew4c0ia3Qjcwt1NxFDsmpIFL510jQ6n0w0vDic5pZ42jTEeMTdAEmfKd0Z3ufFrpUtpNASa1htb6sXCoUD4bI/640?wx_fmt=jpeg&from=appmsg&watermark=1)

#### 参考链接

`[1]` Apache Ossie: *https://ossie.apache.org/*
`[2]` Gravitino 2.0 业务语义层: *https://datastrato.ai/blog/gravitino-2-0-0-introduction/#what-is-new*
`[3]` Ossie 分层规范: *https://github.com/apache/ossie/blob/main/core-spec/spec_layers.md*
`[4]` Gravitino MCP Server 文档: *https://gravitino.apache.org/docs/2.0.0/gravitino-mcp-server/*
`[5]` Ossie 编译器仓库: *https://github.com/datastrato/gravitino-ossie-compiler*
`[6]` Gravitino MCP Gateway: *https://datastrato.ai/blog/gravitino-2-0-0-introduction/#mcp-gateway*
`[7]` Apache Jena 与 Gravitino: *https://datastrato.ai/blog/open-source-ontologies-apache-jena-gravitino/*
`[8]` Apache Gravitino 2.0 发版博客: *https://datastrato.ai/blog/gravitino-2-0-0-introduction/*
