# QwenPaw-Data 实现细节系列 · 第 14 篇：安全模型与前端/CLI/发布治理

> 涉及源码：
> - `qwenpaw-data-auth/`（`permissions.py` / `authorization.py` / `authentication.py` / `local.py` / `token.py` / `password.py` / `breakglass.py` / `audit.py` / `server.py`）
> - `host/core/api/auth_middleware.py`（Host 侧三 ContextVar fail-closed）
> - `scripts/build_console.py`（三产物门户构建）
> - `qwenpaw-data-cli/commands/__init__.py`（CLI 命令组）
> - `scripts/verify.sh`（发布验证管线）

这是系列的收官技术篇。前面 13 篇把功能拆开讲透了,这一篇回答"要把它真正部署给企业用,守住哪些线":**谁能访问(Authorization)、令牌可信吗(Authentication)、边缘怎么防(CORS/CSRF/rebinding)、危险操作怎么兜(Breakglass)、界面与命令行怎么发(Console/CLI)、发布前怎么验(verify.sh)**。安全设计的基调在 `authorization.py` 顶部一句话说尽:**"Token claims are treated only as identity hints. Status, revocation, role and scope are resolved from the control-plane database on every request."**

## 1. RBAC:四档角色 × 一张权限矩阵

`qwenpaw-data-auth` 是被 Auth 服务、Host、CM(DataBridge)三方共享的统一库。权限核心是一个**纯函数式的静态矩阵** `PERMISSION_MATRIX`,把 `(role, resource) → bool` 写死:

```python
def check_permission(role: str, resource: str) -> bool:
    return PERMISSION_MATRIX.get(role, {}).get(resource, False)   # 缺省 False = 默认拒绝
```

角色分 platform_admin / tenant_admin / ws_admin / member,资源涵盖 `mg:read/write`、`datasource:*`、`skill:publish/install`、`snapshot:rollback_*`、`raw_cypher`、`semantic_weaving`、`ops:logs` 等。矩阵差异之处就是权限设计的用意:

| 资源 | tenant_admin | ws_admin | member |
| --- | --- | --- | --- |
| `mg:write` / `datasource:write` | ✓ | ✓ | ✗ |
| `tg_kg:others_read`(读他人图) | ✓ | ✓ | ✗ |
| `raw_cypher` / `semantic_weaving` / `excel_import` | ✓ | ✓ | ✗ |
| `skill:publish` | ✓ | ✓ | ✗(可 install) |
| `ops:logs` | ✓ | **✗** | ✗ |
| `snapshot:rollback_mg` | ✓ | ✓ | ✗(可 rollback_self) |

member 能读 MG、装 skill、给自己建快照,但**写图、改数据源、跑原语 Cypher、发布技能统统不行**;ws_admin 与 tenant_admin 几乎等权,唯独 **`ops:logs` 对 ws_admin 关闭**——运维日志是租户级敏感面,下放到工作空间管理员会跨空间窥探。

`permissions.py` docstring 有一条铁律:

> Both the Python backend and the TypeScript frontend maintain identical copies of this matrix. Any change here MUST be mirrored in `frontend/src/auth/permissions.ts`.

前后端各持一份矩阵(前端只为 UI 即时禁用,后端才是真裁决),改一处必改另一处,否则会出现"前端按钮可点、后端 403"的体验裂缝。**默认拒绝 + 双份同步**是这套 RBAC 的两块基石。

## 2. 令牌只当线索:每请求重解析 + fail-closed

`AuthorizationContext` 把"身份线索"与"实时权限"分开:`role` 是跨租户最高角色(仅展示/审计用),`active_workspace_role` 才是当前工作空间的授权依据,还带 `admin_workspace_ids` 集合。`can_manage_workspace` 只看这两者组合:

```python
def can_manage_workspace(self, workspace_id):
    return self.role == "tenant_admin" or (
        self.role == "ws_admin" and workspace_id in self.admin_workspace_ids)
```

即便令牌里写了 admin,数据库没绑定该 ws 的管理权也白搭。撤销状态解析有个防御细节:

```python
def _timestamp(value):
    ...
    except (TypeError, ValueError):
        return float("inf")   # 损坏的撤销记录 = 令所有旧 token 立即失效,绝不放行
```

令牌提取也处处 fail-closed:`extract_token` 里"**带 Authorization 头时,坏头绝不回落到 cookie**"(非 Bearer 直接给空 token,判无效);`request_identity_payload` 的 docstring 写"**Fail closed on supplied credentials; delegation requires an opted-in path**"——租户 JWT、静态 API token、本地身份在此一处解析,外部提供的凭据永远不会误落到"本机免登录"通道。这就是 scoped API key 的落点:密钥经 `secrets.compare_digest` 恒时比对(`service_secret_ok`),Host 的 `auth_middleware` 再叠加三个 ContextVar(tenant/ws/user),任一缺失即退回匿名默认——**默认最小,不猜测**。

每 workspace 独立 Neo4j 则把"数据作用域"物理化:CM 侧靠 `x-neo4j-database` 头切库(第 6 篇),Host 侧 workspace_endpoint 有 `allowed_hosts` 白名单;跨库查询在连接层就被隔开,配合行级 scope 谓词,越权访问需要同时突破"库隔离 + 矩阵 + 令牌作用域"三道。

## 3. 服务端代签:临时访问令牌

Host 的 cron / IM worker 这类后台任务没有用户会话,却要代表用户访问 CM。`audit.py` 的 `EVENT_TYPES` 里有 `service_access_issued` / `service_access_denied`——这是**服务端代签(secret 保护)颁发短期访问令牌**的审计点。第 12 篇 `SettlementManager._resolve_access_token` 里的 `generate_temporary_token(identity)` 正是它的消费者:检测后台任务需要以用户身份调 CM 时,由 Auth 用 `service_secret` 代签一个临时 token,用完即弃、全程留痕,而不是给 worker 塞一把长期有效的万能钥匙。

## 4. Breakglass:原语 Cypher 的一次性授权

`raw_cypher`(直接跑 Cypher)是权限矩阵里最危险的一格。系统没把它给 member,即便 tenant/ws admin 拥有 `raw_cypher` 位,真正执行还要过 `breakglass.py` 的**一次性平台签发授权**:

```python
def raw_query_digest(cypher, params):
    payload = json.dumps({"cypher": cypher, "params": params}, sort_keys=True, ...)
    return hashlib.sha256(payload.encode()).hexdigest()    # 授权绑定到"这条具体查询"

def issue_raw_cypher_grant(..., query_digest, ttl_seconds):
    ttl = max(30, min(int(ttl_seconds), 900))              # 硬夹在 [30, 900] 秒
    token = secrets.token_urlsafe(32)
    ... token_hash=_token_hash(token) ...                  # 库里只存哈希,不存明文
```

三个设计要点:① 授权与 `query_digest`(排序后哈希,查询+参数完全一致才算同一条)绑定——批了这条不能拿去跑别条;② TTL 被 `max/min` 死夹进 30–900 秒,防"永久授权";③ 存的是 token 的 SHA-256,泄露库也拿不到可用令牌。审计事件 `raw_cypher_grant_issued/consumed/revoked` + `raw_cypher_executed` 全程记录。`audit.py` 的写日志本身也防泄漏:

```python
except Exception:
    # Driver exceptions may embed DB passwords/SQL parameters. Do not log them.
    logger.error("Failed to write audit log for event=%s", event_type)
```

## 5. 边缘控制:CSRF / DNS rebinding 防线

`local.py` 的 `is_safe_loopback_request` 是本机免登录通道的护城河,专防 DNS rebinding 与 CSRF:

```python
def is_safe_loopback_request(request) -> bool:
    """Use the actual ASGI peer, not forwarded headers; defend against rebinding."""
    if not request.client or not _loopback_ip(request.client.host):
        return False                                       # 认真实 TCP 对端 IP
    if any(h in request.headers for h in ("forwarded", "x-forwarded-for",
                                          "x-forwarded-host", "x-forwarded-proto")):
        return False                                       # 出现转发头直接拒:头可伪造
    hosts = request.headers.getlist("host")
    if len(hosts) != 1 or any(c in hosts[0] for c in "/?#\\ \t\r\n"):
        return False                                       # Host 唯一且无非法字符
    if not _safe_local_url(f"{request.url.scheme}://{hosts[0]}"):
        return False
    for name in ("origin", "referer"):
        values = request.headers.getlist(name)
        if len(values) > 1 or (values and not _safe_local_url(values[0])):
            return False                                   # Origin/Referer 必须同源且唯一
    return request.headers.get("sec-fetch-site", "") not in {"cross-site"}  # 跨站直拒
```

测试用例印证了它的严苛:`X-Forwarded-For: 127.0.0.1` 会被拒(伪造对端),`Origin: https://attacker.example` 或 `null` 被拒,`localhost.attacker.example` 这种后缀伪装被拒,`Sec-Fetch-Site: cross-site` 被拒。**信任 ASGI 握手层拿到的 `request.client.host`,而非任何请求头**——这是反 rebinding 的教科书做法。

CORS 在 `server.py` 装配:`allow_origins=origins`,且 **`allow_credentials=bool(cfg.cors_allowed_origins)`**——只有显式配了允许的源才开凭证(cookies),避免"通配源 + 带 cookie"的经典组合漏洞。`_origin()` 把 URL 规整成 scheme://host[:port] 做精确比对。

```mermaid
flowchart TD
    S["边缘请求审查"] --> C1{"真实 peer IP 是 loopback?"}
    C1 -->|否| X["拒绝"]
    C1 -->|是| C2{"出现 X-Forwarded-* ?"}
    C2 -->|是| X
    C2 -->|否| C3{"Host 唯一 & 无非法字符 & 本地 URL?"}
    C3 -->|否| X
    C3 -->|是| C4{"Origin/Referer 同源 & 唯一?"}
    C4 -->|否| X
    C4 -->|是| C5{"Sec-Fetch-Site == cross-site?"}
    C5 -->|是| X
    C5 -->|否| OK["全过 → 允许本机免登录<br/>非本机走 JWT/cookie + CORS 白名单"]
```

## 6. 前端 / CLI / 发布治理

**Console 门户**:`build_console.py` 把三个浏览器应用打进 Python wheel,docstring 点出价值——**"end users need no Node.js"**。三产物分别来自不同前端与 mode:

```python
for name, frontend, mode in (
    ("databridge",  ROOT / ".../qwenpaw-data-context/frontend", "console"),      # React19 DataBridge
    ("chat",        PACKAGE / "frontend", "production"),                          # React18 chat
    ("chat-embed",  PACKAGE / "frontend", "embed"),                               # 嵌入版
):
```

`chat-embed` 用相对 asset base + hash routing,专为"把 bundle 挂到宿主深路径静态目录"的场景。构建前有一处安全细节:`env = {k:v for k,v in os.environ.items() if not k.startswith("VITE_")}` + `env.pop("SERVICE_BASE_URL")`——**剥掉环境变量再构建**,防止开发期的后端地址/密钥被 vite 注入进公开产物。每个产物还顺手拷 `LICENSE`/`NOTICE`(合规)。

**CLI 命令组**:`commands/__init__.py` 是极简注册表:

```python
COMMANDS = [datasource, semantic, doctor, run, chat, plan, execute, migration]
```

覆盖数据源管理、语义导入、`doctor` 自检、`run/chat` 会话、`plan/execute`(第 9 篇的 CLI 侧编排语义)、以及第 12 篇 RSI 落库走的 `migration`。`mcp.py` 单独存在,对接第 6 篇 MCP 桥接。

**发布治理**:`scripts/verify.sh`(`set -euo pipefail`)是标准闸口,三步:

```
1. python -m compileall over packages/, scripts/, examples/   # 全量语法编译
2. uv run pytest -q                                            # 单测
3. API server smoke: 起 serve.py → curl /api/health → 停       # 端到端冒烟
   (--frontend 追加 npm lint+build; --skip-smoke / --smoke-port 可调)
```

冒烟测试不依赖模型 API(呼应第 2 篇的确定性 smoke),确保"服务至少起得来、健康检查通得过"。配合仓库的 SBOM、依赖审计、版本检查(第 1/2 篇的 monorepo 治理),构成发布前的统一验证面。

## 复盘

- **令牌=线索,库=真相**:角色/作用域/撤销每请求从控制面 DB 重解析;别信 JWT 里的 role 快照。撤销时间戳损坏返回 `inf`(让旧 token 全废)而非放行——fail-closed。
- **默认拒绝 + 前后端双份矩阵**:`check_permission` 缺省 False;改 `permissions.py` 必须同步 `permissions.ts`,否则 UI 与后端判定漂移。
- **`ops:logs` 不下放 ws_admin**:运维日志是租户级面;最小权限不是"能读就能写",逐格抠。
- **带 Authorization 头就不回落 cookie**:`extract_token` 里坏头给空 token;scoped key/service_secret 用 `compare_digest` 恒时比较防时序侧信道。
- **Breakglass 三锁**:授权绑 `query_digest`(排序哈希)、TTL 死夹 30–900s、库里只存 token 哈希——`raw_cypher` 位也不等于随便跑。
- **审计日志会反噬**:`log_event` 失败时不打印驱动异常(可能含 DB 密码/SQL 参数),只记 `event_type`。
- **只信 ASGI peer IP**:本机免登录拒绝一切 `X-Forwarded-*`、校验 Host/Origin/Referer 同源唯一 + `Sec-Fetch-Site`;这是反 DNS rebinding 的关键,别用请求头判"是否本机"。
- **CORS 凭证需白名单**:`allow_credentials` 仅在配了 `cors_allowed_origins` 时开;别对 `*` 开 cookie。
- **前端构建剥 env**:`build_console.py` 清 `VITE_*`/`SERVICE_BASE_URL` 再打包,防内部地址/密钥泄进公开静态资源;embed 版走相对 base + hash 路由。
- **发布过 verify.sh**:`compileall → pytest → /api/health 冒烟` 是底线闸口,改后端必跑,改前端加 `--frontend`。

**小结**:收官篇把贯穿全系列的隔离思想收束成一个连贯的安全模型——RBAC 矩阵定"能做什么",令牌+每请求重解析定"你是谁、还剩多少权",Breakglass 给最危险能力套上一次性笼子,边缘控制挡住 rebinding/CSRF,`verify.sh` + 剥 env 的 Console 构建 + CLI 注册表保证发布可控。至此,14 篇从"项目哲学 → 运行时 → DataBridge 三图五阶段 → Host 编排引擎 → 技能/安全"的完整实现链路已逐层拆解完毕。请配合 `00-系列索引.md` 按图索骥,或直接对照 `packages/` 源码二次开发。
