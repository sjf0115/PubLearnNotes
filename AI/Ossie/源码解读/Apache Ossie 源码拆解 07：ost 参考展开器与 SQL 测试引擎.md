# Apache Ossie 源码拆解 07：ost 参考展开器与 SQL 测试引擎

> 系列：Apache Ossie 源码拆解（8 篇）· 第 07 篇
> 源码版本锚点：Apache Ossie `0.3.0.dev0`（源码快照）。本文是系列第七篇，上一篇见 [06-Layer4：本体概念映射与跨模型互操作](06-Layer4：本体概念映射与跨模型互操作.md)。

## 一、规范写了语义，谁来证明实现算对了

前面几篇把 Ossie 的四层规范与 Python SDK 拆了个遍，但有一个问题始终悬着：规范是文字加 JSON Schema，它规定了 AGG 不许重复计数、规定了窗口排序里 NULL 视为最大、规定了宽表查询该怎么 lowering——可一个具体实现到底算没算对，靠什么证明？靠人肉读代码显然不行，靠零散的单元测试也不够：语义规范的条目太多，而且很多行为是"同一份模型加同一条查询，输出必须逐字符稳定"这种端到端性质。

Ossie 仓库给出的答案是 `ost/` 目录：一个完整的 SQL 测试引擎，外加它自己定义的测试脚本格式 `.ost`。这个思路有清晰的谱系，`ost/docs/ost.md` 末尾的 SEE ALSO 一节直接点了名：SQLite 的 sqllogictest（`.slt`）、Apache Calcite 的 Quidem（`.iq`）、Morel 的 `.smli`，都是"命令加期望输出"的幂等测试格式，Ossie 的提案对应 issue #501。但 ost 不是简单照搬：它把 Layer 2 展开器、Layer 3 lowering、JSON 结果绑定全部做成了内建函数，让规范里每一条可执行语义都能写成一条 `.ost` 命令。仓库的 compliance 合规测试（46 个脚本、68 个用例）就全部跑在它上面。

更关键的一句自我定位写在文档 DESCRIPTION 里："This document is also the specification of the format"——这份 man page 风格的文档同时就是格式规范，另一种语言的 ost 实现必须接受相同的脚本、产生相同的输出。所以读 ost 要分两层读：格式契约层（docs）与 Python 参考实现层（src），本文也按这个顺序展开。

## 二、.ost：幂等的再生脚本

一个 `.ost` 脚本是命令序列，每条命令后面跟着它期望产生的输出。ost 运行每条命令，把实际输出与期望输出比对，然后写出一份再生脚本（regenerated script）：命令和注释原样保留，输出替换成实际产生的内容。幂等性是核心契约：如果全部匹配，再生脚本与原脚本逐字节相同；如果有不匹配，把再生脚本覆盖回原脚本后再跑就会通过——除非某条命令出了 fatal error。文档特意提醒：覆盖之后你仍然必须人工检查新输出是否正确，工具只保证"稳定"，不保证"对"。

匹配哲学是刻意宽松的：行序、列宽、padding 都可以不同，匹配成功时再生脚本保留期望输出的原样写法。为什么宽松？因为无 ORDER BY 的查询行序本来就不确定，列宽随数据变化。但宽松有底线，文档把权衡写得很直白：拿不准就报不匹配——一次假不匹配的代价只是一行再生输出，一次假匹配却会藏住一个 bug。这句话是整个引擎的性格。

写测试的工作流因此非常轻：先写只有命令、没有期望输出的脚本，跑 `ost --update`，人工检查生成的输出，确认后覆盖。README 里的 emp.ost 例子完整演示了这个循环：第一次跑失败并打出 diff，diff 里的加行就是实际输出，检查无误后 `cp` 或 `--update`，再跑就安静通过。命令行接受文件、目录（递归找 `*.ost`，跳过输出目录）或 `-`（stdin 进、再生脚本从 stdout 出）；退出码三态：0 全过、1 有失败、2 用法错误或脚本 malformed 根本没跑。malformed 的报告精确到 `path:line:column: message`。

## 三、词法解析：先守住不可见字符

`ost/src/ossie_ost/parser.py`（503 行）是个纯词法解析器，不解析 SQL 本身。它先做一件不起眼但要命的事：空白纪律检查。脚本必须是 UTF-8 加 LF 换行，禁止 BOM、tab、回车、行尾空格——这些都是编辑器容易悄悄丢失或添加的不可见字符，一旦混入，"逐字节相同"的幂等契约就碎了。check_whitespace 逐个报出行列并且拒绝运行；非法 UTF-8 字节同样处理。连断行都刻意收窄：split_lines 只认 `\n`，不像 Python 的 str.splitlines 那样把 form feed、U+2028 也当换行——因为期望输出里可能合法地含有这些字符的转义形态。

脚本被切成 chunk 序列：Verbatim（空行与 `#` 注释）和 Command（命令文本、期望输出、解析出的输出块），拼接起来能逐字节还原原文，这是再生脚本保真的基础。命令的终止规则是词法的核心：一个 `;`，其后本行只许空格，且位于所有构造之外。Scanner 要跳过的构造有九类：任意嵌套的括号、`'...'`（`''` 转义）、`"..."`（`""` 转义）、DuckDB 的 E'...' 反斜杠转义串、`$$...$$` 与 `$tag$...$tag$` 美元引用、不嵌套的块注释、`--` 行注释、以及 `{|...|}` raw string。所以行中的分号、`select 1; -- one` 这种带注释的分号都不终止命令；没有匹配的 `)` 或脚本末尾仍开放的构造直接判 malformed，并报出开放构造的位置。

最精细的一条规则是 name character 边界：E/e 与 `$` 只有在不跟在名字字符（ASCII 字母数字、下划线、`$`、任意非 ASCII 字符）之后时才算构造开头。于是 `foo$bar$` 和 `x€$y$` 是普通名字而非美元引用，`escape'\'` 里的 `'\'` 是普通字符串而非转义串。这种规则不写进规范、不在实现里对齐，两个 ost 实现就会对同一份脚本切出不同的命令。命令切出来之后，split_call 判断它是不是函数调用（函数名开头、可选空白、`(`，大小写敏感，闭括号后只许终止分号），parse_args 按函数声明的参数类型切分：int、float、布尔、字符串（只有 `""` 转义，`"a\nb"` 是四个字符）、raw string，以及必须是最后一个参数的 query——因为查询文本里可能有逗号，只能一路跑到闭括号。ANY 类型按形状推断：引号或 raw 是字符串，裸名字是布尔，整数且后面不跟 `.eE` 是 int，否则 float。

## 四、类型族与单元格格式化

输出格式化的设计出发点是一个跨数据库事实：同一个表达式在不同数据库里返回的具体类型不同。DuckDB 对 INTEGER 列做 SUM 得到 HUGEINT，Postgres 得到 bigint。如果按具体类型格式化，同一份脚本换个数据库就全红。所以 `ost/src/ossie_ost/runner.py`（981 行）定义了类型族（family）：boolean、integer（TINYINT 到 HUGEINT 含 U 系）、decimal、real、double、string、date、time、timestamp、timestamptz、interval——DuckDB 与 Postgres 共享的 common core。格式化只依赖族，不依赖具体类型；core 之外的类型（list、struct、BLOB、UUID）直接报 unsupported type，文档明说：common core 之外的特性测试不属于 `.ost`。

format_cell 按族分派，每一族的规则都写进了 docs：NULL 是空单元格；decimal 按 scale 定小数位（800.00、-0.50，scale 为 0 则无小数点）；double 用 Python repr 的最短往返十进制，于是 0.1+0.2 老老实实写成 0.30000000000000004，还有 1e+16、-0.0、inf、nan；real 是 32 位浮点，format_real 从 1 位到 9 位逐个试 `%g`，用 struct 按 'f' 打包再解包验证往返，取最短者，所以 0.1::REAL 就写 0.1。doubleDigits 属性打开后 double 改走 round_double：decimal.Context 精度取 310 加位数（足够容纳最大 double），ROUND_HALF_UP 实现 SQL ROUND 的半远离零舍入，还有个贴心细节——小负数舍入成 -0.00 时改写 0.00。时间族：date 是 ISO 格式；time 的秒分数非零才写且去尾零；timestamptz 一律转 UTC 加 +00 后缀；interval 格式化成 ISO 8601 duration（P3DT4H5M6.5S），25 hours 归一成 P1DT1H，负号前置，零是 PT0S，一天按 24 小时折算。

字符串的规则围绕"肉眼可辨"设计：原样书写，除非为空、首尾有空格、首字符是引号、含竖线、含控制字符或非空格空白——此时加引号走 JSON 转义。quote 函数用 json.dumps（ensure_ascii=False，非 ASCII 原样）之后再补一层：DEL、C1 控制区（\x7f-\x9f）、U+2028、U+2029 这些 json 不转义但编辑器可能当换行或看不见的字符，统统写成 \uXXXX。多行字符串还有 raw string 形态：`{|` 到 `|}` 之间内容原样无转义；第二行以空格开头时加 `_` 前缀 tag，表示开栅栏后的换行不算内容；内容本身含闭栅栏就按空串、a 到 z、aa 起的序列取第一个不冲突的 tag。只有函数返回的字符串值、含换行、换行前无空格、全可打印 ASCII 时才写 raw；期望输出里 raw 与同内容的引号字符串等价。表格本身则是边框加表头加边框加行加边框，列宽取最宽单元格或表头再加两侧各一空格，数值族右对齐其余左对齐，表头按数据库返回原样左对齐、需要时按字符串规则加引号。

## 五、匹配、重排与 fatal

匹配细则是"宽松但有底线"的逐条落实：表头忽略大小写相同、行集合相同；单元格去掉 padding 和引号转义后精确比较——`x y` 不匹配 `x  y`，800.00 不匹配 800.0，因为前者是内容差异后者是精度差异；边框宽度可以不同；值输出要求类型与值都相同，冒号周围空格忽略；不同种类（表、值、错误）互不等价；无法解析的期望输出与任何实际输出都不等价。多块输出（如 executeExpand 的值加表）必须逐块对应。

行序处理最能体现工程心思。默认按多重集比较，_row_key 用 `(c is not None, c or "")` 做排序键，刻意区分 NULL 与空串——这俩在表格里都长得像空白，但语义不同。是否有序由 ORDER_BY 正则对查询文本做大小写不敏感的搜索决定：这是文本搜索不是解析，窗口里、子查询里、甚至注释和字符串里的 order by 也算。规则粗，但给了逃生门：queryOrdered 与 queryUnordered 显式指定。不匹配时还有一步重排：用 Counter 把匹配上期望行的实际行按期望顺序前置，其余按数据库返回序——于是 diff 只显示真正变化的行，而不是整表洗牌。matchStrict 打开后逐字符比较且不重排，因为行序本身也是比较内容。

fatal 是另一条硬边界。两类错误算 fatal：数据库错误与超时。前者不可移植——DuckDB 说 "Catalog Error: Table with name nonexistent does not exist!"，Postgres 说 "ERROR: relation ..."，期望输出里写死任何一家都违背格式初衷；后者依赖机器负载。fatal 的完整消息（含 DuckDB 的 LINE 1 和 caret）会写进再生脚本供作者查看，但永不参与匹配——即使期望输出写了一模一样的错误也算失败。与之相对，ost 自身的错误（如参数类型不对）跨数据库一致，可以正常期望。确定性则是作者的责任，文档明说 ost 不检查，因为很多看似不确定的查询实际是确定的：排序键要唯一（order by deptno, empno）或干脆去掉 ORDER BY，不用 now()/random()，不依赖会话时区。

## 六、Session：一个 DuckDB 沙箱

参考实现的执行环境是 runner.py 里的 Session，惰性初始化，等价于每个脚本以 connect("empty") 开场。connect(name) 关旧库、开新内存库、装 fixture：empty、scott、retail、stores、history 五套，后四套的 SQL 与 compliance、wide_table 目录下的同名文件逐字节相同——test_runner 里专门有 test_fixture_matches_compliance 守住这份一致性，防止测试数据与合规数据悄悄漂移。connect 同时忘掉已定义的模型和视图。

两个会话设置直接服务于规范语义。其一是 default_null_order='nulls_last_on_asc_first_on_desc'：expression_language 规范要求窗口 ORDER BY 把 NULL 视为最大（ASC 排末、DESC 排首），而 DuckDB 默认双向 NULLS LAST，必须改；这个设置还影响聚合内 ORDER BY 与 list_sort DESC。其二是 TimeZone='UTC'，消除时区带来的不确定性。

文件沙箱是安全设计的重头。connect 时设 allowed_directories 为 -d 目录、enable_external_access=false——DuckDB 这个开关一旦关闭，脚本无法重开或改目录，read_csv/COPY 等全部被锁在根目录内；attach 数据库、装扩展也被禁止。runner 自己的 read_file 同样拒绝 `..`、拒绝 resolve 后落在根目录外的路径（即使经符号链接），相对路径先试当前目录再试脚本目录。超时实现有个 DuckDB 特有的坑：interrupt 若在两条语句之间到达会被忽略，所以 query 用 threading.Timer 加循环持续 interrupt 直到查询结束，锁保证结束后不再发 interrupt；超时发生时吞掉随之而来的 duckdb.Error 改抛 Timeout。测试里连"事务中失败查询后 rollback 恢复"（test_rollback_recovers_after_failed_query_in_transaction）和"语句间超时"（test_timeout_between_statements）都有覆盖。

## 七、内建函数：把四层串成可测试链路

BUILTINS 共 16 个函数，是 ost 区别于普通 SQL 测试器的地方——它把整个 Ossie 栈做成了测试面。模型装载：modelFile(name,path) 按后缀选 JSON 或 YAML 解析，受文件沙箱约束；modelInline(name,yaml) 内嵌模型，要求模型 name 等于参数 name，数据集可用 schema 限定名（scott_model.emp）乃至当前 catalog 限定（memory.scott_model.emp），但三段限定的列引用不支持。createView(name,sql) 定义视图。

展开面：expand(sql) 返回展开后的 SQL 字符串；executeExpand(sql) 双输出——展开字符串加执行结果，展开失败则只输出错误。普通 SQL 命令只在查询引用了模型或视图时才先展开，其余原样执行；而 expand/executeExpand 对任何查询都展开，纯表查询里调 METRIC() 也会报错。METRIC 的保留规则与规范对齐：只在 OSSIE_SQL_2026 方言保留，且只有调用形态保留——字段、指标、列、视图都可以叫 metric，限定调用 main.metric(x) 是数据库函数。AGG(m)/MEASURE(m) 替换成指标的 sql 或 ANSI_SQL 方言表达式；metrics 条目里已是 measure 的表达式不得再调 METRIC，求值该指标的查询报错、不求值的不报。未求值 measure 的透传规则也逐条实现：子查询或 CTE 投影里的 measure 透传 backing 列由外层求值；SELECT DISTINCT 透传 measure 报错；集合运算输入带未求值 measure 报错；join 中求值 measure 走规范第 9 节的参考策略（joined CTE、spine 每组一行、AGG 变相关子查询按 primary_key 去重再聚合）——这正是 [04 篇](04-Layer2：Measure类型与AGG无重复聚合.md)拆过的无重复聚合。视图里调 METRIC() 无论嵌套多深都拒绝。

lowering 面：lower(model,query) 把 Layer 3 JSON 查询 lowering 成 Layer 2 SELECT，多 home 时每分支 CTE 名 b_ 加 home 数据集名，模型级指标组件注册为 home 的新 measure（c1 等防撞名），头部注释写明 `-- orders.c1 is SUM(amount)`；厂商方言 measure 保留方言（对规范 opaque），filter 里调 METRIC 拒 E_INVALID_QUERY——filter 是调用方写的 Layer 1 表达式。executeLower 三连：lowering 加展开加执行，双输出。executeJson 输出 JSON 结果绑定字符串，每列每行一行、行排序，sql_name 绑定总是写出，重名报 E_NAME_COLLISION 且仅在 lowering 无错误后才检查。这些行为与 [05 篇](05-Layer3：宽表查询Lowering与自动Join.md)拆过的 lowering.py（941 行）、json_binding.py（115 行）一一对应，错误消息按规范第 8 节以错误码开头、按行序排列。

还有几个小而妙的函数。skip(reason) 跳过下一条命令、期望输出原样保留——可以先把尚未能运行的测试连同应有输出存进仓库，reason 通常带 issue URL；test_runner 里 test_compliance_skips_name_an_issue 专门检查合规脚本的 skip 都指名了 issue。set(name,value) 调 matchStrict 与 doubleDigits 两个属性。ost(script) 把一段文本当独立脚本运行（自己的库与属性、相同文件访问），返回再生脚本字符串，子脚本 fatal 使父脚本失败。这里有个自指难题：宽松匹配保留期望原样，所以 ost 无法直接测自己的生成输出；但 ost() 的返回值是字符串，字符串比较是精确的——文档举例 `x  y` 不匹配 `x y`，因为两者的再生脚本不同。用精确匹配的值输出包住宽松匹配的脚本运行，ost 就这样测了自己。README 还演示了自定义函数：Function 声明参数 kinds 加 callable(Session,args)，访问数据库的函数应让 duckdb.Error 原样传播，因为数据库错误不可移植、脚本不得期望。

## 八、CLI：再生工作流与安全细节

`ost/src/ossie_ost/cli.py`（285 行）把 runner 包成命令行，几处细节值得单独看。防自覆盖：run_file 先做 _same_file 检查，用 samefile 比较文件身份而非路径，符号链接、硬链接、大小写不敏感文件系统都能识破——再生脚本若与脚本是同一文件，不运行直接失败。防符号链接种植：-d 目录之外的脚本，再生脚本写进 tempfile.mkdtemp 新建的临时目录（只有本用户可写），别的用户无法预先在里面植符号链接诱使 ost 覆盖任意文件，两次运行也不会互覆；目录不删除，diff 命令指名其中文件。非法 UTF-8 在 _decode_script 里换算出行列转成 ScriptError，与词法问题同一报告形态。

失败输出是为人工检查设计的：先打一行 "ost: there were failures"，然后逐脚本打 fatal 完整消息（路径加行号），再打一条可直接复制执行的 `diff -u` 命令（shlex.quote 处理路径）及其 unified diff 输出；--update 时覆盖原脚本并打 "ost: updated"。目录模式 rglob 找 `*.ost` 时跳过输出目录与临时目录，防止把再生脚本当输入再跑一遍。verbose 模式逐脚本报 passed/failed/malformed 加汇总；输入含 `-` 时这些行改走 stderr，因为 stdout 是再生脚本本身。Python API 同样克制：run(text,path,...) 返回 Result（input、output、fatal_errors、passed），passed 定义为 output==input 且无 fatal，不写任何文件——写文件是 CLI 的职责。

## 九、取舍与局限

ost 的定位要看清：它是参考实现加合规测试引擎，不是生产查询服务。执行引擎只有 DuckDB 一家，但格式规范按 DuckDB 与 Postgres 的 common core 设计，类型族、fatal 规则、确定性责任都是为将来多引擎实现预留的契约——文档那句"另一语言实现须接受相同脚本产生相同输出"就是边界声明。common core 之外一律拒绝，意味着嵌套类型、二进制、UUID 的语义不在 `.ost` 可测范围内。展开器的不支持清单也如实写在 docs 里：METRIC() 构造、表达式非裸列名的字段、join 中的子查询 measure、朴素聚合、GROUP BY ALL/ROLLUP/CUBE/GROUPING SETS、join 透传 measure 不求值——这些是参考实现当前的能力边界，不是规范允许的语义。确定性靠作者自律而非工具检查，ORDER BY 的文本搜索判定也偏粗，换来的是实现简单与逃生门明确。整个 ost 包源码约 4200 行、测试约 3358 行，测试代码量达到实现的八成，这个比例本身就是"规范要靠可执行证据背书"的注脚。

## 十、小结与导航

ost 把"语义规范如何被证明"这个问题落成了一套幂等测试格式：词法层守住不可见字符与构造边界，格式化层用类型族抹平数据库差异，匹配层用宽松加底线守住假匹配风险，Session 层用沙箱与超时守住可重复性，内建函数层把四层规范全部变成可执行断言。它既是工具，也是规范的一部分。下一篇收束全系列：校验器、合规测试套件与生态边界。

- 上一篇：[06-Layer4：本体概念映射与跨模型互操作](06-Layer4：本体概念映射与跨模型互操作.md)
- 下一篇：[08-校验合规与生态边界](08-校验合规与生态边界.md)

**源码锚点清单**（仓库相对路径）：

- `ost/docs/ost.md`：格式规范全文（863 行），本文第二至七节的契约出处
- `ost/src/ossie_ost/parser.py`：词法解析、空白纪律、split_call/parse_args
- `ost/src/ossie_ost/runner.py`：类型族、格式化、匹配重排、Session、BUILTINS
- `ost/src/ossie_ost/cli.py`：命令行、再生工作流、防自覆盖与临时目录
- `ost/src/ossie_ost/expander.py`、`lowering.py`、`json_binding.py`：展开与 lowering（详见 04、05 篇）
- `ost/tests/test_parser.py`、`test_runner.py`：24 与 36 个测试，含 fixture 一致性、skip 命名 issue、语句间超时、事务回滚恢复
- `ost/README.md`：emp.ost 工作流示例与自定义函数
- `compliance/query/`：46 个 `.ost` 脚本、68 个用例
