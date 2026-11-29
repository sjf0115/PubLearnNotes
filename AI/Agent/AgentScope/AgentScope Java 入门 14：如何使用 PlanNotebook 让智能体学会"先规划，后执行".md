在之前的文章中，我们的 Agent 已经具备了推理、工具调用、知识检索和人工审核的能力。但当面对复杂任务时——比如"帮我制定一份北京三日游攻略"或"分析公司 Q3 财报并给出建议"——一个常见问题浮现了：

> **Agent 想到哪做到哪，缺乏全局规划，容易遗漏关键步骤。**

想象一个无规划的 Agent 帮你写代码：它可能先写前端界面，发现缺少 API，回头补后端，又发现数据库设计不合理，最终代码结构混乱。而人类开发者会先画架构图、分模块、定接口，再逐块实现。

**PlanNotebook** 正是为解决这一问题而生。它为 Agent 提供了"任务规划"能力：先分解复杂任务为结构化的子任务列表，再按顺序执行，每一步都记录状态和结果。本文将详细介绍这一核心组件的设计与使用。

---

## 1. 为什么需要任务规划？

### 1.1 无规划 vs 有规划

```
无规划 Agent（走一步看一步）：
  → 先写用户登录... 不对，得先有数据库
  → 回去建库... 发现表结构没设计好
  → 重新设计... 又缺商品分类字段
  ✗ 遗漏功能、顺序混乱、无法追踪进度

有规划 Agent（先拆解后执行）：
  📋 计划：电商网站开发
     ├─ [✅] 1. 数据库设计
     ├─ [✅] 2. 用户认证模块
     ├─ [▶️] 3. 商品管理系统   ← 正在做
     ├─ [⏸️] 4. 购物车功能
     └─ [⏸️] 5. 支付集成
  ✓ 有序执行、进度可视、可追溯、不遗漏
```

### 1.2 PlanNotebook 的定位

PlanNotebook 不是让人类预先写好任务列表交给 Agent 执行，而是 **让 Agent 自己在推理过程中动态创建、调整和追踪计划**。它是 Agent 的"任务管理器"，也是"进度看板"。

---

## 2. Plan 系统核心架构

### 2.1 核心组件

| 组件 | 职责 | 关键设计 |
|------|------|---------|
| **Plan** | 计划模型：名称、描述、子任务列表、状态 | Agent 通过工具方法操作 |
| **SubTask** | 子任务：独立的状态和结果 | 状态机：TODO→IN_PROGRESS→DONE/ABANDONED |
| **PlanNotebook** | 计划管理器：自动注册工具、自动注入提示 | 核心入口，绑定到 Agent |
| **PlanToHint** | 将计划状态转为 Markdown 提示文本 | 每轮推理前自动注入 |
| **PlanStorage** | 持久化历史计划 | 支持 Memory 实现 |

### 2.2 状态机

`SubTaskState` 和 `PlanState` 都是同一套四态枚举：
```
        create_plan
            │
            ▼
    ⏸️ TODO ──开始──▶ ▶️ IN_PROGRESS ──finish──▶ ✅ DONE
                          │
                          └────放弃────▶ ❌ ABANDONED
```

> 注意：源码里 `SubTaskState` 与 `PlanState` 的枚举值都是 `TODO / IN_PROGRESS / DONE / ABANDONED`，不存在所谓 `PENDING` 或 `SKIPPED`。

---

### 2.3 Plan 与 SubTask 模型

Plan 模型：

| 字段 | 类型 | 说明 |
|-----|------|------|
| `id` | UUID | 唯一标识 |
| `name` | String | 计划名称（简洁，建议不超过 10 词） |
| `description` | String | 详细描述（含约束和目标） |
| `expectedOutcome` | String | 预期结果（具体可衡量） |
| `subtasks` | List<SubTask> | 子任务列表 |
| `state` | PlanState | 计划状态 |
| `createdAt` | String | 创建时间 |
| `finishedAt` | String | 完成时间 |
| `outcome` | String | 实际结果 |

SubTask 模型：

| 字段 | 类型 | 说明 |
|-----|------|------|
| `name` | String | 子任务名称 |
| `description` | String | 详细描述 |
| `expectedOutcome` | String | 预期结果 |
| `state` | SubTaskState | 任务状态 |
| `outcome` | String | 实际结果 |
| `createdAt` | String | 创建时间 |
| `finishedAt` | String | 完成时间 |

---

## 3. 快速上手：启用计划功能

### 3.1 默认配置一行启用

一种推荐的方式是使用默认配置启用计划功能：
```java
ReActAgent agent = ReActAgent.builder()
        .name("Assistant")
        .model(model)
        .toolkit(toolkit)
        .enablePlan()  // 启用计划功能
        .build();
```
`enablePlan()` 内部会 `new PlanNotebook` 并自动把一组计划工具注册进 `Toolkit`。

### 3.2 自定义 PlanNotebook

需要限制子任务数、开启人工确认或自定义提示时，需要显式构建。

#### 3.2.1 限制子任务数量

为了防止计划过于庞杂，限制子任务数量，如下所示限制最多 10 个子任务：
```java
PlanNotebook planNotebook = PlanNotebook.builder()
        .maxSubtasks(10)
        .needUserConfirm(true)  // 计划变更时需人工确认
        .build();

ReActAgent agent = ReActAgent.builder()
        .name("Assistant")
        .model(model)
        .toolkit(toolkit)
        .memory(new InMemoryMemory())
        .planNotebook(planNotebook)  // 绑定 PlanNotebook
        .build();
```

#### 3.2.2 用户确认

控制智能体在创建计划后是否需要等待用户确认才能开始执行。可以通过 `needUserConfirm` 参数设置，默认值为 true（需要用户确认）。当启用时，智能体创建计划后会展示计划内容并询问用户是否同意执行（例如 “Should I proceed with this plan?”），只有在用户明确确认后（如回复 “yes”、“go ahead”）才会开始执行子任务。如果用户的消息本身已隐含执行意图（如 “execute the plan”），则跳过确认直接执行：
```java
// 需要用户确认（默认行为）
PlanNotebook planNotebook = PlanNotebook.builder()
        .needUserConfirm(true)
        .build();
```
当禁用时，智能体创建计划后会立即开始执行，无需等待用户确认：
```java
// 无需确认，创建计划后立即执行
PlanNotebook planNotebook = PlanNotebook.builder()
        .needUserConfirm(false)
        .build();
```
> 注意：当有子任务正在执行时（状态为 in_progress），无论 needUserConfirm 如何设置，都不会再注入确认规则提示。

#### 3.2.3 自定义提示生成

通过 planToHint 自定义计划转提示策略：
```java
PlanNotebook planNotebook = PlanNotebook.builder()
        .planToHint(new DefaultPlanToHint())  // 自定义计划转提示策略
        .build();
```

#### 3.2.4 自定义存储

```java
PlanNotebook planNotebook = PlanNotebook.builder()
        .storage(new InMemoryPlanStorage())  // 默认内存存储
        .build();
```

## 4. 实战：让 Agent 规划"计算—保存—验证"

下面用真实示例演示完整流程：任务是"计算一个矩形（长=10，宽=5）的面积，把结果写入 `result.txt`，再读回验证"。Agent 需要自己拆成计划、逐步调用 `calculate`、`write_file`、`read_file` 三个工具，我们再用一个可视化 Hook 打印每一步之后的计划状态。

> 这个示例的精髓在于 **三个环节的咬合**：业务工具、可视化 Hook、以及框架自动注入的计划工具。

### 4.1 业务工具

> 业务工具是"被规划的对象"

`PlanTools` 只暴露三个 **原子能力** ——算、写、读：
```java
// 业务工具：文件读写 + 计算
public static class PlanTools {
    private static final Map<String, String> fileStorage = new HashMap<>();

    @Tool(name = "write_file", description = "Write content to a file")
    public Mono<String> writeFile(
            @ToolParam(name = "filename", description = "File name") String filename,
            @ToolParam(name = "content", description = "Content") String content) {
        System.out.println("[Tool] write file " + filename);
        fileStorage.put(filename, content);
        return Mono.just("File saved: " + filename);
    }

    @Tool(name = "read_file", description = "Read content from a file")
    public Mono<String> readFile(
            @ToolParam(name = "filename", description = "File name") String filename) {
        System.out.println("[Tool] read file " + filename);
        if (!fileStorage.containsKey(filename)) {
            return Mono.just("Error: File not found");
        }
        return Mono.just(fileStorage.get(filename));
    }

    @Tool(name = "calculate", description = "Basic math: +, -, *, /")
    public Mono<String> calculate(
            @ToolParam(name = "expression", description = "Math expression") String expression) {
        System.out.println("[Tool] calculate " + expression);
        double result = evaluateExpression(expression);
        return Mono.just(expression + " = " + result);
    }

    private static double evaluateExpression(String expr) { /* 省略四则运算实现 */ return 0; }
}
```
注意它们都返回 `Mono<String>`（异步工具）。PlanNotebook 的作用，就是引导 Agent 把"算面积 → 存文件 → 读回验证"这三步 **编排成一个有状态的计划**，而不是散乱地乱调。

### 4.2 用计划组织任务

sysPrompt 教 Agent "用计划组织"：
```java
ReActAgent agent = ReActAgent.builder()
      .name("PlanAgent")
      .sysPrompt("""
              你是一个有条理的助手。对于多步骤任务：
              1. 使用 create_plan 工具制定计划
              2. 逐一执行子任务
              3. 每完成一个子任务后使用 finish_subtask 工具
              4. 全部完成后调用 finish_plan 工具
              """)
      .model(chatModel)
      .memory(new InMemoryMemory())
      .toolkit(toolkit)
      .maxIters(100)
      .hooks(List.of(planVisualizationHook))
      .planNotebook(planNotebook)
      .build();
```

这里点名的 `create_plan` / `finish_subtask` / `finish_plan` 并不是我们注册的——而是 **框架通过 `planNotebook(...)` 自动注入的工具**。系统提示词的作用是"提醒 Agent 存在这些工具、并告诉它使用节奏"。这也是为什么启用计划后，Agent 会先建计划再动手。

> `maxIters(100)` 也值得留意：多步骤计划会消耗大量"推理-行动"轮次，默认轮次可能不够，示例放宽到 100。

### 4.3 可视化计划

用 PostActingEvent Hook 观测计划（可视化）：
```java
// 创建 PlanNotebook
PlanNotebook planNotebook = PlanNotebook.builder().build();

// 创建执行计划可视化 Hook
Hook planVisualizationHook = new Hook() {
            @Override
            public <T extends HookEvent> Mono<T> onEvent(T event) {
                if (event instanceof PostActingEvent postActing) {
                    // 每次执行计划工具调用后打印计划状态
                    String toolName = postActing.getToolUse().getName();
                    String eventName = "After " + toolName;
                    Plan currentPlan = planNotebook.getCurrentPlan();
                    if (currentPlan == null) {
                        // 当前无执行计划
                        System.out.println("[" + eventName + "] No active plan");
                    } else {
                        // 当前有执行计划
                        System.out.println("\n" + "=".repeat(70));
                        System.out.println("PLAN STATE [" + eventName + "]");
                        System.out.println("=".repeat(70));
                        System.out.println("Plan: " + currentPlan.getName());
                        System.out.println("State: " + currentPlan.getState());
                        System.out.println("\nSubtasks:");

                        for (int i = 0; i < currentPlan.getSubtasks().size(); i++) {
                            SubTask subtask = currentPlan.getSubtasks().get(i);
                            String icon =
                                    switch (subtask.getState()) {
                                        case TODO -> "⏸️";
                                        case IN_PROGRESS -> "▶️";
                                        case DONE -> "✅";
                                        case ABANDONED -> "❌";
                                    };
                            System.out.printf(
                                    "  %s [%d] %s - %s%n", icon, i, subtask.getName(), subtask.getState());
                        }
                        System.out.println("=".repeat(70) + "\n");
                    }
                }
                return Mono.just(event);
            }
        };
```

- 选 `PostActingEvent` 是因为我们想在 **每次工具动作完成后** 看计划推进到哪了。
- `planNotebook.getCurrentPlan()` 是纯 Java API，让你能在 **框架之外** 读取 Agent 正在维护的计划——这正是"可观测"的关键：计划不是黑盒，任何 Hook / 前端轮询都能拿到 `Plan` 对象。
- `subtask.getState()` 返回 `SubTaskState` 枚举，用 `switch` 映射成图标。`[i]` 打印的是 **子任务索引** ——后文 `finish_subtask` 就是按索引操作的。

### 4.4 运行效果

Agent 执行时，可视化 Hook 会随计划推进反复打印状态，典型输出如下：
```
用户：计算一个矩形（长=10，宽=5）的面积，然后将结果保存到 'result.txt'，并通过读回该文件来验证。这是一个多步骤任务——请用计划来组织。

======================================================================
PLAN STATE [After create_plan]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ⏸️ [0] 计算矩形面积 - TODO
  ⏸️ [1] 写入 result.txt - TODO
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After get_subtask_count]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ⏸️ [0] 计算矩形面积 - TODO
  ⏸️ [1] 写入 result.txt - TODO
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After view_subtasks]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ⏸️ [0] 计算矩形面积 - TODO
  ⏸️ [1] 写入 result.txt - TODO
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After update_subtask_state]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ▶️ [0] 计算矩形面积 - IN_PROGRESS
  ⏸️ [1] 写入 result.txt - TODO
  ⏸️ [2] 读回并验证 - TODO
======================================================================

[Tool] calculate 10 * 5

======================================================================
PLAN STATE [After calculate]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ▶️ [0] 计算矩形面积 - IN_PROGRESS
  ⏸️ [1] 写入 result.txt - TODO
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After finish_subtask]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ▶️ [1] 写入 result.txt - IN_PROGRESS
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After get_subtask_count]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ▶️ [1] 写入 result.txt - IN_PROGRESS
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After view_subtasks]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ▶️ [1] 写入 result.txt - IN_PROGRESS
  ⏸️ [2] 读回并验证 - TODO
======================================================================

[Tool] write file result.txt (47 chars)

======================================================================
PLAN STATE [After write_file]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ▶️ [1] 写入 result.txt - IN_PROGRESS
  ⏸️ [2] 读回并验证 - TODO
======================================================================


======================================================================
PLAN STATE [After finish_subtask]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ✅ [1] 写入 result.txt - DONE
  ▶️ [2] 读回并验证 - IN_PROGRESS
======================================================================


======================================================================
PLAN STATE [After get_subtask_count]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ✅ [1] 写入 result.txt - DONE
  ▶️ [2] 读回并验证 - IN_PROGRESS
======================================================================


======================================================================
PLAN STATE [After view_subtasks]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ✅ [1] 写入 result.txt - DONE
  ▶️ [2] 读回并验证 - IN_PROGRESS
======================================================================

[Tool] read file result.txt

======================================================================
PLAN STATE [After read_file]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ✅ [1] 写入 result.txt - DONE
  ▶️ [2] 读回并验证 - IN_PROGRESS
======================================================================


======================================================================
PLAN STATE [After finish_subtask]
======================================================================
Plan: 矩形面积计算与文件验证
State: TODO

Subtasks:
  ✅ [0] 计算矩形面积 - DONE
  ✅ [1] 写入 result.txt - DONE
  ✅ [2] 读回并验证 - DONE
======================================================================

[After finish_plan] No active plan

助手: 任务已完成 ✅

**执行结果：**

| 步骤 | 操作 | 结果 |
|------|------|------|
| 1 | 计算面积 | 10 × 5 = **50** |
| 2 | 写入文件 | `result.txt` 创建成功 |
| 3 | 读回验证 | 内容一致，验证通过 ✅ |

**`result.txt` 最终内容：**

矩形（长=10，宽=5）的面积为 **50**，结果已保存到 `result.txt` 并通过读回文件完成验证。如还有其他需求（例如换尺寸重算、改成 JSON/CSV 格式、批量处理多个矩形等），随时告诉我。
```
可以清楚看到计划从"三项 TODO"逐步推进到"全部 DONE"，每个原子工具 `[Tool] ...` 的调用与子任务状态流转一一对应。

> 完整代码：[PlanNNoteBookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/plan/PlanNNoteBookExample.java)

---

## 5. 计划工具全解析

绑定 PlanNotebook 后，框架会自动向 Toolkit 注册以下工具：

| 工具名 | 对应方法 | 作用 | 典型参数 |
|--------|---------|------|---------|
| `create_plan` | `createPlan(...)` | 创建计划及子任务 | `name`、`description`、`expected_outcome`、`subtasks` |
| `update_plan_info` | `updatePlanInfo(...)` | 修改计划的名称/描述/预期 | 三个字符串字段 |
| `revise_current_plan` | `reviseCurrentPlan(...)` | 增 / 删 / 改子任务 | `subtask_idx`、`action`、`subtask` |
| `update_subtask_state` | `updateSubtaskState(...)` | 更新某子任务状态 | `subtask_idx`、`state` |
| `finish_subtask` | `finishSubtask(...)` | 标记子任务完成 | **`subtask_idx`(int)**、`subtask_outcome` |
| `view_subtasks` | `viewSubtasks(...)` | 查看指定子任务详情 | `subtask_idx_list` |
| `get_subtask_count` | `getSubtaskCount()` | 获取子任务数量 | — |
| `finish_plan` | `finishPlan(...)` | 结束整个计划 | `state`、`outcome` |
| `view_historical_plans` | `viewHistoricalPlans()` | 查看历史计划 | — |
| `recover_historical_plan` | `recoverHistoricalPlan(...)` | 恢复某个历史计划 | `plan_id` |

> **两个易错点**：① 子任务相关工具都以 **索引 `subtask_idx`（int）** 定位，而不是子任务名称；② 修订工具叫 `revise_current_plan`、状态更新叫 `update_subtask_state`，别写成 `revise_plan` / `update_subtask`。

---

## 6. 工作原理：PlanToHint 如何驱动 Agent

PlanNotebook 最核心的机制是 **PlanToHint**——它会在每次 Agent 推理前，将当前计划的状态自动转换为 Markdown 格式的提示文本，注入到 Agent 的上下文中。Agent 因此在每一轮都能看到"我现在在哪、还剩什么"。注入的提示大致长这样（由 `DefaultPlanToHint` 生成）：
```markdown
# 当前计划：计算矩形面积并验证
**State**: IN_PROGRESS

## Subtasks
- [✅] 0. 计算面积   (DONE)   outcome: 10*5 = 50
- [▶️] 1. 保存结果到 result.txt (IN_PROGRESS)
- [⏸️] 2. 读回文件验证 (TODO)

请按顺序执行未完成的子任务，完成后调用 finish_subtask。
```

Agent 读到这份"进度条"后，自然会：定位当前 `IN_PROGRESS` 的子任务 → 调用业务工具 → 调用 `finish_subtask(subtask_idx, outcome)` → 下一轮提示更新 → 直到全部 `DONE` 后 `finish_plan`。

---

## 7. 进阶能力

### 7.1 计划变更的人工确认（needUserConfirm）

如果希望 Agent 制定/修改计划后先经人工确认再执行，直接开启 `needUserConfirm(true)`：
```java
PlanNotebook planNotebook = PlanNotebook.builder()
        .needUserConfirm(true)   // 计划变更需人工确认
        .build();
```

### 7.2 计划变更监听（changeHooks）

想在计划每次变化时做自定义动作（上报、落库、刷新前端看板），用 `addChangeHook`：
```java
planNotebook.addChangeHook("audit", (notebook, plan) -> {
    System.out.println("计划已更新: " + plan.getName() + " -> " + plan.getState());
    // 例如：推送到前端 WebSocket、写入数据库
});
```

### 7.3 外部读取计划状态

除了 Hook，任何时候都能通过纯 Java API 读取当前计划，用于前端渲染进度条：
```java
Plan plan = planNotebook.getCurrentPlan();
if (plan != null) {
    long done = plan.getSubtasks().stream()
            .filter(s -> s.getState() == SubTaskState.DONE)
            .count();
    System.out.printf("进度: %d/%d%n", done, plan.getSubtasks().size());
    System.out.println(plan.toMarkdown(true));  // 直接渲染成 Markdown
}
```

### 7.4 历史计划与持久化

`PlanNotebook` 实现了 `StateModule`，配合 `view_historical_plans` / `recover_historical_plan` 工具，Agent 可查看并恢复历史计划。存储通过 `PlanStorage` 接口扩展：
```java
// 内存存储（进程结束即丢失）
PlanNotebook planNotebook = PlanNotebook.builder()
        .storage(new InMemoryPlanStorage())
        .build();
```

---

## 8. 总结

PlanNotebook 是 AgentScope Java 实现 **任务规划** 的核心组件，关键要点回顾：

| 要点 | 内容 |
|------|------|
| **核心作用** | 让 Agent"先规划、后执行"，把复杂任务拆成可追踪的子任务 |
| **启用方式** | `.enablePlan()`（默认）或 `.planNotebook(PlanNotebook.builder().build())` |
| **四大组件** | `Plan` / `SubTask` / `PlanNotebook` / `PlanToHint`（+ `PlanStorage`） |
| **状态机** | `TODO → IN_PROGRESS → DONE / ABANDONED`（SubTask 与 Plan 同一套枚举） |
| **自动机制** | 每轮推理前 `getCurrentHint()` 注入计划 Markdown，驱动 Agent 按序推进 |
| **计划工具** | `create_plan`、`update_plan_info`、`revise_current_plan`、`update_subtask_state`、`finish_subtask`(按索引)、`view_subtasks`、`get_subtask_count`、`finish_plan` 等 |
| **HITL 集成** | `PlanNotebook.builder().needUserConfirm(true)` |

PlanNotebook 的设计哲学是"**给 Agent 能力，而非给 Agent 指令**"——框架提供一组计划工具和状态注入机制，至于如何拆解、何时推进，全交给 Agent 自主决策。掌握它之后，你的 Agent 不再是"走一步看一步"的盲目执行者，而是**有目标、有节奏、可追溯**的智能协作者。


## 系列文章导航

| 篇目 | 主题 |
|------|------|
| 一 | [AgentScope Java 入门 1：用 Java 构建生产级 AI 智能体的全新范式](https://smartsi.blog.csdn.net/article/details/158778778) |
| 二 | [AgentScope Java 入门 2：Spring AI Alibaba 与 AgentScope 的定位与区别](https://smartsi.blog.csdn.net/article/details/160955593) |
| 三 | [AgentScope Java 入门 3：如何安装 AgentScope](https://smartsi.blog.csdn.net/article/details/160694030) |
| 四 | [AgentScope Java 入门 4：搭建第一个 ReAct 智能体](https://smartsi.blog.csdn.net/article/details/161203988) |
| 五 | [AgentScope Java 入门 5：如何使用 DashScopeChatModel 集成百练模型](https://smartsi.blog.csdn.net/article/details/161300535) |
| 六 | [AgentScope Java 入门 6：如何使用 OpenAIChatModel 集成兼容 OpenAI 协议模型](https://smartsi.blog.csdn.net/article/details/161324334) |
| 七 | [AgentScope Java 入门 7：如何使用 OllamaChatModel 集成 Ollama 自托管平台](https://smartsi.blog.csdn.net/article/details/161335847) |
| 八 | [AgentScope Java 入门 8：Tool 工具系统——让 Agent 真正"动手做事"](https://smartsi.blog.csdn.net/article/details/161359990) |
| 九 | [AgentScope Java 入门 9：MCP 协议集成——连接无限工具生态](https://smartsi.blog.csdn.net/article/details/170775428) |
| 十 | [AgentScope Java 入门 10：如何使用 Structured Output 让模型输出结构化数据](https://smartsi.blog.csdn.net/article/details/170821616) |
| 十一 | [AgentScope Java 入门 11：如何使用 Agent Skills 模块化技能包与渐进式能力扩展](https://smartsi.blog.csdn.net/article/details/171161231) |
| 十二 | [AgentScope Java 入门 12：如何使用 Hook 钩子机制透视与干预 Agent 的每一拍心跳](https://smartsi.blog.csdn.net/article/details/171552637) |
| 十三 | [AgentScope Java 入门 13：如何使用 Human-in-the-Loop 给 Agent 装上安全刹车](https://smartsi.blog.csdn.net/article/details/171556823) |
| 十四 | [AgentScope Java 入门 14：如何使用 PlanNotebook 让智能体学会“先规划，后执行“](https://smartsi.blog.csdn.net/article/details/171608873) |
