# QwenPaw-Data 实现细节系列 · 第 7 篇：Host 全景与会话/领域模型

> 从本篇起进入第三部分——**Host 编排引擎**。DataBridge 管"知道什么、能查什么"，Host 管"怎么把一句话变成一个可追溯的分析结果"。本篇是 Host 的总纲：应用怎么装配、请求怎么鉴权、以及支撑一切的**领域模型**（Session / Chat / Identity / SOP / 人机命令）。后续 5 篇都在这些对象之上展开。
>
> 涉及源码：`api/{app,auth_middleware,deps,errors}.py`、`api/routers/*`、`domain/{session,chat,identity,sop,preference,clarification,chat_command,tool_confirmation}.py`、`session/store.py`、`repositories/*`。

## 1. `create_app()`：一个 FastAPI，两套路由契约

Host 的入口是 `api/app.py` 的 `create_app()`，模块底部直接 `app = create_app()`——**import 即装配**。它做四件事：

```python
def create_app() -> FastAPI:
    app = FastAPI(title="QwenPawData Host", version="0.1.0", lifespan=lifespan)
    app.middleware("http")(auth_middleware)          # 1) 全局鉴权门
    app.add_middleware(CORSMiddleware, ...)          # 2) CORS(在 auth 之后加=最外层)
    app.add_exception_handler(HTTPException, http_exception_handler)  # 3) 统一错误体
    app.include_router(api_router)                   # 4) 双路由树
    app.include_router(legacy_api_router)
```

**双路由树**是个容易被忽略的兼容设计（`api/routers/__init__.py`）：

```python
api_router = APIRouter(prefix="/api")           # 0.4 新契约：/api/... 不带版本
legacy_api_router = APIRouter(prefix="/api/v1")  # 0.3 OSS 契约别名：/api/v1/...
_include_native_routes(api_router)
_include_native_routes(legacy_api_router)         # 同一批路由挂两遍
legacy_api_router.include_router(compat.router)   # 仅 legacy 多一层 bridge 兼容端点
```

同一个 `_include_native_routes` 把 20+ 个 router（sessions/chats/plan/sop/artifact/clarification/steer/tool_confirmation/skills/settlement/…）挂到 `/api` 与 `/api/v1` 两个前缀下。第 5~6 篇 DataBridge 用的是 `/api/v1/cm`，Host 用的是 `/api/v1/*` 与 `/api/*`——**"双引擎、统一 `/api/v1` 契约"**在代码层就是这两行 `include_router`。二次开发加新端点时，务必同时理解它会在两个前缀下出现。

```mermaid
flowchart LR
    HTTP["HTTP 请求"] --> MW["auth_middleware<br/>三 ContextVar (fail-closed)"]
    MW --> RT{"路由树"}
    RT -->|/api/...| N["native routers"]
    RT -->|/api/v1/...| N
    RT -->|/api/v1 额外| COMPAT["compat router"]
    N --> DOM["domain: Session/Chat/SOP/ChatCommand"]
    DOM --> REPO["SQL repositories / JSON session store"]
```

## 2. `lifespan`：装配顺序即依赖顺序

`create_app` 只接线，真正启停 subsystem 在 `lifespan`。它的顺序是一条严格的依赖链：

```python
validate_legacy_store_mode(); validate_startup_configuration()   # 配置自检先行
config = AuthConfig.from_env()
app.state.auth_config = await asyncio.to_thread(bootstrap_local, config)  # 身份平面最先
await reset_engine(); await init_db()                            # Host 表建好
for application in applications().values(): await application.startup(app, cleanup)
recovery = ChatRecovery(get_session_factory()); await recovery.start()  # 崩溃会话恢复
channel_manager = await ChannelManager.from_config(); await channel_manager.start_all()
await get_workspace_manager().start()                            # 工作区(第10篇)
cron_manager = CronManager(...); await cron_manager.start()      # 定时任务
tracer_install(); tracer_score_flusher.start()                   # tracing(第12篇)
yield
```

**最精妙的是 `AsyncExitStack` 的用法**——注释点破了原因：

> Register cleanup before starting each service: initialization can fail or be cancelled after allocating resources, before reaching yield.

即每启动一个子系统，**先 `cleanup.push_async_callback(...)` 注册它的逆操作，再 `await start()`**。这样即便第 5 个子系统启动失败，前 4 个已分配的资源仍会被逆序释放。这是长生命周期服务里防"半启动泄漏"的教科书模式，比"先全启动、最后统一 try/finally"稳健得多。`bootstrap_local` 之所以排在 `init_db` 之前，注释也说了："Host 表与控制面 DB 共用，每个请求都要对着它鉴权"——**身份先于业务**。

## 3. 鉴权门：`auth_middleware` 与 ContextVar 三件套

`api/auth_middleware.py` 的 docstring 是全篇的安全纲领：

> every request is authenticated ... Invalid, forged or ambiguous credentials are rejected on every path; nothing falls back to the local administrator.

三个 `ContextVar` 承载请求态：

```python
principal_ctx:  ContextVar[Principal]     = ContextVar("host_principal_ctx", default=ANONYMOUS_PRINCIPAL)
identity_ctx:   ContextVar[Identity|None] = ContextVar("host_identity_ctx",  default=None)
access_token_ctx: ContextVar[str|None]    = ContextVar("host_access_token_ctx", default=None)
```

**默认即匿名**（`ANONYMOUS_PRINCIPAL`，role="anonymous"）——注释强调"Unbound context is anonymous: code outside the gate never sees an admin"。这是 **fail-closed** 的地基：没经过鉴权门的代码路径拿到的永远是匿名，绝不会误继承管理员身份。三种凭证模式：

- **本地模式**：安全 loopback 对端无凭证 = 保留的本地管理员；一旦配了 `QWENPAW_DATA_API_TOKEN` 则必须带（第 2 篇 `start_local.py` 里非 loopback 强制 `--require-auth` 就是逼进这条）。
- **多用户模式**：只认 `qwenpaw_data_access` cookie 或 Bearer JWT。
- **`X-User-Id` 代签**：需要有效 service secret（第 14 篇服务端代签细讲）。

`_EXEMPT_PATHS = {/health, /api/v1/health, /favicon.ico}` 完全免鉴权；`_PUBLIC_PATHS`（auth/status）则"凭证合法就给真 principal、否则匿名"。`access_token_ctx` 有个关键约束——注释写"**只存调用者验证过的用户 JWT，绝不存 API token 或 service secret**"，且额外维护一张进程级 `_identity_access_tokens` 表，让非 HTTP 路径（IM channel）也能取到 token 回调 API。

## 4. Identity：三元组是全系统的租户坐标

`domain/identity.py` 小得惊人，却是理解 Host 一切隔离的钥匙：

```python
@dataclass(frozen=True)
class Identity:
    user_id: str; tenant_id: str; workspace_id: str
    @classmethod
    def from_principal(cls, principal): 
        return cls(user_id=..., tenant_id=..., workspace_id=principal.active_workspace_id...)
```

`frozen=True` + `__post_init__` 三段非空校验——**Identity 是不可变的租户坐标**，从 auth 层的 `Principal` 收窄而来（取 `active_workspace_id`）。Session、Chat、Attachment、路径作用域（第 10 篇 `paths.py` 的 tenant/workspace/user/session）全都嵌一个 Identity。workspace 隔离、Neo4j userspace（第 6 篇 owner_id）、行级 scope 谓词，本质上都是这个三元组在不同层的投影。**要加新的隔离维度，先动 Identity。**

## 5. Session：状态机 + 权限矩阵 + 分叉

`domain/session.py` 是丰富领域对象（非贫血 DTO），把规则都封在方法里。三个要点：

**5.1 读扩散、写收敛的权限**：`can_read` 按 `share_scope`（`none|workspace|tenant|anyone`）逐级放开，`can_write` 永远只有 `is_owner`。也就是"**共享可以让别人看，但绝不能让别人改**"——fork（5.3）才是别人基于你的会话继续的唯一途径。

**5.2 一个会话同时只允许一个活跃 chat**：`open_chat` 一进来就 `if has_active_chat: raise RuntimeError("CONFLICT: session already has an active chat")`；`soft_delete`、`fork` 同样有这条守卫。这把"并发写同一会话"的竞态从领域层就堵死，而不靠数据库锁。此外 `open_chat` 里 `chat_count==0 且无标题` 时才 `derive_session_title(text)` 自动命名，且 datasource 一旦绑定就**只增不改**（`bind_datasource` 不匹配直接 `VALIDATION: datasource_id mismatch`）。

**5.3 fork 的可复现语义**：`fork(at_chat=...)` 要求目标 chat 已 `completed` 且有 `agent_state`，新会话 `chat_count=at_chat.sequence`、`parent_session_id=self.id`、`forked_from_chat_id=at_chat.id`。这构成一条**会话血缘链**——第 10 篇产物溯源、第 12 篇 RSI 都要顺着 `parent_session_id` 回溯。

## 6. Chat：一次问答的生命周期与心跳

`domain/chat.py` 建模"用户一句话触发的这轮 agent 执行"。状态机很清晰：`ACTIVE=("running",)`，`TERMINAL=("completed","failed","canceled")`。`Chat.start()` 里有个细节——`text` 为空但有 `attachments` 也允许（纯图片提问）。

最能体现"分布式执行安全"的是 **心跳**：

```python
def is_heartbeat_fresh(self) -> bool:
    at = self.heartbeat_at or self.started_at
    ttl = get_settings().stream.heartbeat_ttl_seconds
    return at is not None and utcnow() - at <= timedelta(seconds=ttl)
```

Agent 执行是长任务且可能在别的进程/容器里跑。Host 靠 `heartbeat_at` 判断"这轮 chat 的 runner 还活着吗"——心跳过期 = 判定失联，`ChatRecovery`（§2 启动的那个）据此把僵尸 chat 收尾。`last_sequence_number` 则是 SSE 事件流的水位线（第 11 篇断线重放靠它）。`cancel/mark_failed/mark_status` 都会先 `is_active()` 守卫再迁终态，避免重复结束。

## 7. 领域命令：人机协同的统一入口

steer / clarification / tool_confirmation / ui / plan 这些"用户在执行中途干预"的动作，被统一抽象成 **`ChatCommand`**（`domain/chat_command.py`）：

```python
@dataclass
class ChatCommand:
    kind: str  # cancel | steer | clarification | plan | tool_confirmation | ui
    status: str = "waiting"
    steer / clarification / plan / tool_confirmation / ui: dict | None
```

每种干预一个工厂方法（`for_steer` / `for_clarification` / `for_tool_confirmation` / `for_ui` / `for_plan`），并各自带**输入校验**——例如 `for_tool_confirmation` 强制 `decision ∈ {approved, denied}`，`for_ui` 按 `status ∈ {executed, failed, rejected}` 要求带 `result` 或 `error`。命令以 `status="waiting"` 落库（`repositories/chat_command` + `session/store`），由正在运行的 agent 在轮次边界拉取消费。**这就是第 11 篇"命令队列"的领域模型底座**：把五花八门的人机交互收敛成一张 `ChatCommand` 表 + 一个消费循环，而不是为每种交互单开一条通道。

`domain/clarification.py` 里 `automatic_clarification_result` 的 `ABSENT_USER_CLARIFICATION_TEXT` 特别值得一读——当用户不在（超时/离线）时，它给 LLM 的指令是"这不是任何选项；能在不违背规则、不编造事实的前提下继续就自己选定并写明假设，缺了就做不下去就停止本轮，**不要再问用户、不要再调用本工具**"。这是 human-in-the-loop 的兜底哲学：**人缺席时，系统要么保守自主、要么干净停止，绝不空转追问**。

## 8. SOP：可移植的执行计划契约

`domain/sop.py` 定义了 Host 编排的核心数据结构（第 9 篇深入执行引擎，这里只看模型）。docstring 强调"**Portable SOP structure, independent of live task state**"：

```python
class SOPNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str | None; name: str; description: str; expected_outcome: str
    deps: list[str] = Field(default_factory=list)

class SOP(BaseModel):
    """OSS SOP wire contract; never accepts execution state or completed outputs."""
    @model_validator(mode="after")
    def validate_dependencies(self):
        # 补默认 node_id → 查重 → deps 引用校验 → TopologicalSorter 环检测
```

两个设计点：`extra="forbid"` + docstring "never accepts execution state"——**SOP 是纯计划契约，运行态（哪个节点完成了）绝不混进 wire 格式**，执行状态是 `task_graph`/`dag_store`（第 9 篇）的事。`validate_dependencies` 在模型层就用 `graphlib.TopologicalSorter` 做**环检测与依赖引用校验**，非法 DAG 根本进不了系统。`from_yaml/to_yaml`（`allow_unicode`）说明 SOP 可序列化为人可编辑的 YAML——这正是第 13 篇 Skill 里 workflow 的载体。

## 9. 存储：SQL repositories + JSON-backed session store

Host 领域对象的持久化分两层。控制面（Identity/Session/Chat/ChatCommand）走 **SQLAlchemy repositories**（`repositories/*` + `db/tables.py` 的 `ChatRow` 等，`clarification.py` 直接 import `AsyncSession`），这是生产多实例的正式路径。而 `session/store.py` 另有一个 **"Small JSON-backed session store for standalone"**——`_sanitize` 文件名、`write_atomic` + `file_lock` 落 JSON 文件，`_content_blocks` 把 agent 消息归一成 `text/thinking/tool_use/tool_result` 块。

这印证了第 2 篇"OSS 单机可跑"的取舍：**standalone 场景可以不依赖重型 DB，用文件 store 存会话历史**；而 `validate_legacy_store_mode`（§2）负责在两种存储模式间把关。`_content_blocks` 对 tool 消息的规整，也正是第 8 篇 AgentScope 消息块与前端展示之间的公共格式。

## 10. 复盘：Host 装配与领域层的坑与边界

- **`/api` 与 `/api/v1` 是同一批路由**：写客户端/文档时别以为它们是两套东西；新 router 进 `_include_native_routes` 会同时出现在两前缀。只有 `compat.router` 是 legacy 独有。
- **鉴权默认匿名=fail-closed**：任何绕过 `auth_middleware` 的路径（后台任务、channel 回调）必须显式绑定 principal，否则 `get_identity()` 抛 401。别指望"没设 context 就是管理员"——恰恰相反。
- **`bootstrap_local` 必须早于 `init_db`**：身份表与业务表共用控制面 DB，顺序错了鉴权无从建立。改 lifespan 顺序时保持"身份→引擎→业务子系统"。
- **AsyncExitStack 的注册顺序**：cleanup 要 `push` 在 `start` 之前。新增子系统若忘了注册逆操作，半启动失败会漏资源。
- **一会话一活跃 chat 是硬约束**：并发 `open_chat` 第二条会 `CONFLICT`。批量/自动化调用要串行化或先等前一轮终态，别绕过去直接写 store。
- **share_scope 只放开读不放开写**：想让他人续跑必须 fork，而不是给对方写权限。这是产物血缘与安全的双保险。
- **fork 只能从 completed + 有 agent_state 的 chat 发起**：对 running/failed chat 分叉会抛 `CONFLICT`。前端"从此处分叉"按钮要按 chat 状态禁用。
- **SOP 是纯计划、无运行态**：别把"节点执行结果"塞进 SOP 模型（`extra="forbid"` 会直接拒）。执行状态在 `task_graph`（第 9 篇）。
- **人机命令统一走 ChatCommand 队列**：新增一种交互（如自定义 UI 动作）应扩 `ChatCommand.kind` + 工厂校验，而非另起一条实时通道——否则第 11 篇的重放/持久化会漏掉它。
- **standalone JSON store 不抗多写**：`session/store.py` 用文件锁保单机原子性，但生产多实例必须走 SQL repositories。混用会导致会话历史分叉。

---

**小结**：本篇立起了 Host 的骨架——`create_app` 的双路由契约、`lifespan` 的"先注册清理再启动"装配链、`auth_middleware` 的 fail-closed 三 ContextVar，以及以不可变 `Identity` 为坐标、`Session`（权限/单活跃/血缘）与 `Chat`（状态机/心跳）为核心、`ChatCommand`（人机协同队列）和 `SOP`（纯计划 DAG）为两翼的领域模型。下一篇进入 Host 的"手"：AgentScope Agent 如何组装 native toolkit、Providers 如何管理模型偏好与凭据。
