# Apache Ossie 源码拆解 08：校验合规与生态边界

> 系列：Apache Ossie 源码拆解（8 篇）· 第 08 篇
> 源码版本锚点：Apache Ossie `0.3.0.dev0`（源码快照，最近正式发布为 `0.1.1`）。本文是系列最后一篇，上一篇见 [07-ost：参考展开器与SQL测试引擎](07-ost：参考展开器与SQL测试引擎.md)。

## 一、标准的三道门与一条边界

前面七篇拆完了四层规范、SDK 与 ost 测试引擎，收尾要回答的是标准项目的"治理"问题。一份语义交换标准要立得住，至少得守住三道门：第一道，文档本身合法吗——结构、名字、引用、表达式，机器能不能逐条检查？第二道，实现算对了吗——规范里每条语义有没有可执行的合规用例背书？第三道，模型在工具之间转一圈还剩多少——转换器往返的保真度能不能量化？三道门之外还有一条边界：哪些东西属于核心规范，哪些只是社区登记的扩展元数据，哪些干脆在别的仓库。Ossie 对这四个问题分别给出了 `validation/validate.py`、`compliance/` 三套测试、`compliance/portability/` 的 M0-M8 测量梯与评分器，以及 `extensions/` 注册表。本篇按这个顺序收束全系列。

## 二、校验器：一个 5379 行的单文件

`validation/validate.py` 是个刻意自包含的单文件脚本：PEP 723 头部声明依赖（jsonschema、pyyaml、sqlglot），`uv run --no-project` 就能跑，不需要项目环境。在仓库里它按相对路径找到共享 YAML 加载器与 `core-spec/ossie-schema.json`；拷到别处则需要装 Python SDK 并用 `--schema` 或 `OSSIE_SCHEMA` 指到 schema 副本——`--schema` 优先，而设了却为空的 `OSSIE_SCHEMA` 是错误而非回退默认。加载纪律与 SDK 一脉相承：`.json` 按 JSON 读（`1e-7` 是数、`"1e-7"` 是串），其余走 YAML 加载器，两者都拒绝重复键、跳过开头的 BOM。命令行还有几处小防御：`--version` 报的是核心规范的版本；`--schema` 值为空或以 `-` 开头会被拒绝（这类文件名要写成 `./-name.json`），`--` 之后的参数一律当文件名。

文件头 docstring 把检查管线列成八条：schema 结构校验之后，先查 `nonportable_extensions` 的 data 下每个值都是 JSON 值（日期、时间戳、非有限浮点被拒——schema 只把 data 定为 object 不往里看，这一层补上），ai_context 不得含非有限浮点；然后是名字唯一与键声明、关系引用有效、关系两侧列数相等、sqlglot 语法检查、指标方言一致性与表达式纯度（警告，对应 issue #279）。第七条最容易踩：可移植表达式必须是表达式——OSSIE_SQL_2026 的字段或指标表达式若是个查询（子查询、集合运算、VALUES、投影列表、FROM/WHERE 等子句）直接报错。第八条留了余地：数据集 source 写成查询时按 SQL 解析，失败只警告，因为 source 不声明方言。退出码语义清楚：所有文件都检查完（不因一个失败而中断），全过退 0，校验失败或参数/schema 非法退 1，警告不影响退出码。

`validation/test_validate.py`（724 行、59 个测试）的重心出乎意料地集中在 YAML 重复键上：merge 键与别名、锚点递归、引号等价键、显式标签等价键、`010` 与 `8` 这类整数拼写等价、布尔与整数键相等、不可哈希键、多文档流，甚至"重复键错误要报出两处位置"。这不是过度测试——YAML 的合并与别名语义让"重复"远比表面复杂，而重复键静默覆盖正是配置文档最阴险的事故源。

本体与映射文档走同一入口、换一份 schema。本体侧查概念与关系名唯一、命名空间前缀 IRI 合法、extends/identify_by/角色/QName 都能解析到声明、实体与值类型的 extends 和 identify_by 纪律、每种关系多重性要求的元数；derived_by 与 requires 表达式不解析（06 篇拆过的取舍），空串报错、其余计数发一条警告。每个 ontology_mappings 内嵌的语义模型接受与独立模型相同的核心检查，concept_mappings 接受映射交叉检查，且每条诊断都带上映射路径。映射侧的交叉检查对着 iri 指向的本体与模型逐条核：引用名须等于解析到的文档名、每个概念须在被引本体声明或属内置、referent 与 link 命名的关系须在概念上声明或经 extends 继承、表达式里的每个 dataset.field 须是模型声明的字段。被引用文档先过它自己的 schema——这条链式校验让映射文档无法把非法模型藏在引用后面。

## 三、--report：可移植性体检报告

`--report` 给通过 schema 的语义模型出一份可移植性报告：多少字段与指标写了顶层 sql、多少只有 nonportable_dialects 条目（逐个点名并列出方言）、nonportable_extensions 有多少条、挂在哪些位置（model/dataset/field/metric/relationship）、来自哪些厂商、占文档多大份额。两个细节见功力。其一，判定"可移植"只认顶层 sql：nonportable_dialects 里标着 OSSIE_SQL_2026 的条目照样是 opaque，不算可移植形式——这与 grader 的口径完全一致。其二，份额按"键与值的文本长度"计量，而且遍历是迭代而非递归、容器按身份只计一次：注释解释了原因，有些能通过校验的文档根本没法 dump——ai_context 下以日期为键或别名指向自身锚点时 json.dumps 会失败，yaml.safe_dump 对某些合法嵌套也会失败。连超出 Python 十进制打印上限的大整数都有兜底：按 bit_length 估算位数。别名重复的计量规则也写死了：容器无论被多少别名指向只计一次，标量每出现一次计一次；与模型主体共享的容器算模型的——实现上先算去掉扩展条目的模型、再算条目，两趟共用一个已见集合。输出形如 Fields/Metrics 各一行总数与 sql 计数，扩展条目报条数、百分比份额、位置分布与厂商分布。报告只检查可移植形式是否存在，不拿它与旁边的方言条目比对内容，也不改变校验结果与退出码——体检归体检，判决归判决。

## 四、--vendor：把厂商 payload 交给厂商自己

核心规范不解释厂商 data，但给了一个注册机制：厂商包在 entry point group `ossie.vendor_validators` 下以 token 为名注册一个 `check(payload, site)` 可调用对象，`--vendor THOUGHTSPOT` 就把模型、映射文档、乃至本体 ontology_mappings 内嵌模型里该厂商的条目逐个交过去。契约设计得相当防御：payload 是 data 的副本；site 带 kind/name/dataset 属性，site.node 是条目所附对象的副本且剥掉了全部 nonportable_extensions——别的厂商条目和校验器自己的其他条目都不在里面，但可能含日期这类非 JSON 值。site 不定位到具体条目：两个内嵌模型可以产生相同的 site，同一对象上同厂商的两条也是如此。

返回值契约同样严格：字符串是错误；dict 须有 message 字符串、severity 只许 error/warning；None、空串、空 dict 算无发现；但列表或元组永远读作多条发现，其中混着的空串空 dict 不会被跳过而是报错。校验器抛异常或退出、返回畸形 dict、消息全空白，都报为错误并指明问题。警告打印但不失败；错误前缀形如 `[Vendor THOUGHTSPOT] Field 'orders.amount' in model 'sales': ...`，内嵌模型还会带上 `ontology_mappings -> 0 -> semantic_model` 路径。边界也划清了：只在文档通过 schema 与其他检查后才跑厂商检查；只交本文件的条目，被引用文档的不交（06 篇提过的这条在此落地）；其他厂商的条目谁也不交；点名了未安装校验器的厂商是错误。

## 五、合规测试：三套套件各守一层

`compliance/` 的主体是三套测试，另有一对表达式夹具。`expressions/valid.txt` 与 `invalid.txt`（126 与 81 行）是 OSSIE_SQL_2026 语法的符合性夹具：每行一个表达式，valid 的每行必须被解析器接受、invalid 的每行必须被拒绝，参考解析器在 `core-spec/grammar/`。函数名不在语法检查范围内，所以一个通用调用代表所有函数；examples 里的表达式由 SDK 测试覆盖、不在此重复。invalid 一侧全是精心挑的边界：比较不许链式（`a = b = c` 拒，加括号的 `(a = b) = c` 收）、NOT 产生布尔值而值槽不收（`x = NOT a` 拒、`x = (NOT a)` 收）、INTERVAL 不属于 OSSIE_SQL_2026（日期算术用 DATEADD）、空引号标识符拒、`::` 转型与 ARRAY 下标等语法没有 token 的构造拒。这一对文件就是 02 篇表达式语言规范的可执行形态。

`query/`（46 个脚本、68 个用例）守 Layer 2 关系查询接口，全部用同一份 SCOTT 数据与模型。每个脚本三条开场命令：connect("scott")、set("doubleDigits", 2)、modelFile 装模型；注释写用例 ID、英文 Question、被测行为与规范章节——Question 帮人读，不是测试输入，查询才是 ground truth。核心设计是规范性的分层：executeExpand 的期望输出里，结果表是规范性的，展开文本不是——另一实现可以用任何方式求值只要结果相同；展开若与规范冲突，规范对、用例必须修。结果语义以标准 SQL 为宿主方言（空集 SUM 为 NULL、COUNT 为 0），表达式语言固定的行为优先（DAYOFWEEK 按 ISO、ROUND 半远离零、整数相除保留分数）。还有一条 MUST NOT 值得记：用例不得返回 scale 由实现定义的精确数值——对精确数做 AVG 必须先 CAST 成 DOUBLE，`10 / 3` 不许出现而 `30 / 20`（真值恰为 1.5）允许。比较规则按位置对列、行按多重集、类型不比（29025.00 匹配 29025）、近似数舍入两位后比——而 ost 本身比这些规则更严，逐字符比文本。近似数比较规则明标 provisional，跨引擎浮点容差仍是开放问题。脚本组织也有讲究：多数一脚本一案，但变体案寄居在主案脚本里（B5a 在 b05、B8a/B8b 在 b08、B9a 到 B13a 各随 B9 到 B13）；测表达式语言规则而非查询接口的脚本按规则命名、用例无 ID（numeric_semantics、dayofweek_iso 等八个），join_without_measures 则是 issue #813 的回归测试。新增用例的纪律值得抄：不许改 scott.sql 的既有值（所有期望结果依赖它们），新表要同时加进合规目录与 ost fixture 两处；期望输出不许手写，先写无输出脚本跑 --update 生成；结果必须独立于被测展开器核验——手工或对源表写普通查询，并在注释里解释结果为什么是这些值。

`wide_table/`（63 个脚本）守 Layer 3，夹具本身就是陷阱设计。retail 数据来自规范附录 B；stores 补上附录 B.3 没给行的场景：SS4 的 customer_id 为 NULL、C3 的 region 为 NULL，LEFT JOIN 把两笔金额都放进 NULL 组；SR3 的 item_id 非 NULL 却匹配不到 item——假设"非 NULL 键必有匹配"的 lowering 会丢掉 SR3 却留下 SS4，a23 专测这个。stores_ambiguous_model 加一条 closing_date_id 关系制造双路径，e24/e25 测 E_AMBIGUOUS_PATH，而 a21 证明该错误只适用于 lowering 真正 join 的数据集之间。history 数据故意违反声明的基数：C1 两个版本同 region 同 segment，不去重的 join 会把订单数翻倍。错误用例 e01-e19 按规范第 8 节错误表的行序排列，e20/e21、e28 专测这个顺序本身。宽表套件还给了实现降级空间：返回行的用例可以用 E_UNSUPPORTED_QUERY 拒绝，算 unsupported 不算 failed；但报错用例不可拒绝，因为第 8 节规定了错误优先级。结果绑定也有专门用例：a09/a25/a26 测 SQL 绑定的列名（默认名、别名、分支内与跨分支重名），a27/a28 与 e29-e31 测 JSON 绑定——e29/e30 期望 E_NAME_COLLISION，e31 验证第 8 节错误先于绑定错误；a24 测空过滤列表等价于无过滤，a32/a33 测 join 无匹配或 NULL 行上的过滤（比较去掉该行、IS DISTINCT FROM 保留）。一个方向细节：retail_model 把 customers_to_visits 声明在 customers 侧（附录 B 声明在引用侧），但查询步从 visits 跨向 customers，路径不变——关系声明方向与遍历方向是两回事。ost 尚不能运行的用例前置 skip 并附跟踪 issue 的 URL，修复的 PR 移除 skip 后脚本即通过。

## 六、M0-M8：把"转换保真度"变成可测量

第三道门最有意思。合规只回答"合法吗"，不回答"转换器转一圈还剩多少"。`compliance/portability/` 的答案是一座测量梯：M0 基线（一数据集一字段一 SUM）到 M8 占比（x / SUM(x) OVER ()），每级恰好加一种能力——M1 标量计算列、M2 核心聚合六件套、M3 过滤聚合（无 ELSE 的 CASE 形与 FILTER 形）、M4 跨数据集指标、M5 指标组合（内联或 AGG 引用）、M6 日期时间标量、M7 带 ORDER BY 的窗口、M8 窗口占比。每级只加一个构造，转换器输出的差异就能定位到单一构造。设计规则三条：全部夹具只用顶层 sql 书写（唯一可移植形式，任何 nonportable_dialects 条目连 ANSI_SQL 都是 opaque，issue #870）；限定引用 dataset.field 为主夹具、裸名作兄弟变体（数据集级指标是规范唯一允许指标里单段字段名的位置，#486）；合规是地板不是测量——每个夹具都过 validate.py，保真度由 grader 在其上度量。夹具测的是规范而非某个转换器，所以放在本仓库；转换器本身在 apache/ossie-converters 独立仓库。

`grader/grade.py`（约 660 行）不驱动转换器，只拿输入文档与返回文档逐元素 diff，输出 manifest.yaml 定义的词表：PORTABLE（带 TAG_PRESERVED 子旗）、REWRITTEN、SURVIVED_VENDOR_ONLY、PLACEHOLDER、ADDED、RELABELED、DROPPED_DIAGNOSED、DROPPED_SILENT、REJECTED。几个判定规则体现了对"等价"的诚实：默认文本比较，语义比较只在能证明时介入——sqlglot 可用时比规范化表达式树，证明只是重新限定、去引号、重排的 REWRITTEN 标 cosmetic，证明不了的留给人工；SQL 的真正语义等价一般不可判定，评分器不假装自己能判定。限定符是语义不是拼写：每个列名先按输入模型解析到声明它的数据集，`customers.amount` 对 `sales.amount` 即使只有 sales 声明 amount 也要人工复核；AGG(dataset.metric) 的参数按数据集级指标表解析。窗口 NULL 位置跟随书写标签：sqlglot 基础方言把 NULL 当最小，与 OSSIE_SQL_2026 默认相反（#587），所以顶层 sql 用定制的 nulls_are_large 读取器比较，把默认显式化（DESC NULLS FIRST）算 cosmetic、翻转算 review；其他方言的省略与显式只有在两种排序下都一致才算 cosmetic。还有身份修复：被丢的输入元素与新增的输出元素若携带等价表达式（有转换器把表达式写成名字），配对成一个"身份未保留"的 REWRITTEN，而不是记一次 drop 加一次无关 add。REJECTED 专指没返回文档；返回了合法但空元素的文档算 return，元素逐个记 DROPPED。diagnosed 与 silent 之分、PLACEHOLDER（BLANK()、BLANK、NULL 三个替身 token）识别，都需要 `--diagnostics` 传入转换器自己的警告；警告里点名元素的匹配也有规则——指标名允许带限定（有转换器写 sales.total_amount），字段短名不许带限定（orders.amount 不算点名 sales.amount）。数据集改名不必然丢身份：返回的数据集若不在输入名下、但 source 恰好等于唯一一个输入数据集的 source，就建立别名映射（有转换器按源表名命名数据集），限定符按别名解析后再比。指标在模型级与数据集级之间搬家、表达式不变，也判 REWRITTEN——身份未保留。test_grade.py（1010 行）每个结局一个测试，外加把真实 M0-M8 夹具过一遍 no-op 转换器断言全 PORTABLE 的恒等检查。

## 七、extensions：注册表不是规范

`extensions/` 的定位一句话：核心规范厂商中立，只定义一种表达式语言；这个目录是社区对齐 dialect 与 vendor token 拼写的共享注册表，不是规范的一部分。列表不背书任何工具、也不穷尽——token 是自由字符串，任何值都合法；匹配精确且大小写敏感（登记 SNOWFLAKE 而非 snowflake）；按字母排序且有测试强制。dialect 表 19 个 token（ANSI_SQL 到 TRINO，含 DAX、MDX、SPARQL 这类非 SQL 语言），OSSIE_SQL_2026 不在列——它写在顶层 sql 里，不是方言。vendor 表 20 个 token，且明确没有跨厂商共享 token：多家都需要的元数据应该进核心规范获得定义语义，而不是塞进扩展 payload。个别厂商还有自己的约定，如 RILL 用 data 里的 `_v` 键给 payload 版本化。

`nonportable_extensions.md` 是一篇 YAML 陷阱大全：data 必须是 JSON，未加引号的日期会变成日期对象、`.inf`/`.nan` 变成非有限浮点，都被拒；`yes`/`NO`/`010` 不加引号会通过校验但不再是写下的文本（加载成布尔与整数 8），校验器无法分辨——字符重要就加引号；`1e3` 在本项目 PyYAML 下是字符串，别的加载器可能读成 1000。`function_mappings.md` 则是非规范性的函数对照参考，几处差异值得数据工程师警惕：DAX 的 COUNT 要映到 COUNTA、COUNT(DISTINCT) 要映到 DISTINCTCOUNTNOBLANK（否则 BLANK 被算进 distinct 集，可空列上差一）；空集上 SQL 计数返回 0 而 DAX 返回 BLANK，这是 DAX 有意为之；DATEDIFF 有"跨边界数"与"整单位数"两种读法，规范定义为前者，后者引擎要用 DATE_TRUNC 双参数或年月算术改写；GREATEST/LEAST 按 SQL:2023 T054 任一参数 NULL 即 NULL，而 DuckDB/Postgres 跳过 NULL，改写式 CASE WHEN 守卫会让参数求值两次，RANDOM() 这类非确定参数会给出两个值；Sigma 的窗口函数分区与排序来自工作簿 UI 配置而非公式文本，无法从字符串恢复，转换器只能原样携带在 SIGMA 方言里。`dialects/pyiceberg.md` 展示了一个方言如何被精确圈界：PYICEBERG 是 PyIceberg 谓词字符串语法（参考实现最低 0.10.0），只用于布尔字段、只是谓词不是完整表达式语言，支持 IS NAN、只许列对字面量、LIKE 只许尾部单 %，函数调用与分区变换一律不支持；校验器对它跳过 SQL 解析，但跳过不等于校验。文档连版本兼容都写了：PyIceberg 0.11/0.12 里 true/false 常量与 AND/OR 组合会失败，面向这些版本的作者应避免；ICEBERG 这个名字留给未来提案（如 REST catalog 的 JSON 表达式形式），不被 PYICEBERG 占用。

## 八、生态边界与系列收束

把边界画全：转换器在 apache/ossie-converters 仓库，本仓库只放测它们的夹具与评分器；`rest/openapi.yaml` 是 Beta 状态的 REST API 规范（明说可能不兼容变更，操作挂在 /v1 前缀下，GET /config 不带版本供客户端发现服务端实现的 API 版本，媒体类型带 version 参数如 `application/vnd.ossie+json; version="0.3"`），仓库里没有服务端实现；ROADMAP 是规划不是已实现。版本线上，`docs/index.md` 写明当前 0.3.0.dev0、最近发布 0.1.1（2025-12-11 初始发布），0.3.0.dev0 带着 06 篇讲过的五条 breaking 变更尚未发布。

回看全系列：01 篇立起四层架构与设计空间，02/04/05/06 逐层拆规范，03 拆 SDK 的文档契约，07 拆把规范变成可执行证据的 ost，本篇拆守住标准的三道门。Ossie 给出的样板是：语义交换标准的核心资产不是代码量，而是"每条语义都有格式定义、有校验规则、有合规用例、有保真度测量"的闭环。它的局限也清楚——参考实现绑定 DuckDB、近似数比较规则未定、REST 只有纸面规范、生态转换器尚在独立仓库演进。对正在做 DataAgent 语义层的团队，这套"规范即测试、注册表即边界"的工程纪律，比任何单个功能都值得抄。

- 上一篇：[07-ost：参考展开器与SQL测试引擎](07-ost：参考展开器与SQL测试引擎.md)
- 系列入口：[01-总览：语义交换标准与四层架构](01-总览：语义交换标准与四层架构.md)

**源码锚点清单**（仓库相对路径）：

- `validation/validate.py`：八条检查管线、portability_report、vendor 机制（5379 行）
- `validation/README.md`、`validation/test_validate.py`：用法与 59 个测试（重复键纪律为主）
- `compliance/expressions/valid.txt`、`invalid.txt`：语法符合性夹具
- `compliance/query/README.md`：46 脚本 68 用例的组织与比较规则
- `compliance/wide_table/README.md`：63 脚本、陷阱夹具与 E_UNSUPPORTED_QUERY 降级
- `compliance/portability/README.md`、`manifest.yaml`：M0-M8 测量梯与结局词表
- `compliance/portability/grader/grade.py`、`grader/README.md`、`grader/test_grade.py`：保真度评分器
- `extensions/README.md`、`nonportable_dialects.md`、`vendors.md`、`nonportable_extensions.md`、`function_mappings.md`、`dialects/pyiceberg.md`：注册表与扩展契约
- `rest/openapi.yaml`、`docs/index.md`、`core-spec/spec.md`：Beta API 与版本史
