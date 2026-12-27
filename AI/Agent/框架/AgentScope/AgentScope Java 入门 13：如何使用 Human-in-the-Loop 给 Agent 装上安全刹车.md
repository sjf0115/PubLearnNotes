在之前的文章中，我们构建了一个能够自主调用工具的智能 Agent。但有一个关键问题始终存在：**当 Agent 准备执行敏感操作（如转账、删除数据、发送邮件）时，谁来把关？**

完全自主的 Agent 在演示环境中很酷，但在生产环境中却充满风险。Human-in-the-Loop（HITL，人在回路）机制正是为了解决这一矛盾而生——它让 Agent 在执行过程中插入人工审核环节，即在 **关键决策点暂停执行，等待人类确认后再继续**，既保留了自动化的效率，又确保了关键操作的可控性。

AgentScope Java 的 Human-in-the-Loop 并非一套独立的复杂框架，而是巧妙地复用了我们已经熟悉的 **Hook 机制**，在工具执行的特定时机插入人工审核点。本文将详细介绍如何在 AgentScope Java 中实现 Human-in-the-Loop。

---

## 1. 为什么需要 Human-in-the-Loop？

### 1.1 完全自主 Agent 的风险场景

| 场景 | Agent 行为 | 风险 |
|-----|-----------|------|
| 智能客服退款 | Agent 调用 `refund_order` 工具 | 可能误操作，将正确订单退款 |
| 数据库运维助手 | Agent 调用 `execute_sql` 执行 DELETE | 可能误删生产数据 |
| 合同审核助手 | Agent 调用 `send_email` 发送合同 | 可能将未审核版本发给客户 |
| 财务报告助手 | Agent 调用 `transfer_money` 转账 | 资金损失风险极高 |

### 1.2 核心价值

- **安全兜底**：高危操作必须经过人类确认
- **错误纠正**：Agent 理解偏差时，人类可以及时干预
- **合规要求**：金融、医疗等行业监管要求关键决策有人工审核
- **信任建立**：用户更愿意使用"可控"的 AI 系统

---

## 2. Human-in-the-Loop 实现

HITL 的本质：**HITL = Agent 暂停 + 控制权交还 + 人类决策 + Agent 恢复**。核心不是"加个弹窗"，而是让 ReAct 循环在关键节点 **中断并返回** 调用方，由人类决定是否继续、以什么方式继续。

### 2.1 Agent 暂停

> 框架级暂停机制

智能体的执行分为"推理"和"行动"两个阶段，你可以选择在不同时机暂停：
- 推理后暂停：模型决定要调用哪些工具后，在实际执行前暂停。此时你可以看到工具名称和参数，让用户决定是否允许执行。
- 行动后暂停：工具执行完毕后，在进入下一轮推理前暂停。此时你可以看到执行结果，让用户决定是否继续。

| 时机 | 事件类型 | 时机 | 适用场景 | 干预能力 |
|-----|---------|---------|---------|---------|
| **推理后** | `PostReasoningEvent` | 模型决定要调用哪些工具后，在实际执行前暂停 | 适用于 **"该不该做"** 的决策：审批敏感操作、权限校验等 | 可以阻止执行、修改参数、让 Agent 重新思考或返回拒绝信息 |
| **行动后** | `PostActingEvent` | 工具执行完毕后，在进入下一轮推理前暂停 | 适用于 **"做得对不对"** 的校验：审核结果质量、数据校验 | 可以修正结果、要求重试 |

无论是推理后暂停还是行动后暂停，均是调用 `stopAgent()` 方法。当你在 Hook 中对事件调用 `stopAgent()` 时，`ReActAgent` 的内部流程如下：
- **标记停止信号**——当前事件处理链完成后，ReAct 循环检测到 `stopped = true`
- **退出推理-行动循环**——不再发起下一轮 LLM 推理，不再执行剩余工具
- **保留完整上下文**——Agent 的 Memory（对话历史）、PendingToolCalls（待执行工具列表）全部保留在内存中
- **构造返回 Msg**——将本轮推理/行动的结果封装为 Msg，附带 `GenerateReason` 标识暂停原因
- **将控制权交还调用方**——`agent.call()` 的 `Mono<Msg>` 正常完成（非异常），调用方拿到返回值

> 关键点：**`stopAgent()` 不中断事件链**。即使 Hook A 调了 `stopAgent()`，后续优先级的 Hook B 仍会收到同一个事件。暂停效果体现在 ReAct 循环层面——本轮所有 Hook 处理完后，循环才退出。

### 2.2 Agent 恢复

> 处理暂停和恢复

Agent 暂停后，调用方通过 `agent.call(...)` 恢复：

| 调用方式 | 行为 | 适用场景 |
|---------|------|---------|
| `agent.call()` | 无附加消息，直接继续执行被暂停的工具 | 人类"批准" |
| `agent.call(userMsg)` | 注入一条 User 消息作为下一轮推理输入 | 人类"拒绝"或"修改指令" |

> 空参 = 批准继续；带参 = 补充信息后由 Agent 重新推理决定下一步。

> 判断暂停原因：response.getGenerateReason() 返回 REASONING_STOP_REQUESTED 或 ACTING_STOP_REQUESTED

## 3. 实战

下面用一个完整可运行的示例演示 HITL 全流程：Agent 要调用 `delete_file` 删除文件，Hook 在推理后发现这是敏感工具，于是暂停 Agent；外部人工决策后，分别观察"批准"与"拒绝"两个分支。整个示例可以拆成四块来理解，它们恰好对应 HITL 的"定义敏感面 → 拦截暂停 → 人工决策 → 恢复"四个环节。

### 3.1 敏感工具 FileTools

删除文件是一个 **有真实副作用** 的操作——一旦执行便不可逆。`System.out.println("[TOOL] ...")` 是一个探针：如果最终输出里出现了这行，说明工具 **真的被执行了**；没出现则说明被 HITL 拦下、根本没跑。这正是我们验证暂停是否生效的关键。
```java
// 敏感工具：删除文件（真实执行有副作用，故需执行前人工确认）
public static class FileTools {
    @Tool(name = "delete_file", description = "Delete a file from the system")
    public String deleteFile(
            @ToolParam(name = "filename", description = "Name of the file to delete") String filename) {
        System.out.println("[TOOL] 正在删除文件: " + filename);
        return "文件 '" + filename + "' 已成功删除。";
    }
}
```

### 3.2 拦截 Hook ToolConfirmationHook

人工确认 Hook：推理后若命中敏感工具，则暂停 Agent，等待外部人工复核：
```java
public static class ToolConfirmationHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PostReasoningEvent e) {
            Msg reasoning = e.getReasoningMessage();
            if (reasoning != null) {
                boolean hasSensitive = reasoning.getContentBlocks(ToolUseBlock.class).stream()
                        .anyMatch(t -> SENSITIVE_TOOLS.contains(t.getName()));
                if (hasSensitive) {
                    e.stopAgent(); // 暂停：工具不会执行，call() 返回 REASONING_STOP_REQUESTED
                }
            }
        }
        return Mono.just(event);
    }
}
```
- 用 `instanceof PostReasoningEvent` 精确锁定"推理后、行动前"这个时机，此时模型已决定要调哪些工具，但工具还没执行。
- `getReasoningMessage()` 拿到本轮 Msg，通过 `getContentBlocks(ToolUseBlock.class)` 提取出模型计划调用的所有工具，逐一比对是否在 `SENSITIVE_TOOLS` 名单中。这里对 `reasoning != null` 做了防御性判空——因为并非每轮推理都会产生工具调用。
- 命中敏感工具即调用 `e.stopAgent()`，决定暂停 Agent。

### 3.3 Agent 构建时挂载 Hook

`stopAgent()` 的暂停与后续 `agent.call()` 的恢复，都依赖 Agent 持有 Memory。示例用 `InMemoryMemory` 在进程内保存上下文：
```java
ReActAgent agent = ReActAgent.builder()
      .name("SafeAgent")
      .sysPrompt("你是一个助手。当用户要求删除文件时，使用 delete_file 工具，并根据工具结果用一句话回复。")
      .model(model)
      .toolkit(toolkit)
      .memory(new InMemoryMemory())
      .hook(new ToolConfirmationHook())
      .build();
```

### 3.4 决策与恢复（HITL 的大脑在调用方）

若被暂停（REASONING_STOP_REQUESTED），展示待执行工具，模拟人工决策后恢复：
```
if (response != null && response.getGenerateReason() == GenerateReason.REASONING_STOP_REQUESTED) {
    List<ToolUseBlock> pending = response.getContentBlocks(ToolUseBlock.class);
    System.out.println("====== ⚠️ Agent 已暂停，等待人工确认 ======");
    for (ToolUseBlock t : pending) {
        System.out.println("待执行工具: " + t.getName() + "，参数: " + t.getInput());
    }

    if (HUMAN_APPROVES) {
        // 用户批准，继续执行
        System.out.println("人工决策：批准 → 继续执行");
        response = agent.call().block(); // 无参恢复：真正执行挂起的工具
    } else {
        // 用户拒绝，返回取消信息
        System.out.println("人工决策：拒绝 → 取消操作");
        Msg cancelResult = Msg.builder()
                .role(MsgRole.TOOL)
                .content(pending.stream()
                        .map(t -> ToolResultBlock.of(t.getId(), t.getName(),
                                TextBlock.builder().text("操作已取消").build()))
                        .toArray(ToolResultBlock[]::new))
                .build();
        response = agent.call(cancelResult).block();
    }
}
```
- 一定要判断 `getGenerateReason()`，只有等于 `REASONING_STOP_REQUESTED` 才说明 "是 HITL 暂停"，否则可能只是正常回答完毕。
- 从暂停的 Msg 里取出 `ToolUseBlock`，展示工具名与参数，这就是给人看的"审批单"。
- 批准分支：`agent.call()` 无参调用，框架接着执行刚才挂起的 `delete_file`，`[TOOL] 正在删除文件: report.pdf` 会被打印出来。
- 拒绝分支：用 `MsgRole.TOOL` + `ToolResultBlock.of(...)` 为每个待执行工具注入一条"操作已取消"的结果。这样 Agent 收到的是"工具返回了取消"这一明确信号，会据此重新推理并给出婉拒回复，而不是再次尝试执行。

> 完整代码： [HumanInTheLoopExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hitl/HumanInTheLoopExample.java)

### 3.5 效果

**拒绝分支：`HUMAN_APPROVES = false`（拒绝）**
```
====== ⚠️ Agent 已暂停，等待人工确认 ======
待执行工具: delete_file，参数: {filename=report.pdf}
人工决策：拒绝 → 取消操作

助手: 删除 report.pdf 的操作已被取消，文件未被删除。
```
> 注意：全程**没有**出现 `[TOOL] 正在删除文件: report.pdf`，证明 `delete_file` 从未被执行——这就是 HITL 的价值。

**批准分支：`HUMAN_APPROVES = true`（批准）**
```
====== ⚠️ Agent 已暂停，等待人工确认 ======
待执行工具: delete_file，参数: {filename=report.pdf}
人工决策：批准 → 继续执行
[TOOL] 正在删除文件: report.pdf

助手: 已成功为你删除文件 report.pdf。
```
这次 `[TOOL]` 探针打印了出来，说明恢复后工具被真正执行。


---

## 4. 与 PlanNotebook 的协同

当 Agent 同时启用了 PlanNotebook 和 HITL Hook：
```java
ReActAgent agent = ReActAgent.builder()
        .model(model)
        .toolkit(toolkit)
        .planNotebook(planNotebook)
        .hook(hitlHook)  // 两者共存
        .build();
```

- Plan 执行子任务中的工具调用 → 同样触发 `PostReasoningEvent` → `stopAgent()` 正常生效
- 人工拒绝后 Agent 重新推理 → Plan 的子任务标记失败，PlanNotebook 的 `onFinishPlan` 回调处理失败逻辑
- **注意**：`stopAgent()` 不会取消整个 Plan，只暂停当前子任务的执行

---

## 5. 总结

Human-in-the-Loop 是 AgentScope Java 实现 **安全可控** 的核心机制，关键要点回顾：

| 要点 | 内容 |
|------|------|
| **核心动作** | Hook 中调用 `event.stopAgent()`，让 ReAct 循环中断并返回调用方 |
| **两个暂停点** | `PostReasoningEvent`（该不该做）、`PostActingEvent`（做得对不对） |
| **判断暂停** | `response.getGenerateReason()` 返回 `REASONING_STOP_REQUESTED` / `ACTING_STOP_REQUESTED` |
| **批准恢复** | `agent.call()` 无参调用，继续执行挂起的工具 |
| **拒绝恢复** | `agent.call(cancelMsg)`，注入 `MsgRole.TOOL` + `ToolResultBlock("操作已取消")` |
| **跨请求恢复** | `agent.export()` / `agent.load()` 持久化 Memory + PendingToolCalls |
| **与 setToolResult 的区别** | `stopAgent` 暂停并交还控制权（真 HITL）；`setToolResult` 不暂停、就地替换结果（工具拦截） |
| **设卡原则** | 只对不可逆、有外部副作用、强合规的操作设卡，查询类/幂等类放行 |

`stopAgent()` 就像给 Agent 装上了一把"安全刹车"——它没有剥夺 Agent 自动驾驶的能力，只是确保在真正危险的那一刻，方向盘能随时交回人类手中。

---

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
