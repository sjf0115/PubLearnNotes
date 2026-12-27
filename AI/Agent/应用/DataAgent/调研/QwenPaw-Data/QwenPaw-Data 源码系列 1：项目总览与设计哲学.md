# QwenPaw-Data 实现细节系列 · 第 1 篇：项目总览与设计哲学

> 这是「面向二次开发与参考实现」系列的第一篇。本篇不谈具体算法，而是先把整个系统的世界观、组件边界和一次完整数据任务的调用链建立起来。后续每一篇都会回到 `packages/` 下的真实源码逐段拆解，本篇给出的文件地图会作为整个系列的坐标系。

## 0. 为什么先读这一篇

QwenPaw-Data 不是一个"单体应用"，而是一个由 **8 个 Python 包**、**多个独立服务进程**、**三张图数据库视图** 组成的 agentic 数据分析系统。仓库里 `packages/qwenpaw-data-context` 单包就有近 900 个 Python 文件，`qwenpaw-data-host-core` 超过 600 个。直接扎进代码极易迷路。

因此在动手读代码前，先用一篇篇幅回答三个问题：

1. 它想解决什么问题，设计哲学是什么？
2. 五大概念组件如何映射到 8 个物理包？
3. 一句"分析有效用户的 GAAP 均值"是如何在多个服务之间流转并落地的？

## 1. 问题的迁移：从"完成单次请求"到"人-系统持续协作"

`README.md` 开头给出了这套系统的立论基础。企业数据分析正在从"agent 完成单个请求"转向"用户、系统与企业环境之间的持续协作"。这个迁移带来三个系统性难题：

- **数据与业务信息持续变化**：表结构、指标口径、业务事件每天都在漂移。
- **用户多样、意图模糊**：同一个"活跃度"，不同角色想看的粒度完全不同。
- **固定的分析框架必须同时跟上这两者**：harness（分析骨架）不能写死。

对应地，QwenPaw-Data 2.0 立了三条设计原则，这三条原则会贯穿后续所有源码篇章，务必先记牢：

| 原则 | 英文 | 在代码里的落点 |
| --- | --- | --- |
| 数据原生 | data-native | 以"数据集(dataset)"为分析基本单元，每步都是数据集变换，且结论背后的证据被保留（Host 的 artifact 注册与 provenance） |
| 语义接地 | semantic grounding | 用户问题被逐层连接到业务语义、计算定义与物理数据（DataBridge 的 search_context / semantic_config / weave） |
| 人-系统共演化 | human-system co-evolution | 任务内是分析迭代，跨任务是知识/方法/框架的修订（Self-Judge + RSI） |

"数据原生"这条尤其关键：它决定了 Host 不是一次性问答机器，而是把每次分析拆成"数据集 → 变换 → 新数据集"的链条，并且要求每个中间产物都可追溯。这正是后面第 10 篇（产物溯源）要展开的核心。

## 2. 五大概念组件 → 八个物理包

`README.md` 用五个组件描述系统。但仓库是按 Python 包组织的，二者不是一一对应。理解这层映射，是读代码的前提。

概念组件（README）：

- **DataBridge**：语义底座，管理 ontology 与图资产（元数据图、知识图、用户图）。
- **Skill-Hub**：方法复用，存放可复用的分析技能。
- **Host**：执行控制，编排 agent、调用工具、管理工作区、保存产物。
- **Self-Judge**：在独立上下文里评审需求、过程与证据。
- **RSI**：把任务记录与用户反馈转化为受控的能力修订。

物理包（`pyproject.toml` 的 `[tool.uv.workspace].members`）：

```text
packages/
├── qwenpaw-data-context    # DataBridge 后端(三图五阶段 + semantic_config + MCP),≈887 py 文件
├── qwenpaw-data-host-core  # Host 编排引擎(agent/SOP-DAG/workspace/SSE/session),≈608 py 文件
├── qwenpaw-data-skills     # Skill-Hub 纯资产包(SKILL.md + scripts)
├── qwenpaw-data-auth       # 统一认证与授权(RBAC / scoped keys)
├── qwenpaw-data-tracing    # OpenTelemetry → Langfuse 的追踪基座
├── qwenpaw-data-cli        # qwenpaw-data 命令行(管理/诊断/SOP run)
├── qwenpaw-data-console    # 浏览器门户(chat UI + DataBridge UI)
└── qwenpaw-data-ui-tokens  # 前端设计令牌(0 py 文件,纯样式资产)
```

映射关系可以这样记：

- **DataBridge ≈ qwenpaw-data-context**（`packages/qwenpaw-data-context/README.md` 明确写它是"三图五阶段"的图记忆底座，从独立的 context-management 项目合并而来）。
- **Host ≈ qwenpaw-data-host-core**，CLI 与 Console 是它的两种消费入口。
- **Skill-Hub ≈ qwenpaw-data-skills**（README 自称是"pure asset package"，纯资产，不含运行逻辑）。
- **Self-Judge / RSI 不是独立包**：Self-Judge 落在 `host-core` 的 `agent/review_agent/`；RSI 是一种跨包机制（tracing 采集 + Host 落库 + CLI migration/技能刷新），没有单独的"rsi 包"。

这个"概念组件 ≠ 物理包"的事实本身就是二次开发的第一号坑：文档里读到的名词，需要在源码里找到它真正的归属。本系列后面每一篇开头都会先做这件事。

## 3. 双引擎运行拓扑

从进程视角，本地开发时会同时跑起多个服务，端口分配是理解调试的第一把钥匙（来源：根 `README.md` 与各包 README）：

```text
Neo4j            :7474 / :7687     # 图存储(DataBridge 侧)
DataBridge API   :8765             # qwenpaw-data-context,FastAPI + MCP
DataBridge UI    :3000             # Vite 前端(context/frontend)
Host API         :8766             # qwenpaw-data-host-core headless service
Console 门户     :8767             # qwenpaw-data-console,代理 Host + DataBridge
Auth API         :8088             # qwenpaw-data-auth,多用户 RBAC 时才用
```

关键认知有三点：

1. **两个后端引擎彼此独立**：DataBridge（context）和 Host（host-core）是两个 FastAPI 服务，各自有自己的生命周期。`README.md` 的 Quick Start 里，DataBridge 由 `scripts/start_local.py` 拉起，Host 要另开终端用 `uvicorn --factory qwenpaw_data.host.core.api.app:create_app` 单独启动。
2. **Console 只是薄门户**：`qwenpaw-data-console/README.md` 说明它把 chat UI 与 DataBridge UI 从同一个源站 `:8767` 代理出去，本身不启后端、不需要 Node.js（wheel 里带的是预构建产物）。
3. **Auth 默认不强制**：`qwenpaw-data-auth/README.md` 的 `QWENPAW_DATA_AUTH_MODE` 默认 `local`（单用户本地），只有 `multi-user` 才启用完整 RBAC。OSS 本地体验是"无需登录"的。

这套拓扑决定了你调试"一句提问得到答案"的路径：Console(:8767) → Host(:8766) → 通过 MCP 调 DataBridge(:8765) → Neo4j(:7687) / 真实数据库。

## 4. 一次端到端数据任务的调用链

`README.md` 的 "End-to-End Walkthrough" 用了一个贯穿全系列的例子：

> "分析产品 X 有效用户的平均 GAAP 值，展示趋势并用相关 KG 事件解释尖峰。"

我们把它翻译成源码层面的五个阶段，这也是本系列第 3-13 篇的章节预告：

```mermaid
flowchart LR
    U["用户提问"] --> P["阶段一 · 规划 Plan<br/>(Host: routing/planning → DAG)"]
    P --> R["阶段二 · 取数 Retrieval<br/>(DataBridge: KG/MG 接地 → SQL)"]
    R --> A["阶段三 · 分析 Analysis<br/>(Host: atomic skills + 归因)"]
    A --> G["阶段四 · 报告 Report<br/>(结论+图表+provenance)"]
    G --> E["阶段五 · 自进化 Self-evolution<br/>(Self-Judge + RSI)"]
    E -. 候选修订 .-> R
```

**阶段一 · 规划（Plan）**
Host 读取 `qwenpaw-data-skills` 里的 routing / planning 技能，把请求分解成 DAG 形工作流（取数 → 异常检测 → 按用户类型/地区并行下钻 → 因果分析 → 生成报告）。代码落点是 `host-core` 的 `orchestration/task_graph.py`（SOP/DAG 模型）与 `runtime/executor.py`。DataBridge 此时通过语义层提供"哪些指标/实体/维度被允许"的约束提示。

**阶段二 · 取数（Data retrieval）**
DataBridge 把"有效用户"这类业务词通过 Knowledge Graph 解析、通过 Metadata Graph 定位 GAAP 指标，把逻辑定义连到物理表和列（`context_manager/graph/semantic_import_service.py`、`retrieval` 相关模块）。Host 调用数据访问工具，把结果数据集注册成 artifact（`orchestration/artifact.py`）。

**阶段三 · 分析（Analysis）**
Host 按 Skill-Hub 里 `bi-anomaly-detection`、`bi-dimension-drilldown` 等原子技能执行（见 `skills/atomic/` 下的 `SKILL.md` + `scripts/`）。归因阶段由 DataBridge 提供证据（知识 + trace 历史）。

**阶段四 · 报告（Report generation）**
Host 用 report-generation 技能把结论、图表、方法与来源链接组织成报告，DataBridge 提供 provenance，让每个头条结论都能回溯到指标定义、取到的数据、分析路径。

**阶段五 · 自进化（Self-evolution）**
交付后 Self-Judge 在独立上下文评审（`host-core/agent/review_agent/`），RSI 把执行 trace、用户反馈、新口径转化为对 DataBridge / Skill-Hub 的候选修订。tracing 数据经 `qwenpaw-data-tracing` 导出到 Langfuse。

一个容易被忽略、但对二次开发极其重要的边界，写在 `qwenpaw-data-host-core/README.md`：SOP 的 DAG 调度是**客户端调度保证，不是模型强制的 DAG**——模型不能推进调度器，但它在单个节点内部的行为仍是 agentic 的；且当前**没有并行节点执行、没有持久化 DAG 断点续跑、没有自动重试或工具副作用回滚**。这类"看起来有、其实还没有"的边界，是本系列每篇复盘段重点标注的内容。

## 5. 支撑设施：鉴权、追踪、CLI

除了主链路的两大引擎，还有三个包在"托底"，二次开发时几乎必然打交道：

- **qwenpaw-data-auth**：`README.md` 给出四级角色（platform_admin / tenant_admin / ws_admin / member）与一张 resource×role 权限矩阵（唯一事实源是 `src/qwenpaw_data_auth/permissions.py`，前端有镜像 `context/frontend/src/auth/permissions.ts` 必须同步）。所有 API 路由在显式分类前 **fail-closed**。安全模型细节留到第 14 篇。
- **qwenpaw-data-tracing**：`README.md` 说明它是共享的 OpenTelemetry 管道，分 `core/export/runtime` 三块，导出到 Langfuse v4，且**不依赖 host 或 context**——这是它能被两个引擎共享的原因。
- **qwenpaw-data-cli**：`qwenpaw-data` 命令提供 `datasource` / `semantic` / `doctor` / `run`/`chat` / `plan`/`execute` / `migration` 命令组。CLI 的 `plan`/`execute` 正是直接对第 9 篇 SOP 引擎的封装。

## 6. 二次开发的三个切入点

在通读全貌后，给准备二次开发的同学三个明确切入建议：

1. **想扩展"能回答什么业务问题"** → 从 DataBridge 入手：改 `semantic_config`（语义编辑层）与 weave 流程，或新增/调整 `qwenpaw-data-skills` 下的技能。这是"知识面"，改这里不动执行内核。
2. **想改"如何执行、用什么工具"** → 从 Host 入手：`orchestration/task_graph.py`（编排）、`agent/tools/`（工具）、`workspace/`（隔离）。这是"控制面"。
3. **想做集成/自动化** → 不要碰内部接口，用官方契约：`host-core` 的 `HostClient`（Python）或 `/api/v1` HTTP+SSE，以及 CLI 的 `run`/`plan`/`execute`。注意 `host-core/README.md` 反复强调旧的进程内 `QwenPawDataHost` 接口和 legacy planner **已废弃**，别照着老文档写代码。

## 7. 复盘：读这个项目最容易踩的坑

集中列出本阶段（建立总览认知）踩过的、以及必须提前知道坑：

- **概念词与包名对不上**：Self-Judge / RSI 没有独立包，别再找 `qwenpaw-data-rsi`。Self-Judge 在 `host-core/agent/review_agent/`。
- **端口记混导致调不通**：DataBridge 是 8765、Host 是 8766、Console 门户是 8767。README 的 Quick Start 明确要求三者共用同一个 `QWENPAW_DATA_API_TOKEN`，且要在**启动前**设好；这是服务间凭据，不是浏览器登录。
- **Host 只允许单 worker**：`host-core/README.md` 说明它是"进程内事件扇出（in-process event fan-out）"，必须 `--workers 1`。多 worker 会破坏 SSE 事件流。
- **"SOP DAG" 不等于"服务端会替你保证 DAG"**：并行、续跑、回滚、重试都还没实现；跨进程中断后不要指望重跑会跳过已完成节点——它会全部重跑。
- **默认本地无登录 ≠ 无鉴权**：即便 loopback，一旦设了 `QWENPAW_DATA_API_TOKEN` 就必须携带；对外暴露要先配 scoped keys 与 CORS。OSS 是"local-first 单用户"定位，别直接当多租户生产系统用。
- **Auth 有前后端两份权限源**：`permissions.py` 与前端 `permissions.ts` 是镜像关系，改一处不改另一处会造成前后端权限判断不一致，这是明确的同步要求。
- **旧数据布局不要自动迁移**：`host-core/README.md` 说默认本地模式若检测到历史 `host/host.db` 只会**告警、不读取不导入**；`QWENPAW_DATA_STORE=json` 现在会直接让启动失败（保护性检查），而不是静默回退。

---

**小结**：本篇建立了整个系列的坐标系——三条设计原则、五大组件到八个包的映射、双引擎端口拓扑，以及一句自然语言请求如何流经 Plan→检索→分析→报告→自进化五个阶段。下一篇我们进入"工程骨架与本地运行时"，把 `pyproject.toml` 的 uv workspace、`.env` 配置模型与 `scripts/init_local.py` / `start_local.py` 的启动决策流程彻底拆开。
