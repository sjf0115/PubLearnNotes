# QwenPaw-Data 实现细节系列 · 第 11 篇：SSE 事件流与人机协同

> 涉及源码：
> - `host/core/stream/output_stream.py`（`OutputStream` 单写者、seq 分配、写穿持久化）
> - `host/core/stream/hub.py`（`EventHub` 进程内 fan-out）
> - `host/core/api/models/stream_objects.py`（`StreamObject` 事件对象模型）
> - `host/core/api/sse.py`（`format_sse`）
> - `host/core/api/routers/events.py`（SSE 端点、`Last-Event-ID` 重放、心跳）
> - `host/core/api/routers/{steer,clarification,tool_confirmation}.py`（人机干预）
> - `host/core/domain/chat_command.py`（`ChatCommand` 统一命令队列）

前面几篇把一次会话拆成 DAG、交给 Agent 一步步执行、产物落盘。但用户在浏览器里看到的不是"最终结果",而是一条**实时滚动的事件流**:token 逐字蹦出、工具卡片展开、产物缩略图弹出、追问建议浮现。这一篇讲两件事:**执行产生的事件如何可靠地、可重放地推到前端(SSE)**;**用户如何在执行中途插话(steer)、答疑(clarification)、批准工具(tool_confirmation)**。

## 1. 事件对象模型:一个带判别式的 union

一切事件的基类是 `StreamBaseSchema`,四个字段贯穿始终:

```python
class StreamBaseSchema(ApiModel):
    sequence_number: int    # chat 内单调递增,重放/去重的锚点
    session_id: str
    chat_id: str
    created_at: datetime
    stream: StreamSchema     # main 或 subagent(带 parent_call_id)
```

`stream` 字段是第 12 篇子 agent 的伏笔:主流程和子 agent 的事件混在同一条 chat 流里,靠 `stream.type` + `parent_call_id` 让前端区分归属。`StreamObject` 是一个用 `object` 字段做 discriminator 的巨型 union:

| object | 事件 | 语义 |
| --- | --- | --- |
| `response` | created/in_progress/completed/failed/cancelled | 一轮响应生命周期,**终态即关流** |
| `message` | in_progress/completed | 一条消息(带 role/type/content) |
| `content` | text/image/audio/data/... | 内容块,`delta=True` 为增量 token |
| `segment` | — | 结论段(带置信度,回收自第 6 篇 trust) |
| `biz_event` | — | 业务埋点 |
| `artifact.registered` | — | 第 10 篇的产物注册 |
| `followup.generated` | — | 追问建议 |
| `context.usage` | — | 上下文占用/触发压缩比 |
| `mcp.connect` / `model.call(.end)` / `tool.result.(start|end)` | — | 运行时可观测事件 |

`ContentEventSchema._validate_modality` 会用 `_CONTENT_ADAPTER` 再校验一遍:比如 `type=text` 却没 `text` 字段、`type=image` 却没 `image_url` 这种非法组合会 fail fast。`dump_stream_object` 用 `exclude_none=True`——协议里不出现 null 字段,前端解析更干净。

## 2. OutputStream:每个 chat 一个"单写者"

`output_stream.py` 是心脏。设计约束写得很硬:

```python
class OutputStream:
    """One writer per chat: assign seq, persist the log, publish to the process hub.
    The terminal response closes the log: nothing is appended after it.
    Domain rows that may arrive late (follow-ups, biz events, segments,
    artifacts) are still persisted, but no longer streamed.
    """
```

所有状态塞进一个 `_ChatWriter`:`seq`(当前序号)、`lock`、`pending`(待落库的 `ChatEventRecord`)、`unpublished`(待推 hub 的 obj)、`terminal`(是否已关流)。**seq 分配、持久化、发布三件事全在 `self._writer.lock` 下顺序完成**——这是保证"活订阅者看到严格有序事件、终态事件在被任何人看见之前一定已提交"的关键。

`_append_locked` 的核心节奏:

```python
seq = self._writer.seq + 1          # 无效 payload 在校验期就抛,不烧号
obj = parse_stream_object(data)
self._writer.unpublished.append(obj)
self._writer.pending.append(ChatEventRecord(...))
self._writer.seq = seq
terminal = is_terminal_response(obj)
should_flush = (terminal
                or not self._is_delta(obj)          # 非增量:立刻 flush
                or len(self._writer.pending) >= stream.delta_flush_size)
if should_flush:
    await self._flush_locked(delete_content=terminal)
else:
    await self._publish_pending_locked()            # 增量:先推 hub,攒批再写库
```

这里有个精妙的**双速策略**:`content` 且 `delta=True` 的 token 增量,先 `_publish_pending_locked` 推给 hub 保证低延迟,攒够 `delta_flush_size` 才批量写 SQL;而 message/segment 等非增量事件则立刻 flush(写库+发布)。既让打字机效果丝滑,又不让数据库被每个 token 打爆。

`_flush_locked` 里注释特别点出一个踩过的坑:

```python
# CancelledError is a BaseException: an Exception-only recovery handler
# used to lose this batch during task cancellation.
```

即 `persist_batch` + `delete_chat_content` + `commit` 必须在同一事务里,且提交成功后**立即**清空 `pending`/`delete_content_pending`——因为后续 close/publish 失败不能导致这些行被重新插入。这是"写穿(write-through)"日志的正确姿势:DB 是真相源,hub 只是加速器。

## 3. EventHub + 事件表:SSE 端点的"重放后追live"

`hub.py` 是极简的进程内 fan-out:`publish` 把 obj `put` 进每个订阅者 `asyncio.Queue`,`iterate` 排空队列。真正的可靠性来自 docstring 那句:

> Replay is done by ChatEventRepository before live. A consumer ... must **attach before the replay read** and drain afterwards: events published in between are buffered on the queue instead of lost, and the overlap is deduplicated by `sequence_number`.

也就是说,"先补历史、再追实时"会有窗口丢事件的风险,解法是**先 `attach` 占住队列(期间的实时事件缓存在队列里不丢),再读 DB 历史,最后按 `sequence_number` 去重合并重叠部分**。

但 `events.py` 的 SSE 端点实际走的是**纯 DB 轮询**模型(而非直接挂 hub)——这对多进程部署更稳:

```python
@router.get("/sessions/{session_id}/chats/{chat_id}/events")
async def chat_events(
    after_sequence_number: int = Query(-1, ge=-1),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    after = after_sequence_number
    if last_event_id is not None and last_event_id.strip().isdigit():
        after = max(after, int(last_event_id.strip()))   # 浏览器自动带回,断线续传
    ...
```

`gen()` 循环每一步:
1. `read_after(chat_id, cursor)` 从事件表拉一批,逐条 `format_sse(obj)` yield,推进 `cursor`;遇到终态 response 直接 `return` 关流。
2. `exhausted` 判定很严:`not batch and status in TERMINAL and cursor >= last and await events.terminal_delivered(...)`——四个条件全真才收。
3. 若 chat 已终态但一直没等到终态事件(发布者可能崩溃),`terminal_since` 计时超过 `heartbeat_ttl_seconds` 就**结束这条不完整流,绝不伪造成功**(注释:"never fake success")。
4. 无新事件时 `sleep(sse_poll_seconds)`,累计空闲到 `sse_heartbeat_seconds` 就 `yield ": keepalive\n\n"`(SSE 注释行,保活不被代理掐断)。

`format_sse` 把 `sequence_number` 写进 `id:` 字段,这正是浏览器 `EventSource` 断线重连时自动放进 `Last-Event-ID` 头的值——**服务端只需把它当 `after` cursor,重放天然幂等**(靠事件表里 seq 唯一)。

```mermaid
sequenceDiagram
    participant C as 客户端 EventSource
    participant S as chat_events()
    participant DB as 事件表
    C->>S: GET /events (Last-Event-ID → after cursor)
    loop read_after(cursor)
        S->>DB: 按 cursor 拉一批
        DB-->>S: 事件行
        S-->>C: id: seq / event: object / data: {...}
        S->>S: cursor = seq
    end
    alt 遇到终态
        S-->>C: return (关流)
    else 空闲到 heartbeat
        S-->>C: : keepalive
    end
    Note over C,S: 断线重连:浏览器带 Last-Event-ID,从事件表精确续传,不丢不重
```

## 4. 迟到事件:落库但不流

`OutputStream` 里 `biz_event` / `segment` / `artifact_registered` / `followup_generated` 用的是 `_append_if_open`,而非 `append`:

```python
async def _append_if_open(self, payload):
    """Stream a persisted domain row unless the terminal already closed the log.
    A late result (the recommender outran the turn) stays in the repository
    for the next snapshot but never lands behind the terminal response."""
    if self._writer.terminal:
        return None
    return await self._append_locked(payload)
```

这四个方法都先开独立 DB session 把领域行 `upsert` + `commit`,**再**尝试流式推送。含义是:追问推荐器、置信度埋点这类异步旁路,可能比主 turn 慢半拍;如果终态 response 已经发出,它们**仍然落库**(下次快照 `bundle_chat` 能看到),但**绝不出现在终态之后**污染这条流。这是"日志不可变 + 领域数据可后补"两全的设计。`segment` 里还顺手 `tracer_send_confidence` 把置信度埋到 tracing(第 12 篇)。

## 5. 人机协同:一切皆 ChatCommand

用户干预有三类,路由却高度同构——都先 `access_session(..., write=True)`、拿 chat、`if not chat.is_active(): raise`,然后往 `ChatCommandRepository` 塞一条命令:

```python
# steer.py —— 执行中途追加指令
await ChatCommandRepository(db).add(ChatCommand.for_steer(chat, body.text, comments))
# tool_confirmation.py —— 批准/拒绝某次工具调用
await ChatCommandRepository(db).add(ChatCommand.for_tool_confirmation(
    chat, call_id=body.call_id, decision=body.decision))
# clarification.py —— 回答 ask_user_question
```

为什么用"命令队列"而不是直接打断协程?因为执行可能发生在**另一个进程/ worker**,HTTP 请求处理进程拿不到那个 `ChatRuntime` 对象。把干预持久化成 `ChatCommand` 行,由持有 runtime 的一方在安全点(节点之间)轮询消费,天然解耦且可审计。`for_steer` 还带 `artifact_comments`——用户能针对某个产物文件批注,精准回流。

`clarification.py` 有个重要的**快路径优化**:

```python
runtime = get_runtime_registry().get(chat.id)
if runtime is not None:
    await db.commit()
    await runtime.answer_clarification(clarification_id=..., result=...)  # 直接唤醒
    bundle = await SnapshotRepository(db, identity).bundle_chat(chat)
    return {"chat": chat_bundle_to_schema(bundle)}
# 否则:落 ChatCommand,等持有 runtime 的 worker 取
await ChatCommandRepository(db).add(ChatCommand.for_clarification(...))
```

如果本进程恰好持有该 chat 的 runtime(单进程部署常见),就跳过队列直接 `answer_clarification` 唤醒 park 住的执行;否则退回通用命令队列。这解释了第 9 篇 `AgentExecutor` 里"park → 等澄清 → resume"的唤醒来源:澄清答案要么经 registry 快路径直达,要么经 `ChatCommand` 队列被 runtime 捞起。三个路由返回 `{"chat": ...}` 快照,让前端立刻知道状态已变。

```mermaid
flowchart TD
    U["用户干预<br/>(steer 追加指令 / clarification 回答 / tool_confirmation 决策)"] -->|HTTP POST| RC{"本进程持有 runtime?"}
    RC -->|是| FAST["registry 快路径直接唤醒"]
    RC -->|否| Q["写 ChatCommand 队列"]
    Q --> CR["ChatRuntime 在节点边界轮询消费"]
    FAST --> WAKE["唤醒 park 住的执行"]
    CR --> WAKE
```

## 复盘

- **hub 与 DB 轮询并存**:`EventHub` 是进程内低延迟加速器,SSE 端点却用 DB 轮询保证多进程可靠。二次开发别误以为 SSE 直接读 hub——真相源永远是 `ChatEventRepository` 的事件表。
- **seq 只在锁内分配**:`_append_locked` 全程持 `_writer.lock`,校验不过就抛异常,绝不消耗号;否则重放会因空洞 misalign。
- **写穿 + 单事务**:persist/commit 后立刻清空 `pending`,防止后续发布失败导致重复插入;`CancelledError` 是 `BaseException`,清理逻辑不能只 `except Exception`。
- **双速 flush**:token 增量走"先推后攒批写库",结构事件走"立即写库+推",调 `delta_flush_size` 是在延迟与 DB 压力间取舍。
- **终态即关流,迟到只落库**:`terminal=True` 后 `append` 抛 `RuntimeError`,只有 `_append_if_open` 允许静默丢弃流式但仍持久化——别把旁路数据用 `append` 硬塞终态之后。
- **不完整流要主动收**:`terminal_since` 超时兜底处理"发布者崩溃留下终态行却无终态事件",坚持"never fake success"。
- **Last-Event-ID 续传靠 seq 幂等**:`format_sse` 必须写 `id: <seq>`,且事件表 seq 唯一,重连才能不丢不重;keepalive 用注释行 `: keepalive`,不影响事件语义但防代理断连。
- **干预必须 write=True + is_active**:`access_session(..., write=True)` 保证只读分享者不能打断;chat 非活跃直接抛错;真正落地靠 runtime 在安全点消费,不能假设 HTTP 进程能直接协程插刀。
- **registry 快路径有前提**:仅当本进程持有 runtime 才直连唤醒,多进程必须回落 `ChatCommand` 队列,别把快路径当唯一路径。

**小结**:本篇把"执行 → 事件 → 前端 → 干预 → 回流"闭成环:`OutputStream` 单写者给每条 chat 生成有序、可重放、终态即锁死的事件日志;`format_sse` + `Last-Event-ID` + 事件表让断线续传幂等;steer/clarification/tool_confirmation 三种人机协同统一沉淀为 `ChatCommand`,由持有 runtime 的一方在节点边界消费。下一篇文章第 12 篇《Self-Judge 与 RSI 自进化 + Tracing》,我们看这条流之外的"评审回路":独立 review agent 如何基于 trace 给结论打分,以及 settlement/candidate 机制如何把一次会话的经验固化成可复用的技能修订。
