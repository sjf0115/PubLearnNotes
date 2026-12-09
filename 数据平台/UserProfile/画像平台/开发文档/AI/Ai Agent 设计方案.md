# 意图路由 + 槽位流水线 + 人类审批：确定性 AI 圈选助手落地实录

> 面试用技术文档。所有结论以当前仓库最新源码为准，关键实现均标注文件名，可现场打开对读。
>
> 主线代码位置：
> `profile-web/src/main/java/com/data/profile/web/agent/` 下
> `intent/`（意图枚举、SlotSchema、IntentResult）、`router/`（IntentRouter、SlotExtractor、SemanticCatalog、SlotResolver）、
> `workflow/`（GroupWorkflowAgent、ExecutionPlan）、`core/`（ProfileAgentService、AgentPlanService、AgentSessionService）、
> `exec/DeterministicExecutor`、`guard/Guardrails`、`observability/`。
> 槽位 Schema：`profile-web/src/main/resources/agent/slot-schema/*.slots.json`（5 份）。
> 前端：`profile-ui/src/api/agent.ts`、`profile-ui/src/views/agent/index.vue`。

---

## 0. 30 秒版本

我把画像平台的「用自然语言圈人」做成了**非自主 Agent**：LLM 只负责"听懂"，不负责"动手"。

一条主干：`意图路由 → 槽位抽取 → 槽位确定性解析 → 计划预览 → 人类审批 → 确定性落库`。
三条路径按意图分流：只读问答、全工具兜底、写操作走槽位流水线。
四道闸门保证写操作正确性：**结构闸门（JSON Schema）→ 语义闸门（名称→真实 ID）→ 人类闸门（计划审批）→ 执行闸门（CAS + 幂等 + 配额 + 归属）**。

一句话：**准确率不是提示词问题，是输出空间设计问题。**把"开放式生成"降维成"受控选择"，把"名称到 ID 的翻译"从模型手里拿走交给 Java，把"要不要真的写库"从模型手里拿走交给用户。

---

## 1. 问题定义：为什么不能「ReAct 一把梭」

### 1.1 业务约束决定了技术选型的上限

画像平台的写操作有四个硬约束：

| 约束 | 具体表现 | 对 AI 的要求 |
|---|---|---|
| 不可撤销 | 人群创建/投递会真实写 ClickHouse、写外部数据源 | 任何写操作必须可预览、可拦截 |
| 强 schema | 规则模型固定层级（`GroupRule → RuleExpression → RuleGroup → Rule → …`），嵌套深度受限 | 输出必须是结构合法的规则树，不能"看起来对" |
| 多租户权限 | 标签/人群/数据源都按用户权限隔离 | 候选召回与解析都必须走权限上下文 |
| ID 体系 | 业务落库要的是 `label_id`/`group_id`/`entity_identifier_id`，不是自然语言名 | 必须做名称→真实 ID 的确定性映射 |

### 1.2 三个必解的失败模式

纯 ReAct（模型自主选工具、自主拼参数、自主落库）在这个场景会稳定地踩三个坑：

| 失败模式 | 典型现象 | 本质 |
|---|---|---|
| **意图漂移** | 用户问「有哪些高价值标签」，模型调了 `create_group` | 工具选择是开放的，模型有"过度行动"倾向 |
| **参数编造（ID 幻觉）** | 编出一个形如 `label_001` 的 ID，或把「大于等于」写成 `>=` 直接塞进 `op` | 生成空间开放，模型没有"我不知道"的合法出口 |
| **越权/误操作** | 一次措辞含糊的请求直接创建了人群 | 写操作没有人类确认环节，模型是唯一决策者 |

### 1.3 核心判断：准确率是「输出空间」问题

同一个模型，输出空间不同，错误率差一个数量级：

- 让模型**直接生成** 5 层嵌套的 `GroupRule` JSON → 结构错误率高，且错了无法局部修复；
- 让模型**从 30 个候选标签里选 2 个**、从 12 个标准算子里选 1 个 → 错误类型从"语义错误"塌缩成"选择错误"，而选择错误可以被 schema 立刻发现。

这就是整套设计的第一性原理：**先缩小输出空间，再谈提示词**。

### 1.4 关键数字（面试可背）

| 维度 | 数字 |
|---|---|
| 意图 | 8 类（6 原子 + 2 控制），其中 5 个写意图走审批链路 |
| 槽位 Schema | 5 份 `{intent}.slots.json`，draft-07 |
| 标准算子 | 12 个，另有中英文/符号别名归一表 |
| 状态机 | `pending → approved → executed / failed`，旁路 `rejected` |
| 表 | 4 张（session / session_message / trace / task_state） |
| 评测 | 26 条 golden 语料，逐意图准确率 + 错分样本 |
| 守卫 | 每用户每意图 24h `executed` 上限 50 次 |

---

## 2. 架构：一条主干、三条路径、四道闸门

### 2.1 全链路

```text
用户消息
   │
   ▼
┌──────────────────────────────────────────────────────────────┐
│ IntentRouter  classify(): temperature=0, maxTokens=60, 空工具 │
└──────────────────────────────────────────────────────────────┘
   │ IntentResult{intent, confidence, lowConfidence}
   ├── META_QUERY / FALLBACK ───────────────► metaQaAgent（仅只读语义工具）
   ├── COMPOSITE / 其他 ────────────────────► profileReActAgent（全工具，兜底）
   └── 5 个写意图（LABEL_CREATE / GROUP_CREATE / GROUP_EXECUTE /
                   GROUP_ANALYZE / GROUP_EXPORT）
          │
          ▼
┌──────────────────────────────────────────────────────────────┐
│ ① SlotExtract   schema + enum 运行时注入 → 低温结构化输出      │
│                 → rawSlots（自然值：标签名 / 算子别名 / 口语值）│
└──────────────────────────────────────────────────────────────┘
          │
          ▼
┌──────────────────────────────────────────────────────────────┐
│ ② SlotResolve   纯 Java：名称→真实 ID / 算子归一 / 类型校验    │
│                 → resolvedSlots + slotStates + clarifications │
└──────────────────────────────────────────────────────────────┘
          │
          ├── needClarify = true ──► clarify 事件（批量问句 + 可点候选）
          │                          用户补充后整轮重跑
          ▼
┌──────────────────────────────────────────────────────────────┐
│ ③ GroupWorkflowAgent   buildPlan + dry-run（只读预估）         │
│                       → ExecutionPlan（预览即契约）            │
└──────────────────────────────────────────────────────────────┘
          │
          ▼
   INSERT task_state(status=pending) ──► SSE plan_preview ──► 用户看卡片
                                                                  │
                                                                  │ POST /agent/plan/approve
                                                                  ▼
┌──────────────────────────────────────────────────────────────┐
│ ④ Guardrails 配额 → ⑤ CAS pending→approved → ⑥ 幂等去重        │
│ → ⑦ DeterministicExecutor（runAs 内直调平台 Service，零 LLM）  │
└──────────────────────────────────────────────────────────────┘
          │
          ▼
   落库 / 触发任务 + 回写终态 + 审计 trace + 补写会话历史
```

### 2.2 8 类意图 = 路由表

`IntentType` 用 `desc / writeDomain / control` 三个字段把"能力边界"编码进枚举：

| 意图 | 语义 | writeDomain | 路由目标 |
|---|---|:---:|---|
| `LABEL_CREATE` | 创建标签 | ✓ | 槽位流水线 |
| `GROUP_CREATE` | 圈选人群（含预估） | ✓ | 槽位流水线 |
| `GROUP_EXECUTE` | 执行/重跑人群计算 | ✓ | 槽位流水线 |
| `GROUP_ANALYZE` | 人群分析配置 | ✓ | 槽位流水线 |
| `GROUP_EXPORT` | 人群投递 | ✓ | 槽位流水线 |
| `META_QUERY` | 元数据查询/解释 | ✗ | `metaQaAgent`（只读） |
| `COMPOSITE` | 多意图组合 | ✗ | `profileReActAgent`（兜底） |
| `FALLBACK` | 闲聊/超纲 | ✗ | `metaQaAgent`（只读） |

两个细节值得讲：

1. **`writeDomain` 是"需要审批"的唯一判据**。`Guardrails` 和路由分发都复用它，避免多处 if-else 漂移。
2. **`fromCode` 永不返回 null**。模型吐出拼错的枚举名时降级 `FALLBACK`，而不是抛异常打断对话——这是整条链路"降级优先于失败"的缩影。

### 2.3 三条路径的职责边界

| 路径 | 覆盖意图 | 工具集 | 谁做决策 | 风险 |
|---|---|---|---|---|
| A 只读 ReAct | META_QUERY / FALLBACK | 仅 7 个语义工具 | 模型（只读，无害） | 极低 |
| B 全工具 ReAct | COMPOSITE 等 | 语义 + 全部写工具 | 模型 | 中（靠提示词约束） |
| C 槽位流水线 | 5 个写意图 | 无 ReAct，纯函数式 | 模型只抽槽，Java 判合法性，用户批准 | 低且可控 |

**面试要点**：路径 C 不是"更聪明的 Agent"，而是"更少自由的 Agent"。把 ReAct 的"边想边做"换成"先想清楚、给人看、再按单执行"，代价是牺牲灵活性（不能处理复合意图），换来的是写操作的可审计与可回滚。

### 2.4 任务态状态机

```text
                    ┌──────────── 用户点「取消」────────────┐
                    │                                      ▼
 pending ──CAS──► approved ──execute──► executed      rejected
    │                  │
    │                  └──execute 抛异常/返回失败──► failed
    │
    └──配额拦截 / 并发重复审批──► 仍为 pending（可恢复，不污染终态）
```

关键设计：**`failed` 是终态，`pending` 是可恢复态**。配额拦截刻意不把计划打成 `failed`，因为"今天超限"明天就好了，不该让用户重开一轮对话。

### 2.5 五个关键决策（面试先讲这五条）

1. **Router + 专家 Agent，而不是单 ReAct**：意图先分类，才能对写意图施加额外约束（schema、审批），对只读请求保持轻量。
2. **Slot Schema 是单一事实源**：同一份 `*.slots.json` 既喂给模型做 structured-output 约束，又作为服务端校验依据，杜绝"提示词说一套、校验做另一套"。
3. **LLM 只做 NL→结构化，不做 ID 翻译**：`SlotExtractor` 产出"标签名/算子别名/口语值"，`SlotResolver` 用纯 Java 换成真实 ID。模型的错误被限制在"选错候选"，而不是"编造主键"。
4. **Plan-then-Approve-then-Execute**：写关键路径上没有任何一次 LLM 调用。
5. **审批是独立 REST，不进 SSE 流**：SSE 是"生成态"，审批是"事务态"，把两者解耦后，审批天然可重试、可幂等、可并发控制。

---

## 3. 第一段：意图路由

### 3.1 契约：`IntentResult`

`IntentRouter` 的输出不是一个字符串，而是一个信封：

```java
// intent/IntentResult.java
private IntentType intent;          // 绝不 null，无法识别回退 FALLBACK
private double confidence;          // 0~1
private Map<String, Object> rawSlots;        // LLM 抽取的自然值
private Map<String, SlotState> slotStates;   // 逐槽解析状态
private Map<String, Object> resolvedSlots;   // 真实 ID / 归一算子 / 校验后取值
private boolean needClarify;
private List<Clarification> clarifications;  // 批量澄清问句（带候选）
private boolean lowConfidence;
```

同一对象贯穿"分类→抽取→解析→计划"，`rawSlots` 与 `resolvedSlots` 双留痕，既是审计数据也是排障入口。

### 3.2 实现：把分类做成"廉价、可解释、可降级"

```java
// router/IntentRouter.java
public IntentResult classify(String userMessage) {
    if (StringUtils.isBlank(userMessage)) return fallbackResult(0.0);
    try {
        String prompt = "你是严格的意图分类器。把用户消息归类到下面【唯一】一个意图，只输出 JSON……"
                + intentCatalogPrompt
                + "\n{\"intent\":\"GROUP_CREATE\",\"confidence\":0.93}\n\n"
                + "用户消息：" + StringUtils.abbreviate(userMessage, 1000);
        // 空工具 + temperature=0 + maxTokens=60
        ...
        IntentResult result = parseClassification(sb.toString());
        result.setLowConfidence(result.getConfidence() < agentProperties.getRouterConfidenceThreshold());
        return result;
    } catch (Exception e) {
        return fallbackResult(0.0);   // 分类失败 = FALLBACK，不是 500
    }
}
```

四个刻意的选择：

| 选择 | 原因 |
|---|---|
| 空工具调用 `Collections.emptyList()` | 分类只需要"读一句话"，挂工具会让模型倾向"先查一下"，白烧一轮 |
| `temperature(0.0)` + `maxTokens(60)` | 分类是闭集选择，不需要创造性；60 token 足够输出一个 JSON |
| 意图清单由枚举动态生成 | `buildIntentCatalogPrompt()` 遍历 `IntentType.values()`，新增意图不会漏改提示词 |
| `extractJsonObject` 截取首 `{` 到末 `}` | 容忍 ```json 代码块包裹与前后解释性噪声，不依赖模型"听话" |

### 3.3 灰度：shadow → live 两步走

分类模型是新的不确定性来源，不能一上线就切流。所以做了两阶段：

```java
// Phase 0：影子分类，只写 trace，不改行为
if (!agentProperties.isRouterLiveEnabled()) {
    intentRouter.classifyShadowAsync(sid, userTurnNo, userId, message);
}
```

- **shadow**：独立守护线程池（2 线程），异步分类 + 写 `profile_agent_trace(phase=shadow)`，用户可以照常用原来的单 ReAct，我们只在后台比对"如果按新路由会走哪条路"。
- **live**：`classifyLive` 在主链路（boundedElastic 线程）同步分类，写 `phase=live`，结果直接驱动分发。

两个开关互斥生效（`routerLiveEnabled=true` 时不再跑 shadow），避免同一轮调用两次分类模型。这套灰度的价值：**上线前就拿到了真实流量的意图分布和错分样本**，而不是靠拍脑袋定阈值。

### 3.4 降级链：三层兜底，任何一层都不中断对话

```text
classify 抛异常 / 空消息 ──► FALLBACK + confidence=0 ──► metaQaAgent（只读）
route 抛异常            ──► profileReActAgent（全工具）
slot 抽取/解析/计划异常  ──► profileReActAgent（全工具）
```

**降级原则：宁可能力退化，不可会话中断。**但要注意——第三层降级会走全工具 ReAct，理论上绕过了审批。这是当前架构的已知风险边界，我在第 4.6 节单独讲，面试时主动说出来是加分项。

### 3.5 为什么不用另外三种方案

| 备选 | 为什么没选 |
|---|---|
| **Function Calling 让模型直接选工具** | 工具选择与参数填充耦合在一次生成里，无法插入"确定性解析"和"人类审批"；且工具描述膨胀后选择准确率下降 |
| **向量检索 + 小分类模型** | 冷启动没有标注数据；且意图边界是业务规则（"投递"vs"执行"），语义相近但动作完全不同，向量相似度不可靠 |
| **单 ReAct + 强提示词** | 见 1.2 的三个失败模式：提示词能降低概率，但不能提供**结构性保证** |

---

## 4. 第二段：槽位流水线

这是整个系统技术含量最高的部分，面试应重点展开。

### 4.1 Schema 即契约：一份文件，两个用途

`SlotSchema.load(intent)` 按 `agent/slot-schema/{intent小写}.slots.json` 从 classpath 加载。同一份 JSON 同时是：

1. **LLM 的 structured-output 约束**（把 schema 原文拼进提示词）；
2. **服务端的校验依据**（`SlotResolver` 按同一份字段定义取值）。

三个 schema 设计技巧，值得逐条讲：

**（1）enum 是运行时占位，不是真实候选**

```json
"entity": {
  "description": "圈选主体实体……取值由运行时按用户权限注入 enum",
  "enum": ["<可圈选实体，按权限注入>"]
}
```

占位符的存在让 schema 文件保持稳定（可评审、可版本管理），真实候选由 `SlotExtractor.injectEnums` 在运行时覆盖。**schema 描述"形状"，运行时不改变"形状"，只填"内容"**。

**（2）核心槽绝不进顶层 `required`，用 `anyOf` 开两条合法路径**

```json
"anyOf": [
  { "description": "正常路径：给出实体与圈选条件。", "required": ["entity", "condition_filter"] },
  { "description": "澄清路径：信息不足时仅给出 clarification_needed。", "required": ["clarification_needed"] }
]
```

如果 `entity` 在顶层 required，模型为了"满足 JSON Schema"就会编一个实体出来。把"我不知道"变成**合法的 schema 分支**，模型才有诚实的出口。这是 structured output 里最容易被忽略的一点：**约束设计要包含弃权通道**。

**（3）`additionalProperties: false` + 条件树递归引用**

`condition_node` 用 `anyOf` 指向 `condition_leaf` / `condition_group`，`condition_group` 的 `and`/`or` 又递归引用 `condition_node`。schema 层面允许任意深度，**工程层面用解析器收紧到两层**（见 4.4.3）——"schema 表达上限，代码决定下限"。

### 4.2 SlotExtract：enum 注入 + 低温结构化输出

#### 4.2.1 注入点：按意图分支，GROUP_CREATE 注入 4 处

```java
// router/SlotExtractor.java
private void injectGroupCreateEnums(ObjectNode root, String userMessage, UserContext ctx) {
    setEnum(root, "/properties/entity", entityNames(ctx));                 // ① 圈选实体
    setEnum(root, "/properties/segments/items", groupNames(ctx));          // ② 已有人群
    setEnum(root, "/definitions/condition_leaf/properties/label", labelNames); // ③ 标签
    setEnum(root, "/definitions/condition_leaf/properties/operator", ALL_OPERATORS); // ④ 算子
}
```

其他意图同样按"槽位需要什么候选"精准注入：

| 意图 | 注入点 |
|---|---|
| `GROUP_EXECUTE` | `/properties/group` |
| `GROUP_ANALYZE` | `/properties/group`、`/properties/compare_groups/items`、`/properties/labels/items` |
| `GROUP_EXPORT` | `/properties/group`、`/properties/datasource` |
| `LABEL_CREATE` | `/properties/entity`、`/properties/dataset` |

**为什么不用全量候选？** 成本与干扰。标签数量上百时，全量注入既烧 token，又会让模型在长候选里迷失。所以按**用户消息关键词做相关性召回**：

```java
// SemanticCatalog.recallLabels：完全相等 > 前缀匹配 > 包含匹配
if (name.equals(kw))                 exact.add(l);
else if (name.startsWith(kw) || kw.contains(name)) prefix.add(l);
else if (name.contains(kw))          contains.add(l);
// 返回 exact + prefix + contains 截断 Top-N
```

上限是硬的：实体 20 / 标签 30 / 人群 20 / 数据源 20 / 数据集 20，另有资源安全阀（标签累计 500、数据集累计 200 即停止加载）——防止超大目录把一次对话变成全表扫描。

#### 4.2.2 提示词：5 条硬约束，核心是"禁止臆造"

GROUP_CREATE 的提示词（其他意图复用通用模板 + 各自专属规则）：

```text
1. entity/label/operator/segments 只能从各自 enum 中选合法值；enum 为空或没有合适值时，
   不要臆造，改用 clarification_needed 说明还需要用户澄清什么。
2. 每个叶子条件必须给 label 与 operator；除 is_null/is_not_null 外必须给 values。
3. values 统一字符串；数值用规范十进制（如 "1000"，禁止 "1千"、"+42"）。
4. 信息不足以确定合法条件时，只输出 {"clarification_needed":"..."}。
```

注意第 1 条和第 4 条是**同一条设计的两个面**：enum 收窄选择空间，`clarification_needed` 提供合法逃生门。少了任何一个，模型都会倾向于"编一个看起来合理的"。

调用参数：`temperature(0.0)`、`maxTokens(1000)`、空工具。抽取与分类共用 `dashScopeChatModel`（**不带 thinking** 的 Bean），对话 Agent 用 `dashScopeThinkingModel`——**结构化输出和对话生成用不同模型配置**，避免思考模式拖慢抽取延迟、干扰 JSON 结构。

#### 4.2.3 容错：`repairBrackets` 为什么比"重试"更划算

LLM 即使在 `temperature=0` 下也不是可靠的 JSON 生成器，典型畸形是截断和多吐闭括号：

```text
{...,[{...},{...]]}}     // 叶节点缺 }，多了一个 ]
{...,[{...},{...}]       // 外层缺 }
```

`repairBrackets` 是一个**逐字符状态机 + 括号栈**：

```java
// router/SlotExtractor.java（简化）
for (每个字符 c) {
    if (inString) { ...处理转义与字符串结束... continue; }   // 字符串里的括号不参与匹配
    if (c == '{' || c == '[') stack.push(c);
    else if (c == '}' || c == ']') {
        while (!stack.isEmpty() && !matches(stack.peek(), c)) {
            out.append(closerFor(stack.pop()));   // 栈顶不匹配 = 中间缺闭括号 → 先补齐
        }
        if (stack.isEmpty()) continue;            // 根层孤立闭括号 → 丢弃
        stack.pop(); out.append(c);
    }
}
if (inString) out.append('"');
while (!stack.isEmpty()) out.append(closerFor(stack.pop()));  // 补齐剩余
```

三个关键细节：

- **识别字符串与转义**：否则 `{"label":"A}B"}` 里的 `}` 会把栈搞乱；
- **"补"而不是"丢"**：栈顶不匹配时先补闭括号再重新匹配，能救回"中间少一层"的情况；
- **根层孤立闭括号直接丢弃**：这是 `]]` 这类多吐字符的唯一正确处理方式。

**为什么修复优于重试？** 一次重试要多烧一轮 token + 一次网络往返，而且低温度下大概率再吐一次同样的畸形；修复是 O(n) 本地计算，能把"整轮降级 ReAct"变成"正常出计划"。失败时日志带 `sessionId` + 原始输出（截断 800 字符），并把 `slot_extract.status=parse_failed` 打进监控日志用于聚合畸形率。

#### 4.2.4 一个必须澄清的认知

enum 注入**不能保证 100% 命中**。用户说"最近 30 天没下单的用户"，而这个标签排在召回 Top-30 之外时，模型会走 `clarification_needed`——这是**设计内行为**，不是 bug。所以解析层仍保留 fuzzy 出口（见 4.3）：模型从 enum 里选是"第一道"，`SemanticCatalog.matchLabel` 允许 enum 外的口语名再匹配一次是"第二道"。

### 4.3 SemanticCatalog：确定性解析的底座

这个类是整个流水线的"字典 + 校验器"，所有方法都在 `AgentUserContextSupport.runAs(ctx, ...)` 内执行——**复用平台 Service 的权限与归属语义**，保证"注入候选"与"解析校验"口径完全一致（否则会出现"能被注入但解析不到"的鬼故事）。

#### 4.3.1 三级降级匹配

```java
// SemanticCatalog.matchLabel（entity / group / datasource / dataset / analyzableLabel 同构）
for (Label l : pool) if (key.equalsIgnoreCase(l.getLabelId())) return singletonList(l); // ① ID 精确，唯一
for (Label l : pool) if (name.equals(lower)) exact.add(l);                            // ② 名称精确
for (Label l : pool) if (name.contains(lower) || lower.contains(name)) fuzzy.add(l);  // ③ 模糊包含
return !exact.isEmpty() ? exact : fuzzy;
```

设计要点：

- **ID 优先**：如果模型直接给出 ID（多轮对话里用户回填过候选，前端回填的是 `id`），跳过所有模糊逻辑，零歧义；
- **精确优先于模糊**：避免"高价值用户"和"高价值用户_旧"同时命中时排序不稳定；
- **返回 0/1/多，由调用方决策**：`SlotResolver` 用"0 → INVALID、1 → RESOLVED、多 → AMBIGUOUS"三态处理，**匹配逻辑本身不做业务判断**。

#### 4.3.2 算子归一：把口语收敛到 12 个标准算子

```java
putAliases(m, "eq",  "=", "==", "等于", "is", "相等");
putAliases(m, "gte", ">=", "≥", "大于等于", "不小于", "至少", "不低于");
putAliases(m, "lte", "<=", "≤", "小于等于", "不大于", "至多", "不超过", "不高于");
putAliases(m, "is_null", "为空", "空", "null", "isnull", "没填", "未填写");
// ……共 12 组
```

`normalizeOperator` 先 `trim + toLowerCase + 去空白`，再查标准集合，再查别名表，查不到返回 `null`（由调用方判 INVALID 并给出合法算子候选）。

**这一步是"自然语言 → 可执行 DSL"的关键收口**。模型输出 `≥`、`大于等于`、`至少`、`gte`，最终都归一成 `gte`，平台引擎只认一种。

#### 4.3.3 类型 × 算子矩阵：在结构层拦截非法组合

```java
if (dataType == DATA_TYPE_TEXT)   return TEXT_OPERATORS;      // eq/ne/contains/not_contains/is_null/is_not_null
if (dataType == DATA_TYPE_NUMBER) return NUM_DATE_OPERATORS;  // eq/ne/gt/gte/lt/lte/in/not_in
if (dataType == DATA_TYPE_DATE)   return NUM_DATE_OPERATORS;
```

`isValidOperator(op, dataType)` 在解析期拦截"文本标签用 gt"这类组合。**为什么必须在这里拦？**因为模型可能从 `ALL_OPERATORS`（抽取期未知标签类型，注入全集）里选一个合法算子，但它对当前标签非法——抽取期的 enum 只能保证"算子本身合法"，类型匹配只能在拿到真实标签后判断。

这是一条重要的架构分层：**抽取期做"粗筛"（全集），解析期做"精筛"（类型子集）**。

### 4.4 SlotResolve：把"自然值"变成"可执行值"

`SlotResolver` 是整个系统最长的一个类（~1000 行），因为五个意图的解析分支都写在这里。核心是 GROUP_CREATE 的条件树。

#### 4.4.1 解析顺序：entity 必须先解析

```java
public IntentResult resolveGroupCreate(JsonNode rawSlots, UserContext ctx) {
    IntentResult escape = clarifyEscape(...);        // 0. 澄清逃逸（见 4.4.4）
    if (escape != null) return escape;

    ResolveCtx rc = new ResolveCtx(ctx);
    String entityIdentifierId = resolveEntity(text(rawSlots, "entity"), rc);  // 1. 实体先定"命名空间"
    rc.entityIdentifierId = entityIdentifierId;
    // 2. 人群名/描述（自由文本，原样保留）
    // 3. 条件树递归解析（标签解析依赖 entityIdentifierId）
    // 4. segments（已有人群二次圈选）
    boolean needClarify = rc.needClarify() || entityIdentifierId == null || rc.tree.isEmpty();
}
```

**为什么 entity 必须最先？** 因为标签是按实体标识隔离的——同一个"近30天活跃"在 user 实体和 device 实体下是两个不同的 label_id。先把命名空间定死，后续所有标签匹配才是唯一的。

#### 4.4.2 递归树：三步解析一个叶子

```java
private ConditionNode resolveLeaf(JsonNode leaf, ResolveCtx rc, String path) {
    // ① 标签：名称 → 真实 label_id + 数据类型
    List<Label> labelHits = semanticCatalog.matchLabel(labelRaw, rc.entityIdentifierId, rc.ctx);
    if (labelHits.isEmpty()) { rc.invalid(path + ".label", "未找到标签「" + labelRaw + "」…", labelCandidates(...)); return null; }
    if (labelHits.size() > 1) { rc.ambiguous(path + ".label", "匹配到多个…", candidatesFromLabels(labelHits)); return null; }

    // ② 算子：别名归一 → 类型校验
    String op = semanticCatalog.normalizeOperator(opRaw);
    if (op == null) { rc.invalid(path + ".operator", "不支持的操作符…", opCandidates(dataType)); return null; }
    if (!semanticCatalog.isValidOperator(op, dataType)) { rc.invalid(path + ".operator", "该标签不支持此算子…"); return null; }

    // ③ 取值：判空算子跳过；数值/日期做正则强转
    if (!semanticCatalog.isNullaryOperator(op)) {
        for (String v : rawValues) {
            String coerced = coerceValue(v, dataType, rc, path + ".values");
            if (coerced == null) return null;
            values.add(coerced);
        }
    }
    return ConditionNode.leaf(labelId, labelName, op, values);
}
```

`coerceValue` 的两个正则：

```java
// 数值：允许前导 +，但必须规范十进制
String normalized = v.startsWith("+") ? v.substring(1) : v;
if (!normalized.matches("-?\\d+(\\.\\d+)?")) → INVALID("必须是规范数字（如 1000、3.5）")
// 时间：宽松但可识别
if (!v.matches("\\d{4}([-/]\\d{1,2}([-/]\\d{1,2})?)?.*")) → INVALID("需为日期格式（如 2024-01-01）")
```

**为什么用"强转/校验"而不是"静默接受"？** 因为值最终会拼进 ClickHouse SQL 的 WHERE 条件。`1千` 这种值一旦放过去，要么 SQL 报错（用户困惑），要么被数据库隐式转换成一个错误的值（更糟：静默算错人群）。**在边界处失败，好过在数据库里失败。**

#### 4.4.3 结构硬限制：schema 允许任意深，代码只放两层

```java
// resolveGroup
if (hasAnd && hasOr) rc.invalid(path, "同一分组不能同时包含 and 与 or，请拆成两个独立条件", ...);
for (child : children) {
    if (child.has("and") || child.has("or")) {
        rc.invalid(cpath, "暂不支持超过两层的嵌套条件（分组内不能再嵌套分组），请简化为最多两层", ...);
        continue;
    }
    children.add(resolveLeaf(child, ...));
}
```

**原因在平台侧，不在 AI 侧**：平台的规则模型是固定层级（`GroupRule → RuleExpression → RuleGroup → Rule → RuleFilterExpression → RuleFilterGroup → RuleFilter`，代码注释口径为"固定 5 层"），不支持任意深度的 AST。

所以做了一次**能力降级映射**：

```text
AI 条件树（递归）        平台规则模型（固定层级）
────────────────────────────────────────────────────────
顶层数组（隐式 AND）  →  RuleExpression(logic=AND)
  ├─ leaf             →  RuleGroup(AND) → Rule → … → RuleFilter
  └─ group(and/or)    →  RuleGroup(logic=AND/OR) → 多个 Rule
```

`GroupTools.buildNestedRule` 是这条映射的唯一实现，遇到第三层直接抛 `IllegalArgumentException`。**产品上表现为"澄清时提示简化为两层"，而不是运行到执行器才炸**——因为 `SlotResolver` 在解析期就判了 INVALID。

面试点：这是"**不要为了炫技做无限嵌套**"的典型案例。AI 侧做得到，平台侧执行不了，那就把约束前移到解析期，用自然语言告诉用户怎么改。

#### 4.4.4 批量澄清：一次问完，而不是挤牙膏

`ResolveCtx` 是解析期的"状态收集器"：

```java
private static class ResolveCtx {
    final UserContext ctx;
    String entityIdentifierId;
    final List<ConditionNode> tree = new ArrayList<>();
    final List<Clarification> clarifications = new ArrayList<>();
    final Map<String, SlotState> slotStates = new LinkedHashMap<>();

    void resolved(String path)  { slotStates.put(path, SlotState.RESOLVED); }
    void missing(String path, String question, List<Candidate> candidates)   { add(path, MISSING, ...); }
    void ambiguous(String path, String question, List<Candidate> candidates) { add(path, AMBIGUOUS, ...); }
    void invalid(String path, String question, List<Candidate> candidates)   { add(path, INVALID, ...); }

    boolean needClarify() { return !clarifications.isEmpty(); }
}
```

三个设计决定：

1. **收集而非短路**：一个叶子解析失败不影响其它叶子继续解析，最终把所有问题一次性返回。用户看到的是"请补充 1. 圈选实体 2. 「活跃度」的取值"，而不是来回五轮。
2. **三态区分**：`MISSING`（没说）、`AMBIGUOUS`（说了但有歧义）、`INVALID`（说了但不合法）。三态的候选列表不同——MISSING 给全集候选，AMBIGUOUS 给命中集，INVALID 给"合法子集"（比如非法算子时给该类型的合法算子）。
3. **候选上限 15**：`CANDIDATE_LIMIT = 15`，前端展示时再截断到 8 个 + "等"（`buildClarifyText`），避免一次甩出上百个候选把用户淹了。

**澄清逃逸的两条入口**（`clarifyEscape`）：

```java
if (rawSlots == null || rawSlots.isNull()) {
    // 模型啥也没抽出来 → 意图专属引导语（"为了准确完成人群圈选，请补充以下信息："）
    return needClarify(true) + slotPath="raw_slots" + SlotState.MISSING;
}
String clarifyText = text(rawSlots, "clarification_needed");
if (StringUtils.isNotBlank(clarifyText)) {
    // 模型主动说"我需要澄清" → 原话短路，不再做任何解析
    return needClarify(true) + clarificationText=clarifyText;
}
```

注意这里的**短路语义**：模型一旦给了 `clarification_needed`，解析器直接采用它的原话，不再尝试部分解析。原因：模型说"信息不足"时，它给的 `condition_filter` 往往是半成品，部分解析出来的规则比不解析更危险（用户以为系统理解了）。

#### 4.4.5 澄清就是"流结束"

```java
if (resolved.isNeedClarify()) {
    return clarifyFlux(resolved);   // 只发一个 CustomEvent，不下发 plan_preview
}
```

`clarifyFlux` 只 `Flux.just(CustomEvent("clarify", {text, clarifications}))`，流立刻结束。**不会"边问边猜"**——这是确定性的另一个体现：本轮要么产出计划，要么产出问题，不存在"给了计划但其实还缺东西"的中间态。

前端收到后渲染成澄清卡片，候选可点，点击回填到输入框（`pickClarifyCandidate`），用户补充后整轮重跑（`rawSlots` → `resolvedSlots` 重算）。**没有"槽位增量合并"的复杂状态**——这是刻意的简化：多轮槽位拼接需要处理"用户改主意"、"补充信息与已有信息冲突"等一堆边界，而重跑一轮的成本只是多一次模型调用。

### 4.5 计划生成：预览即契约

#### 4.5.1 五分支，只有 GROUP_CREATE 做 dry-run

```java
public ExecutionPlan buildPlan(String planId, IntentType intent, Map<String, Object> resolvedSlots, UserContext ctx) {
    switch (type) {
        case GROUP_EXECUTE: return buildGroupExecutePlan(...);
        case GROUP_ANALYZE: return buildGroupAnalyzePlan(...);
        case GROUP_EXPORT:  return buildGroupExportPlan(...);
        case LABEL_CREATE:  return buildLabelCreatePlan(...);
        case GROUP_CREATE:
        default:            return buildGroupCreatePlan(...);
    }
}
```

只有 GROUP_CREATE 做预估，因为它有"规模"这个决策变量——用户批不批，很大程度取决于"多少人"：

```java
try {
    GroupRule rule = groupTools.buildNestedRule(conds);
    estimated = AgentUserContextSupport.runAs(ctx, () -> groupService.estimateGroupCount(rule));
} catch (Exception e) {
    warnings.add("预估人数暂不可用：" + e.getMessage());   // 不阻断
}
```

**为什么预估失败不阻断？** 预估是"辅助决策信息"，不是"执行前提"。预估服务抖动就把整轮圈选卡住，反而降低可用性。失败降级为一条 warning，用户仍然可以基于条件本身判断。

#### 4.5.2 名称回写：预览即契约

```java
if (StringUtils.isBlank(groupName)) {
    groupName = "AI人群_" + new SimpleDateFormat("yyyyMMddHHmmss").format(new Date());
    autoName = true;
}
rs.put("group_name", groupName);   // ← 关键：回写 resolvedSlots
```

`resolvedSlots` 是要持久化到 `task_state` 的那份数据，`DeterministicExecutor` 执行时读的就是它。**自动命名如果不回写，就会出现"卡片上叫 A、落库叫 B"**——用户批准的是他看到的东西，执行必须严格照此。同样的回写逻辑在 `analysis_name`、`export_name` 上重复了三次，这不是冗余，是**同一条不变量在三个意图上的落地**。

#### 4.5.3 warnings：把"系统的将就"翻译成"用户的风险提示"

当前实现里 warnings 有四类：

| warning | 触发条件 | 用户价值 |
|---|---|---|
| 预估人数为 0 | `estimated == 0` | 条件可能过严，批之前先看一眼 |
| 已自动命名 | 用户没给名字 | 知道这个名字不是自己要的，可以改 |
| segments 仅展示不合并 | 用了已有人群叠加 | **如实告知能力边界**，避免用户以为叠加生效了 |
| 投递为敏感写 / 已选立即执行 | GROUP_EXPORT | 提前说明影响面 |

第 3 条特别值得讲：`segments`（已有人群二次圈选）当前只展示不合并，这是一个**已知未完成的能力**。与其藏着，不如在计划卡片上明写"执行时暂不合并"。**AI 产品最贵的成本是信任，一次"以为生效了其实没生效"就够毁掉它。**

#### 4.5.4 幂等键：规范化后哈希

```java
public static String idempotencyKey(String intent, Map<String, Object> resolvedSlots, String userId) {
    Map<String, Object> canonical = resolvedSlots == null ? new TreeMap<>() : new TreeMap<>(resolvedSlots);
    String raw = intent + "|" + JSONUtils.toJsonString(canonical) + "|" + userId;
    return sha256Hex(raw);
}
```

- **为什么用 `resolvedSlots` 而不是原始消息？** 原始消息是"高价值女性用户"，同义表述有无数种，哈希永远不同，起不到去重作用；`resolvedSlots` 是语义归一后的最小执行参数，同一份计划得到同一个 key。
- **为什么套 `TreeMap`？** JSON 序列化依赖 Map 的迭代顺序，`LinkedHashMap` 的插入序不同会导致同一个逻辑内容算出不同哈希。`TreeMap` 固定键序，保证规范化。
- **一个诚实的局限**：`buildPlan` 里做了自动命名回写（带时间戳），而幂等键是在 `buildPlan` **之后**算的，所以"同一个意图分两轮说"会得到不同 key。也就是说，**幂等键的语义是"同一份已解析计划不可重复执行"，不是"用户意图级去重"**。后者需要业务层唯一约束（人群名唯一）来兜。这个边界要在面试里主动说清楚，否则被追问"两次对话说同一件事会不会创建两个"时会很被动。

### 4.6 降级路径的风险边界（主动交代）

`writeIntentSlotFlow` 里三处 `catch` 都回退 `profileReActAgent`：

```java
catch (Exception e) {
    log.warn("{} 槽位流水线异常，回退主 ReAct: sessionId={}, err={}", type, sessionId, e.getMessage());
    return profileReActAgent.streamEvents(snapshot, runtimeContext);
}
```

而 `profileReActAgent` 的 Toolkit 是**全工具**（`semanticTools + labelTools + groupTools + groupAnalysisTools + exportTools`），包含 `create_group`、`create_export` 等写工具。

也就是说：**槽位流水线故障时，理论上存在模型直接调写工具、绕过审批的路径。**当前靠三层兜底：

1. 系统提示词强约束："写操作……在执行前必须向用户清晰复述将要创建/执行的内容并取得确认"；
2. 平台 Service 层的权限与归属校验（`runAs` 内执行，越权直接失败）；
3. 写工具自身的参数校验（如 `buildRule` 校验 `operators.size() == labelIds.size()`）。

但这三层都是"软约束"，不是结构性保证。**如果重做，我会让 `profileReActAgent` 在 live 路由开启时只注册只读工具，写意图一律不允许降级到 ReAct，而是降级为"请重试/转人工"**。这是我认为当前架构最应该修的一个洞，面试时主动讲比被问出来好。

---

## 5. 第三段：人类审批 + 确定性执行

### 5.1 为什么审批必须是独立 REST

```java
// controller/AgentPlanController.java
@PostMapping("/plan/approve")
public Response<PlanResultVO> approve(@RequestBody PlanApproveRequest request) { ... }
```

四个理由：

1. **SSE 是"一次生成的流"，审批是"一次事务"**。用户可能在计划卡片出现后 10 分钟才点批准，那时 SSE 早就 `complete` 了。
2. **可重试**。REST 请求失败，前端可以重发；SSE 流失败只能重开对话。
3. **可幂等**。独立请求才能做"同一 planId 重复提交返回同一结果"。
4. **可鉴权**。走全局认证拦截器 + 计划归属校验，不需要在流里再做一次身份传递。

前端与之对应的是 `PlanResult` 用 **snake_case**（Spring 全局序列化），而 SSE 事件用 **camelCase**（`JSONUtils` 直出）。这个不一致是真实存在的坑，见第 8 节。

### 5.2 执行顺序：四步，顺序不可换

```java
private PlanResultVO approveAndExecute(AgentTaskState state, UserContext ctx) {
    // ① 守卫：配额校验，在 CAS 之前
    String blocked = guardrails.checkWriteQuota(state.getUserId(), state.getIntent());
    if (blocked != null) { recordTrace(state, "blocked", TRACE_OK); return failed(blocked); /* 计划仍 pending */ }

    // ② 抢占执行权：CAS pending→approved
    int rows = agentTaskStateMapper.compareAndSetStatus(planId, PENDING, APPROVED);
    if (rows == 0) return currentResult(planId, "该计划已处理，无需重复审批");   // 双击/并发

    // ③ 幂等去重：同键同用户已执行过 → 复用历史结果
    List<AgentTaskState> executed = mapper.selectExecutedByIdempotencyKey(state.getIdempotencyKey(), state.getUserId());
    if (!executed.isEmpty()) { ...; return dedup; }

    // ④ 确定性执行
    PlanResultVO result = deterministicExecutor.execute(state, ctx);
    mapper.updateResult(planId, result.isSuccess() ? EXECUTED : FAILED, json(result));
    ...
}
```

**为什么①在②之前？** 如果先 CAS 再查配额，被拦截的计划会卡在 `approved` 这个中间态——既没执行，也不能再审批（CAS 的 `from` 是 `pending`）。要么写补偿逻辑回滚，要么用户永久卡死。放在 CAS 前，拦截就是"什么都没发生"，计划仍 `pending`，配额恢复后重新点批准即可。**可恢复性优先于逻辑紧凑。**

**为什么②在③之前？** 幂等查询不是原子操作。两个并发请求如果都先查"是否执行过"，会同时得到"没有"，然后都去执行——双写。CAS 是唯一的临界区抢占点：拿到执行权的人才有资格去做幂等查询。等价于"**先抢锁，再查缓存**"。

### 5.3 CAS 的原理：靠 SQL 行锁 + 影响行数

```xml
<!-- mybatis/mapper/AgentTaskStateMapper.xml -->
<update id="compareAndSetStatus">
  update profile_agent_task_state
  set status = #{to}
  where plan_id = #{planId} and status = #{from}
</update>
```

InnoDB 执行这条 UPDATE 时会对 `plan_id` 唯一索引加行锁，并返回**实际影响行数**：

- 第一个请求：`status='pending'` 匹配，更新成功，`rows=1` → 拿到执行权；
- 第二个并发请求：等锁释放后重新读，`status` 已是 `approved`，WHERE 不匹配，`rows=0` → 走幂等返回。

不需要分布式锁、不需要 `synchronized`，**数据库本身就是串行化点**。这在单机多线程、多机集群下都成立。

`rows == 0` 时调 `currentResult` 读当前终态并 `setDeduped(true)`，前端卡片上会显示一个「幂等命中」标签——用户双击两次，看到的是同一个结果，而不是报错。

### 5.4 幂等去重：数据库层的第二道锁

CAS 防的是"同一 planId 并发"，幂等键防的是"**不同 planId、同一份内容**"——比如用户在两轮对话里说了同样的话，生成两个 planId，但 `resolvedSlots` 完全一致。

```xml
<select id="selectExecutedByIdempotencyKey">
  select ... from profile_agent_task_state
  where idempotency_key = #{idempotencyKey} and user_id = #{userId} and status = 'executed'
  order by id desc
</select>
```

命中后 `reusePriorResult` 把历史结果的 `planId` 改写成当前 planId，`deduped=true`，当前计划也标成 `executed`（**终态一致，避免留下 pending 僵尸**）。

注意 `user_id` 也进了查询条件——不同用户即使参数完全一样，也应该各创建一份（人群归属不同）。这也是 `idempotencyKey` 把 `userId` 拼进哈希的原因。

### 5.5 归属校验：跨用户按"不存在"处理

```java
AgentTaskState state = agentTaskStateMapper.selectByPlanId(planId);
if (state == null || !StringUtils.equals(state.getUserId(), userId)) {
    return failed("计划不存在或无权操作");
}
```

**为什么返回"不存在"而不是"无权"？** 防止 planId 枚举探测——如果"无权"和"不存在"返回不同文案，攻击者可以遍历 planId 判断哪些计划真实存在。同样的模式在 `AgentSessionService.isOwned` 里也用了一次（跨用户 sessionId 直接换发新会话，而不是报错）。

### 5.6 DeterministicExecutor：零 LLM 的落库层

```java
public PlanResultVO execute(AgentTaskState state, UserContext ctx) {
    switch (intent) {
        case GROUP_CREATE:  return executeGroupCreate(state, ctx);
        case GROUP_EXECUTE: return executeGroupExecute(state, ctx);
        case GROUP_ANALYZE: return executeGroupAnalyze(state, ctx);
        case GROUP_EXPORT:  return executeGroupExport(state, ctx);
        case LABEL_CREATE:  return executeLabelCreate(state, ctx);
        default:            return failed("暂不支持该意图的确定性执行");
    }
}
```

每个分支都是同一个模式：**解析 `resolved_slots` → 参数存在性校验 → `runAs(ctx, () -> service.xxx(...))` → 组装结果**。

```java
GroupRule rule = groupTools.buildNestedRule(conditions);   // 规则树 → 平台模型
GroupRequest request = new GroupRequest();
request.setGroupName(groupName);
request.setGroupType(GroupType.RULE.getCode());
request.setEntityIdentifierId(entityId);
request.setGroupRule(rule);
request.setOwner(ctx.getUser().getUserId());               // 归属显式设置
int rows = AgentUserContextSupport.runAs(ctx, () -> groupService.create(group));
```

四个要点：

1. **不信任 `resolved_slots` 一定完整**：`entityId`、`groupName`、`condition_filter` 都有空值校验，缺一个就 `failed` 并给出人话原因。因为 `resolved_slots` 是持久化数据，可能被历史版本写脏。
2. **`runAs` 是必须的**：审批请求跑在 Tomcat 线程，`UserContextHolder` 有值；但 `DeterministicExecutor` 也可能被定时任务调用，统一用 `runAs` 包裹能保证 ThreadLocal 语义一致。
3. **`owner` 显式设置**：不用"从上下文推断"，避免上下文缺失时创建出无主人群。
4. **GROUP_EXPORT 的二段执行语义**：

```java
// exec/DeterministicExecutor.java（GROUP_EXPORT）
ExportDTO dto = AgentUserContextSupport.runAs(ctx, () -> exportService.create(request));
String exportId = dto.getExportId();
if (executeNow) {
    try {
        AgentUserContextSupport.runAs(ctx,
                () -> taskExecutionService.executeByRelatedId(exportId, TriggerMode.MANUAL));
    } catch (Exception te) {
        // 关键：任务已创建，触发失败不回滚、不重试创建
        return fail(planId, INTENT_GROUP_EXPORT, "投递任务已创建（exportId=" + exportId
                + "）但触发执行失败：" + te.getMessage() + "。可在投递管理页手动执行，勿重复创建。");
    }
}
```

**为什么触发失败不回滚、不重试创建？** 创建和触发是两个独立事务，创建已成功落库。如果这时候返回失败并让用户重点一次，会创建出两份投递任务（幂等键只覆盖"计划"，不覆盖"平台侧任务"）。所以文案必须明确告诉用户"任务已创建、别重复建、去列表里手动触发"——**错误信息要可行动**。

### 5.7 审计解耦：业务结果 ≠ 系统健康

```java
private static final String TRACE_OK = "ok";
private static final String TRACE_ERROR = "error";

// 用户拒绝 → ok（正常业务结果）
recordTrace(state, "rejected", TRACE_OK);
// 配额拦截 → ok（正常业务结果）
recordTrace(state, "blocked", TRACE_OK);
// 执行真失败 → error
recordTrace(state, "approved", result.isSuccess() ? TRACE_OK : TRACE_ERROR);
```

这个解耦解决了一个很实际的指标问题：如果 `rejected` 和 `blocked` 都记 `error`，`errorRate` 会被正常业务行为顶到 20%+，告警天天响，真故障反而被淹没。**"异常"和"非预期"是两回事**——用户拒绝计划是产品设计内的路径，系统健康度不该为它背锅。

### 5.8 前端审批状态机

```ts
// views/agent/index.vue
async function handleApprovePlan(msg: ChatMsg, approved: boolean) {
  const planId = msg.plan?.planId
  if (!planId || msg.planStatus === 'approving') return   // ① 防连点
  msg.planStatus = 'approving'                            // ② 进入中间态
  try {
    const res = await approvePlan(planId, approved, sessionId.value || undefined)
    const result = res.data.data
    msg.planResult = result
    const status = result?.status
    msg.planStatus = status === 'executed' ? 'executed'
                   : status === 'rejected' ? 'rejected' : 'failed'   // ③ 终态映射
    if (result?.success) ElMessage.success(result.message)
    else if (msg.planStatus === 'rejected') ElMessage.info(result.message)
    else ElMessage.error(result.message)
  } catch {
    msg.planStatus = 'pending'   // ④ 网络异常回退，允许重试
  }
}
```

四个细节：

1. **`approving` 中间态**：按钮置 `loading + disabled`，并在函数入口再判一次。前端防连点只是体验优化，**真正的幂等在后端 CAS**（双保险）。
2. **终态映射用白名单**：`executed/rejected` 之外一律 `failed`，避免后端新增状态时前端误显示成成功。
3. **异常回退 `pending`**：网络抖动不该让用户失去审批入口。回退后重试是安全的——因为后端幂等。
4. **`deduped` 标签**：`PlanResultVO.deduped` 为 true 时卡片显示「幂等命中」，让用户知道"这次没重复创建"。

`applyEvent` 里 `plan_preview` 的处理也值得一看：

```ts
case 'plan_preview':
  if (ev.text) bot.content = ev.text      // 摘要进气泡正文（会被后端落盘）
  if (ev.plan) { bot.plan = ev.plan; bot.planStatus = 'pending' }   // 卡片数据只在内存
  break
```

**这里有一个真实局限**：`plan` 只存在前端内存，刷新页面后历史回放只有文字摘要，审批卡片无法恢复（`HistoryTurnVO` 没有 plan 字段）。用户如果关了页面再回来，只能重新发起一轮对话。这是 Roadmap 里的「审批卡片持久化/重放」。

---

## 6. 四道闸门：失败模式 → 拦截点

面试时用一个表格收口，体现"系统性防御"而不是"堆策略"：

| # | 闸门 | 拦什么 | 实现位置 | 失败表现 |
|---|---|---|---|---|
| 1 | 结构 | 输出不是合法 JSON / 字段类型错 / 枚举外值 | `*.slots.json` + `repairBrackets` | 修复 → 仍失败则 `clarification_needed` 或回退 |
| 2 | 语义 | 标签/人群/数据源不存在、重名、算子与类型不匹配、取值非法 | `SemanticCatalog` + `SlotResolver` | 批量澄清（带候选） |
| 3 | 人类 | 操作本身不该做 / 条件理解错了 / 影响面太大 | `ExecutionPlan` + `plan_preview` 卡片 + dry-run 预估 | 用户点「取消」→ `rejected`，零副作用 |
| 4 | 执行 | 并发双审批、重复提交、超额、越权、落库失败 | `Guardrails` + CAS + 幂等键 + 归属校验 + `DeterministicExecutor` | 幂等返回 / 配额保持 pending / failed 带可行动文案 |

**四道闸门的分工逻辑**：1 和 2 是"机器能判的错，机器判"；3 是"机器判不了该不该做，交给人"；4 是"人已经决定了，保证只做一次、做对"。

---

## 7. 可观测与评测

### 7.1 一条 trace 串起五个阶段

`profile_agent_trace.phase`：

| phase | 写入点 | 关键字段 | 用途 |
|---|---|---|---|
| `shadow` | `IntentRouter.classifyShadowAsync` | intent / confidence / latency | 灰度期抽检分类准确率 |
| `live` | `IntentRouter.classifyLive` | intent / confidence / latency | 线上意图分布 |
| `slot` | `ProfileAgentService.recordSlotTrace` | raw_slots / resolved_slots / status=ok\|clarify | 解析失败与澄清率归因 |
| `plan` | `recordPlanTrace` | plan JSON | 计划内容审计 |
| `approve` | `AgentPlanService.recordTrace` | approval=approved\|rejected\|blocked / status | 审批行为审计 |

`raw_slots` 与 `resolved_slots` 双留痕是最有价值的一条：出问题时能直接对比"模型说了什么"和"我们解析成了什么"，一眼定位是抽取错还是解析错。

### 7.2 四个在线指标（口径必须写死）

```java
// observability/AgentMetricsService.java
fallbackRate        = FALLBACK / phase=live 总数
clarifyRate         = phase=slot 且 status=clarify / phase=slot 总数
errorRate           = 全阶段 status=error / 全阶段总数
approvalRejectRate  = rejected / (executed + rejected + failed)
```

四个指标的解读方式（面试可展开）：

- `fallbackRate` 升高 → 意图覆盖面不够，或分类提示词退化；
- `clarifyRate` 升高 → 两个可能：候选召回不够（用户说的标签不在 Top-N），或用户表达确实模糊。**要结合 `slot` trace 的 `clarifications[].slotPath` 分布看**，如果集中在 `label` 就是召回问题；
- `errorRate` → 只反映真实故障（因为拒绝了业务态解耦）；
- `approvalRejectRate` → **这是产品指标不是技术指标**。它高说明"AI 理解的和用户想要的不一致"，是最直接的质量信号，比任何离线准确率都真实。

### 7.3 离线评测：26 条 golden + 严格解析

`IntentEvalService` 加载 `agent/eval/intent-golden.json`，逐条调 `intentRouter.classify`（**纯分类，不写 trace、不产生副作用**），产出总体准确率 + 逐意图准确率 + 错分样本。

一个细节值得讲：

```java
// 严格解析期望意图，不复用 fromCode
private IntentType parseExpected(String raw) {
    for (IntentType type : IntentType.values()) {
        if (type.name().equals(raw.trim().toUpperCase())) return type;
    }
    return null;   // 非法 → 调用方跳过并告警
}
```

如果复用 `IntentType.fromCode`，评测集里手误写的 `GROUP_CREAT` 会被静默降级成 `FALLBACK`，于是"期望 FALLBACK"被污染，准确率虚高。**评测代码的正确性比被测代码更重要**——这是很多团队会忽略的点。

### 7.4 指标口径的两个坑（详见第 8 节）

- `errorRate` 被 `rejected/blocked` 虚高 → 用 TRACE_OK/ERROR 解耦；
- 配额窗口用 `gmt_create` → 改用 `gmt_modified`（`countExecuted` 的 SQL 注释里写明了原因：防止"分散创建 pending + 集中审批"绕过配额）。

---

## 8. 踩坑复盘（现象 → 根因 → 解法 → 可迁移经验）

### 8.1 预览名称 ≠ 落库名称

- **现象**：计划卡片写"高价值女性用户"，审批后落库叫"高价值女性用户_20260101"。
- **根因**：`buildPlan` 里做了自动命名，但只用在预估逻辑，没回写到将要持久化的 `resolvedSlots`。
- **解法**：`rs.put("group_name", groupName)`，让预览与执行共享同一份 `resolved_slots`。
- **经验**：**预览即契约**。凡是"给用户看过的数据"和"实际执行的数据"，必须是同一个对象，不能是两次计算。

### 8.2 双击审批创建了两个人群（并发双审批）

- **现象**：压测时偶发同一计划产生两条业务记录。
- **根因**：早期实现是"查状态 → if pending → 执行"，查与改之间没有原子性。
- **解法**：`compareAndSetStatus` 用 `update ... where status='pending'` + 影响行数判断，把状态机流转交给数据库行锁。
- **经验**：**状态机流转必须用 CAS，不要用"查-判-改"**。这个模式可以平移到任何"一次性任务领取"场景（任务调度、工单接单）。

### 8.3 `errorRate` 长期 20%+，真故障反而没人看

- **现象**：告警天天响，排查发现全是用户点"取消"。
- **根因**：`rejected` / `blocked` 被记成 `status=error`。
- **解法**：引入 TRACE_OK/TRACE_ERROR 两个维度，`approval` 字段表达业务决策，`status` 只表达"这条链路是否异常"。
- **经验**：**审计表的设计要把"业务结果"和"系统健康"分成两个字段**，否则指标体系一定被污染。

### 8.4 配额形同虚设

- **现象**：用户当天执行了 60 次，配额上限 50 却没拦住。
- **根因**：`countExecuted` 按 `gmt_create`（计划创建时间）过滤，但计划可以今天建、明天批，统计窗口与"执行"语义错位；更严重的是可以"先批量建 pending，再集中审批"绕过。
- **解法**：改用 `gmt_modified`（`ON UPDATE CURRENT_TIMESTAMP`，即状态变为 `executed` 的时刻）。
- **经验**：**限流窗口的时间基准必须和"被限的行为"对齐**。用"创建时间"限"执行次数"是典型的语义错配。

### 8.5 模型吐了畸形 JSON，日志只有一句无上下文的堆栈

- **现象**：`JsonParseException: Unexpected close marker ']': expected '}'`，不知道哪个会话、模型原话是什么。
- **根因**：朴素 `indexOf('{')…lastIndexOf('}')` 截取救不回括号错配；解析失败只打 ERROR 堆栈，不带 sessionId 和原始输出。
- **解法**：`repairBrackets` 状态机修复 + 日志带 `sessionId` + 原始输出截断 800 字符 + 监控日志 `parse_failed` 可聚合。
- **经验**：**LLM 结构化输出必须假设会畸形**。"宽容解析 + 修复 + 可观测降级"比"失败重试"更省成本。

### 8.6 工具里取不到 UserContext

- **现象**：Controller 明明已登录，工具方法里 `UserContextHolder.getUserContext()` 抛"未登录"。
- **根因**：SSE 用 `subscribeOn(Schedulers.boundedElastic())` 切线程，`ThreadLocal` 绑在 Tomcat 请求线程上，切线程即丢。
- **解法**：三段式透传——请求线程捕获 → `RuntimeContext.put(UserContext.class, ctx)` → 工具内 `AgentUserContextSupport.runAs` 在 try/finally 里 set/clear。
- **经验**：**`finally` 里的 `clear()` 比 `set()` 更重要**。弹性线程池线程复用，不清理会导致用户身份串号——这是安全事故级别的 bug，不是功能缺陷。

### 8.7 两层嵌套限制"实现得很别扭"

- **现象**：一开始想在 schema 里直接放任意深度递归，结果执行时 `buildNestedRule` 抛异常。
- **根因**：平台规则模型是固定层级，AI 侧的表达能力超过了执行侧。
- **解法**：约束前移到解析期（`resolveGroup` 判第三层直接 INVALID），并用自然语言告诉用户"请简化为最多两层"。
- **经验**：**AI 能力边界要和下游系统能力边界对齐**。做不到的地方，在解析期用自然语言优雅拒绝，好过在执行期抛技术异常。

---

## 9. 边界与 Roadmap（如实交代，面试加分）

| 现状 | 局限 | 下一步 |
|---|---|---|
| 5 个写意图全链路跑通 | `COMPOSITE` 仍走全工具 ReAct，靠提示词自觉 | 做监督者规划分解，拆成多个计划串联 |
| `segments` 支持解析与展示 | 执行时不合并 | 补集合运算（交集/差集） |
| 条件树两层 | 平台规则模型固定层级 | 平台侧支持更深嵌套后放开 |
| 26 条 golden 离线评测 | 语料少、需手动触发 | 扩充语料 + 接入 CI 作为回归门 |
| 计划卡片在前端内存 | 刷新后无法恢复审批入口 | plan 持久化 + 历史接口返回，支持重放 |
| pending 计划无过期 | 关闭页面后计划永久 pending | 加 TTL + 定时清理 + 会话内提示 |
| 计划只读 | 用户想微调（如改人群名）只能重新描述 | 可编辑计划（改名/删条件）后重新校验 |
| 审批是"按意图"静态分级 | 高风险操作和低风险操作同级 | 按影响面动态分级（预估人数 × 目标敏感度） |
| 槽位流水线异常回退全工具 ReAct | 理论上可绕过审批 | live 路由下 `profileReActAgent` 只注册只读工具 |

最后一条是我认为**最该先修**的：一个"确定性"系统里存在一条"不确定"的旁路，是架构上的自我矛盾。修法很清晰——把「能写」和「能降级」解耦，降级路径只给只读能力。

---

## 10. 面试问答（高频追问）

**Q1：为什么不直接用 ReAct + 强提示词？**
三个结构性缺陷靠提示词解决不了：① 工具选择开放导致"过度行动"（问元数据却去建人群）；② 生成空间开放导致 ID 幻觉；③ 写操作没有人类确认点。ReAct 适合"读多写少、错了可重来"的场景，画像圈人是"写一次、影响一批人"的场景，需要结构性保证而不是概率性约束。

**Q2：怎么保证模型不瞎编标签 ID？**
两层：① 事前，把权限内的真实标签名注入 schema 的 `enum`，模型只能从闭集里选；② 事后，`SlotExtractor` 只输出"标签名"，真实 `label_id` 由 `SemanticCatalog.matchLabel` 在 Java 侧解析，模型**从头到尾没有机会输出 ID**。这是"能力剥离"而不是"行为约束"。

**Q3：enum 只注入 Top-30，用户说的标签不在里面怎么办？**
两条路：① 模型被明确要求"enum 里没有就输出 clarification_needed，不要臆造"，于是走澄清，把可点候选给用户；② 如果模型仍给了 enum 外的名字，`SlotResolver` 的 `matchLabel` 会做第二道 fuzzy 匹配（ID 精确 > 名称精确 > 包含）。所以是"闭集优先 + 模糊兜底"，不是纯闭集。

**Q4：为什么 schema 里核心槽不放 `required`？**
因为 `required` 会制造"必须编点什么"的压力。把 `anyOf` 设计成"正常路径（entity + condition_filter）"或"澄清路径（clarification_needed）"两个合法分支，模型才有诚实的出口。**约束设计必须包含弃权通道**，否则约束越强、幻觉越多。

**Q5：一次缺三个槽，你们问三轮吗？**
不。`ResolveCtx` 是收集器而不是短路器：所有叶子都尝试解析，MISSING/AMBIGUOUS/INVALID 全部记录，最后一次性组织成"1. … 2. … 3. …"，每条带最多 15 个候选，前端展示最多 8 个 + "等"。用户一次补充完，整轮重跑。**用一轮对话换掉 N 轮往返**。

**Q6：为什么不用"槽位增量合并"支持多轮补槽？**
因为要处理"用户改主意"、"新信息与旧信息冲突"、"部分槽位失效"等一堆边界，状态复杂度远高于收益。重跑一轮的代价只是一次抽取调用（`maxTokens=1000`，延迟可控），换来的是"每轮都是干净状态"。**用算力换状态简洁性**，在这个场景是划算的。

**Q7：审批为什么不做在 SSE 流里（比如发个 confirm 事件等前端回传）？**
SSE 是单向流，要做双向确认得在服务端挂起等待，连接一断就丢；而且审批可能发生在几分钟后，SSE 早就超时了。独立 REST 天然可重试、可幂等、可鉴权，还能脱离对话上下文单独调用。**生成态和事务态必须解耦**。

**Q8：用户双击"批准"，会创建两个人群吗？**
不会。三层防护：① 前端 `approving` 中间态置灰 + 入口再判一次；② 后端 `compareAndSetStatus(pending→approved)` 用 SQL 行锁 + 影响行数，第二个请求 `rows=0` 直接返回当前终态；③ 即使换成两个不同 planId 的相同内容，还有幂等键查询兜底。**前两层防同一请求，第三层防重复意图**。

**Q9：为什么幂等键用 `resolvedSlots` 而不是用户原话？**
原话同义表述太多（"高价值用户"/"高价值的人群"），哈希永远不同，起不到去重作用。`resolvedSlots` 是语义归一后的最小执行参数（真实 ID、归一算子、校验后取值），同一份计划必然得到同一个 key。另外必须用 `TreeMap` 规范化键序，否则 `LinkedHashMap` 的插入顺序不同会算出不同哈希。

**Q10：幂等键能保证"两次对话说同一件事"不重复创建吗？**
不能，这是我要主动说明的边界。因为 `buildPlan` 里有自动命名（带时间戳），而 key 是在 `buildPlan` 之后算的，两轮会得到不同名字、不同 key。所以幂等键的语义是"**同一份已解析计划不可重复执行**"，不是"意图级去重"。意图级去重需要业务层唯一约束（人群名唯一）来兜。

**Q11：为什么配额校验放在 CAS 之前？**
放在 CAS 之后，被拦截的计划会卡在 `approved` 中间态——既没执行，也不能再走 `pending→approved`，用户永久卡死，除非写补偿逻辑回滚。放在 CAS 前，拦截就是"什么都没发生"，计划仍是 `pending`，配额恢复后重新点批准即可。**状态机的中间态越少越好**。

**Q12：配额查询本身挂了怎么办？**
fail-open：catch 住异常，记 warn，放行。理由：配额是"防滥用"的辅助手段，不是正确性保证；DB 里还有幂等键防重复创建，权限注解防越权。**守卫组件故障不应该阻断正常业务**——这是"可用性优先于防御深度"的取舍，但前提是下游还有兜底。

**Q13：模型把"大于等于"输出成"≥"或"至少"怎么办？**
`SemanticCatalog.normalizeOperator` 会归一：`trim + toLowerCase + 去空白` → 查 12 个标准算子 → 查别名表（`≥`、`大于等于`、`不小于`、`至少`、`不低于` 全部映射到 `gte`）。查不到才判 INVALID 并给出该类型下的合法算子候选。**自然语言到 DSL 的收口必须做在代码里，不能指望模型每次都吐标准值**。

**Q14：dry-run 预估失败了为什么还让用户批？**
预估是"辅助决策信息"，不是"执行前提"。预估服务抖动就阻断圈选，是把可用性绑在一个非核心依赖上。失败降级为一条 warning（"预估人数暂不可用：xxx"），用户仍可基于条件本身判断。**但要区分场景**：如果预估返回 0，必须给 warning，因为那通常意味着条件过严，是真实的业务信号。

**Q15：怎么评测这套东西？离线准确率有意义吗？**
三条线：① 离线 26 条 golden 语料测意图分类，逐意图准确率 + 错分样本，作为提示词/模型变更的回归门；② 在线四项指标（`fallbackRate` / `clarifyRate` / `errorRate` / `approvalRejectRate`），其中 `approvalRejectRate` 是最真实的质量信号——它直接反映"AI 理解的和用户想要的差多少"；③ trace 表里 `raw_slots` / `resolved_slots` 双留痕，可以随时抽样做人工复核。离线准确率高不代表线上好，所以我把在线指标设计成能按 `slotPath` 归因（澄清集中在 `label` 就是召回问题，集中在 `operator` 就是算子归一问题）。

**Q16：这套链路一轮对话的成本是多少？**
写意图至少两次模型调用：分类（`maxTokens=60`）+ 抽取（`maxTokens=1000`），都是 `temperature=0`、空工具，单次延迟明显低于 ReAct 的多轮工具调用。dry-run 是 Java 侧一次 SQL。对比全工具 ReAct（每一轮都要携带全部工具的 schema，且可能多轮迭代），**确定性路径的 token 成本和 P99 延迟都更可控**。代价是灵活性——复合意图处理不了，只能降级。

**Q17：如果重做，你会改哪里？**
三件事，按优先级：① **堵住降级旁路**——live 路由下 `profileReActAgent` 只注册只读工具，写意图异常时降级为"请重试/转人工"，而不是回退全工具；② **计划可编辑**——现在只能"批/不批"，用户想改个名字就得重新描述，体验断点很明显，应该支持在卡片上改字段并触发一次增量校验；③ **审批分级**——现在是按意图静态划分（写域全审），应该按影响面动态分级（预估人数 × 目标敏感度），低风险操作可以"快速通道"，高风险（大人群投递到生产库）才强制人工确认。

---

## 11. 一页速记（面试前 3 分钟）

**一句话定位**：LLM 只负责听懂，Java 负责翻译，用户负责决定。写关键路径上零 LLM。

**链路**：8 类意图 → 3 条路径 → 5 个写意图走「抽取 → 解析 → 澄清 → 计划 → 审批 → 执行」。

**三个"不"**：
- 不让模型输出 ID（只输出名字，ID 由 Java 解析）
- 不让模型决定"做不做"（计划必须人类批准）
- 不让同一计划执行两次（CAS + 幂等键）

**四道闸门**：Schema（结构）→ SemanticCatalog（语义）→ 人类审批（决策）→ CAS/幂等/配额/归属（执行）。

**两个必须主动交代的边界**：降级路径理论上可绕过审批；幂等键是"计划级"不是"意图级"。

**一个数字记住**：`approvalRejectRate` 是这套系统最诚实的技术指标——它衡量的是"AI 以为的对"和"人认为的对"之间的距离。
