# Apache Ossie 源码拆解系列：提纲与源码精读地图

> 系列目标：拆解 Apache Ossie 如何把语义模型交换、可移植查询语义、本体映射和合规验证落成可执行规范。

## 一、系列总主线

Apache Ossie（incubating，前身 Open Semantic Interchange / OSI）解决的是数据栈中的语义碎片化：同一 KPI 在 BI、AI Agent、数据平台中定义不一致，模型无法跨工具无损交换，查询结果无法跨引擎一致。

本系列按“模型是什么 → 文档如何可靠加载 → 指标如何算对 → 声明式查询如何 lowering → 业务概念如何对齐 → 实现如何被验证”的顺序展开：

1. 总览与四层架构
2. Layer 1：语义模型格式与可移植表达式
3. Python SDK：文档契约与 round-trip
4. Layer 2：measure 类型与 AGG 无重复聚合
5. Layer 3：宽表查询 lowering 与自动 join
6. Layer 4：本体、概念映射与跨模型互操作
7. ost：参考展开器与 SQL 测试引擎
8. 校验、合规与生态边界

## 二、仓库模块地图

| 模块 | 仓库路径 | 系列对应篇 |
|---|---|---|
| 项目定位与四层架构 | `README.md`、`core-spec/spec_layers.md`、`ROADMAP.md` | 01 |
| 核心模型规范 | `core-spec/spec.md`、`core-spec/ossie-schema.json` | 02 |
| 表达式语言 | `core-spec/expression_language.md` | 02 |
| Python SDK | `python/src/ossie/models.py`、`python/src/ossie/_loading.py`、`python/src/ossie/__init__.py` | 03 |
| 关系查询语义 | `core-spec/relational_semantics.md` | 04 |
| 宽表查询语义 | `core-spec/wide_table_semantics.md` | 05 |
| 本体与映射 | `ontology/ontology.md`、`ontology/ontology.json`、`ontology/mapping.json` | 06 |
| ost 测试与参考实现 | `ost/src/ossie_ost/parser.py`、`runner.py`、`expander.py`、`lowering.py`、`json_binding.py` | 07 |
| 校验器 | `validation/validate.py`、`validation/README.md` | 08 |
| 合规测试 | `compliance/expressions/`、`compliance/portability/`、`compliance/query/`、`compliance/wide_table/` | 08 |
| 扩展注册 | `extensions/` | 08 |
| 示例模型 | `examples/minimal.yaml`、`examples/tpcds_semantic_model.yaml`、`examples/flights.*`、`examples/sap_business_partner.*` | 02、06 |
| BI SQL 形态 | `bi-sql-examples/`（BI 工具生成的目标查询形状） | 04、05 参考 |
| REST API 规范 | `rest/openapi.yaml`（Beta，API 0.1.0，供 catalog 实现，仓库内无服务端） | 01 提及 |

边界提醒：参考转换器不在本仓库，而在 `apache/ossie-converters`。Roadmap 中的 catalog 集成、semantic service、reference engine、logical datasets 等不能写成已实现能力。

## 三、统一写作约束

- 每篇先精读对应源码/规范，再落笔；规范描述与代码实现冲突时，明确区分“规范要求”和“ost 参考实现当前行为”。
- 所有组件数、版本号、默认值、错误码、字段名必须回到同一份仓库副本核验。
- 当前版本锚点为 `0.3.0.dev0`，来自 `python/src/ossie/models.py` 的 `OssieVersion`。
- 源码引用使用仓库相对路径；若后续生成远端链接，必须锚定具体 commit，不用本地绝对路径冒充 blob 链接。
- 每篇建议结构：难点引入 → 规范/设计思路 → 源码级剖析 → 取舍与局限 → 小结与导航。
- 每篇配 1 张架构图或流程图；涉及查询语义的篇章优先用“输入查询 → AST/lowering → 执行 SQL → 结果”的链路图。
- 不把 `ost` 写成生产语义查询服务；它是 `.ost` 脚本测试运行器与参考展开/lowering 实现。
- 不把 `nonportable_dialects` 写成可移植保证；可移植主表达式是顶层 `sql`，即 `OSSIE_SQL_2026`。

## 四、分篇提纲

### 01 总览：Apache Ossie 为什么不是“又一个语义层”

**建议文件名**：`01-总览：语义交换标准与四层架构.md`

**核心问题**：Ossie 到底标准化了什么？它和 dbt semantic layer、Cube、AtScale、BI 内置语义模型的区别在哪里？为什么需要四层，而不是一个模型格式加一个查询 API？

**章节结构**：

1. 语义碎片化：同一 KPI 的多套定义
2. Ossie 的定位：vendor-agnostic semantic model interchange
3. 四层架构：Model Definition / Relational Query / Wide Table Query / Ontology
4. 层间组合：Layer 3 的语义由等价 Layer 2 查询定义
5. 仓库构成：spec、SDK、validation、compliance、ost、extensions、examples
6. 生态边界：converters 外置，Roadmap 不等于已实现
7. 系列阅读地图

**源码精读清单**：

- `README.md`
- `core-spec/spec_layers.md`
- `ROADMAP.md`
- `docs/index.md`
- `examples/README.md`
- `python/src/ossie/models.py` 中 `OssieVersion`、`OssieSemanticModel`

**技术难点**：

- 区分“模型交换格式”和“查询语义标准”。
- 解释 Layer 2 与 Layer 3 的组合关系：正确性保证从 Layer 2 流向 Layer 3，但实现不必须生成 Layer 2 SQL 文本。
- 解释 Ontology 是独立 workstream，不是 SQL 查询接口的附属装饰。

**配图建议**：四层架构总览图，标出每层规范文件、消费方类型和层间等价关系。

**验收要点**：读者能回答“Ossie 提供什么、不提供什么”；能说出四层各自职责；不会把 ost 或 converters 误认为本仓库内的生产服务。

### 02 Layer 1：语义模型格式与可移植表达式

**建议文件名**：`02-Layer1：语义模型格式与可移植表达式.md`

**核心问题**：一个 Ossie 模型如何描述 datasets、fields、metrics、relationships？表达式如何在可移植与厂商特化之间划界？数据集级指标和模型级指标为什么必须分 scope？

**章节结构**：

1. 从 `examples/minimal.yaml` 看最小模型
2. 根结构：`name`、`datasets`、`relationships`、`metrics`、`version`
3. Dataset：`source`、`primary_key`、`unique_keys`、`fields`、dataset-scoped `metrics`
4. Field 与 Metric：表达式、datatype、dimension、AI context、extended metadata
5. Expression Object：顶层 `sql` 与 `nonportable_dialects`
6. Metric Scoping：dataset-scoped vs model-scoped，`AGG(dataset.metric)` 的边界
7. Relationships：等值连接、复合键、cardinality 默认值
8. 表达式语言：`OSSIE_SQL_2026` 子集、标识符解析、聚合/窗口/数值语义
9. 示例进阶：TPC-DS 模型与 flights 模型

**源码精读清单**：

- `core-spec/spec.md`
- `core-spec/expression_language.md`
- `core-spec/ossie-schema.json`
- `examples/minimal.yaml`
- `examples/minimal.json`
- `examples/tpcds_semantic_model.yaml`
- `examples/dataset_sources.yaml`
- `examples/renamed_fields.yaml`
- `python/src/ossie/models.py` 中 `OssieDataset`、`OssieField`、`OssieMetric`、`OssieExpression`、`OssieRelationship`

**技术难点**：

- `source` 字符串语义由消费方解释；结构化 `OssieTableSource` 当前只定义 `table` kind。
- field 与 dataset-scoped metric 共享命名空间，不能同名。
- model-scoped metric 跨数据集；dataset-scoped metric 在本数据集内解析，若 source 是 measure relation，可用 `AGG(source.measure)`。
- `nonportable_dialects` 是扩展元数据，Ossie 携带但不解释；不能把 ANSI_SQL 条目自动当作可移植保证。
- relationship 的 `from` 是文档键，Python 字段名是 `from_dataset`，二者不能混用。

**配图建议**：模型结构图 + 表达式双轨图（portable sql / nonportable dialects）。

**验收要点**：读者能手写一个含两数据集、一关系、一模型级指标的 Ossie YAML；能解释为什么 `SUM(source.total_revenue)` 不合法而 `AGG(source.total_revenue)` 在特定条件下合法。

### 03 Python SDK：把规范落成可执行文档契约

**建议文件名**：`03-PythonSDK：文档契约与RoundTrip.md`

**核心问题**：为什么一个 Pydantic SDK 需要大量自定义加载/序列化逻辑？Ossie 文档的“合法”为什么不只是 schema 校验通过？

**章节结构**：

1. SDK 定位：converters 与工具链的共享基础
2. 三类文档：`OssieSemanticModel`、`OssieOntologyModel`、`OssieMappingDocument`
3. `OssieDocument` 基类：version、to/from YAML/JSON
4. 严格加载：重复键、null、非有限数、非 JSON 值、循环 alias
5. YAML 细节：SafeLoader、merge precedence、anchor 复用、特殊 Unicode 分隔符
6. `from` vs `from_dataset`：文档输入与 Python 构造的不同契约
7. 序列化：`by_alias`、`exclude_none`、version 置顶、AI context null extras
8. 字段校验：StrictBool、uniqueItems、关系列数一致、表达式至少一种形式
9. 测试地图：loading、serialization、validation、ontology models

**源码精读清单**：

- `python/src/ossie/models.py`
- `python/src/ossie/_loading.py`
- `python/src/ossie/__init__.py`
- `python/README.md`
- `python/tests/test_loading.py`
- `python/tests/test_serialization.py`
- `python/tests/test_validation.py`
- `python/tests/test_models.py`
- `python/tests/test_ai_context_serialization.py`

**技术难点**：

- Pydantic lax mode 可能把 schema 禁止的输入静默改写成合法输出，因此文档加载要额外拒绝。
- `null` 在 typed field 中非法，但 `ai_context` extras、`nonportable_extensions.data`、ontology `annotations` 中有不同规则。
- YAML merge 的 sequence precedence 需要修正，重复 anchor 不能导致指数展开。
- `by_alias=False` 输出不是 Ossie 文档，加载会拒绝；这是 API 便利性与文档契约的冲突点。
- 嵌入文档也必须显式带 version，例如 deprecated ontology mapping 中的 `semantic_model`。

**配图建议**：文档加载管线图：文本 → UniqueKeyLoader/JSON hook → invalid property scan → version check → Pydantic validate → model。

**验收要点**：读者能解释为什么 `model_validate` 比 `from_ossie_yaml` 宽松；能列出至少 5 类文档加载拒绝项；能说明 round-trip 安全的工程代价。

### 04 Layer 2：measure 类型与 AGG 无重复聚合

**建议文件名**：`04-Layer2：Measure类型与AGG无重复聚合.md`

**核心问题**：为什么普通 SQL 聚合会在 join 后悄悄算错？Ossie 如何用 measure 类型和 row identity 保证指标无重复聚合，同时保留 SQL 不变量？

**章节结构**：

1. fan-out 与 chasm trap：join 复制行导致指标膨胀
2. relation / field / measure 的数据模型
3. `T measure` 类型纪律：不是 `T` 的子类型，不能参与标量运算/WHERE/JOIN/GROUP BY
4. `METRIC(e)`：把聚合表达式提升为未求值 measure
5. `AGG(m)`：唯一求值入口，且本身是聚合函数
6. row identity：measure 记住源行身份，join 复制不改变身份
7. primary_key 作为 row identity 的自然来源
8. 派生 measure 与多表 measure：每个 measure 保留自己的源行
9. SQL 操作语义：projection、selection、join、CTE、subquery 中 measure 的传播
10. ost expander 如何把 AGG 展开为可执行 SQL

**源码精读清单**：

- `core-spec/relational_semantics.md`
- `ost/src/ossie_ost/expander.py`
- `compliance/query/README.md`
- `compliance/query/scott/scott_model.ossie.yaml`
- `compliance/query/b01_many_to_one_no_fan_out.ost`
- `compliance/query/b08_many_to_many_chasm_trap.ost`
- `compliance/query/b14_ratio_across_relations.ost`
- `compliance/query/a09_rollup_not_average_of_averages.ost`

**技术难点**：

- measure 不是普通列，不能 `total_sales + 1`，必须 `AGG(total_sales) + 1`。
- `METRIC()` 不是聚合函数，不会让外层 SELECT 变成 aggregated query。
- `AGG()` 是聚合函数， placement 规则与 SUM/COUNT 一致。
- row identity 在定义时固定，消费查询不能改变。
- 多 measure join 时，每个 measure 独立按自己的源行去重。
- 参考展开策略不是唯一实现；规范只要求结果等价。

**配图建议**：fan-out 反例图 + measure row identity 去重流程图。

**验收要点**：读者能用 SCOTT 例子解释为什么 join 后 COUNT/SUM 会错；能说明 `METRIC` 与 `AGG` 的对偶关系；能区分规范保证与 ost 展开策略。

### 05 Layer 3：宽表查询 lowering 与自动 join

**建议文件名**：`05-Layer3：宽表查询Lowering与自动Join.md`

**核心问题**：用户只给 dimensions、metrics、filter，引擎如何决定 join 路径？多事实表共享维度时，如何避免漏行、重复计数和错误空值？

**章节结构**：

1. 宽表查询接口：把多表模型暴露为一个 flat object
2. 查询三部分：dimensions、metrics、filters
3. 引用规则：`dataset.field`、`dataset.metric`、model-scoped `metric`
4. 关系图与有向 step：cardinality 决定路径方向
5. 路径歧义：两条路径必须报 `E_AMBIGUOUS_PATH`
6. metric components：dataset-scoped 一个 component，model-scoped 按聚合拆
7. home dataset 与 branch：每个 branch 从 home dataset LEFT JOIN
8. reachability：dimension/filter 必须被每个 queried metric 的所有 home 到达
9. branch stitching：distinct keys、缺失 branch 的 empty-input value
10. JSON query representation 与 SQL/JSON result bindings
11. ost lowering 源码走读：resolve → check filter → components → paths → SQL

**源码精读清单**：

- `core-spec/wide_table_semantics.md`
- `ost/src/ossie_ost/lowering.py`
- `ost/src/ossie_ost/json_binding.py`
- `compliance/wide_table/README.md`
- `compliance/wide_table/retail/retail_model.ossie.yaml`
- `compliance/wide_table/stores/stores_ambiguous_model.ossie.yaml`
- `compliance/wide_table/history/history_model.ossie.yaml`
- `compliance/wide_table/a01_shared_dimension.ost`
- `compliance/wide_table/a08_model_metric_components.ost`
- `compliance/wide_table/e24_ambiguous_path_dimension.ost`
- `compliance/wide_table/e25_ambiguous_path_filter.ost`
- `compliance/wide_table/a29_cardinality_violated_by_group.ost`

**技术难点**：

- Layer 3 不重新定义指标求值，复用 Layer 2 `AGG()`。
- LEFT JOIN 保留未匹配 home row，进入 NULL group；INNER JOIN 会丢行。
- 声明 cardinality 只影响路径存在性，不保证数据满足；数据违反时仍按 lowering 结果。
- filter 当前最多一个，且字段必须属于同一 dataset；无字段 filter 在每个 branch 求值。
- missing branch row 与 NULL group row 不同：前者取 empty-input value，后者提供该 group 的值。
- JSON result binding 的列名必须唯一，SQL result binding 可重名；错误优先级不同。

**配图建议**：宽表 lowering 流水线图 + 多 branch stitching 示意图。

**验收要点**：读者能解释 `revenue_per_customer` 为什么不能简单 join 后算；能说明 ambiguous path 为什么不能默默选最短；能区分 NULL group 与 missing branch。

### 06 Layer 4：本体、概念映射与跨模型互操作

**建议文件名**：`06-Layer4：本体概念映射与跨模型互操作.md`

**核心问题**：结构互操作之后，为什么还需要概念互操作？Ossie ontology 如何描述业务概念，并把不同语义模型映射到同一套概念？

**章节结构**：

1. 从结构互操作到概念互操作
2. Ontology 文档：concepts、relationships、requires、annotations、prefixes
3. Concept 类型：EntityType / ValueType
4. 概念关系：roles、multiplicity、verbalizes
5. 概念规则：extends、identify_by、derived_by、requires
6. IRI 与 QName：全局标识和命名空间
7. Mapping Document：独立映射文档替代嵌入式 ontology_mappings
8. Object mapping 与 link mapping：对象识别与关系链接
9. Referent mapping：通过 identifying relationship 映射逻辑构造
10. 示例：flights、people、SAP Business Partner
11. SDK 与校验器对映射引用的处理边界

**源码精读清单**：

- `ontology/ontology.md`
- `ontology/ontology.json`
- `ontology/mapping.json`
- `python/src/ossie/models.py` 中 ontology/mapping 相关类
- `examples/flights.ontology.yaml`
- `examples/flights.semantic_model.yaml`
- `examples/flights.mapping.yaml`
- `examples/people.ontology.yaml`
- `examples/people.mapping.yaml`
- `examples/sap_business_partner.ontology.yaml`
- `examples/sap_business_partner.mapping.yaml`
- `validation/validate.py` 中 ontology/mapping 校验逻辑
- `python/tests/test_ontology_models.py`
- `python/tests/test_mapping_document.py`

**技术难点**：

- `OssieRelationship` 是数据集 join，`OssieOntologyRelationship` 是概念关系，二者不能混淆。
- 旧嵌入式 `ontology_mappings` 已 deprecated；新映射是 standalone document。
- SDK 加载 mapping 不自动跟随引用；校验器才对路径型 IRI 读取并检查名称。
- link mapping 是树结构，节点深度对应关系 arity。
- object mapping 可用 expression 或 referent_mappings，二者至少其一。
- ontology 层不是 SQL 查询接口，不能把 Layer 4 写成 Layer 3 的简单扩展。

**配图建议**：semantic model → mapping document → ontology concepts 三层映射图。

**验收要点**：读者能区分 dataset relationship 与 ontology relationship；能解释独立 mapping document 的引用结构；能用 flights 或 SAP 示例说明概念对齐。

### 07 ost：把查询语义变成可回归测试

**建议文件名**：`07-ost：参考展开器与SQL测试引擎.md`

**核心问题**：规范如何变成可执行、可回归、可跨实现比对的测试？ost 的 parser、Catalog、expander、lowering、runner 如何协作？

**章节结构**：

1. `.ost` 脚本格式：命令 + 期望输出
2. parser：空白、字符串、dollar quote、raw string、命令边界
3. Session 与 Catalog：模型、视图、当前 catalog
4. 内置函数：connect、modelFile、modelInline、createView、executeExpand、executeLower、executeJson
5. expander：sqlglot AST、视图内联、CTE scope、AGG 替换、join 去重
6. lowering：Layer 3 JSON → Layer 2 SQL → expander → DuckDB
7. runner：DuckDB 执行、表格渲染、数值 rounding、有序/无序匹配
8. golden output：再生脚本、diff、`--update`、幂等
9. 错误哲学：数据库错误不可移植，脚本不能期望特定 DB error
10. 合规测试如何复用 ost

**源码精读清单**：

- `ost/README.md`
- `ost/docs/ost.md`
- `ost/src/ossie_ost/parser.py`
- `ost/src/ossie_ost/runner.py`
- `ost/src/ossie_ost/expander.py`
- `ost/src/ossie_ost/lowering.py`
- `ost/src/ossie_ost/json_binding.py`
- `ost/src/ossie_ost/cli.py`
- `ost/tests/test_parser.py`
- `ost/tests/test_runner.py`
- `ost/tests/test_expander.py`
- `ost/tests/test_expander_joins.py`
- `compliance/query/a01_grand_total.ost`
- `compliance/wide_table/a01_shared_dimension.ost`

**技术难点**：

- ost 是测试运行器与参考实现，不是生产语义服务。
- expander 对 METRIC 的支持当前有限，源码会明确拒绝不支持构造。
- generated SQL 与用户 SQL 的 METRIC 保留名处理不同。
- 视图递归内联要检测自引用；CTE 会遮蔽同名 view。
- join 展开按 primary_key 去重，NULL key 丢弃，空组取 empty-input value。
- 期望输出是 ground truth；展开 SQL 不是 normative。
- unordered table 匹配忽略行序，但 ordered query 必须保序。

**配图建议**：ost 执行管线图：script → parser → Session/Catalog → lower/expand → DuckDB → render/match → regenerated script。

**验收要点**：读者能读懂一个 `.ost` 用例；能解释 executeExpand 与 executeLower 的区别；能说明为什么展开 SQL 不同但结果相同仍可通过。

### 08 校验、合规与生态边界

**建议文件名**：`08-校验合规与生态边界.md`

**核心问题**：Ossie 如何证明一个模型合法、一个实现合规、一个转换器没有静默丢语义？合规与可移植性为什么是两件事？

**章节结构**：

1. 校验三层：schema、语义、portability report
2. `validate.py`：JSON/YAML 加载、重复键、version、引用、表达式、关系、本体约束
3. vendor validators：`nonportable_extensions` payload 校验
4. portability report：模型跨转换器 round-trip 的可移植性提示
5. compliance expressions：合法/非法表达式用例
6. portability ladder M0–M8：每级只增加一个能力
7. grader：PORTABLE、REWRITTEN、RELABELED、SURVIVED_VENDOR_ONLY、DROPPED_DIAGNOSED/SILENT 等结果词表
8. query compliance：Layer 2 SCOTT 用例与错误拒绝
9. wide_table compliance：Layer 3 retail/stores/history 用例与错误优先级
10. extensions registry：dialect/vendor token 是共享注册，不是 normative spec
11. converters 外置与 Roadmap 边界

**源码精读清单**：

- `validation/README.md`
- `validation/validate.py`
- `validation/tests/test_validate.py`
- `validation/tests/test_ontology.py`
- `validation/tests/test_portability_report.py`
- `validation/tests/test_vendor_validators.py`
- `compliance/README.md`
- `compliance/expressions/valid.txt`
- `compliance/expressions/invalid.txt`
- `compliance/portability/README.md`
- `compliance/portability/manifest.yaml`
- `compliance/portability/grader/grade.py`
- `compliance/portability/grader/README.md`
- `compliance/query/README.md`
- `compliance/wide_table/README.md`
- `extensions/README.md`
- `extensions/nonportable_dialects.md`
- `extensions/vendors.md`
- `extensions/nonportable_extensions.md`
- `extensions/function_mappings.md`

**技术难点**：

- conformance 是 floor，fidelity 是 round-trip 后元素级保真度。
- grader 不驱动 converters，只比较 input 与 returned document。
- 顶层 `sql` 是唯一 portable form；`nonportable_dialects` 中即使 ANSI_SQL 也是 opaque。
- 表达式等价一般不可判定，grader 只用 normalized tree 自动放行可证明等价的重写。
- DROPPED_DIAGNOSED 与 DROPPED_SILENT 需要 converter warnings。
- query/wide_table 合规允许部分支持，但不支持时必须明确拒绝，不能静默近似。
- extensions registry 不背书厂商，token 大小写敏感，自由字符串均合法。

**配图建议**：合规体系分层图：schema validation → semantic validation → query compliance → portability fidelity。

**验收要点**：读者能区分“校验通过”“查询合规”“转换保真”；能解释 M0–M8 为什么逐级增加能力；能说明为什么 converters 不在本仓库却仍是生态关键。

## 五、篇间导航与交付顺序

建议写作顺序即编号顺序：

- 01 建立全局地图。
- 02 定义模型与表达式，是后续所有查询语义的基础。
- 03 解释文档如何可靠加载，承接 02 的格式。
- 04 讲指标正确性，是 Ossie 查询语义的核心。
- 05 讲声明式查询如何复用 04 的正确性。
- 06 讲概念层互操作，与 02–05 的物理/逻辑模型形成对照。
- 07 讲参考实现与测试，把 04/05 的规范落成可执行链路。
- 08 讲校验与合规，收束整个系列的质量保证。

每篇文末建议包含：

- 本篇源码锚点清单
- 与上一篇/下一篇的关系
- 尚未覆盖或明确 deferred 的能力
- 版本锚点：`0.3.0.dev0`

## 六、后续落盘建议

本文件作为系列导读与提纲。后续正式文章建议放在同一目录：

- `01-总览：语义交换标准与四层架构.md`
- `02-Layer1：语义模型格式与可移植表达式.md`
- `03-PythonSDK：文档契约与RoundTrip.md`
- `04-Layer2：Measure类型与AGG无重复聚合.md`
- `05-Layer3：宽表查询Lowering与自动Join.md`
- `06-Layer4：本体概念映射与跨模型互操作.md`
- `07-ost：参考展开器与SQL测试引擎.md`
- `08-校验合规与生态边界.md`

配图建议统一放入 `imgs/`，文件名前缀与篇号对应，例如 `ossie-01-layers.svg`、`ossie-04-measure-identity.svg`。
