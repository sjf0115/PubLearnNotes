# QwenPaw-Data 实现细节系列 · 第 3 篇：DataBridge 三图五阶段架构总纲与存储后端

> 从本篇起进入第一个重点引擎 **DataBridge**（物理包 `qwenpaw-data-context`，近 900 个 Python 文件）。它是整套系统的"语义底座"。本篇先建立它的顶层模型——三张图、五个阶段、统一的后端抽象——后续第 4~6 篇分别深入"编织入库""检索意图理解""知识/用户图谱与数据访问"。
>
> 涉及源码：`context_manager/graph/schema.py`、`graph/backends/{base,registry,neo4j_backend}.py`、`graph/{semantic,physical,knowledge,trace,governance}.py`、`graph/schema_init.py`、`store/{runtime,models}.py`。

## 1. 一句话定位：给 LLM 用的、带结构化节点的图记忆

`packages/qwenpaw-data-context/README.md` 给了一个精准类比："Think Mem0 / Zep / MemOS for LLM applications, with one key difference: this package manages both fact / episode records **and structured nodes** such as tables, columns, metrics, and formulas."

这个"key difference"就是 DataBridge 与普通记忆框架的分水岭：它不仅存"事实/片段"这类软知识，还存"表/列/指标/公式"这类**结构化的数据语义**。它对外只暴露"语义信息需求"，绝不暴露内部的图遍历或向量检索拓扑——这意味着 Host 侧永远不需要知道 Neo4j 的存在，只需要问"有效用户的 GAAP 指标对应哪些表和列"。

README 给出的核心架构公式是：**三张图（Metadata / Topology / Knowledge）+ 五个阶段（Build → Store → Retrieve → Learn → Govern）**。下面逐一把它钉到源码文件上。

## 2. 三张图在代码里的真实边界

"三图"是逻辑视图，落到代码是 `graph/schema.py` 里的节点标签常量分组，以及四个 writer 模块：

```python
# graph/schema.py —— 节选(概念分组即"三图")
# Metadata Graph (MG) 逻辑层
METRIC = "Metric"; DIMENSION = "Dimension"; DATASET = "Dataset"
DATASET_COLUMN = "DatasetColumn"; FORMULA = "Formula"; DOMAIN = "Domain"
# Metadata Graph (MG) 物理层
PHYSICAL_TABLE = "PhysicalTable"; PHYSICAL_COLUMN = "PhysicalColumn"; DATASOURCE = "DataSource"
# Topology Graph (TG) —— 用户/任务导向记忆
ENTITY = "Entity"; EPISODE = "Episode"; CONCEPT = "Concept"
# Knowledge Graph (KG) —— 文档与业务事件
KG_DOCUMENT = "KGDocument"; KG_ENTITY = "KGEntity"; KG_EVENT = "KGEvent"; KG_RULE = "KGRule"
```

对应四个 writer 模块（docstring 即职责）：

| 图 | writer 模块 | 存什么 |
| --- | --- | --- |
| **Metadata Graph（元数据图）** | `graph/semantic.py`（逻辑层）+ `graph/physical.py`（物理层） | 逻辑层：指标/维度/数据集/公式；物理层：数据源/表/列/join |
| **Topology Graph（拓扑图，TG）** | `graph/trace.py` | 从 Host trace 派生的 Episode（片段）与实体关系，是"任务/用户记忆" |
| **Knowledge Graph（知识图，KG）** | `graph/knowledge.py` | 从文档抽取的业务实体/事件/规则 |

这里最关键、也最容易被误解的一点是：**Metadata Graph 内部又分成逻辑层与物理层两半**。

- 逻辑层（semantic）回答"业务上 GAAP 是什么、由哪些维度切分、用什么公式算"；
- 物理层（physical）回答"GAAP 落在哪张库表的哪一列、表之间怎么 join"；
- 两层之间用 `MAPS_TO` / `MEASURED_BY` 这类关系连起来，实现 README 说的"语义接地（semantic grounding）"——把用户词一路接地到物理数据。

`schema.py` 里的关系常量正体现了这套连接语义：`HAS_COLUMN`、`MEASURED_BY`、`DERIVED_FROM`、`COMPOSES`、`JOINS_WITH`、`HAS_DIMENSION`、`MAPS_TO`、`BELONGS_TO_DOMAIN`（MG 内部），`NEXT_EPISODE`（TG），`MENTIONS`/`ABOUT`/`CAUSES`/`HAS_EVENT`/`HAS_RULE`（KG）。二次开发若要新增一类业务关系，第一件事是在 `schema.py` 登记常量，再在对应 writer 里落库——不要绕过常量硬编码标签。

## 3. 五阶段：把生命周期切成可插拔的模块

"五阶段"不是五个进程，而是 DataBridge 内部按数据生命周期划分的职责。把它映射到目录，就得到了读代码的导航图：

```mermaid
flowchart LR
    B["Build 构建<br/>semantic_import_service / semantic_pipeline<br/>physical / knowledge.importer / metadata.{weaving,sync}"] --> S["Store 存储<br/>graph/backends/* · store/{neo4j,holoage,runtime,models}"]
    S --> R["Retrieve 检索<br/>runtime/*(resolver/traversal/rerank/relevance) · api/ctx_pipeline"]
    R --> L["Learn 学习<br/>user/* · metadata/feedback · graph/trace · knowledge/trust"]
    L --> G["Govern 治理<br/>graph/governance · conflict/* · transaction/*(snapshot/rollback/audit)"]
```

- **Build**：把外部输入（语义配置、文档、物理元数据）变成图节点/关系。核心是第 4 篇的 weave。
- **Store**：把图落到后端。本篇第 4~6 节重点讲的后端抽象属于这一层。
- **Retrieve**：把自然语言变成结构化语义上下文。核心是第 5 篇的 search_context。
- **Learn**：从交互/反馈里沉淀。用户图谱、信任分、反馈都在此。
- **Govern**：快照、回滚、冲突消解、审计。`graph/governance.py` docstring 明确写"Governance primitives: snapshots, rollback, audit hooks"。

一个务实的读码建议：不要试图顺序读完 887 个文件。**按阶段切**——你关心入库就看 Build 那几个文件，关心查询就看 Retrieve。本系列第 4/5/6 篇就是按这个切法组织的。

## 4. 存储后端抽象：`GraphBackend` 一个接口锁死上层

DataBridge 支持两种图存储：**Neo4j**（默认）与 **HoloAge**（Hologres 上的 AGE 兼容后端）。它们能被无缝切换，靠的是 `graph/backends/base.py` 里那个抽象基类：

```python
# graph/backends/base.py
class GraphBackend(abc.ABC):
    name: str = "base"
    def driver(self) -> Any: ...            # 底层连接对象
    def session(self, **kwargs) -> Any: ... # 开会话
    def run(self, query, **params) -> list[dict]:   ...   # 只读语句,返回 dict 记录
    def write(self, query, **params) -> Any: ...            # 托管事务内的写语句
    def ensure_constraints(self) -> None: ...               # 建约束/索引
    def drop_all(self) -> None: ...                         # 清空(测试/全量重建)
    def upsert_node(self, label, key, props) -> None: ...   # 按 key 幂等写节点
    def upsert_relationship(self, rel_type, start, end, props=None): ...
    def batch_upsert_nodes(self, label, rows) -> None: ...  # 批量写
    def expand(self, start_label, start_key, rel_types, depth) -> list[dict]: ...  # 检索:多跳扩展
    def search_nodes(self, label, query, limit) -> list[dict]: ...                  # 检索:标签内搜索
    def close(self) -> None: ...
```

docstring 里那句 **"upper layers never import a driver directly"** 是全篇的设计纲领：semantic/physical/knowledge 三个 writer、retrieval、api 全部只依赖 `GraphBackend`，绝不 `import neo4j`。带来的直接收益是——**换后端等于换一个实现了 `GraphBackend` 的类，上层零改动**。

接口本身也透露了两类用途的分野：`run/write/upsert_*/batch_upsert_nodes` 服务于 **Build/Store**（写侧），`expand/search_nodes` 服务于 **Retrieve**（读侧）。`expand(start_label, start_key, rel_types, depth)` 尤其关键——它就是第 5 篇里"从锚点节点做 N 跳图遍历取上下文"的底层原语。

## 5. 单开关选后端：`registry.get_backend()`

后端选择在 `graph/backends/registry.py`，逻辑极其克制——**进程级单例 + 一个环境变量**：

```python
def get_backend(name: Optional[str] = None) -> GraphBackend:
    global _ACTIVE
    if _ACTIVE is not None and (name is None or name == _ACTIVE.name):
        return _ACTIVE
    name = name or os.getenv("GRAPH_BACKEND", "neo4j").strip().lower()
    if name == "neo4j":
        from context_manager.graph.backends.neo4j_backend import Neo4jBackend
        backend = Neo4jBackend()
    elif name in ("holo_age", "holoage", "holo-age"):
        from context_manager.store.holoage import HoloAgeBackend
        backend = HoloAgeBackend()
    else:
        raise ValueError(f"Unknown GRAPH_BACKEND: {name}")
    _ACTIVE = backend
    return backend
```

要点：

1. **懒构造 + 缓存**：`_ACTIVE` 让一个进程只解析一次后端，避免反复建连接；具体 backend 类是**函数内 import**，防止没装 Hologres 依赖的环境在 `import registry` 时就炸。
2. **与启动脚本一致**：第 2 篇里 `start_local.py` 的 `graph_backend()` 校验的正是同一个 `GRAPH_BACKEND` 值域（neo4j / holo_age，且 holo_age 需齐全 `HOLO_AGE_*`）。README 也强调"CM 应用工厂与独立脚本都通过本模块解析驱动，一个开关管住整个进程"。
3. **三种别名都认**：`holo_age`/`holoage`/`holo-age` 归一，降低配置笔误成本。

## 6. 幂等的 schema 初始化：约束 + 全文索引

图数据库不像关系库有强 schema，DataBridge 用 `graph/schema_init.py` 在启动时"软建 schema"。docstring 强调 **idempotent（幂等）、Safe to run repeatedly**：

```python
# schema_init.py
FULLTEXT_INDEXES = {
    schema.METRIC:     ("metric_ft", "name"),
    schema.DIMENSION:  ("dimension_ft", "name"),
    schema.ENTITY:     ("entity_ft", "name"),
    schema.KG_ENTITY:  ("kg_entity_ft", "name"),
    schema.KG_EVENT:   ("kg_event_ft", "description"),
}
def build_constraint_statements() -> list[str]:
    for label in schema.node_types():
        # CREATE CONSTRAINT <label>_id_unique IF NOT EXISTS FOR (n:Label) REQUIRE n.id IS UNIQUE
    for label, (index_name, prop) in FULLTEXT_INDEXES.items():
        # CREATE FULLTEXT INDEX <index_name> IF NOT EXISTS FOR (n:Label) ON EACH [n.prop]
```

拆解其设计：

- **每类节点强制 `id IS UNIQUE`**：这是 `upsert_node(key={"id": ...})` 能幂等的前提——同一个业务实体反复编织不会产生重复节点。所有 writer 的幂等性都压在这条约束上。
- **只对"会被名字/描述检索"的标签建全文索引**：Metric/Dimension/Entity/KGEntity 按 `name`，KGEvent 按 `description`。这为第 5 篇的锚点解析（把用户词映射到具体节点）提供 `db.index.fulltext.queryNodes` 的能力。**注意并非所有标签都建索引**——DatasetColumn、PhysicalColumn 这类靠图关系遍历而非全文搜索到达，省索引即省写入开销。
- **`IF NOT EXISTS` 全程幂等**：可以每次启动、每次全量重建前无脑调用。

向量索引（embedding）不在这里，而在 `graph/embeddings.py` 与 `store/` 侧，属于第 6 篇内容；这里只需知道：**全文索引起"按名字找到锚点"的作用，向量索引起"按语义找到近似"的作用，两者共同支撑 Retrieve**。

## 7. `store/` 层：facade 与共享数据模型

除了 `graph/backends/`，还有一个 `store/` 目录，容易混淆。区分如下：

- `store/runtime.py`（docstring："Runtime store facade: resolves active backend, session, and tx helpers"）：对外提供统一的入口 facade，内部仍走 `registry.get_backend()`，并封装事务/会话辅助。可以理解为"面向运行时的存储门面"。
- `store/models.py`（docstring："Store data models: shared node/relationship value objects across CM"）：跨子系统共享的节点/关系值对象（VO）。
- `store/neo4j/` 与 `store/holoage/`：两个后端的具体实现落点。`HoloAgeBackend` 正是从 `registry.py` 里 `from context_manager.store.holoage import HoloAgeBackend` 引出的。

也就是说：**`graph/backends/` 定义"契约与选择"，`store/` 提供"门面 + 值对象 + 具体后端实现"**。`Neo4jBackend`（1105 行，是本层最重的实现）在 `graph/backends/neo4j_backend.py`，而 `HoloAgeBackend` 在 `store/holoage/`——两者不对称的存放位置，是历史合并（从独立 context-management 项目并入）留下的痕迹，读码时不要想当然以为两个后端实现在同一目录。

## 8. 复盘：DataBridge 架构层的坑与边界

- **"三图"是逻辑视图，别去数据库找三个独立库**：MG/TG/KG 都存在同一个 Neo4j（或 HoloAge）实例里，靠**节点标签 + `owner_id`** 区分。MG 节点 `owner_id='__global__'`（Workspace 内共享），TG/KG 节点 `owner_id=用户ID`（个人空间）——隔离是行级的，不是库级的。
- **MG 逻辑层 vs 物理层务必分清**：改指标口径动 `semantic.py`，改表映射动 `physical.py`。二者靠 `MAPS_TO`/`MEASURED_BY` 连接；只改逻辑层不编织物理层，会导致"语义有定义但落不到表"，检索时接地失败。
- **`GRAPH_BACKEND` 必须整进程一致**：registry 是进程单例缓存。如果你在运行中改环境变量期望切换后端，不会生效——`_ACTIVE` 已经锁定。多后端混跑（一部分 neo4j、一部分 holo_age）在同一进程内不受支持。
- **幂等的前提是 `id` 唯一约束 + `IF NOT EXISTS`**：若手工建节点时给了不一致的 `id`（例如大小写/前缀差异），`upsert_node` 会当成不同实体，产生"看起来重复"的节点。二次开发新增 writer 时，一定要复用 `schema_init` 建的约束，并保证 `id` 生成规则稳定（见 `graph/keys.py`）。
- **全文索引是"有选择地建"的**：发现某类节点"搜不到"，先确认它是否在 `FULLTEXT_INDEXES` 里。DatasetColumn/PhysicalColumn 本就设计为通过图遍历到达，不应期待能用全文搜索命中。
- **后端实现分放两处**：`Neo4jBackend` 在 `graph/backends/`，`HoloAgeBackend` 在 `store/holoage/`。要新增第三种后端，正确做法是实现 `GraphBackend` 抽象 + 在 `registry.get_backend()` 增加分支，而不是直接在 writer 里 `import` 新驱动——那会破坏"上层不碰 driver"的核心约定。
- **`store` 与 `graph/backends` 概念易混**：记住口诀——backends 定契约与选址，store 是门面 + 值对象 + 实现。读任何"如何执行 Cypher"的代码，最终都会收敛到 `GraphBackend.run/write`。

---

**小结**：本篇建立了 DataBridge 的骨架认知——三张图（MG 逻辑/物理、TG、KG）如何映射到 `schema.py` 标签与四个 writer 模块，五阶段如何映射到目录，`GraphBackend` 抽象如何锁死上层、`registry.get_backend()` 如何用单开关选后端，以及幂等 schema 初始化与 `store/` 门面的分工。下一篇进入 Build 阶段的核心——语义编织 Weave：从 `semantic_config` 的 SQLite 编辑层，到 `run_semantic_import_async` 如何把配置写进图。
