# QwenPaw-Data 实现细节系列 · 第 10 篇：工作区隔离与产物溯源

> 涉及源码：
> - `host/core/paths.py`（`Paths` / `UserAgentPaths` 路径作用域）
> - `host/core/workspace/workspace_manager.py`（`QwenPawDataWorkspaceManager` 共享缓存与租约）
> - `host/core/workspace/docker_workspace.py`（`ManagedDockerBash` / `_SUPERVISOR` / `_REAPER`）
> - `host/core/artifact_paths.py`（`ArtifactPathContext` 模型↔宿主路径映射）
> - `host/core/orchestration/artifact.py`（`ArtifactItem` 产物索引模型）
> - `host/core/repositories/artifact.py`（`ArtifactRepository` 落库）
> - `host/core/api/routers/artifact.py` / `api/routers/files.py`（文件访问与分享）
> - `host/core/utils/workspace_file.py`（fd 固化的安全读取）

第 9 篇我们把 SOP/DAG 交给 Agent 一步步执行，节点产出文件后调用 `update_subtask(state='done')`。这一篇回答两个"执行完之后"的问题：**执行环境如何按 tenant/workspace/user/agent 隔离并复用**，以及**产出文件如何被索引、安全访问与分享**。这两个主题表面不相干，底层却是同一件事——**路径作用域**：所有隔离与溯源都建立在"`{home}/{tenant}/{workspace}/{user}/{agent}/workspace/...`"这一条路径骨架之上。

## 1. 一切从一条路径骨架开始

`paths.py` 定义了两个 frozen dataclass。`Paths` 是 AgentScope 侧的粗粒度视图（`home` + `session_id`），`UserAgentPaths` 才是多租户 Console 的完整作用域：

```python
@dataclass(frozen=True)
class UserAgentPaths:
    """Console paths: {home}/{tenant}/{workspace}/{user}/{agent}/workspace/..."""
    home: Path
    tenant_id: str
    workspace_id: str
    user_id: str
    agent_id: str
    session_id: str

    @property
    def user_root(self) -> Path:
        return self.home / self.tenant_id / self.workspace_id / self.user_id
    @property
    def agent_root(self) -> Path:
        return self.user_root / self.agent_id
    @property
    def workspace(self) -> Path:
        return self.agent_root / "workspace"
    @property
    def artifact_dir(self) -> Path:          # 该 session 的产物根
        return self.artifacts_root / self.session_id
    @property
    def uploads_dir(self) -> Path:           # 用户上传落这里,与产物分开
        return self.workspace / "uploads" / self.session_id
```

关键设计是**四级作用域天然对应安全边界**：`tenant_id` 隔离公司、`workspace_id` 隔离项目空间、`user_id` 隔离个人、`session_id` 隔离一次会话。目录即权限——只要文件操作被约束在 `UserAgentPaths` 解析出的路径下，跨租户访问在物理层就不可能。`from_identity` 是把领域 `Identity` 翻译成路径的唯一入口，杜绝了手工拼接路径的漂移。

另一个容易忽略的细节是 `agent_artifact_dir(workspace)`：它把宿主的 `artifact_dir` 转换成 **Agent 在执行环境（容器/沙箱）里看到的相对路径**，拼到 `workspace.workdir` 下。这是"宿主文件系统视角"与"模型沙箱视角"的桥梁——模型永远看到的是沙箱内路径，宿主落盘用的是 host 路径。

## 2. workspace 缓存:一个 `stable_workspace_id` 撑起复用

一个 agent 可能被多个并发会话同时使用,如果每次都起一个新 Docker 容器,既慢又浪费。`workspace_manager.py` 用一个进程内缓存 + 引用计数解决:

```python
def stable_workspace_id(paths: UserAgentPaths) -> str:
    """Short id for cache / Docker name: tenant+workspace+user+agent."""
    raw = (f"{paths.tenant_id}\0{paths.workspace_id}"
           f"\0{paths.user_id}\0{paths.agent_id}")
    return hashlib.sha256(raw.encode()).hexdigest()[:16]
```

注意 hash 输入**不含 session_id**——同一 tenant+workspace+user+agent 下的不同会话共享同一个执行环境(容器/工作目录),但产物按 session 分子目录隔离。`\0` 作分隔符是防止字段拼接歧义(如 `a|bc` 与 `ab|c` 混为一谈)的经典手法。取 16 位 hex 既够唯一,又能安全用作 Docker 容器名。

`_WorkspaceEntry` 记录了 `workspace` 实例、`idle_since` 时间戳和 `users` 引用计数。核心是 `lease` 这个 `@asynccontextmanager`:

```python
@asynccontextmanager
async def lease(self, paths: UserAgentPaths):
    """Keep the instance alive until its last user exits, even after eviction."""
    workspace_id = stable_workspace_id(paths)
    await self.start()
    entry = await self._acquire(paths, workspace_id)
    try:
        yield entry.workspace
    finally:
        async with self._lock(workspace_id):
            entry.users -= 1
            if entry.users == 0:
                ws = entry.workspace
                if self._cache.get(workspace_id) is not entry:
                    await self._close(ws)          # 已被淘汰:直接关
                else:
                    entry.idle_since = time.monotonic()
                    if hasattr(ws, "renew"):
                        await ws.renew(idle=True)  # 云沙箱:续命但标 idle
```

docstring 里那句 "even after eviction" 是精髓:如果一个 workspace 在 `users>0` 时被 sweeper 从缓存淘汰,`_retire` 不会关闭它(因为还有人用),而是等最后一个 `lease` 退出时,发现 `self._cache.get() is not entry` 才补一刀关闭。引用计数与缓存生命周期解耦,避免了"淘汰正在使用的容器"这类竞态。

```mermaid
flowchart TD
    subgraph L["lease(paths) 前台"]
        LA["_acquire: users++"] --> LY["yield workspace(执行命令)"]
        LY --> LF["finally: users--"]
        LF --> LQ{"users == 0?"}
        LQ -->|是| LC["idle / close"]
    end
    subgraph SW["sweeper(后台)"]
        SQ{"users>0 且超 TTL?"}
        SQ -->|否| SR["renew() 续命"]
        SQ -->|是且 users==0| SRet["_retire"]
        SRet --> SQ2{"users>0?"}
        SQ2 -->|是| SEvict["只弹出缓存,不关"]
        SQ2 -->|否且 idle 超 TTL| SClose["_close"]
    end
    LF -.引用计数.-> SQ
```

`_acquire` 命中缓存时会先探活:`ws.is_alive`,Docker 还查 `await ws.running()`,云沙箱查 `await ws.renew()`——续期失败就 `_retire` 重建。`_lock` 用 `WeakValueDictionary`,空闲锁自动回收,不留垃圾。

## 3. 四种 backend 与 Docker 镜像预热

`_create_workspace` 按 `settings.workspace.backend` 分派:

| backend | 实现类 | 场景 |
| --- | --- | --- |
| `local` | `agentscope.workspace.LocalWorkspace` | 本机直跑,开发默认 |
| `docker` | `QwenPawDataDockerWorkspace` | 容器隔离,生产常用 |
| `fc-sandbox` | `FcE2BWorkspace` | 函数计算 E2B 云沙箱 |
| `acs-sandbox` | `AcsE2BWorkspace` | ACS 云沙箱 |

创建时统一 `await asyncio.to_thread(prepare_workspace_dirs, paths)`(建目录 + 装 skill)再 `await ws.initialize()`,任一步失败立即 `_close(ws)` 防泄漏。`BaseException` 捕获(而非 `Exception`)确保 Ctrl-C / 取消也能清理。

Docker 首次构建镜像很慢,`start()` 里的 `_warm_docker_image` 在进程启动时就跑一个 `workspace_id="qwenpaw-data-warmup"` 的临时容器把镜像拉好/构建好,首个真实会话就不必干等。注释也点明:失败的预热不能留下"已就绪"标记让后来者跳过初始化。`settings/workspace.py` 里 `DEFAULT_DOCKER_HOST_ALIAS = "host.docker.internal"` 则解决容器回访宿主(如连宿主 Neo4j/DataBridge)的地址问题。

## 4. ManagedDockerBash:进程组的 TERM/KILL 兜底

AgentScope 原生 Docker backend 有个隐患:命令超时或被取消时,它只是**停止等待**,容器里的 exec 进程仍在跑,残留进程会吃满容器。`docker_workspace.py` 的 `ManagedDockerBash` 是一层适配器,把每条命令用一段 Python "监工脚本"包起来:

```python
_SUPERVISOR = """
import os, pathlib, subprocess, sys
process = subprocess.Popen(sys.argv[2:], start_new_session=True)  # 新会话=新进程组
record = pathlib.Path(sys.argv[1])
pending = record.with_suffix('.pending')
pending.write_text(str(process.pid), encoding='ascii')
os.replace(pending, record)          # 原子发布 pid 记录
raise SystemExit(process.wait())
""".strip()
```

`start_new_session=True` 让命令及其所有子孙进程同属一个进程组,记录文件里写的 pgid 就能一把端掉整棵树。先写 `.pending` 再 `os.replace` 原子改名——"记录文件存在"严格等价于"子进程已 spawn",reaper 不会读到半截状态。

清理由 `_REAPER` 脚本负责:

```python
_REAPER = """
...
if not record.exists():
    raise SystemExit(2)          # Unknown startup state must fail closed
pgid = int(record.read_text(encoding='ascii'))
def alive():                     # 扫 /proc 找该 pgid 是否还有活口(排除僵尸 Z/已死 X)
    ...
for sig, wait in ((signal.SIGTERM, float(sys.argv[2])), (signal.SIGKILL, 1.0)):
    if not alive(): break
    os.killpg(pgid, sig)         # 先礼后兵:TERM→等 grace→KILL
...
""".strip()
```

`call()` 的 `finally` 里区分正常完成(`interrupted=False`,只删记录)与中断(`interrupted=True`,跑完整 reaper)。`_cleanup` 用 `asyncio.shield` 包住清理任务,注释写明"Repeated stop requests must not interrupt fail-closed cleanup"——即使外部反复取消,清理也必须跑完才抛 `CancelledError`。清理无法确认成功时,调 `cleanup_failure_handler=self.close` 直接**退役整个容器**——宁可重开也不留脏环境。

两处诚实的边界声明值得记住:一是把超时错误里的 `supervised` 脚本名 replace 回原始 `command`,不暴露内部实现;二是 docstring 明说 **"It is lifecycle cleanup, not a security boundary against adversarial code that deliberately escapes its process group"**——它防的是进程泄漏,不是恶意逃逸。

## 5. 产物溯源:ArtifactItem 与 append-only 索引

节点执行产出文件后,`RuntimeStateManager` 在 `update_subtask(state='done')` 时把 `NodeOutput.files` 的每个 `FileRef` 投影成一条 `ArtifactItem`:

```python
class ArtifactItem(BaseModel):
    """Session 级文件产物索引项(append-only)。"""
    graph_id: str   # 产出文件所属 graph id  ← 溯源关键
    node_id: str    # 产出文件所属 node id   ← 哪个 DAG 节点产的
    name: str
    path: str       # 沙箱视角相对路径,与 FileRef.path 一致
    mime_type: str
    size_bytes: int  # 后端 stat 自动填充
    created_at: str
```

`graph_id + node_id` 就是"这个文件是哪张图的哪个节点在什么时候产出的"的血缘链——这是"产物溯源(provenance)"的落点。前端拿到报告里的一张图,能反查它由哪个子任务生成。

落库由 `repositories/artifact.py` 完成。`register` 有个幂等语义:**同一 `chat_id` 下相同 `path` 重复注册只更新 `name`/`updated_at`,不新增行**。`list_for_session` 则用 `updated_at DESC, sequence DESC, path` 排序后,对每个 path 只保留最新一条(靠 `if row.path in latest: continue`),让会话产物列表天然去重到"每个文件的最新版本"。所有查询都带 `identity` 的 tenant/workspace/user 过滤,作用域在仓储层再兜一道。

## 6. 文件访问:路径穿越的三重防线

产物索引解决"有哪些文件",访问接口解决"怎么安全地把文件给出去"。这里是本篇安全含量最高的部分。`routers/artifact.py` 的 `resolve_session_file` 先做**词法检查**:

```python
def resolve_session_file(artifact_root: Path, relative_path: str) -> Path:
    if "\x00" in relative_path:            # 挡空字节注入
        raise_api("VALIDATION", "path contains an invalid character", status=400)
    requested = Path(relative_path)
    if requested.anchor:                    # 挡绝对路径 / C:\
        raise_api("VALIDATION", "path must be relative...", status=400)
    normalized = os.path.normpath(os.path.join(artifact_root, requested))
    if ".." not in requested.parts and normalized.startswith(...):
        candidate = Path(normalized).resolve()
        if candidate.is_relative_to(artifact_root):   # resolve 后再验一次
            ...
```

但 `resolve()` 有个 TOCTOU 陷阱:解析完真实路径后、真正 `open()` 前,攻击者可能把某个中间目录换成符号链接。`utils/workspace_file.py` 的 `open_resolved_workspace_file` 是第二重防线——**从文件系统根逐级 `os.open(..., O_NOFOLLOW, dir_fd=...)` 下行**,任何一级目录被替换成软链接都会因 `O_NOFOLLOW` 直接失败,且最终用 `fstat` 确认是 regular file:

```python
def _open_posix(root: Path, relative: Path) -> BinaryIO:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root.anchor, flags)
    for part in (*root.parts[1:], *relative.parts[:-1]):
        child = os.open(part, flags, dir_fd=directory)   # 逐目录下行
        os.close(directory); directory = child
    fd = os.open(relative.parts[-1],
                 os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    if not stat.S_ISREG(os.fstat(fd).st_mode):            # 必须是普通文件
        raise OSError("workspace file is not a regular file")
    return os.fdopen(fd, "rb")
```

Windows 走 `_open_windows`,用 `GetFinalPathNameByHandleW` 拿到句柄的**最终解析路径**再比对 root,防 junction 重定向。`PinnedFileResponse` 则基于这个已固化的 fd 读取,后续文件被改名/删除都不影响这次响应。

对 HTML 产物还叠了 CSP 隔离——`_HTML_CSP` 里 `sandbox allow-scripts; ... connect-src 'none'; base-uri 'none'; form-action 'none'`,注释写得直白:**"Never allow same-origin access to the console from generated HTML."** 生成的报告 HTML 绝不允许回连同源控制台,防 XSS 升级为控制台接管。

## 7. 分享:OSS 签名 vs HMAC 兜底

两套路由给了两条分享路径。企业版 `routers/artifact.py` 的 `/files/share` 走对象存储:

```python
settings.oss.require_configured()
file_bytes = file.read(settings.oss.max_bytes + 1)   # 多读 1 字节判断超限
if len(file_bytes) > settings.oss.max_bytes:
    raise ValueError(f"file exceeds {settings.oss.max_bytes} bytes")
store_path = f"{settings.oss.prefix}/{session.id}/{relative}"
store.upload_file(store_path, file_bytes)
url = store.create_signed_download_url(store_path, expires_in=settings.oss.share_ttl_seconds)
```

分享是**写操作**——`access_session(..., write=True)`,只有可写会话能发起。上传前用 `max_bytes + 1` 的读法卡死大小,防超大文件打爆 OSS。每次访问/下载/分享还都 `tracer_record_behavior(...)` 记一笔行为埋点(第 12 篇 Self-Judge/Tracing 会回收这条线)。

无 OSS 的轻量部署用 `routers/files.py` 的 HMAC 签名链接:`token = base64(session_id|path|expires)`,`sig = HMAC_SHA256(secret, session_id|path|expires)`。`/files/shared/{token}?sig=...` 解析时用 `hmac.compare_digest` 恒时比较防时序攻击,再校验 `time.time() > expires` 过期。secret 取 `QWENPAW_DATA_SHARE_SECRET`,否则回落到 API token。妙处在于:**签名本身就是凭证**,resolver 路由无需 bearer auth 就能安全发文件——适合把链接丢给没有登录态的外部接收者。

```mermaid
flowchart TD
    F["文件访问 / 分享请求"] --> C1{"有登录态?"}
    C1 -->|是| A["/files/access<br/>purpose=preview 或 download"]
    A --> A1["resolve_session_file (词法)"]
    A1 --> A2["open_resolved_workspace_file<br/>(fd 固化)"]
    C1 -->|对外分享| C2{"企业 OSS?"}
    C2 -->|是| S1["/files/share → 上传 OSS<br/>→ 返回限时签名 URL"]
    C2 -->|否| S2["/files/share → HMAC token<br/>→ /files/shared/token?sig=...<br/>(签名即凭证)"]
```

## 复盘

- **session 不进 workspace hash**:复用粒度是 tenant+workspace+user+agent,产物/上传才按 session 分子目录。误把 session 加进 `stable_workspace_id` 会导致每会话起一个容器,资源爆炸。
- **`\0` 分隔符不能省**:直接用 `:`/`|` 拼接有歧义风险,字段值里出现分隔符就会碰撞。
- **引用计数 vs 缓存淘汰解耦**:`lease` 退出时若 entry 已被淘汰要补 `_close`;`_retire` 时若 `users>0` 只弹缓存不关实例。这两条不成对实现就有容器泄漏或"关正在用的容器"。
- **ManagedDockerBash 不是安全边界**:它只保证进程组被回收,不防刻意逃逸进程组的恶意代码;真正的隔离靠容器本身 + backend。
- **fail-closed 三连**:`_REAPER` 记录文件不存在退出码 2、清理无法确认就退役整个容器、`_open_posix` 环境不支持 `O_NOFOLLOW`/`dir_fd` 时直接报"secure access unavailable"——拿不准时一律拒绝/销毁,不猜。
- **resolve 之后仍要 fd 固化**:单纯 `Path.resolve()` 挡不住 TOCTOU symlink 交换,必须 `open_resolved_workspace_file` 逐级 `O_NOFOLLOW` 下行。
- **HTML 产物必须 CSP sandbox**:`connect-src 'none'` 断掉生成页面回连同源控制台的路径,否则一个报告 HTML 就能变成 XSS 跳板。
- **分享是写操作 + 大小硬限**:OSS 分享要求可写会话,并用 `max_bytes+1` 读法卡上限;HMAC 链接 secret 缺失时直接报错,不静默降级成无签名。

**小结**:本篇把"执行环境隔离"和"产物访问溯源"这两件事统一到 `UserAgentPaths` 的路径骨架上——`stable_workspace_id` 管复用与生命周期,`ManagedDockerBash` 管进程兜底,`ArtifactItem` 的 `graph_id/node_id` 管血缘,`resolve_session_file` + `open_resolved_workspace_file` + CSP + HMAC 管安全出口。下一篇文章第 11 篇《SSE 事件流与人机协同》,我们回到"执行进行时"的视角,看这些节点状态、产物注册、steer/clarification/确认命令如何通过一条 SSE 事件流实时推给前端,并支持 `Last-Event-ID` 断线重放。
