# Auto Ontology 源码解析 08｜对外服务与 Ossie 互操作：把能力包成 API，把本体接入开放生态

> 系列第 08 篇。前七篇我们一直待在 Auto Ontology 的「内部」：摄取、编译、问答、可回答性、PII、预测。这一篇把镜头转向**对外**——`auto_ontology/server/` 如何把前面所有能力暴露成一组 REST/SSE 接口，如何用一个请求头划定信任边界，如何在断线、取消、并发这些真实世界的混乱里保证「答案一定落地」；以及它如何与 **Apache Ossie**（语义模型交换的开放标准）互操作，把编译出的本体导出成 Ossie 语义模型、又能从 Ossie 反向摄取。
>
> 服务层是那种「代码不难、但处处是坑」的地方。NVIDIA 在这块的注释密度高得反常——`chat/router.py` 光是模块 docstring 就写了 60 行，把并发模型、断线语义、图表气泡的保证一条条讲清楚。这不是啰嗦，而是**这些行为全都不符合直觉**：客户端断开了，任务却不取消；同一个会话第二个请求会被 409 拒绝；导航离开再回来，看到的还是同一场正在跑的推理。读完这一篇，你会理解一个「AI 问答服务」在 HTTP 层面到底要处理多少反直觉的边界。

---

## 一、应用骨架：一个 create_app，两个入口

整个 FastAPI 应用的装配集中在 `server/__main__.py`。它的结构值得先看一眼，因为里面藏着一个「为了 CI 而刻意分离」的设计。

```python
# server/__main__.py（要点）
def create_app() -> FastAPI:
    """构建 API app 但不启动它。
    与 main 分开，好让工具（OpenAPI spec 生成器、测试）
    能构造 app 并读取 app.openapi()，而无需启动 uvicorn。"""
    app = FastAPI(title="Auto Ontology API", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=[
        "http://127.0.0.1:3000", "http://localhost:3000",
    ], allow_credentials=True, ...)
    app.include_router(datasources_router, prefix="/api", tags=[...])
    # ... 十几个 router，全部挂在 /api 前缀下
    return app

def main() -> None:
    app = create_app()
    uvicorn.run(app, host="0.0.0.0", port=3001, log_config=None)
```

`create_app` 与 `main` 分离，是为了让 OpenAPI spec 生成器能在**没有数据库**的情况下构造 app 读 `app.openapi()`。这个意图在 `lifespan` 里被贯彻到底：

```python
@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 放在 lifespan 而不是 create_app 里，是刻意的——
    # OpenAPI spec 生成器构造 app 时根本没有数据库，
    # 若要求连库才能构造，CI 里的 spec 检查就崩了。
    # lifespan 只在 app 真正被 serve 时才跑。
    require_current_schema()   # 拒绝服务一个本 build 不认识的 schema 版本
    get_pool()                 # 预热 chat worker 池，首个请求不付冷启动
    try:
        yield
    finally:
        shutdown_pool()        # 退出前拆掉温热子进程，别泄露
        close_store()
```

两个细节体现工程成熟度：

1. **`require_current_schema()` 放在 lifespan 而非构造期**：既保证「真正对外服务时一定校验过 schema 版本」，又不破坏「无库构造 app 读 spec」的 CI 需求。同一个「校验时机」，因两个约束而精确落位。
2. **`get_pool()` 在 boot 时预热**：worker 池本身是懒加载的，但在这里提前初始化，意味着第一个 chat 请求不必付子进程冷启动的钱（后面细讲）。

router 的组织是「一个业务域一个包」，每个包内 `router.py`（HTTP 层）+ `service.py`（编排）+ 可选 `dal`（数据访问）。全部挂在 `/api` 前缀下，用 `tags` 在 OpenAPI 里分组：datasources、connections、chat、metadata、sql-attributes、semantic-compilation、zones、users、tags、rules、terms、**model-interchange**（Ossie）、search。

> 【配图位 1】Auto Ontology 服务层全景：中心是 `create_app`，向外辐射十几个 `/api` 域路由（chat / datasources / terms / model-interchange / search …），每个域内 router→service→dal 三层。用「星型辐射」结构图。

---

## 二、信任边界：一个请求头，和它背后的克制

`server/identity.py` 只有 40 行，却是整个服务层的安全基石。它定义了一个内部用户头：

```python
INTERNAL_USER_HEADER = "x-auto-ontology-user-id"

def resolve_internal_user(request: Request, *, required: bool) -> str | None:
    """返回由「可信私有网关」转发的 Auto Ontology user id。
    不走会话持久化的直接调用方可以不带头。
    FastAPI 绝不能公开可达，因为这个头在这里没有被独立认证。"""
    user_id = (request.headers.get(INTERNAL_USER_HEADER) or "").strip()
    if user_id:
        return user_id
    if required:
        raise HTTPException(status_code=401, detail="Authenticated conversation required")
    return None
```

这段代码的立场非常清醒，也是整套鉴权设计的核心：**FastAPI 本身不做认证**。它信任一个前置的私有 Next.js 网关——网关完成真正的身份认证（SSO/JWT），然后把 user id 通过这个头转发下来。因此有一条铁律：**FastAPI 绝不能公开可达**，否则任何人都能伪造这个头冒充任意用户。

这个头最初只在 chat 里用（记录是谁在对话），后来 tags 也要用（记录谁创建、谁最后重命名了标签），于是它被**上提到 `server` 顶层**——因为它属于「每个 router 都坐在其后的那个网关」，而不是 chat 独有。这是一次很自然的「按归属而非按首个使用者放置代码」的重构。

### 2.1 owner + role：谁能编辑一行

`server/owners.py` 在这个头之上实现了一套细粒度的编辑权限。核心模型是：**一个 owner 要么是一个账号，要么是一个组**。

- `decide_edit`：admin 永远可编辑；其他人当其角色持有该 permission 时可编辑。
- `can_edit_entity`：账号自己的角色够格 → 可编辑；否则看这行的 owner 是不是一个**包含该账号的组**，且组的角色持有该 permission——**组成员身份只在这一行上授予该组的权限**。于是一个「viewer」如果身处一个 admin owner 组，可以编辑这个组的行，却不会因此获得对其他行的访问。
- `enforce_edit`：两头都不满足就 403。但**没有头就不检查**——这又回到那条铁律：头的真实性由网关保证，FastAPI 只在私网可达。

这套设计的克制之处在于：它不试图在 FastAPI 里重建一套完整认证，而是明确「认证在网关、授权在这里」的分工，并用「无头即不检查」把「私网可信」这个前提写进代码逻辑。

### 2.2 响应信封：extra="allow" 防止「文档变更变成破坏性变更」

`server/responses.py` 统一了所有响应的外层信封（`data`/`count`/`total`），并有一条容易被忽视但很重要的约定：**每个模型都允许额外字段**（`ApiModel` 基类 `extra="allow"`）。

原因写在 docstring 里：FastAPI 默认会**丢弃** handler 返回的、模型未声明的字段。若不允许额外字段，那么「给模型加一个字段」这种本该只是文档层面的改动，就会因为旧模型把新字段丢掉而变成一次破坏性 API 变更。`extra="allow"` 让响应模型可以「落后于」实际返回，向前兼容。

---

## 三、Chat 流式：反直觉的并发与断线语义

`chat/router.py` + `chat/worker.py` 是服务层最复杂的部分，也是最能体现「真实世界混乱」的地方。它的模块 docstring 用四个小标题把行为讲透，我们逐一拆。

### 3.1 为什么是子进程：取消一段卡在 C 调用里的同步代码

先看 `worker.py` 的立足点。Agent 管线是**同步 Python**，大部分时间卡在 C 层调用里（psycopg、httpx、embedding 客户端）。**你无法从另一个 Python 线程中断这些 C 调用**——所以「取消」只能走操作系统层面：kill 进程。

这就是为什么每个 chat 请求跑在一个**预热子进程**里。相比「每请求 spawn 一个」，这里的改进是：**保留一个子进程在请求之间存活**。它 import 一次 agent、构建一次 retriever/connector 单例，然后在输入队列上循环：`("ask", question)` → 在输出队列上流式吐 agent 事件 → 回到 idle。冷启动成本只在**服务 boot** 和**每次取消（kill+respawn）**时支付，而非每请求支付。

```python
# worker.py：WarmPool 维持「恰好一个」预热待命 worker
# acquire()      —— 取走待命（若没有则同步冷启动一次）；不立即补位，
#                   因为调用方要决定这个 worker 是归还（自然结束）还是 kill（取消）
# return_alive() —— 请求自然结束；worker 还活着就放回待命，否则 spawn 新的
# replace()      —— 请求被取消；kill 掉，后台 spawn 一个新待命
```

注意「恰好一个待命」不等于「只能跑一个」：**并发没有上限**——第一个会话拿到预热 worker，额外的并发会话只是各付一次冷启动（`acquire()` 按需 spawn）。池只是保证「最多一个预热备用」。

### 3.2 并发模型：每会话一个槽，409 与孤儿抢占

槽（`_Slot`）按「认证用户 + conversation_id」为键（无状态调用则每请求一个唯一键，永不争用）。规则是：

- 槽空 → 请求运行。
- 槽被一个**客户端仍连着**的流占着（典型：第二个浏览器标签并发提交同一会话）→ 新请求 **HTTP 409** 拒绝。
- 槽被一个**孤儿流**占着（其 ASGI 客户端已断开、`client_alive` 已清）→ 新请求**抢占**：孤儿 worker 被 kill-and-replace，新请求拿走待命。

`_Slot` 里有三个 `threading.Event` 精确编排这套语义：`client_alive`（看门狗检测到断线时清）、`cancelled`（决定 finally 里是 replace 还是 return_alive）、`released`（闩锁，防止看门狗和 pump 两条路径重复释放）。

### 3.3 断线绝不截断答案

这是最反直觉、也是最重要的保证：**客户端断开（导航离开、切会话、关标签）只清 `client_alive`，不取消运行**。`_pump` 独立于任何 HTTP 连接持续排空 worker、把结果持久化，所以 agent 总会跑完，完整答案总会落进会话——无论有没有人还在看。

真正能杀死一个在跑的 worker 的只有两件事：显式的 `POST /chat/cancel`（Stop 按钮），或上面那个「新问题抢占孤儿槽」。想看一个你离开后仍在跑的运行，用 `/chat/watch` 重新附着。

`_Slot.buffer` 是这套「重放」能力的关键：它是一个**只追加**的日志，记录本次运行产生的每一个 SSE 事件，由 `_pump` 独立于 HTTP 连接填充。任意多个 `_stream_slot` 消费者（原提交者 + 任何 `/chat/watch` 重连）都从索引 0 重放它、再继续实时追尾——这就是为什么一个刷新的浏览器标签能接着看一场在它刷新前就开始的运行。

### 3.4 断线检测：为什么不用「写失败」

一个坑点写在 docstring 里：依赖「下一次心跳写失败」来检测断线**太慢**——内核会缓冲小写入，且断线触发的 `GeneratorExit` 只在响应对象被 GC 时才 fire，可能滞后几十秒。这会让槽被占着，把后续请求全逼成 409。

解法：**每请求 spawn 一个异步看门狗**，轮询 ASGI 的 `http.disconnect`，在一个轮询间隔（~100ms，`_DISCONNECT_POLL_S = 0.1`）内清掉 `client_alive`，为后续请求释放槽。

### 3.5 SSE 的两个响应头：no-store 与 X-Accel-Buffering

流式响应统一带两个头，且刻意共享（因为 `/chat/watch` 是 GET，是共享缓存唯一愿意存的那个）：

```python
_SSE_HEADERS = {
    "Cache-Control": "no-store",     # 不是 no-cache！
    "X-Accel-Buffering": "no",       # 阻止 nginx 缓冲流
}
```

用 `no-store` 而非 `no-cache` 的理由很实在：`no-cache` 允许存储、只要求复用前重新校验，而这些响应体里带着**用户的 SQL 和它返回的数据行**——绝不能被任何缓存存下来。`X-Accel-Buffering: no` 则是让 nginx 别把流缓冲起来（否则 SSE 会攒成一坨迟到）。

SSE 帧格式是 OpenAI 风格的 `data: {json}\n\n`，流以 `data: [DONE]` 结束。`_pump` 还会在 SQL 答案落地后**立即自己生成并持久化「图表/表格气泡」**（Message 2），作为独立的 `charts` SSE 事件流回——同样的保证：无论有没有浏览器标签还在，它都存在。

> 【配图位 2】Chat 并发与断线时序图：浏览器提交 → 抢占/占用会话槽 → WarmPool 给一个预热子进程 → `_pump` 独立排空事件写入 buffer + 持久化 → 客户端断线（看门狗清 client_alive，但 pump 不停）→ `/chat/watch` 重连从 buffer[0] 重放。强调「断线不取消」这条主线。

---

## 四、Ossie 互操作：让本体成为开放生态的一环

`server/model_interchange/` 实现了 Auto Ontology 与 **Apache Ossie**（语义模型交换开放标准）之间的双向转换。它依赖一个独立的转换包 `ossie_nvidia_auto_ontology`，暴露三个函数：`convert_auto_ontology_to_ossie`、`convert_auto_ontology_to_ossie_ontology`、`convert_ossie_to_auto_ontology`。

### 4.1 原生模型文档：两层结构

`schemas.py` 定义了交换用的 `AutoOntologyModelDocument`，它精确对应我们前几篇拆过的两层结构：

- **`data_layer`**：databases → schemas → tables → columns，外加 foreign_keys、joins。这是 Catalog 的物理层（第 02 篇）。
- **`semantic_layer`**：terms（含 columns_attributes）、semantic_fks、sql_attributes（按来源分 manual/table/sql/bridge_table 四类）、custom_analyses。这是编译出的语义层（第 03/04 篇）。
- **`zones`**：部署分区。

一个细节体现「往返无损」的用心：`ModelColumn.sample_values` 用 `list[Any]` 而非 `list[str]`——因为一个整数列的样本值往返时应当保持为数字，这样重新导入还能区分 `1` 和 `'1'`。

### 4.2 导出：三种形态

`export_model` 路由（`POST /model/export`）支持三种导出形态：

| 形态 | 触发 | 产物 | media type |
| --- | --- | --- | --- |
| 原生 Auto Ontology YAML | `format=auto_ontology` | 单个 YAML | `application/x-yaml` |
| Ossie 语义模型 YAML | `format=ossie` | 单个 YAML | `application/x-yaml` |
| Ossie 完整包 | `format=ossie` + `include_ontology` | zip（三个文档） | `application/zip` |

那个 zip 里是三个文件：`semantic_model.yaml`（语义模型）、`ontology.yaml`（把 terms 当作 concept 的本体）、`mapping.yaml`（把本体映射到语义模型）。mapping 用相对名 `./semantic_model.yaml`、`./ontology.yaml` 引用另外两个——所以它们必须在同一个 zip 里。`ExportRequest` 上有个校验器确保 `include_ontology` 只对 ossie 格式生效。

### 4.3 导出的两个「不可表达」难题

Ossie 的数据模型比 Auto Ontology 更受限，导出时要做两处妥协，源码把理由讲得很清楚：

**难题一：一个 term 代表多张表，但 Ossie 的一个 dataset 只能背靠一张表。** `_project_terms_onto_one_table` 的处理是——保留「承载该 term 最多列属性」的那张表，丢掉属于其他表的属性，好让没有任何字段引用 dataset 里不存在的列。它会为每个被降维的 term 打一条 warning 日志，说明「代表 N 张表，只导出 X，丢弃了 Y」。同时，`semantic_fks` 里那些引用了被丢弃属性的项也一并清掉，保持一致。

**难题二：Ossie 的 metric 是全局命名空间。** `_validate_ossie_metric_names` 检查 custom_analyses 是否有重名——Auto Ontology 里两个同名 custom analysis 可以共存，但作为 Ossie 的全局 metric 就冲突了。发现重名直接抛 `AutoOntologyConversionError`，路由翻译成 422「Cannot express this model as Apache Ossie YAML」。**宁可拒绝导出，也不导出一个语义已经损坏的模型。**

还有个韧性设计：`_dialect_by_database_name` 优先用 live connector 拿最精确的方言，但构建 connector 会连每个库，一个连不上就会拖垮整个导出。由于方言在导出里只是**信息性**的，所以一旦连不上，就退而用保存的连接设置里的方言——**不让一个不可达的库毁掉一次导出**。

### 4.4 导入：格式嗅探与「误判即删库」的防线

`import_model` 路由（`POST /model/import`）接受 multipart 文件上传或裸 YAML body。核心是 `detect_model_format` 的格式嗅探，它的注释揭示了一个惊人的风险：

```python
def detect_model_format(payload: Mapping[str, Any]) -> ModelFormat:
    """区分 Ossie 文档和原生 Auto Ontology 文档。
    只有根节点带有 Auto Ontology 自己的键，才读作原生；
    其余一律交给 Ossie 转换器（它会拒绝读不了的）。
    若把一个 Ossie 文档误读作原生，它会校验成一个「空文档」，
    而一次带 replace 的导入就会把整个 catalog 清空。"""
    if _AUTO_ONTOLOGY_ROOT_KEYS.intersection(payload):
        return ModelFormat.AUTO_ONTOLOGY
    return ModelFormat.OSSIE
```

这是「默认走更严格那条路」的典型：判定为原生的门槛是「必须出现 Auto Ontology 的根键」，否则一律当 Ossie 交给转换器。因为反过来（把 Ossie 当原生）的后果是灾难性的——空文档 + `replace=True` = **删库**。转换器会拒绝它读不了的东西，这个「拒绝」正是防线。

导入成功后，若 `embed=True`，`ImportEmbedBuffer` 会累积数据层/语义层的待嵌入行，最后 `flush_import_embeddings` 一次性写入两个 VDB collection（data VDB + semantic VDB）。这一步同样有 fail-safe：若 `EMBED` 的 API key 没配，它跳过 flush 并在 summary 里标 `skipped: true, reason: embed_api_key_missing`，而不是让导入失败。

> 【配图位 3】Ossie 双向互操作：左侧 Auto Ontology 两层模型文档（data_layer + semantic_layer）↔ 右侧 Ossie 三文档包（semantic_model / ontology / mapping）。导出方向标注两处降维（term→单表、metric 全局去重）；导入方向标注格式嗅探闸门（误判即删库的防线）。

---

## 五、这一层的设计底色

把服务层和 Ossie 互操作放在一起看，贯穿的仍是前几篇的那套价值观，只是落到了 HTTP 边界上：

- **明确信任边界，不越权重建**：认证在网关，授权在 FastAPI，用「无头即不检查」把「私网可信」写进逻辑。绝不在 FastAPI 里假装自己能独立认证一个头。
- **答案落地高于连接存活**：断线只清标志、不取消运行，buffer + 持久化保证完整答案总会落进会话。用户看到的是「网络抖动」，系统保证的是「推理不丢」。
- **拒绝优于损坏**：Ossie metric 重名直接拒绝导出；格式嗅探默认走更严格的 Ossie 路径以防删库；连不上库就降级用保存的方言而非毁掉导出。**宁可说「不行」，也不产出一个语义已坏的结果。**
- **向前兼容当作纪律**：`extra="allow"` 让加字段不成为破坏性变更；`create_app`/`lifespan` 分离让 CI 能无库读 spec。这些是「服务要长期演进」的隐形成本被提前付掉了。

---

## 六、本篇复盘：坑清单

1. **FastAPI 绝不能公开可达。** `x-auto-ontology-user-id` 头在服务端不做独立认证，公开等于允许任意伪造身份。它必须只坐在可信私有网关之后。
2. **schema 版本校验要放 lifespan，不放 create_app。** 否则 OpenAPI spec 生成器（无库构造 app）会在 CI 里崩。既要「serve 时必校验」，又要「构造时不依赖库」，只有 lifespan 能同时满足。
3. **取消同步 agent 只能 kill 进程。** 卡在 psycopg/httpx/embedding 的 C 调用无法被另一个 Python 线程中断——这是 WarmPool 用子进程隔离的根本原因，别试图用线程取消。
4. **worker 要在 boot 预热，且连接要能自愈。** `get_pool()` 提前 spawn 避免首请求冷启动；worker 里若 connectors 为空要**懒重解析**（在绑定 `ask_connectors` 之前），否则 store 启动时不可达会让这个子进程一辈子答不了问，直到 pod 重启。
5. **断线 ≠ 取消。** 客户端断开只清 `client_alive`，`_pump` 必须独立于 HTTP 连接跑完并持久化。把「断线」误当「取消」会让导航离开的用户丢失整个答案。
6. **断线检测别靠写失败。** 内核缓冲小写入 + `GeneratorExit` 依赖 GC，可能滞后几十秒。必须用异步看门狗轮询 ASGI `http.disconnect`（~100ms）主动清标志。
7. **SSE 用 `no-store` 而非 `no-cache`。** 响应体带用户 SQL 和数据行，`no-cache` 允许存储只要求重校验，仍会泄露。再加 `X-Accel-Buffering: no` 防 nginx 缓冲流。
8. **`buffer` 只追加、`released` 要闩锁。** 重放能力依赖 buffer 从索引 0 可读；看门狗和 pump 两条释放路径必须用 `released` 事件闩住，否则会双重释放 worker。
9. **响应模型一律 `extra="allow"`。** 否则 handler 返回的新字段会被 FastAPI 静默丢弃，把「加字段」这种文档改动变成破坏性 API 变更。
10. **导出 Ossie 前先降维 term。** 一个 term 代表多表，而 Ossie dataset 只背靠一表；不 `_project_terms_onto_one_table` 会产生引用不存在列的坏模型。降维要同时清理悬空的 semantic_fks 并打 warning。
11. **Ossie metric 重名要拒绝导出。** 全局 metric 命名空间容不下同名 custom analysis，直接抛 `AutoOntologyConversionError`→422，别导出一个语义损坏的模型。
12. **导入格式嗅探默认走 Ossie。** 只有出现 Auto Ontology 根键才当原生；把 Ossie 误读作原生会校验成空文档，`replace=True` 直接清空 catalog。这是「误判即删库」的防线，方向绝不能反。
13. **导出别让一个连不上的库毁掉整场。** 方言是信息性的，live connector 连不上就退回保存的连接设置。导入的 embed 同理：API key 缺失就跳过 flush 并在 summary 标注，而非失败。

---

> **下一篇预告（第 09 篇·收官）**：最后一篇回到「怎么把它跑起来」——从环境变量矩阵（四大模型角色、KumoRFM、VDB、网关）、`load_env` 的加载次序，到 Docker/部署形态、schema 版本迁移、以及把整个九篇系列做一次纵览复盘：Auto Ontology 用「两阶段引擎 + ReAct Agent + 确定性护栏 + 特种能力 + 开放互操作」这几块，拼出了一个「从企业元数据到可问答、可预测、可交换的本体」的完整闭环。我们会把散落在各篇的设计哲学收束成几条可复用的工程原则，作为整个系列的结尾。
