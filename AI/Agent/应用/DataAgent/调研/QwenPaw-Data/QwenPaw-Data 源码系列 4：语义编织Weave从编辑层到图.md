# QwenPaw-Data 实现细节系列 · 第 4 篇：语义编织 Weave——从 SQLite 编辑层到图

> 第 3 篇我们建好了 DataBridge 的静态骨架（三图五阶段 + 后端抽象）。本篇讲**动态的第一环：Build**——业务人员在界面上录入/导入的语义配置，是怎么一步步"编织"进图存储的。这是"语义接地"能落地的前提，也是二次开发最常改动的区域之一。
>
> 涉及源码：`semantic_config/{db,main,engine}.py`、`semantic_config/models/*`、`semantic_config/routers/weave_task_router.py`、`context_manager/metadata/weaving/{integration,service}.py`、`context_manager/graph/semantic_import_service.py`、`graph/{semantic,physical}.py`。

## 1. 为什么要有"编辑层"：不让用户直接写图

一个反直觉的设计：**业务用户从来不直接写 Neo4j**。他们在 DataBridge UI 里增删改的是 `semantic_config` 这套 **SQLite 表**（或云上 Hologres），确认无误后通过"编织（weave）"把配置**投影**进图。

为什么绕这一层？`packages/qwenpaw-data-context/README.md` 点明了关键约束：

> Storage does not depend on Neo4j/PG: CRUD and Excel import work even without the graph store online (only "weave" requires it).

即：**编辑层是图的"草稿态 + 事实源"**。它带来三个好处：

1. 图存储宕机时，用户照样能录入语义配置、导入 Excel——编辑不阻塞。
2. 编辑层是关系型的、可分页可校验的，适合做 CRUD 与审计；把"易变的编辑操作"和"作为查询底座的图"解耦。
3. weave 是一个**显式的、可重跑的投影动作**，天然是幂等重建的入口（第 3 篇的 `id IS UNIQUE` 约束正服务于此刻）。

## 2. 编辑层的存储与请求级事务

`semantic_config/db.py` 的 docstring 说明：自 SPEC 03 起，底层从"手写 aiosqlite SQL"切换为 **SQLAlchemy Core + 异步引擎**（`engine.py` + `tables.py`），支持 SQLite 与 Hologres 两种目标（`ddl_target`）。对外只保留三个契约：

- `get_db`：FastAPI 依赖，**每请求一个 AsyncSession、一个事务**。
- `now_iso`：带时区偏移的 ISO 时间戳（`_tz()` 解析 `settings.tz_offset`）。
- `init_db`：启动建表（幂等）。

`get_db` 的实现有一个极易被忽略但决定正确性的细节：

```python
# semantic_config/db.py
async def get_db(request):
    session = get_session_factory()()
    try:
        yield session
        await session.commit()      # 正常结束 -> commit
    except Exception:
        await session.rollback()    # 抛异常 -> rollback（整请求原子）
        raise
    finally:
        await session.close()
```

并且路由**必须**声明 `Depends(get_db, scope="function")`（见 `weave_task_router.py:22`）。原因写在 docstring 里："使这里的提交在响应发出前完成"（commit-before-response 语义）。这既是 Excel 导入"要么全成、要么整体回滚"的基础（第 4 篇复盘会再提），也是下一节"编辑即同步图"能拿到一致快照的前提。

`init_db()` 则体现了 OSS 版本对**历史数据布局的兼容**：建表后用一串 `_ensure_*_sync` 补列（datasource.description、biz_domain.display_name、dataset_meta.datasource_id），并用 `_migrate_legacy_datasource_ids_sync` 把旧库里整型 `datasource_id` 迁移成字符串主键引用——而且迁移 SQL 用 `typeof(datasource_id) IN ('integer','real')` 过滤，对新库（本就是字符串）天然空转。这是"幂等 + 前向兼容"的教科书式写法。

## 3. 编辑层的实体模型：12 类语义对象

`semantic_config/models/` 下是一组小 dataclass/Pydantic 模型，对应业务语义实体：

```text
datasource          数据源(连接信息,含 credentials_config JSON)
biz_domain          业务域
dataset_meta        数据集(逻辑表)
dataset_column_meta 数据集列
table_column        物理表列
dimension           维度        dataset_dimension   数据集-维度绑定
metric_lib          指标        metric_formula_lib  指标公式库
metric_caliber      指标口径    dataset_field       数据集字段
verified_query      已验证查询   weave_task          编织任务
```

`db.py` 顶部的 `_DATASOURCE_CHILD_TABLES` 列出了"仍直挂 datasource_id 的正式表"，并特意注释说明 **domain / dimension_dict / metric_dict 已与数据源解耦**（不再有该列）——这是 12 实体重构后的结果。它告诉我们一个演进事实：**指标字典/维度字典是全局共享资产，不隶属于某个数据源**；而数据集、指标口径这类才是数据源内的。二次开发设计新表时，要循这条"全局字典 vs 数据源内对象"的界线。

每张实体表都配一个 `*_repo.py`（数据访问）和一个 `*_router.py`（HTTP），是标准的三层结构。数据源连接信息里的密码/AccessKey 以密文存 `credentials_config`，CLI 与 API 输出前统一掩码（第 14 篇安全篇细讲）。

## 4. 两条入库路径

把编辑层配置写进图，DataBridge 提供**两条互补路径**：

- **路径 A：编辑器提交即同步（incremental）**——用户在 UI 里改一条指标点保存，编辑层的这次提交被"捕获"并即时投影到图。
- **路径 B：显式编织任务（weave-task，FULL/批量）**——对整个数据源提交一个 `FULL` 编织，把全部语义一次性重建进图。

二者最终都汇聚到同一个内核：`graph/semantic_import_service.py`。先讲它们各自的入口。

### 4.1 路径 A：编辑即发布（`weaving/integration.py`）

`install_publication()` 用了一个非常巧妙的依赖覆盖：它把 FastAPI 的 `get_db` 依赖换成自己的 `publishing_db`：

```python
# weaving/integration.py（节选）
async def publishing_db(request: Request):
    entity = request.url.path.removeprefix("/api/semantic-config/").strip("/").split("/")[0]
    editor_write = request.method in {"POST","PUT","PATCH","DELETE"} and entity in EDITOR_ENTITIES
    if not (editor_write or profiling_completion):
        async for db in get_db(request): yield db; return   # 非编辑写:走原始 get_db

    publisher, scope = publisher_for_request(request)
    db = get_session_factory()()
    try:
        before = await capture(db, tenant_id=scope.tenant_id, workspace_id=scope.workspace_id)
        async def finish(exc_type, exc, tb):
            if exc_type is not None:
                await db.rollback(); return False
            after = await capture(db, ...)
            await db.commit()                      # 1) 先提交 SQL
            if before != after:
                try:
                    await publisher.publish_changes(before, after, scope, entity=entity)  # 2) 再同步图
                except Exception as error:
                    raise HTTPException(503, "配置已保存，但图同步失败；……通过语义编织重新发布。")
            return False
        yield db
        await finish(None, None, None)             # 在会话仍打开时内联完成提交+发布
    finally:
        await db.close()
```

逐段拆解设计意图：

- **`capture(before)` → 路由执行 → `capture(after)` → diff → publish**：`capture()` 在调用者事务内按 `tenant_id + workspace_id + is_deleted=0` 读取 9 张编辑表的当前快照。只有 `before != after`（确实改了）才触发图同步，避免无谓写图。
- **提交顺序是"先 SQL 后图"**：`await db.commit()` 成功才 `publish_changes`。这保证**编辑层永远是事实源**——图同步失败不回滚已提交的配置，而是抛 503 明确告诉用户"配置已存，图没同步，请用 weave 重发"。这是"最终一致 + 显式补偿"的取舍（源码里那句 `# TODO: coordinate publication order across instances and reconcile SQL/graph commits` 也坦承跨实例协调尚未完成）。
- **function-scope 是关键**：注释解释——因为 `get_db` 是函数作用域，它的 teardown 会在响应发送前运行，所以这里选择在会话仍打开时**内联** `finish()` 完成提交与发布，而不是等依赖析构。这是与第 2 节"commit-before-response"语义咬合的细节。

`EDITOR_ENTITIES` 白名单限定了哪些实体的写会触发即时同步（biz-domain / dataset-meta / metric-lib / metric-caliber / verified-query 等）；datasource 本身只需 display 元数据，不参与图投影。

### 4.2 路径 B：weave-task 任务化编织

`semantic_config/routers/weave_task_router.py` 定义了任务端点：

```python
@router.post("/submit")   # 提交编织任务 -> publisher.submit_task(db, payload, principal, scope)
@router.get("")           # 分页列出任务 (list_page)
@router.get("/{task_id}") # 查任务状态 (service.get)
@router.post("/{task_id}/kill")  # 终止任务 (service.kill)
```

注意 `submit` 走的是 `publisher_for_request(request)` 拿到的 publisher（CM 侧重写版本），而 list/get/kill 走纯编辑层的 `weave_task_service`。这与 `weaving/integration.py` 的 `mount_editor()` 逻辑一致：在统一服务进程里，**CM 会用自己显式的 `import/excel` 与 `weave-task/*` 路由覆盖 semantic_config 自带的同名路由**（见 `overrides` 集合），standalone semantic_config 进程（`main.py`）则用自己那份。这解释了为什么 README 说 weave 会"in-process 调用 CM 的语义导入逻辑"——统一进程里二者本就在一个应用内。

任务状态记录在编辑表的 `weave_task` 表里（`weave_task_repo.py`），CLI 的 `qwenpaw-data semantic weave submit --wait` 就是轮询这张表直到终态（success/failed/killed）。

## 5. 编织内核：`run_semantic_import_impl` 五步

无论路径 A 还是 B，最终落到 `graph/semantic_import_service.py` 的同步内核。它的输入是一份 `SemanticImportRequest`：

```python
@dataclass
class SemanticImportRequest:
    datasource_id: str; datasource_name: str
    domains: list[dict]; datasets: list[dict]; dimensions: list[dict]
    metrics: list[dict]; formulas: list[dict]; columns: list[dict]
    mode: str = "FULL"
    owner_id: str = "__global__"       # 编织写的是全局共享 MG
```

内核 `_run_semantic_import_impl(driver, request, progress)` 严格按**五步**顺序执行，这个顺序本身就是"语义接地"的依赖链：

```mermaid
flowchart LR
    M0["FULL 模式: 先清后写<br/>drop_semantic/physical_for_datasource"] --> M1["① 逻辑层<br/>domain→dataset→dimension→metric→formula→column"]
    M1 --> M2["② 逻辑关系<br/>link_logical_relationships"]
    M2 --> M3["③ 物理层<br/>datasource→tables→columns→joins"]
    M3 --> M4["④ 接地 ground_semantics<br/>逻辑 Metric→物理 Column<br/>(MAPS_TO/MEASURED_BY)"]
```

```python
# 1) FULL 模式先清后写(幂等重建的关键)
if request.mode == "FULL":
    result.dropped += drop_semantic_for_datasource(driver, request.datasource_name)
    result.dropped += drop_physical_for_datasource(driver, request.datasource_name)

# 2) 逻辑层:domain -> dataset -> dimension -> metric -> formula -> column
for domain in request.domains:   semantic_writer.upsert_domain(...)
for dataset in request.datasets: semantic_writer.upsert_dataset(...)
... (dimension / metric / formula / dataset_column 同理)

# 3) 逻辑层内部关系:domain/dataset/metric/dimension 之间的连接
semantic_writer.link_logical_relationships(driver, request, owner_id=...)

# 4) 物理层:datasource -> tables -> columns -> joins
physical_writer.write_physical(driver, request, db_id=db_id)

# 5) 接地:把逻辑指标/数据集连到物理表/列(MAPS_TO / MEASURED_BY)
physical_writer.ground_semantics(driver, request, db_id=db_id)
```

**为什么顺序不能乱**：第 5 步 `ground_semantics` 要建立"逻辑 Metric → 物理 Column"的边，前提是第 2 步逻辑节点和第 4 步物理节点都已存在。这就是第 3 篇讲的"逻辑层 + 物理层靠关系接地"在写入时序上的体现。

**FULL vs 增量的分野**在第 1 步：`FULL` 会先 `drop_*_for_datasource` 删掉该数据源旧节点再全量重写；非 FULL 则只做 upsert（依赖 `id IS UNIQUE` 幂等覆盖）。两个 drop 函数是纯 Cypher `MATCH (n) WHERE n.datasource=$ds AND (n:Metric OR ...) DETACH DELETE n`，逻辑层删 `Metric/Dimension/Dataset/Formula/Domain`、物理层删 `PhysicalTable/PhysicalColumn/DataSource`——**清理是按标签精确限定的，绝不跨 MG/TG/KG**，因此编织重建不会误伤拓扑图或知识图。

## 6. 幂等重建、异步封装与进度回调

三个工程细节支撑了 weave 的可用性：

1. **异步封装**：内核是同步阻塞的（直接跑 Cypher），但 Web 层是 asyncio。`run_semantic_import_async` 用 `loop.run_in_executor(None, _run_semantic_import_impl, ...)` 把它丢进线程池，避免阻塞事件循环。这呼应第 2 篇 `.env.example` 里的 `QWENPAW_DATA_BLOCKING_GRAPH_WORKERS` 系列治理参数——图写入这类阻塞操作被纳入统一的受限线程池。
2. **进度回调永不破坏主流程**：`_tick()` 包裹 `progress(...)` 并 `except Exception: logger.exception(...)`。编织是长任务，前端靠 `WEAVE_CALLBACK_URL` 轮询/接收进度；但进度上报失败绝不能让整个导入回滚。
3. **`owner_id="__global__"`**：编织产物落在共享 MG（第 3 篇复盘提到的"MG 节点 owner_id 为 `__global__`"），因此是全 Workspace 可见的共享语义，而非个人空间。

## 7. 复盘：编织链路的坑与边界

- **编辑 ≠ 已入库**：用户改完 UI 里的指标，如果没触发即时同步（实体不在 `EDITOR_ENTITIES` 白名单）或同步失败，图里仍是旧语义。**排查"改了不生效"先分清楚是编辑层没存、还是 weave 没跑**。稳妥做法永远是再提交一次 `FULL` weave。
- **503 不等于回滚**：`publish_changes` 抛错时，SQL 已 commit（`before!=after` 后才发 503）。所以你会看到"图同步失败"但配置其实已保存——这是有意为之，恢复手段是重新编织，而不是以为没保存去重复录入。
- **`get_db` 必须 `scope="function"`**：若新写路由忘了这个 scope，commit 时机会漂移，`capture(before/after)` 的即时发布逻辑会失效或读到不一致快照。
- **`FULL` 是有破坏性的重建**：它先 `drop_*_for_datasource`。多实例并发对同一 datasource 同时跑 FULL 会互相删除——源码 TODO 明确写了"跨实例发布顺序协调尚未完成"。生产上应避免对同一数据源并发编织。
- **清理只限 MG 标签**：别担心 weave 会删掉 TG/KG；但也别指望 weave 会帮你同步文档知识（那是第 6 篇 KG 导入的职责）或用户图。编织只管 semantic/physical。
- **逻辑/物理两步解耦带来的半程失败**：若第 2~3 步成功、第 4~5 步异常，会出现"逻辑指标存在但没接地到物理列"，检索时该指标能匹配到定义却生成不了 SQL。定位接地问题时，要确认 `ground_semantics` 是否跑全。
- **路由覆盖的双进程心智**：`main.py`（standalone 编辑进程）与 CM 统一进程挂载的路由不同。调试 weave 行为差异时，先确认你连的是哪个进程——`mount_editor` 的 `overrides` 会替换 import/weave 端点。
- **凭据不进图**：datasource 的连接密钥只存编辑层密文，weave 投影的是"表/列/指标"结构，绝不会把密码写进 Neo4j。这是安全边界，扩展 writer 时务必保持。

---

**小结**：本篇走通了 Build 阶段——从 SQLite/Hologres 编辑层的请求级原子事务，到"编辑即发布（before/after 快照 diff）"与"显式 weave-task（FULL/增量）"两条入库路径，最终收敛到 `run_semantic_import_impl` 的"清理→逻辑层→逻辑关系→物理层→接地"五步内核。下一篇进入 Retrieve 阶段：`search_context` 如何把一句自然语言变成结构化语义上下文。
