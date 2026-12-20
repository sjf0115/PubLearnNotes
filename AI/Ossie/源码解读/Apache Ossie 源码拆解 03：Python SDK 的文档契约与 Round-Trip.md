# Apache Ossie 源码拆解 03：Python SDK 的文档契约与 Round-Trip

> 系列：Apache Ossie 源码拆解（8 篇）· 第 03 篇
> 事实锚点：本地 `ossie-main` 仓库副本，规范版本 `0.3.0.dev0`。仓库无 Git 元数据，源码引用使用仓库内相对路径。
> 本篇核心问题：一份 YAML/JSON 规范如何变成可执行的 Python 契约？为什么 `from_ossie_yaml` 比 `model_validate` 严格？round-trip 安全要付出哪些工程代价？

## 一、包的定位：转换器的共享地基

`python/` 目录发布的包叫 `apache-ossie`（`pyproject.toml`），定位写在 README 第一句：为 Ossie 规范提供 Pydantic v2 模型，是各家转换器解析、构造、校验、序列化 Ossie 文档的**共享地基**。它不做查询、不做语义展开——那是 07 篇 ost 参考实现的事。依赖极简：`pydantic>=2.0`、`PyYAML>=6.0`，Python 3.11 起，用 uv 管理。

核心源码只有两个文件：`python/src/ossie/models.py`（926 行，全部模型与文档方法）和 `python/src/ossie/_loading.py`（144 行，自定义 YAML/JSON 加载钩子）。`__init__.py` 把 38 个名字全部重导出，包版本号从安装元数据读取。测试有 3500 余行，比源码还多——这个比例本身就说明：SDK 的难点不在建模，而在**输入输出的边界行为**。构建用 hatchling，wheel 只打 `src/ossie`；一个容易忽略的合规细节写在 pyproject 注释里：LICENSE/NOTICE/DISCLAIMER 是仓库根文件的副本（从包目录构建时够不到根文件），`dev/release/verify-release.sh` 会检查副本与根文件一致——Apache 孵化项目的发布纪律落到了构建脚本里。

## 二、模型类族：frozen + extra="forbid"

类族分三块。核心语义模型：`OssieSemanticModel` 继承 `OssieDocument`，根部 `name` 必填、`datasets` 至少一个，`relationships`/`metrics`/`ai_context`/`nonportable_extensions` 可选。往下是 `OssieDataset`、`OssieField`、`OssieMetric`、`OssieRelationship`、`OssieExpression`、`OssieDialectExpression`、`OssieTableSource` 等。本体一侧：`OssieOntologyModel`、`OssieConceptComponent`、`OssieOntologyRelationship`，以及独立映射文档 `OssieMappingDocument`（06 篇展开）。

几乎所有模型都带同一行配置：`ConfigDict(frozen=True, extra="forbid")`。frozen 让模型不可变——构造后改字段直接抛错，测试里专门有一组 `test_frozen_*` 逐个验证；extra="forbid" 让未知键报错而不是被静默丢弃。两者合起来保证：一个模型对象序列化出去，不会带上 schema 不认识的东西，也不会被人中途改坏。唯一的例外是 `OssieAIContextObject`，它 `extra="allow"`，因为规范允许 ai_context 携带任意扩展键。

枚举也值得看一眼。`OssieDataType` 十个值与 02 篇的 datatype 清单一一对应；`OssieDialect` 列了 19 个知名方言、`OssieVendor` 列了 20 个知名厂商，但注意注释：**字段本身接受任意字符串**，枚举只是知名值的登记处，不是封闭集合。这与规范"dialect 是自由字符串"一致。`OssieVersion = Literal["0.3.0.dev0"]` 则相反，是钉死的——注释解释得很清楚：schema 用 `const` 钉住版本，若用普通 str，包就可能序列化出 schema 拒绝的版本号。

几个把规范细节落进类型系统的例子：

- `OssieExpression._require_sql_or_nonportable_dialects`（mode="after" 校验器）强制 sql 与 nonportable_dialects 至少其一，且 sql 非空、方言列表非空。
- `OssieDimension.is_time` 用 `StrictBool` 而非 `bool`。注释点明动机：Pydantic 宽松模式会把 `"yes"`、`"1"`、`1`、`1.0` 都自动转换成布尔——schema 禁止的输入被静默改写成 schema 允许的输出，错误永远不会被报告。StrictBool 把这条路堵死。`hidden` 同理。
- `_distinct` AfterValidator 镜像 schema 的 `uniqueItems`（Pydantic Field 表达不了这个关键字），挂在 `primary_key` 与每个 `unique_keys` 定义上；本体的 `extends`/`identify_by`/`derived_by` 等名单复用同一校验器。注释还区分了：键内重名非法，两个键定义重名只是冗余，交给 validate.py 报 warning。
- `OssieField.is_time_dimension()` 方法实现 02 篇的默认规则，但有个容易忽略的前提：**字段必须先有 dimension 块**。`dimension is None` 直接返回 False，哪怕 datatype 是 DateTime；有 dimension 块时显式 `is_time` 优先，否则按 temporal datatype 默认。

### 本体侧：同一套纪律的另一半类族

models.py 后半段是 Layer 4 的类型（06 篇展开语义，这里只看建模手法）。`OssieConceptComponent` 对应 schema 的 OntologyComponent：概念分 `EntityType`/`ValueType` 两类，`extends`/`identify_by`/`derived_by`/`requires` 四个名单全部复用 `_distinct`；关系声明在扮演第一角色的概念之下，`OssieRole` 的注释点明第一角色是隐式的，只有同一概念扮演多角色时才需要给后续角色起名。`OssieOntologyRelationship` 的 `verbalizes`（自然语言表述）是必填，`multiplicity` 只有 ManyToOne/OneToOne 两个值——比语义模型的关系还少一个 OneToMany。类注释特意提醒：它和 `OssieRelationship`（数据集间的 join）是两回事，不要混淆。

映射侧是一棵树：`OssieConceptMapping` 必须至少有 object_mappings 或 link_mappings 之一；`OssieObjectMapping` 与 `OssieReferentMapping` 必须至少有 expression 或嵌套 referent_mappings 之一——这两个"至少其一"都用同一个 `_require_any` 辅助函数镜像 schema 的 anyOf required 结构。`OssieLinkMapping` 的注释给出树的形状约束：节点深度等于所指关系的元数，每个孩子把父节点映射的元组延长一个角色。旧式内嵌映射 `OssieOntologyMapping` 被 schema 标记废弃，仅为存量文档保留；新映射一律用独立的 `OssieMappingDocument`，靠 `ontology_ref`/`semantic_model_ref` 两个 `OssieDocumentReference`（name 加可选 iri）指向目标文档。`OssieOntologyModel` 还持有 `prefixes`：命名空间前缀到 IRI 的映射，供 QName 形式的 iri 缩写使用。

## 三、双契约：文档严格，Python 宽松

这是整个 SDK 最核心的设计决策。`from_ossie_yaml` 的 docstring 写得很直白：`model_validate` 保持宽松，因为在 Python 里构造模型的调用方经常传入可能为 None 的值——`label=dim.label`——意思是"省略它"；而**文档是 schema 治理的工件**，严格规则只适用于文档，不适用于内存对象。

于是同一份数据走两条路会得到不同待遇。测试 `test_python_construction_still_accepts_bytes_and_sets` 演示：`name=b"sales"`（bytes）、`primary_key={"id"}`（set）走 `model_validate` 都能过——Pydantic 把 bytes 解码成字符串、把 set 转成 list；但同样的内容写成 YAML 文档走 `from_ossie_yaml` 就被拒绝。null 也一样：文档里任何属性置 null 都非法（schema 没有 nullable 属性），Python 构造传 None 则表示省略。接口形状一览：

```python
from ossie import OssieSemanticModel

# Python 构造：宽松，version 可省（默认填 0.3.0.dev0）
model = OssieSemanticModel(name="sales", datasets=[...])

# 文档加载：严格，四步管线（见下节）
doc = OssieSemanticModel.from_ossie_yaml(text)
doc = OssieSemanticModel.from_ossie_json(text)

# 序列化：默认 by_alias=True、exclude_none=True，version 置顶
yaml_text = doc.to_ossie_yaml()
json_text = doc.to_ossie_json()
```

这个分界不是偷懒，而是把类型自动转换的便利留给编程接口、把字节级保真留给交换格式。交换标准最怕的就是静默改写：输入是 set，输出变 list，round-trip 之后文档变了形，双方还以为交换成功。

## 四、加载管线：四步各管一段

`from_ossie_yaml`/`from_ossie_json` 都汇入 `_from_document`，管线四步：

**第一步，解析层拒重复键。** YAML 用 `_loading.py` 的 `UniqueKeyLoader`（继承 SafeLoader），JSON 用 `object_pairs_hook=unique_json_object`。标准解析器对重复键是"后者覆盖前者"，静默丢数据；这里一律报错，且 YAML 的错误带双位置标记——测试断言 context_mark 指向第一次出现、problem_mark 指向重复处。覆盖面很细：嵌套对象、引号键与裸键视为同一键（`"source"` 与 `source`）、`!!str` 显式标签、`=` 值键、merge 源内部的重复、甚至 JSON 的 `\u0073ource` 转义还原后与 `source` 撞车，全部拒绝。

UniqueKeyLoader 还顺手修了一个上游 bug：PyYAML 6.0.4 去掉了序列 merge 的 `submerge.reverse()`，而 construct_mapping 按顺序赋值、后键胜出，导致 `<<: [first, second]` 的优先级被颠倒——YAML 1.1 规定列表里**靠前的源覆盖靠后的**。加载器重写 `flatten_mapping`，把序列 merge 源反转后再展开，恢复正确优先级；同时从右侧对相同键节点去重，防止重复 anchor 引用让节点数指数膨胀。显式键覆盖 merge 键、重复 merge 指令、别名复用都有专门测试：`{<<: [{note: first}, {note: second}]}` 必须取 first，而两个独立 `<<:` 指令取后者，本地显式键永远最大。另一个细节：重复键检查在 SafeLoader 展平 merge **之前**做，因为展平会原地修改共享的 alias 节点，晚了就查不到作者写下的原始映射了。

**第二步，`_invalid_properties` 全树扫描。** 在 Pydantic 介入之前，先遍历整棵数据树，找出"Ossie 文档承载不了的值"，按四类原因分别汇总报错：属性置 null、非有限数（YAML 的 `.nan`/`.inf`，JSON 的非标准 `NaN`/`Infinity`——它们到了 `to_ossie_json` 会变成 null，值被偷换）、非 JSON 值（YAML date/timestamp/set/bytes/`!!omap` 元组）、非字符串映射键。四条原因文案都写成完整句子（如 "property set to null, which the schema does not allow; omit it instead"），后面跟路径列表，有测试逐字断言——诊断信息也是接口的一部分。诊断还报出 Python 类型名：`description (date)`——因为不加引号的日期在源文件里看起来就是字符串，必须告诉作者 YAML 实际读成了什么。

扫描有三个自由区，规则各不相同：ai_context 的扩展键允许 null、甚至允许 YAML 原生类型（additionalProperties: true，原样透传）；`nonportable_extensions.data` 与本体的 `annotations` 允许 null（任意 JSON），但**拒绝非 JSON 值和非字符串键**——date 在这里是 schema 错误，加引号变字符串才能过。非有限数在所有区域都拒绝，因为它无论如何序列化不回来。

**第三步，version 检查。** 文档缺 version 报错——尽管字段有默认值（Python 构造可以不带版本），schema 却列它为必填。检查不止根部：`_embedded_documents` 钩子找出嵌套的完整文档（本体旧式 `ontology_mappings[].semantic_model` 内嵌整个核心文档），逐个查 version。否则嵌入文档会被默认值"补全"后写回，掩盖缺失。核心语义模型自己不嵌入任何文档，基类的钩子默认返回空迭代器，只有本体类覆写它——这是留给文档类族的扩展点，新文档类型若有内嵌结构，只需覆写同一个钩子就能接入版本检查。

**第四步，Pydantic 校验。** `model_validate(data, context={_DOCUMENT_INPUT: True})`。这个 context 标记是下一步双契约的开关，且 Pydantic 会把它传给嵌入文档的校验器；context 保持 dict 形态，子类校验器仍能按 dict 读取（有专门测试）。

## 五、alias 图：环要拒，爆炸要防

YAML anchor/alias 是文档合法特性，但给扫描出了两道难题，`_invalid_below` 用两个集合分别解决：

- `active` 记录**当前分支**上的容器：走到自己就是环，抛"cyclic alias"。只查当前分支，所以兄弟分支复用同一 anchor 照常遍历——测试里 `primary_key: &pk [id]` 加 `unique_keys: [*pk]` 合法。环检测连 ai_context 自由区也不放过：那里 null 合法，环照样拒。为什么要专门防环？测试注释解释：`yaml.safe_load` 会把自引用 alias 解成"容器里装着自己"，无防护地遍历会抛 RecursionError——比 Pydantic 对同一输入给出的 ValidationError 糟糕得多；而自由区的环更隐蔽，`extra="allow"` 会原样收下自引用值，加载时不报错，到 `to_ossie_json` 才炸——所以必须在扫描阶段就拦住。
- `walked` 记录**已覆盖**的容器（按 id 加三个区域标志）：同一 anchor 再次到达不重复报告。这既是语义正确——anchor 在源文件里就是一个属性，报一条路径就够作者定位——也是性能保命：形如 `[*previous, *previous]` 的 anchor 链每层翻倍，64 层就是 2^64 份拷贝。测试 `test_a_reused_alias_graph_does_not_expand_exponentially` 真的构造了 64 层链，断言扫描能完成且只报一条路径。

诊断本身也有工程考量：每条原因最多列 20 条路径（`_MAX_REPORTED`），其余计数——"and 10 more"。修掉列出的，下一轮再暴露更多，避免大文档一次甩出几千条错误。

## 六、from_dataset：一个字段名的双契约

`from` 是 Python 保留字，SDK 字段只能叫 `from_dataset`，用 `Field(..., alias="from")` 映射，模型配置加 `populate_by_name=True`。于是：

- Python 构造、`model_validate`、`model_validate_json`：两个名字都收。
- 文档加载：`_require_document_key`（mode="before"）检查 context 里的 `_DOCUMENT_INPUT` 标记，发现 `from_dataset` 键就报错，且错误信息分两种——只有 `from_dataset` 时提示"改用 'from'"；两个键都在时提示"删掉 Python 字段名，'from' 已设置"。测试逐字断言这两句话，还断言错误定位到具体的 `relationships[0]`。有意思的是，`nonportable_extensions.data` 里出现 `from_dataset` 键完全合法——检查只针对关系对象本身，不碰厂商自由数据。
- 序列化：`to_ossie_*` 默认 `by_alias=True` 写出 `from`。若调用方显式 `by_alias=False`，输出的是 `from_dataset`——**那不是 Ossie 文档**，`from_ossie_*` 会拒绝加载回来。docstring 和测试都明示这一点。

同一个类里还有两个小校验器值得顺带看：`_require_equal_column_arity`（mode="after"）强制 from_columns 与 to_columns 列数相等，错误信息带上关系名和两边的实际列数；`cardinality` 字段注释则点明另一个 round-trip 细节：省略时存 None 而非默认枚举值，这样序列化不会凭空多出一个键——None 的语义就是 ManyToOne，读的一方自己解释。

一个字段名把 Python 编程便利与文档契约的张力演绎到了极致：宽松入口方便编程，严格入口守住格式，而两者之间的桥（context 标记）只在文档管线里合上。

## 七、序列化：round-trip 的三道暗礁

`to_ossie_yaml`/`to_ossie_json` 的默认值只有两个：`by_alias=True`、`exclude_none=True`，都可被 kwargs 覆盖（各有专门测试验证覆盖后行为）。另有 wrap 序列化器把 `version` 挪到输出首位，与规范示例的书写顺序一致；YAML 输出还固定 `sort_keys=False`、`allow_unicode=True`，保持作者声明的键序与中文可读。注意 `mode` 不可覆盖：YAML 输出需要只有 JSON 模式才产出的裸标量，这是 docstring 明说的限制。真正的功夫在 `_DocumentDumper`（继承 yaml.SafeDumper）处理的两类字符串：

**数字样字符串。** PyYAML 按 YAML 1.1 规则写标量，`1e3`、`08`、`0o77`、`.5e3` 这些字符串它会裸写；而 YAML 1.2 阅读器把其中一些读成数字——类型变了，连作键时都会变。`_YAML_12_NUMBER` 正则 fullmatch 命中就强制单引号。测试的注释很诚实：PyYAML 自己读 `1e3` 也是字符串，所以**只跟 PyYAML 做 round-trip 根本测不出这个 bug**，必须用 `yaml.scan` 检查标量是否 plain。

**Unicode 换行符。** NEL（U+0085）、LINE SEPARATOR、PARAGRAPH SEPARATOR 三个字符，PyYAML 会裸写：YAML 1.1 阅读器把 NEL 折叠成空格，1.2 阅读器把后两者之后的缩进当正文。Dumper 检测到就改用双引号风格，让它们以 `\N`、`\L`、`\P` 转义输出。

第三道暗礁在 ai_context：`exclude_none=True` 会删掉所有 None，但**扩展键里的 null 是合法数据**，不是"未设置的可选字段"。`OssieAIContextObject._serialize_context`（wrap 序列化器）在 exclude_none 生效时把值为 null 的扩展键补回输出，同时尊重 include/exclude。这块的测试矩阵相当奢侈：`test_ai_context_serialization.py` 把 null 扩展键挂在文档、数据集、字段、指标、关系五个层级 × JSON/YAML 两种格式上逐个验证 round-trip，嵌套对象里的 null、数组里的 null、以及 `False`/`0`/`""` 这些容易被误删的假值都要原样回来；另有 12 组参数化用例验证 include/exclude 各种写法（含 `__all__`、嵌套选择、Ellipsis）下补回逻辑不越权：被排除的键绝不因补回而死灰复燃，整个 ai_context 被 exclude 时输出里连这个键都不出现。反过来，显式 `exclude_none=False` 时声明字段（instructions/synonyms/examples）的 None 也会输出——两种 None 的去留完全由调用方的选择决定。

JSON 侧还有一个小细节：`from_ossie_json` 跳过前导 BOM（RFC 8259 允许），YAML 入口天然兼容；反过来 JSON 入口不接受 YAML 文本。

## 八、SDK 不管什么

边界要说清楚。SDK 做的是**文档契约**：结构、类型、键规则、序列化保真。它不做语义校验——字段引用的数据集是否存在、关系两端是否对得上、表达式是否符合 Metric Scoping，这些是 `validation/validate.py` 的职责（08 篇）。`OssieMappingDocument` 加载时也不跟随引用：不读被引用的文档、不查名字，路径型 iri 的解析同样交给 validate.py。README 还记录了一次 API 迁移：早期版本用 `OssieDocument` 直接当语义模型，现在这个角色归 `OssieSemanticModel`，`OssieDocument` 退为三类文档共享的基类，只持有 version 与读写方法。

测试工程本身也值得一说。conftest 的 `document_data` fixture 提供一份带字段、指标的最小文档，绝大多数用例在它上面做变异；几乎所有边界用例都参数化成 YAML/JSON 双入口各跑一遍，连"JSON 文本也能从 YAML 入口加载"这种交叉行为都有断言。有个耐人寻味的细节：fixture 里的表达式全部用 `ANSI_SQL` 方言条目而非顶层 sql——按 02 篇的规则这是合法但不可移植的写法，测试只关心文档契约不关心可移植性，两者分工恰好印证了 SDK 的边界。另有一个用例专门验证样例文档把每个声明字段都设上值，确保序列化覆盖无死角。

## 小结

这个 926 行的 SDK 可以总结成三句话：模型层用 frozen + extra="forbid" + StrictBool 把 schema 钉进类型系统；文档管线用"解析拒重复键→全树扫非法值→查 version→带 context 的 Pydantic 校验"四步，把 Pydantic 单独做不到的检查补齐；序列化用自定义 Dumper 与 wrap 序列化器守住 YAML 1.1/1.2 差异和 null 语义。贯穿始终的原则是：**Python 对象可以宽松，交换文档必须保真**——凡是会静默改写值的地方，要么拒绝，要么显式转义。

值得再问一句：为什么不直接用 JSON Schema 校验器，而要手写这套管线？因为两者的产物不同。schema 校验只回答"合法/非法"，而转换器需要的是**带类型的不可变对象**：拿到 `document.datasets[0].fields` 就能遍历、能改、能再序列化，不用在字典和校验器之间来回倒腾。Pydantic 提供了对象，但它的宽松自动类型转换与交换格式的保真要求天然冲突，于是有了双契约；schema 表达不了的细节（键内去重、列数相等、至少其一）用校验器镜像；解析器层面的坑（重复键、merge 优先级、alias 爆炸）在加载钩子里修。三层各司其职，代价是 3500 行测试——对一个要当"共享地基"的包来说，这笔投入花得值。

下一篇进入 Layer 2 关系查询接口：measure 类型如何定义、AGG 凭什么保证无重复聚合、fan-out 与 chasm trap 怎样被规范挡在门外。

---

**本篇源码锚点**：`python/src/ossie/models.py`（`_invalid_below`、`OssieExpression`、`OssieDimension`、`_distinct`、`OssieRelationship._require_document_key`、`OssieVersion`、`_DocumentDumper`、`OssieDocument._from_document`、`OssieAIContextObject._serialize_context`、`_require_any`、本体与映射类族）、`python/src/ossie/_loading.py`（`UniqueKeyLoader`、`unique_json_object`）、`python/src/ossie/__init__.py`、`python/pyproject.toml`、`python/README.md`、`python/tests/conftest.py`、`python/tests/test_loading.py`、`python/tests/test_serialization.py`、`python/tests/test_validation.py`、`python/tests/test_ai_context_serialization.py`。

**版本锚点**：`0.3.0.dev0`。

**导航**：[系列导读](README.md) · 上一篇：[02-Layer1](02-Layer1：语义模型格式与可移植表达式.md) · 下一篇：[04-Layer2：Measure类型与AGG无重复聚合](04-Layer2：Measure类型与AGG无重复聚合.md)
