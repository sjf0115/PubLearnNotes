
---

## 2. AgentScope RAG 架构全景

### 2.1 核心组件

AgentScope 的 RAG 模块由两个正交组件构成：

| 组件 | 职责 | 类比 |
|------|------|------|
| **Reader** | 读取原始文档 → 切分为 Document 片段（Chunk） | 图书管理员（把大书拆成卡片） |
| **Knowledge** | 存储 Embedding → 执行语义检索 → 返回相关文档 | 图书馆检索系统 |

### 2.2 知识库类型选型

```mermaid
graph TB
    A[知识库选型] --> B{需要本地部署?}
    B -->|是| C[SimpleKnowledge + VectorStore]
    B -->|否| D{已有 Dify/RAGFlow?}
    D -->|Dify| E[DifyKnowledge]
    D -->|RAGFlow| F[RAGFlowKnowledge]
    D -->|阿里云生态| G[BailianKnowledge]
    C --> H{数据量?}
    H -->|小于10K文档| I[InMemoryStore]
    H -->|生产环境| J[QdrantStore / ElasticsearchStore / PgVectorStore]
```

| 类型 | 实现类 | 文档管理方式 | 核心优势 | 适用场景 |
|------|--------|------------|---------|---------|
| 本地知识库 | `SimpleKnowledge` | 代码管理（Reader） | 数据完全自主可控 | 开发测试、隐私数据 |
| 阿里云百炼 | `BailianKnowledge` | 百炼控制台 | 混合检索 + 重排序 + 查询改写 | 企业级、多轮对话 |
| Dify | `DifyKnowledge` | Dify 控制台 | 四种检索模式、元数据过滤 | 已有 Dify 平台 |
| RAGFlow | `RAGFlowKnowledge` | RAGFlow 控制台 | 深度 OCR、知识图谱、多数据集 | 复杂 PDF、图谱增强 |

### 2.3 两种集成模式

AgentScope 提供了两种将 RAG 接入 Agent 的方式，**理解其内部机制是选型的关键**：

#### Generic 模式：自动检索注入

每次用户消息进入时，框架**强制**从知识库检索，将结果拼接到用户消息前面，然后才送入模型：

```mermaid
sequenceDiagram
    participant User
    participant Agent as ReActAgent
    participant KB as Knowledge
    participant LLM as Model

    User->>Agent: "公司营收增长率是多少？"
    Agent->>KB: retrieve("公司营收增长率是多少？")
    KB-->>Agent: [相关文档片段1, 片段2, 片段3]
    Note over Agent: 将文档拼接到用户消息前
    Agent->>LLM: "参考资料: [文档内容...]\n用户问题: 公司营收增长率是多少？"
    LLM-->>Agent: "根据资料，2024年营收增长率为15.3%..."
    Agent-->>User: 最终回答
```

**核心特点**：Agent **不参与检索决策**，每次用户消息都会触发检索。对模型推理能力无要求，但会"浪费"token（即使问题不需要知识库也会检索）。

#### Agentic 模式：Agent 自主决定检索

框架将 `retrieve_knowledge` 注册为一个工具，Agent 通过 ReAct 推理**自主判断**是否需要检索：

```mermaid
sequenceDiagram
    participant User
    participant Agent as ReActAgent
    participant Tool as retrieve_knowledge
    participant KB as Knowledge
    participant LLM as Model

    User->>Agent: "你好"
    Agent->>LLM: 推理
    LLM-->>Agent: 直接回答（不调工具）
    Agent-->>User: "你好！有什么可以帮你？"

    User->>Agent: "公司营收增长率是多少？"
    Agent->>LLM: 推理 → 决定调用工具
    Agent->>Tool: retrieve_knowledge(query="公司营收增长率")
    Tool->>KB: retrieve(...)
    KB-->>Tool: 相关文档
    Tool-->>Agent: 工具结果
    Agent->>LLM: 基于文档生成回答
    LLM-->>Agent: "根据资料，增长率为15.3%..."
    Agent-->>User: 最终回答
```

**核心特点**：按需检索，简单问题不会浪费 token。但依赖模型具备较强的工具调用判断能力（弱模型可能该检索时不检索）。

#### 模式对比速查

| 维度 | Generic | Agentic |
|------|---------|---------|
| 检索时机 | 每次用户消息**强制**检索 | Agent 推理后**按需**检索 |
| Token 消耗 | 高（无关查询也注入文档） | 低（只在需要时检索） |
| 模型要求 | 无（任何模型都能用） | 需要较强的 Function Calling 能力 |
| 适用场景 | 客服 FAQ、文档助手——每个问题都需要知识库 | 通用对话 + 知识问答混合场景 |
| 延迟 | 低（一轮完成） | 略高（可能多一轮推理） |

---

## 3. 本地知识库 SimpleKnowledge 实战

`SimpleKnowledge` 是最常用的知识库实现，适合开发测试和对数据有完全控制权的场景。

### 3.1 完整搭建流程

```java
// ===== 第一步：创建 Embedding 模型 =====
EmbeddingModel embeddingModel = DashScopeTextEmbedding.builder()
        .apiKey(System.getenv("DASHSCOPE_API_KEY"))
        .modelName("text-embedding-v3")
        .dimensions(1024)  // 关键：维度必须与向量存储一致
        .build();

// ===== 第二步：创建知识库（选择向量存储）=====
// 开发测试用 InMemoryStore，生产环境用 QdrantStore
Knowledge knowledge = SimpleKnowledge.builder()
        .embeddingModel(embeddingModel)
        .embeddingStore(InMemoryStore.builder().dimensions(1024).build())
        .build();

// ===== 第三步：读取、切分并入库 =====
TextReader reader = new TextReader(
        512,                    // chunkSize：每个片段最大字符数
        SplitStrategy.PARAGRAPH, // 切分策略
        50                      // overlap：相邻片段的重叠字符数
);

List<Document> docs = reader.read(
        ReaderInput.fromString("""
            AgentScope Java 是一个面向智能体的编程框架，用于构建 LLM 驱动的应用程序。
            它提供了创建智能体所需的一切：ReAct 推理、工具调用、内存管理、多智能体协作等。
            AgentScope 采用 ReAct（推理-行动）范式，使智能体能够自主规划和执行复杂任务。
            """)
).block();

knowledge.addDocuments(docs).block();

// ===== 第四步：检索验证 =====
List<Document> results = knowledge.retrieve(
        "AgentScope 的核心范式是什么？",
        RetrieveConfig.builder()
                .limit(3)
                .scoreThreshold(0.5)
                .build()
).block();

for (Document doc : results) {
    System.out.printf("[%.3f] %s%n", doc.getScore(), doc.getMetadata().getContent());
}
```

### 3.2 Reader 切分策略深入

切分是 RAG 效果的**第一道关卡**——切分质量直接决定检索精度。

#### 切分策略选择

| 策略 | 原理 | 优势 | 劣势 | 推荐场景 |
|------|------|------|------|---------|
| `CHARACTER` | 按固定字符数切分 | 简单，保证每块长度一致 | 可能截断语义 | 短文本、格式严格的文档 |
| `PARAGRAPH` | 按段落分隔符切分 | 保留语义完整性 | 段落长度不均 | 技术文档、报告（推荐默认值） |
| `SENTENCE` | 按句子切分 | 粒度精细 | 上下文断裂 | 精确问答、FAQ |
| `TOKEN` | 按 Token 数切分 | 精确控制向量输入长度 | 需要分词器 | Embedding 模型有严格 token 限制 |

#### overlap 的作用

重叠区确保跨段落边界的信息不丢失：

```
文档原文：
  [段落A: 用户认证使用 JWT Token，Token 有效期为 2 小时]
  [段落B: 如果 Token 过期，客户端需要调用 refresh_token 接口续期]

overlap=0 切分：
  Chunk1: "用户认证使用 JWT Token，Token 有效期为 2 小时"
  Chunk2: "如果 Token 过期，客户端需要调用 refresh_token 接口续期"
  → 问"Token 过期了怎么办？" → Chunk1 答不上来，Chunk2 缺少"2小时有效期"的上下文

overlap=20 切分：
  Chunk1: "用户认证使用 JWT Token，Token 有效期为 2 小时"
  Chunk2: "Token 有效期为 2 小时。如果 Token 过期，客户端需要调用 refresh_token 接口续期"
  → Chunk2 包含了完整上下文
```

#### 多种文档 Reader

```java
// 纯文本
new TextReader(512, SplitStrategy.PARAGRAPH, 50);

// PDF（保留版面结构）
new PDFReader(512, SplitStrategy.PARAGRAPH, 50);

// Word（支持图片和表格提取）
new WordReader(512, SplitStrategy.PARAGRAPH, 50,
        true,                    // 提取图片
        true,                    // 提取表格
        TableFormat.MARKDOWN);   // 表格转 Markdown 格式

// 图像（需配合多模态 Embedding 模型）
new ImageReader(false);
```

### 3.3 向量存储选型

| 存储 | 持久化 | 性能 | 适用场景 |
|------|--------|------|---------|
| `InMemoryStore` | 否（进程结束丢失） | 小数据极快 | 开发、测试、<10K 文档 |
| `QdrantStore` | 是 | 高（HNSW 索引） | 生产环境、需要高性能 ANN |
| `ElasticsearchStore` | 是 | 高（混合检索） | 已有 ES 集群、需要关键词+向量混合 |
| `PgVectorStore` | 是 | 中 | 已有 PostgreSQL、数据量适中 |

---

## 4. 接入 Agent：配置 RAG 模式

### 4.1 Generic 模式配置

```java
ReActAgent agent = ReActAgent.builder()
        .name("企业文档助手")
        .sysPrompt("""
                你是企业文档助手，基于参考资料回答用户问题。
                如果知识库中没有相关信息，请明确告知用户"根据现有资料无法回答"。
                回答时引用参考资料的来源。
                """)
        .model(chatModel)
        .toolkit(new Toolkit())
        // 启用 Generic RAG
        .knowledge(knowledge)
        .ragMode(RAGMode.GENERIC)
        .retrieveConfig(RetrieveConfig.builder()
                .limit(5)            // 最多返回 5 条相关文档
                .scoreThreshold(0.4) // 相似度低于 0.4 的丢弃
                .build())
        .build();
```

### 4.2 Agentic 模式配置

```java
ReActAgent agent = ReActAgent.builder()
        .name("智能问答助手")
        .sysPrompt("""
                你是一个有用助手。你拥有 retrieve_knowledge 工具，
                当需要查询企业信息时使用它。闲聊或常识问题无需检索。
                """)
        .model(chatModel)
        .toolkit(new Toolkit())
        // 启用 Agentic RAG
        .knowledge(knowledge)
        .ragMode(RAGMode.AGENTIC)
        .retrieveConfig(RetrieveConfig.builder()
                .limit(3)
                .scoreThreshold(0.5)  // Agentic 模式阈值可以更高
                .build())
        .build();
```

### 4.3 RetrieveConfig 参数详解

| 参数 | 作用 | 调优建议 |
|------|------|---------|
| `limit` | 最多返回 N 条文档 | 3-5 条；过多引入噪音，过少信息不足 |
| `scoreThreshold` | 相似度低于此值的文档被丢弃 | 初始 0.3-0.5，根据召回效果调整 |
| `conversationHistory` | 传入历史对话，支持查询改写 | 多轮对话场景必传 |

---

## 5. 云端知识库集成

### 5.1 百炼知识库（BailianKnowledge）

百炼知识库的核心优势是**托管了全部检索基础设施**（向量存储、混合检索、重排序、查询改写），开发者只需配置连接参数即可使用企业级 RAG 能力。

```java
BailianConfig config = BailianConfig.builder()
        // 连接配置
        .accessKeyId(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_ID"))
        .accessKeySecret(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_SECRET"))
        .workspaceId("llm-xxx")
        .indexId("mymxbdxxxx")
        // 检索策略：向量 + 关键词混合
        .denseSimilarityTopK(100)    // 向量检索候选数
        .sparseSimilarityTopK(100)   // 关键词检索候选数
        // 重排序：二次精排提升相关性
        .enableReranking(true)
        .rerankConfig(RerankConfig.builder()
                .modelName("gte-rerank-hybrid")
                .rerankMinScore(0.3f)
                .rerankTopN(5)
                .build())
        // 查询改写：多轮对话指代消解
        .enableRewrite(true)
        .rewriteConfig(RewriteConfig.builder()
                .modelName("conv-rewrite-qwen-1.8b")
                .build())
        .build();

BailianKnowledge knowledge = BailianKnowledge.builder().config(config).build();
```

**百炼检索链路的内部流程**：

```
用户查询 → 查询改写(补全指代/省略) → 向量检索(Top100) + 关键词检索(Top100)
→ 混合融合 → 重排序(Rerank Top5) → 返回最终结果
```

**多轮对话场景**：传入 `conversationHistory` 后，百炼会自动改写查询（"它多少钱？" → "iPhone 16 Pro Max 多少钱？"），大幅提升多轮检索准确率。

```java
RetrieveConfig config = RetrieveConfig.builder()
        .limit(5)
        .scoreThreshold(0.3)
        .conversationHistory(conversationHistory)  // 关键：传入对话历史
        .build();
```

### 5.2 Dify 知识库

支持四种检索模式，适合已有 Dify 平台的团队快速接入：

```java
DifyRAGConfig config = DifyRAGConfig.builder()
        .apiKey(System.getenv("DIFY_RAG_API_KEY"))
        .datasetId("your-dataset-uuid")
        .apiBaseUrl("https://api.dify.ai/v1")  // 或自建实例地址
        .retrievalMode(RetrievalMode.HYBRID_SEARCH)  // 混合检索（推荐）
        .topK(10)
        .scoreThreshold(0.5)
        .weights(0.6)  // 语义权重 0.6，关键词权重 0.4
        .enableRerank(true)
        .rerankConfig(RerankConfig.builder()
                .providerName("cohere")
                .modelName("rerank-english-v2.0")
                .build())
        .build();
```

四种检索模式：

| 模式 | 原理 | 适用场景 |
|------|------|---------|
| `KEYWORD` | 精确关键词匹配 | 术语查询、型号匹配 |
| `SEMANTIC_SEARCH` | 向量语义相似度 | 自然语言问题、同义词理解 |
| `HYBRID_SEARCH` | 语义 + 关键词加权融合 | **通用推荐** |
| `FULLTEXT` | BM25 全文检索 | 大段文本精确匹配 |

### 5.3 RAGFlow 知识库

RAGFlow 的核心优势是**深度文档理解**——基于视觉的 PDF 解析，保留表格、公式、图表结构，并支持知识图谱多跳查询。

```java
RAGFlowConfig config = RAGFlowConfig.builder()
        .apiKey("ragflow-your-api-key")
        .baseUrl("http://localhost:9380")
        .addDatasetId("dataset-id")       // 至少设置 dataset_ids 或 document_ids
        .topK(1024)                       // 参与向量计算的 chunk 总量
        .similarityThreshold(0.2)         // 相似度阈值
        .vectorSimilarityWeight(0.3)      // 向量权重(1-此值为词项权重)
        // 高级功能
        .useKg(false)                     // 知识图谱多跳查询
        .tocEnhance(false)                // 目录增强检索
        .rerankId(1)                      // 重排序模型 ID
        .build();
```

---

## 6. 完整实战：构建企业文档问答助手

以下示例展示从零搭建一个支持批量加载文档、Generic RAG 模式、多轮对话的企业文档问答助手：

```java
public class EnterpriseDocAssistant {

    public static void main(String[] args) {
        // 1. Embedding 模型（维度 1024）
        EmbeddingModel embeddingModel = DashScopeTextEmbedding.builder()
                .apiKey(System.getenv("DASHSCOPE_API_KEY"))
                .modelName("text-embedding-v3")
                .dimensions(1024)
                .build();

        // 2. 知识库（生产环境替换为 QdrantStore）
        Knowledge knowledge = SimpleKnowledge.builder()
                .embeddingModel(embeddingModel)
                .embeddingStore(InMemoryStore.builder().dimensions(1024).build())
                .build();

        // 3. 批量加载企业文档
        loadDocuments(knowledge, "/path/to/company/docs");
        System.out.println("知识库加载完成");

        // 4. 创建 Agent
        ReActAgent agent = ReActAgent.builder()
                .name("DocAssistant")
                .sysPrompt("""
                        你是企业知识库助手。
                        规则：
                        1. 仅基于参考资料回答，不编造信息
                        2. 如果资料中没有相关信息，回复"抱歉，现有知识库中未找到相关信息"
                        3. 回答末尾标注来源文档名称
                        """)
                .model(DashScopeChatModel.builder()
                        .apiKey(System.getenv("DASHSCOPE_API_KEY"))
                        .modelName("qwen3-max")
                        .build())
                .toolkit(new Toolkit())
                .knowledge(knowledge)
                .ragMode(RAGMode.GENERIC)
                .retrieveConfig(RetrieveConfig.builder()
                        .limit(5)
                        .scoreThreshold(0.4)
                        .build())
                .memory(new InMemoryMemory())
                .build();

        // 5. 多轮对话
        Scanner scanner = new Scanner(System.in);
        while (true) {
            System.out.print("\n用户: ");
            String input = scanner.nextLine();
            if ("quit".equals(input)) break;

            Msg response = agent.call(
                    Msg.builder().role(MsgRole.USER).textContent(input).build()
            ).block();
            System.out.println("助手: " + response.getTextContent());
        }
    }

    /** 递归加载目录下所有 .txt/.md 文件 */
    private static void loadDocuments(Knowledge knowledge, String docsPath) {
        TextReader reader = new TextReader(512, SplitStrategy.PARAGRAPH, 50);
        try {
            Files.walk(Path.of(docsPath))
                    .filter(Files::isRegularFile)
                    .filter(p -> p.toString().endsWith(".txt") || p.toString().endsWith(".md"))
                    .forEach(filePath -> {
                        try {
                            List<Document> docs = reader.read(
                                    ReaderInput.fromPath(filePath)).block();
                            knowledge.addDocuments(docs).block();
                            System.out.println("已加载: " + filePath + " (" + docs.size() + " chunks)");
                        } catch (Exception e) {
                            System.err.println("加载失败: " + filePath + " - " + e.getMessage());
                        }
                    });
        } catch (IOException e) {
            throw new RuntimeException("扫描目录失败", e);
        }
    }
}
```

---

## 7. 检索质量调优指南

RAG 效果好坏，**80% 取决于检索质量**。以下是实战中验证有效的调优路径：

### 7.1 Chunk 策略调优

| 文档类型 | 推荐 chunkSize | 推荐 overlap | 策略 | 原因 |
|---------|---------------|-------------|------|------|
| FAQ / 问答对 | 128-256 | 0 | `SENTENCE` | 每个问答独立，不需要跨段上下文 |
| 技术文档 | 512 | 50 | `PARAGRAPH` | 保留段落内逻辑完整 |
| 长篇文章 | 1024 | 100 | `PARAGRAPH` | 减少切分碎片化 |
| 代码文档 | 512 | 50 | `PARAGRAPH` | 保留函数/类级别完整性 |
| 表格/结构化数据 | 256 | 0 | `CHARACTER` | 保持表格行完整性 |

### 7.2 检索参数调优路径

```
初始配置 → 验证召回率 → 调整阈值 → 验证精确率 → 微调 limit
```

| 问题现象 | 调整方向 |
|---------|---------|
| 相关文档检索不到 | 降低 `scoreThreshold`；增大 `limit`；检查 chunk 是否切得过碎 |
| 返回了太多无关文档 | 提高 `scoreThreshold`；减小 `limit`；启用重排序 |
| 多轮对话中检索不准 | 传入 `conversationHistory` 启用查询改写 |
| 同义词匹配不到 | 使用语义检索（向量）而非纯关键词 |

### 7.3 两种模式的选型实践

```java
// 场景A：客服机器人——用户 99% 的问题都需要查知识库 → Generic 模式
.ragMode(RAGMode.GENERIC)

// 场景B：通用助手——有时闲聊有时查资料 → Agentic 模式
.ragMode(RAGMode.AGENTIC)

// 场景C：混合——大部分需要，但想避免闲聊也检索
// 实践建议：用 Agentic 模式 + sysPrompt 明确引导模型何时检索
.sysPrompt("当用户询问公司信息、产品参数、流程规范时，必须调用 retrieve_knowledge。闲聊问候无需检索。")
```

---

## 8. 踩坑复盘

### 8.1 Embedding 维度与 Store 维度不一致

**现象**：`addDocuments()` 时报错 `dimension mismatch: expected 768, got 1024`。

**根因**：Embedding 模型输出的向量维度必须与向量 Store 声明的维度严格一致。

```java
// ❌ 错误：模型 1024 维，Store 768 维
EmbeddingModel model = DashScopeTextEmbedding.builder().dimensions(1024).build();
InMemoryStore store = InMemoryStore.builder().dimensions(768).build();

// ✅ 正确：两者维度一致
EmbeddingModel model = DashScopeTextEmbedding.builder().dimensions(1024).build();
InMemoryStore store = InMemoryStore.builder().dimensions(1024).build();
```

### 8.2 文档未切分直接入库

**现象**：检索结果只返回一整本书的内容，模型被超长上下文淹没。

**根因**：手动创建 Document 而非使用 Reader 切分。一个 chunk 超过 Embedding 模型的 token 上限会导致静默截断，丢失尾部信息。

```java
// ❌ 错误：整段文本直接入库
Document badDoc = new Document("整本书的10万字内容...");
knowledge.addDocuments(List.of(badDoc)).block();

// ✅ 正确：使用 Reader 自动切分
TextReader reader = new TextReader(512, SplitStrategy.PARAGRAPH, 50);
List<Document> docs = reader.read(ReaderInput.fromPath(filePath)).block();
knowledge.addDocuments(docs).block();
```

### 8.3 InMemoryStore 重启后数据丢失

**现象**：应用重启后知识库为空，所有文档"消失"了。

**根因**：`InMemoryStore` 是纯内存实现，进程结束数据即丢失。每次启动都需要重新 `addDocuments()`。

**解决方案**：
- 开发环境：每次启动自动加载文档（如上面实战示例中的 `loadDocuments`）
- 生产环境：使用 `QdrantStore` 或其他持久化 Store

### 8.4 Generic 模式下工具调用轮次也触发检索

**现象**：Agent 调用工具后观察结果，进入第二轮推理时又触发了一次知识库检索，浪费 token。

**解决方案**：Generic 模式下可以考虑配置 `enableOnlyForUserQueries(true)`（如果版本支持），使检索仅在用户消息时触发，工具结果轮次不检索。或者直接使用 Agentic 模式，由 Agent 自主决定何时检索。

### 8.5 多轮对话中指代消解失败

**现象**：
```
用户: "介绍一下 AgentScope" → 正常回答
用户: "它支持哪些语言？" → 检索"它支持哪些语言" → 命中不到相关内容
```

**根因**：第二轮查询中的"它"是代词，纯向量检索无法理解指代关系。

**解决方案**：
- 百炼知识库：配置 `enableRewrite(true)` + 传入 `conversationHistory`
- Dify：使用 `HYBRID_SEARCH` 模式 + 配置元数据过滤缩小范围
- 自建方案：在 Agent 的 sysPrompt 中要求模型改写查询后再调用检索工具

### 8.6 混合使用 SimpleKnowledge 和云端知识库

**问题**：AgentScope 的 Agent Builder 只支持设置一个 `.knowledge()`。

**解决方案**：如果需要同时检索本地和云端知识，可以：
1. 使用 Agentic 模式，将不同知识库封装为不同工具，Agent 自主决定调用哪个
2. 在 Knowledge 层做聚合：自建一个委托 Knowledge，内部路由到多个实际知识库

---

## 9. 总结

| 要点 | 内容 |
|------|------|
| **核心组件** | Reader（文档切分）+ Knowledge（Embedding + 检索） |
| **集成模式** | Generic（自动注入，适合纯问答）、Agentic（按需检索，适合混合场景） |
| **本地方案** | `SimpleKnowledge` + InMemory/Qdrant/ES/PgVector |
| **云端方案** | 百炼（混合检索+重排序+查询改写）、Dify（多模式）、RAGFlow（OCR+图谱） |
| **效果关键** | Chunk 策略 > Embedding 模型 > 检索参数 > Prompt |
| **调优路径** | 先解决"找得到"（降阈值、增 limit），再解决"找得准"（重排序、查询改写） |

RAG 让 Agent 从"靠记忆答题"进化为"开卷考试"——基于真实、可溯源的文档生成答案。这是企业级 Agent 应用落地的必备能力，也是解决大模型"知识截止"和"幻觉"两大顽疾的最实用工程方案。
