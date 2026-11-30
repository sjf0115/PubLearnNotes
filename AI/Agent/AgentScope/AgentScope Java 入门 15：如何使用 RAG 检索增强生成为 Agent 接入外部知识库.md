在前之前的文章中，我们的 Agent 已经具备了模型推理、Hook 监控、本地工具、MCP 远程工具和模块化 Skill 等能力。但这些都解决的是"怎么做"的问题——当用户问"我们公司去年的营收增长率是多少"时，Agent 依然无能为力，因为这类信息存在于企业的私有文档中，而非模型的训练数据里。

**RAG（Retrieval-Augmented Generation，检索增强生成）** 正是为解决这个问题而生。它让 Agent 能够连接外部知识库，在回答前先从文档中检索相关信息，再基于检索结果生成答案。AgentScope Java 提供了内置的 RAG 支持，从本地简单知识库到企业级云端知识库，覆盖全场景需求。

---

## 1. 为什么需要 RAG？

大语言模型有两个在生产环境中无法回避的硬伤：

| 局限 | 具体表现 | RAG 如何解决 |
|------|---------|------------|
| **知识截止** | 模型训练数据有截止日期，不知道最新文档 | 从实时知识库中检索最新内容 |
| **幻觉问题** | 模型"一本正经地胡说八道"，编造不存在的数据 | 基于检索到的真实文档生成，有据可查 |
| **私有数据** | 模型完全没见过企业内部文档、流程、规范 | 将企业文档构建为知识库，按需检索注入 |

RAG 的核心流程可以概括为：
```mermaid
graph LR
    A[用户提问] --> B[查询向量化]
    B --> C[知识库相似度检索]
    C --> D[Top-K 文档片段]
    D --> E[拼接增强提示]
    E --> F[LLM 生成答案]
    F --> G[基于事实的回答]
```

关键洞察：RAG 的效果取决于 **检索质量** 而非生成质量。检索不准，模型再强也白搭。

---

## 2. AgentScope RAG 集成模式

AgentScope 提供了两种将 RAG 集成到 Agent 的方式：

| 模式 | 机制 | 优点 | 缺点 |
|------|------|------|------|
| **Generic 模式** | 每次推理前自动检索并注入知识 | 简单，对任何 LLM 都有效 | 即使不需要也会检索，浪费 token |
| **Agentic 模式** | Agent 自主决定何时调用检索工具 | 灵活，按需检索，更省 token | 需要模型具备较强的推理能力 |

### 2.1 Generic 模式：自动检索注入

在 Generic 模式下，每次用户消息进入时，框架 **强制** 从知识库检索，将结果拼接到用户消息前面，然后才送入模型：
```java
ReActAgent agent = ReActAgent.builder()
    .name("助手")
    .sysPrompt("你是一个可以访问知识库的有用助手。")
    .model(chatModel)
    .toolkit(new Toolkit())
    // 启用 Generic RAG 模式
    .knowledge(knowledge)
    .ragMode(RAGMode.GENERIC)
    .retrieveConfig(
        RetrieveConfig.builder()
            .limit(3)
            .scoreThreshold(0.3)
            .build())
    //.enableOnlyForUserQueries(true)  // 仅为用户消息检索
    .build();
```
**工作原理**：
- 用户发送查询
- 知识库自动检索相关文档
- 检索到的文档被添加到用户消息之前
- Agent 处理增强后的消息并响应

**核心特点**：Agent **不参与检索决策**，每次用户消息都会触发检索。对模型推理能力无要求，但会"浪费"token（即使问题不需要知识库也会检索）。

**适用场景**：客服问答、文档助手、FAQ 系统——大多数查询都需要知识库支持的场景。

### 2.2 Agentic 模式：Agent 自主决定检索

在 Agentic 模式下，Agent 将 `retrieve_knowledge` 作为一个工具来使用，自主判断是否需要检索：
```java
ReActAgent agent = ReActAgent.builder()
    .name("智能体")
    .sysPrompt("你是一个拥有知识检索工具的有用助手。" +
               "需要信息时使用 retrieve_knowledge 工具。")
    .model(chatModel)
    .toolkit(new Toolkit())
    // 启用 Agentic RAG 模式
    .knowledge(knowledge)
    .ragMode(RAGMode.AGENTIC)
    .retrieveConfig(
        RetrieveConfig.builder()
            .limit(3)
            .scoreThreshold(0.5)
            .build())
    .build();
```

**工作原理**：
- 用户发送查询
- Agent 推理并决定是否检索知识
- 如果需要，Agent 调用 retrieve_knowledge(query="...")
- 检索到的文档作为工具结果返回
- Agent 使用检索到的信息再次推理

**核心特点**：按需检索，简单问题不会浪费 token。但依赖模型具备较强的工具调用判断能力（弱模型可能该检索时不检索）。

**适用场景**：通用对话 Agent、闲聊 + 知识问答混合场景——避免对每个问题都进行检索浪费 token。

---

## 3. 支持的知识库类型

AgentScope 支持多种类型的知识库实现：

| 类型 | 实现类 | 文档管理方式 | 核心优势 | 适用场景 |
|------|--------|------------|---------|---------|
| 本地知识库 | `SimpleKnowledge` | 代码管理（Reader） | 数据完全自主可控 | 开发测试、隐私数据 |
| 阿里云百炼 | `BailianKnowledge` | 百炼控制台 | 混合检索 + 重排序 + 查询改写 | 企业级、多轮对话 |
| Dify | `DifyKnowledge` | Dify 控制台 | 四种检索模式、元数据过滤 | 已有 Dify 平台 |
| RAGFlow | `RAGFlowKnowledge` | RAGFlow 控制台 | 深度 OCR、知识图谱、多数据集 | 复杂 PDF、图谱增强 |

### 3.1 本地知识库 SimpleKnowledge

`SimpleKnowledge` 是 AgentScope 内置的本地知识库实现，适合开发测试和对数据有完全控制权的场景。如果你想完全掌控“嵌入+向量库”的链路，可以使用 `SimpleKnowledge`：
```java
// 1. 创建 Embedding 模型
EmbeddingModel embeddingModel = DashScopeTextEmbedding.builder()
        .apiKey(System.getenv("DASHSCOPE_API_KEY"))
        .modelName("text-embedding-v3")
        .dimensions(1024)
        .build();

// 2. 创建本地知识库
Knowledge knowledge = SimpleKnowledge.builder()
        .embeddingModel(embeddingModel)
        .embeddingStore(InMemoryStore.builder().dimensions(1024).build())
        .build();

// 3. 读取并切分文档并添加文档到知识库
TextReader reader = new TextReader(512, SplitStrategy.PARAGRAPH, 50);
List<Document> docs = reader.read(
                ReaderInput.fromString("""
                AgentScope Java 是一个面向智能体的编程框架，用于构建 LLM 驱动的应用程序。
                它提供了创建智能体所需的一切：ReAct 推理、工具调用、内存管理、多智能体协作等。
                AgentScope 采用 ReAct（推理-行动）范式，使智能体能够自主规划和执行复杂任务。
                """))
        .block();
knowledge.addDocuments(docs).block();

// 4. 检索
List<Document> results = knowledge.retrieve(
        "AgentScope 的核心范式是什么？",
        RetrieveConfig.builder()
                .limit(3)           // 返回最多 3 条结果
                .scoreThreshold(0.5) // 相似度阈值
                .build()
).block();

// 5. 输出结果
for (Document doc : results) {
    System.out.println("相似度: " + doc.getScore());
    System.out.println("内容: " + doc.getMetadata().getContent());
}
```
> 它自带常用的 Reader、分块策略和多种向量库适配器。

---

### 3.2 云托管知识库（Bailian）

阿里云百炼知识库，支持重排序、查询改写、多轮对话。通过 [百炼控制台](https://bailian.console.aliyun.com/) 管理文档。**百炼知识库优势**：
- **混合检索**：向量相似度 + 关键词匹配，召回率更高
- **重排序（Rerank）**：二次精排，提升检索结果相关性
- **查询改写**：理解多轮对话中的指代和省略，自动补全查询意图

可以通过如下代码快速创建知识库并检索：
```java
// 创建知识库
BailianConfig config = BailianConfig.builder()
    .accessKeyId(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_ID"))
    .accessKeySecret(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_SECRET"))
    .workspaceId("llm-xxx")
    .indexId("mymxbdxxxx")
    .build();

BailianKnowledge knowledge = BailianKnowledge.builder().config(config).build();

// 检索
List<Document> results = knowledge.retrieve("查询内容",
    RetrieveConfig.builder()
      .limit(5)
      .scoreThreshold(0.3)
      .build()
    ).block();
```

BailianConfig 可以支持更多的高级配置：
```java
BailianConfig config = BailianConfig.builder()
    .accessKeyId(accessKeyId).accessKeySecret(accessKeySecret)
    .workspaceId("llm-xxx").indexId("mymxbdxxxx")
    .denseSimilarityTopK(20)
    .enableReranking(true)
    .rerankConfig(RerankConfig.builder()
        .modelName("gte-rerank-hybrid").rerankMinScore(0.3f).rerankTopN(5).build())
    .enableRewrite(true)
    .rewriteConfig(RewriteConfig.builder().modelName("conv-rewrite-qwen-1.8b").build())
    .build();
```

还支持多轮对话检索：
```java
RetrieveConfig config = RetrieveConfig.builder()
    .limit(5).scoreThreshold(0.3)
    .conversationHistory(conversationHistory)  // 自动重写查询
    .build();
```

下面是一个完整配置示例：
```java
BailianConfig config = BailianConfig.builder()
    // === 连接配置（必填）===
    .accessKeyId(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_ID"))
    .accessKeySecret(System.getenv("ALIBABA_CLOUD_ACCESS_KEY_SECRET"))
    .workspaceId("llm-xxx")                    // 百炼工作空间 ID
    .indexId("mymxbdxxxx")                     // 知识库索引 ID

    // === 端点配置（可选）===
    .endpoint("bailian.cn-beijing.aliyuncs.com")  // 默认值
    // 其他可用端点：
    // - bailian.cn-shanghai-finance-1.aliyuncs.com (金融云)
    // - bailian-vpc.cn-beijing.aliyuncs.com (VPC)

    // === 检索配置（可选）===
    .denseSimilarityTopK(100)                  // 向量检索 Top K，范围 0-100，默认 100
    .sparseSimilarityTopK(100)                 // 关键词检索 Top K，范围 0-100，默认 100
    // 注意：denseSimilarityTopK + sparseSimilarityTopK <= 200

    // === 重排序配置（可选）===
    .enableReranking(true)                     // 启用重排序，默认 true
    .rerankConfig(RerankConfig.builder()
        .modelName("gte-rerank-hybrid")        // 重排序模型
        .rerankMinScore(0.3f)                  // 最小分数阈值
        .rerankTopN(5)                         // 返回结果数量
        .build())

    // === 查询重写配置（可选，用于多轮对话）===
    .enableRewrite(true)                       // 启用查询重写，默认 false
    .rewriteConfig(RewriteConfig.builder()
        .modelName("conv-rewrite-qwen-1.8b")   // 重写模型
        .build())

    // === 其他配置（可选）===
    .searchFilters(List.of(Map.of("tag", "value")))  // 搜索过滤条件
    .saveRetrieverHistory(false)               // 保存检索历史，默认 false

    .build();
```

### 3.3 Dify 知识库集成

Dify 知识库支持云服务和自托管，提供关键词、语义、混合、全文四种检索模式。

可以通过如下代码快速创建知识库并检索：
```java
// 创建知识库
DifyRAGConfig config = DifyRAGConfig.builder()
    .apiKey(System.getenv("DIFY_RAG_API_KEY"))
    .datasetId("your-dataset-id")
    .retrievalMode(RetrievalMode.HYBRID_SEARCH)
    .topK(10).scoreThreshold(0.5)
    .build();

DifyKnowledge knowledge = DifyKnowledge.builder().config(config).build();

// 检索
List<Document> results = knowledge.retrieve("查询内容",
    RetrieveConfig.builder().limit(5).build()).block();
```

Dify 知识库支持关键词、语义、混合、全文四种检索模式：

| 模式 | 说明 | 适用场景 |
|------|------|---------|
| `KEYWORD` | 关键词搜索 | 精确匹配、术语查询 |
| `SEMANTIC_SEARCH` | 语义搜索 | 自然语言问题、同义词理解 |
| `HYBRID_SEARCH` | 混合搜索（推荐） | 兼顾精确和语义理解 |
| `FULLTEXT` | 全文搜索 | 大段文本匹配 |

```java
.retrievalMode(RetrievalMode.KEYWORD)         // 关键词搜索
.retrievalMode(RetrievalMode.SEMANTIC_SEARCH) // 语义搜索
.retrievalMode(RetrievalMode.HYBRID_SEARCH)   // 混合搜索（推荐）
.retrievalMode(RetrievalMode.FULLTEXT)        // 全文搜索
```

DifyRAGConfig 可以支持更多的高级配置：
```java
DifyRAGConfig config = DifyRAGConfig.builder()
        .apiKey(apiKey)
        .datasetId(datasetId)
        .apiBaseUrl("https://api.dify.ai/v1")  // 或自建实例

        // 检索配置
        .retrievalMode(RetrievalMode.HYBRID_SEARCH)
        .weights(0.6)  // 混合检索语义权重

        // 重排序
        .enableRerank(true)
        .rerankConfig(RerankConfig.builder()
                .providerName("cohere")
                .modelName("rerank-english-v2.0")
                .build())

        // 元数据过滤
        .metadataFilter(MetadataFilter.builder()
                .logicalOperator("AND")
                .addCondition(MetadataFilterCondition.builder()
                        .name("category")
                        .comparisonOperator("=")
                        .value("AI")
                        .build())
                .build())
        .build();
```

下面是一个完整配置示例：
```java
DifyRAGConfig config = DifyRAGConfig.builder()
    // === 连接配置（必填）===
    .apiKey(System.getenv("DIFY_RAG_API_KEY"))  // Dataset API Key
    .datasetId("your-dataset-uuid")             // 数据集 ID（UUID 格式）

    // === 端点配置（可选）===
    .apiBaseUrl("https://api.dify.ai/v1")       // Dify Cloud（默认）
    // .apiBaseUrl("https://your-dify.com/v1")  // 自托管实例

    // === 检索配置（可选）===
    .retrievalMode(RetrievalMode.HYBRID_SEARCH) // 检索模式，默认 HYBRID_SEARCH
    // 可选模式：KEYWORD（关键词）、SEMANTIC_SEARCH（语义）、HYBRID_SEARCH（混合）、FULLTEXT（全文）
    .topK(10)                                   // 检索返回数量，范围 1-100，默认 10
    .scoreThreshold(0.5)                        // 相似度阈值，范围 0.0-1.0，默认 0.0
    .weights(0.6)                               // 混合搜索语义权重，范围 0.0-1.0

    // === 重排序配置（可选）===
    .enableRerank(true)                         // 启用重排序，默认 false
    .rerankConfig(RerankConfig.builder()
        .providerName("cohere")                 // Rerank 模型提供商
        .modelName("rerank-english-v2.0")       // Rerank 模型名称
        .topN(5)                                // 重排序后返回数量
        .build())

    // === 元数据过滤（可选）===
    .metadataFilter(MetadataFilter.builder()
        .logicalOperator("AND")                 // 逻辑运算符：AND 或 OR
        .addCondition(MetadataFilterCondition.builder()
            .name("category")                   // 元数据字段名
            .comparisonOperator("=")            // 比较运算符
            .value("documentation")             // 过滤值
            .build())
        .build())

    // === HTTP 配置（可选）===
    .connectTimeout(Duration.ofSeconds(30))     // 连接超时，默认 30s
    .readTimeout(Duration.ofSeconds(60))        // 读取超时，默认 60s
    .maxRetries(3)                              // 最大重试次数，默认 3
    .addCustomHeader("X-Custom-Header", "value") // 自定义请求头

    .build();
```

### 3.4 RAGFlow 知识库集成

RAGFlow 是一个开源的 RAG 引擎，以强大的文档解析能力著称：
- **深度文档理解**：基于视觉的 PDF 解析，保留表格、公式、图表结构
- **知识图谱**：支持基于图谱的增强检索
- **多数据集联合检索**：一次查询跨多个知识库


可以通过如下代码快速创建知识库并检索：
```java
// 创建知识库
RAGFlowConfig config = RAGFlowConfig.builder()
    .apiKey("ragflow-your-api-key")             // 必填：API Key
    .baseUrl("http://address")           // 必填：RAGFlow 服务地址
    .addDatasetId("dataset-id")                 // 必填：至少设置 dataset_ids 或 document_ids
    .topK(10).similarityThreshold(0.3)
    .build();

RAGFlowKnowledge knowledge = RAGFlowKnowledge.builder().config(config).build();

// 检索
List<Document> results = knowledge.retrieve("查询内容",
    RetrieveConfig.builder().limit(5).build()).block();
```

RAGFlow 知识库支持多数据集和文档过滤：
```java
// 方式1：只设置数据集（搜索整个数据集）
RAGFlowConfig config1 = RAGFlowConfig.builder()
    .apiKey("ragflow-your-api-key")
    .baseUrl("http://localhost:9380")
    .addDatasetId("dataset-1")
    .addDatasetId("dataset-2")
    .build();

// 方式2：只设置文档（直接搜索指定文档，需使用相同嵌入模型）
RAGFlowConfig config2 = RAGFlowConfig.builder()
    .apiKey("ragflow-your-api-key")
    .baseUrl("http://localhost:9380")
    .addDocumentId("doc-id-1")
    .addDocumentId("doc-id-2")
    .build();

// 方式3：同时设置（在数据集中搜索指定文档）
RAGFlowConfig config3 = RAGFlowConfig.builder()
    .apiKey("ragflow-your-api-key")
    .baseUrl("http://localhost:9380")
    .addDatasetId("dataset-1")
    .addDocumentId("doc-id-1")  // 限定在该数据集中的指定文档
    .build();
```
> **注意**：`dataset_ids` 和 `document_ids` **至少要设置一个**。如果只设置 `document_ids`，确保所有文档使用相同的嵌入模型。


此外还支持元数据筛选：
```java
Map<String, Object> condition = Map.of(
    "logic", "and",
    "conditions", List.of(
        Map.of("name", "author", "comparison_operator", "=", "value", "Toby"),
        Map.of("name", "date", "comparison_operator", "=", "value", "2024-01-01")
    )
);

RAGFlowConfig config = RAGFlowConfig.builder()
    .apiKey("ragflow-your-api-key")
    .baseUrl("http://localhost:9380")
    .addDatasetId("dataset-id")
    .metadataCondition(condition)
    .build();
```

下面是一个完整配置示例：
```java
RAGFlowConfig config = RAGFlowConfig.builder()
    // === 连接配置（必填）===
    .apiKey("ragflow-your-api-key")             // RAGFlow API Key
    .baseUrl("http://address")           // RAGFlow 服务地址（必填）


    // === 数据集/文档配置（至少设置一个）===
    .addDatasetId("datasetId1")
    .addDatasetId("datasetId2")  // 支持多数据集
    // 或批量设置：.datasetIds(List.of("id1", "id2"))

    // === 文档过滤（可选，限定检索范围）===
    .addDocumentId("documentId1")
    .addDocumentId("documentId2")
    // 或批量设置：.documentIds(List.of("doc1", "doc2"))
    // 注意：如果只设置 document_ids，确保所有文档使用相同的嵌入模型

    // === 检索配置（可选）===
    .topK(1024)                                 // 参与向量计算的 chunk 数量，默认 1024
    .similarityThreshold(0.2)                   // 相似度阈值，范围 0.0-1.0，默认 0.2
    .vectorSimilarityWeight(0.3)                // 向量相似度权重，范围 0.0-1.0，默认 0.3
                                                // (1 - weight) 为词项相似度权重
    //=== 分页参数 ===
    .page(1)                                    // 页码，默认 1
    .pageSize(30)                               // 每页数量，默认 30

    // === 高级检索功能（可选）===
    .useKg(false)                               // 知识图谱多跳查询，默认 false
    .tocEnhance(false)                          // 目录增强检索，默认 false
    .rerankId(1)                                // 重排序模型 ID
    .keyword(false)                             // 关键词匹配，默认 false
    .highlight(false)                           // 高亮匹配结果，默认 false
    .addCrossLanguage("en")                     // 添加目标语言
    // 或批量设置：.crossLanguages(List.of("en", "zh", "ja"))

    // === 元数据过滤（可选）===
    .metadataCondition(Map.of(
        "logic", "and",                         // 逻辑运算符：and 或 or
        "conditions", List.of(
            Map.of(
                "name", "author",               // 元数据字段名
                "comparison_operator", "=",     // 比较运算符
                "value", "Toby"                 // 过滤值
            ),
            Map.of(
                "name", "date",
                "comparison_operator", ">=",
                "value", "2024-01-01"
            )
        )
    ))

    // === HTTP 配置（可选）===
    .timeout(Duration.ofSeconds(30))            // HTTP 超时，默认 30s
    .maxRetries(3)                              // 最大重试次数，默认 3
    .addCustomHeader("X-Custom-Header", "value") // 自定义请求头

    .build();
```

**支持的比较操作符：**
- `=` - 等于
- `≠`  - 不等于
- `>`, `<`, `≥`, `≤` - 数值比较
- `contains` - 包含
- `not contains` - 不包含
- `start with` - 以...开头
- `empty` - 为空
- `not empty` - 不为空

---

## 4. 最佳实践

### 4.1 知识库选型建议

| 需求 | 推荐方案 |
|------|---------|
| 快速验证、开发测试 | `SimpleKnowledge` |
| 企业级、需要重排序/查询改写 | `BailianKnowledge` |
| 已有 Dify 平台 | `DifyKnowledge` |
| 复杂 PDF 解析、知识图谱 | `RAGFlowKnowledge` |

### 4.2 向量存储选择

| 需求 | 推荐方案 |
|------|---------|
| 开发、测试、小型数据集（<10K 文档） | `InMemoryStore` |
| 生产环境、大型数据集、需要持久化 | `QdrantStore` |
| 生产环境、大型数据集、私有部署服务 | `ElasticsearchStore` |

### 4.3 检索参数调优

| 参数 | 调优建议 |
|------|---------|
| 分块大小 | 根据模型的上下文窗口和使用场景选择分块大小。典型值：256-1024 个字符。 |
| 重叠 | 使用 10-20% 的重叠以保持块之间的上下文连续性。 |
| 分数阈值 | 从 0.3-0.5 开始，根据检索质量调整。 |
| Top-K | 初始检索 3-5 个文档，根据上下文窗口限制调整。 |

---

## 5. 总结

RAG 是 AgentScope Java 实现 **知识检索增强（让 Agent 基于外部知识库可溯源地作答）** 的核心机制，关键要点回顾：

| 要点 | 内容 |
|------|------|
| **两种集成模式** | Generic（每次强制检索注入，无需模型判断但费 token）、Agentic（Agent 自主决定、按需检索更省 token） |
| **四类知识库** | 本地 SimpleKnowledge、阿里云百炼（混合检索+重排序+查询改写）、Dify（关键词/语义/混合/全文四模式）、RAGFlow（深度 OCR+知识图谱） |
| **向量存储** | InMemoryStore（开发测试）、QdrantStore / ElasticsearchStore（生产持久化） |
| **调优四维** | chunkSize（分块大小）、overlap（重叠）、limit（Top-K）、scoreThreshold（相似度阈值） |
| **核心洞察** | RAG 效果取决于检索质量而非生成质量，检索不准模型再强也白搭 |

RAG 让 Agent 从“死记硬背”进化为“开卷考试”——基于真实、可溯源的文档生成答案，这是企业级 Agent 应用落地的必备能力。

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
| 十四 | [AgentScope Java 入门 14：如何使用 PlanNotebook 让智能体学会“先规划，后执行”](https://smartsi.blog.csdn.net/article/details/171608873) |
| 十五 | AgentScope Java 入门 15：如何使用 RAG 检索增强生成为 Agent 接入外部知识库（本文） |
