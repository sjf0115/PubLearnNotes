# Auto Ontology 源码解析 07｜PII 检测与 KumoRFM 预测：两套「特种能力」的工程克制

> 系列第 07 篇。前六篇我们把 Auto Ontology 的主干走完了：元数据怎么摄取进 Catalog（02）、怎么编译成一张张带语义的表（03/04）、Agent 怎么在 ReAct 循环里问数（05）、以及一个问题在真正作答前怎么被「可回答性检查」把关（06）。这一篇转向两个挂在主干旁边的**特种能力**：
>
> - **PII 检测**（`auto_ontology/pii_detection/`）：摄取时给每一列判一次「是不是敏感个人信息」，命中的列在编译期被扣掉样本值、从语义向量库里抹掉——让画像泄露这件事在源头就不可能发生。
> - **KumoRFM 预测**（`auto_ontology/retrieval/kumo/`）：`predict` 工具背后那条 text-to-PQL 管线，把视野里的表构成关系图、让模型写 PQL、调 Universal TFM 的 NIM 出一个「预测答案」。
>
> 这两块看似不相干，但源码里透着同一种气质：**能确定性解决的事绝不交给模型，交给模型的部分也绝不假装它是确定的**。PII 用规则兜住大头、用 LLM 补长尾；预测用静态 lint 和廉价 parse 挡掉坏查询，只把真正跑不出的错交给修复循环。读完这一篇你会看到，所谓「AI 能力」在生产系统里，往往是被大量确定性工程包裹着的一小块。

---

## 一、PII 检测：三层防线，规则永远走在模型前面

PII 检测的入口是 `pii_detection/detector.py` 里的 `PiiDetector.detect`。它的核心哲学写在调度逻辑里——**先规则，规则拿不准才叫模型**。

```python
# pii_detection/detector.py（节选）
def detect(self, column: ColumnInput) -> PiiDecision:
    # 1) 规则优先：确定性、零成本、可解释
    rule_decision = evaluate_rules(column)
    if rule_decision is not None:
        return rule_decision
    # 2) 规则返回 None（拿不准）才交给后端 LLM
    if self._backend is not None:
        try:
            return self._backend.classify(column)
        except Exception:
            logger.exception("PII backend failed; falling back to REVIEW")
    # 3) 连模型都不可用：fail-safe 落到 REVIEW（人工复核），绝不默认放行
    return PiiDecision(status=PiiStatus.REVIEW, ...)
```

这三层不是随意的顺序，而是三种成本/确定性组合的排序：

| 层级 | 手段 | 成本 | 确定性 | 触发条件 |
| --- | --- | --- | --- | --- |
| 第一层 | `evaluate_rules` 正则+上下文 | 几乎为零 | 高（confidence 0.9~0.99） | 任何列都先过 |
| 第二层 | LLM 分类器 `LlmPiiClassifier` | 一次模型调用 | 中（保守策略） | 仅规则返回 `None` |
| 第三层 | fallback → `REVIEW` | 零 | —— | 后端异常/未配置 |

### 1.1 规则层：直接 PII、条件 PII、非 PII 三本账

`pii_detection/rules.py` 把规则分成三类，这是整个 PII 判定里最值得细看的地方，因为它把「列名语义」和「所在表语义」拆开了。

- **`DIRECT_PII_PATTERNS`**（confidence 0.99）：命中即判 PII，不看表。`ssn`、`passport`、`email`、`phone`、`dob`、`payment_card`、`banking`、`credential`、`biometric`、`online_identifier`……这些列名一旦出现，无论在哪张表里都是敏感的。
- **`CONDITIONAL_PII_PATTERNS`**：命中还**不够**，要结合表名上下文才敢下结论。比如 `person_name`、`postal_address`、`personal_attribute`、`financial`、`identifier` 这几类——同样叫 `name` 的列，在 `PERSON` 表里是人名（PII），在 `PRODUCT` 表里是商品名（非 PII）。规则用 `PERSON_TABLE` / `NON_PERSON_TABLE` 两个表名模式来消歧：
  - 条件模式命中 + 表像 person 表 → `PII`（confidence 0.94）
  - 条件模式命中 + 表像非 person 表 → `NOT_PII`（confidence 0.90）
- **`NON_PII_COLUMN_PATTERN`**（confidence 0.96）：明确「长这样一定不是」的白名单，如 product name、account type 等，避免把业务列误伤。

`evaluate_rules` 的返回值语义很关键：**返回一个 `PiiDecision` 表示规则已定论；返回 `None` 表示「我不知道，你去问模型」**。空列名直接 `REVIEW`，非 PII 白名单直接放行，直接 PII 直接拦，条件 PII 结合表名判——只有当三类模式都不匹配时，才把球踢给 LLM。

> 【配图位 1】PII 三层判定流程图：一列元数据进入 → 规则层三本账（直接 PII / 条件 PII×表上下文 / 非 PII 白名单）分流 → 拿不准才落 LLM → LLM 不可用则 REVIEW。用「闸门」视觉隐喻，强调规则走在模型前。

### 1.2 LLM 层：保守到「不确定即算 PII」

`LlmPiiClassifier` 只在规则拿不准时被调用，`temperature=0.0`、`max_tokens=300`。它的 SYSTEM_PROMPT 里藏着一条非常重要的产品立场：**宁可错杀，不可放过**。

- 模型输出三态：`PII` / `NOT_PII` / `REVIEW`。
- 但源码把 `REVIEW` 一律**升格为 `PII`，confidence 拉满 1.0**——也就是说，模型但凡犹豫，就当敏感处理。
- 判成 `PII` 却没给 category 时，兜底填 `"other"`，保证下游标签体系不出现空洞。

这套「保守策略」配合 SYSTEM_PROMPT 里那句 `never hidden reasoning`（不要输出隐藏推理，直接给结论），本质是把召回率置于精确率之上：漏判一个敏感列的代价（数据泄露）远高于误判一个业务列（多扣一点样本值）。

### 1.3 只看元数据，不看样本值

`pii_detection/models.py` 里的 `ColumnInput` 只有三个字段：

```python
@dataclass
class ColumnInput:
    column_name: str
    table_name: str
    description: str | None
```

**没有样本值**。这是一个刻意的隐私设计：判定一列是否敏感，本身不应该去读它的真实数据。判定所依据的，是列名、表名、以及 Catalog 里那段编译期生成的描述——全是元数据。`PiiDecision` 上挂了两个便捷属性：`is_pii`（是否命中）和 `should_auto_tag`（confidence ≥ 阈值才自动打标）。

### 1.4 服务层：分批、容错、幂等传播

`pii_detection/service.py` 把「检测」变成「检测并打标」的生产流程，几个阈值和容错点是踩坑重灾区：

- **`AUTO_TAG_THRESHOLD = 0.9`**：只有 confidence ≥ 0.9 的判定才会自动打上 `PII_TAG_NAME` 标签，低于此的落 `REVIEW` 等人工。
- **分批 + 部分失败保护**：`detect_and_tag_pii` 按 `PII_COLUMN_BATCH` 分批处理，已经 `pii_processed` 的列跳过。**关键容错**：如果第 3 批失败，前 2 批已打好的标记会保留，不会因为一次异常把整轮成果回滚。
- **`source != "fallback"` 才算 processed**：走 fallback（REVIEW）兜底的列不标记为「已处理」，下次还会重试——因为它从没被真正判定过。
- **`propagate_pii_to_attributes`：把列级标签传播到语义属性**。这一步要在**检测之后、编译之后各跑一次**：
  - `ColumnAttribute`：它对应的物理列被 tag，则该属性也 tag。
  - `SqlAttribute`：它的 SQL 表达式**读到了**被 tag 的列，则该属性也 tag。
  - 幂等设计，重复跑不会出问题。

`ingestion_service/pii.py` 则包了一层「不许连累主流程」的保护：`run_pii_propagation` 吞掉异常，`run_pii_withholding` 独立执行。**PII 环节失败绝不能把 ingest 或 compilation 标记为失败**——这是把「隐私增强」定位成旁路能力而非主链依赖的直接体现。

> 【配图位 2】PII 传播链：物理列打标 → ColumnAttribute 继承 → SqlAttribute（SQL 读到敏感列即继承）→ 语义向量库扣值。强调「检测后 + 编译后各跑一次」的时序。

---

## 二、PII 值扣留：从 Catalog 清值，从向量库抹除

判出敏感只是第一步，真正防止泄露的是 `semantic/pii_values.py` 的 `withhold_pii_column_values`。它做两件事，顺序有讲究：

1. **先清 Catalog 里的样本值**：被 tag 的列，其存储在 Catalog 中的样例值被抹掉（打上 `SAMPLE_VALUES_MARKER`），这样任何走 Catalog 的检索、任何喂给模型的上下文里都不会再出现这些真实值。
2. **再处理语义向量库（VDB）**：删除/重嵌那些包含敏感值的向量。

这里有一条极其重要的原则，源码注释写得很直白：**陈旧的向量无论能否成功重嵌，都必须删除**。

```python
# semantic/pii_values.py（要点）
# 删除向量不需要 embedding endpoint；
# 只要把它从可检索集合里拿掉，就不会在搜索里泄露。
# 重嵌是「尽力而为」的补充（per table），失败也不影响「已删除=不泄露」这个结论。
```

为什么删除优先于重嵌？因为**删除不依赖任何外部服务**（不需要 embedding endpoint 在线），而「缺失于搜索结果」本身就是不泄露。重嵌只是为了让语义层在脱敏后仍尽量可用，属于 best-effort 的锦上添花。这个「先保证安全、再追求可用」的次序，是整段代码的灵魂。

`pii_values.py` 还能作为 `__main__` 独立跑，用于对历史数据做 backfill 扣留——这在「先上线、后补 PII 策略」的真实项目里非常实用。

---

## 三、KumoRFM 预测：text-to-PQL 是 text-to-SQL 的孪生兄弟

从这一节起进入 `retrieval/kumo/`。`pql_gen.py` 开头的 docstring 一句话点明了它的定位：

> *"Text to PQL pipeline (the twin of `sql_gen`): retrieve, generate, validate, predict, repair."*

也就是说，预测管线和我们在第 05 篇拆过的 SQL 生成管线是**同构**的：检索样例 → 生成查询 → 校验 → 执行 → 修复。差别只在两点：

1. 模型除了吐一段 **PQL**，还可以额外吐一段 **entity-selection SQL**（只读），用来圈定「给哪些实体打分」——即 D4 模式：`SQL 预筛 → 实体 ID 列表 → predict(indices=...)`。
2. 校验用的是**廉价的图 parse**（`KumoModel.validate_pql` → `parse_query`，不做推理），它的报错就是修复信号；真正出答案的是 `predict()`。

### 3.1 四步管线：predictor.py 的骨架

`predictor.py` 的模块 docstring 把整条链拆成四步，非常清晰：

```
1. 把每张 relevant 表加载成有界的 DataFrame 样本
2. 构建关系图 Graph（元数据 + 推断的连边）+ 同一批 frame 的 DuckDB 镜像
   （镜像是为了让 entity-selection SQL 能解析）
3. 跑 generate_pql：LLM 写 PQL → 静态 lint + 廉价 parse 校验 →
   entity-selection SQL 圈定实体 → KumoRFM 预测 → 完整修复循环
4. 把结果格式化成标准 response dict
```

贯穿始终的一句话是：**Everything is bounded and defensive**——任何失败都返回一个和 SQL 路径同形状的优雅 response dict，聊天永不硬报错。

入口有两个：`build_prediction_context`（构图，可缓存）和 `run_prediction`（生成+预测+格式化）。第 05 篇里 `predict` 工具正是先调前者拿到 `PredictionContext`，再调后者。

### 3.2 有界加载：拒绝，而不是悄悄截断

`_load_relevant_frames` 只加载候选准备阶段已认定 relevant 的表（**不做全 Catalog 扫描**），每张表按 `database_name` 找对应 connector。这里有两个设计点值得停下来看：

**其一，投影优先，但不猜。** `_projection` 只读 Catalog 认识的列——因为图是从 Catalog 已知的列构建的，一个 Catalog 里没有的列，无论读不读对模型都是隐形的，读它纯属浪费内存和仓库时间。但当 Catalog 没列出列名时，它**回退到 `SELECT *` 而不是瞎猜**：漏掉一个图需要的列会构出一张不同的图，那比多读几列糟糕得多。

**其二，读失败 = `TableUnavailable`，且区别于「空表」。**

```python
# predictor.py（要点）
class TableUnavailable(RefusedForCapacity):
    """一张问题需要的表读不到。
    与「读回来是空的」不同——空是一个答案；
    读失败会让图缺一张问题所锚定的表，
    基于剩余表做出的预测会「回答一个更窄的问题却不说明」。
    """
```

于是读失败被抛成 `TableUnavailable`，明确拒绝；而读到 0 行只是 `continue`（这张表不进图，但那是一个合法的事实）。**「答不了」和「答案是空」被严格区分**，这是预测可信度的底线。

### 3.3 Budget：三条硬上限 + 「拒绝而非截断」的哲学

`kumo/budget.py` 定义了构图阶段的资源闸：

- `max_tables = KUMO_MAX_TABLES`（默认 20）
- `max_bytes = KUMO_MAX_BYTES`（默认 2GB）
- `max_seconds = KUMO_MAX_BUILD_SECONDS`（默认 300）

超限抛 `BudgetExceeded` / `RefusedForCapacity`。`Spend.check_deadline` 在**阶段之间**检查（读表、声明主键、建图、建模），`add_table` 在**读完一张表后按实际字节测量**再累加。

最能体现设计立场的一行注释是：**`KUMO_MAX_ROWS_PER_TABLE` 故意不设默认值**。也就是说，行数截断被有意留空——因为按行数截断会「悄悄改变数据的统计形状」，让预测在一个被裁剪的样本上得出看似完整的结论。Budget 的态度是：**要么在预算内完整构图，要么直接拒绝并说明，绝不做「截断到能跑」这种会把错误藏起来的事**。这和 3.2 里 `TableUnavailable` 的精神一脉相承。

> 【配图位 3】KumoRFM 构图预算闸：relevant 表 → 逐表加载（check_deadline + add_table 测字节）→ 三道上限（表数/字节/秒）任一超限即「拒绝并说明」，而非截断。用「预算表 + 拒绝印章」视觉。

### 3.4 连边：Catalog join 优先，启发式推断兜底

图建好之后要连边（关系）。`_build_context_within_budget` 的次序是：

1. `rfm.Graph.from_data(frames, edges=[], infer_metadata=True)`——**传空的 edges 列表来抑制 LocalGraph 的自动关系推断**，好让 Catalog 的 join path 优先，避免同一条连边被推断两次。
2. `_declare_primary_keys`——在任何连边之前先声明主键。**因为一条边是朝向主键定向的，一张主键推断失败的表根本无法参与任何关系。** 元数据推断在「多个 ID 列且没有一列像表名」时会一个键都不选，也从不推断复合键；所以这里用 Catalog 记录的 `pk` 显式声明，复合键声明成 tuple。只声明 Catalog 确实记录、且列确实存在于 frame 中的键。
3. `_apply_join_paths(graph, join_paths)`——用 text-to-SQL state 里的 `attribute_join_paths` 连边：每条 join path 里跨表的相邻列就是语义外键，主键那一侧成为 KumoRFM 的 destination，另一侧成为 foreign key。映射不干净的（未知表/列、两侧都不是主键、键 dtype 不兼容）跳过。
4. **只有当 Catalog 一条可用 join path 都没有时**，才 `graph.infer_links()` 用 KumoRFM 自己的启发式推断，随后 `_deduplicate_inferred_links` 去重（同一对表若推断出多条歧义边，只保留一条，其余 `unlink` 并记日志）。

`_entity_ids` 再把每张表加载到的行身份抽出来（单列键取裸值，复合键一行一个 tuple），供后面 `predict(indices=...)` 圈定范围。

### 3.5 合成键：绝不能泄露给模型的 `__kumo_key`

`kumo_model.py` 里的 `is_synthetic_key` 处理一个隐蔽的坑：当你声明 `primary_key = ('Customer ID', 'REGION')` 这样的复合键时，KumoRFM 会在关系两端各加一个哈希出来的 `__kumo_key_*` 代理列，并用它来表达这条边。

**这个代理列不对应任何仓库里的真实列**，所以它绝不能出现在：给 LLM 读的 DDL、entity-selection SQL、种子值里。`key_columns` 负责把复合键还原成它的真实列，`build_graph_context` 在生成 `graph_ddl` / `edges` / `col_stypes` / `time_columns` 时全程过滤掉合成列——复合键以它的真实列呈现，代理列隐身。

---

## 四、generate_pql：静态 lint、廉价 parse、修复循环与「该停就停」

`pql_gen.py` 的 `generate_pql` 是预测的大脑。它是一个最多 `max_tries=5` 次的循环，最后一次可切到 `escalation_llm`（更强的模型，D11 设计）。

### 4.1 两道校验，一静一廉

每次模型吐出 PQL，先做**静态 lint** `validate_pql_static`，再做**廉价 parse** `kumo_model.validate_pql`：

- **静态 lint（本地正则+图信息，零请求）**：在真正调用后端之前，抓住一批「已知坏形状」。它专门收集了 ERP 压力测试里反复出现的失败族：
  1. PQL 里混进了 SQL 子查询（一个多余的 `SELECT`）——报错并教模型「用图的外键隐式关联，把实体筛选 SQL 放到单独的 ```sql 块里」。
  2. 用了 `CURRENT_TIMESTAMP` 之类的 SQL 时间函数——PQL 的预测窗口是 `(start, end, unit)` 参数，日期筛选应放进 entity-selection SQL。
  3. `RANK TOP` 位置错了——它必须紧跟 target、在 `FOR EACH` 之前。
  4. 聚合的 `WHERE` 里引用了别的表——聚合内只能过滤被聚合的事件表本身。
  5. **聚合的事件表对预测实体没有直接外键**（当 `edges` 提供时）——KumoRFM 不会在聚合内部走多跳路径（如 `po_receipts → purchase_orders → suppliers`），会以一句含义不清的 "Missing foreign key" 拒绝。lint 在这里提前抓住，并**点名那些确实直连实体的表**（通常是 rollup 汇总表），让修复能落到合法形状上。
  6. 对声明为非序数（categorical）的列用了 `>`/`<` 比较（当 `col_stypes` 提供时）——提示改用 `=`/`!=` 或换数值列。

  这些都抛 `PqlStaticError`（一个 `ValueError`），从而**汇入既有修复循环当作 `prev_error`**。

- **廉价 parse（`validate_pql` → `parse_query_locally`）**：在本地对图定义解析 PQL，不做推理、不发请求，它的报错同样作为修复信号。

静态 lint 的价值在于：它把「后端会以一句模糊错误拒绝」的情况，翻译成「一句可操作、指名道姓的修复指令」，大大提高了修复循环一次命中的概率。

### 4.2 圈定实体与「population 过大即拒绝」

校验通过后，`_resolve_indices` 结合 entity-selection SQL 和 `available_entity_ids` 算出要打分的 `indices` 和总 `population`。这里有个和 Budget 呼应的拒绝逻辑：

```python
if whole_population and population > entity_cap:
    raise PqlPopulationTooLargeError(_population_refusal(pql, population, entity_cap))
```

`PqlPopulationTooLargeError` 明确区别于「修复循环能修的查询」——**没有任何 PQL 重写能让 population 变小**，所以它直接冒泡给提问者，不重试。`_population_refusal` 的措辞也讲究：它会说清「问了什么、要花多少、该改问什么」，并解释为什么宁可拒绝也不四舍五入——**在一个切片上算出的总数、却当成全体总数呈现，是一种读者看不出来的错误**。

### 4.3 预测执行：分级退避，而不是无脑重试

真正调后端预测时，`_predict_in_batches` + `_predict_with_retry` + `_NeighbourhoodMemo` 组成一套精细的容错：

- **`_predict_with_retry`**：只在 `validate_pql` 已通过之后用，所以此时的失败是**执行错误**而非查询错误。瞬态/容量类错误按原样重试同一条查询（不丢弃一条合法查询），退避 `backoff * (i+1)`。
- **邻域分级退避**：`_CONTEXT_BACKOFF_NEIGHBORS = (None, [24,24], [16,16], [8,8])`。先在全邻域（SDK 默认，精度最高）重试 `_FULL_NEIGHBORHOOD_RETRIES = 1` 次扛过单次瞬态抖动；仍不行就**逐级缩小感受野**，用更小的上下文躲开持续的 GPU/容量故障。`_NeighbourhoodMemo` 记住「本次运行里已经证明太大的阶梯」，因为 SDK 的尺寸拒绝在给定图和邻域下是**确定性**的，没必要重走。
- **超 cap 透明分批**：`KumoModel.predict` 在 `indices` 超过 `_PREDICT_CAP`（1000，链接预测是 `_LINK_PREDICT_CAP`=200）时自动切 batch 模式，对上层透明。

### 4.4 该停就停：区分「能修的查询」和「修不了的事实」

修复循环末尾的一串 `break` 是这段代码最见功力的地方——它精确区分了「重写 PQL 有可能修好」和「重写也没用」两类错误：

| 错误类型 | 判定函数 | 处理 |
| --- | --- | --- |
| population 过大 | `PqlPopulationTooLargeError` | `break`，冒泡给提问者 |
| group_by 用法错 | `PqlGroupByError` | `break`，直接给可操作信息 |
| 不支持的形状/设备断言 | `_is_unsupported_shape_error` | `break`，不重新生成 |
| 上下文/GPU 容量 | `_is_context_capacity_error` | `break`，重写也没用（是数据/图太大） |
| 空实体集 | `_is_empty_context_error` | `break`，友好提示 |
| 后端瞬态故障（如裸 HTTP 500） | `_is_transient_exec_error` | `break`，predict 路径已重试过，LLM 只会生成同样的语句 |

只有**不属于以上任何一类**的普通失败，才会把 `(prev_pql, prev_error)` 喂回下一轮让模型重写。这个设计的核心洞察是：**不要把宝贵的重试预算浪费在一个「再怎么写都修不好」的故障上**——那既拖慢响应，又毫无意义。

还有个细节体现经验积累：`_is_existence_count_pql` 专门识别 `COUNT(<child>.*)` 这种「父→直接子存在性计数、无区分性过滤」的退化形状——KumoRFM 在它上面是**确定性**地 device-side assert 的，所以一旦断言就是形状问题，必须快速失败；而其他形状的断言（如大 SUM 聚合）多半是**间歇性** CUDA 故障，应该重试。同一个「断言」，因形状不同而命运相反。

> 【配图位 4】generate_pql 修复循环状态机：生成 PQL → 静态 lint → 廉价 parse → 圈定实体 → 分批预测（邻域退避）→ 成功返回；失败分流为「可修（喂回重写）」与「不可修（六类 break 直接停）」两条路。

### 4.5 结果格式化：诚实呈现「打了多少分」

`predictor.py` 的 `_format_result` 把 `PqlGenerationResult` 整形成和 SQL 路径同形状的 dict（`response` / `sql_code` / `sql_columns` / `sql_response_from_db`）。它在文案上同样诚实：

- 若发生截断且 `population > num_entities`，会明说「KumoRFM 只给 N 个中的 M 个打了分，这些结果只覆盖被打分的那些，不是全体」。
- `_json_safe` 把 pandas `Timestamp`、numpy 标量、`NaN/NaT` 转成 JSON 可序列化的值——预测结果里全是这类非原生类型，不做这层转换 `json.dumps` 会直接炸。

---

## 五、两套能力的共同底色

把 PII 和 KumoRFM 放在一起看，会发现它们是同一种工程哲学的两个投影：

- **确定性优先**：PII 先规则后模型；预测先静态 lint + 廉价 parse 后真跑。能用零成本、可解释的手段解决的，绝不惊动模型或后端。
- **保守 fail-safe**：PII 模型犹豫即判敏感、后端不可用即 REVIEW；预测读表失败即拒绝、population 过大即拒绝、图缺表即拒绝。**宁可说「我不确定/我答不了」，也不给一个看起来完整实则错误的答案。**
- **旁路不连累主干**：PII 环节失败不标记 ingest/compilation 失败；预测失败返回优雅 dict，聊天不硬报错。特种能力永远是增强，不是依赖。
- **区分「能修」与「修不了」**：PII 的 fallback 列不标记 processed（下次重试），预测的六类 break 直接停（不浪费重试）。两者都在精细地管理「什么值得再试一次」。

---

## 六、本篇复盘：坑清单

1. **PII 判定别去读样本值。** `ColumnInput` 只有列名/表名/描述——判定敏感这件事本身若读了真实数据，就等于在检测环节先泄露了一次。坚持 metadata-only。
2. **规则的 `None` 不是「非 PII」，是「我不知道」。** `evaluate_rules` 返回 `None` 才交给 LLM；把 `None` 当放行会让长尾敏感列全部漏网。
3. **条件 PII 必须结合表名。** 同名的 `name` 列在 `PERSON` 和 `PRODUCT` 表里结论相反，只靠列名正则一定会误判，`PERSON_TABLE`/`NON_PERSON_TABLE` 消歧不能省。
4. **LLM 的 `REVIEW` 要升格为 `PII`。** 保守策略是刻意的：漏判代价（泄露）远高于误判代价（多扣点样本值），别让模型的犹豫变成放行。
5. **PII 传播要跑两次。** `propagate_pii_to_attributes` 需在检测后、编译后各跑一次，否则编译期新生成的 `SqlAttribute` 不会继承敏感标签。它是幂等的，多跑无害。
6. **扣值时删除向量优先于重嵌。** 删除不依赖 embedding endpoint，「缺失于搜索」即不泄露；重嵌是 best-effort，失败也不能让陈旧敏感向量留在库里。
7. **预测里「读失败」≠「空表」。** 前者抛 `TableUnavailable` 拒绝，后者是合法答案。混为一谈会让缺表的预测「回答更窄的问题却不说明」。
8. **别默认设 `KUMO_MAX_ROWS_PER_TABLE`。** 行数截断会悄悄改变统计形状，Budget 的立场是「拒绝而非截断」——要设也得清楚你在拿数据完整性换可跑性。
9. **复合主键要在连边前显式声明。** 元数据推断从不推断复合键，一张 `('Customer ID','REGION')` 的表若不声明就 reach KumoRFM，会丢掉所有边、无法作为预测实体。同时严防 `__kumo_key` 合成列泄露进 DDL/SQL。
10. **静态 lint 的错误信息要「指名道姓」。** 把后端模糊的 "Missing foreign key" 翻译成「这些表才直连实体，换成 rollup 表」，修复循环一次命中的概率天差地别。
11. **修复循环要认得「修不了的错」。** population 过大、GPU 容量、后端裸 500、退化 COUNT 断言——这六类直接 `break`，别把 `max_tries` 浪费在重写也改不了事实上。
12. **结果文案要诚实报「打了多少分」。** 截断时必须说明「只覆盖被打分的那些」，且 `_json_safe` 转换不能省，否则 Timestamp/numpy 标量会让 `json.dumps` 直接崩。

---

> **下一篇预告（第 08 篇）**：至此，Auto Ontology 的内部能力全部拆完。第 08 篇把镜头转向**对外**——`server/` 如何把这些能力暴露成一组 REST 接口、如何用 `x-auto-ontology-user-id` 头划定信任边界，以及它如何与 **Apache Ossie**（语义模型交换的开放标准）互操作：怎样把编译出的本体导出成 Ossie 语义模型、又怎样从 Ossie 反向摄取，让 Auto Ontology 成为开放语义生态里的一环，而不是一座孤岛。
