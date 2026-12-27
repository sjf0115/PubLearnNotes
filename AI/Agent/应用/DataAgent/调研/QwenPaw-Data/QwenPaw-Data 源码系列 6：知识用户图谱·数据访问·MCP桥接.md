# QwenPaw-Data 实现细节系列 · 第 6 篇：知识图谱·用户图谱·数据访问与 MCP 桥接

> 前两篇讲清了 MG（语义图）怎么建、怎么查。本篇收尾 DataBridge 的其余三块拼图：**Learn**（文档→知识图谱 KG、交互→用户图谱 TG/userspace、冲突治理）、**Store/Retrieve 的数据面**（受控只读 SQL 执行），以及把这一切接给 Host 的 **MCP 桥接门面**。理解了这三块，才算看清 DataBridge 是一个"会学习的图记忆 + 安全数据网关"。
>
> 涉及源码：`knowledge/{chunker,extractor,normalize,pipeline,resolve,trust}.py`、`graph/embeddings.py`、`embedder.py`、`user/ingest.py`、`conflict/{screener,arbiter}.py`、`sql/query.py`、`sql/connectors/*`、`mcp/{server,cm_server,sql,graph}.py`。

## 1. 知识图谱入库：一条 chunk → Pass A/B/C/D 的流水线

第 4~5 篇的 MG 来自**结构化语义配置**（Excel/UI 录入）。而 KG 处理的是另一类原料：**非结构化文档**（月报、竞品分析、运营手册）。入口在 `knowledge/pipeline.py`，docstring 一句话概括了它的编排：`Orchestrate chunk → Pass A → B → C → Neo4j writes + markdown report`。

### 1.1 分块 chunker：带溯源的切分

`knowledge/chunker.py` 的 `chunk_merged_txt(raw, min_chars=1500, max_chars=3000)` 不是无脑按字数切。它先按 `={10,}\n文件: xxx` 的正则识别**文件头**，把 merged.txt 还原成"每个源文档"的边界，再在每篇内按段落（`\n\n`）装箱：

```python
@dataclass(frozen=True)
class Chunk:
    source_doc: str   # ← 关键：每个 chunk 记住来自哪篇文档
    chunk_idx: int
    text: str
    char_start: int   # ← 以及在原文中的字符区间
    char_end: int
```

**为什么要 `source_doc` + `char_start/end`**：KG 的每一条事实都要能回指"我是从哪篇文档的哪一段抽出来的"——这是 data-native 原则（证据留存）在知识面的体现。后续 trust 打分、冲突溯源、UI 展示证据原文，全靠这份溯源。`_pack_spans` 的 `min_chars/max_chars` 折中也很讲究：块太小丢上下文、太大超 LLM 窗口并稀释抽取质量。

### 1.2 Pass A：LLM 抽取（带磁盘缓存）

`extractor.py` 的 `extract_chunk(ch, skip_llm, progress)` 对每个 chunk 调一次 LLM，按 `PASS_A_JSON_SCHEMA` 强制产出 `entities[]`（surface/type/aliases/evidence_quote）与 `events[]`（name/type/date_from/about_surface/description）。两个工程细节：

- **磁盘缓存**：`extractor.py` 顶部 import `hashlib` 与 `knowledge_ingest_cache_dir()`——每个 chunk 的抽取结果按内容 hash 落盘。重跑整个导入时命中的 chunk 直接复用（`_ingest_from_cache`），LLM 成本不随重试翻倍。这是长任务幂等的关键。
- **类型软归一**：`_ENTITY_TYPE_ALIASES` 把 LLM 爱发的同义类型（`model→model_family`、`tool→product`、`framework→concept`…）映射到闭集 `PASS_A_ENTITY_TYPES`，减少落入 `other` 桶的数据损失。**二次开发扩展 KG 类型时，改 `prompts.py` 的类型集合同时，务必同步这里的 alias 表**，否则模型自由发挥的写法会被丢弃。

### 1.3 Pass B/C：聚类归一 + 拓扑合成

回到 `pipeline.py` 的主循环，Pass A 攒出 `pass_a_rows` 后：

```python
surface_records = collect_surface_records(pass_a_rows)
clusters = run_pass_b(surface_records, skip_llm=skip_llm, progress=progress)   # 同义实体聚类
...
pc_out = run_pass_c_batched(clusters, batch_size=..., max_outer_rounds=...)     # 合成 kg_topology
kg_topology = pc_out.get("kg_topology")
n_kg_nodes = len(list(kg_topology.get("nodes") or []))
n_kg_rels  = len(list(kg_topology.get("relationships") or []))
```

- **Pass B（`run_pass_b`）**：把不同 chunk 里指向同一事物的 surface（"通义千问"/"Qwen"/"千问大模型"）聚成一个带 `canonical_key` 的 cluster，并建立 `surface_to_canonical` 映射。这一步决定"同一个实体在图里只出现一次"。
- **Pass C（`run_pass_c_batched`）**：在聚类后的规范实体上，批量合成 KG 拓扑（节点 + 关系）。注意源码里有一段防御性告警——`if n_kg_nodes == 0 and len(clusters) > 0 and not skip_llm`，提示把 `pass_c_cluster_batch_size=20`、`pass_c_max_outer_rounds=2` 调大或清 `pass_c_*.json` 缓存。**这是实战里最常见的"导入跑完但 KG 空空如也"的坑**，作者直接把排障线索写进了日志。
- **Pass D**：`pass_d.py` 负责提议补充边（proposed edges），可 `preview_only` 先看不落库，`pass_d_apply_edges` 决定是否真正写入——给了人工审核的接缝。

## 2. Embedding：让图"可语义检索"

第 5 篇 resolver 的向量近邻、本篇 conflict screener 的 ANN，底座都是 `graph/embeddings.py` + `embedder.py`。

`embeddings.py` 的 docstring 讲清了设计三原则：**canonical_text / 幂等 / 批量**。

```python
SCOPE_ALL = ("metric", "dimension", "column", "datasetcolumn", "dataset", "event", "entity")

def _canonical_text(label, props):
    if label == "Metric":
        text = f"{name}"
        if synonyms: text += f"，又称 {synonyms}"
        if domain:   text += f"，属于 {domain} 业务域"
        ...
        return text
```

- **每种 label 拼一段固定字段文本**再嵌入（命中率最高的字段放前面），并把"文本 + 模型名"做 hash 存成 `embedding_hash`——`hash 一致就跳过重写`。这就是**幂等**：换 embedding 模型会让所有 hash 失效、触发全量重嵌；模型不变则只嵌新节点。
- `EmbedStats` 里有个 `unembedded` 字段专门统计"跑完仍缺向量"的覆盖率缺口——运维时盯这个数就知道索引健不健康。

`embedder.py` 则是**统一编码入口**，走 OpenAI 兼容 API（DashScope/SiliconFlow），把一堆真实的限流工程封装在常量里：

```python
_OPENAI_BATCH_HARD_LIMIT = ...  # DashScope text-embedding-v3 单次最多 10 条
_OPENAI_CONCURRENCY      = 24   # burst rate ≈30，留 headroom
_OPENAI_MAX_RETRIES      = 5    # 429 → 0.5/1/2/4s 指数退避
_OPENAI_MAX_INPUT_CHARS  = 8000 # 超 8192 会被整批拒；截断只影响发出去的字串，Neo4j 原文不动
```

**关键教训**：`_OPENAI_MAX_INPUT_CHARS` 的注释特意说明"截断的只是发给 API 的字符串，Neo4j 里 `Column.text/description` 保留全值"——嵌入用的文本是投影，不是事实源。二次开发换 embedding 后端时，这几个 batch/concurrency/length 常量几乎一定要重调。

## 3. 用户图谱与 userspace：把"这个人"记进图

MG 是 `__global__` 共享的，但"某用户确认过的口径、偏好的维度、历史交互"属于个人。`user/ingest.py` 的 docstring：**`Extract one user's messages and atomically persist the resulting User Graph`**——注意"原子"。它 import 了一整套关系词：

```python
USER, USER_MEMORY, HAS_MEMORY,
USER_MEMORY_REFERS_TO_METRIC, _DIMENSION, _ENTITY, _EVENT, _COLUMN
```

即用户图谱的建模方式是 **`User -[HAS_MEMORY]-> UserMemory -[REFERS_TO_*]-> 具体 MG/KG 节点`**。用户记忆不是复制一份指标，而是"指向共享语义节点的、带个人属性的边/节点"。第 5 篇检索时传入正确的 `owner_id`，才能命中这层个人镜像——这解释了为什么 userspace 与全局 MG 用同一批 `Metric/Dimension` 标签却互不污染。

`ingest.py` 里还 import 了 `BoundedExecutor`、`TransactionPlan/StoreOperation`、`UserMemoryDeduplicator`、`EmbeddingEnricher`：说明用户图入库同样走**受限线程池 + 事务计划 + 去重 + 向量富化**这套与第 2 篇一致的工程基座。个人记忆的去重靠 `user_memory_id`（`algo/deduplicator`），避免同一条偏好反复堆积。

## 4. 冲突治理：Learn 阶段的"守卫"

新事实进来，和图里旧事实矛盾怎么办？`conflict/` 是 Govern 阶段的守门人，分两级。

### 4.1 写时筛查 screener（RRF 混合召回 + LLM 裁决）

`screener.py` 的三层漏斗写在 docstring 里：

```mermaid
flowchart TD
    W["新事实写入"] --> L0{"Layer 0: key 精确匹配<br/>(KnowledgeWriter, ms 级)"}
    L0 -->|命中重复| Skip["跳过/更新"]
    L0 -->|未决| L1{"Layer 1: fulltext+vector RRF<br/>(本模块, ms 级)"}
    L1 -->|低相似| Pass["直接写入"]
    L1 -->|"≥ 0.70 疑似重复"| L2{"Layer 2: LLM 裁决<br/>(s 级, ≥ 0.88 才触发)"}
    L2 --> OUT["SAME / CONFLICT / DIFFERENT"]
```

`rrf_merge(ft_rows, vec_rows, k=60)` 用 **Reciprocal Rank Fusion** 把全文命中和向量命中融合：`score += 1/(k + rank + 1)`。阈值分级触发——`SCREEN_THRESHOLD=0.70` 判"可能重复"，`LLM_TRIGGER_THRESHOLD=0.88` 才舍得花一次 LLM 调用去裁决（`SAME_ENTITY | FACTUAL_CONFLICT | DIFFERENT`）。**这是"规则便宜、LLM 昂贵"的成本分层**：绝大多数写入在 Layer 0/1 就决断，只有高相似疑似冲突才升级到 LLM。索引名（`entity_text/ent_vec/event_text/ev_vec`）与第 3 篇 `schema_init.py` 严格对齐。

### 4.2 仲裁 arbiter（决策树）

`screener` 说"确实有冲突"后，`arbiter.py` 的 `ConflictArbiter.decide()` 按决策树给出终局：

```mermaid
flowchart TD
    C["冲突候选"] --> Q1{"content_hash 相同?"}
    Q1 -->|是| NOOP["NOOP"]
    Q1 -->|否| Q2{"置信差 ≥ 0.2?"}
    Q2 -->|是| SUP["SUPERSEDE(高置信方胜出)"]
    Q2 -->|否| Q3{"同 key + 不同值 + 都有证据?"}
    Q3 -->|是| CON["CONTRADICTS(不武断, 标注共存)"]
    Q3 -->|否| PEND["PENDING_REVIEW(交人工)"]
```

两条硬性护栏：**`C1_FACTUAL` 类事实冲突一律 `PENDING_REVIEW`**（人类优先），`force_pending` 对高敏感节点强制人审。这与第 4 篇 `trust.py` 的 `MG_TRUST_CAP = 0.7` 呼应——文档 LLM 抽来的 MG 候选置信度被压在人工指标（0.9）之下，**确保 `CONFLICT` 能赢过 `SUPERSEDE`，即"机器别盖过人"**。`source_trust()` 的公式 `prior × clamp(self_confidence) × repeat_bonus`（重复出现加分、MG 候选封顶）是这套信任模型的量化落点。

## 5. 数据访问：受控只读 SQL 网关

KG/TG/MG 都是"元认知"，最终要落到物理库取数。`sql/query.py` 就是这个**安全数据网关**，核心是 `_parse_query` 的只读准入：

```python
def _parse_query(statement, *, dialect) -> exp.Query:
    expressions = sqlglot.parse(statement, read=dialect)
    if len(expressions) != 1:                       raise SqlAdmissionError("Exactly one SQL statement is required")
    if not isinstance(expression, exp.Query):        raise SqlAdmissionError("Only read-only query statements are allowed")
    if any(isinstance(node, _FORBIDDEN_EXPRESSIONS) for node in expression.walk()):
        raise SqlAdmissionError("SQL contains a forbidden write or lock operation")
    if ... MAX_EXECUTION_TIME hint ...:             raise SqlAdmissionError("SQL cannot override execution timeout policy")
```

逐条拆解这道防线（`_FORBIDDEN_EXPRESSIONS = (DML, DDL, Command, Transaction, Lock, Into, Grant, Revoke)`）：

- **用 sqlglot 按后端方言解析 AST**，而非正则黑名单——`_DIALECTS` 覆盖 postgres/mysql/sqlite/bigquery/hive(ODPS)/starrocks/doris/duckdb。单一 `exp.Query` 之外一律拒绝，杜绝多语句注入（`; DROP TABLE`）。
- **遍历整棵 AST 查禁止节点**：即便主体是 SELECT，嵌套里藏 DML/锁/授权也会被 walk 揪出。
- **禁止 timeout hint 覆盖**：`MAX_EXECUTION_TIME` 这类会被拒——超时策略由服务端 `_bounds(max_rows, timeout_ms)` 掌控，调用方不能自定。

`_prepare()` 把"准入 + 作用域数据源解析"在读/导出两条路共享；`get_datasource` 用 `scope.tenant_id/workspace_id` 校验数据源归属，越权直接 `SCOPE_MISMATCH`。执行后 `rows` 一律截到 `max_rows`、并置 `truncated` 标志；`export_csv` 额外把完整结果落盘（`save_sql_result`）返回 `result_id`，供下游按同一用户鉴权下载（24h 过期）。`_timeout_marker` 还细分了"数据库侧 statement timeout"与"客户端读超时"，给 LLM 不同的行动指令（前者禁止盲目重试）——**这是为 agentic 消费特制的错误语义**。

`sql/connectors/__init__.py` 把各后端统一到 `RdbConnector/RdbConnection` 生命周期接口下（`postgres/mysql/odps/bigquery/duckdb/sqlite` 各一文件），与第 3 篇 GraphBackend 的"单一抽象锁死上层"是同构设计。

## 6. MCP 桥接：同一套语义能力的两个门面

DataBridge 的能力如何被 Host（Agent）消费？答案是**双门面**：REST `/api/v1/cm` 与 MCP `/mcp/v1/cm`。本篇聚焦 MCP。有两套 MCP 实现，别混淆：

### 6.1 原生请求授权工具集 `mcp/server.py`

`NATIVE_TOOL_NAMES` 直接暴露图/SQL 原子操作：

```python
NATIVE_TOOL_NAMES = frozenset({
    "search_graph_fulltext", "search_graph_vector", "get_graph_schema", "query_graph",
    "execute_read", "execute_create", "execute_modify",
})
TOOL_SCOPE_POLICIES = {name: frozenset({"write" if name in _WRITE_TOOLS else "query"}) ...}
```

`resolve_mcp_context()` 是安全枢纽：**每个工具调用都从 HTTP 请求里取 `auth_principal` 与 `cm_authorization`，校验 scope**；`execute_create/modify` 这类写工具额外要求 `active_workspace_role ∈ {ws_admin, tenant_admin}`。`create_mcp_server` 用 `stateless_http=True, json_response=True`——**无状态、每 JSON-RPC 调用一个 POST**，便于水平扩展与网关代理。

### 6.2 语义门面 `mcp/cm_server.py`

`cm_server.py` 暴露的是**高层语义工具**：`search_context / search_event / explore_entity / execute_sql …`（15 个 `@mcp.tool`）。它本质是一层**到 REST 的转发**：`_async_client()` 在嵌入 topology app 时用 `httpx.ASGITransport`（进程内直连，省去网络往返且共用同一 Host 白名单），standalone 时走 `BASE_URL` 的 HTTP。`_headers()` 把 MCP 调用方的 access token、`x-neo4j-database`、`x-qwenpaw-model-binding` 逐一透传给上游——**"从本次 MCP 请求读，而非进程全局偏好"**是明确的多租户隔离设计。

`execute_sql` 工具的 docstring 值得细读，它把数据访问约定直接讲给 LLM 听：`rows` 只预览 20 行、完整数据走 `download_url`、`truncated=true` 意味着连 CSV 都不全（应加 WHERE/分页/聚合）、`dataset_names` 可由 harness 钉死"只允许查这些数据集映射的物理表"。`_meta_datasource_id`/`_parse_metadata` 则从带外 `metadata` 注入 datasource_id/session_ref——**harness 掌控路由与鉴权，LLM 只管写 SQL**，这是第 1 篇"data-native + 人在系统"的职责切分。

### 6.3 Host 侧注入与超时

回到第 2 篇 `init_local.py` 的 MCP 注入片段：Host 把 databridge 注册为 `type: http_mcp, url: {base}/mcp/v1/cm, timeout: 2400.0, is_stateful: False`。**2400s 的超长超时**正是因为 `search_context`/`execute_sql` 背后可能串起多阶段检索 + 大查询 + LLM 裁决；`is_stateful: False` 与 6.1 的无状态设计对齐。Host 侧的 MCP client 由此把这些工具"翻译"成 Agent toolkit 里可调用的函数（衔接第 8 篇）。

## 7. 复盘：知识面与数据面的坑与边界

- **KG 导入"跑完但没节点"先查 Pass C**：`pipeline.py` 的告警已给答案——`pass_c_cluster_batch_size`/`pass_c_max_outer_rounds` 调小或缓存陈旧会导致 0 拓扑。重跑前清 `pass_c_*.json`。
- **换 embedding 模型 = 全量重嵌**：`embedding_hash` 含模型名，改模型会让所有节点视为不一致而重写。灰度切模型时预留重嵌时间窗与配额。
- **别只 `--scope metric` 却查不到 entity**：`SCOPE_ALL` 覆盖 7 类 label，检索/冲突筛查依赖 event/entity 向量。索引脚本按需选全，别漏。
- **KG 溯源依赖 chunker 的文件头格式**：`_RE_FILE_HEADER` 认的是 `====\n文件: xxx`。自定义导入源若不合此格式，会退化成 `merged.txt` 单文档，丢文档级溯源与 `doc_class_prior` 信任分层。
- **MG 候选永远压不过人工口径**：`trust.py` 的 `MG_TRUST_CAP=0.7 < 0.9` 是有意设计。别指望文档抽取能自动"覆盖"人工确认的指标定义——冲突会走 `CONTRADICTS/PENDING_REVIEW`，等人裁决。
- **只读 SQL 拒绝的不只是 DML**：多语句、隐藏 lock/grant、甚至 `MAX_EXECUTION_TIME` hint 都会被 `_parse_query` 拦下。想放宽必须改准入策略而非绕过 sqlglot。
- **`truncated=true` 是硬信号不是提示**：它意味着 `max_rows` 截断、下载也不全。Agent 若忽略它去聚合会得错误结论——务必按 docstring 缩范围/分页。
- **两套 MCP 别接错**：`server.py`（原生图/SQL 原子工具，写工具需 ws_admin）与 `cm_server.py`（高层语义工具，转发 REST）。Host 注入的 `/mcp/v1/cm` 是后者；直连图调试时才用前者。
- **userspace 需正确 owner_id 才生效**：个人记忆挂在 `User -HAS_MEMORY-> UserMemory -REFERS_TO_*->` 上，检索传 `__global__` 会完全看不到个人作用域。多租户下 owner_id 传错=既漏召回又可能越权，务必与 authorization scope 一致。

---

**小结**：本篇补齐了 DataBridge 的 Learn/Govern 与数据面——文档经 chunk→Pass A/B/C/D 进 KG、embedding 让图可语义检索、用户记忆挂进 userspace、冲突经 RRF 筛查 + 决策树仲裁治理；`sql/query.py` 用 sqlglot AST 守住只读准入，`mcp/{server,cm_server}.py` 把语义与数据能力封装成无状态 MCP 门面交给 Host。至此 DataBridge（第二部分）完结。下一篇转入第三部分 Host 编排引擎：从 `create_app`、认证中间件到会话与领域模型的全景。
