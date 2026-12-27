# QwenPaw-Data 实现细节系列 · 总索引

> 面向读者:需要对 QwenPaw-Data 做二次开发或参考实现的工程师。
> 取材原则:**以 `packages/` 最新源码为准**(非文档转述),逐段拆解核心实现原理,按系统分层循序渐进,每篇文末集中复盘踩坑/异常/边界。
> 本系列共 **14 篇正文**,分四部分。建议按编号顺序阅读;有经验者可直接跳读某部分。

## 怎么读这个系列

QwenPaw-Data 是一个企业级 agentic data system,运行时是**双引擎**拓扑:DataBridge(记忆/检索面,`:8765`)+ Host(编排/执行面,`:8766`),外加 Console 门户(`:8767`)与 Auth 控制面(`:8088`)。整个系列沿一条主线展开:

```mermaid
flowchart LR
    P1["第一部分 · 哲学与骨架 (1-2)"] --> P2["第二部分 · DataBridge 图记忆 (3-6)"]
    P2 --> P3["第三部分 · Host 编排引擎 (7-12)"]
    P3 --> P4["第四部分 · 技能·安全·发布 (13-14)"]
```

- 想理解"系统为什么这么设计"→ 从 **第 1 篇** 起。
- 只想改 DataBridge 的图/检索 → 直奔 **第 3-6 篇**。
- 只想改 Host 的 Agent/编排/事件流 → 直奔 **第 7-12 篇**。
- 关心安全、多租户隔离与发布 → **第 10、14 篇** 是关键。

---

## 第一部分 · 地基与运行时

### [第 1 篇 · 项目总览与设计哲学](./01-项目总览与设计哲学.md)
三条设计原则(data-native / semantic grounding / human-system co-evolution)、五大组件(DataBridge/Skill-Hub/Host/Self-Judge/RSI)到八个包的映射、双引擎端口拓扑,并以 "analyze average GAAP of valid users for product X" 贯穿一次端到端走查。
- 核心源码:`README.md`、`docs/Technical_Report_2.0.pdf`、`assets/architecture_2.0.png`、`pyproject.toml`

### [第 2 篇 · 工程骨架与本地运行时](./02-工程骨架与本地运行时.md)
Python + uv workspace monorepo 的八包依赖图、双 venv 隔离、`.env` 进程环境优先的极简加载、`init_local.py` 四阶段初始化与 `start_local.py` 带校验的状态机式启动与进程组收尸,以及无模型 API 的确定性 smoke test。
- 核心源码:`pyproject.toml`、`scripts/init_local.py`、`scripts/start_local.py`、`scripts/start_databridge.sh`、`examples/init_demo.sh`、`examples/smoke_test.py`

---

## 第二部分 · DataBridge 图记忆(重点)

### [第 3 篇 · 三图五阶段架构总纲与存储后端](./03-DataBridge三图五阶段架构总纲与存储后端.md)
Metadata/Topology/Knowledge 三张图如何映射到 `schema.py` 标签与 writer 模块,Build→Store→Retrieve→Learn→Govern 五阶段如何映射到目录;`GraphBackend` 抽象、`registry.get_backend()` 单开关选后端、幂等 schema 初始化与 `store/` 门面分工。
- 核心源码:`context_manager/graph/backends/`(neo4j_backend/base/registry)、`graph/schema.py`、`graph/schema_init.py`、`store/neo4j`、`store/holoage`

### [第 4 篇 · 语义编织 Weave——从 SQLite 编辑层到图](./04-语义编织Weave从编辑层到图.md)
Build 阶段内核:`semantic_config` 的请求级原子事务,到"编辑即发布(before/after 快照 diff)"与"显式 weave-task(FULL/增量)"两条入库路径,最终收敛到 `run_semantic_import_impl` 的"清理→逻辑层→逻辑关系→物理层→接地"五步。
- 核心源码:`semantic_config/`(CRUD+Excel import+routers/services)、`context_manager/metadata/weaving`、`sync/physical`、`graph/semantic_import_service.py`、`semantic_pipeline.py`、`semantic_incremental_write.py`

### [第 5 篇 · 检索与意图理解 search_context](./05-检索与意图理解search_context.md)
Retrieve 阶段:L1/L2/L3 API 分层、SSE/同步双封装,六步流水线(预处理拆分→解析→锚点→遍历→相关性/重排→合成),L1 整形(primary/alternatives/knowledge notes/schema_prompt)与快照回写的学习闭环。
- 核心源码:`api/cm_api.py`、`api/ctx_pipeline.py`(`_run_pipeline_front`/`_run_pipeline_front_sse`)、`api/ctx_service.py`、`retrieval.py`、`runtime/`(resolver/anchors/traversal/rerank/relevance/synthesis/decision_llm)

### [第 6 篇 · 知识图谱·用户图谱·数据访问与 MCP 桥接](./06-知识用户图谱·数据访问·MCP桥接.md)
Learn/Govern 与数据面:文档经 chunk→Pass A/B/C/D 进 KG、embedding 让图可语义检索、用户记忆挂进 userspace、冲突经 RRF 筛查 + 决策树仲裁;`sql/query.py` 用 sqlglot AST 守只读准入,MCP 门面把语义与数据能力交给 Host。
- 核心源码:`knowledge/`(extractor/chunker/pipeline/resolve/trust)、`graph/embeddings.py`、`user/algo`、`user/loader`、`conflict/`、`sql/connectors/`、`sql/query.py`、`sql_dataset_guard.py`、`mcp/server.py`、`mcp/cm_server.py`

---

## 第三部分 · Host 编排引擎(重点)

### [第 7 篇 · Host 全景与会话/领域模型](./07-Host全景与会话领域模型.md)
Host 骨架:`create_app` 双路由契约、`lifespan` 的"先注册清理再启动"装配链、`auth_middleware` 的 fail-closed 三 ContextVar;以不可变 `Identity` 为坐标,`Session`(权限/单活跃/血缘)与 `Chat`(状态机/心跳)为核心、`ChatCommand`(协同队列)与 `SOP`(纯计划 DAG)为两翼。
- 核心源码:`host/core/api/app.py`、`api/routers`、`api/auth_middleware.py`、`domain/`(session/chat/identity/sop/preference/clarification/steer/tool_confirmation)、`session/store.py`

### [第 8 篇 · Agent 与工具执行](./08-Agent与工具执行.md)
Host 的执行主体:`QwenPawDataAgent` 以 BYPASS 权限 + 统一流式聚合接入 AgentScope;`DataAgentBuilder.build_toolkit` 把 workspace/MCP/plan/ui/ask/cron/subagent/skill 缝成带命名冲突守卫的工具清单 + 有序 middleware 管线;`providers` 用 `build_model` 把偏好模型翻成带 usage/tracing 的 model 并守多模态安全。
- 核心源码:`agent/qwenpaw_data_agent.py`、`runtime/builder`、`agent/tools/`、`agent/middleware`、`providers/`(factory/registry/builtins/usage)

### [第 9 篇 · SOP/DAG 编排与执行引擎](./09-SOP-DAG编排与执行引擎.md)
Host 编排内核:`sop_to_nodes` 投影成 `TaskNode` 图,`get_ready_nodes`/`is_graph_done` 给调度原语,`_validate_graph_topology` 用 Kahn 算法守死环与悬空引用,`apply_plan_changes` 以"先模拟后落子 + 下游重置"保证动态改计划的原子一致;`ChatRuntime`(编排一轮)与 `AgentExecutor`(驱动一步)划清"客户端调度 vs 模型 agentic"边界。
- 核心源码:`orchestration/task_graph.py`、`orchestration/dag_store.py`、`runtime/executor.py`、`runtime/chat_runtime.py`、`runtime/turn.py`、`runtime/recovery.py`

### [第 10 篇 · 工作区隔离与产物溯源](./10-工作区隔离与产物溯源.md)
执行环境隔离 + 产物访问溯源统一到 `UserAgentPaths` 路径骨架:`stable_workspace_id` 管复用与生命周期,`ManagedDockerBash` 用 supervisor/reaper 管进程兜底,`ArtifactItem` 的 `graph_id/node_id` 管血缘,`resolve_session_file` + `open_resolved_workspace_file`(fd 固化)+ CSP + HMAC 管安全出口。
- 核心源码:`workspace/`(workspace_manager + docker/local/cloud/fc/acs backend)、`orchestration/artifact.py`、`paths.py`、`utils/workspace_file.py`、`api/routers/{artifact,files}.py`、`artifact_paths.py`

### [第 11 篇 · SSE 事件流与人机协同](./11-SSE事件流与人机协同.md)
"执行 → 事件 → 前端 → 干预 → 回流"闭环:`OutputStream` 每 chat 单写者生成有序、可重放、终态即锁死的事件日志;`format_sse` + `Last-Event-ID` + 事件表让断线续传幂等;steer/clarification/tool_confirmation 统一沉淀为 `ChatCommand`,由持有 runtime 的一方在节点边界消费。
- 核心源码:`stream/hub.py`、`stream/output_stream.py`、`api/sse.py`、`stream_objects.py`、`api/routers/events.py`、`domain/chat_command.py`

### [第 12 篇 · Self-Judge 与 RSI 自进化 + Tracing](./12-Self-Judge与RSI自进化-Tracing.md)
学习回路:`ReviewAgent` 在隔离会话里凭 trace 证据打分(Self-Judge),`SettlementDetector/Confirmer` 把每轮经验保守沉淀成卡片并回流图记忆与技能(RSI),`qwenpaw-data-tracing` 用 OTLP→Langfuse 提供可观测底座与 `ScoreEvent` 评分通道。
- 核心源码:`agent/review_agent/`、`agent/spawn_subagent.py`、`subagent_result.py`、`algo/settlement/`(manager/detector/confirmer)、`agent/middleware/settlement.py`、`qwenpaw-data-tracing`(core/export)

---

## 第四部分 · 技能 · 安全 · 发布

### [第 13 篇 · Skill-Hub 技能体系](./13-Skill-Hub技能体系.md)
系统"知识层":技能以纯资产包形态承载专家方法论,六层分工(routing/planning/workflows/atomic/domains/meta)+ L0 路由;`SKILL.md` 规范、`.qwenpaw-data-builtin-version` 内容摘要驱动的内置刷新,`SkillManager` 的"先记账后写盘 + expect 乐观锁 + 内置只读"保障人写与 RSI 自动进化安全演进。
- 核心源码:`qwenpaw-data-skills/skills/`、`SKILL.md`、`utils/skill.py`、`domain/skill_manager.py`、`skills/qwenpaw-data-cli/SKILL.md`

### [第 14 篇 · 安全模型与前端/CLI/发布治理](./14-安全模型与前端CLI发布治理.md)
贯穿全系列的安全收束:RBAC `PERMISSION_MATRIX`(默认拒绝 + 前后端双份同步)、令牌=线索每请求从 DB 重解析 + fail-closed、服务端代签临时访问、Breakglass 一次性 Cypher 授权(绑 query_digest + TTL 夹 30-900s)、`is_safe_loopback_request` 反 rebinding/CSRF 边缘控制,以及 Console 三产物、CLI 命令组、`verify.sh` 发布闸口。
- 核心源码:`qwenpaw-data-auth/`(permissions/authorization/authentication/local/token/password/breakglass/audit/server)、`host/core/api/auth_middleware.py`、`scripts/build_console.py`、`qwenpaw-data-cli/commands/__init__.py`、`scripts/verify.sh`

---

## 一张图看全系列的依赖关系

```mermaid
flowchart TD
    A1["1 哲学"] --- A2["2 运行时骨架"]
    A2 --> Part2
    A2 --> Part3
    subgraph Part2["DataBridge 记忆/检索 (3-6)"]
        direction TB
        A3["3 三图五阶段"] --> A4["4 Weave Build"] --> A5["5 Retrieve"] --> A6["6 Learn/Govern+MCP"]
    end
    subgraph Part3["Host 编排/执行 (7-12)"]
        direction TB
        A7["7 领域模型"] --> A8["8 Agent/工具"] --> A9["9 SOP/DAG"] --> A10["10 工作区/产物"] --> A11["11 SSE/协同"] --> A12["12 Self-Judge/RSI/Tracing"]
    end
    A6 -.->|MCP 桥接| A8
    A12 --> A13["13 Skill-Hub"]
    A13 --> A14["14 安全/前端/CLI/发布"]
    A14 -.横切全系列.-> Part2
    A14 -.横切.-> Part3
```

## 二次开发快速定位

| 你想改的东西 | 直接看 |
| --- | --- |
| 加一种数据源 / connector | 第 6 篇(`sql/connectors/`) |
| 改语义层建模 / 导入逻辑 | 第 4 篇(`semantic_import_service.py`) |
| 调检索算法、锚点、重排 | 第 5 篇(`runtime/`) |
| 加/改 Agent 工具 | 第 8 篇(`agent/tools/` + `runtime/builder`) |
| 改编排/DAG 调度 | 第 9 篇(`orchestration/task_graph.py`) |
| 换执行沙箱后端 | 第 10 篇(`workspace/`) |
| 加一种事件类型 | 第 11 篇(`stream_objects.py` + `output_stream.py`) |
| 写一个技能包 | 第 13 篇(`SKILL.md` 规范) |
| 加权限位 / 部署加固 | 第 14 篇(`permissions.py` + `local.py`) |

> 全部正文位于本目录 `blog/qwenpaw-data-implementation/`,均不依赖任何仓库现有文件改动;配图统一采用 Mermaid。阅读时建议对照 `packages/` 源码同步验证。
