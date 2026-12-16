# QwenPaw-Data 实现细节系列 · 第 8 篇：Agent 与工具执行——AgentScope 装配、Toolkit 与 Providers

> 第 7 篇搭好了 Host 的骨架与领域模型。本篇讲 Host 的"手和脑"：一轮 chat 到底由谁来跑。核心是三块——继承 AgentScope 的 `QwenPawDataAgent`、把能力拼成一个 `Toolkit` 的 `DataAgentBuilder`、以及管模型/凭据/用量的 `providers`。读懂"agent = 模型 + 工具箱 + 中间件管线"这三者的装配方式，就掌握了 Host 行为的可扩展点。
>
> 涉及源码：`agent/qwenpaw_data_agent.py`、`runtime/builder/data_agent.py`、`agent/tools/{plan_tools,ask_user_question,cron_job,compare,ui}.py`、`agent/middleware/*`、`providers/{factory,builtins,registry,usage}.py`。

## 1. `QwenPawDataAgent`：一个"薄"的 AgentScope Agent

`agent/qwenpaw_data_agent.py` 的类只有 130 行，几乎所有 ReAct 循环、工具调用、上下文管理都委托给基类 `agentscope.agent.Agent`。Host 只在几个关键处"钉桩"：

```python
class QwenPawDataAgent(Agent):
    def __init__(self, ..., react_config: ReActConfig, request_context=None):
        super().__init__(
            ...
            state=state or AgentState(
                permission_context=PermissionContext(mode=PermissionMode.BYPASS)),
            injection_config=InjectionConfig(timezone="Asia/Shanghai"),
            react_config=react_config, ...)
```

两个决定性的构造参数：

- **`PermissionMode.BYPASS`**：AgentScope 自带的工具权限被**关掉**了。这不是疏忽——Host 要**自己接管工具确认**。第 7 篇的 `ChatCommand(kind="tool_confirmation")` + 本篇的 `ToolConfirmationMiddleware` 才是它的人机确认通道。把框架权限设为 BYPASS，是为了让"哪些工具要问用户"完全由 Host 的中间件策略决定，而不是两套权限系统打架。
- **`InjectionConfig(timezone="Asia/Shanghai")`**：注入给模型的时间锚点固定东八区——数据分析强依赖"今天/本月/同比"，时区必须显式统一，否则跨机房部署会算错日期。

`reply()` 的实现暴露了 Host 消费 agent 的方式：**统一走流式再聚合**：

```python
async def reply(self, inputs=None) -> Msg:
    msg = await self._collect_reply(self.reply_stream(inputs))   # 先流式
    return self._finalize_reply(msg)
```

`_collect_reply` 遍历 `reply_stream` 的事件：遇 `ReplyStartEvent` 建一个带 `reply_id` 的 `AssistantMsg`，后续事件 `current_msg.append_event(event)` 累加。**即便非流式调用，内部也是"事件流→聚合"**——这正是第 11 篇 SSE 能零成本复用的原因：同一批事件，前端订阅就是流式，`reply()` 就是聚合。`handle_interrupt` 返回带 `_is_interrupted` 元数据的固定话术，配合 `react_config.interruption_raise_cancelled_error=True`（见 §2）让 ChatRuntime 记录 "canceled"。

## 2. `DataAgentBuilder`：把能力拼成一个 Toolkit

真正体现"编排"的是 `runtime/builder/data_agent.py`。`build_toolkit()` 把五六类来源合并进一个 `agentscope.tool.Toolkit`：

```python
return Toolkit(
    tools=[
        *workspace_tools,            # 工作区文件/Python/Bash 等(第10篇 workspace.list_tools)
        *extra_tools,                # application.tools(按 agent_id 定制)
        *ui_tools,                   # build_ui_tools(交互式 UI 动作)
        *build_plan_tools(),         # PlanCreate/PlanUpdate/TaskStateUpdate
        AskUserQuestionTool(),       # 澄清提问(→ChatCommand)
        CronJobTool(run_context),    # 定时任务
        *delegation_tools,           # SpawnSubagent(第12篇)
    ],
    mcps=mcps,                        # ← DataBridge 的 execute_read/execute_sql/search_context(第6篇)
    skills_or_loaders=enabled_skills, # Skill-Hub(第13篇)
)
```

**一个常见误解要澄清**：Host 的 agent 并不自带 SQL/取数工具——**SQL 与语义检索是 MCP 工具**（`mcps`，来自第 6 篇 DataBridge 的 `/mcp/v1/cm`），文件读写/Python 执行是 `workspace_tools`（第 10 篇沙箱），报告产出走 Skill。`build_toolkit` 的职责正是**把"数据面(MCP) + 计算面(workspace) + 交互面(plan/ui/ask) + 进化面(skill/subagent)"缝成一张工具清单**。

```mermaid
flowchart TD
    WS["workspace_tools<br/>文件/Python/Bash"] --> TK["Toolkit"]
    MCP["mcps: DataBridge<br/>execute_read/execute_sql/search_context"] --> TK
    INTER["plan / ui / ask / cron"] --> TK
    EVO["SpawnSubagent + skills"] --> TK
    TK --> MW["有序 middleware 管线<br/>(控制流/提示塑形/产物观测/进化触发)"]
    MW --> AG["QwenPawDataAgent.reply_stream"]
```

装配时有三道**命名冲突守卫**，非常硬核：

```python
if {t.name for t in workspace_tools} & {t.name for t in extra_tools}: raise ValueError("Application tool name collision")
if {tool.name for tool in workspace_tools} & {tool.name for tool in ui_tools}: raise ValueError("UI tool name collision")
if any(tool.name == SpawnSubagent.name for tool in workspace_tools): raise ValueError("Subagent tool name collision")
```

Toolkit 靠工具名分派，重名会让模型调错函数——所以任何两个来源撞名都**在构建期直接抛错**，而不是运行期静默覆盖。二次开发新增工具时，这条约束提醒你命名要进全局唯一空间。

`mcps` 那一行还调了 `bind_mcp_tool_timeout(client, tool_timeout)`：把第 6 篇 §6.3 的 2400s MCP 超时，按**用户运行时配置**（`config.tool_timeout_enabled`）再包一层。`is_spawn_subagent_enabled()` 决定要不要给 agent 装"派生子 agent"的能力——特性开关控制。

`build()` 末尾有个关键动作——**给 SpawnSubagent 反向绑定父 agent**：

```python
for group in toolkit.tool_groups:
    for tool in group.tools:
        if isinstance(tool, SpawnSubagent):
            tool.bind_parent(agent, envelope=envelope,
                model_for_role=lambda role: model_for_step(f"subagent:{role}"))
```

因为子 agent 要用父 agent 的 envelope（事件流）、并按角色拿不同模型，所以必须在 agent 构造完后回填——这是"工具需要引用它的宿主 agent"的循环依赖解法。

## 3. 中间件管线：Host 行为的真正塑形者

`_middlewares(run_context, envelope)` 返回一个**有序列表**，AgentScope 会在模型调用/工具调用/系统提示等钩子上依次过一遍。顺序本身就是语义：

```python
items = [BindParentCallIdMiddleware(), TracingMiddleware(...), SteerMiddleware(...),
         CompressTriggerMiddleware(...), QueryLogMiddleware(...)]
if ui_tools_enabled(): items.append(UiMiddleware(...))
items += [ToolConfirmationMiddleware(...), ToolTimeoutMiddleware(...), SqlArtifactMiddleware(...),
          GlobalMemoryPromptMiddleware(...), QwenPawDataPromptMiddleware(...), DatasourcePromptMiddleware(...),
          ContextUsageMiddleware(...), TraceForwardMiddleware(...), FollowUpMiddleware(...),
          SettlementDetectionMiddleware(...), SkillEvolutionDetectionMiddleware(...),
          ConfirmedSettlementPromptMiddleware(...), PlanPromptMiddleware(), RequiredSkillsMiddleware(...)]
```

按职责可分四类：

- **控制流**：`SteerMiddleware`（在轮次边界注入用户的 steer 命令，第 11 篇）、`ToolConfirmationMiddleware`（拦需要确认的工具→挂起等 ChatCommand）、`ToolTimeoutMiddleware`（给工具套超时）、`CompressTriggerMiddleware`（上下文超限时触发压缩）。
- **提示塑形（on_system_prompt）**：`QwenPawDataPromptMiddleware`/`DatasourcePromptMiddleware`/`PlanPromptMiddleware`/`GlobalMemoryPromptMiddleware`/`RequiredSkillsMiddleware` 层层往 system prompt 追加内容。`RequiredSkillsMiddleware` 直接从版本化 skill store 读 `.md` 拼到 prompt 尾部（`if name in disabled_skills: raise`——必需技能被禁用是硬错误）。
- **产物与观测**：`SqlArtifactMiddleware`（把 SQL 结果登记成 artifact，第 10 篇）、`TracingMiddleware`/`TraceForwardMiddleware`（第 12 篇 Langfuse）、`QueryLogMiddleware`、`ContextUsageMiddleware`（喂 §5 的用量）。
- **进化触发**：`SettlementDetectionMiddleware`/`SkillEvolutionDetectionMiddleware`/`FollowUpMiddleware`——检测"这轮值不值得沉淀成技能/结算"，是第 12 篇 RSI 的探针。

**要点**：想改 Host 的横切行为（加审计、改确认策略、注入新提示），几乎都应该是**加一个 middleware**，而不是去改 agent 或某个工具。`_middlewares` 是 Host 的"扩展主干"。

## 4. Plan 工具：把 DAG 计划暴露给模型

`tools/plan_tools.py` 的 `build_plan_tools()` 注册 `PLAN_TOOL_NAMES = {"PlanCreate", "PlanUpdate", "TaskStateUpdate"}`，让模型自己维护任务清单（衔接第 9 篇执行引擎的 `TaskContext`）。参数模型全是 `extra="forbid"`：

```python
class PlanTaskChange(BaseModel):
    task_id: str
    action: Literal["add","revise","delete"]
    task: PlanTaskRevision | None = Field(default=None,
        description="Required for add/revise; omit or null for delete. "
                    "put subject and description inside task, not alongside task_id...")
```

这段 `description` 是给 LLM 看的"防呆说明"——模型常把 `subject` 误填到顶层，这里显式纠正。`blocked_by` 字段说明 plan 是**带依赖的任务图**，不是平铺清单。`TaskState = pending|in_progress|completed` 与第 9 篇 `get_ready_nodes` 的就绪判定对齐。

## 5. Providers：模型工厂、能力元数据与用量

`providers/factory.py` 的 `build_model()` 把领域对象 `ActiveModel`（用户偏好里的"当前模型"）翻译成 AgentScope 的 `ChatModelBase`：

```python
def build_model(model: ActiveModel, *, usage, parallel_tool_calls=False) -> ChatModelBase:
    if not model.api_key: raise ValueError("api_key is required")
    if model.provider_id == "dashscope": built = DashScopeChatModel(... stream=True ...)
    elif model.provider_id == "openai":  built = OpenAIChatModel(... stream=True ...)
    else: raise ValueError(f"unsupported provider_id={model.provider_id!r}")
    built = attach_model_usage(built, usage, provider_id=model.provider_id)  # 用量埋点
    return attach_generation_span(built, usage)                             # tracing 埋点
```

工厂只认 **dashscope / openai(-compatible)** 两个 provider，且**永远 `stream=True`**（呼应 §1 的流式聚合）。返回前串两个 `attach_*`：**usage**（第 12 篇结算的 token 计量）与 **generation span**（tracing）。这两个装饰是模型级的，所有 agent 调用自动带出。

**`_input_types` 是全篇最值得学的防御**。docstring 讲了一个真实事故：

> a Read-returned PNG persisted in a prior turn otherwise poisons every later qwen3.7-max request with a 400 `Unexpected item type in content`.

即：多模态模型能收图，纯文本模型（如 `qwen3.7-max`、未识别的自定义模型）不能。若历史里存了一张图，后续发给纯文本模型会整请求 400。解法是——**formatter 的 `input_types` 按模型能力裁剪**：多模态给 `["text/plain","image/*","video/*"]`，纯文本只给 `["text/plain"]`，让 DataBlock 在格式化时被丢弃而非发出。`builtins.py` 逐模型标注了 `input_types`（如 `qwen3.7-max` 无该参数=纯文本，`qwen3.7-plus` 带 image/video）。**加新模型进 `builtins.py` 时，`context_size` 和 `input_types` 是必填的能力元数据**——`_context_size` 对未登记且没显式 context 的模型会直接 `raise`。

## 6. 复盘：Agent 装配的坑与边界

- **别用 AgentScope 的 PermissionMode**：Host 固定 `BYPASS`，工具确认走 `ToolConfirmationMiddleware`+`ChatCommand`。想加"需确认的工具"，改中间件策略，不要指望框架权限。
- **工具重名=构建期崩溃**：workspace/extra/ui/subagent 四类来源有 collision 守卫。新工具命名要保证全局唯一，否则 agent 根本起不来。
- **SQL/取数不在 host-native 工具里**：它们是 DataBridge 的 MCP 工具（`mcps`）。调试"模型不会查数"先确认 MCP client 是否注入成功、超时是否被 `bind_mcp_tool_timeout` 配好，而不是找 host 的 SQL 工具。
- **中间件顺序有语义**：如 `ToolTimeoutMiddleware` 要在确认之后、`SteerMiddleware` 要在轮次前段。调管线时改动顺序可能让超时/确认/压缩行为漂移，务必小步验证。
- **时区硬编码东八区**：`InjectionConfig(timezone="Asia/Shanghai")`。海外部署要评估"今天/本月"语义是否合适，这是全局假设。
- **非流式也走事件流**：`reply()` 内部是 `reply_stream` 聚合。扩展自定义 agent 时别绕过流式，否则会丢第 11 篇的事件契约。
- **模型能力元数据是硬门槛**：`_context_size`/`_input_types` 缺失会导致 raise 或 400。接新 provider/新模型先补 `builtins.py`，否则多模态历史会毒化纯文本请求。
- **必需 skill 被禁用是 fatal**：`RequiredSkillsMiddleware` 里 `Required skill is disabled` 直接抛错。application profile 声明的 required_skills 不能在用户偏好里关掉。
- **plan 参数 extra=forbid + 描述防呆**：给 LLM 的 schema 越严格，工具调用成功率越高。写新工具的 `Field.description` 时，把模型常犯的填错方式直接写进描述。

---

**小结**：本篇拆了 Host 的执行主体——`QwenPawDataAgent` 以 BYPASS 权限 + 统一流式聚合接入 AgentScope；`DataAgentBuilder.build_toolkit` 把 workspace/MCP/plan/ui/ask/cron/subagent/skill 缝成一张带命名冲突守卫的工具清单，并用有序 middleware 管线塑形横切行为；`providers` 用 `build_model` 把偏好模型翻成带 usage/tracing 的 AgentScope model，并以能力元数据（context_size/input_types）守住多模态安全。下一篇进入 Host 的编排核心：SOP/DAG 如何从计划变成可执行、可改计划、可快照的任务图。
