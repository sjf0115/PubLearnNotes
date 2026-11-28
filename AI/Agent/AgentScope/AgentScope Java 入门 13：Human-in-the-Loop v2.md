

## 1. 为什么需要 Human-in-the-Loop？

### 1.1 完全自主 Agent 的风险场景

| 场景 | Agent 行为 | 潜在损失 |
|-----|-----------|---------|
| 智能客服退款 | 调用 `refund_order` | 误退正确订单，资金损失 |
| 数据库运维助手 | 调用 `execute_sql` 执行 DELETE | 误删生产数据，不可逆 |
| 合同审核助手 | 调用 `send_email` 发送合同 | 未审核版本泄露给客户 |
| 财务报告助手 | 调用 `transfer_money` 转账 | 大额资金错误转移 |
| DevOps 助手 | 调用 `deploy_service` 部署 | 将 Bug 版本推上线 |

### 1.2 HITL 的核心价值

- **安全兜底**：高危操作必须经过人类确认，杜绝 Agent "一意孤行"
- **错误纠正**：Agent 理解偏差时，人类可以及时干预、修正方向
- **合规要求**：金融、医疗等行业监管明确要求关键决策有人工审核环节
- **信任建立**：用户更愿意使用"可控"的 AI 系统，而非完全黑盒的自动化

---

## 2. AgentScope HITL 架构全景

AgentScope Java 提供了从轻量到重量级的多种 HITL 实现路径。下图展示了整体架构：

```mermaid
graph TB
    A[用户请求] --> B[Agent ReAct 循环]
    B --> C{推理阶段}
    C -->|模型决定调用工具| D[HITL 拦截点]
    D --> E[模式一: stopAgent 暂停恢复]
    D --> F[模式二: setToolResult 注入跳过]
    D --> G[模式三: ToolSuspendException 工具级挂起]
    D --> H[模式四: Permission System 权限引擎 v2]
    E --> I{人类决策}
    F --> I
    G --> I
    H --> I
    I -->|批准| J[工具正常执行]
    I -->|拒绝| K[注入拒绝结果]
    I -->|修正| L[注入修正结果]
    J --> M[Agent 继续推理]
    K --> M
    L --> M
```

### 四种模式的定位对比

| 模式 | 版本 | 拦截层级 | 核心机制 | 适用场景 |
|------|------|---------|---------|---------|
| **stopAgent 暂停恢复** | v1 | 框架层 | `PostReasoningEvent.stopAgent()` | 前端 UI 审批流、需要完整暂停/恢复语义 |
| **setToolResult 注入跳过** | v1 | Hook 层 | `PreActingEvent.setToolResult(...)` | 控制台交互、同步审批、Mock 测试 |
| **ToolSuspendException** | v1 | 工具层 | 工具内部抛出异常挂起 | 工具自身具备风控逻辑（如金额阈值） |
| **Permission System** | v2 | 引擎层 | ALLOW/DENY/ASK 三态权限引擎 | 企业级多租户、复杂权限策略、无人值守模式 |

---

## 3. 模式一：stopAgent 暂停恢复——框架级的"安全刹车"

### 3.1 核心原理

`stopAgent()` 是 AgentScope 提供的**框架级暂停机制**。当你在 Hook 中调用 `PostReasoningEvent.stopAgent()` 或 `PostActingEvent.stopAgent()` 时，框架会：

1. **立即终止当前 ReAct 循环**——不再执行后续的工具调用
2. **保留完整上下文**——Agent 的 Memory、待执行的工具调用信息都被完整保留
3. **返回包含待处理工具的 Msg**——通过 `GenerateReason` 标识暂停原因
4. **等待外部恢复**——调用 `agent.call()` 继续执行，或 `agent.call(toolResultMsg)` 注入自定义结果

```mermaid
sequenceDiagram
    participant User as 调用方
    participant Agent as ReActAgent
    participant Hook as HITL Hook
    participant LLM as 模型
    participant Tool as 工具

    User->>Agent: agent.call(userMsg)
    Agent->>LLM: 推理
    LLM-->>Agent: 决定调用 delete_file
    Agent->>Hook: PostReasoningEvent
    Hook->>Hook: 检测到敏感工具
    Hook->>Agent: e.stopAgent()
    Agent-->>User: 返回 Msg (REASONING_STOP_REQUESTED)
    Note over User: 展示待执行工具，等待人类决策
    User->>Agent: agent.call() [批准]
    Agent->>Tool: 执行 delete_file
    Tool-->>Agent: 执行结果
    Agent->>LLM: 继续推理
    LLM-->>Agent: 最终回答
    Agent-->>User: 返回最终 Msg
```

### 3.2 两个暂停时机

| 时机 | 事件类型 | 暂停方法 | GenerateReason | 适用场景 |
|------|---------|---------|----------------|---------|
| 推理后 | `PostReasoningEvent` | `e.stopAgent()` | `REASONING_STOP_REQUESTED` | **"该不该做"**：审批敏感操作 |
| 行动后 | `PostActingEvent` | `e.stopAgent()` | `ACTING_STOP_REQUESTED` | **"做得对不对"**：审核执行结果 |

### 3.3 完整实现

#### Step 1：创建暂停 Hook

```java
/**
 * 敏感工具审批 Hook：推理完成后检测敏感工具，触发暂停
 */
public class SensitiveToolStopHook implements Hook {

    private static final Set<String> SENSITIVE_TOOLS = Set.of(
            "delete_file", "send_email", "transfer_money", "execute_sql"
    );

    @Override
    public int priority() {
        return 10;  // 高优先级，确保在监控 Hook 之前执行
    }

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PostReasoningEvent e) {
            Msg reasoningMsg = e.getReasoningMessage();
            List<ToolUseBlock> toolCalls = reasoningMsg.getContentBlocks(ToolUseBlock.class);

            // 检查本轮推理是否涉及敏感工具
            boolean hasSensitive = toolCalls.stream()
                    .anyMatch(t -> SENSITIVE_TOOLS.contains(t.getName()));

            if (hasSensitive) {
                // 调用 stopAgent() → 框架立即终止 ReAct 循环
                // Agent 的 Memory 和待执行工具信息被完整保留
                e.stopAgent();
            }
        }
        return Mono.just(event);
    }
}
```

**逐段拆解**：

1. `PostReasoningEvent` 在模型推理完成后、工具实际执行前触发——此时你能看到模型"打算做什么"，但还没有真正动手
2. `reasoningMsg.getContentBlocks(ToolUseBlock.class)` 提取模型决定调用的所有工具（一轮推理可能决定调用多个工具）
3. `e.stopAgent()` 是整个机制的关键——它设置一个内部标志位，框架在下一个检查点发现该标志后终止循环，将当前状态封装为 Msg 返回给调用方

#### Step 2：构建 Agent 并注册 Hook

```java
ReActAgent agent = ReActAgent.builder()
        .name("SecureAssistant")
        .sysPrompt("你是一个安全的助手，帮助用户管理文件和邮件。")
        .model(DashScopeChatModel.builder()
                .apiKey(System.getenv("DASHSCOPE_API_KEY"))
                .modelName("qwen3-max")
                .build())
        .toolkit(toolkit)
        .hooks(List.of(new SensitiveToolStopHook()))
        .build();
```

#### Step 3：处理暂停和恢复

这是**调用方**的核心逻辑——检测 Agent 是否暂停，展示待审批信息，根据人类决策恢复执行：

```java
Msg userMsg = Msg.builder()
        .role(MsgRole.USER)
        .textContent("帮我删除 /tmp/old_reports 目录下的所有文件")
        .build();

// 第一次调用
Msg response = agent.call(userMsg).block();

// 循环处理：Agent 可能多次暂停（一轮推理可能包含多个工具调用）
while (response != null && isStopRequested(response)) {
    // 提取待执行的工具信息
    List<ToolUseBlock> pendingTools = response.getContentBlocks(ToolUseBlock.class);

    System.out.println("\n" + "═".repeat(60));
    System.out.println("⚠️  以下操作需要您的确认：");
    System.out.println("═".repeat(60));
    for (ToolUseBlock tool : pendingTools) {
        System.out.printf("  工具: %s%n  参数: %s%n%n", tool.getName(), tool.getInput());
    }
    System.out.print("是否批准执行？(y/n): ");

    Scanner scanner = new Scanner(System.in);
    String decision = scanner.nextLine().trim().toLowerCase();

    if ("y".equals(decision)) {
        // 批准 → 调用无参 agent.call() 继续执行待处理的工具
        response = agent.call().block();
    } else {
        // 拒绝 → 构造"操作取消"的工具结果消息，注入给 Agent
        Msg cancelResult = Msg.builder()
                .role(MsgRole.TOOL)
                .content(pendingTools.stream()
                        .map(t -> ToolResultBlock.of(t.getId(), t.getName(),
                                TextBlock.builder().text("操作已被用户取消").build()))
                        .toArray(ToolResultBlock[]::new))
                .build();
        // Agent 收到取消结果后会重新推理，告知用户操作未执行
        response = agent.call(cancelResult).block();
    }
}

// 最终回答
System.out.println("\n助手: " + response.getTextContent());
```

**判断暂停的辅助方法**：

```java
private static boolean isStopRequested(Msg response) {
    GenerateReason reason = response.getGenerateReason();
    return reason == GenerateReason.REASONING_STOP_REQUESTED
            || reason == GenerateReason.ACTING_STOP_REQUESTED;
}
```

### 3.4 恢复方式的语义区别

| 恢复方式 | 语义 | 效果 |
|---------|------|------|
| `agent.call()` | "我批准了，继续执行" | 框架恢复执行之前暂停的工具调用 |
| `agent.call(toolResultMsg)` | "我拒绝/修正了，这是新结果" | 工具**不会被执行**，你注入的结果直接进入 Memory |

### 3.5 运行效果

```
用户: 帮我删除 /tmp/old_reports 目录下的所有文件

[Agent 推理] 需要调用 delete_file 工具...
[Hook 触发] 检测到敏感工具 delete_file → stopAgent()

════════════════════════════════════════════════════════════
⚠️  以下操作需要您的确认：
════════════════════════════════════════════════════════════
  工具: delete_file
  参数: {path=/tmp/old_reports, recursive=true}

是否批准执行？(y/n): n

[Agent 收到取消结果]
助手: 好的，我已取消删除操作。/tmp/old_reports 目录下的文件未被修改。
      如果您需要选择性删除某些文件，请告诉我具体的文件名。
```

---

## 4. 模式二：setToolResult 注入跳过——Hook 级的"静默拦截"

### 4.1 核心原理

与 `stopAgent()` 不同，`PreActingEvent.setToolResult(...)` 是一种**不暂停 Agent 执行流**的拦截方式。它的机制是：

1. `PreActingEvent` 在每个工具**即将执行前**触发（注意：是每个工具，不是每轮推理）
2. 如果你调用了 `e.setToolResult(result)`，框架检测到 toolResult 已被设置，**直接跳过工具的实际执行**
3. 你注入的 result 会被当作工具的正常返回值，进入 Agent 的 Memory
4. Agent 完全不知道工具被"截胡"了——它以为工具正常执行并返回了结果

这种方式的优势是：**Agent 的 ReAct 循环不会中断**，整个流程对调用方是透明的，无需处理暂停/恢复逻辑。

### 4.2 与 stopAgent 的本质区别

| 维度 | stopAgent 暂停恢复 | setToolResult 注入跳过 |
|------|-------------------|---------------------|
| 事件类型 | `PostReasoningEvent` | `PreActingEvent` |
| Agent 执行流 | **中断**，返回给调用方 | **不中断**，在 Hook 内部完成 |
| 调用方复杂度 | 需要 while 循环处理暂停/恢复 | 无需额外逻辑，Hook 内部闭环 |
| 人类交互方式 | 适合异步（前端 UI、消息队列） | 适合同步（控制台、阻塞式 I/O） |
| Agent 感知 | Agent 知道自己被暂停了 | Agent 不知道，以为工具正常执行 |
| 适用粒度 | 一轮推理的所有工具（批量审批） | 单个工具（逐个拦截） |

### 4.3 完整实现

```java
/**
 * 工具级审批 Hook：在单个工具执行前拦截，同步询问用户
 *
 * 核心机制：PreActingEvent.setToolResult()
 * → 框架检测到 toolResult 已设置 → 跳过工具实际执行 → 注入结果进入 Memory
 */
public class ToolInterceptApprovalHook implements Hook {

    // 风险分级：不同等级不同处理策略
    private static final Map<String, RiskLevel> TOOL_RISK_MAP = Map.of(
            "transfer_money", RiskLevel.HIGH,
            "delete_user", RiskLevel.HIGH,
            "execute_sql", RiskLevel.HIGH,
            "send_email", RiskLevel.MEDIUM,
            "create_ticket", RiskLevel.LOW
    );

    private enum RiskLevel { HIGH, MEDIUM, LOW }

    @Override
    public int priority() {
        return 10;  // 安全审批类 Hook 应最先执行
    }

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreActingEvent e) {
            ToolUseBlock toolUse = e.getToolUse();
            String toolName = toolUse.getName();
            RiskLevel risk = TOOL_RISK_MAP.getOrDefault(toolName, RiskLevel.LOW);

            switch (risk) {
                case HIGH -> handleHighRisk(e, toolUse);
                case MEDIUM -> handleMediumRisk(e, toolUse);
                case LOW -> {} // 低风险直接放行
            }
        }
        return Mono.just(event);
    }

    private void handleHighRisk(PreActingEvent e, ToolUseBlock toolUse) {
        // 高风险：必须人工确认，拒绝时注入拒绝结果
        System.out.println("\n" + "🚨".repeat(20));
        System.out.println("【高风险操作审批】");
        System.out.println("工具: " + toolUse.getName());
        System.out.println("参数: " + toolUse.getInput());
        System.out.print("是否批准？(y/n): ");

        Scanner scanner = new Scanner(System.in);
        String decision = scanner.nextLine().trim().toLowerCase();

        if (!"y".equals(decision)) {
            // 关键操作：设置 toolResult → 工具不会被执行
            e.setToolResult(ToolResultBlock.builder()
                    .name(toolUse.getName())
                    .output(List.of(TextBlock.builder()
                            .text("⛔ 操作被安全管理员拒绝。原因：高风险操作未获得批准。" +
                                  "请告知用户该操作无法执行，并建议联系管理员。")
                            .build()))
                    .build());
        }
        // y → 不做任何操作，事件正常传递，工具将被执行
    }

    private void handleMediumRisk(PreActingEvent e, ToolUseBlock toolUse) {
        // 中风险：记录审计日志，自动放行但打印警告
        System.out.println("⚠️ [审计] 中风险工具调用: " + toolUse.getName()
                + " | 参数: " + toolUse.getInput());
        // 不调用 setToolResult → 工具正常执行
    }
}
```

**注册并使用**：

```java
ReActAgent agent = ReActAgent.builder()
        .name("FinancialAssistant")
        .sysPrompt("你是一个金融助手，可以帮用户转账、查询余额。")
        .model(model)
        .toolkit(toolkit)
        .hooks(List.of(new ToolInterceptApprovalHook()))
        .build();

// 调用方无需处理暂停逻辑——Hook 内部闭环完成审批
Msg response = agent.call(userMsg).block();
System.out.println(response.getTextContent());
```

### 4.4 运行效果

```
用户: 给张三转账 50000 元

[Agent 推理] 需要调用 transfer_money(recipient=张三, amount=50000)
[PreActingEvent 触发]

🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨🚨
【高风险操作审批】
工具: transfer_money
参数: {recipient=张三, amount=50000, currency=CNY}
是否批准？(y/n): n

[工具被跳过，注入拒绝结果到 Memory]
[Agent 继续推理]

助手: 很抱歉，转账操作未通过安全审批，无法执行。
      如需进行大额转账，请联系您的客户经理线下办理。
```

### 4.5 进阶：工具执行后审核（PostActingEvent）

有些场景不适合在执行前审批，而需要在**看到结果后**审核。典型场景：Agent 查询了客户信息，但返回数据可能包含隐私字段，需要脱敏后才能传给 Agent 继续推理。

```java
/**
 * 结果审核 Hook：工具执行后对结果进行审核和修正
 *
 * 关键区别：
 * - PreActingEvent.setToolResult() → 跳过执行，注入伪造结果
 * - PostActingEvent.setToolResult() → 工具已执行，修正真实结果
 */
public class ResultReviewHook implements Hook {

    // 需要审核结果的查询类工具
    private static final Set<String> REVIEW_TOOLS = Set.of(
            "query_customer_info", "query_transaction_history", "read_file"
    );

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PostActingEvent e) {
            String toolName = e.getToolUse().getName();

            if (REVIEW_TOOLS.contains(toolName)) {
                ToolResultBlock originalResult = e.getToolResult();

                System.out.println("\n" + "═".repeat(50));
                System.out.println("🔍 工具执行结果审核");
                System.out.println("═".repeat(50));
                System.out.println("工具: " + toolName);
                System.out.println("原始结果: " + extractText(originalResult));
                System.out.println("─".repeat(50));
                System.out.print("决策 (y=接受 / n=拒绝 / m=脱敏): ");

                Scanner scanner = new Scanner(System.in);
                String decision = scanner.nextLine().trim().toLowerCase();

                switch (decision) {
                    case "n" -> {
                        // 拒绝结果：Agent 会认为查询失败
                        e.setToolResult(ToolResultBlock.builder()
                                .name(toolName)
                                .output(List.of(TextBlock.builder()
                                        .text("查询结果被审核员拒绝，数据不可用。请尝试其他途径获取信息。")
                                        .build()))
                                .build());
                    }
                    case "m" -> {
                        // 脱敏处理：替换真实结果
                        String sanitized = sanitize(extractText(originalResult));
                        e.setToolResult(ToolResultBlock.builder()
                                .name(toolName)
                                .output(List.of(TextBlock.builder()
                                        .text(sanitized)
                                        .build()))
                                .build());
                    }
                    // "y" → 不做修改，原始结果正常进入 Memory
                }
            }
        }
        return Mono.just(event);
    }

    /** 自动脱敏：隐藏手机号、身份证号等 */
    private String sanitize(String text) {
        return text.replaceAll("(\\d{3})\\d{4}(\\d{4})", "$1****$2")  // 手机号
                   .replaceAll("(\\d{6})\\d{8}(\\d{4})", "$1********$2"); // 身份证
    }

    private String extractText(ToolResultBlock result) {
        return result.getOutput().stream()
                .filter(b -> b instanceof TextBlock)
                .map(b -> ((TextBlock) b).getText())
                .collect(Collectors.joining("\n"));
    }
}
```

---

## 5. 模式三：ToolSuspendException——工具级的"自我挂起"

### 5.1 核心原理

前两种模式的拦截逻辑都在 Hook 中——由**外部观察者**决定是否暂停。但有些场景下，**工具自身**才是最了解风险的角色。例如：一个审批工具知道"金额超过 10000 需要人工确认"，这个逻辑应该内聚在工具内部。

`ToolSuspendException` 正是为此设计的：

1. 工具在执行过程中抛出 `ToolSuspendException(reason)`
2. 框架捕获该异常，**不视为错误**，而是识别为"工具主动挂起"
3. Agent 执行暂停，返回包含挂起信息的 Msg（`GenerateReason.TOOL_SUSPENDED`）
4. 调用方从 `ToolResultBlock.isSuspended()` 中提取挂起原因
5. 外部完成人工确认后，通过 `agent.call(toolResultMsg)` 注入结果恢复执行

### 5.2 与前两种模式的区别

| 维度 | stopAgent (Hook) | setToolResult (Hook) | ToolSuspendException (工具) |
|------|-----------------|---------------------|---------------------------|
| 决策者 | Hook（外部观察者） | Hook（外部观察者） | 工具自身（内部逻辑） |
| 风控逻辑位置 | 集中在 Hook 中 | 集中在 Hook 中 | 分散在各工具中 |
| Agent 是否暂停 | 是 | 否（内部闭环） | 是 |
| GenerateReason | `REASONING_STOP_REQUESTED` | 正常完成 | `TOOL_SUSPENDED` |
| 适用场景 | 通用审批策略 | 同步快速审批 | 工具具备领域风控逻辑 |

### 5.3 完整实现

#### 工具定义：内聚风控逻辑

```java
/**
 * 审批工具：金额超阈值时自我挂起，等待外部人工确认
 *
 * 设计理念：风控逻辑内聚在工具中，而非散落在外部 Hook 里。
 * 好处：工具复用时，风控策略跟着走，不会遗漏。
 */
public class ApprovalTool {

    private static final double SUSPEND_THRESHOLD = 10000.0;

    @Tool(name = "submit_approval", description = "提交审批申请，金额单位元")
    public ToolResultBlock submitApproval(
            @ToolParam(name = "amount", description = "审批金额") double amount,
            @ToolParam(name = "reason", description = "审批事由") String reason) {

        if (amount > SUSPEND_THRESHOLD) {
            // 大额审批 → 抛出 ToolSuspendException，框架不会视为错误
            // reason 参数会传递给调用方，说明为什么需要人工介入
            throw new ToolSuspendException(
                    String.format("大额审批需要人工确认。金额: %.2f 元, 事由: %s", amount, reason));
        }

        // 小额审批 → 工具内部直接通过，不挂起
        return ToolResultBlock.text(
                String.format("审批已自动通过。金额: %.2f 元, 事由: %s", amount, reason));
    }
}
```

#### 调用方：处理挂起和恢复

```java
// 构建 Agent
Toolkit toolkit = new Toolkit();
toolkit.registerTool(new ApprovalTool());

ReActAgent agent = ReActAgent.builder()
        .name("审批助手")
        .sysPrompt("你是一个审批助手。当用户提出审批申请时，使用 submit_approval 工具。")
        .model(model)
        .toolkit(toolkit)
        .build();

// 用户发起大额审批
Msg userMsg = Msg.builder()
        .role(MsgRole.USER)
        .textContent("帮我提交一笔 50000 元的差旅报销审批")
        .build();

Msg response = agent.call(userMsg).block();
Scanner scanner = new Scanner(System.in);

// 检查是否被挂起
while (response != null && response.getGenerateReason() == GenerateReason.TOOL_SUSPENDED) {

    System.out.println("\n====== Agent 执行被挂起，等待外部确认 ======");

    // 提取待执行的工具调用
    List<ToolUseBlock> pendingTools = response.getContentBlocks(ToolUseBlock.class);

    // 提取挂起原因（ToolSuspendException 传入的 reason）
    Map<String, String> suspendReasons = response.getContentBlocks(ToolResultBlock.class).stream()
            .filter(ToolResultBlock::isSuspended)
            .collect(Collectors.toMap(
                    ToolResultBlock::getId,
                    r -> r.getOutput().stream()
                            .filter(b -> b instanceof TextBlock)
                            .map(b -> ((TextBlock) b).getText())
                            .collect(Collectors.joining("\n"))));

    for (ToolUseBlock toolUse : pendingTools) {
        // 展示挂起原因
        System.out.println("挂起原因: " + suspendReasons.getOrDefault(toolUse.getId(), "未知"));
        System.out.print("是否人工批准？(y/n): ");

        String decision = scanner.nextLine().trim().toLowerCase();
        String externalResult = "y".equals(decision) ? "人工审批已通过" : "人工审批被拒绝";

        // 构造工具结果消息，注入到 Agent 恢复执行
        Msg toolResult = Msg.builder()
                .role(MsgRole.TOOL)
                .content(ToolResultBlock.builder()
                        .id(toolUse.getId())       // 必须匹配原始工具调用的 ID
                        .name(toolUse.getName())
                        .output(List.of(TextBlock.builder()
                                .text(externalResult)
                                .build()))
                        .build())
                .build();

        // 恢复 Agent 执行（模型会基于注入的工具结果生成最终回答）
        response = agent.call(toolResult).block();
    }
}

// 最终回答
System.out.println("\n助手: " + response.getTextContent());
```

### 5.4 运行效果

```
用户: 帮我提交一笔 50000 元的差旅报销审批

[Agent 推理] 需要调用 submit_approval(amount=50000, reason=差旅报销)
[工具执行] 金额 50000 > 阈值 10000 → 抛出 ToolSuspendException
[框架捕获] GenerateReason = TOOL_SUSPENDED

====== Agent 执行被挂起，等待外部确认 ======
挂起原因: 大额审批需要人工确认。金额: 50000.00 元, 事由: 差旅报销
是否人工批准？(y/n): y

[注入结果] "人工审批已通过"
[Agent 继续推理]

助手: 您的差旅报销审批（金额 50000 元）已通过人工确认，审批流程已完成。
```

---

## 6. 模式四（v2）：Permission System——企业级权限引擎

### 6.1 从 Hook 到 Permission System 的演进

AgentScope Java 2.0 对 HITL 做了根本性的架构升级。v1 的三种模式虽然灵活，但在企业级场景下存在明显短板：

| 痛点 | v1 的问题 | v2 的解决方案 |
|------|----------|-------------|
| 策略分散 | 审批逻辑散落在各个 Hook 中 | 统一的 Permission System 集中管控 |
| 缺乏分级 | 只有"拦/不拦"二元选择 | ALLOW / DENY / ASK 三态引擎 |
| 无人值守困难 | Hook 中 Scanner 阻塞，CI/CD 卡死 | `DONT_ASK` 模式自动降级为 DENY |
| 规则不可学习 | 每次都要重新审批相同操作 | Suggested Rules：批准后自动学习规则 |
| 前端集成复杂 | 需要手动解析 Msg 中的 ToolUseBlock | `RequireUserConfirmEvent` 事件流直推 |

### 6.2 Permission System 核心设计

```mermaid
sequenceDiagram
    participant LLM
    participant PS as Permission Engine
    participant Rules as 规则库
    participant Tool as 工具
    participant User as 人类

    LLM->>PS: Tool Call 请求
    PS->>PS: 1. Built-in Checks (不可绕过)
    PS->>Rules: 2. 匹配规则 (Deny → Ask → Allow)
    PS->>PS: 3. 检查 Mode (DEFAULT/BYPASS/DONT_ASK...)

    alt ALLOW
        PS->>Tool: 执行工具
        Tool-->>LLM: 返回结果
    else DENY
        PS-->>LLM: "Permission denied"
    else ASK
        PS-->>User: 暂停，展示待确认操作 + Suggested Rules
        alt 用户批准
            User->>Tool: 执行工具
            User-->>PS: 可选：接受建议规则（下次自动放行）
        else 用户拒绝
            User-->>PS: Deny
            PS-->>LLM: "Permission denied by user"
        end
    end
```

### 6.3 五种 Permission Mode

| Mode | 行为 | 适用场景 |
|------|------|---------|
| `DEFAULT` | 无规则匹配时需要用户确认 | 最安全的默认值，推荐 |
| `ACCEPT_EDITS` | 自动允许工作目录内的文件操作 | 开发者在旁的活跃开发场景 |
| `EXPLORE` | 只读模式：允许读取，拒绝所有写入 | 代码探索、规划阶段 |
| `BYPASS` | 允许一切（Deny 规则仍然生效） | 完全受信沙箱环境 |
| `DONT_ASK` | ASK 自动降级为 DENY | **无人值守**：CI/CD、定时任务 |

### 6.4 完整实现

```java
import io.agentscope.core.permission.*;
import io.agentscope.core.event.ConfirmResult;
import io.agentscope.core.message.*;

// 1. 配置权限策略
PermissionContextState permCtx = PermissionContextState.builder()
        .mode(PermissionMode.DEFAULT)
        // 查询类工具自动放行
        .addAllowRule("query_balance",
                new PermissionRule("query_balance", null, PermissionBehavior.ALLOW, "policy"))
        // 转账类工具必须人工确认
        .addAskRule("transfer_money",
                new PermissionRule("transfer_money", null, PermissionBehavior.ASK, "policy"))
        // 删除类工具直接拒绝（不可绕过）
        .addDenyRule("drop_database",
                new PermissionRule("drop_database", null, PermissionBehavior.DENY, "policy"))
        .build();

// 2. 构建 Agent
ReActAgent agent = ReActAgent.builder()
        .name("GuardedAgent")
        .sysPrompt("你是一个金融助手。")
        .model(model)
        .toolkit(toolkit)
        .permissionContext(permCtx)   // 注册权限上下文
        .build();

// 3. 调用
Msg result = agent.call(new UserMessage("给李四转账 20000 元")).block();

// 4. 处理权限确认
if (result != null && result.getGenerateReason() == GenerateReason.PERMISSION_ASKING) {
    // 提取待确认的工具调用（状态为 ASKING）
    List<ToolUseBlock> askingTools = result.getContent().stream()
            .filter(b -> b instanceof ToolUseBlock)
            .map(ToolUseBlock.class::cast)
            .filter(t -> t.getState() == ToolCallState.ASKING)
            .toList();

    // 展示给用户
    askingTools.forEach(t ->
            System.out.println("待确认: " + t.getName() + " → " + t.getInput()));

    // 收集用户决策
    boolean approved = askUser();  // 你的 UI 交互逻辑

    // 构建 ConfirmResult 并恢复
    List<ConfirmResult> confirmResults = askingTools.stream()
            .map(t -> new ConfirmResult(approved, t))
            .toList();

    Map<String, Object> meta = new HashMap<>();
    meta.put(Msg.METADATA_CONFIRM_RESULTS, confirmResults);

    Msg resumeMsg = Msg.builder()
            .name("user")
            .role(MsgRole.USER)
            .textContent(approved ? "approved" : "denied")
            .metadata(meta)
            .build();

    Msg finalResult = agent.call(List.of(resumeMsg)).block();
    System.out.println(finalResult.getTextContent());
}
```

### 6.5 Suggested Rules：让权限系统"学习"

v2 的一个精妙设计是**建议规则**（Suggested Rules）：当 Permission System 返回 ASK 时，它会根据当前调用自动生成建议规则。如果用户在批准时接受了建议规则，**相同的未来调用将自动放行，无需再次确认**。

```java
// 用户批准并接受建议规则
ConfirmResult result = new ConfirmResult(
        /* confirmed = */ true,
        /* toolCall  = */ toolCall,
        /* rules     = */ toolCall.getSuggestedRules()  // 接受建议规则
);
```

这解决了一个实际痛点：用户反复审批相同操作时的"审批疲劳"。

### 6.6 流式模式：RequireUserConfirmEvent

在前端实时渲染场景（WebSocket / SSE），v2 提供了事件流方式处理 HITL：

```java
agent.streamEvents(List.of(new UserMessage("Delete /tmp/important.txt")))
        .doOnNext(event -> {
            if (event instanceof RequireUserConfirmEvent confirmEvent) {
                // 直接从事件获取待确认工具——无需解析 Msg
                List<ToolUseBlock> pending = confirmEvent.getToolCalls();
                // 推送给前端 UI 展示审批弹窗...
            }
        })
        .subscribe();
```

---

## 7. 生产环境实战考量

### 7.1 异步审批：对接外部审批系统

在真实生产环境中，审批人可能不在控制台前——审批请求需要推送到钉钉、飞书或内部审批系统，等待异步回调：

```java
/**
 * 异步审批 Hook：将审批请求推送到外部系统，通过 CompletableFuture 等待回调
 */
public class AsyncApprovalHook implements Hook {

    private final ApprovalService approvalService;  // 对接钉钉/飞书审批 API

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreActingEvent e) {
            String toolName = e.getToolUse().getName();

            if (requiresApproval(toolName)) {
                // 关键：使用 Reactor 的响应式方式等待异步结果
                // 绝不能直接 Thread.sleep() 或 CompletableFuture.get() 阻塞事件循环！
                return Mono.fromCallable(() -> {
                    // 1. 推送审批请求到外部系统
                    String approvalId = approvalService.submitApproval(
                            toolName,
                            e.getToolUse().getInput(),
                            "Agent 请求执行敏感操作"
                    );

                    // 2. 轮询等待审批结果（带超时）
                    ApprovalResult result = approvalService.waitForResult(
                            approvalId, Duration.ofMinutes(30));

                    // 3. 根据审批结果决定是否注入拒绝
                    if (!result.isApproved()) {
                        e.setToolResult(ToolResultBlock.builder()
                                .name(toolName)
                                .output(List.of(TextBlock.builder()
                                        .text("操作被审批人拒绝: " + result.getComment())
                                        .build()))
                                .build());
                    }
                    return event;
                }).subscribeOn(Schedulers.boundedElastic());  // 在弹性线程池执行阻塞操作
            }
        }
        return Mono.just(event);
    }
}
```

**关键设计决策**：

- 使用 `Schedulers.boundedElastic()` 将阻塞操作从 Reactor 事件循环线程转移到弹性线程池
- 设置超时时间（30 分钟），避免 Agent 永久挂起
- 超时后应有降级策略（如自动拒绝 + 告警通知）

### 7.2 会话持久化与跨进程恢复

在生产环境中，Agent 可能暂停后需要跨进程恢复（如服务重启、滚动部署）：

```java
// 暂停前保存会话
SessionManager.forSessionId(sessionId)
        .withSession(new JsonSession(Path.of("/data/sessions")))
        .addComponent(agent)
        .saveSession();

// 恢复后加载会话（可能在另一个进程/实例上）
SessionManager.forSessionId(sessionId)
        .withSession(new JsonSession(Path.of("/data/sessions")))
        .addComponent(agent)
        .loadIfExists();

// 恢复后继续执行
Msg response = agent.call().block();  // 或 agent.call(toolResultMsg)
```

### 7.3 多租户场景下的权限隔离

```java
// 不同租户使用不同的权限策略
PermissionContextState tenantPermCtx = PermissionContextState.builder()
        .mode(isVipTenant ? PermissionMode.ACCEPT_EDITS : PermissionMode.DEFAULT)
        .addAllowRule("query_balance", ...)
        .build();

// 每个请求创建独立的 Agent 实例（AgentScope 的 Agent 是有状态的，不可并发共享）
ReActAgent agent = ReActAgent.builder()
        .name("assistant-" + tenantId)
        .permissionContext(tenantPermCtx)
        .build();
```

### 7.4 审计日志

```java
/**
 * 审计 Hook：记录所有 HITL 决策，满足合规要求
 */
public class AuditTrailHook implements Hook {

    private final AuditLogger auditLogger;

    @Override
    public int priority() {
        return 5;  // 比审批 Hook 更高优先级，确保记录原始状态
    }

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreActingEvent e) {
            auditLogger.log(AuditEntry.builder()
                    .timestamp(Instant.now())
                    .agentName(e.getAgent().getName())
                    .toolName(e.getToolUse().getName())
                    .toolInput(e.getToolUse().getInput())
                    .action("TOOL_CALL_ATTEMPTED")
                    .build());
        }
        if (event instanceof PostActingEvent e) {
            auditLogger.log(AuditEntry.builder()
                    .timestamp(Instant.now())
                    .agentName(e.getAgent().getName())
                    .toolName(e.getToolUse().getName())
                    .toolResult(extractText(e.getToolResult()))
                    .action("TOOL_CALL_COMPLETED")
                    .build());
        }
        return Mono.just(event);
    }
}
```

---

## 8. 模式选型决策指南

### 8.1 如何选择？

```mermaid
graph TD
    A[需要 HITL] --> B{Agent 执行流是否需要中断?}
    B -->|是: 前端 UI 需要展示审批弹窗| C{风控逻辑在哪里?}
    B -->|否: 同步审批即可| D[模式二: setToolResult 注入跳过]
    C -->|集中在框架层| E[模式一: stopAgent 暂停恢复]
    C -->|内聚在工具中| F[模式三: ToolSuspendException]
    A --> G{使用 AgentScope 版本?}
    G -->|v2.0+| H[模式四: Permission System]
    G -->|v1.x| C
    H --> I{是否需要无人值守模式?}
    I -->|是| J[DONT_ASK 模式 + Allow 白名单]
    I -->|否| K[DEFAULT 模式 + ASK 规则]
```

### 8.2 场景速查表

| 业务场景 | 推荐模式 | 原因 |
|---------|---------|------|
| Web 前端审批弹窗 | v1: stopAgent / v2: Permission System | 需要异步暂停，前端渲染审批 UI |
| CLI 命令行工具 | v1: setToolResult | 同步阻塞式交互，Hook 内部闭环 |
| 金融转账风控 | v1: ToolSuspendException / v2: ASK 规则 | 风控逻辑与业务工具紧密耦合 |
| CI/CD 无人值守 | v2: DONT_ASK 模式 | ASK 自动降级为 DENY，不会阻塞流水线 |
| 多租户 SaaS | v2: Permission System | 统一的策略引擎 + 租户级隔离 |
| 数据脱敏 | v1: PostActingEvent.setToolResult | 工具执行后修正结果 |
| Mock 测试 | v1: PreActingEvent.setToolResult | 跳过真实工具，注入测试数据 |

---

## 9. GenerateReason 速查

Agent 暂停后通过 `response.getGenerateReason()` 判断暂停原因：

| GenerateReason | 触发条件 | 恢复方式 |
|----------------|---------|---------|
| `REASONING_STOP_REQUESTED` | `PostReasoningEvent.stopAgent()` | `agent.call()` 或 `agent.call(toolResultMsg)` |
| `ACTING_STOP_REQUESTED` | `PostActingEvent.stopAgent()` | `agent.call()` 或 `agent.call(toolResultMsg)` |
| `TOOL_SUSPENDED` | 工具抛出 `ToolSuspendException` | `agent.call(toolResultMsg)` |
| `PERMISSION_ASKING` | Permission System 返回 ASK (v2) | `agent.call(List.of(resumeMsg))` + ConfirmResult |
| `ALL_TOOLS_DENIED` | 所有工具被用户拒绝 (v2) | 需配合 StopOnAllDeniedMiddleware |
| `MODEL_STOP` | 正常完成 | 无需恢复 |
| `MAX_ITERATIONS` | 达到最大迭代次数 | 无需恢复 |

---

## 10. 踩坑复盘与最佳实践

### 10.1 Hook 中阻塞 Reactor 事件循环

**问题**：在 Hook 的 `onEvent` 中直接使用 `Scanner.nextLine()` 或 `Thread.sleep()` 会阻塞 Reactor 的事件循环线程，导致整个 Agent 框架卡死。

```java
// ❌ 错误：直接阻塞
@Override
public <T extends HookEvent> Mono<T> onEvent(T event) {
    Thread.sleep(5000);  // 阻塞了 Reactor 线程！
    return Mono.just(event);
}

// ✅ 正确方案 A：简单同步场景（如控制台 Demo）可以直接阻塞
// 因为 AgentScope 默认在调用线程上同步执行 Hook，控制台场景可以接受

// ✅ 正确方案 B：生产环境使用 subscribeOn 转移到弹性线程池
@Override
public <T extends HookEvent> Mono<T> onEvent(T event) {
    return Mono.fromCallable(() -> {
        // 阻塞操作在弹性线程池执行
        String result = externalApprovalService.waitForApproval(...);
        return event;
    }).subscribeOn(Schedulers.boundedElastic());
}
```

**经验总结**：控制台 Demo 中 `Scanner` 直接阻塞是可接受的（Agent 的 Mono 调用链在 `.block()` 时本身就运行在调用线程上）。但在 Web 服务（Spring Boot / Netty）中，**必须**使用 `subscribeOn(Schedulers.boundedElastic())` 将阻塞操作转移到弹性线程池。

### 10.2 ToolResultBlock 的 ID 必须匹配

**问题**：恢复 Agent 时构造的 `ToolResultBlock` 如果没有设置正确的 `id`，Agent 无法将结果与原始工具调用关联，导致上下文错乱。

```java
// ❌ 错误：缺少 id
Msg toolResult = Msg.builder()
        .role(MsgRole.TOOL)
        .content(ToolResultBlock.builder()
                .name("transfer_money")  // 只有 name，没有 id
                .output(List.of(TextBlock.builder().text("已批准").build()))
                .build())
        .build();

// ✅ 正确：必须使用原始 ToolUseBlock 的 id
Msg toolResult = Msg.builder()
        .role(MsgRole.TOOL)
        .content(ToolResultBlock.builder()
                .id(toolUse.getId())     // 关键：匹配原始工具调用 ID
                .name(toolUse.getName())
                .output(List.of(TextBlock.builder().text("已批准").build()))
                .build())
        .build();
```

### 10.3 多工具调用的批量处理

**问题**：模型一轮推理可能决定调用**多个工具**。使用 `PostReasoningEvent.stopAgent()` 时，所有待执行工具会一起返回。恢复时需要为**每个工具**都提供结果。

```java
// 恢复时必须处理所有 pending tools
List<ToolUseBlock> pendingTools = response.getContentBlocks(ToolUseBlock.class);

// 每个工具都需要一个 ToolResultBlock
Msg batchResult = Msg.builder()
        .role(MsgRole.TOOL)
        .content(pendingTools.stream()
                .map(t -> ToolResultBlock.of(t.getId(), t.getName(),
                        TextBlock.builder().text(getDecisionFor(t)).build()))
                .toArray(ToolResultBlock[]::new))
        .build();

response = agent.call(batchResult).block();
```

### 10.4 Agent 有状态，不可并发共享

**问题**：多个请求共用一个 Agent 实例时，HITL 的暂停/恢复状态会互相干扰。

```java
// ❌ 错误：多线程共享 Agent
ReActAgent agent = ReActAgent.builder()...build();
executor.submit(() -> agent.call(msg1));  // 请求 A 暂停
executor.submit(() -> agent.call(msg2));  // 请求 B 覆盖了 A 的状态！

// ✅ 正确：每个请求独立实例
executor.submit(() -> {
    ReActAgent agent = ReActAgent.builder()...build();
    agent.call(msg1);
});
```

### 10.5 无人值守场景忘记处理 HITL 暂停

**问题**：CI/CD 流水线中的 Agent 触发了 HITL 暂停，但没有人在控制台前确认，Agent 永久挂起。

```java
// ✅ v1 方案：设置超时自动拒绝
Msg response = agent.call(userMsg).block(Duration.ofMinutes(5));
if (response != null && isStopRequested(response)) {
    // 超时或暂停 → 自动拒绝
    log.warn("Agent 暂停但无人确认，自动拒绝所有待执行操作");
    response = agent.call(buildCancelResult(response)).block();
}

// ✅ v2 方案：使用 DONT_ASK 模式
PermissionContextState ciPermCtx = PermissionContextState.builder()
        .mode(PermissionMode.DONT_ASK)  // ASK 自动降级为 DENY
        .addAllowRule("safe_tool", ...)  // 白名单放行
        .build();
```

### 10.6 PreActingEvent vs PostReasoningEvent 的时机混淆

**问题**：`PostReasoningEvent` 是一轮推理结束后触发（此时可能包含多个工具调用），而 `PreActingEvent` 是每个工具执行前逐一触发。选错事件类型会导致审批粒度不符合预期。

| 事件 | 触发频率 | 看到的内容 | 控制粒度 |
|------|---------|-----------|---------|
| `PostReasoningEvent` | 每轮推理 1 次 | 本轮所有 ToolUseBlock | 批量审批（全部暂停） |
| `PreActingEvent` | 每个工具 1 次 | 当前 1 个 ToolUseBlock | 逐个审批（精细控制） |

**经验**：如果你的需求是"对每个工具独立决策（A 批准、B 拒绝）"，用 `PreActingEvent`；如果是"看到所有计划后统一决策"，用 `PostReasoningEvent.stopAgent()`。

---

## 11. 总结

AgentScope Java 的 HITL 设计体现了**渐进式复杂度**的哲学——从轻量级的 Hook 拦截，到工具级自我挂起，再到 v2 的企业级权限引擎，开发者可以根据业务需求选择合适的粒度：

| 模式 | 一句话总结 | 核心 API |
|------|-----------|---------|
| stopAgent 暂停恢复 | 框架级刹车，Agent 暂停等待外部恢复 | `PostReasoningEvent.stopAgent()` + `agent.call()` |
| setToolResult 注入跳过 | Hook 内闭环，工具被"截胡"而 Agent 不自知 | `PreActingEvent.setToolResult(...)` |
| ToolSuspendException | 工具自主风控，领域逻辑内聚 | `throw new ToolSuspendException(reason)` |
| Permission System (v2) | 企业级三态权限引擎，HITL 一等公民 | `permissionContext(...)` + `ConfirmResult` |

无论选择哪种模式，核心原则不变：**在自动化效率和人类可控性之间找到平衡点**。低风险操作自动放行，高风险操作必须人工确认——这正是构建可信赖的 AI Agent 系统的基石。
