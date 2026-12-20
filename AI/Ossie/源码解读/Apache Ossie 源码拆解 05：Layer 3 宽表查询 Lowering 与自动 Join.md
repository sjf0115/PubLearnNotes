# Apache Ossie 源码拆解 05：Layer 3 宽表查询 Lowering 与自动 Join

> 系列：Apache Ossie 源码拆解（8 篇）· 第 05 篇
> 版本锚点：`0.3.0.dev0`（draft 阶段规范，语义可能随版本调整）
> 本篇精读对象：`core-spec/wide_table_semantics.md`（584 行）、`ost/src/ossie_ost/lowering.py`（941 行）与 `json_binding.py`、`compliance/wide_table/` 合规套件及 retail/stores/history 三套 fixture。

上一篇结尾留了一个问题：Layer 2 把"算对指标"的责任交给了引擎，但消费方仍然要自己写 SQL、自己选 join。对 BI 工具这或许可接受，对 AI Agent 和即席问答就太苛刻了——它们想要的是"按地区给我订单额和退货额"，而不是一段需要精心构造的查询。Layer 3（Wide Table Query Interface，宽表查询接口）为此而生：消费方只报名字——维度、指标、过滤条件——引擎负责选 join、拆指标、拼结果。本篇拆解这份规范如何把一个 JSON 请求确定性地 lowering 成 Layer 2 查询，以及 ost 参考实现的落地细节。

## 一、难点引入：一个比率指标的三种算法

规范附录 B.6 用 TPC-DS 模型里的 `store_productivity`（人均销售额）把难点摆了出来：分子是销售明细表的销售总额，分母是门店表的员工总数。两张表粒度不同，直接 join 后聚合，门店 1 的员工数会被两条销售明细各带一遍，算出 600/30=20；若对员工数做 SUM DISTINCT，两家门店恰好都是 10 人，又只算一份，得 600/10=60。正确答案是 600/20=30：每个聚合各自回到自己的源表上算。a08 用例是同一问题的零售版：`revenue_per_customer` 等于订单总额除以客户数，客户 C4 没有订单，若从订单 join 客户再计数，C4 被丢掉，得 650/3；正确做法是两个聚合各算各的，650/4=162.5。

这类"不同粒度的指标放进同一个结果"的需求，正是传统宽表方案的死穴：预 join 的宽表要么重复计数，要么丢失无匹配的行。Layer 3 的答案不是造一张物理宽表，而是一个逻辑接口：每个指标拆成若干组件，每个组件在自己的 home 数据集上独立聚合，最后按维度键拼起来。"宽表"只是消费方看到的样子，不是引擎执行的东西。

## 二、定位、设计原则与"宽表不是关系"

规范第 1 节把 Layer 3 定义为面向 agent、即席查询和没有自建数据模型的 BI 工具的简化接口。本版只覆盖共享维度场景：指标的数据集经由多对一步骤到达公共维度，包括星型模型和多事实表共享维表。歧义或不支持的情形一律报错，绝不猜测。四条设计原则延续了系列一贯的克制：P1 复用 AGG，measure 求值完全交给 Layer 2，Layer 3 不新增任何求值规则；P2 显式默认，未被过滤的行都贡献、无匹配行进 NULL 组、每个指标的组都保留；P3 拒绝不支持的情形，不得静默忽略未知选项，答不了就拒绝而不是近似作答；P4 语义与语法分离，规范定义含义，查询表示与结果绑定定义编码。

6.1 节有一条必须理解的声明：宽表不是 SQL 关系。Layer 2 有闭包保证——增删 measure 不改变分组；Layer 3 没有，因为每个指标从自己的 home 数据集供给分组。附录 B.1 的数据上，按 `customers.region` 查订单额得 EAST、WEST，查退货额得 EAST、NORTH，不带指标则三个地区都在。依赖关系闭包的工具（比如要把 Top-N 子查询折叠进外层查询）应当用 Layer 2；只要答案的客户端直接用 Layer 3。想让维度值齐全，可以补一个维度数据集自己的指标，如 `customers.customer_count`。这条分界解释了为什么两层并存而不是互相替代。

## 三、查询形状：引用、过滤与结果契约

逻辑宽表包含模型里全部字段与指标，引用有三种形态：`dataset.field`、`dataset.metric`、模型级指标裸名。由于 Layer 1 规定字段与数据集级指标共享命名空间，引用天然无歧义，标识符按 Layer 1 规范化规则比较。查询三个部分——dimensions、metrics、filters——都可选，但至少要有一个维度或指标，否则报 `E_EMPTY_AGGREGATION_QUERY`。分组语义等价于 GROUP BY ALL：有指标有维度则每个维度组合一行，只有维度则返回去重组合，只有指标则一行。本版不支持指标表达式、行明细、排序、limit 和指标值谓词，全部留给附录 A 的未来版本。

过滤条件的规则最见功力。filters 是列表但本版至多一条，两条即报 `E_DEFERRED_MULTIPLE_FILTERS`——列表形状是为未来多过滤器预留的，先拒绝以免语义被既成事实锁死。所有字段引用必须属于同一个数据集，跨数据集报 `E_CROSS_DATASET_FILTER`；不得含聚合、指标引用或窗口函数。没有字段引用的过滤器（如 `FALSE`）没有数据集，免做可达性检查，在每个分支里求值。过滤器作用于每个分支的 join 结果行，FALSE 与 NULL 都删行。规范特意举了一对易混例子：对没有匹配客户的订单，`customers.region <> 'WEST'` 会删掉它（NULL 比较得 NULL），而 `IS DISTINCT FROM 'WEST'` 保留它——三值逻辑的细节被写进了规范正文而非留给实现。

结果契约同样钉得很死：每个查询条目一列，先维度后指标、各按列表顺序，列按位置识别；每个去重维度组合一行，NULL 视为相等；行序未定义。指标值一般不可再聚合——把各地区的 COUNT DISTINCT 客户数加起来不等于总客户数，消费方必须重新查询，这与 Layer 2 第 8.5 节的义务一脉相承。结果有两种绑定：SQL 绑定列名取别名或引用末段标识符，允许重名，引擎若返回不了重名可以拒绝但不得改名；JSON 绑定以 `columns` 加 `rows` 表达，无别名列以完整引用命名，于是 orders 与 returns 的同名指标 `total_amount` 无需别名即可区分，名字在字符串与规范化两个层面都必须唯一，否则报绑定层的 `E_NAME_COLLISION`。

## 四、路径：基数决定方向，歧义必须报错

第 4 节把关系图上的行走规则形式化。一条 step 沿关系从 from 走到 to，当且仅当声明基数是 ManyToOne 或 OneToOne；OneToMany 或 OneToOne 则允许反向。数据满足声明基数时，一步至多匹配一行。path 是不重复数据集的 step 序列，到自身的路径为空。关键规则：若 X 到 Y 存在两条以上路径，引擎必须报 `E_AMBIGUOUS_PATH`，哪怕一条更短。e24 用例演示了这一点：stores 模型里 store_sales 经 sale_date_id 直达 date_dim，歧义版模型加了一条 store 经 closing_date_id 到 date_dim 的关系，于是"按年看销售额"这种最常见的查询也被拒绝——引擎不猜"较短的那条大概是想要的"。自关系不参与路径；反向 step（如 ManyToOne 的 to 到 from）超出本版共享维度范围，Layer 2 的 AGG 其实能处理，但 Layer 3 不接。

声明基数只决定哪些路径存在，不承诺数据真的满足它。数据违反时，结果仍是 Layer 2 lowering 的结果：home 行在过滤后匹配的每个组里各计一次。a29 用例专门构造了违反场景：history fixture 的 customers 每个客户有多版本行、干脆不声明主键，orders_to_customers 却声明 ManyToOne。C1 的两个版本都在 EAST，C2 的版本分属 EAST 和 WEST，于是按地区看订单额得 EAST 250、WEST 350；不去重的 join 会算出 EAST 450，而"每个客户只取一行"的 join 又会把 O3 漏出一个地区。规范不要求引擎检测违反，只要求违反时语义仍然确定——去重交给 Layer 2 的 AGG，Layer 3 的 lowering 里甚至看不到去重逻辑。

## 五、Lowering 五步：组件、可达、分支、拼接、锚点

第 5 节是规范主体，流程五步。第一步拆组件：数据集级指标无论表达式多复杂——`SUM(revenue)/NULLIF(COUNT(*),0)`、带 FILTER 的 COUNT、甚至内部调用 `AGG(source.measure)`——都是一个组件、一次 AGG，home 就是声明它的数据集。模型级指标则每个聚合调用各成一个组件，home 是参数唯一读取的数据集，FILTER 子句必须读同一数据集且不决定 home；标量部分留到组件值算出后再求值。组件的空输入值被明确定义：SUM 得 NULL、COUNT 得 0、`COALESCE(SUM(x),0)` 得 0。模型级指标还有四类拒绝：聚合外的裸字段、窗口函数、参数读多个数据集、参数不读任何数据集——retail 模型特意养了四个"坏指标"（amount_less_order、running_revenue、order_less_return、row_count）供错误用例点名。注意模型级 `COUNT(*)` 被拒而数据集级 `COUNT(*) FILTER(...)` 合法，差别就在 home 是否确定。

第二步查可达：指标的数据集是其全部组件的 home，一个维度数据集必须被每个指标的每个 home 到达。没有任何指标到达报 `E_NO_PATH`，部分到达报 `E_PARTIAL_DIMENSION_REACHABILITY`，过滤器数据集不可达报 `E_UNSUPPORTED_FILTER_PATH`。于是 tickets 这种孤立数据集的指标可以与订单指标同查（无维度时各算各的），但加上 customers.region 维度就会被拒绝。第三步建分支：同 home 的组件成一个分支，join 树是 home 到各维度数据集与过滤器数据集的路径并集，每步一个 LEFT JOIN 保住无匹配的 home 行，过滤器作为 WHERE 进入每个分支。第四步拼接：多分支时键取各分支维度组合的并集（UNION 天然把 NULL 视为相等），缺行的分支取空输入值。这里有个精微区分：NULL 组里的分支行与缺失的分支行不同——前者供给该组的真实值，后者供给空输入值。实现用 `1 AS present` 标记行存在，`CASE WHEN present IS NULL THEN 空输入值` 兜底；对永不为 NULL 的 COUNT 可以简化成 COALESCE，对可能为 NULL 的 SUM 则不行。附录 B.2 还警告了 FULL JOIN 链式拼接的陷阱：新分支必须对已合并的 COALESCE 键匹配，只对某一个早先分支匹配会把 NORTH 拆成两行。无维度时各分支一行，直接 CROSS JOIN。第五步处理纯维度查询：选一个能到达其他所有维度数据集的锚点，无锚点报 `E_NO_ANCHOR`，多个候选报 `E_AMBIGUOUS_PATH`，过滤器不影响锚点选择。

## 六、ost 实现：一份 lowering，两份产物

`lowering.py` 的入口 `lower()` 返回一个 frozen 的 `Lowering`，里面不止 SQL，还有模型本身——因为模型级指标的组件要以内部名字（c1、c2）注册成 home 数据集的新 measure，展开器才能用 AGG 求值。a08 的期望输出清楚展示了这份双产物：SQL 头部注释声明 `orders.c1 is SUM(amount)`、`customers.c2 is COUNT(DISTINCT customer_id)`，查询体里两个分支 CROSS JOIN 后做除法。组件名用 `_fresh` 生成，避开查询已用名、home 数据集成员名和保留的 PRESENT。

错误检查严格按第 8 节表格的行序执行：多过滤器、空查询、名字解析、维度指标错位、过滤器三类违规、模型指标三类违规、路径类错误，依次落在 `lower()`、`_resolve`、`_check_filter`、`_check_model_metrics`、`_check_paths` 里，`LoweringError` 的消息以错误码开头。e20/e21/e28 三个用例专门测试这个优先级顺序。几个实现细节值得记录：过滤器解析时拒绝 METRIC 调用，因为过滤器是消费方写的 Layer 1 表达式，而 METRIC 在 OSSIE_SQL_2026 里保留，若放行会被展开器当成 lowering 自己的构造透传；空输入值计算 `_empty` 把每个聚合替换成空值后做 COALESCE 折叠，且刻意保留复合表达式外的函数调用——`2 * COALESCE(NULL, 0+1)` 若直接代入加法会因优先级变成 `2*0+1`，注释里写明了这个坑；组件占位符用 `$c` 这个不可能是真实别名的表名，替换时不会误伤。

厂商方言的处理再次体现规范纪律：`_model_with_components` 给新增 measure 保留原方言，写进 `nonportable_dialects` 而非顶层 sql——存成 sql 等于宣称它是可移植的 OSSIE_SQL_2026，而厂商表达式对规范是 opaque 的。`json_binding.py` 则实现结果绑定：列名冲突同时按字符串与规范化键检测，报错指出第几列与第几列重名；`expression` 按模型拼写输出，非常规标识符或 DuckDB 保留字才加双引号；行按确定性键排序，NULL 与空串在排序键里被区分。整个 lowering 不生成物理执行计划，产物仍是 Layer 2 查询，交给上一篇的展开器继续走 joined/spine 策略——两层实现串成一条完整的求值链。

## 七、保证、合规与"拒绝也算合规"

第 6 节把 lowering 的性质总结为六条保证：S1 保住 home 行（未匹配进 NULL 组）、S2 不重复计数（靠 AGG）、S3 保住每个指标的组、S4 不做不安全的再聚合、S5 不给静默错误答案、S6 过滤器不能增加结果行。S6 依赖本版没有排序、limit 和指标值谓词——附录 A 明言一旦引入 limit 或 HAVING，S6 即被打破，这是未来扩展必须偿还的语义债。

第 9 节的合规观很有个性：引擎可以用 `E_UNSUPPORTED_QUERY` 拒绝任何本版能答的查询而仍然合规，但不得给出不同的答案——合规实现是规范的子集，永远不是变体。合规套件据此设计：返回行的用例可以被 decline，记为"不支持"而非"失败"；报错用例不可 decline，因为错误优先级是规范钉死的。套件用三套 fixture：retail 数据直接来自规范附录，stores 补上附录 B.3 没给行的场景（SS4 的 customer_id 为 NULL、SR3 的 item_id 非 NULL 却无匹配，a23 专测"非 NULL 键必有匹配"的错误假设），history 构造基数违反。`executeLower` 走 lowering→展开→执行全链，lowering 文本非规范、结果与错误码规范；`executeJson` 额外断言 JSON 绑定。ost 尚不能跑的用例以 skip 加 issue 链接挂起，修复合入时移除 skip——测试债务被显式登记而非悄悄删除。

套件共 63 个脚本：`a*` 返回行、`e*` 报错，e01–e19 恰按规范第 8 节错误表的行序排列（没有 e10）。比较规则给实现留了余地：行按多重集比、类型不比——实现返回的 `350.00` 匹配期望的 `350`；数值列中只有 `revenue_per_customer` 按近似数比较（它的表达式把分子 CAST 成 DOUBLE），其余都按精确数比。而 ost 自身比规范更严：逐字符比每个单元格的文本，期望写什么就必须输出什么。

## 八、边界与未来：什么时候该退回 Layer 2

第 7 节非规范地列了退回 Layer 2 的场景：一对多路径（按演员身高看电影票房，Layer 3 报 E_NO_PATH，Layer 2 经 appearances 桥表 join 后 AGG 保证每部电影只计一次）、只作用于部分指标的过滤器、跨数据集过滤器、保全维度值、以及 ORDER BY/LIMIT/HAVING/INNER JOIN 和歧义路径的显式选择。附录 A 则规划了未来的 Layer 3 选项：按指标覆盖过滤与路径、显式关系角色（销售日期对关店日期）、多过滤器、跨数据集表达式、分组集（拼接键要纳入 GROUPING() 以区分小计与 NULL 组）、以及恢复闭包的锚定指标查询。两条归属原则值得记住：路径/join/过滤的控制属于 Layer 3，measure 求值的控制属于 Layer 2——所以 trusted cardinality（类似 SQL RELY 约束，允许引擎跳过防重）被划给 Layer 2，因为它改变求值语义且会让 S5 在违反数据上失效。

局限如实记录：本版没有 SQL 查询语法（只有 JSON 表示）、没有物理执行定义、日期等类型的 JSON 编码未指定、多过滤器与窗口指标都是 deferred。加上 draft 状态，Layer 3 今天是一份语义完整、边界清晰但表面尚窄的规范——它宁可拒绝也不猜测的姿态，恰好是 DataAgent 最需要的品质：宁可让 Agent 换一种问法，也不能让它拿到一个看似合理的错误数字。

## 小结

Layer 3 的核心贡献是把"自动 join"从启发式变成确定性算法：基数决定路径方向、歧义必报错、组件各归 home、分支 LEFT JOIN 保行、键并集拼接、空输入值兜底。它不发明求值语义——一切 measure 计算都压回 Layer 2 的 AGG，自己只负责把声明式请求编译成等价的关系查询。对 DataAgent 的启示直接而实用：意图层只需产出"维度+指标+过滤"的 JSON，join 选择与防重交给语义引擎；而"宽表不是关系、结果不可再聚合"两条声明，应成为 Agent 结果处理逻辑的硬约束。下一篇进入 Layer 4：当多个模型需要互操作，本体层如何用概念与映射把不同语义模型接到同一张知识图上。

---

**源码锚点**（仓库相对路径，快照版本 `0.3.0.dev0`）：

- `core-spec/wide_table_semantics.md`：第 2 节设计原则、第 3 节查询与结果绑定、第 4 节路径、第 5 节 lowering 五步、第 6 节 S1–S6 与 6.1、第 7 节退回 Layer 2、第 8 节错误表、第 9 节合规、附录 A 未来扩展、附录 B worked examples（B.6 store_productivity）
- `ost/src/ossie_ost/lowering.py`：`lower()`、`_Lowerer.lower()` 错误行序、`_metric()` 组件拆分、`_empty()` 空输入值、`_check_paths()`、`_sql()` 分支拼接、`_model_with_components()` 方言保留
- `ost/src/ossie_ost/json_binding.py`：`columns()` 名字冲突检测、`render()` 确定性排序
- `compliance/wide_table/README.md`：fixture 分工、decline 语义、executeLower/executeJson、skip 登记
- `compliance/wide_table/a01_shared_dimension.ost`：双分支拼接形状
- `compliance/wide_table/a08_model_metric_components.ost`：组件双产物与 162.50
- `compliance/wide_table/a29_cardinality_violated_by_group.ost`：基数违反下的确定语义
- `compliance/wide_table/e24_ambiguous_path_dimension.ost`：歧义路径必报错
- `compliance/wide_table/retail/retail_model.ossie.yaml`、`history/history_model.ossie.yaml`、`stores/stores_ambiguous_model.ossie.yaml`：三套 fixture 模型

**篇间导航**：

- 上一篇：[04 | Layer 2：Measure 类型与 AGG 无重复聚合](04-Layer2：Measure类型与AGG无重复聚合.md)
- 下一篇：[06 | Layer 4：本体概念映射与跨模型互操作](06-Layer4：本体概念映射与跨模型互操作.md)
