# QwenPaw-Data 实现细节系列 · 第 9 篇：SOP/DAG 编排与执行引擎

> 前两篇讲了 Host 用什么跑（agent + toolkit）。本篇讲 Host 的**编排内核**：一句复杂分析需求，如何被表示成一张可校验、可动态改写、可快照的**任务 DAG**，又由谁按拓扑顺序驱动执行。核心在 `orchestration/task_graph.py`（模型与调度 helper）与 `runtime/`（ChatRuntime / AgentExecutor / turn）。这也是理解"客户端调度 vs 模型自主 agentic"边界的关键一篇。
>
> 涉及源码：`orchestration/{task_graph,dag_store,events,hint}.py`、`runtime/{chat_runtime,executor,turn,recovery}.py`、`domain/sop.py`。

## 1. 从 SOP 到 TaskNode：把"计划"变成"图"

第 7 篇的 `SOP` 是**纯计划契约**（无运行态）。要执行它，得先投影成带状态的 `TaskNode`。桥梁是 `task_graph.py` 的 `sop_to_nodes`：

```python
def sop_to_nodes(sop: SOP | Dict | str) -> tuple[str, List[TaskNode], GraphMeta]:
    raw_data = sop.to_dict() if isinstance(sop, SOP) else yaml.safe_load(sop) if isinstance(sop, str) else sop
    processed_nodes = _validate_sop_dict(raw_data)      # 复用 SOP 的环/引用校验
    graph_id = create_graph_id()
    graph_meta = {"id": graph_id, "name": ..., "expected_outcome": ...}
    nodes = [make_node(graph_id=graph_id, node_id=n["node_id"], ..., state="todo") for n in processed_nodes]
    return graph_id, nodes, graph_meta
```

`TaskNode` 是**执行单元，docstring 特意标注"独立于 `agentscope.state.Task`"**：

```python
class TaskNode(BaseModel):
    id: str; graph_id: str; name: str; description: str; expected_outcome: str
    state: NodeStatus = "todo"          # todo / running / done / failed / abandoned
    deps: List[str] = []                # 指向其它 node_id
    output: Optional[NodeOutput] = None # 执行产物(文件引用/摘要)
```

一个 `graph_id` 下可有多张图（`graph_nodes`/`list_graph_ids` 按 graph_id 过滤），所以 nodes 是"扁平列表 + graph_id 分组"，而非嵌套对象。**这个投影是单向可逆的**——`nodes_to_sop_yaml` 能导回"纯结构、不含运行态"的 SOP，形成"计划↔执行"的双向通道。

## 2. 调度原语：就绪判定与完成判定

DAG 调度的全部智慧浓缩在两个纯函数里。

```python
def get_ready_nodes(nodes, graph_id) -> List[TaskNode]:
    node_map = {n.id: n for n in graph_nodes(nodes, graph_id)}
    for n in gn:
        if n.state != "todo": continue
        deps_satisfied = all(node_map[d].state == "done" for d in n.deps)   # 依赖全 done 才就绪
        if deps_satisfied: ready.append(n)

def is_graph_done(nodes, graph_id) -> bool:
    gn = graph_nodes(nodes, graph_id)
    return bool(gn) and all(n.state in _TERMINAL_STATES for n in gn)         # 全终态(done/failed/abandoned)
```

**注意 `get_ready_nodes` 的严格性**：只有依赖 `state == "done"` 才算满足——`failed`/`abandoned` 的上游**不会**让下游就绪。这意味着"某节点失败"会自然卡住其后继，交由上层决定重试/放弃，而不是带病传播。`is_graph_done` 却把 `failed/abandoned` 也算终态——**图"结束"不等于图"成功"**。这两个语义差是编排状态机的地基，二次开发做"下一步该跑谁"的决策时要分清"完成"与"成功"。

```mermaid
stateDiagram-v2
    [*] --> todo
    todo --> running: get_ready_nodes 调度
    running --> done: 执行成功
    running --> failed: 执行异常
    running --> abandoned: 显式放弃
    failed --> running: 重试
    done --> [*]
    abandoned --> [*]
    note right of done: deps 全 done 才让下游就绪
    note right of failed: 失败卡住下游但不终止全图
```

## 3. 拓扑校验：Kahn 算法在写入前把关

非法 DAG 绝不能进系统。`_validate_graph_topology` 是 `apply_plan_changes` 与 SOP 校验共用的守卫，实现是**教科书级 Kahn 入度 BFS**：

```python
def _validate_graph_topology(nodes_by_id):
    for node_id, node in nodes_by_id.items():
        if node_id in node.deps: raise ValueError("...cannot list itself in deps")   # 自环
        unknown_deps = set(node.deps) - node_ids
        if unknown_deps: raise ValueError("...references unknown deps ...")          # 悬空引用
    in_degree = {...}; adjacency = {...}
    queue = [n for n, d in in_degree.items() if d == 0]; visited = 0
    while queue: ... visited += 1; for downstream: in_degree[downstream] -= 1; if 0: queue.append(...)
    if visited != len(nodes_by_id):
        raise ValueError("...would contain a cycle ... Nodes involved: {cyclic_nodes}")   # 环检测
```

三重校验一次到位：**自依赖、未知依赖、环**（`visited != total` 即有环，并把入度仍 >0 的节点名列出来）。这与第 7 篇 `SOP.validate_dependencies`（用 `graphlib.TopologicalSorter`）互为表里——SOP 层和 task_graph 层各校验一次，因为运行期改图（§4）产生的新拓扑不再经过 SOP。还有个贴心 helper `_normalize_deps_to_node_ids_in_map`：允许 `deps` 写**节点名**，只要该名字唯一就自动解析成 id；重名则报"ambiguous dep"——降低 LLM 生成计划时的填错率。

## 4. 动态改计划：`apply_plan_changes` 的原子性

分析任务常要"跑到一半发现要加/删/改步骤"。`apply_plan_changes` 提供 `add/revise/delete` 批量原子变更，其精髓是**先模拟、后落子**：

```python
existing_ids = {node.id for node in graph_nodes(nodes, graph_id)}
simulated_ids = set(existing_ids)
for change in deletes:  if node_id not in simulated_ids: raise "...not found"; simulated_ids.discard(...)
for change in revises:  if node_id not in simulated_ids: raise "...not found"
for change in adds:     if node_id in simulated_ids: raise "Cannot add: ...already exists"; simulated_ids.add(...)
simulated = _simulate_plan_changes(nodes, graph_id, normalized)   # 在副本上全量应用
# (副本上再跑 _validate_graph_topology，非法则整批不落)
# 校验通过后才真正改 nodes: delete 连带摘除他人 deps 引用；add append；revise 替换
for node_id in revised_ids:
    for reset_id in mark_downstream_todo(nodes, graph_id, node_id):   # ← 关键
        ...
```

三个必须理解的语义：

- **原子性**：`_simulate_plan_changes` 先在克隆上试跑并做拓扑校验，任一非法则**整批不落**（避免"改了一半"）。
- **delete 的依赖清理**：删节点时，其余节点 `deps` 里对它的引用被一并摘除（`other.deps = [d for d in other.deps if d != change.node_id]`），否则悬空引用会让 §3 校验下次直接崩。
- **revise 触发下游重置**：`mark_downstream_todo` 把被改节点的**所有下游打回 `todo`**——上游口径变了，下游旧产物作废重算。这是"数据一致性"在 DAG 层的体现：改了源头，不能留旧结论。

## 5. 快照与广播：`DAGStore`

DAG 运行态由 `dag_store.py` 的 `DAGStore` 管理，docstring 自称"**the only reader/writer for per-session DAG snapshot files**"——单一写入者，避免并发撕裂。它与第 11 篇事件流联动的关键是 `DAGBroadcaster`：

```python
class DAGBroadcaster:
    _queues_by_sid: dict[str, set[asyncio.Queue]] = {}
    @classmethod
    def push(cls, sid, snapshot):
        for queue in tuple(cls._queues_by_sid.get(sid, set())):
            try: queue.put_nowait(snapshot)
            except asyncio.QueueFull: pass      # 慢消费者丢帧,绝不阻塞写入者
```

每次 DAG 写入触发 `_on_write`（含 `DAGBroadcaster.push`），把快照推给该 session 订阅的所有前端队列。`QueueFull → pass` 是**背压保护**：前端跟不上就丢中间快照（反正快照是全量、下一个会覆盖），绝不让 UI 消费速度拖累执行。

## 6. 谁来驱动：ChatRuntime / AgentExecutor 的分层

执行分两层职责：

- **`ChatRuntime`（`chat_runtime.py`）**："Orchestrate one Chat turn on a **Session-scoped agent**"——管一轮 chat 的全生命周期：从 repositories 载入 Session/Chat/偏好/MCP，用 `get_agent_builder()` 造 agent（第 8 篇），建 `Envelope`/`OutputStream`/`hub`（第 11 篇），最终产出 `Outcome = completed|canceled|failed`。它**编排一轮**。
- **`AgentExecutor`（`executor.py`）**："Drive one agent turn, including external clarification and steer"——真正 `async for event in agent.reply_stream(inputs)` 跑事件循环。它**驱动一步**。

`AgentExecutor.run` 的循环最能说明"模型 vs 系统"的边界处理：

```python
while True:
    async with tracer(self._run_context, tags=[Tag.CHAT]):
        events = agent.reply_stream(inputs)
        async for event in events:
            if isinstance(event, RequireExternalExecutionEvent): required = event; break   # 要外部输入(澄清)
            if isinstance(event, RequireUserConfirmEvent): confirmations.append(event); continue
            self._handle_tool_call_start(event)
            await envelope.translate_event(event)                                            # → 翻译成前端事件(第11篇)
            if isinstance(event, ReplyEndEvent) and event.finished_reason == EXCEED_MAX_ITERS:
                raise IterationLimitExceeded(agent.name)
    if required is not None:   inputs = await self._handle_external_execution(required)      # park→等答案→resume
    elif confirmations:        inputs = self._deny_confirmations(confirmations)              # fail-closed 拒绝
    else:                      return
```

两个关键设计：

1. **`RequireUserConfirmEvent` 一律拒绝（`_deny_confirmations`）**。注释解释得很清楚：AgentScope 自带的权限确认**在 Host 这一轮里没有应答通道**，工具审批是 `ToolConfirmationMiddleware`（第 8 篇）的职责。所以框架自己冒出来的确认请求，executor **fail-closed 全部 deny**，而不是让整轮崩掉。确认走的是 ChatCommand 那条正规队列。
2. **`RequireExternalExecutionEvent` 挂起等澄清**：`_handle_external_execution` 先问 application 能否处理，否则 `self._clarification.wait_for_answer(...)`——第 7 篇的澄清生命周期在此消费。`is_timeout` 时抛 `asyncio.CancelledError`，让 ChatRuntime 记 canceled。

`turn.py` 的 `compose_agent_input` 则把"附件 + 成果文件评论 + 文本"拼成一条给模型的 user 消息，附件段直接写指令"**路径相对 workspace 根，请用 Read/Glob/Bash 读取，不要凭文件名臆造内容**"——把 data-native 的证据要求塞进 prompt。

## 7. 客户端调度 vs 模型 agentic 的边界

Host 有两种驱动形态，本篇的 `runtime/` 是第二种：

- **客户端调度（CLI `plan` / `execute`）**：外部（如 `qwenpaw-data-cli`、cron）拿 SOP → `sop_to_nodes` → 按 `get_ready_nodes` 逐批 `execute`，Host 只暴露 plan/execute 端点（第 14 篇 CLI）。**确定性强、可脚本化**。
- **模型 agentic（Console chat 运行时）**：`ChatRuntime` 跑一个 session 级 agent，模型自己调 `PlanCreate/PlanUpdate/TaskStateUpdate`（第 8 篇）维护 `TaskContext`，executor 负责把"外部执行/确认"这类中断接回。**灵活、不可完全预测**。

两者共享 §1~§5 的图模型与校验——**同一套 DAG 语义，两种消费姿势**。`recovery.py`（`ChatRecovery`，第 7 篇 lifespan 启动）则兜底：进程重启后，把心跳过期（第 7 篇 §6）的 running chat 按快照收敛到终态，防"卡死的图"。

## 8. 复盘：编排引擎的坑与边界

- **"图完成" ≠ "图成功"**：`is_graph_done` 把 failed/abandoned 也当终态。判"这轮是否拿到结果"要额外看节点 `output`/是否全 `done`，别只看 `is_graph_done`。
- **失败会卡住下游但不自动终止全图**：`get_ready_nodes` 要求依赖 `==done`，failed 上游让后继永远不就绪。要么重试改回 done，要么显式 abandon，否则图永远"未完成"。
- **deps 可写名字但有歧义就报错**：`_normalize_deps_to_node_ids` 只在名字唯一时解析。生成计划时尽量直接写 node_id，重名节点用名字依赖会炸。
- **revise 会重置全部下游为 todo**：改一个上游节点口径，其后继结论全作废重跑。频繁 revise 代价高；只想补产物别用 revise。
- **delete 连带清理依赖引用**：删节点后别人的 deps 会被摘掉。若业务依赖"保留失效引用"做审计，得在图外另存。
- **apply_plan_changes 是整批原子**：一条非法（未知 dep/成环）整批不落。批量改计划要预期"全成或全败"，不是逐条尽力。
- **框架 `RequireUserConfirmEvent` 会被静默 deny**：工具审批只认 `ToolConfirmationMiddleware`+ChatCommand。别指望 AgentScope 原生权限弹窗能走通——它没有应答通道。
- **慢前端会丢 DAG 快照但不丢执行**：`DAGBroadcaster` 满队列即 `pass`。实时观看不保证每帧都到，终态以 `DAGStore` 落盘的快照为准。
- **超迭代抛 `IterationLimitExceeded`**：`react_max_iters` 到了就中断（第 8 篇），ChatRuntime 据此记 failed。复杂任务要留足迭代预算或拆子图（SpawnSubagent，第 12 篇）。
- **崩溃恢复靠心跳 + 快照**：`ChatRecovery` 只能把失联 chat 收敛到终态，不能凭空续跑一半的图。真正要可续执行，得依赖 DAGStore 快照 + session 级 agent 状态（`AgentStateStore`）。

---

**小结**：本篇走通了 Host 的编排内核——`sop_to_nodes` 把纯计划 SOP 投影成带 `state/deps/output` 的 `TaskNode` 图；`get_ready_nodes`/`is_graph_done` 给出调度原语；`_validate_graph_topology` 用 Kahn 算法守死环与悬空引用；`apply_plan_changes` 以"先模拟后落子 + 下游重置"保证动态改计划的原子与一致；`DAGStore`/`DAGBroadcaster` 管快照与广播；`ChatRuntime`（编排一轮）与 `AgentExecutor`（驱动一步）把图跑起来，并划清"客户端调度 vs 模型 agentic"的边界。下一篇讲执行发生在哪里、产出如何留痕：工作区隔离与产物溯源。
