在之前的文章中，我们的 Agent 已经具备了推理、工具调用、知识检索和人工审核的能力。但当面对复杂任务时——比如"帮我制定一份北京三日游攻略"或"分析公司 Q3 财报并给出建议"——一个常见问题浮现了：

> **Agent 想到哪做到哪，缺乏全局规划，容易遗漏关键步骤。**

想象一个无规划的 Agent 帮你写代码：它可能先写前端界面，发现缺少 API，回头补后端，又发现数据库设计不合理，最终代码结构混乱。而人类开发者会先画架构图、分模块、定接口，再逐块实现。

AgentScope Java 为这个问题提供了两代方案：**v1 的 PlanNotebook**（让 Agent 自主管理结构化计划）和 **v2 的 Plan Mode**（将"先规划后执行"编码为框架级的阶段切换 + HITL 审核）。本文将深入剖析两者的设计机制与实战用法。

---

## 1. 为什么需要任务规划？

### 1.1 无规划执行的困境

```
用户: "帮我建一个电商网站"

无规划 Agent:
  → 先写用户登录... 不对，得先有数据库
  → 回去建数据库... 发现表结构没设计好
  → 重新设计表... 又发现缺少商品分类字段
  → 来回折腾，代码一团糟

问题：遗漏功能、顺序混乱、无法追踪进度
```

### 1.2 有规划执行的优势

```
用户: "帮我建一个电商网站"

有规划 Agent:
  1. 创建计划：电商网站开发
     ├─ [x] 1. 数据库设计（用户表、商品表、订单表）
     ├─ [x] 2. 用户认证模块（注册/登录/权限）
     ├─ [ ] 3. 商品管理系统（CRUD/分类/搜索）
     ├─ [ ] 4. 购物车功能（添加/删除/结算）
     ├─ [ ] 5. 支付集成（支付宝/微信）
     └─ [ ] 6. 部署上线（Docker/Nginx）

  → 有序执行、进度可视、可追溯、不遗漏
```

### 1.3 核心设计哲学

AgentScope 的规划能力遵循一个原则：**给 Agent 能力，而非给 Agent 指令**。

| 传统方式 | AgentScope 方式 |
|---------|----------------|
| 人类预先写好任务清单 | Agent 自己创建、调整计划 |
| Agent 被动执行 | Agent 主动规划、追踪、汇报 |
| 进度不可见 | 每个子任务状态清晰可查 |
| 一次性的 | 可持久化、可恢复、可审计 |

---

## 2. v1 PlanNotebook 核心架构

### 2.1 组件全景

```mermaid
graph TB
    A[ReActAgent] --> B[PlanNotebook]
    B --> C[Plan 当前计划]
    C --> D[SubTask 1]
    C --> E[SubTask 2]
    C --> F[SubTask N]
    B --> G[PlanToHint 提示生成器]
    B --> H[PlanStorage 持久化]
    G --> I[PreReasoningEvent Hook]
    I --> A
    H --> J[JSON File / Memory]
```

| 组件 | 职责 | 关键设计 |
|------|------|---------|
| **Plan** | 计划模型：名称、描述、子任务列表、状态 | Agent 通过工具方法操作 |
| **SubTask** | 子任务：独立的状态和结果 | 状态机：TODO→IN_PROGRESS→DONE/ABANDONED |
| **PlanNotebook** | 计划管理器：自动注册工具、自动注入提示 | 核心入口，绑定到 Agent |
| **PlanToHint** | 将计划状态转为 Markdown 提示文本 | 每轮推理前自动注入 |
| **PlanStorage** | 持久化历史计划 | 支持 Memory / File 实现 |

### 2.2 状态流转

```mermaid
stateDiagram-v2
    [*] --> TODO: create_plan
    TODO --> IN_PROGRESS: Agent 开始执行
    IN_PROGRESS --> DONE: finish_subtask
    IN_PROGRESS --> ABANDONED: 放弃
    DONE --> [*]: finish_plan
    ABANDONED --> [*]
```

### 2.3 Plan 与 SubTask 数据模型

**Plan 字段**：

| 字段 | 类型 | 说明 |
|-----|------|------|
| `id` | UUID | 唯一标识 |
| `name` | String | 计划名称（建议不超过 10 词） |
| `description` | String | 详细描述（含约束和目标） |
| `expectedOutcome` | String | 预期结果（具体可衡量） |
| `subtasks` | List\<SubTask\> | 子任务列表 |
| `state` | PlanState | TODO / IN_PROGRESS / DONE / ABANDONED |
| `createdAt` | String | 创建时间 |
| `finishedAt` | String | 完成时间 |
| `outcome` | String | 实际结果 |

**SubTask 字段**：

| 字段 | 类型 | 说明 |
|-----|------|------|
| `name` | String | 子任务名称 |
| `description` | String | 详细描述 |
| `expectedOutcome` | String | 预期结果 |
| `state` | SubTaskState | TODO / IN_PROGRESS / DONE / ABANDONED |
| `outcome` | String | 实际结果 |

---

## 3. PlanNotebook 工作机制深入

### 3.1 自动注册工具

PlanNotebook 被绑定到 Agent 后，会自动向 Toolkit 中注册一组"计划管理工具"：

| 工具方法 | 功能 | Agent 何时调用 |
|---------|------|--------------|
| `create_plan` | 创建新计划及子任务 | 分析复杂任务后 |
| `revise_plan` | 修改现有计划 | 发现原计划不合理时 |
| `update_subtask` | 更新子任务状态或信息 | 子任务开始执行时 |
| `finish_subtask` | 标记子任务完成并记录结果 | 子任务执行完毕 |
| `finish_plan` | 标记整个计划完成 | 所有子任务完成后 |
| `view_subtasks` | 查看当前子任务列表和状态 | 随时查看进度 |

这些工具对 LLM 可见，模型会自主决定何时调用——这是 AgentScope "给能力不给指令"哲学的体现。

### 3.2 PlanToHint：核心驱动机制

PlanNotebook 最精妙的设计是 **PlanToHint**——它通过 Hook 机制在每次 Agent 推理前，自动将当前计划状态转换为 Markdown 提示注入上下文：

```mermaid
sequenceDiagram
    participant Agent as ReActAgent
    participant Hook as PlanToHint Hook
    participant NB as PlanNotebook
    participant LLM as Model

    Agent->>Hook: PreReasoningEvent 触发
    Hook->>NB: getCurrentPlan()
    NB-->>Hook: Plan (含 SubTask 列表和状态)
    Hook->>Hook: 渲染为 Markdown 提示文本
    Hook->>Hook: 注入到 inputMessages 末尾
    Hook-->>Agent: 修改后的 PreReasoningEvent
    Agent->>LLM: 发送给模型（含计划状态提示）
    LLM-->>Agent: 基于计划指导推理
```

**注入的提示文本示例**：

```markdown
# 当前计划：电商网站开发
**Description**: 构建一个包含用户系统、商品系统、订单系统的电商网站
**Expected Outcome**: 可正常访问的完整电商网站
**State**: in_progress

## Subtasks
- [x] 1. 数据库设计
  - **Expected**: 设计用户表、商品表、订单表
  - **State**: done
  - **Outcome**: 已完成，包含5张核心表

- [ ] 2. 用户认证模块
  - **Expected**: 实现注册、登录、JWT 鉴权
  - **State**: in_progress
  - **Outcome**:

- [ ] 3. 商品管理系统
  - **Expected**: 商品增删改查、分类管理
  - **State**: todo
```

Agent 看到这份提示后，就能清楚知道：当前处于哪个阶段、已经完成了什么、下一步该做什么——从而实现**自主的进度追踪和任务聚焦**。

### 3.3 工作流程全景

```mermaid
graph TD
    A[用户提出复杂任务] --> B[Agent 推理: 需要规划]
    B --> C[调用 create_plan]
    C --> D[PlanNotebook 创建 Plan + SubTasks]
    D --> E[PlanToHint 注入计划状态]
    E --> F[Agent 执行当前子任务]
    F --> G[调用 finish_subtask]
    G --> H{还有未完成的子任务?}
    H -->|是| E
    H -->|否| I[调用 finish_plan]
    I --> J[输出最终结果]
```

---

## 4. 启用与配置

### 4.1 最简方式：enablePlan

```java
ReActAgent agent = ReActAgent.builder()
        .name("Assistant")
        .model(model)
        .toolkit(toolkit)
        .enablePlan()  // 一行启用计划功能
        .build();
```

### 4.2 自定义配置

```java
PlanNotebook planNotebook = PlanNotebook.builder()
        .maxSubtasks(10)  // 限制子任务数量，防止计划过于庞大
        .storage(new InMemoryPlanStorage())  // 存储后端
        .build();

ReActAgent agent = ReActAgent.builder()
        .name("DevPlanner")
        .sysPrompt("你是全栈工程师，面对复杂需求先创建计划再按步执行。")
        .model(model)
        .toolkit(toolkit)
        .planNotebook(planNotebook)
        .maxIters(20)  // 计划执行可能需要更多轮次
        .build();
```

| 配置项 | 默认值 | 说明 |
|--------|-------|------|
| `maxSubtasks` | 无限制 | Agent 创建的最大子任务数，超出时模型需合并精简 |
| `storage` | InMemoryPlanStorage | 计划存储后端 |

---

## 5. 完整实战：让 Agent 学会规划

```java
public class PlanNotebookExample {

    private static class DevTools {
        @Tool(name = "init_database", description = "初始化数据库")
        public String initDatabase(
                @ToolParam(name = "schema", description = "数据库架构") String schema) {
            return "数据库初始化完成: " + schema;
        }

        @Tool(name = "create_api", description = "创建后端 API 接口")
        public String createApi(
                @ToolParam(name = "endpoint", description = "接口路径") String endpoint,
                @ToolParam(name = "method", description = "HTTP 方法") String method) {
            return "API " + method + " " + endpoint + " 创建完成";
        }

        @Tool(name = "deploy", description = "部署应用")
        public String deploy(
                @ToolParam(name = "environment", description = "部署环境") String env) {
            return "应用已部署到 " + env;
        }
    }

    public static void main(String[] args) {
        PlanNotebook planNotebook = PlanNotebook.builder()
                .maxSubtasks(10)
                .build();

        Toolkit toolkit = new Toolkit();
        toolkit.registerTool(new DevTools());

        ReActAgent agent = ReActAgent.builder()
                .name("DevPlanner")
                .model(DashScopeChatModel.builder()
                        .apiKey(System.getenv("DASHSCOPE_API_KEY"))
                        .modelName("qwen3-max")
                        .build())
                .sysPrompt("你是全栈开发工程师。面对复杂需求，先创建详细开发计划，再按步骤执行。每完成一个步骤更新计划状态。")
                .toolkit(toolkit)
                .planNotebook(planNotebook)
                .maxIters(20)
                .build();

        Msg response = agent.call(
                Msg.builder()
                        .role(MsgRole.USER)
                        .textContent("帮我构建一个简单的用户管理系统，包含注册、登录和个人资料编辑")
                        .build()
        ).block();

        System.out.println(response.getTextContent());

        // 执行后查看计划状态
        Plan plan = planNotebook.getCurrentPlan();
        if (plan != null) {
            System.out.println("计划状态: " + plan.getState());
            plan.getSubtasks().forEach(s -> 
                System.out.printf("  [%s] %s%n", s.getState(), s.getName()));
        }
    }
}
```

**Agent 内部执行流程**：

```
第1轮：Agent 推理 → 判断需要规划 → 调用 create_plan(name, subtasks=[...])
第2轮：PlanToHint 注入 → Agent 看到子任务1 [TODO] → 执行 init_database → finish_subtask
第3轮：PlanToHint 注入 → Agent 看到子任务2 [TODO] → 执行 create_api → finish_subtask
第4轮：PlanToHint 注入 → Agent 看到子任务3 [TODO] → 执行 create_api → finish_subtask
...
第N轮：PlanToHint 注入 → 所有子任务 [DONE] → 调用 finish_plan → 输出总结
```

---

## 6. 进阶：持久化与外部监控

### 6.1 计划存储

```java
// 内存存储（默认，进程结束丢失）
PlanNotebook planNotebook = PlanNotebook.builder()
        .storage(new InMemoryPlanStorage())
        .build();

// 文件存储（持久化，跨会话恢复）
PlanNotebook planNotebook = PlanNotebook.builder()
        .storage(new FilePlanStorage(Path.of("/data/plans")))
        .build();
```

### 6.2 外部读取计划状态

在 Agent 执行过程中或完成后，从应用层读取计划进度：

```java
Plan currentPlan = planNotebook.getCurrentPlan();
if (currentPlan != null) {
    System.out.println("计划: " + currentPlan.getName());
    System.out.println("状态: " + currentPlan.getState());
    long done = currentPlan.getSubtasks().stream()
            .filter(s -> s.getState() == SubTaskState.DONE).count();
    System.out.printf("进度: %d/%d%n", done, currentPlan.getSubtasks().size());
}
```

### 6.3 与 Human-in-the-Loop 结合

在关键子任务执行前插入人工审核（通过 Hook 拦截）：

```java
public class PlanApprovalHook implements Hook {
    private final PlanNotebook planNotebook;

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreActingEvent e) {
            String toolName = e.getToolUse().getName();

            // 当 Agent 准备执行 deploy 工具时，要求人工确认
            if ("deploy".equals(toolName)) {
                Plan plan = planNotebook.getCurrentPlan();
                System.out.println("⚠️ 计划 [" + plan.getName() + "] 准备部署，是否继续？(y/n): ");
                Scanner scanner = new Scanner(System.in);
                if (!"y".equals(scanner.nextLine().trim())) {
                    e.setToolResult(ToolResultBlock.builder()
                            .name(toolName)
                            .output(List.of(TextBlock.builder()
                                    .text("部署被管理员拒绝，计划暂停在当前位置")
                                    .build()))
                            .build());
                }
            }
        }
        return Mono.just(event);
    }
}
```

---

## 7. v2 Plan Mode：阶段化 + HITL 审核

### 7.1 从 PlanNotebook 到 Plan Mode 的演进

v1 的 PlanNotebook 虽然能让 Agent "自主规划"，但在企业级场景下存在明显短板：

| v1 PlanNotebook 的痛点 | v2 Plan Mode 的改进 |
|---------------------|-------------------|
| Agent 自己决定何时规划——可能跳过规划直接执行 | **强制阶段隔离**：Plan Phase 内非只读工具全部拒绝 |
| 计划质量无审核——Agent 自己写自己执行 | **HITL 审核退出**：plan_exit 触发人工确认 |
| 计划存储在 Agent 内存中——复杂任务可能丢失上下文 | **计划文件持久化**：写入 `workspace/plans/PLAN.md` |
| 子任务粒度由模型自行决定——可能过于笼统 | **与 todo_write 联动**：计划 → 细化为可追踪 todos |

### 7.2 Plan Mode 核心设计

Plan Mode 将 Agent 执行编码为**两个隔离的阶段**：

```mermaid
sequenceDiagram
    participant User as 用户
    participant Agent as HarnessAgent
    participant FS as Workspace
    participant H as Human (HITL)

    User->>Agent: "重构模块 X"
    Agent->>Agent: plan_enter（进入只读阶段）
    Agent->>Agent: 调用 read_file / grep_files（只读工具）
    Agent->>FS: plan_write → plans/PLAN.md
    Agent->>H: plan_exit → 触发 HITL 确认
    H-->>Agent: ConfirmResult(true)
    Note over Agent: 进入执行阶段：所有工具解锁
    Agent->>Agent: write_file / execute / 全功能
    Agent-->>User: 最终结果
```

**Plan Phase（规划阶段）**的限制：

- 只有**只读工具**和 4 个白名单工具可用：`plan_enter`、`plan_write`、`plan_exit`、`todo_write`
- 任何其他工具调用（如 `write_file`、`execute`）会被**直接拒绝**，Agent 看到 `[Tool denied — plan mode is active]` 提示
- 退出 Plan Mode 需要**HITL 人工确认**——模型不能单方面跳到执行阶段

这编码了"**设计 → 规划 → 人工审核 → 执行**"的工程流程。

### 7.3 启用 Plan Mode

```java
HarnessAgent agent = HarnessAgent.builder()
        .name("planner")
        .model(model)
        .workspace(workspace)
        .enablePlanMode()           // 安装 Plan Mode 工具三件套
        .planFileDirectory("plans") // 可选，计划文件目录
        .build();
```

| Builder 方法 | 默认值 | 说明 |
|-------------|--------|------|
| `enablePlanMode()` | `false` | 启用 Plan Mode |
| `planFileDirectory(String)` | `"plans"` | 计划文件根目录（workspace 相对路径） |
| `allowShellInPlanMode()` | `false` | 允许在 Plan 阶段使用 shell（只读调查） |

### 7.4 三个核心工具

| 工具 | 参数 | 功能 |
|------|------|------|
| `plan_enter` | 无 | 进入 Plan Mode（Agent 自主调用或程序触发） |
| `plan_write` | `content: String` | 将计划内容写入 `plans/PLAN.md` |
| `plan_exit` | `rationale: String`（可选） | 退出 Plan Mode → 触发 HITL 确认 → 进入执行阶段 |

> `plan_write` 是 Plan Mode **专用的写入入口**——避免开放通用 `write_file` 带来的安全风险。

### 7.5 与 Permission System 集成

Plan Mode 的 HITL 确认复用了 v2 的 Permission System（ASK 机制）：

```java
// 配置权限：plan_exit 需要人工确认
PermissionContextState permCtx = PermissionContextState.builder()
        .mode(PermissionMode.DEFAULT)
        .addAskRule("plan_exit",
                new PermissionRule("plan_exit", null, PermissionBehavior.ASK, "policy"))
        .build();

HarnessAgent agent = HarnessAgent.builder()
        .name("planner")
        .model(model)
        .permissionContext(permCtx)
        .enablePlanMode()
        .build();
```

### 7.6 程序化控制 Plan Mode

当需要从应用层（而非模型自主）控制 Plan 阶段时：

```java
RuntimeContext ctx = RuntimeContext.builder().sessionId("my-session").build();

agent.enterPlanMode(ctx);     // 等同于模型调用 plan_enter
agent.isPlanModeActive(ctx);  // 检查是否处于 Plan 阶段
agent.exitPlanMode(ctx);      // 等同于 plan_exit（程序化退出不触发 HITL）
```

### 7.7 Plan Mode 与 todo_write 的配合

Plan Mode 负责"写出一份好计划"，`todo_write` 负责"把计划变成可追踪的任务列表"。典型工作流：

```
Plan 阶段: 调研 → 写 PLAN.md → plan_exit → HITL 审批
执行阶段: 将 PLAN 拆为 5-8 个 todos → 逐个完成 → 每轮推理看到 todo 提醒
```

```java
// 配合 enableTaskList，每轮推理前自动注入 todo 提醒
HarnessAgent agent = HarnessAgent.builder()
        .name("planner")
        .model(model)
        .workspace(workspace)
        .enablePlanMode()
        .enableTaskList(true)  // ← 关键：启用 todo 提醒注入
        .build();
```

### 7.8 执行结果判定

Plan Mode 的进入是 Agent 自主决策的，所以一次运行可能终结于四种状态：

| 终结状态 | 含义 | 如何判断 |
|---------|------|---------|
| 从未进入 Plan Mode | 模型认为任务简单，直接执行 | `isPlanModeActive() == false` 且无 `plan_enter` 调用 |
| 进入 → `plan_exit` | 成功：完成规划、获得审批、进入执行 | `isPlanModeActive() == false` 且有 `plan_exit` 调用 |
| 仍在 Plan Mode + PLAN.md 存在 | 写了计划但未退出，等待审批 | `isPlanModeActive() == true` + 文件存在 |
| 仍在 Plan Mode + 无 PLAN.md | "只说不做"：模型叙述了计划但未真正写入 | `isPlanModeActive() == true` + 文件不存在 |

---

## 8. v1 vs v2 选型对比

| 维度 | v1 PlanNotebook | v2 Plan Mode |
|------|----------------|-------------|
| 设计理念 | Agent 自主管理结构化计划 | 强制阶段隔离 + HITL 审核 |
| 控制力度 | 软引导（注入提示，不强制） | 硬约束（非只读工具直接拒绝） |
| 人工审核 | 无内置（需手动配合 Hook） | 内置（plan_exit 触发 ASK） |
| 计划载体 | 内存中的 Plan/SubTask 对象 | 文件系统上的 `plans/PLAN.md` |
| 任务追踪 | SubTask 状态机 | todo_write 结构化列表 |
| 适用场景 | 需要 Agent 自主规划的多步骤任务 | 长复杂任务、需要人工审核计划质量 |
| 持久化 | 跨进程恢复需 FilePlanStorage | AgentState 自动持久化 |

---

## 9. 踩坑复盘

### 9.1 maxIters 不足导致计划执行到一半被截断

**问题**：PlanNotebook 让 Agent 需要更多推理轮次（每个子任务至少 1-2 轮），默认的 `maxIters(10)` 可能不够。

```java
// ❌ 错误：默认轮次不够执行 6 个子任务
ReActAgent agent = ReActAgent.builder()
        .planNotebook(planNotebook)
        .build();  // 默认 maxIters 太小

// ✅ 正确：根据子任务数预留足够轮次
ReActAgent agent = ReActAgent.builder()
        .planNotebook(planNotebook)
        .maxIters(20)  // 6 个子任务 × 2-3 轮/子任务 + 初始规划
        .build();
```

**经验公式**：`maxIters >= 子任务数 × 3 + 5`（规划 1 轮 + 每个子任务 2-3 轮 + 总结 1 轮）。

### 9.2 sysPrompt 未引导规划行为

**问题**：启用 PlanNotebook 后，Agent 不一定会主动创建计划——尤其是简单问题它倾向于直接回答。需要在 sysPrompt 中明确引导。

```java
// ❌ 缺少引导：Agent 可能忽略计划工具
.sysPrompt("你是一个开发助手。")

// ✅ 明确引导：复杂任务先规划
.sysPrompt("你是全栈工程师。面对包含多个模块的复杂需求时，先使用 create_plan 创建详细计划，然后按步骤执行。每完成一步用 finish_subtask 更新状态。")
```

### 9.3 maxSubtasks 设置不合理

**问题**：
- 设置太大（如 50）：Agent 可能创建过于细碎的计划，反而浪费轮次
- 设置太小（如 3）：Agent 无法充分分解复杂任务

**建议**：根据任务复杂度设 8-15，让 Agent 在粒度可控的范围内自主规划。

### 9.4 v2 Plan Mode：子 Agent 不继承只读限制

**问题**：在 Plan Mode 下通过 `agent_spawn` 派生的子 Agent **不会自动继承只读限制**，可能绕过 Plan Mode 执行写操作。

**解决方案**：
1. 在子 Agent 声明中限制 `tools` 为只读集合
2. 在子 Agent 的 builder 上也调用 `enablePlanMode()` 并显式进入

### 9.5 v2 Plan Mode：Shell 的双刃剑

**问题**：默认 Plan Phase 禁止 `execute`（shell），但有时需要通过 shell 调查代码库（`cat`、`grep`、`git log`）。

```java
// opt-in 允许 Plan 阶段使用 shell
HarnessAgent agent = HarnessAgent.builder()
        .enablePlanMode()
        .allowShellInPlanMode()  // shell 加入白名单
        .build();
```

开启后框架会：
- 在 Plan banner 中追加"仅允许只读命令"的指令
- `write_file` / `edit_file` 仍然被拒绝（主要变更路径被锁）
- 但模型理论上仍可通过 shell 执行 `rm` 等命令——**建议配合沙箱文件系统使用**

### 9.6 PlanNotebook 状态在 Agent 重建后丢失

**问题**：v1 的 PlanNotebook 是绑定在 Agent 实例上的。如果你为每个请求创建新 Agent，计划状态不会跨请求延续。

**解决方案**：
- 使用 `FilePlanStorage` 持久化
- 或将 PlanNotebook 作为单例，不同 Agent 实例共享（注意线程安全）
- v2 的 Plan Mode 通过 `AgentState` 自动持久化，天然解决此问题

---

## 10. 总结

| 要点 | v1 PlanNotebook | v2 Plan Mode |
|------|----------------|-------------|
| **核心作用** | 让 Agent 自主创建和追踪结构化计划 | 强制"先规划→人工审核→再执行"阶段流程 |
| **驱动机制** | PlanToHint 自动注入 + 内置工具 | 只读阶段限制 + HITL plan_exit |
| **启用方式** | `.enablePlan()` 或 `.planNotebook(...)` | HarnessAgent `.enablePlanMode()` |
| **计划存储** | 内存 Plan/SubTask 对象 | Workspace 文件系统 `plans/PLAN.md` |
| **配合工具** | create_plan / finish_subtask / finish_plan | plan_enter / plan_write / plan_exit / todo_write |
| **人工审核** | 需手动配合 Hook 实现 | 内置（Permission System ASK） |

从 v1 的"Agent 自主规划"到 v2 的"强制阶段隔离 + HITL 审核"，AgentScope 对任务规划的理解在进化：**好的规划不只是让 Agent 能写 TODO 列表，而是在架构层面确保"先想清楚、有人把关、再动手执行"的工程纪律**。
