# Apache Ossie 源码拆解 06：Layer 4 本体概念映射与跨模型互操作

> 系列：Apache Ossie 源码拆解（8 篇）· 第 06 篇
> 版本锚点：`0.3.0.dev0`（draft 阶段规范，语义可能随版本调整）
> 本篇精读对象：`ontology/ontology.md` 规范全文、`ontology/ontology.json` 与 `ontology/mapping.json` 两份 schema、`examples/` 的 flights 三件套与 foaf/people/sap 示例、`validation/validate.py` 的本体校验段、`python/tests/test_ontology_models.py` 与 `test_mapping_document.py`。

前三篇拆的 Layer 1 到 Layer 3 都围绕同一个语义模型打转：格式、求值、宽表查询。但企业里同一个现实概念往往散落在多套 schema 中——HR 系统的员工表、CRM 的客户表、数仓的维度表，各自用不同的字段名和粒度描述"同一个人"。语义模型回答"这张表怎么算"，却回答不了"这些表说的是不是同一件事"。Layer 4（Ontology，本体层）补的就是这块：用概念、关系和业务规则描述企业数据的概念模型，再用映射文档把逻辑模型的字段接到概念上。本篇拆解这套本体规范的设计，以及校验器如何把纸面纪律变成可执行的检查。

## 一、难点引入：一个字符串字段背后的实体

看 `examples/flights.semantic_model.yaml`：AIRCRAFT 数据集有个 `manufacturer` 字段，表达式就是裸列名，类型上看是个字符串。但在 `examples/flights.ontology.yaml` 里，Manufacturer 是一个 EntityType，有自己的标识关系 `name`（OneToOne 指向 ManufacturerName 值类型），Model 概念还要靠 `name + manufacturer` 复合标识。物理层的一个字符串，概念层是一个有身份、有关系的实体——这中间的落差就是映射要弥合的。flights 映射文档里，Manufacturer 的对象映射写成 `referent_mappings: [{relationship: name, expression: AIRCRAFT.manufacturer}]`：先算出名字值，再经由标识关系找到 Manufacturer 对象。City 更典型，它的标识是 `identify_by: [name, state]`，映射时 name 直接取 `AIRPORT.city_nm`，state 却要嵌套一层 referent 映射经 `code` 关系落到 State 实体。没有本体层，这类"字段值如何成为对象"的知识只存在于工程师脑子里；有了它，知识变成可校验的文档。

## 二、概念类型系统：实体、值与 extends 纪律

规范把概念分成两类：EntityType 是必须借他物引用的现实概念——人要用社保号或邮箱来指称；ValueType 是带附加语义的数据类型——社保号是"恰好九位的正整数"。本体隐式包含八个内置概念：最泛实体 Any，加上 Boolean、Date、DateTime、Decimal、Float、Integer、String 七个值类型，可直接按名引用无需声明。每个用户概念必须 extends 至少一个概念，纪律很硬：实体只能 extends 实体，且隐式 extends Any；值类型必须直接或间接到达某个内置值类型。flights 本体把这条纪律用成了一座值类型塔：NrFeet、NrPounds、NrMiles、NrMinutes 四个计量单位 extends Decimal 或 Integer，RunwayLength extends NrFeet，Capacity extends NrPounds，Distance extends NrMiles，Delay extends NrMinutes，RunwayGeometry extends Polygon（一个用字符串表示的顶点列表）。单位语义层层特化，约束挂在对应的层上：DegreesLatitude 要求 ±90 以内，DistanceGroup 要求 1 到 10，CancelationCode 只许 A/B/C/D 四个字符。schema 层面，`ontology.json` 根部 required 是 version、name、concepts，version 用 const 钉死在 `0.3.0.dev0`，concepts 至少一项；extends、identify_by、requires、derived_by、verbalizes 五类列表全部 uniqueItems——规范称之为 listed-once：重复声明一个超类型或约束，并不比说一次多说任何东西。非空规则覆盖一切命名与引用串、IRI 和表达式，只有 description 这类自由文本可以为空。

## 三、关系与角色：隐式第一角色与多重性

本体按层级组织：每条关系挂在扮演第一角色的概念下，关系的全名是"概念名.关系名"，如 `Person.earns`。这个约定天然支持表达式用 dot-join 算子沿关系导航，面向对象语言的用户会很熟悉。关系是集合语义而非包语义，link 不含 null。schema 里 Relationship 的 required 只有 name 和 verbalizes—— verbalizes 必填是本体层最有辨识度的设计：每条关系必须声明如何把 link 读成自然语言，如 `"{Person} earns {Salary}"`。verbalizes 是列表，一条关系可以给多个读法：规范的 `Person.parent_of` 同时声明 "{Person} is a parent of {Person:child}" 与反向的 "{Person:child} is a child of {Person}"，主被动两种叙述都是同一组 link 的合法 verbalization。flights 里还有个易被忽略的注释细节：`'{Airport} has average- departure {Delay}'` 中 average 后的连字符是刻意的，注释写明它在把约束 verbalize 时有语义作用——自然语言模板不是随手写的装饰文本。角色列表只列附加角色，第一角色隐式就是所在概念；同一概念扮演多个角色时必须显式命名消歧，规范例子里 `Store.ships_to_in_days` 的第二个 Store 角色取名 destination，表达式里就能用 Store 和 destination 两个变量无歧义地指称。roles 为空是一元关系（`Person.files_married_joint`、flights 的 `Flight.canceled`），两个附加角色是三元（`Person.purchased_on` 接 Vehicle 和 Date，flights 的 `registers_longitude_series` 接 DateTime 和 DegreesLongitude）。多重性只有两个枚举值：ManyToOne 声明末角色由其余角色的元组函数决定——n 元关系里第 n 角色由前 n-1 角色的元组决定；OneToOne 是双向 ManyToOne，仅限二元。`Person.nr` 是 OneToOne：一个人至多一个社保号，一个社保号至多标识一个人。flights 里几乎每条属性关系都标了 ManyToOne，注释写明"每个 Flight 至多一个出发延误"——基数不是装饰，是概念层的函数依赖声明。

## 四、标识、派生与约束：业务规则的三种形态

identify_by 列出概念的首选标识关系，恒为二元、第一角色恒为被引用概念。简单标识如 `Person.nr`；复合标识如规范例子里 OrderLineItem 的 `[nr, order]`、flights 里 Runway 的 `[designator, airport]` 和 Model 的 `[name, manufacturer]`——跑道号在机场内唯一，机型名在厂商内唯一，标识天生复合。derived_by 把概念或关系变成视图：规范的 `Person.ancestor_of` 用两条表达式写出基例 `Person.parent_of(descendant)` 与递归例 `Person.ancestor_of.parent_of(descendant)`；`taxed_at` 按申报状态与收入阈值派生税率（单身且收入不超过 11925 对应 10.0，已婚合报不超过 23850 对应 10.0）；派生概念 Employee extends Person，`derived_by: ["EXISTS ( Person.earns )"]` 把每个有薪水的人分类为员工。规则有两条硬语义：表达式若求值为某对象，该对象隐式扮演末角色，其余角色必须显式引用；若所有表达式都无法求值，关系就不 link 那个人——派生失败不是错误，是空。requires 则是必须成立的约束：挂在概念上须引用该概念（SocialSecurityNr 的 `0 < x` 与 `x <= 999999999`），挂在关系上须引用至少一个角色（`Amount > 0.0`、`Item.offers_in(Store)`）。requires 还能挂在本体根上约束整个 population：flights 开篇两条 `COUNT[Airport] > 0`、`COUNT[Carrier] > 0`，声明这个本体描述的世界里至少有一个机场和一家承运人。flights 把关系级 requires 用出了花样：Airport 要求经纬度存在；`Flight.scheduled_departure < Flight.scheduled_arrival` 是跨关系比较；`Flight.aircraft` 要求 `Flight.operated_by(Aircraft.carrier)`——执飞飞机的承运人必须与航班承运人一致；Route.destination 要求 `NOT Route.departure(Airport)`，出发到达不得同场。值得注意表达式风格：flights 的派生用了 `Delay == AVG[Flight.departure_delay WHERE Airport == Flight.route.departure GROUP BY Airport]` 这种 dot-join 导航加方括号聚合的写法，与 Layer 1 的 OSSIE_SQL_2026 不是同一套语法——本体层的表达式语言在本版只以示例示人，没有完整文法，这一点第九节还会回到。

## 五、全局标识与 annotations：IRI 与 FOAF 往返

概念与关系名是本体局部的，要与外部 RDF/OWL 词汇对齐，靠可选的 iri 字段。它接受完整 IRI 或 QName 两种形态：`foaf:Agent` 经顶层 prefixes 映射展开为 `http://xmlns.com/foaf/0.1/Agent`，前缀未声明即非法。IRI 不改变本体内部的引用方式——表达式、角色、映射继续用本地名；它服务的是翻译工具与跨本体的同一性声明：两个本体可以各自声明 iri 指向同一个外部概念。annotations 是另一条开放通道：根、概念、关系、角色四级都可挂，键自由、值任意 JSON，规范不解释其结构，不懂的工具应原样保留。纪律是只放规范表达不了的数据——description、extends、derived_by 这些有家的字段不得塞进 annotations。`examples/foaf_owl_import.yaml` 是完整的往返示例：导入器把 `rdfs:comment` 写进 description，把没有家可归的 `rdfs:label`、`owl:equivalentClass`、`vs:term_status` 按源谓词的 QName 键控存进 annotations，Person 概念标 `iri: foaf:Person`，knows 关系给第二个 Person 角色命名 acquaintance。文件注释特意说明：按 QName 键控是导入器自己的约定，不是规范要求——键的选择属于写它的工具。有家的进字段、没家的进 annotations、外部身份进 iri，三条通道各司其职，外部词汇导入才可能无损往返。

## 六、映射文档：双引用与唯一性纪律

映射写成独立文档，按 `ontology/mapping.json` 验证，required 五字段：version、name、ontology_ref、semantic_model_ref、concept_mappings，另可选 nonportable_extensions 复用核心规范的厂商扩展机制。两个 ref 都是 DocumentReference：name 必填且必须等于被引文档自身的 name——引用自带可校验的身份，无论文档被搬到哪里；iri 可选，相对引用按映射文档自身位置或 base IRI 解析，目录按 name 解析文档时可省。一份映射恰好接一个本体和一个语义模型；多个模型映射到同一本体时各写各的文档。规范还有一条唯一性纪律：同一（模型，本体）对至多一个映射文档，判定标准是两个 ref 的 name 相同——消费方永远不必在同一对文档的两份映射之间做选择。文档种类由 concept_mappings、ontology_ref、semantic_model_ref 的键组合识别，没有 kind 字段，这些键与本体、语义模型的根键互不重叠。旧形态是内嵌在本体 ontology_mappings 列表里的 OntologyMap，每条携带完整 core 文档作 semantic_model（自带 version、name、至少一个数据集）；schema 里标了 deprecated，仅为让存量文档继续通过验证而保留，新映射一律写独立文档。flights 三件套是规范点名的完整示例：本体 539 行、语义模型六个数据集、映射 314 行，两个 ref 用相对 iri 指向同目录文件。

## 七、对象映射：一个表达式与嵌套引用

concept_mappings 按概念分组，每条 concept 必填，object_mappings 与 link_mappings 至少其一（schema 用 anyOf 表达，两个列表都 minItems 1）。对象映射描述"字段值如何成为概念的对象"：concept 可选（缺省继承所在概念映射的目标），expression 与 referent_mappings 二选一。值类型或带简单标识的实体，一个 SQL 表达式就够——规范例子 `expression: PERSONS.SSN` 直接把社保号字段映射成 Person 对象，因为 Person 的标识是单一关系指向值类型。复合标识实体则用 referent_mappings 数组：每条 relationship 必填，配 expression 或嵌套 referent_mappings。OrderLineItem 的例子里，nr 关系直接取 `LINEITEMS.L_LINENUMBER`，order 关系却嵌套一层 `CustOrder.nr ← LINEITEMS.L_ORDERKEY`——嵌套是必须的，因为 CustOrder 本身是实体，要先被指称出来才能充当角色。flights 映射里 Runway 同构：designator 取 `RUNWAY.designator`，airport 嵌套经 code 取 `RUNWAY.airport_code`。sap_business_partner 示例的注释还点出两个进阶用法：派生概念 Customer 的对象不直接断言，而是由 CUSTOMER 数据集喂 BusinessPartner.customer_nr 关系，使 Customer population 成为 BusinessPartner 的严格子集；销售区域行的复合标识中指向客户的那部分，经由继承来的标识关系解析。映射表达式还能带过滤：flights 把一元关系 diverted 映射为 `FLIGHT.id WHERE ( FLIGHT.diverted == TRUE )`，people 示例用 `EMPLOYEE.EMPLOYEE_ID WHERE ( EMPLOYEE.MANAGER_ID IS NOT NULL )` 挑出经理。顺带一个细节：本体关系叫 canceled，物理字段叫 cancelled，拼写差异由映射表达式桥接——概念层与物理层各自保持自己的命名习惯。

## 八、链接映射树：层级即元数

link_mappings 把字段映射到关系链接，组织成树以避免重复。节点三字段：object_mapping 必填（映射元组末位的对象）、relationship 可选、children 可选。核心规则一句话：节点层级必须等于它所命名关系的元数——顶层命名一元关系，第二层命名二元，第三层命名三元。规范的 METRICS 例子是最佳教材：Item 概念有一元 active、二元 active_in、三元 sold_in_for 与 returned_in_for 四条关系，映射树根节点用 `Item.nr ← METRICS.SKU` 指称 Item 并命名 active；第二层子节点 `concept: Store, expression: METRICS.STORE` 命名 active_in；第三层两个孙节点分别用 SALES、RETURNS 字段命名 sold_in_for 与 returned_in_for。Item 参与全部四条关系，映射只声明一次；Store 参与三条，也只声明一次。语义上每个节点映射一个对象元组：要么构成某关系的 link，要么作为更长元组的前缀供 children 继续映射。relationship 还可以写成 `Concept.name` 全名形态（如 METRICS 例子里的 `Item.nr`），校验器要求前缀概念正是被映射概念或其 extends 祖先，防止借全名偷偷指向别处的同名关系。flights 的 Flight 映射展示了同一棵树上的混合形态：diverted、canceled 两个一元关系直接在顶层节点命名（object_mapping 与 relationship 平级），其余属性关系挂在以 `FLIGHT.id` 为根的树下，Delay、DateTime、Route、Aircraft、Carrier 各占一个子节点，实体子节点再嵌套 referent 映射。树形结构让"同一字段喂多条关系"不需要复制表达式，映射意图一目了然。

## 九、校验落地：validate.py 查什么、不查什么

`validation/validate.py` 五千三百余行中，本体相关检查分三层。第一层是本体自身（validate_ontology）：概念名全本体唯一、关系名概念内唯一；extends、identify_by、角色概念、QName 前缀都必须解析到已声明对象；实体不得 extends 值类型、值类型不得 extends 实体；值类型到达内置值类型的检查用不动点传播实现，断链的只报层级顶端那个，不让每个子孙重复报错；extends 环单独检测；内置概念被重新声明时类型不得篡改；ValueType 不得声明 identify_by，实体 identify_by 命名的关系必须二元；ManyToOne 要求至少一个附加角色、OneToOne 恰好一个；角色名唯一性把隐式第一角色也算进去。第二层是映射交叉校验（validate_mapping 与 validate_concept_mappings）：先解析两个 ref 并让被引文档通过自己的 schema，name 对不上即报错，引用跟不上就关掉对应半边检查；映射提到的概念必须已声明或是内置；关系必须声明在该概念或其 extends 祖先上——OntologyRelationships 类沿 ancestors 深度优先查找，注释写明与转换器仓库 OntologyReasoner 的查找顺序一致；referent 映射必须走二元关系并递归到末角色概念上，值类型禁用 referent_mappings，无简单标识的实体必须用；"简单标识"的判定 allows_expression_only 很精确：值类型放行，实体则沿 extends 链取第一个 identify_by，须恰好一条关系、二元、另一角色是值类型——子类型没有自己的标识就按超类型的方式被指称。链接树检查层级等于元数，子节点元组必须逐位 extends 父节点元组（related_through_extends 认子类型也认超类型，Any 与一切实体相关），object_mapping 显式命名的概念必须扮演末角色或与之 extends 相关；层级错了只报元数错，不再往下做角色检查。表达式里的 dataset.field 引用按 expression_language 的规范化规则比对：常规标识符大写、引号标识符按原文，声明名用 declared_name 处理关键词（名为 alter 的数据集只能以 `"ALTER"` 被引用），仅大小写不同的同名数据集合并字段池，不声明 fields 列表的数据集不暴露任何字段。第三层是明确的"不查"：derived_by 与 requires 表达式不解析——注释直言规范只以示例展示这些表达式、没有给出可供解析的文法，校验器只查空串（minLength 1 挡不住纯空白或孤立注释，用 sqlglot 判空兜底），其余计数后发一条警告"N 条表达式未做语法检查"，免得文档看起来像通过了语法校验。映射表达式解析失败同样降级为警告跳过，sqlglot 缺席时明确告知字段未检查。映射文档的 nonportable_extensions 也走核心规范同一套厂商机制：`--vendor NAME` 时携带该 vendor_name 的条目交给厂商包注册的校验器，且只交本文档的条目、不交被引文档的——引用不传递厂商校验责任。SDK 侧的测试与 schema 互为镜像：test_ontology_models 验证枚举与 schema 一致、version 与 const 一致、模型属性镜像 schema、anyOf 与空列表与空串与重名全部拒绝、YAML 强制转换（如把 name 写成非字符串）拒绝、annotations 任意 JSON 往返；test_mapping_document 对 flights/people/sap 三个示例做 YAML/JSON 双向往返，验证 name-only 引用合法、五个必填缺一报错、独立映射文档拒绝内嵌 semantic_model。

## 十、取舍与局限

把边界说清楚。其一，本体层在本版没有求值语义：没有本体查询引擎，derived_by 的递归与聚合如何执行、requires 如何强制，规范都未定义，ost 参考实现也不碰本体——它是独立 workstream，推理与转换能力在 apache/ossie-converters 独立仓库演进。其二，表达式语言未定型：schema 把 Expression 描述为 ANSI SQL 表达式，示例却用 dot-join 与方括号聚合，校验器干脆不解析，这是 draft 阶段诚实的留白而非疏忽。其三，唯一性纪律靠消费方执行：同一（模型，本体）对至多一份映射是规范约定，单文档 JSON Schema 天然表达不了跨文档约束。其四，版本史写明 0.3.0.dev0 未发布（2026-05-29 以 0.2.0.dev0 起步），带五条 breaking：根列表 ontology 改名 concepts；概念的名字字段用 name 而非 concept（concept 保留"角色扮演者/映射目标"含义）；内嵌 semantic_model 须自带 version；名、IRI、前缀 IRI、表达式禁空串；五类列表 listed-once。采用者要按 draft 对待这些接口。但设计的克制值得肯定：有家的字段进字段、没家的进 annotations、外部身份进 iri、跨模型同一性进映射文档，每条知识只写一次，校验器把能查的查死、不能查的明说——这正是系列一贯的"拒绝猜测"哲学在概念层的延伸。

## 小结与导航

Layer 4 用 EntityType/ValueType 二分、隐式第一角色、必填 verbalizes、函数依赖式多重性搭起概念骨架，用 identify_by/derived_by/requires 承载标识与业务规则，用 IRI 与 annotations 接通外部词汇，再用独立映射文档把逻辑字段接成对象与链接树——层级即元数，声明一次喂多条关系。至此四层架构全部拆完：Layer 1 定格式，Layer 2 定求值，Layer 3 定查询接口，Layer 4 定概念互操作。下一篇回到代码，把 ost 参考实现整体串起来：严格解析器、DuckDB 测试引擎与 CLI 如何支撑前面所有规范的合规验证。

- 上一篇：[05 | Layer 3：宽表查询 Lowering 与自动 Join](./05-Layer3：宽表查询Lowering与自动Join.md)
- 下一篇：[07 | ost：参考展开器与 SQL 测试引擎](07-ost：参考展开器与SQL测试引擎.md)

**本篇源码锚点**（仓库相对路径）：

- `ontology/ontology.md` —— 本体规范全文：枚举、概念、关系、派生、IRI、annotations、映射文档、版本史
- `ontology/ontology.json`、`ontology/mapping.json` —— 两份 JSON Schema，const 版本锚点与 anyOf/uniqueItems 纪律
- `examples/flights.ontology.yaml`、`examples/flights.semantic_model.yaml`、`examples/flights.mapping.yaml` —— 规范点名的完整三件套
- `examples/foaf_owl_import.yaml`、`examples/people.mapping.yaml`、`examples/sap_business_partner.mapping.yaml` —— OWL 往返、一元过滤、派生子集示例
- `validation/validate.py` —— validate_ontology、OntologyRelationships、validate_mapping、validate_concept_mappings、mapping_relationship_errors、_rule_expression_findings
- `python/tests/test_ontology_models.py`、`python/tests/test_mapping_document.py` —— schema 镜像测试与三示例往返
