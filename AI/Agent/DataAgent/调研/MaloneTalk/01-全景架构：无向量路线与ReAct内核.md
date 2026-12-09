# MaloneTalk DataAgent 拆解 01｜全景架构：无向量路线与 ReAct 内核

> 系列第 1 篇。拆解对象是 [MaloneTalk/DataAgent](https://github.com/MaloneTalk/DataAgent)——一个独立开源项目（不是任何仓库的 fork），AGPLv3 协议，定位是「面向业务人员的自然语言数据分析智能体」。它与主流 Text-to-SQL 方案最大的分歧写在仓库描述里：**no vector retrieval, pure JDBC multi-datasource support, with a semantic layer that maps business language to schemas**。
>
> 源码基准：main 分支 commit `76986d8`（2026-11-21，`Hotfix/add view frontend (#192)`）。全文所有数字与结论均以该 commit 的代码为准，事实经 GitHub 远程接口逐项核验。

![全景架构](imgs/mt-01-arch.svg)

## 一、难点引入：企业问数的三个老问题

把「自然语言查数据库」做成产品，绕不开三个老问题：

1. **选表不准**。库里几百张表，向量召回靠余弦相似度猜「哪些表相关」，误召回和漏召回都常见，还要额外养一套 embedding 模型与向量索引。
2. **执行不可控**。模型生成的 SQL 直接打到业务库，越权读列、全表扫描、取消不掉的慢查询，每一个都是生产事故。
3. **答案不可信**。用户拿到一个数字，不知道它来自哪张表、哪个口径、哪条 SQL，出了错无法追责。

这个项目的回答是一条「无向量」路线：用**语义层 + 模型推理**解决选表，用**AST 级 SQL 授权 + 执行护栏**解决可控，用**回答溯源**解决可信。本篇先建立全景：这套架构由什么组成、一次调用怎么走、ReAct 内核有哪些值得注意的工程细节。

## 二、仓库与技术栈：先核对事实

按 commit `76986d8` 的文件树统计：全仓 **545** 个跟踪文件，四个工程模块——`data-agent-backend`（387 个文件，全部 **370** 个 Java 文件都在这里）、`data-agent-frontend`（97 个文件，Vue 3）、`data-agent-cli`（28 个文件，TypeScript）、`docs`（13 篇文档），另有 `data-agent-skill/` 与 `skills/` 两份 Skill 定义、`sql/` 两份建表与迁移脚本。

后端技术栈（[pom.xml](https://github.com/MaloneTalk/DataAgent/blob/76986d8e0b5b3567c19571ab4b7140071a371749/data-agent-backend/pom.xml)）：

| 依赖 | 版本 | 用途 |
| --- | --- | --- |
| Spring Boot | 4.0.3 | Web / SSE / 事务 |
| JDK | 17 | record、文本块、模式匹配 |
| io.agentscope:agentscope | 1.0.11 | ReActAgent、Toolkit、SkillBox、Session |
| jsqlparser | 5.2 | SQL 解析与授权改写（经 mybatis-plus-jsqlparser 统一钉版本） |
| OpenTelemetry instrumentation | 2.9.0-alpha | reactor / logback / jdbc 三件套 |
| MyBatis-Plus | spring-boot4 starter | 元数据库访问 |
| HikariCP | Boot 管理 | 每数据源一个动态连接池 |

两个值得注意的选型事实：**Agent 运行时用的是 AgentScope 的 Java 版**（`io.agentscope.core`），不是 Spring AI；**SQL 安全完全建立在 jsqlparser 的 AST 上**，不是正则匹配。这两点决定了后面所有篇目的展开方式。

## 三、一次调用的全景路径

入口是 `POST /api/agent/chat/stream`（SSE）。核心在 [AgentService](https://github.com/MaloneTalk/DataAgent/blob/76986d8e0b5b3567c19571ab4b7140071a371749/data-agent-backend/src/main/java/io/github/malonetalk/agent/AgentService.java)（347 行），一次调用经过六段：

**第 1 段：执行注册。** `chatExecutions.start(sessionId, executionId)` 用 `putIfAbsent` 保证**一个会话同时只有一个执行**，冲突直接抛 `DATA_CONFLICT`。整个流式生命周期包在 `Flux.usingWhen` 里：资源获取是 start，资源释放是 `Execution::finish`——这个 finish 会等待所有 JDBC 任务真正退出（第 05 篇细讲）。

**第 2 段：权限与归属。** `permissions.require(userId, ANALYSIS_CHAT_USE)` 校验功能权限点，`sessionService.requireOwnership` 校验会话归属——注释强调这一步必须在装载记忆和绑定数据源**之前**完成，别人的会话连记忆都不该被读进内存。数据源范围在这里定死：新消息用请求传入的 `datasourceIds`（缺省取用户全部可访问的启用数据源），**续聊消息则从会话存储里恢复上一轮的范围**，不允许中途换 scope。

`resolveDatasourceIds` 的分支值得展开：请求为空时取可访问集合排序返回，可访问集合也为空直接 FORBIDDEN；显式传入时**逐个**过两道检查——不在 ACTIVE 集合里报 `BAD_REQUEST: Datasource unavailable`，不在可访问集合里报 `FORBIDDEN: Datasource access denied`，两种失败语义分开，模型和前端能区分「配置问题」与「权限问题」。定好的范围经 `replaceSessionDatasources` 写进会话存储；续聊时若存储里的范围已空（数据源被删或权限被收回），抛专门的 `BOUND_DATASOURCE_UNAVAILABLE`，而不是静默换一个范围继续跑。

**第 3 段：装配 Agent。** 每轮新建 `InMemoryMemory`，`agent.loadIfExists(session, sessionId)` 从 MySQL 会话装载历史；`ReActAgent.builder()` 装入模型、全局 Toolkit、SkillBox、事件钩子，`maxIters(10)`。

装配里有个安全关键动作：`ToolExecutionContext` 注册了两样东西——`ToolCallContext`（sessionId、userId、允许的数据源 ID 列表、执行句柄）和 `Memory` 实例。工具方法签名里的 `ToolCallContext ctx` 参数由框架从这个执行上下文注入，**不经过模型生成的工具入参**。也就是说，模型能决定调哪个工具、传什么业务参数，但「我是谁、我能碰哪些数据源」这两个事实它伪造不了——身份走带外通道，是整套工具面安全的地基（第 03、08 篇还会回到这一点）。

**第 4 段：ReAct 循环。** 模型思考 → 调工具 → 读结果 → 再思考，最多 10 轮。工具面共 **12 个**（`agent/tools/impls/` 下逐个数过）：

| 工具 | 职责 | 详见 |
| --- | --- | --- |
| `get_datasources` / `get_domains` | 列出可用数据源 / 业务域 | 03 |
| `get_tables` / `get_table_schema` | 按域返回语义表 / 单表列结构 | 03 |
| `get_metric_caliber` | 指标口径查询 | 03 |
| `execute_sql` | 只读 SQL 执行（授权 + 护栏） | 04 / 05 |
| `execute_python` | 统计分析（pandas/numpy/scipy） | 07 |
| `generate_chart` / `generate_report` | 图表 / 报告 | 07 |
| `export_table` | 大批量导出 | 07 |
| `get_date_info` | 日期 / 节假日 / 调休 | 01 |
| `ask_user` | 反问用户，挂起等待回答 | 01 |

**第 5 段：流式输出。** 钩子事件经 `EventConverter` 转成 `ChatStreamEvent` 推给前端，工具调用与结果事件同时被收集进溯源列表（第 06 篇）。

**第 6 段：收尾。** `doOnComplete` 存 COMPLETE 状态的回答溯源；`doFinally` 里 `agent.saveTo(session, sessionId)` 落库记忆，非正常结束再补一份 PARTIAL 溯源。OTel trace context 在入口用 `ContextPropagationOperator` 种入 Reactor context，HTTP、Agent、LLM、工具、JDBC 共享同一条 trace。

收尾还有两个容易忽略的健壮性细节。其一，溯源保存包在 try-catch 里，失败只记 error 日志——**证据落库失败不能把已经流给用户的回答变成报错**。其二，整个流经过 `onErrorResume(this::toErrorEvent)`，任何异常都被翻译成带 `errorCode` 的 ERROR 事件，再 `concatWithValues` 补一个 `isLast=true` 的 DONE 事件收尾：前端永远能等到明确的终止信号，不会挂着一条不知道死活的 SSE。

## 四、系统提示词：规则写在 Java 文本块里

与「提示词放资源文件」的常见做法不同，这个项目的路由 SOP 直接写在 `AgentService.systemPrompt()` 的 Java 文本块里，每次调用动态格式化：

```java
return """
    你是一个数据助手，可以帮助用户查询数据库中的数据。
    当前时区是 Asia/Shanghai。
    今天是 %s，昨天是 %s，明天是 %s。
    当用户提到今天、昨天、明天、上周、本周等相对日期时，必须先按以上当前日期换算成具体日期。
    ...
    当前会话可能允许使用多个数据源。如果需要查询数据但尚未确定数据源，
    先调用 get_datasources；调用 get_tables、get_table_schema、get_metric_caliber、
    execute_sql 或 export_table 时，如果存在多个可选数据源，必须传 datasource_id。
    不同数据源的同名表不能混用。
    用户需要图表时，先执行 SQL 获取 Result ID，再调用 generate_chart，图表数值必须来自该查询结果。
    SQL 负责聚合与排序；绘图只指定字段映射。修改图表类型时可复用本会话已有的 Result ID。
    """.formatted(today, today.minusDays(1), today.plusDays(1));
```

三个设计点值得记住：

1. **日期注入而非日期推理**。「今天/昨天」直接算好塞进提示词，相对日期的换算错误被消灭在源头；复杂的节假日/调休交给 `get_date_info` 工具。
2. **多数据源纪律**。「必须传 datasource_id」「同名表不能混用」写进 SOP，但真正兜底的是工具侧的 `ToolDatasourceResolver`——提示词只是第一道防线（第 03 篇）。
3. **图表数值纪律**。「图表数值必须来自查询结果」对应 `ChartService` 的快照机制：绘图工具根本不接受数据参数，只接受 Result ID（第 07 篇）。

这套 SOP 的风格是**只给纪律、不给死路径**：先查什么后查什么由模型按上下文决定，Java 侧用工具契约保证每一步的质量。

## 五、流式与取消：一个针对上游缺陷的 workaround

[AgentEventStream](https://github.com/MaloneTalk/DataAgent/blob/76986d8e0b5b3567c19571ab4b7140071a371749/data-agent-backend/src/main/java/io/github/malonetalk/agent/AgentEventStream.java) 里有一段值得抄走的注释：

```java
// AgentScope 1.0.11's stream() independently subscribes to call(), losing cancellation.
return Flux.merge(
        events.asFlux(),
        agent.call(message)
                .doOnSuccess(result -> complete())
                .thenMany(Flux.<Event>empty()))
        .doOnCancel(agent::interrupt);
```

它没有用 AgentScope 自带的 `stream()`，而是自己实现 `Hook`：把 `ReasoningChunkEvent` / `ActingChunkEvent` / `SummaryChunkEvent` 及对应的 Post 事件转进一个 `Sinks.many().unicast()`，再用 `Flux.merge` 把事件流与 `agent.call()` 本体合并——**让真正的 Agent 调用留在事件流的取消链里**，SSE 断开时 `doOnCancel(agent::interrupt)` 能真正打断 Agent。

这是依赖上游框架时的典型工程姿态：框架的流式 API 丢了取消语义，就在外面包一层把语义补回来，而不是 fork 框架。外层 `chatStream` 再叠一道 `takeUntilOther(execution.cancellation())`，保证「用户点停止」与「SSE 断开」两条取消路径都生效。

## 六、ask_user：用异常实现的挂起-恢复

反问工具 [AskUserTool](https://github.com/MaloneTalk/DataAgent/blob/76986d8e0b5b3567c19571ab4b7140071a371749/data-agent-backend/src/main/java/io/github/malonetalk/agent/tools/impls/AskUserTool.java) 的实现只有一行核心逻辑：

```java
throw new ToolSuspendException(question);
```

它不返回结果，而是抛出 AgentScope 的挂起异常，把问题透出到前端，本轮执行就此停住。用户回答后，前端带着 `toolResults` 重新发起请求，`AgentService` 走恢复路径：

- `enablePendingToolRecovery(true)` 让 Agent 从挂起的工具调用处继续；
- `validateClientToolResults` 做严格校验：**只接受 `ask_user` 的结果，且 `toolCallId` 必须在会话历史里真实处于 pending 状态**，否则直接 FORBIDDEN——客户端不能伪造任意工具的结果注入对话；
- 恢复轮的数据源范围从会话存储读取，与挂起前一致；
- 溯源按 `answerId` 合并多轮证据（第 06 篇）。`answerId` 的取法有讲究：普通轮取本条用户消息的 ID，恢复轮则取 `sessionService.getLatestUserMessageId`——**证据永远挂在最初那个问题上**，而不是挂在「用户的补充回答」这条 TOOL 消息上。用户视角里这是一次提问一次回答，数据模型也这么建模。

还有一个细节：恢复轮的用户消息不是 TEXT 而是 `MsgRole.TOOL`，内容是 `ToolResultBlock`（带原 `toolCallId`）。对模型来说，这就是上一轮那次工具调用「终于返回了」，对话状态无缝续接。

「反问」因此不是一次新的问答，而是**同一次回答的两段执行**，证据链在中间不断。

## 七、取舍与局限

- **无向量 = 零索引维护，但依赖域配置质量**。选表准确率的上限从「embedding 模型好坏」转移到「管理员把域和表描述配得好不好」。表多到几百张、域描述含糊时，模型推理也会失准（第 03 篇展开）。
- **全局 Toolkit，工具名是全局唯一资源**。所有 `DataAgentTool` Bean 在 `@PostConstruct` 一次性注册进同一个 Toolkit，数据源身份靠工具参数 `datasource_id` 承载，而不是像某些方案那样把数据源编进工具名。
- **maxIters=10 的预算张力**。一次「选域 → 选表 → 查口径 → 生成 SQL → 执行 → 绘图」的正常路径就要 6 轮以上，改写一次 SQL 再加 2 轮，10 轮够用但不宽裕。
- **MCP 尚未闭环**。仓库有 MCP Server 配置的增删改查（`McpServerService`），但 README 明确「当前尚未将外部 MCP 工具接入 Agent 工具箱」——配置管理先行，运行时接入还在路上。

## 八、数字口径（逐项远程核验）

- 仓库：独立仓库（`fork: false`），AGPLv3，main HEAD `76986d8`（2026-11-21）；跟踪文件 **545**（backend 387 / frontend 97 / cli 28 / docs 13）；Java 文件 **370**。
- 运行时：agentscope **1.0.11**，`maxIters=10`，`enablePendingToolRecovery=true`；工具 **12** 个；系统提示词为 Java 文本块，注入今天/昨天/明天三个日期。
- 执行：一会话一执行（`putIfAbsent`）；溯源双状态 COMPLETE / PARTIAL；恢复轮仅接受 pending 的 `ask_user` 结果。

## 九、系列导航

- 01｜全景架构：无向量路线与 ReAct 内核（本篇）
- [02｜语义层：域组织、物理同步与指标业务属性](02-语义层：域组织、物理同步与指标业务属性.md)
- [03｜推理式选表：用工具契约替代向量召回](03-推理式选表：用工具契约替代向量召回.md)
- [04｜SQL 授权：把 AST 改写成授权投影](04-SQL授权：把AST改写成授权投影.md)
- [05｜执行护栏：动态连接池与可确认的取消](05-执行护栏：动态连接池与可确认的取消.md)
- [06｜回答溯源：从工具事件重建证据链](06-回答溯源：从工具事件重建证据链.md)
- [07｜分析与交付：Python 内联计算与图表快照](07-分析与交付：Python内联计算与图表快照.md)
- [08｜开放集成：PAT、CLI、Skill 与多模型底座](08-开放集成：PAT、CLI、Skill与多模型底座.md)
