# Auto Ontology 源码解析 04｜语义编译·跨表 Pass：语义外键的"四重确认"与桥表归属

> 系列第 4 篇。每表 Pass 之后，每张表都有了术语和列属性，但它们还是一堆"孤岛"——表与表之间该怎么连、哪个 FK 指向哪个术语、桥表的指标该挂在谁名下，都还没答案。跨表 Pass 就是把这些孤岛连成一张语义图的工序，由 `semantic/compile.py` 的 `run_semantic_compilation` 编排。这一篇的重头戏是 `semantic_fk.py`：**它如何用"嵌入检索 + LLM 挑选 + 值确认 + join 验证"四重手段，把一条推断出来的外键从"看起来像"提升到"数据证明成立"**。

---

## 一、编排全景：一条直线，和一段"可放弃的长尾"

`run_semantic_compilation(database_name)` 的主体是一条清晰的直线（`compile.py` 49–158 行）：

```
compile_semantic_layer   # 每表 Pass（第 03 篇）
  → resolve_term_families      # 术语家族
  → resolve_semantic_fks       # 语义外键
  → attach_unmatched_fk_columns # 未匹配 FK 列归位
  → suggest_sql_attributes      # 从 query history 提 SQL 属性
  → build_bridge_tables_sql_attributes  # 桥表 SQL 属性（用 RERANK）
  → describe_column_attributes  # 最后补列属性描述
```

两个工程细节值得先讲：

### 1. 并发上限放在"编译期"而非"调用点"

```python
SEMANTIC_LLM_MAX_INFLIGHT = int(os.environ.get("SEMANTIC_LLM_MAX_INFLIGHT", "6"))

def run_semantic_compilation(...):
    with limit_inflight(SEMANTIC_LLM_MAX_INFLIGHT):
        return _run_semantic_compilation(...)
```

注释解释了为什么这个限流器要包在整个编译外层：语义编译**表级并行、表内又再次 fan-out**，所以它的请求速率是"乘积"而非"求和"，很容易超过 endpoint 能承受的量——此前就出现过 HTTP 503 ResourceExhausted。把限流放在编译期外层，而不是放在共享的 invoke 调用点，是为了**不误伤那些已经自己限流的调用方**。

### 2. 长尾阶段可以被"取消"直接跳过

每表 Pass 写完术语后，剩下的家族/FK/SQL 属性/桥表/描述阶段是"长尾"——注释说 FK 解析单独就能在一个库上跑超过 300 秒。而这些**都不是"刚写入的术语可用"的必要条件**。所以一旦 `is_cancelled()`，直接跳到汇总，不再花几分钟做没人等的工作。

最后一行日志也值得一提：它把**所有阶段的结果汇总成一行**。注释说明，在此之前编译成功时最后一条日志是"桥表计数"——那是阶段结果而非"裁决"，导致"跑完的运行"和"在桥表阶段之后死掉的运行"无法区分。由于每个阶段都会向上抛异常，**能打印到这行就意味着每个阶段都完成了**。这是"用一条 verdict 日志消除歧义"的可观测性设计。

> 【配图位 1】跨表 Pass 编排：每表 Pass 产出孤岛术语 → 家族 → 语义外键 → 未匹配 FK → SQL 属性 → 桥表 → 属性描述，标注可取消的长尾边界。

---

## 二、术语家族：识别"同一 schema 的多份拷贝"

`term_families.py` 解决一个很实际的场景：**从旧系统迁移到新系统的 warehouse，常常两份都留着**——`OLD_ROOMS` 挨着 `NEW_ROOMS`，`OLD_BUILDING` 挨着 `NEW_BUILDING`。每个前缀是一个**家族（family）**，去掉前缀后同名的两张表是**双胞胎（twins）**。识别家族的目的是让后续阶段"能区分这些拷贝"，尤其是**语义外键绝不能连到另一个家族对同一张表的拷贝上**。

算法按 schema、按前缀对 `P`/`Q` 分四步（docstring 13–31 行）：

1. **镜像边（Mirrored edges）**：一条数据边（声明 FK 或客户 SQL join）`P_A.x — P_B.y`，其对应边 `Q_A.x — Q_B.y` 也存在；列名比较时先去掉各自表的前缀。
2. **双胞胎（Twins）**：base name 相同、且"去前缀后的列集合"的 Jaccard 相似度达到阈值——普通阈值 `_MIN_TWIN_JACCARD = 0.8`，若该表是镜像边的端点则放宽到 `_MIN_EDGE_TWIN_JACCARD = 0.5`。**历史表（`*_HIST`）永远不做双胞胎**。
3. **确认（Confirmation）**：双胞胎 + 双胞胎之间的镜像边，证据总数要达到 `_MIN_PAIR_EVIDENCE = 3`。**一个巧合的 base name 不足以构成家族**。
4. **扩张（Expansion）**：确认后的家族会纳入"同前缀、且被数据边连到某个成员"的表——**传递地、但只穿过同前缀的表**，这样一个共享的 `DIM_DATE` 不能把家族带到整个 schema 去。历史表通过这一步加入。

设计上还有个巧思：**家族对（pairs）不被存储**，双胞胎是作为"兄弟家族里 base_name 相同的成员"被还原的。这避免了存储冗余，也让"一个前缀出现在多个确认对里（`V1_`/`V2_`/`V3_`）"能自然合并成一个持有全部双胞胎的家族。

---

## 三、语义外键：从"看起来像"到"数据证明成立"

这是整个跨表 Pass 的核心，也是全系列最能体现"用确定性约束 LLM"的一段。`semantic_fk.py` 的 `resolve_semantic_fks` 处理的是：**那些既没有 SEMANTIC_FK 边、也没有 HAS_ATTRIBUTE 边的 Column**——也就是每表 Pass 刻意跳过的 FK 列（第 03 篇讲过，`process_table` 把疑似 FK 列排除在术语属性之外，就是等着这里去连）。

对每个这样的列，走三条路径之一：

### 路径 a：声明 FK 快路径

如果图里已存在 FOREIGN_KEY 边，直接查目标 Column 上挂的 ColumnAttribute，创建 SEMANTIC_FK。两种边界：**指向"列自身"的声明 FK 被拒绝**；**指向同表另一列的是自引用**（`posts.parent_id → posts.id`）**被保留**。

### 路径 b：推断（嵌入检索 + LLM 挑 + 值确认）

没有声明 FK 时：

1. **嵌入检索**：在**语义 VDB** 里搜"名字和描述与该列相似"的 ColumnAttribute。
2. **LLM 挑选**：让模型从候选里选一个。system prompt 极其克制——"只在确信是被引用的 PK 时才选；标 `[same table]` 的是自引用，只有列名/描述明说才选；**不确定就返回 null，不许猜**"。
3. **值确认**（`semantic/fk_values.py`）：比较两列的**升序 distinct 值**来确认这个挑选。这里有两个精心设计的阈值：
   - `MIN_CONTAINMENT = 0.9`：key 必须包含 FK 可比值的 90%。**低于 1.0 是为了让"少量孤儿行"（loaded 数据里的常态）不至于掩盖真实匹配**。
   - `_MIN_VALUE_LENGTH = 3`：像 `1`、`2`、`Y` 这么短的值**在每个小 key 里都出现**，所以"只有这类值的列"什么都证明不了，被排除在"按值搜索"之外。
4. **失败重试**：LLM 的挑选若没通过值确认，就按距离顺序尝试其它命中。

值比较本身还有个微妙点（`fk_values.py` docstring）：两侧都只存了**各自最低的 distinct 值**（`KEY_DISTINCT_VALUES_LIMIT = 20`），所以都不是整列。因此比较被**限制在 key 列表覆盖的范围内**——一个高于 key 最高存储值的 FK 值，可能只是在"截断点之上"而非真的不匹配。而当 key 列表短于上限时，它**就是整列**，此时每个 FK 值都必须在其中找到。`_comparable` 还会做数值归一：key 是数值列且每个 FK 值都能读成数字时按数值比，这样文本 FK 里的 `"42"` 仍能找到数值 `42`。

### 值搜索回退：当名字匹配不到任何 PK

如果嵌入检索的候选全都没被确认，就换一条路：**把"存储值能容纳该 FK 值"的每个 key 列列成 shortlist（`_VALUE_SHORTLIST_SIZE = 5`），让 LLM 从这个列表里挑**。这条路径的 prompt 特别强调："共享值本身可能是巧合——连续 id 和短码在不相关的表之间会重叠"，所以要求模型**综合名字、描述、值一起判断表是否真的是 FK 指向的实体**。

这里有两条**关键的防误连规则**：

- **家族隔离**：两条路径都**不会提供"列自己家族已有的表"的另一个家族的拷贝**。这正是第二节术语家族的用武之地。
- **自引用只能由 LLM 显式选中**：列自己表上的 key 会被标为自引用提供，但**只有 LLM 明确选它才接受**——按距离顺序的回退**永远不会落到它上面**，因为"一张表自己稠密的 `id` 几乎能容纳任何整数 FK 的值"。出于同样原因，**当列的值全都很短（`1..16`）时，回退被完全跳过**，只有 LLM 的挑选能成立。

### 路径 c：验证——join 必须返回行

一条推断边**只有在"join 两列能返回行"时才被存储**（失败时还会把两侧都 cast 成 text 重试一次）。这是最后一道也是最硬的一道闸：前面所有的相似、挑选、值包含都只是"证据"，**真正落库的条件是"这个 join 在数据上确实成立"**。

### 关掉数据验证的开关

`PREVENT_SEMANTIC_FK_DB_QUERIES` 会**关掉一切回源查询**——按需探测、值回退、join 检查——只留下"LLM 的向量检索挑选"，**未经验证**。这个开关适合"编译时不允许打扰生产库"的场景，但代价是语义外键的可靠性大幅下降，用时要清楚自己在放弃什么。

> 【配图位 2】语义外键解析决策树：声明快路径 / 推断（嵌入→LLM→值确认→join 验证）/ 值搜索回退，标出家族隔离、自引用限制、MIN_CONTAINMENT=0.9 阈值。

### 每组备选 join 选一个默认

一个 FK 列可能解析出多条候选边（比如同时能连到几个 key）。`select_semantic_fk_join_defaults` 用 LLM（带确定性回退）**从每组备选里挑一个默认 join**。要注意架构文档里的一个提醒：**"每个 join 用哪条语义外键"是唯一一处"每次编译都会重选"的东西**——所以你在 UI 里手动关掉某条 join 默认，下次编译不会保留（其余的编辑都会被保留，因为编译只处理"还没有术语的表"）。

---

## 四、未匹配的 FK 列：给它们一个归属

`unmatched_fks.py` 的 `attach_unmatched_fk_columns` 处理"解析后仍没连上的 FK 列"。它的 docstring 把来龙去脉讲得很清楚：`process_table` 把每个疑似 FK 列（声明的或 LLM 建议的）都挡在了表术语之外，指望语义外键解析把它连到引用的属性上。但有些列**注定连不上**——一个"既是 key 又是 foreign key"的列、一个指向"从未被摄取的表"的引用、一个被值或 join 证伪的推断匹配。这些列若不处理就**什么都不属于**。

所以在解析之后，它们像普通列一样被附着：**挂到它所在表的术语上；若表没有术语（典型是"列全都是键"的 junction 表），就为它新建一个术语**。这一步保证了"没有列会被语义图遗漏"。

---

## 五、从 query history 提 SQL 属性：一个"未激活的排序"

`sql_attribute_suggester.py` 的 `suggest_sql_attributes` 每次编译跑一遍，流程是（docstring）：

1. 对每个术语，取链接到它那些表的 SQL 查询。
2. 从每条查询里抽 SQL 表达式（filter、聚合、函数）。
3. **按"表达式出现在哪些查询里、累加这些查询的 3 个月使用计数"来打分**。
4. 把每个术语的 **top 10** 表达式发给 LLM，判断哪些该成为命名的 SqlAttribute。
5. 持久化新建议（跳过已存在的语义 SqlAttribute），只把新写入的节点嵌入语义 VDB。

这里有个**必须诚实指出的落差**：docstring 说第 3 步"按 3 个月使用计数打分排序"，但 `docs/architecture.md` 明确写着 **"Usage ranking isn't active yet, so these are the first 10 found, not the most used"**。结合第 02 篇发现的 `query_stats.py` 里那个 bug——写入端产出 `count_{month}_{year}`、读取端匹配 `count_monthly_YYYY_MM`，**月度计数根本没人能读到**——就能理解为什么"使用排序"实际上没生效：它依赖的月度计数器是坏的。所以当前 `_TOP_N = 10` 拿到的是"**先找到的 10 个**"而非"**最常用的 10 个**"。这是"文档理想与代码现实不一致"的典型，读源码的价值正在于此。

并发上，术语级用 `_TERM_WORKERS = 4` 的线程池并行处理。

---

## 六、桥表 SQL 属性：全项目唯一用 RERANK 的地方

`bridge_tables.py` 的 `build_bridge_tables_sql_attributes` 处理**纯 FK 的桥（junction）表**——语义外键解析之后，发现"列全都是外键"的表。它的做法是：

1. 用 LLM 生成一段**结构化 join SQL**。
2. 把生成的 SqlAttribute 挂到**"REPRESENT 这些 FK 目标表的术语"里更匹配的那个**上——**通过对这些术语针对 SqlAttribute 描述做 rerank 来选**。
3. **不为桥表本身新建术语**。

这就是第 01 篇说的"RERANK 只在桥表步骤用、问答阶段不用"的确切落点。为什么要用 rerank 而不是让 LLM 直接选？因为候选是"FK 目标表所代表的术语"，rerank 擅长"针对一段描述（这里是 SQL 属性的描述）对候选做相关性排序"，正好匹配"这个 join 指标该归谁"的语义。`SqlAttribute` 写入时还会防三类冲突（`SqlAttributeNameConflict` / `SqlAttributeExpressionConflict` / `SqlAttributeSqlError`），保证不会写出重名、重表达式或非法 SQL 的属性。

---

## 七、属性描述：为什么它必须是最后一道工序

`attribute_descriptions.py` 的 `describe_column_attributes` 排在最后，不是随意的。它的 docstring 点破了依赖关系：

> The table pass writes attributes **without a description**: what an attribute means depends on what it is linked to, and the links — semantic FKs, term families — are only known after every table was visited.

也就是说，**一个列属性的含义取决于它连到了什么**（语义外键的两端、它所属的家族），而这些连接只有在"所有表都访问完"之后才可知。所以每表 Pass 故意先不写属性描述，留到这最后一道工序，从"术语、表、列、类型、样本、格式、两端的 FK、所属家族"综合出一句话（≤30 词）。

这里还有个"不重复嵌入"的细节：**Column 保留它自己的简短描述，而属性的嵌入是基于 Column 的描述构建的**，所以这一步写了属性描述后**无需重新嵌入**。批量上 `_BATCH_SIZE = 15`、`_MAX_WORKERS = 4`，与第 03 篇的列描述策略一致。

> 【配图位 3】语义图成型：术语（节点）+ 语义外键（边）+ SQL 属性（指标）+ 家族（分组）+ 属性描述，从孤岛到可检索的语义图。

---

## 八、本篇复盘：跨表 Pass 的坑清单

1. **手动关掉的 join 默认不会保留**：语义外键的"每条 join 用哪个 FK"是**唯一每次编译都重选**的东西。别指望在 UI 里关掉一条 join 后它能一直关着——其余编辑才会被保留（因为编译只处理"还没术语的表"）。
2. **`PREVENT_SEMANTIC_FK_DB_QUERIES` 打开后外键未经验证**：值确认和 join 验证都被关掉，只剩 LLM 的向量挑选。编译期不打扰生产库的代价是外键可靠性下降，慎用。
3. **SQL 属性的"使用排序"其实没生效**：受月度计数器 writer/reader key 不匹配的 bug 影响，`suggest_sql_attributes` 拿到的是"先找到的 10 个"而非"最常用的 10 个"。别把它当成"按热度精选的指标"。
4. **自引用连接只能靠 LLM 显式选中**：一张表自己稠密的 `id` 能容纳几乎任何整数 FK 的值，所以距离回退**永远不落到自引用上**；值全很短（`1..16`）的列干脆跳过回退。若发现自引用没被识别，通常是 LLM 没从名字/描述里读出"parent/manager"这类语义。
5. **家族误判会导致跨版本错连**：术语家族靠 Jaccard + 镜像边 + 证据阈值（≥3）识别。若旧/新两套表列差异过大或前缀不规范，家族可能识别不出，语义外键就可能连到"错误版本的拷贝"上。迁移型 warehouse 尤其要核查家族结果。
6. **桥表不产生自己的术语**：纯 FK 桥表的 join 指标被挂到"目标表所代表的术语"上（RERANK 选），桥表本身没有术语。在 UI 里找不到"桥表术语"是正常的。
7. **属性描述缺失通常是编译被取消**：属性描述是长尾的最后一步，`is_cancelled()` 会跳过它。若术语能用但属性没描述，多半是编译在长尾阶段被取消，重跑即可。
8. **少量孤儿行不影响外键确认**：`MIN_CONTAINMENT = 0.9` 是有意的容差，别把"90% 而非 100% 包含"误判为匹配失败。

---

至此，Generate 阶段（第 02–04 篇）讲完了：从多源元数据，到 catalog，再到每表 Pass 和跨表 Pass，最终产出一张"术语 + 语义外键 + SQL 属性 + 家族 + 描述"的语义图，落在 Postgres，向量落在 pgvector。

下一篇（第 05 篇）转入 **Answer 阶段的核心——问答 ReAct Agent**：`retrieval/text_to_sql/react/` 里的循环如何让 REASONING 模型"一次选一个工具"，`retrieve`/`run_sql`/`submit` 各做什么确定性校验，以及停止条件与预算限制是怎么设计的。
