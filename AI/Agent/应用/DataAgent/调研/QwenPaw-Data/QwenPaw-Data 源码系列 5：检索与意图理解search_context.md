# QwenPaw-Data 实现细节系列 · 第 5 篇：检索与意图理解 search_context

> 第 4 篇把语义配置"编织"进了图；本篇讲 DataBridge 对外最有价值的能力——**Retrieve**：如何把用户一句模糊的自然语言，变成一份结构化、可执行的语义上下文（指标/维度/数据集/物理映射/知识提示）。这是"语义接地"真正兑现的地方，也是 Host 生成正确 SQL 的前置。
>
> 涉及源码：`context_manager/api/{cm_api,ctx_pipeline,ctx_service,ctx_assemble,l1_shape}.py`、`runtime/{retrieval_preprocess,semantic_split,resolver,anchors,traversal,traversal_rules,relevance,rerank,decision_llm,path_pick_llm,synthesis,writeback}.py`。

## 1. L1 / L2 / L3：能力分层而非版本分层

`packages/qwenpaw-data-context/README.md` 把 CM 的语义接口分成三层（注意：这是**能力层级**，不是 API 版本号）：

- **L1（SDK-first）**：`sdk.expand_query(question, ...)` → 指标/维度/数据集/物理映射，**不含 SQL 执行**。这是 Provider 默认走的路径。
- **L2（检索中枢）**：`graph/node/expand/search/context/assemble`，覆盖更细粒度的图操作与业务路径推理（`/api/search/context` 是图节点关键词搜索，不是 expand_query）。
- **L3（问数 & 推理）**：`sdk_agent` + `model/SQL`，真正生成并执行 SQL。

Provider 的核心工具 `context_expand` 暴露给 Host 的入参是 `query / domain / objective / budget_hint / graph_aware`。其中 `objective` 是"检索目标"而非"执行计划"——**Provider 不能也不该返回 plan / sql**。

## 2. 入口封装：`cm_api.py` 的 SSE 与同步双版本

`search_context`（L2619）是流式版本 `search_context_stream` 的 SSE 封装：把每个中间事件 `yield` 成 `data: {json}`，最终 `event: result` 收敛出 `graph / cards / context_items / context_packages / trace`。同步版 `sync_search_context`（L2791）则把流式事件里的 `type == "final"` 挑出来返回。

**为什么既要有流式又要有同步**？因为 `search_context` 内部是"解析 → 遍历 → 相关性 → 合成"的多阶段过程，前端 `#/guide` 需要把每个阶段实时画出来（流式），而 SDK 调用方/测试只需要最终结果（同步）。一个内核、两种外壳，是很典型的"复用编排、分叉输出"设计。

## 3. 六步流水线：`ctx_pipeline.py` 的 `admin_search_impl`

真正把"自然语言 → 结构化上下文"落地的是 `admin_search_impl`（`ctx_pipeline.py` L25）。它用**线程池并行**跑六步，每步一个 `emit(...)` 事件供前端展示：

```python
# ctx_pipeline.py L62
futu = tpe.ThreadPoolExecutor(max_workers=1)
f_retrieval = futu.submit(_time_log, "retrieve", _emit_retrieve)          # 语义拆分+实体展开
f_resolve   = pool.submit(_time_log, "resolve",  _emit_resolve)          # 意图识别 + 召回子图
f_anchor    = pool.submit(_time_log, "anchor",   _emit_anchor)          # 锚点解析
f_traversal = pool.submit(_time_log, "traversal", _emit_traversal)       # 图谱遍历
f_relevance = pool.submit(_time_log, "relevance", _emit_relevance)       # 相关性打分
f_rerank    = pool.submit(_time_log, "rerank",    _emit_rerank)          # 重排 & 组装
```

注意 `resolve`/`anchor` 会**预热** `graph` 和 `anchor_brief`，供 `traversal`/`relevance` 后续使用（L59 注释）——阶段间通过 `graph`、`resolved_anchors`、`anchor_brief` 这些中间产物串联，而非彼此直接调用。下面逐步拆解。

### 3.1 预处理与语义拆分（`retrieval_preprocess` / `semantic_split`）

用户问题往往复合且口语化："分析产品X有效用户的GAAP均值，看趋势并用KG事件解释尖峰"。`semantic_split` 把它切成可独立检索的子查询（GAAP 定义、趋势维度、异常/事件解释），`retrieval_preprocess` 做改写（同义词归一、去噪）。**拆分的意义**在于：后续每个子查询各自解析锚点、各自遍历，最后合并去重——比把整句一股脑丢给图召回精准得多。

### 3.2 图谱解析：多跳遍历的关键决策

`resolver.py`（L497）的"图遍历解析"是**可选增强模式**，由开关 `graph_resolver_enabled` 控制，关闭时直接用向量/关键词召回。开启时，它从锚点出发按关系类型多跳，且——这是关键——**用 task_type 决定该走几跳、走哪类关系边**：

```python
# resolver.py L497（注释节选）
图遍历解析（可选增强模式）
  由 state["graph_resolver_enabled"] 控制，关闭时直接用向量/关键词召回
  开启时：从锚点出发按关系类型多跳，用 task_type 决定 hop 选择
```

### 3.3 锚点解析与遍历规则（`anchors.py` / `traversal_rules.py`）

`anchors.py`（L157）负责"把问题映射到图上起点的实体"。当向量/关键词**没命中任何实体**时，会触发**LLM 实体扩展召回**（L274 注释：仅在无命中时才调 LLM，避免每个查询都打 LLM 的成本）。

**类型（task_type）决定"遍历形状"（该走几跳、走哪类关系边）**。`retrieval_entity_expand.py` 在此基础上做实体级的补充召回（把命中实体的一度邻居也纳入），`decision_llm.py` / `path_pick_llm.py` 则在"多条候选路径难以用规则决断"时，用小规模 LLM 判断走哪条遍历路径——这是"规则优先、LLM 兜底"的混合设计。

## 4. L1 整形：primary / alternatives / schema_prompt

`l1_shape.py` 把检索结果整形为 L1 返回，几个设计细节值得展开：

```python
# l1_shape.py L673-L709
def shape_l1_from_graph_ranked(graphRankedItems, question, domain, top_k=10, ...):
    ...
    cards = _l2_cards_to_semantic_cards(list(expanded_cards), top_k=top_k)
    primary, alternatives = _split_primary_alternatives(cards)          # ← 主选 vs 候选
    ...
    for c in cards:
        notes = _card_knowledge_notes(c)
        if notes:
            knowledge.append({..., "notes": notes})

def build_schema_prompt_from_graph(...) -> str:
    """从图搜结果直接构建 datasource model + 语义层 + 参考 SQL（不走 resolve intent）。"""
```

- **`_split_primary_alternatives`（primary / alternatives 分离）**：把置信度最高的一批作为"主选语义对象"，其余作为"候选"。这个设计对应第 1 篇反复强调的**"歧义显式化"**——检索层遇到多个相近指标/口径时，**不擅自猜一个**，而是把候选一起返回，交由上层 `context_resolve_ambiguity` 或用户澄清。
- **`_card_knowledge_notes`（知识提示）**：从卡片抽出"使用约束、计算逻辑、注意事项"，作为 LLM 生成 SQL 时的语义约束。
- **`build_schema_prompt_from_graph`（schema_prompt）**：直接从图搜结果拼出 datasource model + 语义层 + 参考 SQL 文本，喂给 L3 的 SQL 生成。这就是"检索产物 → 可执行上下文"的桥梁。
- **降级兜底（L113）**：当 `graph_resolver_enabled` 关闭、或图搜没有可用结果时，回退到旧的 `shape_l1_from_graph`（向量/关键词召回路径），保证接口始终有产出。

## 5. 阻塞与线程治理：检索为何不卡事件循环

`ctx_service.py`（L22）有个容易被忽略但至关重要的约定：**所有阻塞操作都跑在线程池，`async def` 里绝不直接调同步 LLM**。

```python
# ctx_service.py L22（注释节选）
async def ctx_expand(...)
    # 所有阻塞操作（同步 LLM、图查询、相关计算）在线程池运行
    # （见下方 loop.run_in_executor）；async def 内绝不直接调同步 LLM，
    #   否则卡住事件循环，trace/event/qateam.* 停止上报。
```

一旦在 `async def` 里直接打同步 LLM，就会卡住事件循环，导致 trace 上报"停止上报"——这是典型的**异步服务里混入同步阻塞**引发的连锁故障，也是本篇复盘要重点回看的坑。

## 6. 快照与学习闭环

检索的产物不止"返回给用户"，还要沉淀成可复盘、可学习的资产：

- **`cm_citation_snapshot`（引用快照）**：记录本次展开引用了哪些语义对象/图节点（L2516/L2526/L2535），供 UI 展示"引用来源"。CM 侧会写 `graph/ctx_snapshot` 或 `data/ctx_snapshots/{session_id}.json`。
- **`cm_store_episode` / `cm_store_graph`（经验与图写回）**（`writeback.py` L307/L429）：把本次会话片段（episode）和图变更持久化，形成"越用越准"的学习闭环。

这两者共同支撑 README 第 9 节强调的原则：**Provider 可重建、可审计**——Host 侧只引用快照 index，快照本体由 DataBridge 本地落盘。

## 7. 复盘：检索链路的坑与边界

回看整个 Retrieve 链路，踩坑点高度集中在"把检索当黑盒"这一类：

- **把 `objective` 当 `plan` 传**：L1 检索工具只接受"检索目标"，如果你在里面塞"先查A再算B"的执行计划，非 LLM 后端会直接把它当 query 做向量检索，命中一塌糊涂。执行意图属于 `plan`/`dag`，属于 Host 的 DSL，不属于 Provider 检索入口。
- **过度依赖同步版做在线检索**：`sync_search_context` 会把整个多阶段流程攒到最后才返回，在线场景延迟高；应优先用流式 `search_context`，把"解析/遍历/相关性"事件边出边渲染。
- **在 async 路径里直接调同步 LLM**：这是最隐蔽也最致命的一类（见第 5 章）。症状是"trace 突然断流""事件不再上报"，根因往往是某处图省事在 `async def` 里 `requests.post(...)` 打 LLM。
- **忽略降级兜底**：`graph_resolver_enabled=False` 是常见部署态（未接 Neo4j）。若代码只写了图搜分支、没保留 `shape_l1_from_graph` 向量兜底，就会在没图的引擎上直接返回空结果。
- **不要"自己拼 dict"模拟 cm_citation_snapshot**（L2535）。手搭结构极易漏字段、漏 graph refs，且绕过快照落盘。正确姿势是先判 `CM_SDK_AVAILABLE` 再走 `sdk.sdk_expand_cm()`，两个分支都保留——这才是可移植、可降级的集成。
- **检索是提高正确率、非保证 100% 正确**：图遍历解析、相关性打分、重排都带概率性。生产上应把它当"排序 + 裁剪 + grounding"，配合可审计快照，而非"检索=真值"。

**小结**：本篇拆解了 Retrieve 阶段——从 `search_context` 的 SSE/同步双封装，到六步流水线（预处理/拆分 → 解析 → 锚点 → 遍历 → 相关性/重排 → 合成），再到 L1 整形（primary/alternatives/knowledge notes/schema_prompt）与快照回写的学习闭环。下一篇收尾 DataBridge：讲知识图谱与用户图谱的入库、embedding 索引、以及把这一切接给 Host 的 SQL 数据访问与 MCP 桥接。
