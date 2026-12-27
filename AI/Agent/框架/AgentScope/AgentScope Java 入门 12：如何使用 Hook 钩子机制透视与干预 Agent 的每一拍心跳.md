如果说模型是 Agent 的"大脑"，那么 Hook 就是 AgentScope 框架的 **神经系统**：它让你能够监听 Agent 执行的每一个关键节点、捕获每一拍心跳、甚至在必要时直接干预决策。本篇我们将深入 AgentScope 最核心的设计特性之一——**Hook（钩子机制）**。

---

## 1. 为什么需要 Hook？

在构建生产级 Agent 应用时，开发者常常面临这些需求：

| 需求 | 传统方案的痛点 | Hook 如何解决 |
|------|-------------|-------------|
| 追踪 Agent 的完整执行链路 | 日志分散，难以串联 | 在关键节点统一接收事件 |
| 审计工具调用参数和结果 | 需要侵入业务代码 | 非侵入式监听 Pre/Post Acting |
| 动态注入系统提示词 | 重启服务才能生效 | 在 PreReasoning 阶段实时修改输入 |
| 捕获异常并告警 | try-catch 块遍布各处 | 统一的 ErrorEvent 处理 |
| 人机协作（HITL） | 框架层面难以插入人工审批 | 在任意阶段暂停并等待人类输入 |

Hook 的本质是 **事件驱动的扩展点**，用于在特定执行阶段监控和修改智能体行为。——AgentScope 在 ReAct 循环的关键位置抛出事件，你的代码决定如何响应。

---

## 2. Hook 的核心设计

AgentScope Java 使用 **统一事件模型**，所有 Hook 都实现同一个接口，通过单一方法接收全部事件：
```java
public interface Hook {
    // 优先级：数字越小优先级越高（默认 100）
    default int priority() { return 100; }

    // 统一事件入口
    <T extends HookEvent> Mono<T> onEvent(T event);
}
```
设计特点：
- **基于事件**：Agent 的所有活动都会生成对应的事件对象
- **类型安全**：对事件类型进行模式匹配。通过 Java 的 `instanceof` 模式匹配进行事件分发。
- **优先级排序**：多个 Hook 按优先级顺序执行（值越小优先级越高）
- **可修改**：特定事件允许修改执行上下文，实现干预能力

---

## 3. Hook 事件类型

AgentScope 目前提供 **12 种事件类型**，完整覆盖 Agent 从启动到结束的全生命周期：

| 事件类型 | 触发时机 | 可修改 | 描述 | 核心用途 |
| :------------- | :------------- | :------------- | :------------- | :-------------
| `PreCallEvent` | Agent 调用前 | 是 | Agent 开始处理之前（可修改输入消息） | 修改用户原始输入、初始化监控、注入上下文 |
| `PreReasoningEvent` | LLM 推理前 | 是 | LLM 推理之前（可修改输入消息） | **动态修改输入消息、注入提示词** |
| `ReasoningChunkEvent` | 推理流式期间 | 否 | 流式推理的每个块（仅通知）| 实时展示思考过程（配合 enableThinking） |
| `PostReasoningEvent` | LLM 推理完成后 | 是 | LLM 推理完成之后（可修改推理结果） | 审查推理结果、修改工具调用决策、HITL 暂停 |
| `PreActingEvent` | 工具执行前 | 是 | 工具执行之前（可修改工具参数） | **参数校验、权限检查、人工审批** |
| `ActingChunkEvent` | 工具流式期间 | 否 | 工具执行进度块（仅通知）| 监控长耗时工具的实时进度 |
| `PostActingEvent` | 工具执行完成后 | 是 | 工具执行之后（可修改工具结果） | 结果处理、错误包装、数据脱敏 |
| `PostCallEvent` | Agent 调用完成后 | 是 | Agent 完成响应之后（可修改最终消息） | 最终回答加工、会话收尾 |
| `PreSummaryEvent` | 摘要生成前 | 是 | 达到最大迭代次数时，摘要生成之前 | 控制摘要行为 |
| `PostSummaryEvent` | 摘要生成完成后 | 是 | 摘要生成完成之后（可修改摘要结果）| 修改摘要结果 |
| `SummaryChunkEvent` | 流式摘要的每个数据块 | 否 | 摘要流式生成的每个块（仅通知） | 实时展示摘要进度 |
| `ErrorEvent` | 发生错误时 | 否 | 发生错误时（仅通知） | 统一异常捕获与告警 |


```mermaid
graph TB
    A[agent.call 开始] --> B[PreCallEvent]
    B --> C[ReAct 循环]
    C --> D[PreReasoningEvent]
    D --> E[模型推理]
    E --> F[ReasoningChunkEvent x N]
    F --> G[PostReasoningEvent]
    G --> H{需要调用工具?}
    H -->|是| I[PreActingEvent]
    I --> J[工具执行]
    J --> K[ActingChunkEvent x N]
    K --> L[PostActingEvent]
    L --> C
    H -->|否 达到最大迭代| M[PreSummaryEvent]
    M --> N[摘要生成]
    N --> O[PostSummaryEvent]
    O --> P[PostCallEvent]
    H -->|否 正常完成| P
    P --> Q[返回最终 Msg]
    C --> R[ErrorEvent]
    R --> P
```
> ReAct 生命周期与事件触发点

## 4. 创建与使用 Hook

在 AgentScope Java 中，创建 Hook 的核心是实现 `io.agentscope.core.hook.Hook` 接口。一个最基础的 Hook 只需要实现 onEvent 方法：
```java
public class SimpleHook implements Hook {
    // 统一事件处理入口
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreCallEvent preCall) {
            // Agent 执行前
            System.out.println("Agent 调用前: " + preCall.getAgent().getName());
        } else if (event instanceof PreReasoningEvent preReasoning) {
            // LLM 推理前
            System.out.println("LLM 推理前: " + preReasoning.getAgent().getName());
        } else if (event instanceof PostReasoningEvent postReasoning) {
            // LLM 推理完成后
            System.out.println("LLM 推理完成后: " + postReasoning.getAgent().getName());
        }
        else if (event instanceof PostCallEvent postCall) {
            // Agent 调用完成后
            System.out.println("Agent 调用完成后: " + postCall.getAgent().getName());
        }
        return Mono.just(event);
    }
}
```
在 onEvent 方法中，使用 Java 17+ 的 instanceof 模式匹配来区分不同事件。

如何使用 Hook 呢？只需要在构建智能体时通过 `hook()` 或者 `hooks()` 方法注册 Hook 即可：
```java
ReActAgent agent = ReActAgent.builder()
    .name("Assistant")
    .model(model)
    // 配置 Hook
    .hooks(List.of(new HighPriorityHook(), new LowPriorityHook()))
    .build();
```
> 智能体构造后 Hook 不可变。

对于可修改事件，可以直接调用事件对象的 setter 方法：
```java
public class PromptEnhancingHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreReasoningEvent e) {
            List<Msg> messages = new ArrayList<>(e.getInputMessages());
            messages.add(0, Msg.builder()
                    .role(MsgRole.SYSTEM)
                    .content(List.of(TextBlock.builder().text("逐步思考。").build()))
                    .build());
            e.setInputMessages(messages);
            return Mono.just(event);
        }
        return Mono.just(event);
    }
}
```

## 5. Hook 优先级机制：控制 Hook 执行顺序

可以通过重写 `priority()` 方法可以控制 Hook 的执行顺序：
```java
public class HighPriorityHook implements Hook {

    @Override
    public int priority() {
        return 10;  // 数字越小优先级越高（默认为 100）
    }

    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        // 此钩子在优先级 > 10 的钩子之前执行
        return Mono.just(event);
    }
}
```
当多个 Hook 同时注册时，AgentScope 按照 **优先级数值从小到大** 的顺序执行：
```java
ReActAgent agent = ReActAgent.builder()
        .name("Assistant")
        .model(model)
        .toolkit(toolkit)
        .hooks(List.of(
                new ToolApprovalHook(),        // priority: 10 (安全审批)
                new PromptEnhancingHook(),     // priority: 50 (提示词增强)
                new MonitoringHook(),          // priority: 100 (监控日志)
                new ErrorHandlingHook(alert)   // priority: 100 (错误处理)
        ))
        .build();
```
> **重要**：Agent 构造完成后，Hook 集合不可变。如需动态调整，需要重新构建 Agent 实例。

执行顺序如下所示：
```
ToolApprovalHook: Assistant
PromptEnhancingHook: Assistant
MonitoringHook: Assistant
ErrorHandlingHook: Assistant
```

Hook 优先级策略可以参考如下：

| 优先级范围 | Hook 类型 | 说明 |
|-----------|----------|------|
| 1-20 | 安全/审批类 | 最先执行，确保在业务逻辑前拦截 |
| 21-50 | 输入修改类 | 在监控前修改消息内容 |
| 51-100 | 监控/日志类 | 默认级别，观察但不干预 |
| 101-200 | 后置处理类 | 最后执行，如结果格式化、数据上报 |


## 6. 实战：从监控到干预

### 6.1 基础示例：日志追踪 Hook

最基础的用法——记录 Agent 的启动和结束：
```java
public static class LoggingHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreCallEvent e) {
            System.out.println("[日志] Agent 启动: " + e.getAgent().getName());
        }
        if (event instanceof PostCallEvent e) {
            System.out.println("[日志] Agent 完成");
        }
        return Mono.just(event);
    }
}
```
> 完整代码： [LoggingHookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hook/LoggingHookExample.java)

### 6.2 进阶示例：完整执行链路监控

结合项目中的实际代码，构建一个能追踪 Agent 完整生命周期的 Hook：
```java
public static class MonitoringHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreCallEvent preCall) {
            // 1. Agent 调用前
            System.out.println("[HOOK] PreCallEvent - Agent call started: " + preCall.getAgent().getName());
        } else if (event instanceof PreReasoningEvent preReasoning) {
            // 2. LLM 推理前
            System.out.println("[HOOK] PreReasoningEvent - Agent reasoning started: " + preReasoning.getAgent().getName());
        } else if (event instanceof ReasoningChunkEvent reasoningChunk) {
            // 3. LL 推理流式期间
            Msg chunk = reasoningChunk.getIncrementalChunk();
            String text = chunk.getTextContent();
            if (text != null && !text.isEmpty()) {
                System.out.println("[HOOK] ReasoningChunkEvent - Agent reasoning chunk: " + text);
            }
        } else if (event instanceof PostReasoningEvent postReasoning) {
            // 4. LLM 推理完成后
            System.out.println("[HOOK] PostReasoningEvent - Agent reasoning finished: " + postReasoning.getAgent().getName());
        } else if (event instanceof PreActingEvent preActing) {
            // 5. 工具执行前
            String toolName = preActing.getToolUse().getName();
            Map<String, Object> input = preActing.getToolUse().getInput();
            System.out.println("[HOOK] PreActingEvent - Tool acting started: " + toolName + ", Input: " + input);
        } else if (event instanceof ActingChunkEvent actingChunk) {
            // 6. 工具流式期间
            ToolResultBlock chunk = actingChunk.getChunk();
            String toolName = actingChunk.getToolUse().getName();
            String output = chunk.getOutput().isEmpty() ? "" : chunk.getOutput().get(0).toString();
            System.out.println("[HOOK] ActingChunkEvent - Tool acting chunk: " + toolName + ", Progress: " + output);
        } else if (event instanceof PostActingEvent postActing) {
            // 7. 工具执行完成后
            ToolResultBlock result = postActing.getToolResult();
            String toolName = postActing.getToolUse().getName();
            String output = result.getOutput().isEmpty() ? "" : result.getOutput().get(0).toString();
            System.out.println("[HOOK] PostActingEvent - Tool acting finished: " + toolName + ", Result: " + output);
        } else if (event instanceof PostCallEvent postCall) {
            // 8. PostCallEvent
            System.out.println("[HOOK] PostCallEvent - Agent call finished: " + postCall.getAgent().getName());
        }
        return Mono.just(event);
    }
}
```
> 完整代码： [MonitoringHookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hook/MonitoringHookExample.java)

### 6.3 高阶示例：动态修改输入消息

某些事件是 **可修改** 的，这意味着你可以直接干预 Agent 的行为。以下示例在每次推理前自动注入"逐步思考"的系统提示：
```java
public static class PromptEnhancingHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof PreReasoningEvent e) {
            // 获取当前输入消息列表
            List<Msg> messages = new ArrayList<>(e.getInputMessages());

            // 在消息列表开头注入额外的系统提示
            messages.add(0, Msg.builder()
                    .role(MsgRole.SYSTEM)
                    .content(List.of(TextBlock.builder()
                            .text("请逐步思考，先分析再回答。")
                            .build()))
                    .build());

            // 修改事件中的消息列表
            e.setInputMessages(messages);
        }
        return Mono.just(event);
    }
}
```
**应用场景**：
- A/B 测试不同提示词策略
- 根据用户等级动态调整 Agent 的行为风格
- 在特定业务场景下注入领域知识

> 完整代码： [PromptEnhancingHookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hook/PromptEnhancingHookExample.java)

### 6.4 安全示例：工具调用审批（人机协作）

在生产环境中，某些敏感工具（如转账、删除数据）需要人工确认后才能执行：
```java
public static class ToolApprovalHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        // 只关心「工具执行前」事件，其它事件原样放行
        if (!(event instanceof PreActingEvent e)) {
            return Mono.just(event);
        }
        String toolName = e.getToolUse().getName();
        if (!SENSITIVE_TOOLS.contains(toolName)) {
            return Mono.just(event); // 非敏感工具直接放行
        }
        // 控制台交互是阻塞 IO，放到 boundedElastic 线程，避免阻塞 Reactor 事件循环
        return Mono.<T>fromRunnable(() -> askApproval(e))
                .subscribeOn(Schedulers.boundedElastic())
                .thenReturn(event);
    }

    private void askApproval(PreActingEvent e) {
        ToolUseBlock call = e.getToolUse();
        String toolName = call.getName();
        Map<String, Object> input = call.getInput();

        System.out.println("⚠️ 敏感操作待审批！");
        System.out.println("工具: " + toolName);
        System.out.println("参数: " + input);
        System.out.print("是否执行？(y/n): ");

        String decision = SCANNER.nextLine().trim().toLowerCase();
        if ("y".equals(decision)) {
            // 批准：不改写工具调用，敏感工具将照常执行
            System.out.println("已批准，继续执行 " + toolName + "。");
        } else {
            // 拒绝：把本次调用重定向到 approval_denied（保持 id 不变），敏感工具将不会被执行
            e.setToolUse(ToolUseBlock.builder()
                    .id(call.getId())
                    .name(DENIED_TOOL)
                    .input(Map.of("reason", "管理员拒绝执行 " + toolName))
                    .build());
            System.out.println("已拒绝，敏感工具不会执行。");
        }
    }
}
```
> 完整代码： [ToolApprovalHookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hook/ToolApprovalHookExample.java)

### 6.5 错误处理示例：统一异常捕获

错误处理 Hook 观测 ErrorEvent，记录日志 + 告警：
```java
public static class ErrorHandlingHook implements Hook {
    @Override
    public <T extends HookEvent> Mono<T> onEvent(T event) {
        if (event instanceof ErrorEvent e) {
            String agentName = e.getAgent().getName();
            Throwable error = e.getError();
            System.err.println("❌ Agent [" + agentName + "] 执行异常");
            System.err.println("   异常类型: " + error.getClass().getName());
            System.err.println("   异常信息: " + error.getMessage());
            // 记录详细堆栈，便于定位问题
            error.printStackTrace(System.err);
            // 模拟发送告警（实际可对接钉钉 / 企业微信 / Prometheus 等）
            // alertService.sendAlert(agentName, error);
            System.err.println("   已触发告警通知（示例）。");
        }
        return Mono.just(event);
    }
}
```
> 完整代码： [ErrorHandlingHookExample](https://github.com/sjf0115/spring-ai-example/blob/main/agentscope/quickstart/src/main/java/com/example/hook/ErrorHandlingHookExample.java)

---

## 7. Hook 的边界与注意事项

### 7.1 不可修改事件（只读通知）

`ReasoningChunkEvent`、`ActingChunkEvent`、`SummaryChunkEvent`、`ErrorEvent` 是 **不可修改** 的——它们只在发生时通知你，你无法干预：
```java
// ❌ 错误：试图修改只读事件
if (event instanceof ReasoningChunkEvent e) {
    e.setSomething(...);  // 编译错误或运行时异常！
}
```

### 7.2 Agent 的线程安全

AgentScope 的 Agent 是 **有状态对象**（持有 Memory、Toolkit、配置等），**同一实例不能并发调用**：
```java
// ❌ 错误：多线程共享同一个 Agent
ReActAgent agent = ReActAgent.builder()...build();
executor.submit(() -> agent.call(msg1));  // 并发冲突！
executor.submit(() -> agent.call(msg2));  // 并发冲突！

// ✅ 正确：每个请求创建独立实例
executor.submit(() -> {
    ReActAgent agent = ReActAgent.builder()...build();
    agent.call(msg1);
});
```

### 7.3 Hook 中的阻塞操作

Hook 的 `onEvent` 返回 `Mono<T>`，基于 Project Reactor 的响应式编程。避免在 Hook 中执行长时间阻塞操作：
```java
// ❌ 错误：阻塞操作
public Mono<T> onEvent(T event) {
    Thread.sleep(5000);  // 阻塞事件循环！
    return Mono.just(event);
}

// ✅ 正确：使用响应式操作
public Mono<T> onEvent(T event) {
    return Mono.fromCallable(() -> {
        // 异步执行耗时操作
        return event;
    }).subscribeOn(Schedulers.boundedElastic());
}
```

---

## 8. 总结

Hook 是 AgentScope Java 实现 **透明度和可控性** 的核心机制，关键要点回顾：

| 要点 | 内容 |
|------|------|
| **核心接口** | `Hook.onEvent(HookEvent)`，统一事件入口 |
| **事件数量** | 12 种事件，覆盖 Agent 全生命周期 |
| **可修改事件** | Pre/PostCall、Pre/PostReasoning、Pre/PostActing、Pre/PostSummary |
| **不可修改事件** | Chunk 类事件（ReasoningChunk、ActingChunk、SummaryChunk）、ErrorEvent |
| **优先级** | 数字越小优先级越高，默认 100 |
| **线程安全** | Agent 实例不可并发使用，每个请求独立创建 |

Hook 让 Agent 从"黑盒"变成了"白盒"——你不仅能看到它在做什么，还能在关键时刻伸手干预。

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
| 十二 | [AgentScope Java 入门 12：如何使用 Hook 钩子机制透视与干预 Agent 的每一拍心跳](https://smartsi.blog.csdn.net/article/details/171552637)|
