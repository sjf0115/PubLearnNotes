# Auto Ontology 源码解析 05｜问答 ReAct Agent：让模型自己选工具的"预算受控"循环

> 系列第 5 篇，也是整个 Answer 阶段的核心。前四篇讲的都是 Generate——把元数据编译成一张语义图。这一篇转入"问数"：用户提一个自然语言问题，系统怎么把它变成一条能跑、且跑对的 SQL。Auto Ontology 没有用"一次性 prompt 出 SQL"的老路，而是搭了一个 **ReAct 循环**：模型手里攥着 `retrieve`/`run_sql`/`submit`/`grep`/`predict` 几个工具，**自己决定搜什么、跑什么、什么时候收工**。循环本身只做三件事——**管预算、拒重复、把一次干净的提交变成答案**。这一篇就把 `retrieval/text_to_sql/react/` 这 ten 来个文件拆开讲透。

---

## 一、为什么是 ReAct，而不是"一把梭"

`react/loop.py` 开头的 docstring 把设计立场说得很直白：

> The model alone decides what to search, what to run and when it is done. The loop only enforces the budget, refuses repeated calls, and turns a submission into an answer once it runs cleanly.

对比一下"固定管线"（fixed pipeline）的做法——它在问题里用 LLM 抽实体、搜一次、再用更多 LLM 调用过滤命中（`retrieve.py` docstring 第 7–9 行点明了这个对照）。ReAct 工具采取了**相反的立场**：**查询文本由模型自己写**（可以是原问题、可以是追问"revenue 是怎么算的"、也可以是一个裸列名），工具内部**一次 LLM 都不调**。"搜什么、回来的东西相不相关"全是**策略（policy）的决定**——正因为它们是策略决定，**才是训练能改进的部分**。

这句话点破了整个设计的深层动机：**这个循环既是线上服务的一段代码，也是一个 RL 环境**。`loop.py` 第 7–10 行明说"纯 Python，所以同一个函数既服务 pipeline 里的一个请求，也服务 RL 环境里的一次 rollout；模型看到的每条消息都在这里构建并记进 trajectory，所以一条 trajectory 恰好就是被发送的内容——这正是拿它训练所需要的"。理解了这一点，后面很多"看似啰嗦的确定性约束"就有了统一的解释：**它们都是在给策略提供清晰、可复现、有奖励信号的环境**。

> 【配图位 1】ReAct 循环全景：模型 ↔ 工具（retrieve/run_sql/submit/grep/predict），循环层只做预算/去重/提交判定，trajectory 同时喂给线上响应与 RL 训练。

---

## 二、外层编排：三步管线与流式事件

ReAct episode 不是孤立运行的，它被嵌在一条很小的管线里（`pipeline.py`）：

```python
def create_steps():
    return {
        REACT_STEP: agent_wrapper(ReactSQLAgent()),
        "format_and_respond": agent_wrapper(ResponseAgent()),
        "unconstructable_sql_response": agent_wrapper(SQLUnconstructableAgent()),
    }
```

路由逻辑 `route_react` 只有三岔：episode 产出 `valid_sql` → 去 `format_and_respond` 排版回复；产出 `predicted`/`information_answer` → **本身就是答案，不再路由**（返回 `None`）；其余（没答上来）→ `unconstructable_sql_response` 报告"答不了"。`pipeline.py` 的 docstring 一句话概括了分工：**"agent 决定关于查询本身的一切；管线只把它的结果搬到排版回复的节点，并汇报每一步。"**

`main.py` 的 `stream_agent_response` 把它包成流式事件：每个节点先发 `{"type":"step","phase":"start"}`（让前端能标注"正在进行的工作"），返回时发 `phase":"end"` 带上该节点的 `thought`；agent 一旦提交查询就发 `{"type":"sql",...}`；最后发 `{"type":"result","answer":...}`。这里有个**可观测性细节**：`thought` 只在"确实是本节点新加的"时才上报（`thoughts_log[-1]["node"] == step_name`），否则一个 step 事件会显示上一个节点留下的过期 thought。出错时发 `{"type":"error"}`，并带上 `_extract_partial_answer`——**把失败前已经生成的 SQL/回复捞出来**，不至于"下游节点炸了就把已经写好的 SQL 一起丢掉"。

`ReactSQLAgent.execute`（`agent.py`）做的事就是：构建 `ToolContext` → 跑 `run_episode` → 把 trajectory 里每个 tool_call 翻译成一句人类可读的 thought（`_tool_thought`，比如 retrieve 显示"Searching for: xxx"）→ 按 `result.submission`/`result.prediction` 分流成 `predicted`/`information_answer`/`valid_sql`/`unconstructable` 四种 decision。

---

## 三、循环本体：`run_episode` 的状态机

`loop.py` 的 `run_episode` 是真正的心脏。它的骨架是一个 `while True`，每一轮：

1. **判断是否最后一轮**（`last_turn = calls >= budget`）。
2. 若查询预算耗尽（`_can_run_queries` 为假）且还没标记过，插入一条 `no_queries_left` 人类消息，并**把工具集收窄成"只能答"的那几个**（`tools_for(last_turn=True)`），重新 `bind_tools`。
3. 若是最后一轮，插入 `last_call` 提示，同样收窄工具。
4. `invoke_with_retry` 调模型（`max_attempts=model_retries()`，默认 6 次，等待 2/4/8/16/32 秒——注释解释："一个被打满的 endpoint 返回 429 的时间远不止几秒，在这里丢掉 episode 等于丢掉此前所有的搜索和校验"）。
5. 解析 `tool_calls`，逐个 dispatch，把每个 observation 作为 `ToolMessage` 追加，同时记进 trajectory。
6. 一旦某个 call 产出 `Submission` → 返回 `submitted`；产出 `Prediction` → 返回 `predicted`。

几个**精心设计的中止/兜底分支**值得逐个看：

### 1. 模型不调工具（nudge 机制）

如果模型回了一条没有 tool_calls 的消息，`nudges += 1`。若已是最后一轮、或连续 nudge 超过 `_MAX_CONSECUTIVE_NUDGES = 2`，就结束 episode（`no_submission`）；否则插一条 `nudge` 提示（"Call a tool: retrieve, run_sql, submit…"）让它继续。**这是防止模型"光说不做"空转到天荒地老**。

### 2. 重复调用要被"计数但不执行"

```python
elif key in made and not answers:
    # Counted though not run: otherwise a model that repeats one
    # call never reaches the budget and the episode never ends.
    calls += 1
    observation = "You already made this exact call; its result is above."
```

`_call_key` 用 `name + 排序后的 args JSON` 做指纹。**重复调用不再真的执行（省成本），但照样扣一次预算**——注释一针见血：否则一个反复发同一个调用的模型永远到不了预算上限，episode 永不结束。但 `answers`（submit/predict）例外：提交允许重复，因为"改一版再提交"是正常流程。

### 3. 超预算后只给"一次作答机会"

```python
if calls >= budget and (not answers or answered_over_budget):
    observation, answer = (prompts.out_of_calls_for(mode), None)
```

注释解释：**超过预算后，一条回复只有一次作答尝试；因为每次尝试都可能跑 SQL，所以同一条回复里后续的尝试都被拒绝**。`answered_over_budget` 这个标志就是用来锁定"已经给过那一次机会了"。

### 4. 草稿兜底（`_submit_draft`）

循环里持续记录 `draft`——任何 `run_sql`/`submit` 带过的 SQL。当 episode 因"查询预算耗尽"而结束时，会**拿最后的草稿再提交一次**（`submit(ctx, draft)`）。这是个很务实的兜底：模型可能已经写出了对的查询、只是没来得及正式 submit 就被预算掐断，此时不让它的劳动白费。注意它只在 `out_of_queries` 时触发，不在普通 `budget_exhausted` 时触发。

> 【配图位 2】run_episode 状态机：每轮的 last_turn 判定 → 工具收窄 → 模型调用 → tool_calls 分派；标出 nudge、重复计数、超预算单次作答、草稿兜底四个分支。

---

## 四、`ToolContext`：一个 episode 的全部记忆

`context.py` 的 `ToolContext` 是"per-question 构建一次、传给每个工具调用"的共享状态，docstring 强调它是**工具唯一保留的状态**——所以"重建它 + 重发同样的调用"就能复现一个 episode，这正是 RL 环境对工具的要求。几个关键字段：

- **`seen_tables`**：**只装"被完整展示过"的表**。它是让后续 `retrieve` 能把新发现连到旧发现的记忆——"一个 join 只有在模型视野里已有的表之间才值得展示"。
- **`shown_tables`**：**比 `seen_tables` 更宽**，装"任何 retrieve 结果提到过的表"——表块里、JOIN 路线上、SIMILAR 行里、定义的 SQL 里，全都算。docstring 解释了为什么要更宽：**一个 join 路线上的桥表、或一个 SIMILAR 行里的另一份拷贝，是模型"被告知可以用"的，尽管它的列从没被列出**。`run_sql` 的"是否在视野内"校验用的就是这个更宽的集合。
- **`join_paths`**：retrieve 找到的、视野内表之间的 catalog join，**形状正好是 KumoRFM 连它的图所用的**——predict 直接复用。
- **`schemas`**：SQL 校验解析名字所对的 catalog，**按 database 分键、首次用到才加载**（"一个从不起草 SQL 的问题不该为此付费"）。
- **`pages`**：太长没法展示的 run_sql 结果，留给 grep 搜；page n 是 `pages[n-1]`。
- **`counts_left`/`row_counts`**：SIMILAR 行计数的预算与缓存。
- **`information_answers`/`information_retrieved`**：前者让 submit 能接"无 SQL 的信息类答案"（**凡是给 SQL 打分的场景都关掉它**）；后者记录"retrieve 展示过信息视图"——一个无 SQL 的答案**必须来自 catalog**，而 SQL 视图的搜索不算数。
- **`cost_status`/`can_run_queries`**：给"按查询收费"的连接器用——前者每次读最新余额（因为每条查询都改变它），后者在"下一条查询会被拒"时返回假，让 episode 仍能提交而非硬跑。

---

## 五、`retrieve`：三路搜索 + 一步图扩展

`retrieve.py` 是工具里最复杂的一个（742 行）。它的 docstring 把"一次调用做三件事"讲得很清楚：

### 1. 按语义搜（meaning）

`_get_candidates_information` 在**语义层**上搜：Term 代表表、ColumnAttribute 代表列（因为它们的文本是数据经过加工的自然语言描述），definition 和 analysis 按自身搜。每个 label 保留的命中数不同（`_PER_LABEL_K`）：Term 8 个、**ColumnAttribute 15 个**（注释："列是写查询的原料，所以给最多"）、SqlAttribute/CustomAnalysis 各 3 个。

### 2. 搜语义层"漏掉的"物理表列（uncovered physical）

```python
# Foreign-key columns get no attribute and all-key link tables no Term, so
# the semantic search alone could never land on them.
```

外键列没有 ColumnAttribute、全键连接表没有 Term——**只靠语义搜索永远命中不到它们**。所以在 data collection 里按物理 TABLE/COLUMN 再搜一遍，然后用 `fetch_semantic_coverage` 把"已被语义层覆盖的"剔掉，只留没覆盖的（搜得比留得多，因为覆盖行是排序后才丢的，否则会挤掉小 top-k 里的未覆盖行）。

### 3. 按名字搜（name）

`fetch_global_search` 是 catalog 的子串搜索，**专门找嵌入会漏掉的代码**（`CDSCode`、`T-BIL`）。还有个巧思 `_identifier_words`：一个"看起来像从 schema 抄来的"词（含下划线、连字符、数字或内部大写，由 `_IDENTIFIER_RE` 判定）会被**单独按名字搜、且搜物理名**。而**单个词的查询会被当作名字搜**——注释举例 `custref` 没有下划线/数字/大写，否则永远到不了列。物理名只在目标 database 内搜（避免多库同名时目标的拷贝掉出前几名）。

### 一步图扩展

三路命中合并去重后（`_merge_hits` 按搜索顺序、每个只留一次），`_resolve_tables` 把命中解析成表：**Term → 它 REPRESENT 的表（不是引用它的表），ColumnAttribute → 拥有它的列**。然后对每张新表：取它的列、存储值、语义 FK（`fetch_tables_by_ids`），找它到"早先调用已展示的表"的 join 路线（`find_join_path`），以及它的近似拷贝（siblings）。

### 渲染与"绝不超限"的 `_cap`

模型**只看到表和列、带它们的描述**。结果按"最有用优先"排：新表 → 它们怎么 join → 带 SQL 的定义 → 早先见过的表。`_cap` 在 observation 上限（`max_observation_chars`，默认 8000）内拼接：放不下的块**先换成它的精简版**（`_short_table_block`，只留匹配列/键/外键、去掉描述），还放不下就跳过而非中断结果；所有被跳过的块都在最后一行"ALSO FOUND, not shown for space"里点名，**让搜到的东西没有一样被默默吞掉**。

最后一步状态更新很讲究：**只有被完整展示的表才进 `seen_tables`**——被截断或精简的表，等后续搜索再命中时必须重新完整展示。

### `purpose="information"` 的另一副面孔

`information.py` 复用同样的三路搜索，但**渲染相反**：SQL 视图把每个 term/attribute 都显示成"存它的表"，而信息视图显示**term 本身**——它的描述、同义词、属性、定义，或者干脆列出整库的表/术语（`_list_all`，无 query 时）。这服务于"问数据本身"的问题（某术语什么意思、有哪些表）。前 2 个 term（`_FULL_TERMS`）展示完整块，其余一行带过。

> 【配图位 3】retrieve 三路搜索合流：meaning（语义层）+ uncovered physical（外键/连接表）+ name（代码/标识符），合并去重后做一步图扩展（term→表、attr→列、join 路线、siblings），再 _cap 渲染。

---

## 六、`run_sql`：先确定性校验，再只读运行

`run_sql.py` 的 docstring 立了个规矩：**"校验在前，且是确定性的。"** 一个引用了 catalog 里没有的表/列的查询，会被**精确指出哪些名字未知、并给出最接近的真实名字——完全不碰数据库**。它特意对比了固定管线的解析器 `parse_query_slim`："它会跳过解析不了的名字而不是报告，因为它是为记录查询写的，不是为评判查询写的。"

`check_query` 串起四道确定性闸：

### 1. 解析与"只读单语句"

`check_sql` 用 sqlglot 解析：**必须恰好一条语句**、**必须是 `exp.Query`（SELECT 或 WITH…SELECT）**。然后 `find_side_effects` 走遍整棵树找写入/锁定/副作用——注释强调"**SELECT 根不足以让查询只读**"：Postgres 能在 CTE 里跑 DML、`SELECT…INTO` 建表、`FOR UPDATE`/`FOR SHARE` 锁行。`_WRITING_NODES` 列了 Insert/Update/Delete/Merge/Create/Drop/Command/Into/Lock。还有一份 `_FORBIDDEN_FUNCTIONS`：`nextval`/`setval`/`set_config`/`query_to_xml` 等，以及 `pg_`/`dblink`/`lo_` 前缀（只放行 `pg_typeof`/`pg_column_size`/`pg_size_pretty`）。注释解释为什么只读事务也挡不住它们：**会话级 advisory lock 活得比事务长、会回到连接池；backend signalling 和服务器文件访问无视只读；dblink 用自己的连接写；query_to_xml 跑的是这个检查看不到的字符串里的 SQL。** 这是"第一道线"，数据库层还有只读事务作为第二道。

### 2. 幻觉名字检查（`find_unknown_names`）

限定列对着它限定符指向的表查；非限定列对着查询读到的每张 catalog 表查——**且只在查询没有 CTE/子查询可能供给它时才报**。注释解释了这份谨慎："一个可能是内层查询输出的名字不被报告，因为一个假的'未知列'会把模型派去追一个它没犯的错。" 报错时用 `difflib.get_close_matches` 附上"did you mean: …"。

### 3. 跨 catalog 检查（`foreign_catalogs`）

连接绑定在一个 catalog 上，所以 `other.sales.orders` 会读到一个"agent 从没被给过"的 catalog。`bound_catalog` 从连接器自己的 `qualify` 读出它绑定的 catalog（注释提醒：`database_name` 不能代替它——在 Trino/Databricks/Kyuubi 上那是 catalog，在别处才是 database）。

### 4. "在视野内"检查（`tables_not_shown`）

这是把 prompt 里"只用 retrieve 展示过的表"那句**真正落地**的地方：一张从没被 retrieve 过的真实表，**没有它的描述、术语，也没有那条说它是"两份拷贝之一"的 SIMILAR 行**。同名表在多个 schema 时还会报"Ambiguous，请指明 schema"。匹配用 `was_shown`，按表解析到的真实身份比，**两边都不能拿同名表冒充另一个 schema 里的表**。

四道闸都过了才 `execute_chat_sql` **只读运行**（带 chat 语句超时），`render_rows` 把前 `max_result_rows`（默认 100）行渲染成管道分隔文本。0 行时还会给一句提示："如果本该有行，拿过滤字面量去对存储值（`SELECT DISTINCT <column>`）"——这是引导模型自查"值写错了"。

---

## 七、`submit`：失败是 observation，不是终点

`loop.py` 的 `submit` 和 `run_sql` 共用 `check_query`，但语义不同。它的 docstring 是整篇最能体现 ReAct 哲学的一句：

> A failed submission is an observation, not the end of the episode: the model sees why and can fix it.

提交失败（校验不过、数据库报错）**都作为 observation 回给模型**，让它看到原因、自己改。几个关键分支：

- **空 SQL 的信息类答案**：若 `information_answers` 开着，允许只给 `response` 不给 SQL——但**前提是 `information_retrieved` 为真**（"一个无 SQL 的答案必须来自 catalog：先 retrieve 你要说的内容，purpose=information"）。
- **预算耗尽时"接受但不运行"**：`_can_run_queries` 为假时，查询过了 schema 校验就被接受（`unrun` 空响应），注释："运行它会被拒，而一个拒绝不是一条错误的查询。"
- **数据库要求重写**：若 `db_response.sql_correction` 非空，**不接受**，让模型拿重写后的版本重新提交——保证"提交的 SQL 就是实际跑的 SQL"。

### submit 工具可被关掉

`config.submit_tool_enabled()`（默认开）允许部署改用 `run_sql(final=true)` 作答而非独立 submit 工具。`is_answer` 统一判定"这次调用是否在作答"：submit、predict，或"没有 submit 工具时的 run_sql(final=true)"。`_dispatch` 里还有一层转换——当 submit 工具关闭、模型却调了带 `final` 的 run_sql，会被重定向到 submit 逻辑。

---

## 八、预算、模式与一组旋钮

`config.py` 把所有上限集中成环境变量驱动的函数，docstring 点明它们的统一意义：**"这里每个上限都约束一个 episode，这正是让 agent 既可安全服务、又可用作 RL 环境的原因——一个能花无限轮次或无限上下文的策略，没有值得学习的奖励信号。"** 主要的几个：

| 旋钮 | 默认 | 含义 |
| --- | --- | --- |
| `max_tool_calls` | 24 | 一个 episode 作答前能发的工具调用数（注释："够搜一次、追问一次、查个值、起草一版、改一版，每样还各留一次余量"） |
| `model_retries` | 6 | 单次模型调用的重试次数（2/4/8/16/32 秒，约一分钟） |
| `max_sql_runs` | 10 | 每 episode 的 run_sql 次数（不含提交） |
| `max_observation_chars` | 8000 | 单个工具结果回灌对话的上限 |
| `max_result_rows` | 100 | run_sql 回显给模型的行数 |
| `max_tables_per_retrieve` | 6 | 一次 retrieve 引入的表数 |
| `max_columns_per_table` | 25 | 表宽于此时只展示匹配列/键/外键 |
| `max_predict_calls` | 2 | predict 次数（构图很慢，被拒后给一次"补搜再试"） |

`mode.py` 定义三种 episode 模式：**SQL**（用 submit 作答）、**PREDICT**（用 predict 作答）、**AUTO**（两者都给，模型自选）。`episode_mode` 的判定：`prediction_override=True` 强制预测、`False` 禁止预测、`None` 且配了 KumoRFM 才给 AUTO。`tools_for` 按模式给工具集，**最后一轮只给"能作答的工具"**——这是逼模型收口的硬手段。

---

## 九、两个配角工具：siblings 与 grep

### siblings：识别"近似拷贝表"

`siblings.py` 解决一个非常实际的坑：**warehouse 里常有好几张列几乎一样的表**——当前表和它的历史表、全量表和过滤表、同一个 feed 被加载两次。搜索只返回得分最高的那张，**而在错误的拷贝上写查询照样能跑、返回看似合理的行，却不是答案**。所以每张 retrieve 展示的表都按列名和 catalog 里其余表比，每个近似匹配都被点名，附上行数和"只有某一边有的列"——够模型在选定前核对哪份拷贝才对。

判定用三个阈值：`_MIN_SHARED = 3`（共享列少于 3 永远不算拷贝——id 和审计列被不相关的表共享）、`_MIN_JACCARD = 0.5`、或"窄表 containment ≥ `_MIN_CONTAINMENT = 0.8` 且两表宽度比 ≤ `_MAX_WIDTH_RATIO = 2.0`"（注释："只有宽度相近时 containment 才算数——一张少列的 lookup 表被抄进一张宽事实表，不是拷贝"）。行数 `COUNT(*)` 是**全表扫描**、只是个提示，所以受 `max_sibling_counts`（默认 4）和 `sibling_count_timeout_s`（默认 5 秒）双重限制，超限的表只点名不给数。

### grep：搜"太长没法展示"的结果

`grep.py`（默认关闭，`TEXT_TO_SQL_REACT_GREP=true` 打开）配合 run_sql 的分页：结果太长时 run_sql 把它存成 page，grep 让模型查剩下的行（某值在不在、后面某行是什么），**不用再发一次查询、也不用把一堆不需要的行塞进上下文**。pattern 是模型写的，可能是会无限回溯的正则，所以**整个搜索共享一个时间预算**（`grep_timeout_s`，默认 5 秒），用 `regex` 库的 per-match timeout，超时就报"pattern 太慢，换个简单的或纯文本"。展示时截断、但**匹配时用整行**（"一个超过截断点的值仍然在"）。

---

## 十、本篇复盘：ReAct Agent 的坑清单

1. **"答不上来"不等于报错**：episode 以 `no_submission`/`budget_exhausted`/`model_error` 结束时，走 `unconstructable_sql_response`，返回的是 `_UNANSWERED` 那句友好提示（"我没法从能找到的数据写出回答这个问题的查询，试试换个说法，或点名你说的表/指标"）。排查时要看 `react_end_reason`，而不是当成系统异常。
2. **模型只能用 retrieve 展示过的表**：`tables_not_shown` 是硬校验。若发现 SQL 老报"Not in view"，是模型跳过了 retrieve 直接写表名——这通常是 prompt 没让它先搜，或它"自信地"用了训练记忆里的表名。
3. **`shown_tables` 比 `seen_tables` 宽，别混淆**：被 SIMILAR 行或 join 路线点名的表算"shown"（可用于查询），但不算"seen"（没完整展示列）。`seen_tables` 为空时 predict 会直接拒绝。
4. **重复调用扣预算但不执行**：模型若陷入"反复发同一个 retrieve"，会看到"你已经发过这个调用，结果在上面"，且预算照样掉。这是有意的防死循环，不是 bug。
5. **超预算后只有一次作答机会**：`answered_over_budget` 锁定后，同一条回复里的后续 submit/predict 都被拒。别期望"超时后还能多试几版"。
6. **草稿兜底只在查询预算耗尽时触发**：`_submit_draft` 仅当 `out_of_queries` 为真。普通的 `budget_exhausted`（工具调用数到顶但还能跑查询）**不会**自动提交草稿——此时若模型没正式 submit，就是 `no_submission`。
7. **信息类答案必须先 retrieve(purpose=information)**：无 SQL 的 submit 只在 `information_retrieved` 为真时被接受。而且**凡是给 SQL 打分的评测场景都关掉了 `information_answers`**——别在评测里期待模型用"纯文字答案"蒙混。
8. **siblings 的行数可能缺失**：受 `max_sibling_counts`/超时限制，SIMILAR 行里的表可能只点名不给行数（`(N rows)` 缺失）。这是"全表扫描太贵"的有意取舍，不是查不到。
9. **grep 默认是关的**：没设 `TEXT_TO_SQL_REACT_GREP=true` 时，超长结果直接被截断到 8000 字符，模型看不到后面的行也搜不了。需要核对大结果集时记得打开。
10. **submit 工具可被 run_sql(final=true) 取代**：`TEXT_TO_SQL_REACT_SUBMIT_TOOL=false` 会改变整套提示词和工具集（`_FINAL_RUN_LINES`/`FINAL_RUN_SQL_TOOL`）。两种模式行为不同，调参/对比时要明确当前用的是哪种。

---

至此，问答的核心循环讲完了：一个预算受控、确定性校验兜底、模型自主选工具的 ReAct episode，把"自然语言问题"变成"一条经过四道闸、跑通、且就是实际执行版本的 SQL"。

下一篇（第 06 篇）讲 **可回答性检查与实体覆盖**：在 ReAct 真正动手之前/之外，系统如何用 `entity_coverage` 三步（REASONING 抽实体 → EMBED+REASONING 检索候选 → 确定性打分覆盖率）判断"这个问题到底能不能用现有数据回答"，以及它和 ReAct 的关系。
