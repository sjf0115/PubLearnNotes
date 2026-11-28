# Auto Ontology 源码解析 06｜可回答性检查与实体覆盖：在动手之前先算一笔"能不能答"的账

> 系列第 6 篇。第 05 篇的 ReAct Agent 是"重炮"——它会搜、会跑、会改，直到把问题答出来或耗尽预算。但很多时候，我们只想**快速、廉价、可复现地**知道一件事：**这个问题，用现有的语义层到底能不能答？** 哪些业务概念在数据里找得到、哪些找不到？这就是 `retrieval/entity_coverage/` 这条独立管线的职责。它对外是一个 `/question-entity-coverage` 接口，对内是一条"**抽实体 → 检索候选 → 确定性打分**"的三步流水线，最后吐出一个 0–1 的覆盖率分数和一份排好序的候选清单。这一篇就拆开看：它为什么把"判分"这一步做成纯确定性的，以及它和 ReAct 共用了哪些零件。

---

## 一、定位：一把"轻量预判"的尺子，而非答题机

`server/metadata/service.py` 的 docstring 一句话定了性：

> ``entity_coverage`` runs a fast pipeline that extracts entities, retrieves semantic candidates, and returns a deterministic coverage grade.

注意三个词：**fast（快）、deterministic（确定性）、grade（评分）**。它和 ReAct 的根本区别在于——**ReAct 要"答"，它只"评"**。它的产物是 `EntityCoverageResponse`（`models.py`）：

```python
class EntityCoverageResponse(BaseModel):
    coverage: float = Field(..., ge=0.0, le=1.0)   # 0–1 覆盖率
    candidates: list[dict[str, Any]]               # 排好序的候选
    uncovered_entities: list[str] | None = None    # 可选：没被覆盖的实体
```

典型用途是"提问前的可回答性体检"：前端在用户正式发问前，先拿这个问题打一次分，覆盖率太低就提示"这个数据里可能没有你要的东西"，避免白白跑一轮昂贵的 ReAct。`coverage` 是个可以直接卡阈值的数，`uncovered_entities` 则能告诉用户**具体缺哪个概念**。

管线本身极小（`pipeline.py`）：

```python
def create_steps():
    return [
        agent_wrapper(QuestionExtractionAgent(include_subject=False)),
        agent_wrapper(CandidateRetrievalAgent()),
        agent_wrapper(CoverageGradeAgent()),
    ]
```

三步顺序跑，每步的输出覆盖 state 的同名顶层键。值得注意的是**第一步用了 `include_subject=False` 的"精简模式"**——这是 entity_coverage 和 text-to-sql 共用 `QuestionExtractionAgent` 的关键开关，下面细讲。

> 【配图位 1】entity_coverage 三步管线：抽实体（REASONING，1 次 LLM）→ 检索候选（EMBED 搜 + REASONING 意图过滤）→ 确定性打分（0 次 LLM），输出 coverage + ranked candidates。

---

## 二、第一步：抽实体——一次 LLM 调用干两件事

`QuestionExtractionAgent`（`agents/question_extraction.py`）的 docstring 是"combined question sanitization + entity extraction (single LLM call)"——**净化问题和抽实体合并成一次结构化 LLM 调用**，省一次往返。它有个双重身份：

- **full 模式**（`include_subject=True`，text-to-sql 用）：产出 `QuestionExtractionModel`——`sanitized_question` + `required_entity_name` + `subject`（问题主体）+ `used_glossary_names`（用了哪些术语表条目）。
- **lite 模式**（`include_subject=False`，entity_coverage 用）：产出 `QuestionExtractionLiteModel`——**只要前两个字段**。docstring 说明："不向 LLM 要 subject 或 used_glossary_names；但术语表仍会注入用于净化。"

为什么 entity_coverage 不需要 subject？因为它只关心"问题里提到的每个实体能不能被覆盖"，不需要"问题的唯一主体是谁"。**少要一个字段 = 少一份 LLM 出错的可能 + 更短的 prompt**。

实体抽取的规则（`models.py` 的 Field description）很讲究，直接决定覆盖率算得准不准：

> 抽取"已完成净化的问题里"指向数据库实体的概念，**不要从 supporting context 里抽**。当几个词描述的是单个可过滤项时，**保留成一个短语而非拆开**。**保留品牌名、产品名、描述性的命名常量；省略数字字面量、日期和基于数字的阈值。**

最后这句是关键：**`"销售额超过 100 万的 2023 年订单"` 里，实体是"销售额""订单"，而不是"100 万""2023"**——因为数字和日期是过滤值，不是需要在语义层里找到对应列的"概念"。把它们抽成实体会让覆盖率虚低。

### 一层厚厚的 fail-safe

这个 agent 的健壮性设计值得学：**任何一步出问题都退回"用原问题兜底"，绝不让管线崩**。

- LLM 返回 `None` → `normalized_question` 用原问题、`entities` 用 `[原问题]`。
- `sanitized_question` 为空 → 用原问题。
- `required_entity_name` 为空 → `entities` 用 `[sanitized]`。
- 整个调用抛异常 → 同样退回原问题。

也就是说，**最坏情况下覆盖率会基于"整个问题当一个实体"来算**——虽然不精确，但不会返回 500。这种"宁可降级也不崩"的取向，和前面几篇 PII fail-safe、采样熔断器一脉相承。

---

## 三、第二步：检索候选——两个 VDB 一起搜，再让 LLM 过滤意图

`CandidateRetrievalAgent`（`text_to_sql/agents/candidates_retrieval.py`，732 行）是这条管线里**唯一同时用 EMBED 和 REASONING 两个模型角色**的一步。它的职责（docstring）：搜语义 VDB 找 ColumnAttribute / CustomAnalysis / SqlAttribute / 一个 subject Term 候选，**对每个实体的原始命中用 LLM 做意图过滤**，跨实体去重后存进 path_state。

### 并行扇出的搜索任务

它把要搜的东西拼成一个 `search_tasks` 列表，用线程池**并行搜**（`max_workers=len(search_tasks)`）：

| 任务 | 搜什么 | 用什么文本 | top-k |
| --- | --- | --- | --- |
| `custom` | CustomAnalysis | 整个问题 | 3 |
| `sql_attr` | SqlAttribute | 整个问题 | 3 |
| `evidence_col_attr` | ColumnAttribute | evidence 全文（有才搜） | 3 |
| `col_attr:{entity}` | ColumnAttribute | **每个实体各搜一次** | 2 |
| `subject_term` | Term | subject（full 模式才有） | 1 |

两个细节：

1. **`has_custom = custom_analysis_exists(target_db)` 先探一下**——这个库根本没有 CustomAnalysis 节点就跳过那次 VDB 搜索，不做无用功。
2. **每个 ColumnAttribute 命中都被打上 `query_entity` 标记**（`tagged["query_entity"] = entity`）。这个标记是第三步算覆盖率的命脉——它记录了"这个命中是被哪个实体搜出来的"。

### 没指定库时，自动选一个"覆盖最多实体"的库

当 `target_db` 为空（多库部署、用户没点名），`_select_candidate_database` 会**自动选库**。排序键是个四级元组：

```python
selected_database = min(stats, key=lambda db: (
    -len(stats[db]["entities"]),   # 1. 覆盖的不同实体数（越多越好）
    -stats[db]["hit_count"],       # 2. 总命中数
    stats[db]["score_total"],      # 3. 累计语义距离（越小越好）
    db,                            # 4. 库名（确定性打破平局）
))
```

选完库后，**把不属于这个库的命中全部丢掉**（`_filter_hits_to_database`），再对"在新库里仍没覆盖到的实体"做一次 **backfill 补搜**。docstring 之外有段注释点明了为什么必须锁定单库：**否则候选准备阶段会再次搜所有库，可能把"没有任何单个连接器能同时查的表"拼到一起**——这是个会产出"看似合理却跑不通的查询"的隐患。

### LLM 意图过滤：一次还是两次，取决于命中内容

原始 VDB 命中是"按相似度"召回的，难免混进"语义相近但意图不符"的噪声。所以有一道 **LLM 意图过滤**：

```python
if _all_bridge_sourced(all_sql_attr_hits):
    # 全是桥表 join 这种结构性命中，没什么意图可判，
    # 只跑（更便宜的）单列表过滤 custom analyses，整个跳过 combined LLM 调用
    all_custom_hits = _llm_filter_candidates(llm, question, all_custom_hits, "custom analyses")
else:
    all_custom_hits, all_sql_attr_hits = _llm_filter_both(llm, question, all_custom_hits, all_sql_attr_hits)
```

这里有个**省钱的巧思**：当所有 SqlAttribute 命中都来自桥表（`SQL_ATTR_SOURCE_BRIDGE`，第 04 篇讲过的纯 FK 桥表 join 指标），它们是结构性的、没有"意图"可判，于是**把 custom 和 sql_attr 合并成一次 LLM 调用的优化被进一步降级成"只过滤 custom"**，省掉一次模型往返。过滤 prompt（`_CANDIDATE_FILTER_PROMPT`）要求"只保留能对回答问题有意义贡献的候选，删掉与问题没有共同领域/想法/意图的"，**LLM 失败时退回保留原列表**（宁可多留不可错删）。

### 去重时保留"所有搜到它的实体"

`_dedupe_best_score` 按 id 去重、保留分数最低（最好）的那个命中。但有个为覆盖率服务的细节：**当一个命中带 `query_entity` 时，把所有搜到同一个 id 的实体累积进 `query_entities`**——这样一个列属性即使被多个实体搜到，去重后仍记得"它覆盖了哪几个实体"，**per-entity 的覆盖信息不会因去重而丢失**。

---

## 四、第三步：确定性打分——这一步一次 LLM 都不调

`CoverageGradeAgent`（`agents/coverage.py`）的 docstring 把它的性格写得很清楚：**"Deterministic coverage grade: distance filter, the store enrich, 1/n entity coverage."** 整步**没有任何模型调用**，全是可复现的算术。这正是把它单独拆成一步的意义：**判分必须确定、可复现、能当阈值门**，否则"能不能答"这件事本身就不可信了。

它做四件事：

### 1. 距离过滤

```python
col_hits = _filter_by_distance(retrieved_column_attributes, max_distance)
```

`max_distance` 默认 `DEFAULT_MAX_DISTANCE = 0.75`（语义距离，越小越相似）。**超过这个距离的命中一律不算数**——一个"勉强沾边"的候选不该被当成"覆盖"。三类命中（column/sql/custom）都过这道闸。

### 2. 算覆盖率：覆盖实体数 / 总实体数

```python
def _compute_coverage(entities, col_attr_hits):
    if not entities:
        return 0.0
    return len(_covered_entities(entities, col_attr_hits)) / len(entities)
```

**关键设计：覆盖率只看 ColumnAttribute 命中**，不看 SqlAttribute 或 CustomAnalysis。为什么？回到第 05 篇 retrieve 的那句注释——**"列是写查询的原料"**。一个业务实体要"可答"，本质上要求"语义层里有一列能代表它"。SQL 属性和自定义分析是"加分项"（能丰富回答），但**不是"这个概念存在与否"的判据**。`_covered_entities` 把每个 ColumnAttribute 命中的 `query_entities` 摊开，再和抽取出的实体求交集。

### 3. enrich：回库里补全候选的可读信息

打分用的命中只有 id 和 score，展示给用户得有名有姓。所以三个 `_enrich_*` 函数分别回 store 查：ColumnAttribute 补 `attr_name`/`term_name`（`fetch_attr_column_contexts`）、SqlAttribute 补名字和所属术语（`fetch_sql_attributes_with_sql`）、CustomAnalysis 补名字（`fetch_custom_analyses_with_sql`）。**这是"向量库只管召回、关系库管详情"的分工**——和前几篇"嵌入落 pgvector、实体落 Postgres"的架构一致。

### 4. 排序、收敛、可选输出未覆盖实体

候选按 score 升序排（`_rank_candidates`，缺失分数当最差），收敛成精简的 `{label, attribute, term, id}`（`_to_response_candidate`）。coverage `round(., 4)`。若 payload 带了 `return_uncovered_entities=True`，额外输出 `_uncovered_entities`——**保持原顺序**地列出那些没有任何 ColumnAttribute 覆盖的实体。这份清单是给用户最直接的反馈："你说的 X、Y，数据里找不到。"

---

## 五、服务端：为什么要串行跑

`server/metadata/service.py` 用一把 `_run_lock` 把覆盖率请求**串行化**，注释解释了原因：

> Retrieval runs share retriever/connector state and a single LLM budget and are not safe to run in parallel; serialize like the chat pool's single slot.

**检索运行共享 retriever/connector 状态、且共用一份 LLM 预算，并行不安全**——这和让 chat 单槽运行的是同一个约束。所以即便覆盖率检查很轻，也不能并发跑。`_build_coverage_payload` 每次现取 connectors、acronyms、custom_prompts，失败（无连接、LLM 未配置、ValueError/RuntimeError）统一包成 `PredictionFlowError` 抛出。

> 【配图位 2】覆盖率打分的数据流：抽取的 N 个实体 → 每个实体搜到的 ColumnAttribute 命中（带 query_entity 标记）→ 距离过滤 → 覆盖的实体集合 → coverage = |覆盖| / N，旁路输出 uncovered_entities。

---

## 六、它和 ReAct 是什么关系

把第 05、06 篇放一起看，会发现一个清晰的"轻重搭配"：

| | entity_coverage | ReAct Agent |
| --- | --- | --- |
| 目的 | 评"能不能答" | 真去答 |
| LLM 用量 | 抽实体 1 次 + 意图过滤 1~2 次 | 每轮一次，最多 24 次工具调用 |
| 是否碰数据库 | **不碰**（只搜向量库 + 回 store 查详情） | 碰（run_sql 真跑只读查询） |
| 产物 | coverage 分数 + 候选清单 | SQL + 查询结果 |
| 确定性 | 打分步纯确定 | 校验确定、作答由模型 |

两者**共用底层零件**：同一个 `QuestionExtractionAgent`（靠 `include_subject` 切模式）、同一个 `CandidateRetrievalAgent`、同一套 retriever。区别只在于 entity_coverage **到"打分"就收手**，而 ReAct 把候选当起点、继续搜下去并真正写 SQL。这种复用让"可回答性预判"和"实际作答"对"哪些概念存在"的判断保持一致——**不会出现"预判说能答、真答时却找不到表"的割裂**。

---

## 七、本篇复盘：实体覆盖的坑清单

1. **覆盖率只认 ColumnAttribute**：SqlAttribute、CustomAnalysis 命中再多也不进 coverage 分子。若一个问题只命中了 SQL 属性（比如纯指标类），覆盖率可能偏低甚至为 0——这不代表答不了，ReAct 仍可能用那个 SQL 属性答出来。别拿 coverage=0 当"绝对答不了"的铁证。
2. **实体抽取质量直接决定分数**：抽取规则刻意"省略数字/日期/阈值"。若 LLM 没遵守、把 `2023` 抽成实体，而语义层没有"2023"对应的列，覆盖率就被这个伪实体拉低。排查异常低的分数时，先看 `entities` 抽得对不对。
3. **`max_distance=0.75` 是个硬阈值**：距离恰好大于 0.75 的命中被一刀切掉。不同 EMBED 模型的距离分布不同，换嵌入模型后这个默认值可能需要重调，否则覆盖率会系统性偏高或偏低。
4. **多库未指定时会自动选库并丢弃他库命中**：`_select_candidate_database` 按"覆盖实体数"选一个库，其余库的命中全丢。若你的实体天然分散在两个库，覆盖率会只反映被选中的那个库——这时应显式传 `target_db`。
5. **意图过滤失败时"宁多留不错删"**：LLM 过滤返回 None 会退回保留全部候选。所以候选清单可能含少量噪声，coverage 不受影响（它只看 ColumnAttribute 和距离），但展示给用户的 candidates 可能偏多。
6. **覆盖率请求是串行的**：`_run_lock` 决定它不能并发。高并发场景下覆盖率接口会排队，别把它当无状态可水平扩展的轻接口压测。
7. **抽实体彻底失败会退化成"整问题当一个实体"**：此时 coverage 要么 0（搜不到）要么 1（碰巧搜到），失去区分度。看到这种极端值要警惕 LLM 调用是否出问题了。
8. **`uncovered_entities` 默认不返回**：要在 payload 显式设 `return_uncovered_entities=True`。前端若想给用户"缺哪个概念"的提示，记得打开它，否则只有孤零零一个分数。

---

至此，Answer 阶段的"评判"与"作答"两条线都讲清了。下一篇（第 07 篇）转向两个"特种能力"：**PII 检测**（`pii_detection/`，摄取时给列打敏感标签、问答时 fail-safe 清空画像的那套规则与服务）和 **KumoRFM 预测**（`retrieval/kumo/`，predict 工具背后如何把视野里的表构成图、生成 PQL、调用 Universal TFM NIM 出一个预测答案）。
