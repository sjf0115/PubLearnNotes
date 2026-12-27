# QwenPaw-Data 实现细节系列 · 第 12 篇：Self-Judge 与 RSI 自进化 + Tracing

> 涉及源码：
> - `host/core/agent/review_agent/`（`ReviewAgent` / `ReviewPromptMiddleware` / `tools/{overview,plan,trace,artifact,requirement}.py`）
> - `host/core/agent/spawn_subagent.py`（子 agent 委派与结构化交付）
> - `host/core/agent/subagent_result.py`（`Delivery` / `SubmitResult` / `ArtifactRef`）
> - `host/core/agent/subagent_roles.py`（`load_roles`）
> - `host/core/agent/middleware/settlement.py`（`SettlementDetectionMiddleware` / `SkillEvolutionDetectionMiddleware`）
> - `host/core/algo/settlement/`（`SettlementManager` / `SettlementDetector` / `SettlementConfirmer` / `SettlementRetriever`）
> - `qwenpaw-data-tracing`（`export/install.py` OTLP→Langfuse / `core/score.py` / `runtime/host/*`）

系列到这里已经能跑完一次分析、推流、落产物。但一个"企业级 agentic data system"要能长期进化,还差两条闭环:**Self-Judge(自己审自己)** 和 **RSI(经验沉淀回流)**。再加上贯穿一切的 **Tracing(可观测底座)**,构成系统的"学习回路"。这一篇把三者讲透——它们恰好共用同一份原材料:第 11 篇那条事件流。

## 1. Self-Judge:一个隔离会话里的评审 Agent

`ReviewAgent` 本体极简——直接继承第 8 篇的 `QwenPawDataAgent`,不加任何新逻辑:

```python
class ReviewAgent(QwenPawDataAgent):
    """Review agent: audits a parent session's materials."""
```

它的"人格"完全靠 `ReviewPromptMiddleware.on_system_prompt` 注入两段打包的 Markdown(`AGENT.md` + `REVIEW_ENVIRONMENT.md`),并把 `session_id / workspace_dir / artifact_dir / workspace_mode` 填进环境占位符。核心约束写在 `AGENT.md` 里:

- **只审不重做**:不执行 SQL、不访问数据源、不替被审核会话补做分析。
- **判断只依据留下的材料**:任务计划、执行轨迹、产物文件;"轨迹没有记录的动作一律视为未发生,不推断"。
- **证据必须亲自核到**:每个判定都要引用轨迹步骤或产物原文,核不到就标「证据不足」,不下确定结论。

评审会话如何拿到"被审核会话"的数据?靠 `ReviewToolBase._reviewed_session`:

```python
current = await repo.get(self._run_context.session_id)
parent_id = current.parent_session_id          # 评审会话是 fork 出来的子会话
if not parent_id:
    raise ValueError("... review tools only work inside a review session")
reviewed = await repo.get(parent_id)
if (reviewed.identity.user_id != identity.user_id
        or reviewed.identity.tenant_id != identity.tenant_id
        or reviewed.identity.workspace_id != identity.workspace_id):
    raise LookupError("reviewed session not found")   # 三级作用域再兜一道
```

评审会话通过 `parent_session_id` 指向被审会话,且强制校验同 tenant/workspace/user——**跨作用域评审在数据层就不可达**。所有评审工具都是 `is_read_only = True`,配 `_resolve_artifact` 拒绝绝对路径/`..` 逃逸(与第 10 篇同源的路径纪律)。

工具集是给 LLM 的一套"按需翻阅"接口,而不是一次性灌全上下文:

| 工具 | 作用 | 关键设计 |
| --- | --- | --- |
| `get_overview` | 逐轮骨架(每轮一行) | 用户输入截断 + 计划任务主题 + 产物数 |
| `get_plan` | 计划快照 | 不给 chat_id 分页返回全部,轮内建立轮间不传 |
| `get_trace` | 执行轨迹 | offset/limit 分页,长轨迹逐窗翻阅 |
| `get_artifacts` / `read_artifact` | 产物列表 / 单文件内容 | 先看有什么,再按需读 |

`GetTraceTool._build_timeline` 很能体现工程细节:它只保留 `object=="message"` 且 `status=="completed"` 的行(流式 `content` 碎片占事件表绝大多数行,但不进时间线),用 `role` 白名单(user/assistant/tool)防未知角色误入工具配对,靠 `call_id` 把 assistant 的工具调用与 tool 的结果**两段拼成一条**,还专门记录"`state` 区分失败/中断",以及"结果从未到达的调用"标 `note: "result not recorded"`——**没做完的事也是证据**。分页用 `truncate_text`(截断并标注省略字数)和 `page_meta`(告知 `has_more`/`next_offset`)让模型知道该继续翻页。

评审结论最终写成一份 Markdown 报告,落到评审会话自己的产物目录,遵循 `review-audit` skill 的报告模板。这就是 Self-Judge 的全貌:**独立会话 + 只读工具 + 证据纪律 + 结构化报告**。

## 2. 子 agent 委派:结构化交付而非自由文本

Self-Judge 是"人找上门审",而 `spawn_subagent` 是"主 agent 主动派活给子 agent"。子 agent 跑完怎么把结果交回?答案是 `subagent_result.py` 里一个刻意收紧的协议:

```python
class ArtifactRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1)
    @field_validator("path")
    def session_relative(cls, value):
        # 拒绝绝对路径 / .. / 反斜杠 / 盘符 / 空字节
        ...

class Delivery(BaseModel):
    summary: str = Field(min_length=1)
    artifacts: list[ArtifactRef] = Field(default_factory=list)

class SubmitResult(ToolBase):
    name = "submit_result"
    """Finish this delegation with a summary and session-relative artifact references."""
    async def call(self, **kwargs):
        if self.delivery is not None:
            raise ValueError("a result was already submitted")   # 只能交一次
        self.delivery = Delivery.model_validate(kwargs)
```

模块 docstring 一句话点题:**"Artifact paths are references, not grants to read files."**——子 agent 交付的产物路径只是"我产出了这些文件"的指针,**不等于父 agent 有权读它们**;读不读、能不能读,由父会话自己的作用域裁决。`SubmitResult` 是一次性工具(交第二次直接抛错),`structured` 委派才挂它。`spawn_subagent.py` 收尾时:

```python
if submit is not None:
    if not delivered or submit.delivery is None:
        payload = {"status": "error", "summary": "No result submitted"}
        state = ToolResultState.ERROR               # 没交付 = 失败,不猜成功
    else:
        payload = {"status": "completed", **submit.delivery.model_dump()}
```

委派还有硬护栏:`MAX_CONCURRENT = 4`(`asyncio.Semaphore` 限并发)、`MAX_TOTAL_SPAWNS = 20`(整个 turn 累计上限,`_count_lock` 保护计数)、`MAX_ITERS = 50`、`TIMEOUT_SECONDS = 6000`。`_RESERVED_CHILD_TOOLS` 把 `spawn_subagent / submit_result / ask_user_question / CronJob / 计划工具` 从子 agent 可用工具里剔除——**防止子 agent 无限套娃再 spawn 或抢主流程的计划权**。子 agent 能用什么角色由 `subagent_roles.load_roles` 提供预设。

## 3. RSI 第一步:回复结束后的"结算检测"

RSI(可理解为"经验沉淀 + 技能自进化")的入口是一个中间件 `SettlementDetectionMiddleware`,挂在 `on_reply` 上:

```python
async def on_reply(self, agent, input_kwargs, next_handler):
    ended = False
    try:
        async for event in next_handler():
            if isinstance(event, ReplyEndEvent):
                ended = True
            yield event
    finally:
        if ended:
            asyncio.create_task(self._run())     # fire-and-forget,不阻塞流关闭
```

只在真正收到 `ReplyEndEvent` 后才异步起一个后台任务,用独立的 `tracer(..., Step.SETTLEMENT)` 包裹,调 `SettlementManager.on_chat_finish`。`_BACKGROUND_TASKS` 集合持强引用防任务被 GC 回收(注释:"Keep strong references to fire-and-forget ingest tasks until they finish")。`SkillEvolutionDetectionMiddleware` 继承它,额外驱动技能演化检测。

`SettlementManager.detect_for_chat` 的流水线是经典的三步:

```mermaid
flowchart LR
    A["读该 chat 事件 (DB)"] --> B["SettlementDetector.detect<br/>(LLM 结构化抽取)"]
    B --> C["SettlementConfirmer.confirm<br/>(逐条去重 + 再判断)"]
    C --> D["提交 settlement_cards<br/>+ 异步 CM 回写"]
```

`SettlementDetector` 用 `structured_call(model, messages, DetectionResult, ...)` 强制模型产出可校验的结构化结果(带 `DEFAULT_ATTEMPTS` 重试、`DEFAULT_TIMEOUT`),失败返回 `None` 而非崩;`_build_user_message` 会把"可用业务域"清单塞进去,要求每条 item 的 `domain` **必须从给定列表原文选一**——这是把 LLM 输出锚定到既有语义层(第 4 篇 Weave 的域)上,避免自由发挥造脏知识。

## 4. RSI 第二步:去重确认——不确定就不推

`SettlementConfirmer.confirm_with_details` 是"逐条查 CM(图记忆)→ 逐条 LLM 判断"的漏斗。关键取舍写在 docstring:

```python
async def confirm(self, items):
    """返回仍需推荐的子集。不确定时不推（CM 不可达 / LLM 失败则丢弃）。"""
```

它内部用 `SettlementRetriever`(带 `retrieval_max_iters=8`、`cm_timeout=180`)去 DataBridge 检索是否已存在等价知识,再让 LLM 判 re/repair/upgrade/reuse/validation 之类的处置。`concurrency=4` 限并发。**核心原则是"宁可漏推不可错推"**:CM 不可达或判断失败一律丢弃,而不是盲目入库。这与第 6 篇冲突治理的"MG_TRUST 封顶、拿不准进 PENDING_REVIEW"是同一种保守哲学——自进化最怕把脏经验写回记忆污染环境。

确认后 `SettlementManager.schedule_cm_ingest` 会异步、fail-soft、非阻塞地把 feedback_card 回写 CM(第 3-5 篇的图记忆),把"这轮对话学到的可复用口径"沉淀回语义层。`migration/records.py` 里的 `_Settlement` 记录保证这套沉淀可被 `qwenpaw-data-cli` 迁移落库。

```mermaid
flowchart TD
    Start["一次分析完成"] -->|ReplyEnd| Det["SettlementDetector 抽取"]
    Det --> Conf["SettlementConfirmer 去重判断"]
    Conf -->|不确定| Drop["丢弃"]
    Conf -->|通过| Cards["settlement_cards"]
    Cards -->|技能修订候选| Hub["Skill-Hub (第13篇)"]
    Cards -->|回写| CM["CM 图记忆回写 (第3-5篇)"]
```

## 5. Tracing:一切闭环共用的 OTLP 底座

Self-Judge 读轨迹、RSI 读事件、评分回写——全都依赖 `qwenpaw-data-tracing` 把运行时打点导出到 **Langfuse v4(经 OpenTelemetry OTLP)**。`export/install.py` 用一个 `BatchSpanProcessor` + `OTLPSpanExporter` 组装 provider:

```python
def basic_auth_headers(backend, public_key, secret_key):
    token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    headers = {"Authorization": f"Basic {token}"}
    if backend.strip().lower() == "langfuse":
        headers["x-langfuse-ingestion-version"] = "4"     # v4 ingestion 标记
    return headers
def otlp_traces_endpoint(host): return f"{host}/api/public/otel/v1/traces"
def scores_endpoint(host):      return f"{host}/api/public/scores"
```

`TracingConfig` 是 frozen dataclass,docstring 强调 **"Install input: endpoint, headers, processor. Does not read env."**——纯注入、不偷读环境变量,便于测试与多后端复用。`BaggageAttributeProcessor` / `stamp_baggage` 把 session_id/chat_id/tenant 等 `BAGGAGE_KEYS` 自动贴到每个 span,让 Langfuse 里一条 trace 能反查回业务会话(第 11 篇 `tracer_send_confidence`、本篇 `tracer(..., Step.SETTLEMENT)` 都落在这)。

评分走 `core/score.py` 的 `ScoreEvent`——`data_type` 默认 `CATEGORICAL`,`ScoreEvent.terminal(...)` 造一条绑定 `chat_id` 的终态评分。校验很严:`id`/`name` 必填,且 `chat_id` 或 `session_id` 至少有一个,否则抛错。第 10 篇文件访问/分享埋的 `artifact_access`/`share` 行为分,第 11 篇 segment 的置信度分,最终都以 `ScoreEvent` 经 `scores_endpoint` 汇入 Langfuse,成为 Self-Judge 报告和 RSI 决策的证据源。

```mermaid
flowchart LR
    subgraph RT["运行时打点 (第 8-11 篇)"]
        T["tracer(Step.*)"] -->|span| BSP["BatchSpanProcessor"]
        SE["ScoreEvent"] -->|score| SEP["scores_endpoint"]
        BG["Baggage<br/>(session/chat/tenant)"] -.贯穿每个 span.-> T
    end
    BSP -->|OTLP HTTP| LF1["Langfuse /otel/v1/traces"]
    SEP --> LF2["Langfuse /scores"]
```

## 复盘

- **Self-Judge 必须换会话,不是换 prompt**:评审靠 `parent_session_id` fork 出的独立会话 + `_reviewed_session` 三级作用域校验;同一会话内"既当运动员又当裁判"会污染上下文,也绕不过隔离。
- **评审工具全 `is_read_only` 且禁 SQL/数据源**:"只审不重做"不是口号,是工具集根本没有执行能力;轨迹里"没记录 = 没发生",别给被审会话脑补动作。
- **子 agent 交付路径 ≠ 读取授权**:`Delivery.artifacts` 是引用,父能否读由父作用域定;`SubmitResult` 一次性,未交付判 `ERROR` 不猜成功。
- **spawn 护栏不可省**:`MAX_CONCURRENT=4`/`MAX_TOTAL_SPAWNS=20`/`_RESERVED_CHILD_TOOLS` 三件套防套娃与抢权,去掉任意一条都可能失控。
- **RSI 是 fire-and-forget,绝不阻塞主流程**:`create_task` + `_BACKGROUND_TASKS` 强引用;检测/确认失败只 `logger.warning`,一次会话的沉淀失败不能影响已完成的分析。
- **"不确定就不推"是 RSI 生命线**:CM 不可达或 LLM 失败一律丢弃,宁可漏沉淀;域 `domain` 必须原文选自既有清单,防造脏知识。
- **Tracing 纯注入不读 env**:`TracingConfig` 把 env 读取挡在构造之外,测试友好;漏贴 `x-langfuse-ingestion-version: 4` 会被 Langfuse v4 拒收。
- **baggage 是把 span 接回业务的线**:没 `stamp_baggage` 的 session/chat/tenant,trace 就只是一堆孤立 span,Self-Judge 和评分都无法定位到具体会话。

**小结**:本篇把系统的"学习回路"补齐——`ReviewAgent` 在隔离会话里凭证据打分(Self-Judge),`SettlementDetector/Confirmer` 把每轮经验保守地沉淀成卡片并回流图记忆与技能(RSI),`qwenpaw-data-tracing` 用 OTLP→Langfuse 给这一切提供可观测底座与评分通道。下一篇文章第 13 篇《Skill-Hub 技能体系》,我们看 RSI 沉淀的终点之一——技能资产包:纯 Markdown + 脚本的技能如何组织、路由、安装发布,以及 `SKILL.md` 规范与被评审/被沉淀如何联动。
