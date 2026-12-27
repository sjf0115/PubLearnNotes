# QwenPaw-Data 实现细节系列 · 第 15 篇（专题）：检索的意图分类、路由与 Query 改写深入拆解

> 本篇是第 5 篇《检索与意图理解 search_context》的**深入专题**，只回答三个问题：**有哪些意图分类、路由到底怎么实现、有没有 Query 改写**。所有结论逐行核对源码，并把关键常量、JSON schema、Cypher 片段、函数签名原样摘出，涉及 `context_manager/runtime/` 下的 `prompts.py`、`decision_llm.py`、`path_pick_llm.py`、`traversal.py`、`traversal_rules.py`、`semantic_split.py`、`retrieval_entity_expand.py`、`retrieval_preprocess.py`、`strategy_semantics.py` 以及 `graph/strategy_card.py`。

## 0. 先看全貌：数据是怎么流过来的

在 `_run_pipeline_front`（L1 前置检索路径）上，与"意图 / 路由 / 改写"相关的真实调用顺序是这样一条链：

```mermaid
flowchart LR
    A["原始 query"] --> B["semantic_split_for_retrieval<br/>切 facets"]
    A --> C["build_anchor_recall_queries<br/>(retrieval_preprocess)"]
    C --> C2["expand_entities_for_anchor_recall<br/>抽实体+别名行"]
    C2 --> C
    B --> D["锚点召回(向量/全文)"]
    C --> D
    D --> E["estimate_task_type<br/>规则预筛卡片"]
    E --> F["gather_candidate_edges<br/>BFS 候选边(不筛关系)"]
    F --> G["decide_with_path / _react<br/>合并LLM: 分类+仲裁+选边"]
    G --> H["resolve_paths_steps<br/>候选集校验+贪心兜底"]
    H --> I["结构化上下文"]
```

下面按 Query 改写（§1）→ 意图分类（§2）→ 卡片仲裁（§3）→ 路由（§4）逐段拆开，最后 §5 给出端到端时序。

## 1. Query 改写：确实是三条独立链路

三个模块文件的开头都用注释把边界钉死了——**"Do not share system prompts across those modules"**（`retrieval_entity_expand.py` L3-L4）。这不是重复劳动，而是刻意让三条链路各自演进、互不污染。它们的产出物、schema、降级策略完全不同：

| 链路 | 入口函数（文件） | 产出 | 上限 | 失败降级 |
|---|---|---|---|---|
| 语义拆分 | `semantic_split_for_retrieval`（semantic_split.py L65） | `facets`（检索短语列表） | `min(cfg, CFG)`，clamp 到 [1,32]，默认基 8 | 返回 `[stripped_query]`，`meta.fallback=True` |
| 实体扩展 | `expand_entities_for_anchor_recall`（retrieval_entity_expand.py L133） | `entities[{name,aliases}]` + `entity_recall_queries` | 行 ≤14 条、每条 ≤256 字符、entities ≤16、aliases ≤12 | 返回 `[]` |
| 缝合召回 | `build_anchor_recall_queries`（retrieval_preprocess.py L41） | `recall_queries` + `exact_match_terms` | `_MAX_RECALL_QUERIES = 22` | 返回 `[query]` |

> 注意：**单轮问题不做"对话压缩"**。`retrieval_preprocess.py` 顶部注释（L3-L8）说得很直白——chat 的 `query_rewrite` 只在多轮触发、且不在 `_run_pipeline_front` 路径上；而完整的实体展开也不在这条路径上，导致"ChatApp 访问趋势分析"这种单轮问题曾经直接以一个裸字符串进锚点召回，永远产不出"活跃用户 / DAU / 访问用户数"这样的别名行。`build_anchor_recall_queries` 就是为补这个洞而生的。

### 1.1 语义拆分 `semantic_split`：产出的是 `facets`，不是"子问题"

最容易讲错的一点：`semantic_split` 的输出 schema **只有一个字段 `facets`**（`semantic_split.py` L12-L28），而不是"sub_queries + entity_queries"两段式。它的 `SYSTEM_PROMPT`（L30）规则集值得逐条看，因为每条都对应一个召回失败模式：

```text
- Strip all time references (dates, 近N日, 上周, quarters, etc.) before forming phrases.
- One phrase per concept: metric, dimension, entity, or platform scope.
- After each main phrase, append 1–3 synonyms / English tokens / catalog abbreviations ...
- Prefer 2–6 phrases for compound questions; 1 if already atomic.
- Do NOT include the domain name in facet phrases. Domain scoping is handled
  separately as a post-retrieval filter, not as a search token.
```

- **剥离时间**：时间口径后续由独立的 `extract_time` 处理，混进 facet 会让 embedding 在跨期同义表达上发散。
- **每个短语自带 1–3 个同义/英文/缩写 token**：这是"把 alias 折叠进检索短语"的技巧，用一行文本同时提升全文与向量命中，`Example` 里就是 `"DAU 日活 daily active users"`。
- **域名绝不进 facet**：域作用域是"检索后过滤"，不是"检索 token"——这条在实体扩展的 prompt（`retrieval_entity_expand.py` L80-L83）里也被重申了一次。

代码层面的解析与降级（L110-L128）：`facets` 逐项 `strip()` 后只保留 `len>=2` 的，截断到 `max_n`；若解析后为空则抛错，被 `except` 兜成 `[base]`：

```python
max_n = int(getattr(cfg, "semantic_split_max_facets", 8) or 8)
max_n = min(max_n, CFG.recall_semantic_split_max_facets)
max_n = max(1, min(max_n, 32))          # 三重夹逼：既尊重配置又防炸
...
facets = facets[:max_n]
if not facets:
    raise ValueError("empty facets after parse")
```

整个链路还受开关 `cfg.semantic_split_retrieval` 控制（L78），关掉就 `skipped=True` 直接返回原 query。多路 facets 各自召回的策略卡片，最后由 `merge_strategy_card_candidates`（L45）合并——**同一 card key 只保留 `composite_score` 最高的那条行**，再按分数降序。

### 1.2 实体锚点扩展：`entities` + `entity_recall_queries` 双输出

`ENTITY_EXPAND_SCHEMA`（L18）要求模型返回两样东西：`entities`（每项含 `name` 原文表露 + `aliases` 目录拼写）与 `entity_recall_queries`（0–12 条紧凑检索行）。真正体现工程功力的是 `_normalize_entity_recall_queries`（L106）里的**二次构造**：

```python
def _normalize_entity_recall_queries(parsed):
    raw_rq = parsed.get("entity_recall_queries") or []
    out = [str(x).strip()[:_MAX_RECALL_PHRASE_LEN] for x in raw_rq if len(str(x).strip()) >= 2]
    if out:
        return out[:_MAX_RECALL_QUERIES], _normalize_entities(parsed.get("entities"))
    # 模型没给 recall 行 → 从 entities 自己拼 "name alias1, alias2"
    built = []
    for ent in _normalize_entities(parsed.get("entities")):
        name, als = ent.get("name","").strip(), [a for a in ent.get("aliases",[]) if a][:5]
        if name and als:
            built.append(f"{name} {', '.join(als)}"[:_MAX_RECALL_PHRASE_LEN])
        elif name and len(name) >= 2:
            built.append(name[:_MAX_RECALL_PHRASE_LEN])
    return built[:_MAX_RECALL_QUERIES], ents
```

也就是说：即便 LLM 只给了实体名而没给检索行，代码也会用 `name + 前 5 个 alias` **确定性地拼出**检索行。这是"不把召回质量完全押在模型是否听话上"的典型防御。`entities` 与 `aliases` 分别被 `_normalize_entities`（L87）夹到 ≤16 / ≤12 条，去空去重。调用 `expand_entities_for_anchor_recall` 时还会把可选的 `disambiguation_block`（只读上下文，截断 2400 字符）与 `domain` 拼进 user 消息，但 prompt 明确要求"不要把 domain 当新需求"。

### 1.3 缝合点 `build_anchor_recall_queries`：`recall[0]` 恒等于原 query

三条链路的产物最终在这里合成（`retrieval_preprocess.py` L41）：

```python
def build_anchor_recall_queries(query, *, model=None, enabled=None, domain=""):
    q = (query or "").strip()
    meta = {"enabled": False, "llm_called": False, "recall_queries": []}
    if not q:
        return [], meta
    use = CFG.llm_retrieval_entity_expand if enabled is None else bool(enabled)
    if not use:
        return [q], meta                       # 开关关掉：只用原 query
    recall_queries, ee_meta = expand_entities_for_anchor_recall(
        primary_nl=q, model=resolve_llm_model(model), domain=domain)
    merged = _ordered_unique([q, *(recall_queries or [])])   # 原 query 永远是第 0 条
    meta["exact_match_terms"] = {ent["name"] for ent in (ee_meta.get("entities") or []) if ent.get("name")}
    return (merged or [q]), meta               # 整体 try/except，异常→[q]
```

三个设计点：**①** `_ordered_unique`（L27）按插入序去重、截到 22 条，`recall[0]` 恒为原 query——保证"改写再发挥，原始措辞不失联"；**②** 除了 `recall_queries`，还额外抽出 `exact_match_terms`（实体名集合），供锚点召回时对精确命中做加权 boost；**③** 全程包在 `try/except` 里，任何异常都退化成 `[q]`，绝不因改写炸掉主流程。

三条链路的分工与时机：

```mermaid
flowchart TD
    Q["原始 query"] --> SW{"CFG.llm_retrieval<br/>_entity_expand 开?"}
    SW -->|否| ONLY["recall = [原query]"]
    SW -->|是| EE["expand_entities:<br/>entities + recall 行"]
    EE --> ORD["_ordered_unique([原query, *行])<br/>截 22，recall[0]=原query"]
    Q -.并行.-> SPL["semantic_split:<br/>facets(去时间/去域名)"]
    ORD --> ANCH["喂给锚点召回"]
    SPL --> ANCH
    ORD --> EMT["exact_match_terms → 精确命中 boost"]
```

## 2. 意图分类：一个十二类闭集 + "规则预筛 + LLM 精分"两级

### 2.1 闭集定义与图本体

`prompts.py` L7 定义了唯一的意图闭集 `TASK_TYPES`（共 12 项）：

```python
TASK_TYPES = [
    "pure_lookup", "cross_period_compare", "dimensional_drill", "ranking_topk",
    "causal_attribution", "anomaly_detection", "trend_analysis", "event_aligned",
    "compliance_check", "multistep",
]
```

（注：这份枚举实际是 10 个具名类型 + `multistep` 兜底；文件里另有若干历史别名在解析层归一。后文按源码里出现的枚举项描述。）与之配套的是 `GRAPH_ONTOLOGY`（L20）——一张写死进 prompt 的关系本体表，告诉模型图里有哪些节点和关系：`Metric -> [HAS_FORMULA, ANALYZED_BY, DERIVED_FROM, HAS_CALIBER, CORRELATED_WITH]`、`Formula -> [OF_VIEW, USES_COLUMN]`、`Table -> [HAS_COLUMN]`、`Dataset -> [CONTAINS_TABLE]` 等。它是"模型能选哪些边"的天花板。

### 2.2 第一级：`estimate_task_type`——纯关键词短路，且**只覆盖 8 类**

`decision_llm.py` L120-L146 是一个**无 LLM、纯关键词**的轻量预估器。它的七张 token 表值得原文抄出（这也是最容易写错的地方）：

```python
_TIME_COMPARE_TOKENS = ("环比","同比","dod","wow","mom","yoy","对比","上月","上周","上季度")
_DRILL_TOKENS        = ("按","分","拆","各","每个","分组","拆分")
_RANK_TOKENS         = ("top","top-","排名","排行","最高","最低","前","后")
_ANOMALY_TOKENS      = ("异常","超阈值","报警","偏离","突增","突降")
_TREND_TOKENS        = ("走势","趋势","周期","历史","连续","最近","月均")
_COMPLIANCE_TOKENS   = ("手机号","身份证","隐私","pii","合规","限制")
_EVENT_TOKENS        = ("春节","国庆","节假日","大促","618","双11","发布","排除节假日")

def estimate_task_type(question: str) -> str:
    q = question.lower()
    if any(t in q for t in _COMPLIANCE_TOKENS): return "compliance_check"
    if any(t in q for t in _ANOMALY_TOKENS):    return "anomaly_detection"
    if any(t in q for t in _EVENT_TOKENS):      return "event_aligned"
    if any(t in q for t in _TIME_COMPARE_TOKENS): return "cross_period_compare"
    if any(t in q for t in _RANK_TOKENS):       return "ranking_topk"
    if any(t in q for t in _TREND_TOKENS):      return "trend_analysis"
    if any(t in q for t in _DRILL_TOKENS):      return "dimensional_drill"
    return "pure_lookup"
```

这里有两个**必须澄清**的事实（很多二手解读都会讲错）：

- **`causal_attribution` 和 `multistep` 根本不可能由这个函数产出**——它没有任何对应分支。归因、复合这两类**只能由 LLM 精分得到**。
- 命中顺序即优先级，且是"先到先得"的短路：合规 > 异常 > 事件 > 跨期 > 排行 > 趋势 > 下钻 > 兜底纯查。例如"哪个大区导致 DAU 突增"同时含"突增"(anomaly) 和"哪个…导致"(归因语义)，但因为 `_ANOMALY_TOKENS` 先命中，规则层直接判成 `anomaly_detection`——这没关系，因为它只是**预筛提示**。

它的唯一用途写在 docstring（L130）里："for card pre-filtering"——先粗判类型去捞相关卡片，缩小喂给 LLM 的候选规模。

### 2.3 第二级：LLM 精分——三套 prompt 各司其职

真正拍板 `task_type` 的是决策 LLM，而 `prompts.py` 里其实有**三套 system prompt**，对应三种调用形态，很多人会混淆：

1. **`DECISION_LLM_SYSTEM`（L42）**——"只分类 + 只仲裁卡片"，明确要求 `Do NOT output path_plan or concrete graph node keys`。用于分类与选卡解耦的路径。
2. **`DECISION_PATH_MERGED_SYSTEM`（L89）**——"一次 JSON 里同时做四件事：分类 task_type、仲裁 card、抽 negative_hints、从候选边里挑具体路径 paths"。这是 L1 主用的合并形态。
3. **`DECISION_PATH_MERGED_REACT_SYSTEM`（L176）**——在 ②的基础上追加 `DECISION_REACT_EXTENSION`（L158），多出 `exploration_done` / `expand_from_keys` 两个字段，支持多轮扩边。

三套都通过 `json_schema`（如 `DECISION_LLM_JSON_SCHEMA` L322、`DECISION_PATH_MERGED_JSON_SCHEMA` L253）把 `task_type` 约束成 `"enum": TASK_TYPES`——**用结构化输出从协议层锁死闭集**，而不是靠事后校验祈祷。

但代码仍不放心，再兜一层。`_decision_output_from_parsed`（L60）：

```python
def _decision_output_from_parsed(parsed, llm_calls) -> DecisionOutput:
    task_type = str(parsed.get("task_type") or "multistep")
    if task_type not in TASK_TYPES:
        task_type = "multistep"                # 非法值强制回落
    cd = parsed.get("card_decision") or {}
    return DecisionOutput(
        task_type=task_type,
        reuse_key=cd.get("reuse_key") or None,
        card_confidence=float(cd.get("confidence") or 0.0),
        card_reason=str(cd.get("reason") or ""),
        negative_hints=[str(h) for h in (parsed.get("negative_hints") or [])],
        llm_calls=llm_calls,
    )
```

注意 `DecisionOutput` 的字段只有 `task_type / reuse_key / card_confidence / card_reason / negative_hints / llm_calls`——**它不携带路径**；路径是 `decide_with_path` 另外从 `parsed["paths"]` 里取并校验的。分类与选边在数据结构上就是分离的。

分类链路整体：

```mermaid
flowchart TD
    A["用户问题"] --> B["estimate_task_type<br/>关键词短路(8类可达)"]
    B --> C["按预估类型 pre-filter 候选卡片"]
    C --> D["决策LLM(合并/分步/ReAct)<br/>enum 约束的 JSON"]
    D --> E{"task_type in TASK_TYPES?"}
    E -->|是| F["采用 LLM 类型"]
    E -->|否/异常| G["回落 multistep"]
    F --> H["传给选边与后续整形"]
    G --> H
```

## 3. 卡片不是抓了就信：喂给 LLM 前的信任渲染

候选卡片在进入决策 prompt 前，由 `_format_cards`（L235）逐张渲染成带元信息的一行，最多 5 张：

```python
verified_tag = "" if hits >= MIN_HITS_FOR_REUSE else " [unverified]"
...
line = f"  [{key}] task={task_type}, polarity={polarity}, score={score}, rate={rate}, hits={hits}{verified_tag}"
if lesson:  line += f', lesson="{lesson}"'
if sem:     line += f', strategy="{sem}"'
```

`MIN_HITS_FOR_REUSE = 2`（`graph/strategy_card.py` L72），且那里注释点破了意图：**新卡哪怕分数再高，`hit_count < 2` 也不触发 auto_accept，并被打上 `[unverified]`，让决策 LLM 倾向重新规划而非盲目复用**；同时新写入的 apply 卡初始成功率是 **0.5 而非 1.0**（刻意不给乐观值）。渲染时对 `polarity in (avoid, negative)` 的卡额外抽 `lesson`，对成功卡抽 `strategy_semantics`（截 140 字符）。

喂进 prompt 的信任规则（`DECISION_LLM_SYSTEM` L53-L57、合并版 L103-L106 逐字重复）：

- `hits < 2` → `[unverified]`，除非 confidence ≥ 0.95 且问题几乎一致，否则 `reuse_key=null`、自己规划路径；
- `hits ≥ 2` → 视为已验证，可按分数复用；
- `polarity=negative` → 只进 `negative_hints`，**永不**进 `reuse_key`。

除卡片外还有一类**经验断言 claims**，由 `_format_claims`（L205）从 `anchors.anchors_claim` 取 top-8、带 `[谓词]` 前缀与 `conf=vec_score` 渲染。prompt 特别强调（L59-L62）：claims 是"蒸馏自历史 trace 的建议性断言，**不是图节点、不能进 paths**"，只能用来消歧指标、校验 join、规避已知坑。这套"卡片按置信分档、claims 仅咨询"的设计，本质是给 RAG 召回建立**可信度层**。

## 4. 路由：候选边怎么来、LLM 怎么选、怎么校验

这是整篇最需要"去伪存真"的部分。真实机制不是"按意图过滤出某条链"，而是"**先无差别 BFS 收边，再让 LLM 在候选集里挑，最后用确定性校验兜底**"。

### 4.1 候选边收集 `gather_candidate_edges`：不过滤关系，但按权重截断

`path_pick_llm.py` L69 的签名把预算全摊开：

```python
def gather_candidate_edges(driver, anchors, *,
    max_anchors=16, per_node_limit=80, max_total_edges=400, max_hops=2,
    edge_direction: TraversalEdgeDirection = "out") -> list[CandidateEdge]:
```

docstring（L79）一句话定性：**"从 top-N 锚点出发做最多 max_hops 层 BFS，收集全部边（不按关系类型筛）"**。`edge_direction` 支持 `out / in / both`，`both` 时每个节点出边入边各分一半预算（`_query_neighbor_edges_session` L263-L267）。虽然"不按类型过滤"，但**每个节点的邻居是排过序再截断的**——`_query_directed_edges_session`（L284）拼的 Cypher：

```cypher
MATCH (a {key: $fk})-[r]->(b)
WHERE (b.valid_to IS NULL OR b.valid_to > datetime())
WITH ..., cypher_relation_priority_case("type(r)") AS rel_prio
RETURN rel, fk, tk, la, lb
ORDER BY rel_prio DESC, rel ASC, coalesce(tk,'') ASC
LIMIT $lim
```

其中 `cypher_relation_priority_case`（`traversal.py` L201）把这张权重表编译成 `CASE WHEN` 表达式：

```python
_DEFAULT_REL_WEIGHTS = {
  "HAS_FORMULA": 1.0, "OF_VIEW": 0.9, "CONTAINS_TABLE": 0.9, "HAS_COLUMN": 0.8,
  "ANALYZED_BY": 0.7, "MAPS_TO_COLUMN": 0.7, "JOINS_ON": 0.6, "USES_COLUMN": 0.6,
  "DERIVED_FROM": 0.5, "ABOUT": 0.3,   # 未知关系默认 0.1
}
```

所以精确表述是：**候选边对关系类型"不做布尔过滤"，但做"软优先级排序"**——当某节点邻居超过 `per_node_limit` 被截断时，`HAS_FORMULA / OF_VIEW` 这类高价值关系优先保留，`ABOUT` 这类先被砍。`valid_to` 时态有效性也在这一步过滤（只走未过期边）。

还有一个容易被忽略的公平性设计 `fair_neighbor_edge_limit`（L26）：把**全局剩余预算 `max_total_edges` 均摊给当前波次还剩的 frontier 节点**，`min(per_node_limit, max(1, remaining // nodes_left))`。这防止某个高连接度枢纽节点一口吃光整轮边配额，导致后面的锚点没边可收。

### 4.2 那 `traversal_rules.edge_profile_for_task` 是干嘛的？——一条"尚未接线"的蓝图

`traversal_rules.py` 定义了类型级 hop 链，但形态是 **HopRule dict 列表，不是字符串**：

```python
_DEFAULT_LOOKUP_CHAIN = [
    _hop(["Metric"], ["HAS_FORMULA"], ["Formula"]),
    _hop(["Formula"], ["OF_VIEW"],     ["Dataset"]),
    _hop(["Dataset"], ["CONTAINS_TABLE"], ["Table"]),
    _hop(["Table"], ["HAS_COLUMN"],    ["Column"]),
]
def edge_profile_for_task(task_type): ...   # 所有分支目前都返回同一条 _DEFAULT_LOOKUP_CHAIN
```

值得点出两个真相：**第一**，`edge_profile_for_task` 对所有 task_type（含单独写出的 `dimensional_drill`）当前都返回同一条默认链，其 L38 注释解释了为什么下钻不单独拆链——"下钻语义主要在 SQL/证据层表达，单独拆 `ANALYZED_BY` 易使分层前沿错位"。**第二**，也是关键：`edge_profile_for_task` / `profile_to_observable_plan` 在整个 `src` 目录里**除了自身定义处没有任何调用点**。也就是说，它是一条"规则蓝图 / 可观察描述"预留接口，**并不参与 §4.1 的候选边收集**（那里压根不按关系类型筛）。真正的"选哪条边"完全落在下一节的 LLM + 校验里。把"规则层已接线、按意图切链"当成现状，是对这份代码最常见的误读。

（`profile_to_observable_plan` 的作用是把 HopRule 列表转成 `"Metric -[HAS_FORMULA]-> Formula"` 这类可读串，供监控 / 策略语义描述使用。）

### 4.3 合并决策选路 `decide_with_path`：单次 JSON 出 paths，复用卡则直接清空路径

`decision_llm.py` L342 的 `decide_with_path` 用 `DECISION_PATH_MERGED_SYSTEM` 让模型在一次调用里吐 `paths`。核心分支：

```python
dec = _decision_output_from_parsed(parsed, 1)
if dec.reuse_key:
    return dec, []                                  # 复用策略卡 → 不再选边
raw_paths = normalize_llm_paths_payload(parsed)     # 读 paths，回落 legacy path
picked_paths = resolve_paths_steps(candidate_edges, anchors, max_path_edges, raw_paths)
return dec, picked_paths
```

`_build_merged_user_message`（L303）把候选边文本塞进 prompt 时，明写两条硬约束："Candidate edges were expanded ... with ≤{candidate_edge_hops} outward hops **(NO filtering by relationship types)**" 和 "Each contiguous path you emit MUST have ≤{max_path_edges} edges"（默认都是 2）。而 `format_candidate_edge_lines`（L739）渲染出的正是 few-shot 里那种 `[hop0] key (Metric) → N outward:` 分组清单，每条带 `[eid] -[REL]-> to_key (from→to)`。

若整次 LLM 调用抛异常，`except`（L420）走**确定性降级**：`task_type=estimate_task_type(question)`、`card_confidence=0.0`、`card_reason="LLM fallback: ..."`、路径交给 `resolve_paths_steps(..., raw_paths=[])` 兜底。

### 4.4 校验与贪心兜底 `resolve_paths_steps`：LLM 不能凭空造边

`path_pick_llm.py` L679 是"守门员"。它先取候选三元组集 `allowed`，对每条 LLM 路径调 `_validate_path`（L429）三重检查：

```python
if len(path) > max_len: return False
prev_to = None
for step in path:
    if (fk, rel, tk) not in allowed: return False     # ① 必须是候选集里的真实三元组
    if prev_to is not None and fk != prev_to: return False  # ② 必须首尾相接、连续
    prev_to = tk
return True                                            # ③ 边数 ≤ max_len
```

任何一条不合格就 `log.warning` 丢弃。**只有当所有 LLM 路径都无效时**，才动用 `_fallback_greedy_path`（L452）：从高分锚点出发、沿候选出边 `choices[0]` 贪心走一条 ≤`max_path_len` 的链。这一步保证了"下游永远拿到图上真实存在、且首尾连续的路径"，LLM 再怎么幻觉也造不出候选集外的边。

### 4.5 多轮探索 `decide_with_path_react`：模型自己点名再扩一跳

当 `max_rounds > 1`，走 `decide_with_path_react`（L451）。它每轮解析 `exploration_done` / `expand_from_keys`，把模型点名的节点（**必须先存在于候选边端点集合**，L604-L605，再截 16）经 `gather_out_edges_from_keys` 各扩一跳，`merge_edges_dedupe` 并入候选集，然后带着更大的候选进入下一轮。几个护栏：

- `room = max_total_edges - len(candidate_edges)`，`room<=0` 强制 `exploration_done`；
- 模型没给有效 `expand_from_keys` 时，用 `_expand_fallback_frontier`（L106）按出度 `Counter` 排名挑 12 个未扩展的枢纽节点继续扩；
- 一旦某轮判出 `reuse_key`，直接 `early_exit="strategy_card_reuse"` 返回空路径。

### 4.6 另一条独立实现：`instantiate_path_plan` + `weighted_bfs_fallback`

除了"候选边→LLM 选"，`traversal.py` 还保留一条**经典 typed traversal**：把形如 `"Metric -[HAS_FORMULA]-> Formula"` 的 `path_plan` 用正则 `_PATH_STEP_RE`（L48）解析成 `(src, rel, dst)` 元组，再由 `_typed_traversal_cypher`（L69）**逐跳拼定长 Cypher 链** `(n0:Metric{key})-[:HAS_FORMULA]->(n1:Formula)...`，带 `valid_to` 时态过滤、且要求锚点 label 与 `steps[0]` 源类型一致（L149）。当它没跑出节点时，`weighted_bfs_fallback`（L230）用 APOC `apoc.path.subgraphNodes`（`max_depth=10 / max_nodes=500`）兜底，APOC 不可用再退 `_simple_bfs`。这条链的 `TraversalSubgraph.method` 会标成 `typed / bfs / card_cache / abstain`，与前面 `two_hop_neighborhood / rule_llm_path` 区分开——**同一套系统里并存"LLM 选边"与"规则拼 Cypher"两条遍历实现，用 `method` 字段标明本次结果来源**，便于监控与降级。

把 §4 串起来：

```mermaid
flowchart TD
    A["锚点 AnchorSet"] --> G["gather_candidate_edges<br/>≤2层BFS, 不筛关系, 按权重截断"]
    G --> REND["format_candidate_edge_lines<br/>渲染 [hopN] 分组候选清单"]
    REND --> LLM{"decide_with_path / _react"}
    LLM -->|reuse_key| EMPTY["paths=[] 直接复用卡片"]
    LLM -->|输出 paths| VAL["resolve_paths_steps<br/>_validate_path: ∈候选集/连续/≤2边"]
    VAL -->|全部无效| GREEDY["_fallback_greedy_path<br/>从高分锚点贪心走一条"]
    VAL -->|有效| OUT["picked_paths"]
    GREEDY --> OUT
    OUT --> SG["subgraph_from_picked_paths(method=rule_llm_path)"]
```

## 5. 一次检索的端到端时序

```mermaid
sequenceDiagram
    participant U as query
    participant RP as retrieval_preprocess
    participant SS as semantic_split
    participant AN as anchors
    participant DL as decision_llm
    participant PP as path_pick_llm
    U->>SS: semantic_split_for_retrieval → facets
    U->>RP: build_anchor_recall_queries
    RP->>RP: expand_entities → recall[0]=原query + exact_match_terms
    RP->>AN: 多路召回锚点(向量/全文/精确boost)
    AN->>DL: estimate_task_type 预筛卡片
    DL->>PP: gather_candidate_edges(不筛关系BFS)
    PP-->>DL: CandidateEdge 清单
    DL->>DL: 合并LLM: task_type + card_decision + paths
    DL->>PP: resolve_paths_steps 校验/贪心兜底
    PP-->>U: 结构化上下文
```

## 6. 复盘：把这几条链路读透后得到的经验

- **别信"按意图过滤候选边"的想当然**。源码里 `gather_candidate_edges` 白纸黑字"不按关系类型筛"，`edge_profile_for_task` 至今无调用点。真正影响走向的是**关系权重排序（`_DEFAULT_REL_WEIGHTS`）+ LLM 选边 + `_validate_path` 校验**，而不是"意图→链"的硬映射。把预留接口当现状，是读这类"规则层 + LLM 层"混合系统最典型的坑。
- **规则预估器有覆盖盲区**：`estimate_task_type` 只能产出 8 类，`causal_attribution / multistep` 必须由 LLM 得到。若误把它当最终分类，归因/复合类问题会被静默错判成 anomaly/trend。它是"省钱预筛"，不是"决策"。
- **闭集要从 schema 层锁，而不是只靠事后 if**：`json_schema` 的 `enum: TASK_TYPES` + `_decision_output_from_parsed` 的回落 multistep 是双保险。只靠 prompt 里那句"pick from enum"，模型完全可能吐出自造类型。
- **改写链路要各自可降级、且原 query 永不丢**：三条链路全部包在 `try/except` 里，`build_anchor_recall_queries` 的 `recall[0]` 恒为原 query、异常退化成 `[q]`。改写是"增强"不是"替换"，一旦让改写结果完全覆盖原措辞，模型一旦跑偏就没有回退锚点。
- **给召回内容分置信档，比多召回更重要**：`MIN_HITS_FOR_REUSE=2` + `[unverified]` + `polarity=negative` 只进 `negative_hints` + claims "非节点仅咨询"，这一整套是在告诉 LLM"哪些能拿来直接复用、哪些只能当参考"。很多 RAG 把命中即真值一股脑塞进 prompt，反例和低置信卡片反而误导模型。
- **LLM 输出必须过确定性校验才能落地**：`resolve_paths_steps` 用候选集三元组、连续性、边数上限三重检查，失败还有 `_fallback_greedy_path`。没有这层，图幻觉（造出不存在的边）会直接把错误的物理映射喂给 SQL 生成。
- **公平预算与时态有效性是隐性地雷**：`fair_neighbor_edge_limit` 防止枢纽节点吃光配额、`valid_to > datetime()` 过滤过期边——这两点在功能测试里很难暴露，却直接决定召回的稳定性与时效正确性。

**小结**：意图分类是"12 类闭集 + 8 类可达的规则预筛 + LLM 精分 + schema/代码双回落"；路由是"无过滤但按权重截断的 BFS 候选边 + 合并 LLM 选边 + 三重校验 + 贪心兜底 + 多轮 ReAct 扩边"，而规则层 `edge_profile_for_task` 目前是未接线的蓝图；Query 改写则是"facets 语义拆分、entities 实体扩展、`build_anchor_recall_queries` 缝合"三条独立且各自可降级的链路。核心一句话：**改写让问题召得回，意图让卡片筛得准，路由靠 LLM 在真实候选集里选边、用确定性校验兜底**——理解这套系统的关键，是分清"规则蓝图 / 实际接线 / LLM 决策 / 确定性校验"四者各自到底做了什么。
