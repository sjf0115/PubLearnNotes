# Apache Ossie 源码拆解 04：Layer 2 Measure 类型与 AGG 无重复聚合

> 系列：Apache Ossie 源码拆解（8 篇）· 第 04 篇
> 版本锚点：`0.3.0.dev0`（draft 阶段规范，语义可能随版本调整）
> 本篇精读对象：`core-spec/relational_semantics.md`（1386 行）、`compliance/query/` 合规用例与 SCOTT 模型、`ost/src/ossie_ost/expander.py` 的 join 展开实现。

上一篇我们看到，Layer 1 用一份 YAML/JSON 文档把"数据在哪、字段是什么、指标怎么算"钉成了可交换的格式。但格式只解决"描述"，不解决"计算"：一个 BI 工具或 AI Agent 拿到模型之后，仍然要自己写 SQL 去查。而只要写 SQL，就绕不开关系查询里最古老也最隐蔽的两类错误——join 扇出（fan-out）与深坑陷阱（chasm trap）。Layer 2（Relational Query Interface，关系查询接口）就是为此而生：它不发明新的查询语言，而是在标准 SQL 之上加一个类型和一个函数，让"每个源行只被聚合一次"成为引擎保证的语义，而不是分析师每次都要小心翼翼维护的纪律。本篇按"问题→类型系统→求值语义→参考实现→边界"的顺序拆解这份目前仍处于 draft 状态的规范。

## 一、难点引入：一条自 join 如何让工资总额翻三倍

合规套件里 B8 用例把问题摆得非常直白。SCOTT 模型的 emp 表有 14 名员工，分属三个部门，人数分别是 3、5、6。现在问一个看似无害的问题："每个部门的工资总额是多少，部门里有多少同事？"——查询把 emp 按部门号自 join 一次，让每名员工和同部门的每位同事配对：

```sql
SELECT e.deptno,
       AGG(e.sum_sal) AS sum_sal,
       AGG(c.emp_count) AS colleagues
FROM scott_model.emp AS e
JOIN scott_model.emp AS c ON e.deptno = c.deptno
GROUP BY e.deptno
ORDER BY e.deptno;
```

join 之后每个部门产生 3×3、5×5、6×6 行。如果直接对 join 结果做朴素聚合，`SUM(e.sal)` 会得到 26250、54375、56400，`COUNT(*)` 会得到 9、25、36——每个数字都恰好是真实值的三倍、五倍、六倍。正确答案是 8750、10875、9400 与 3、5、6，用例的期望结果表写得清清楚楚。这就是 fan-out：join 把 measure 的源行复制了若干份，朴素聚合把每一份都算了一遍。

更阴险的是 chasm trap：两个"多"侧关系经由同一个"一"侧相连，彼此之间形成笛卡尔积。B8b 用例里，bonus（奖金）和 pet（宠物）都挂在 emp 上，JONES 有两条奖金记录和三只宠物，join 之后变成 6 行。朴素 `SUM(e.sal)` 算出 17850，而 JONES 的真实工资是 2975；朴素 `SUM(b.comm)` 算出 1500，真实奖金总额是 500。两个事实表互相"放大"对方，错误倍数甚至不是整数规律，靠人眼审查几乎不可能发现。传统语义层的做法是预先定义好 join 路径、禁止危险组合，或者干脆把每个指标固化成一张宽表；这些方案要么限制表达力，要么把复杂度转嫁给建模者。Layer 2 的选择是第三条路：承认任意 join 都合法，但把"聚合哪些行"的定义权从查询文本手里收回来，交给引擎按 measure 的源行身份重新计算。

## 二、三条设计原则与 measure 数据模型

规范开篇给出三条设计原则。P1 透明关系接口：measure 关系看起来就是普通 SQL 关系，消费方用标准 SQL 查询它，不需要学习一门新语言。P2 引擎拥有求值：measure 怎么算、聚合哪些行，由引擎决定，消费方只声明意图。P3 消费方只换一个替换：从裸聚合迁移到 measure，唯一要做的改动是把 `SUM(sal)` 这类原始聚合换成 `AGG(sum_sal)`，其余查询结构原样保留。这三条原则决定了后面所有细节的取舍方向——凡是会让 SQL"看起来不一样"或"用起来不一样"的设计，都被刻意回避了。

数据模型在第 3 节定义。一个 relation 是行的多重集（multiset，允许重复行），列分两种：field 携带标量类型 T，measure 携带类型 `T measure`。measure 列的值不是一个数，而是一个"未求值的聚合"加上它的源行身份（row identity）。至少含一个 measure 列的关系叫 measure relation；不含 measure 的关系必须与标准 SQL 完全一致——这是兼容性的底线，保证旧查询在新接口上行为不变。列名在 field 与 measure 之间共享唯一命名空间，不允许同名。

row identity 是整套语义的地基，规范给了四条规则：不同源行必须有不同身份；身份相同即同一源行，聚合的输入由身份函数决定；行可以没有身份（典型场景是 outer join 用 NULL 补齐的一侧，那些行不来自任何源行）；身份在关系定义时固定，不被后续查询改变。身份可以用 primary_key、合成 id 或物理行号表示。映射到 Layer 1 非常整齐：relation 对应 dataset，measure 对应数据集级 metric（其表达式成为 METRIC 的操作数），row identity 对应 primary_key；而模型级 metrics 不暴露为 measure 列——它们的作用域是整个模型，没有确定的源行集合，这正是上一篇 Metric Scoping 规则在查询侧的投影。SCOTT 模型是个好样本：bonus 表没有自然键，但行互不相同，于是它的 primary_key 干脆声明为全部四个字段 `[ename, job, sal, comm]`；emp 的 ename 被声明为 unique key，因为 bonus_to_emp 关系按姓名相连。这些看似琐碎的建模细节，后面会直接决定展开 SQL 的形状。

## 三、类型纪律：R1 与 R2

第 4 节用两条规则把 measure 类型钉死。R1：`T measure` 不是 T 的子类型。measure 列不能参与标量运算、不能进谓词、不能做 GROUP BY 键，但可以原样穿透 select list。R2：把 `T measure` 转成 T 的唯一操作是 AGG，且只能出现在聚合上下文。两条规则都要求在分析期拒绝违规查询，而不是运行时算出一个错误数字。

这个设计值得停下来想一想。多数语义层把指标实现为"一段 SQL 片段"，替换进查询后类型系统对它一无所知，`sum_sal + 1` 或 `GROUP BY sum_sal` 都能悄悄执行。Layer 2 把 measure 做成真正的一等类型：类型检查器在查询编译阶段就能指出"你试图把一个未求值的聚合当标量用"。错误被前移到最便宜的位置，这与上一篇 SDK 用 frozen 模型和 StrictBool 在加载期拒绝脏数据的哲学一脉相承——Ossie 整个项目都在把失败往上游推。

## 四、METRIC 定义与 AGG 求值

measure 列用 `METRIC(e)` 定义，e 是聚合表达式。第 5 节给操作数立了五条规矩：必须是合法的聚合表达式；不得嵌套 METRIC；不得包含非聚合函数；不得使所在查询变成聚合查询；只能作为非聚合 SELECT 的完整 select item 出现——也就是说没有"匿名 measure"，每个 measure 必须有名字。源行与身份取自定义处 FROM 子句的关系，这一点在派生场景尤其关键。

派生 measure 允许在 METRIC 内部引用别的 measure，例如 `METRIC(AGG(total_revenue) / COUNT(DISTINCT order_id))`：内部的 AGG 不在定义时求值，而是延迟到消费查询的聚合上下文里才算。由于内部 AGG 可以指向别的关系的 measure，派生 measure 天然支持跨关系组合，规范称之为 multi-table measure。这解决了一个经典难题："人均收入"的分子分母来自不同事实表，传统做法要么预 join 要么写相关子查询，这里一个定义就够。

求值端是 `AGG(m)`。它是一个聚合函数，参数必须是 `T measure` 类型的列引用——`AGG(a + b)` 非法，要写成 `AGG(a) + AGG(b)`，因为每个 measure 有自己的源行集合，先做标量运算再聚合在语义上无从定义。AGG 可以出现在任何标准聚合函数能出现的位置：SELECT、HAVING、ORDER BY、窗口。引擎 MAY 提供 `MEASURE()` 作为同义词，但那不是规范的一部分。定义用 METRIC、求值用 AGG，两个方向各一个关键字，语法面貌刻意贴近普通 SQL 函数调用。

## 五、算子语义：一张表管住所有子句

第 7 节逐个算子给出语义，核心条目如下：

| 算子 | measure 的行为 |
|------|----------------|
| 非聚合 SELECT | measure 穿透，类型与身份保留 |
| 聚合 SELECT | 裸 measure 拒绝，必须经 AGG |
| WHERE | 过滤的是输入行；AGG 只能经标量子查询进入 |
| GROUP BY | 只允许 over fields；GROUP BY ALL 跳过 measures |
| HAVING / ORDER BY | 可以包含 AGG |
| JOIN | 任意类型、任意字段条件；产生过滤、复制、NULL 补齐三种效应 |
| 子查询 / CTE / 视图 | 类型与身份沿查询结构传播 |
| 集合运算 / DISTINCT | 携带未求值 measure 时拒绝 |

JOIN 一行是整张表的重心：规范不禁止任何 join，扇出被承认是 join 的合法效应，只是不再污染聚合。DISTINCT 与集合运算的拒绝理由也清楚——未求值的 measure 没有可比较的值，"去重"无从定义。这套语义的覆盖方式很像类型系统论文里的做法：先给每个语法构造一个保类型规则，再证明组合起来仍然良定义。

## 六、求值语义：输入集、两条保证与闭包

第 8.1 节是规范的技术核心，它形式化了"聚合到底看哪些行"。先定义派生（derivation）：查询结果的每一行至多派生自一个源行；join 多匹配时，结果行与多个源行相关但身份跟随各自一侧；NULL 补齐行没有源行；自 join 两侧各跟各的身份。然后定义输入集（input set）：一个输出组内，至少有一行派生自某源行，该源行就进入这个 measure 的输入集，且每个源行只贡献一次。空输入取标准 SQL 的 empty-input 值——SUM/AVG 得 NULL，COUNT 得 0——组本身不消失。还有一条容易忽略的边界：输入集只影响聚合看到的行，不影响返回哪些组，组的集合由分组键决定。

在此之上是两条保证。G1（slice-and-dice）：measure 正确响应查询的 WHERE 与 GROUP BY，切片切块都按同一套输入集规则重算。G2（无重复）：结构上消除 fan-out 与 chasm trap，每个源行在每个组里至多贡献一次。B8 的 26250 对 8750，就是 G2 的直接体现。

A9 用例展示了 G1 的一个微妙推论：ROLLUP 的总计行不是"平均的平均"。按部门 ROLLUP 平均工资，总计行对全部 14 名员工重新求值，得 2073.21；若把三个部门均值再平均一次会得到 2219.44，那是错误答案。每个 grouping set 都独立重算输入集，这正是"引擎拥有求值"的含义——消费方拿到的永远是当前粒度下的正确聚合，而不是上层结果的二次加工。

8.4 节还有一条闭包推论：field 的取值域不随选择了哪些 measure 而变化。`SELECT d, AGG(m1)` 与 `SELECT d, AGG(m2)` 里 d 的域必须相同。这条保证让 SQL 重写优化器可以放心地增删 measure 投影而不改变分组结构，是参考策略能成立的前提。8.5 节则给消费方立了义务：只能经 AGG 求值，不得自己重建 measure 的计算；不得对 AGG 的结果做客户端再聚合——想知道全国收入，不能把各州收入加起来，必须重新发起查询。后半条对 AI Agent 尤其重要：把上一轮结果在 Python 里再 sum 一次，是数据问答系统里高频出现的错误模式，规范直接把它定义为违规。

## 七、参考策略与 ost 展开器的落地

第 9 节给出一个非规范的参考求值策略：为每个关系合成 row-identity key k；构造 joined CTE 承载原查询的 FROM/JOIN/WHERE，并投影分组键、各关系的 k 与聚合所需列；构造 spine CTE 对分组键 SELECT DISTINCT，每组一行；每个 measure 变成一个相关子查询——先丢弃 k 为 NULL 的行（outer join 补齐行），再 GROUP BY k 并用 ANY_VALUE(ei) 取聚合参数（ei 被 k 函数决定，所以 ANY_VALUE 良定义），最后施加聚合。分组键匹配用 IS NOT DISTINCT FROM，让 NULL 分组键也能正确归组。

ost 的 `expander.py` 逐字实现了这个策略，读源码能看到不少规范之外的工程细节。单列主键投影为 `e_k` 这样的别名，多列主键（bonus 的四列）则逐列投影、内层按四列 GROUP BY 去重——B8b 的展开 SQL 里可以清楚看到 `j.b_ename, j.b_job, j.b_sal, j.b_comm` 四个键。名字冲突用 find_new_name 加后缀解决；HAVING 在展开后变成 spine 上的 WHERE；集合运算分支会被括号包住，避免生成的 WITH 泄漏到兄弟分支。展开按"内层 SELECT 优先"的顺序遍历 AST，保证子查询与 CTE 的 measure 先被解析，外层才知道输入携带什么。

实现也有明确的边界，错误信息毫不含糊：join 场景必须出现 AGG 调用，否则报"does not support measures through a join yet"；join 里的朴素聚合除非能证明是 measure 聚合的改写否则拒绝；GROUP BY ALL、ROLLUP、CUBE、GROUPING SETS 在 join 中尚不支持；参与 join 的数据集必须有 primary_key。这些"yet"提醒我们 ost 是参考实现而非完备引擎。另一个细节是 `expand()` 的 generated 标志：人写的 Layer 2 查询里 METRIC 是保留构造，出现即拒绝（展开器尚不支持定义侧）；而 lowering 生成的 SQL 里 METRIC 不保留，因为厂商方言的模型级指标表达式原样到达，消费方不保留这个名字。规范与实现的这份默契，恰好印证了"METRIC 只在 Layer 2 查询文本里 reserved"的作用域设计。

B1 用例还示范了策略的自由度：多对一 join 不复制任何 emp 行，朴素聚合与参考策略结果相同，用例注释直接给出了去掉 joined/spine/相关子查询的优化版查询。第 9 节允许任何结果等价的策略——参考策略是正确性的锚，不是性能的枷锁。

## 八、多表一致性：标准化什么，不标准化什么

第 10 节处理多事实表场景，立场非常克制。它支持直接 join 多个事实关系，但一致性契约只标准化一件事："同一查询里每个 measure 聚合哪些行"。它不标准化"工具应该生成什么查询"——join 类型、filter 放 ON 还是 WHERE，是工具的分析选择，不同选择给出不同但都合法的答案。B14 到 B17 一组用例把这个哲学演给你看：同一个"工资总额除以部门数"的比率查询，INNER join 得 3 个部门、9675.00；LEFT join 保留没有员工的 OPERATIONS 部门，分母变成 4；把过滤条件挪进 LEFT join 的 ON 子句，四个部门都保留但只匹配职员。朴素 `COUNT(d.deptno)` 在 INNER 下是 14、LEFT 下是 15，而 `AGG(d.dept_count)` 始终按 dept 的源行去重计数。引擎不会因为你的选择而增删改写 join——FROM 与 join 是权威，measure 语义只负责在既定行集合上算对。

为了让跨关系 measure 有确定的源行集合，规范提出 home relation 模式：依赖某个 join 的 measure，定义在包含该 join 的关系上。反过来，不锚定任何关系、域随查询漂移的 free-floating measure 被明确划出 Layer 2，归 Layer 3 宽表语义处理——这是两层之间一条清晰的分界线，下一篇会看到 Layer 3 如何用 lowering 接手这类指标。

## 九、发现机制与关系声明

第 11 节回答"工具怎么知道一个关系有 measure"。答案走标准元数据通道：DESCRIBE、information_schema、零行投影都能发现 measure 列，类型名以 MEASURE 标记。规范形容这个标记要"loud"——足够醒目，但跨 JDBC/ODBC 驱动的鲁棒性仍是开放问题。模型边界分三级：手工 baseline 必须保留，schema 分组是 RECOMMENDED，显式标记是 OPTIONAL。SCOTT 模型把全部关系放进以模型命名的 schema，用例以 `scott_model.emp` 两段名引用，正是 schema 分组这一级的实践。

relationship 在 Layer 2 里是命名的、有向的、informational 的声明，作为 RELATIONSHIP 类型的 table constraint 挂在 source 侧——挂源侧是为了防止共享维表被多个事实表声明时产生 fan-in 歧义。同一对关系可以有多条 relationship（flights 到 cities 可以有出发、到达两条），这与上一篇 Layer 1 的字段对应规则衔接。但 MANY_TO_MANY 基数与任意 ON 条件属于超出 Ossie 元数据的扩展，不保证 round-trip；relationship 也不是外键，它不施加引用完整性。SCOTT 模型里 emp 到 salgrade 的 BETWEEN 范围 join 就是表达不了的例子，用例注释明说：Ossie relationship 写不下，查询里直接写 join。

## 十、合规清单、命名取舍与开放问题

第 12 节把合规浓缩为六条：C1 类型纪律、C2 算子语义、C3 G1、C4 G2、C5 闭包、C6 measure 发现。并且明确：语法是 illustrative and provisional 的，合规定义在语义不在固定拼写——另一个实现完全可以用不同的语法表面，只要六条语义成立。合规套件的 README 把这条哲学落到测试纪律上：查询与期望结果是规范的，展开 SQL 不是；展开与规范冲突时规范正确、用例必须修；新增用例的展开与结果必须用 --update 生成、不得手写，且结果要独立于被测展开器核验。

附录 D 记录了与源头论文（Hyde 与 Fremlin 的《Measures in SQL》，arXiv:2406.00251）的几处刻意分歧，是很好的设计教材。其一，函数名用 AGG 而非论文的 AGGREGATE，因为 Databricks 与 DuckDB 里 AGGREGATE 已经是数组高阶函数，撞名会破坏 P1 透明性；METRIC 则核查过六大引擎均非函数或保留字。其二，定义语法选 `METRIC(expr) AS name` 而非 `expr AS MEASURE name`，后者与别名歧义纠缠。其三，拒绝论文的裸 measure 默认求值——隐式聚合破坏 SQL 用户的预期，且转换过程必须显式可见。其四，8.1 节形式化了论文留白的三个角落：中间查询的 filter/join、跨关系分组键、outer join。规范不是论文的誊抄，而是一次工程化重写。

局限也要如实记录。13.1 节列着三个 blocking 级开放问题：row identity 的声明语法、顶层未求值 measure 的处理、JDBC/ODBC 如何暴露 measure 类型。13.2 节划出的 out of scope 包括求值控制（论文的 AT 操作符未采纳）、参数化、ASOF/range 关系、advisory hints、错误模型、能力协商、共享合规套件与行列安全。加上 draft 状态本身，结论很明确：Layer 2 的语义内核已经相当完整且被 46 个脚本、68 条合规用例钉住，但它今天更适合被理解为一个严肃的设计提案与参考实现，而非可以押注的生产接口。

## 小结

Layer 2 用最小的语法增量——一个类型构造 METRIC、一个聚合函数 AGG——换来了关系查询里最难的保证：任意 join 之下每个源行只被聚合一次。它的聪明之处在于分工：类型纪律在分析期挡住误用，输入集语义在求值期消除重复，参考策略给出可验证的落地形状，而一致性契约刻意不碰"工具该生成什么查询"这个无底洞。对 DataAgent 而言，这意味着 NL2SQL 系统可以把"算对指标"的责任下推给语义引擎，自己专注于"问对问题"；8.5 节禁止客户端再聚合的义务，则应直接写进 Agent 的工具使用守则。下一篇进入 Layer 3：当指标不再锚定单一关系，宽表语义如何用 lowering 把声明式组件编译成等价的关系查询。

---

**源码锚点**（仓库相对路径，快照版本 `0.3.0.dev0`）：

- `core-spec/relational_semantics.md`：第 2 节设计原则、第 3 节数据模型与 row identity、第 4 节 R1/R2、第 5–6 节 METRIC/AGG、第 7 节算子语义、第 8 节求值与 G1/G2/闭包、第 9 节参考策略、第 10 节多表与 home relation、第 11 节发现、第 12 节 C1–C6、第 13 节开放问题、附录 D 与论文关系
- `compliance/query/README.md`：用例结构、规范性划分、结果比对规则
- `compliance/query/scott/scott_model.ossie.yaml`：5 数据集、bonus 全字段主键、4 关系
- `compliance/query/b08_many_to_many_chasm_trap.ost`：B8/B8a/B8b 扇出与深坑陷阱
- `compliance/query/b01_many_to_one_no_fan_out.ost`：多对一优化自由度
- `compliance/query/b14_ratio_across_relations.ost`：跨关系比率与 join 类型选择
- `compliance/query/a09_rollup_not_average_of_averages.ost`：ROLLUP 重算语义
- `ost/src/ossie_ost/expander.py`：`expand()`、`_expand_select()`、`_expand_join()` 参考策略实现

**篇间导航**：

- 上一篇：[03 | Python SDK：文档契约与 Round-Trip](03-PythonSDK：文档契约与RoundTrip.md)
- 下一篇：[05 | Layer 3：宽表查询 Lowering 与自动 Join](05-Layer3：宽表查询Lowering与自动Join.md)
