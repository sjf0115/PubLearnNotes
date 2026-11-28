# Auto Ontology 源码解析 03｜语义编译·每表 Pass：从 1000 行采样到一个术语

> 系列第 3 篇。上一篇把元数据抽进了 catalog，这一篇进入语义编译的第一道工序——**每表 Pass**。它由 `semantic/visit_enter.py` 的 `process_table` 编排，一次处理一张表，把"物理表"翻译成"业务术语（Term）+ 列属性（ColumnAttribute）"。这里既有确定性的 SQL 采样与规则推断，也有三处关键的 LLM 调用。看点在于：**每一步是如何用工程手段把 LLM 的不确定性收敛成可落库的确定结果的**。

按 `docs/architecture.md` 的划分，每表 Pass 的步骤与"是否调用模型"如下（全系列都会遵循这个"标注模型/确定性"的习惯）：

| 步骤 | 类型 | 代码 |
| --- | --- | --- |
| 采样最多 1000 行；≥95% 值唯一则标记 `is_unique`（`distinct_ratio`）；为疑似键列保留最小 distinct 值 | SQL | `visit_enter.calculate_columns_profiling` |
| 低基数列的 distinct 值 | SQL | 受"Distinct Value Scanning"设置控制 |
| 从采样推断日期格式 | 规则 | `semantic/date_format.py` |
| 找外键候选、标记 junction 表 | LLM（与声明键合并） | `semantic/fk_suggester.py` |
| 写列描述 | LLM | `semantic/deterministic.py` |
| 命名术语（含描述、同义词、显示名） | LLM | `semantic/term_extractor.py` |
| 嵌入术语 | EMBED | `semantic/embed.py` |

编译期所有 LLM 调用都用 REASONING 模型，并发被 `SEMANTIC_LLM_MAX_INFLIGHT`（默认 6）限制；`process_table` 一次并行处理三张表。

> 【配图位 1】每表 Pass 流水线：采样 → 日期格式 → 外键/junction → 列描述 → 术语命名 → 嵌入，标注每步是 SQL/规则还是 LLM。

---

## 一、`process_table` 的编排全景

先建立主干。`process_table(table, ctx, ...)` 的执行顺序（源码 874–1094 行）是这样的：

1. **解析连接器** `_resolve_connector(database_name)`——采样需要活连接，没有就跳过。
2. **PII 列查找**（fail-safe，见第三节）。
3. **列采样** `calculate_columns_profiling`——`SELECT * ... LIMIT 1000`，受"采样熔断器"保护。
4. **外键检测** `suggest_potential_foreign_keys`——LLM 建议 + 声明键合并。
5. **探测键值** `_store_key_distinct_values`——为疑似 FK/PK 列保留升序 distinct 值（受 `probe_key_values` 门控）。
6. **junction 表标记**——需要"LLM 判定 + 结构证据"双重条件。
7. **补齐缺失列描述** `fill_missing_column_descriptions`。
8. **构造非外键列的属性 spec** `column_attribute_specs`。
9. **LLM 命名术语** `extract_term`。
10. **加锁提交术语 + 嵌入** `commit_terms` / `embedder.embed_term`。

两个门控参数值得先记住：

- `probe_distinct_values`：对应 UI 里的 "Distinct Value Scanning" 设置，**只门控那些无界的 `SELECT DISTINCT` 探测**；有界的 `SELECT * LIMIT 1000` 永远会跑。
- `probe_key_values`：是 `PREVENT_SEMANTIC_FK_DB_QUERIES` 的**反义**——是否回源探测疑似键列的 distinct 值，供后续跨表 Pass 的语义外键解析使用（第 04 篇会用到）。

---

## 二、列采样：`SELECT * LIMIT 1000` 背后的一堆阈值

`calculate_columns_profiling` 是每表 Pass 里"确定性"含量最高的一步，它的行为由一组常量精确控制（`visit_enter.py` 63–100 行）：

```python
_PROFILING_SAMPLE_LIMIT = 1000          # 采样行数上限
_PROFILING_QUERY_TIMEOUT_SECONDS = 120  # 单次 profiling 查询超时
_MAX_CONSECUTIVE_SAMPLE_FAILURES = 3    # 连续失败多少次就放弃本轮采样
_PROFILING_TOP_N = 5                    # 每列保留的最常见值个数
KEY_DISTINCT_VALUES_LIMIT = 20          # 疑似键列保留的最小 distinct 值数
_UNIQUE_RATIO = 0.95                    # 判定 is_unique 的唯一值占比阈值
_MAX_SAMPLE_VALUE_LEN = 30             # 超过此长度的字符串样本不持久化
_EXCLUDED_SAMPLE_TYPES = ("date","time","timestamp","datetime","uuid")
_LOW_CARDINALITY_MAX = 25              # 文本列 distinct ≤ 此值视为分类列
```

几个设计意图值得逐一拆解：

### 1. `is_unique` 为什么用 0.95 而不是 1.0

注释解释了：阈值**故意低于 1**，这样"一个偶发的重复或一行脏数据不会把一个真实的键藏起来"；而在样本不足 20 个值时，0.95 实际仍等价于"每个值都唯一"。测得的真实占比会作为 `distinct_ratio` 持久化，`is_unique` 只是它的一个布尔投影。这个 `is_unique` 标记随后会喂给外键检测的 LLM（见第四节），是"用数据事实约束模型判断"的关键一环。

### 2. 分类列的 DISTINCT 探测：为了不漏掉稀有枚举值

对有界采样来说，前 1000 行可能被某个 dominant 值填满，稀有但有意义的枚举值（如 `'Banned'`、`'Restricted'`）根本采不到。所以对**非唯一的文本列、且行采样得到的 distinct 值少于 5 个**的列，会额外跑一次 `SELECT DISTINCT` 探测，把完整的低基数值集捕获进来（`_LOW_CARDINALITY_MAX = 25` 以内视为分类列）。

关键在于：**这个 DISTINCT 探测才是"无界"的那一步**——在某些 warehouse 上 `DISTINCT + LIMIT` 不会提前停止，等于每列一次全表扫描。所以它正是 "Distinct Value Scanning" 设置要关掉的东西。关掉后，列保留行采样的 top-N 值，而不是"什么都得不到"。这种"昂贵步骤可单独降级"的设计，让大库上的编译时间可控。

### 3. 采样熔断器：别在一个死掉的 warehouse 上耗三小时

`_MAX_CONSECUTIVE_SAMPLE_FAILURES = 3` 配一个熔断器 `_sampling_breaker`。注释给了实测账：

> A stalled engine fails every sample the same way and costs the full timeout each time — 86 tables × 120s is nearly three hours spent producing no sample values at all.

所以连续 3 次采样失败后，**本轮剩余所有表都跳过采样**。这是"失败模式识别 + 快速止损"的典型：与其每张表都付一次 120s 超时，不如尽早认定"这个 warehouse 现在答不了采样"。

### 4. 样本值保留原始类型

采样值保持 warehouse 返回的类型（`_json_ready_sample`）：数值列 profile 成 `[10, 20, 30]` 而非 `["10","20","30"]`。因为列的 `sample_values` 以 JSON 持久化，JSON 能区分 `10` 和 `"10"`，读取方就能把"数值列"和"恰好存了数字的文本列"分开。只有需要展示文本的读取方才通过 `stringify_sample_values` 转字符串（第 02 篇讲过的 `utils/sample_values.py`）。

---

## 三、PII fail-safe：读不到标签就什么都不采

`process_table` 一开头对 PII 的处理，是一段"安全优先于功能"的教科书代码：

```python
try:
    pii_columns = pii_column_names(ctx.get("columns", []))
except Exception:
    pii_columns = None
...
if pii_columns is None:
    clear_column_values(table_id, <所有列>)   # 清空已持久化的 profile
```

逻辑是：**被标记 PII 的列永远不采样，其值也永远不进 prompt**。而一旦 PII 标签**读取失败**（`pii_columns is None`），系统的选择不是"假设没有 PII 列继续采"，而是**什么都不采、并把已持久化的 profile 清空**。注释一针见血：

> guessing that no column is PII would move exactly the values this guards.

"猜测某列不是 PII"恰恰会搬动这个机制要保护的那些值。所以宁可这一轮没有采样、本体质量下降，也不冒泄露风险。这个 fail-safe 还贯穿到后面：PII 标签读不到时，连术语的内联嵌入都会跳过（因为嵌入要读 catalog 里的 sample_values）。PII 检测本身的规则+LLM 实现在第 07 篇细讲。

---

## 四、日期格式推断：用"验证"而非"匹配形状"

`semantic/date_format.py` 是每表 Pass 里最"小而美"的一个模块，它解决的问题在 docstring 里说得很清楚：

> `950324` 和 `1995-03-24` 描述同一天，却不存在公共谓词。一个猜错格式的模型会写出**能跑、返回空、看起来却正确**的 SQL。

日期列被刻意排除在"样本值 profiling"之外（因为一个具体日期不携带业务含义），但这在"含义"上成立、在"机制"上不成立——查询必须和**存储的形式**做比较，而 prompt 里没有别的地方说明这个形式是什么。

它的核心手法是**用验证代替形状匹配**：把每个候选格式交给 `datetime.strptime`，**只有能解析全部采样值的候选才被报告**。

```python
matches = [
    (pattern, _narrow_padding(label, seen))
    for pattern, label in _CANDIDATES
    if _parses_all(pattern, seen)      # 必须解析所有样本值
]
```

这带来两个漂亮的性质：

1. **不可能的读法自己会失败**：`13/07/2011` 不可能是"月在前"（没有 13 月），所以 month-first 的候选会被 `_parses_all` 直接淘汰。
2. **样本自相矛盾时保持诚实**：混合列（有的行 `YYYY-MM-DD`、有的 `YYYY/MM/DD`）**不产出任何断言**，而不是产出一个自信的错答案。

还有三处细节体现"给 LLM 看的，不是给解析器看的"：

- **`_INDISTINGUISHABLE`**：当 `DD/MM/YYYY` 和 `MM/DD/YYYY` 都能解析全部样本时，样本确实无法区分二者，此时**返回 None**——"什么都不说，好过让模型把一个抛硬币结果当成事实"。
- **年份守卫 `_YEAR_MIN/MAX = 1900–2099`**：没有它，`201208` 会同时被 `YYYYMM` 和 `YYMMDD` 解析，只有年份检查能挑对。而 `%y`（两位年）豁免，因为两位年不带世纪，Python 的 1969–2068 窗口是唯一可用年份，拒绝它等于直接排除该格式。
- **`_narrow_padding` / `_widen_fraction`**：`strptime` 接受未补零的月日，`4/4/20` 和 `04/04/20` 都能解析成 `%m/%d/%y`；但模型要写的是**对存储字符串的等值谓词**，所以记号必须还原到真实存储的位宽（`4/4/20` 绝不能记成 `04/04/20`）。小数秒同理，按实际存储位宽报告。

最后，`infer_date_format` 返回的是**人类记号 `YYYY-MM-DD` 而非 strptime pattern**——因为读者是"写 SQL 的语言模型，不是解析器"。这个"输出形态服务于消费者"的取舍，贯穿整个项目。

> 【配图位 2】日期格式推断决策：候选格式 → strptime 验证全部样本 → 淘汰不可能读法 → 检查不可区分组 → 位宽/小数秒还原 → 输出人类记号或 None。

---

## 五、外键检测：一次 LLM 调用产出三样东西

`semantic/fk_suggester.py` 的 `suggest_potential_foreign_keys` 用**一次结构化输出调用**同时产出三项：

1. **`fk_suggestions`**：像外键、但既未声明为 FK 也不是主键的列。
2. **`pk_column_names`**：看起来是表自身主键的列（即便没显式声明）。
3. **`is_junction_table` + `junction_table_rationale`**：判定表的"行粒度"。

它的 system prompt 是一份值得学习的"约束式提示词"。几条关键规则：

- **像外键的典型特征**：以 `_id`/`Id` 结尾且有指向另一实体的有意义前缀（`customer_id`），描述里含 "references"/"identifier of"，类型是标识符友好的整数/字符串/UUID。
- **明确排除**：度量、物理尺寸（weight/height/length）、名称标签列（name/title/label）、时间戳、自由文本、flag。
- **junction 表要保守**：只有当"每行代表至少两个实体角色之间的关联"时才设 true；仅有多个外键**不足以**构成 junction；自层级（`id + parent_id` 单角色）、卫星/明细表、查找表、有自身业务身份的事件/交易表都设 false。

真正体现"数据约束模型"的是 **`is_unique` 标记的注入**。profiling 得到的 `is_unique` 会拼进每个候选列的 prompt 行（`[is_unique: false]`），并在 prompt 里明确：

> A column marked `is_unique: false` contains repeated values, so it cannot be the table's own primary key. Never include it in `pk_column_names`.

模型返回后，代码还做了**双重过滤**：`llm_pk_names` 会剔除 `is_unique is False` 的列；`fk_suggestions` 只保留在候选集 `allowed` 里的列名（防止模型幻觉出不存在的列）。此外还有一条**确定性兜底规则**：UUID 类型、不在 PK 里、且 `is_unique is False` 的列，即便 LLM 没提，也会被强制加为外键建议——理由是"几乎肯定引用了另一个实体"。

还有个边界处理：一个"带 payload 的 junction 表"可能**没有外键建议候选**（因为它的键列全都已声明），但只要表宽超过两列，仍需要这次 LLM 调用来做"表粒度判定"，所以 `if not candidates and len(columns) <= 2` 才提前返回空。

---

## 六、junction 标记：LLM 判定 + 结构证据，二者都要

回到 `process_table`，junction 表的落库条件是"三重与"：

```python
if (len(ctx.get("columns", [])) > 2
        and fk_suggestions.is_junction_table
        and len(all_fk_names) >= 2):
    mark_table_as_junction(table_id)
```

注释点明意图：**带 payload 的 junction 比后续桥表 Pass 处理的"纯两键形状"更宽**，所以既要 LLM 的保守判定，也要"至少两个 FK 角色"的结构证据，二者都满足才持久化。这是"不把一个纯 LLM 判断直接落库"的典型防御——用可数的结构事实给模型判断上一道保险。

---

## 七、列描述与术语命名：把宽表和脏输出收敛掉

### 列描述（`deterministic.py`）

`fill_missing_column_descriptions` 只处理"缺描述"的列（`lacks_description`：描述为空，或仅仅是把列名重复了一遍）。生成时有两个工程约束：

```python
_DESCRIPTION_BATCH_SIZE = 15   # 每批 15 列
_DESCRIPTION_MAX_WORKERS = 1   # 并发 worker
```

注释解释：宽表会让模型在单次结构化输出里"每列吐一个 JSON 对象"，大批量会生成过多 token 而超时。所以**分小批 + 并发**，让"一个慢/失败的批次不会抹掉整张表的描述"。

还有个很真实的脏输出处理：prompt 把列标注成 `<name> (<dtype>)`，当列名含空格或括号时，模型有时会把标注**原样回显**成 `column_name`（如 `"Academic Year (TEXT)"`）。`describe_columns` 因此做名字归位——先精确匹配请求的物理名，再退而求其次取"返回串以其开头的最长请求名"。

### 术语命名（`term_extractor.py`）

`extract_term` 的 system prompt 第一原则就是**强烈倾向"一表一术语"**：

> A second Term is warranted ONLY when the table is a true junction between two unrelated entities. Never split a single entity into separate Terms for its core fields versus its metadata/lifecycle/audit fields.

其余规则：术语名要用户友好、带空格（`Purchase Order` 而非 `purchase_orders`）；每个候选列**恰好**分配给一个术语并给出 display_name；不提议 IS_A/PART_OF/ROLE 关系；表名含变体后缀（ARC/ARCHIVE/HIST/STAGING/DELETED/TEMP）时，给每个 display_name 加限定前缀（`ORDERS_HIST → "Historical Total Amount"`）。

模型返回后，`_sanitize_result` 做**确定性净化**：术语名归一化去重、列必须在 `allowed_columns` 内且未被分配过、**任何未分配的列兜底到第一个术语**、若净化后一个术语都没有则用 `_fallback_result`（从表名生成）。这保证了"无论如何，每个非外键列都会落到某个术语下"，不会因模型漏分配而丢列。

同义词抽取是**独立的第二次 LLM 调用**（`_extract_synonyms`），且 prompt 严格限制"只抽描述里**明确写出**的别名（also known as / abbreviated as / 括号里的 BU），绝不推断或猜测"。把"命名"和"抽同义词"拆成两次调用，是为了让每个任务都窄而可控。

还有个国际化细节 `_is_display_label` / `to_term_name`：它们支持**任意文字系统**——`Numéro Client`、`受注`、`고객` 都能通过。注释提到，早期一个 ASCII-only 的正则会把非拉丁名变成 `""`，而**空术语名永远不会被嵌入、因此永远检索不到**。这类"看似小的正则假设导致整类数据静默失踪"的坑，非常值得警惕。

---

## 八、提交与嵌入：加锁做"防碰撞"的名字分配

最后一步 `commit_terms` 在锁（`commit_slot` 或进程级 `term_commit_lock`）内执行，注释说明这是为了**串行化"防碰撞的名字分配 + 存储写入 + VDB 嵌入"**：

```python
persisted = upsert_table_term(proposed_name, ...)
_, term.name = persisted
if term.name != proposed_name:
    logger.info("Qualified colliding Term name %r as %r ...", proposed_name, term.name)
```

`upsert_table_term` 可能给提议名加限定以解决碰撞（不同表提了同名术语），返回**实际持久化的名字**。加锁保证了并发处理多张表时，名字分配不会互相踩踏。写入术语后再 `fetch_terms_and_attributes_for_table` 取回、逐个 `embed_term` 嵌入——嵌入同样受 PII fail-safe 约束（读不到 PII 标签就跳过内联嵌入）。

> 【配图位 3】术语提交的并发控制：多表并行 process_table → commit_slot 串行化名字分配 → upsert（碰撞则加限定）→ merge 列属性 → 嵌入。

---

## 九、本篇复盘：每表 Pass 的坑清单

1. **日期列不做样本 profiling，但必须推断格式**：否则模型会写出"能跑、返回空、看似正确"的 SQL。混合存储格式的列会**故意不产出格式断言**——这不是 bug，是诚实。
2. **`DD/MM` 与 `MM/DD` 不可区分时返回 None**：别指望系统替你猜；这类列的日期过滤需要人工在语义层补充或认证。
3. **Distinct Value Scanning 关掉后稀有枚举值可能缺失**：无界 DISTINCT 探测被关，分类列只保留行采样 top-5，`'Banned'` 这类稀有值可能进不了嵌入描述。大库上权衡性能与质量时要意识到这点。
4. **采样熔断触发后整轮无样本**：连续 3 次失败即放弃本轮采样，术语描述质量会下降。排查"某库本体特别差"时，先看是不是 warehouse 在编译期间不可达。
5. **PII 标签读不到 → 清空所有 profile**：这是有意的 fail-safe，不要误当成"数据丢失 bug"。保证 PII 标签可读，是采样正常的前提。
6. **junction 判定需要结构证据**：只有 LLM 说"是 junction"还不够，必须 ≥2 个 FK 角色且表宽 >2 列。纯两键的桥表由后续跨表 Pass 处理（第 04 篇）。
7. **非拉丁表名的空术语陷阱**：`to_term_name` 已修复为支持任意文字系统且永不返回空名；自定义命名逻辑时务必守住"绝不产出空术语名"这条线，否则该术语永远检索不到。
8. **列描述批次失败只跳过该批**：`_DESCRIPTION_MAX_WORKERS = 1`、每批 15 列，宽表分批是为了防超时；某批失败不会拖垮整表，但也意味着这些列暂时没描述，下轮编译会重试。

---

下一篇（第 04 篇）进入语义编译的**跨表 Pass**：`semantic/compile.py` 如何编排全局、`term_families.py` 如何把"同一 schema 的多份拷贝"归成家族、`semantic_fk.py` 如何用"嵌入检索 + LLM 挑选 + 值确认 + join 验证"四重手段解析语义外键，以及 `bridge_tables.py` 如何借助 RERANK 为桥表 SQL 属性挑选归属术语。
