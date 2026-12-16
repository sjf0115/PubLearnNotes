# Elasticsearch 实战：中文语义搜索（基于 8.19）

> 版本基线：Elasticsearch 8.19.x　|　模型：intfloat/multilingual-e5、BAAI/bge-m3　|　能力：Inference API、semantic_text、RRF

词法分词解决"字面命中"，但中文里大量检索需求是**含义相近、用词不同**："手机没信号" vs "移动设备无服务"、"集群写得慢" vs "索引吞吐优化"——它们没有共同词元，纯 `match` 永远召不回。这就是语义检索要解决的问题。

Elasticsearch 8.19 通过 **Inference API + `semantic_text` 字段**，把"调用模型 → 生成向量 → 写入 dense_vector"全部下沉到索引层，让语义检索第一次变得"像配一个分词器一样简单"。

本文聚焦**语义层**：模型选型、E5 部署、`semantic_text` 自动向量化、RRF 词法+语义混合检索、BGE-M3 进阶。中文分词的词法基础（IK、词典、同义词）见姊妹篇《Elasticsearch 实战：中文分词》。

```mermaid
graph LR
    A[中文 Query] --> B{检索链路}
    B --> C[词法层 IK 分词]
    B --> D[语义层 E5 向量化]
    C --> E[match / BM25]
    D --> F[kNN 向量近邻]
    E --> G[RRF 融合排序]
    F --> G
    G --> H[最终结果]
```

---

## 一、环境准备

语义推理依赖 ML 节点能力，容器启动时务必保留 ML 角色并给足内存（E5-base 量化后单副本建议 ≥ 1GB 堆外内存）。

```bash
docker run -d --name es819 \
  -p 9200:9200 -p 9300:9300 \
  -e "discovery.type=single-node" \
  -e "xpack.security.enabled=true" \
  -e "xpack.security.http.ssl.enabled=false" \
  -e "xpack.ml.enabled=true" \
  -e "ELASTIC_PASSWORD=ChangeMe_819" \
  -e "ES_JAVA_OPTS=-Xms2g -Xmx2g" \
  docker.elastic.co/elasticsearch/elasticsearch:8.19.0
```

> 生产集群应显式设置 `xpack.ml.enabled: true`，并把承载推理的节点归入 `ml` 角色，避免 ML 内存被聚合请求挤占。分词插件 `analysis-ik` 的安装见姊妹篇；本篇的混合检索会复用一个 IK 分词的 `title` 字段。

**许可前提**：内置 ELSER / E5 推理需要 **Platinum/Enterprise 或试用许可**，Basic 许可不可用。这是中文语义检索绕不开的第一道门槛。

---

## 二、模型选型：ELSER 还是 E5

```mermaid
graph LR
    M{选哪个模型} --> E[E5 稠密向量 dense]
    M --> L[ELSER 稀疏向量 sparse]
    E --> Em[多语言 含中文 语义相似度强 需ML内存部署]
    L --> Lm[自带词项权重 可解释 主要面向英文 中文有限]
```

- **ELSER**（`.elser_model_2`）：稀疏向量，自包含部署、结果可解释，但官方主要面向英文，**中文语义表现有限**。
- **multilingual-e5**：稠密向量，覆盖 50+ 语言（含中文），是 `semantic_text` 的默认底座（默认小模型 `multilingual-e5-small`）。中文语义检索优先选 E5。

对中文质量有更高要求时，可用 **BGE-M3**（见第六节），在中文语义任务上普遍优于 E5，且同时支持稠密 + 稀疏 + ColBERT 多向量。

---

## 三、部署 E5 并注册推理端点

`elasticsearch` service 的 E5 需要先把模型部署到 ML 节点，再注册 inference endpoint。

```bash
# 1) 启动模型部署（deployment_id 自取，全集群唯一）
curl -s -u elastic:ChangeMe_819 -X POST \
  "http://localhost:9200/_ml/trained_models/intfloat__multilingual-e5-base/deployment/_start?deployment_id=zh_e5&allocations=1&threads=1&wait_for_completion=true"

# 2) 注册文本向量推理端点
curl -s -u elastic:ChangeMe_819 -X PUT "http://localhost:9200/_inference/text_embedding/my-e5" \
  -H "Content-Type: application/json" -d '{
    "service": "elasticsearch",
    "model_id": "intfloat/multilingual-e5-base",
    "deployment_id": "zh_e5",
    "service_settings": { "num_allocations": 1, "num_threads": 1, "quantized": true }
  }'
```

这两步的顺序很关键：**先 start deployment，再 put inference**。`inference endpoint` 只是"指向已部署模型的调用别名"，模型没起来就注册端点，后续调用会报 `resource_not_found_exception`。

验证端点可用（返回 `inference_results[].embedding_vector`）：

```json
POST _inference/text_embedding/my-e5
{
  "input": ["如何优化分布式搜索集群的写入吞吐"]
}
```

> **E5 前缀陷阱**：E5 训练时用 `query: ` / `passage: ` 前缀区分"查询"与"文档"，二者向量才在同一空间。当通过 `semantic_text` / `query_vector_builder` 的内部路径调用时，ES 会自动加前缀；只有你**手动**用裸 `_inference` 或 Eland 自己算向量时，才需要手工加前缀。这是最容易踩的语义坑。

---

## 四、核心实战：semantic_text 自动向量化

`semantic_text` 把向量化流程全部托管：你只声明字段，写入和查询都不用再手写向量。

```mermaid
sequenceDiagram
    participant C as Client
    participant ES as Elasticsearch
    participant INF as Inference(my-e5)
    C->>ES: POST /zh_docs/_doc (纯文本)
    ES->>INF: ingest 阶段自动送文本分块
    INF-->>ES: 返回向量
    ES->>ES: 存入底层 dense_vector 子字段
    C->>ES: GET _search { semantic: {...} }
    ES->>INF: 把 query 向量化
    ES->>ES: kNN 近邻召回
    ES-->>C: 命中结果
```

### 4.1 建索引：IK 词法字段 + semantic_text 语义字段

```json
PUT zh_docs
{
  "mappings": {
    "properties": {
      "title": {
        "type": "text",
        "analyzer": "ik_max_word",
        "search_analyzer": "ik_smart"
      },
      "content": {
        "type": "semantic_text",
        "inference_id": "my-e5"
      }
    }
  }
}
```

`title` 走姊妹篇的 IK 词法，`content` 走 `semantic_text` 语义——两种能力在同一个索引里并存，为后面 RRF 混合做准备。

写入时无需任何向量字段，直接塞原文：

```json
POST zh_docs/_doc
{
  "title": "集群写入调优指南",
  "content": "通过增大 refresh_interval、使用批量 bulk 写入、关闭副本，可以显著提升 Elasticsearch 的索引写入吞吐。"
}
```

底层会自动生成稠密向量子字段，可用 `GET zh_docs/_mapping` 观察到 `content` 下的 `.inference_fields`。

### 4.2 语义查询

```json
GET zh_docs/_search
{
  "fields": ["title"],
  "query": {
    "semantic": {
      "field": "content",
      "query": "怎样让搜索集群写得更快",
      "inference_id": "my-e5"
    }
  }
}
```

查询词"怎样让搜索集群写得更快"与原文"提升索引写入吞吐"**几乎没有共同关键词**，纯 `match` 大概率召不回，而语义查询能命中——这正是 `semantic_text` 的价值。

### 4.3 关键约束

- `semantic_text` **不能对已存在的普通字段直接改类型**，只能在建索引时声明，或对新增字段 `PUT mapping`；已写数据的字段需 reindex。
- 默认 `chunking` 策略为按句子分块；长文本会自动切块分别向量化，命中任一块即召回该文档。
- 每个 `semantic_text` 字段绑定一个 `inference_id`，换模型需重建索引 + reindex。

---

## 五、混合检索：用 RRF 融合词法与语义

单用词法会漏语义近似，单用语义会丢掉精确关键词（型号、专有名词）。生产主流做法是 **RRF（Reciprocal Rank Fusion）** 把两路结果融合。

```json
GET zh_docs/_search
{
  "retriever": {
    "rrf": {
      "retrievers": [
        {
          "standard": {
            "query": { "match": { "title": "写入 吞吐 集群" } }
          }
        },
        {
          "knn": {
            "field": "content",
            "query_vector_builder": {
              "text_embedding": {
                "model_id": "my-e5",
                "model_text": "如何让集群写入更快"
              }
            },
            "k": 50,
            "num_candidates": 100
          }
        }
      ],
      "rank_window_size": 50,
      "rank_constant": 20
    }
  }
}
```

- 一路 `standard.match`：走 IK 词法 + BM25，保证精确关键词命中。
- 一路 `knn`：通过 `query_vector_builder` 让 ES 现场把 query 向量化，做语义近邻。
- `rank_window_size`：每路取前 N 名参与融合（越大越全但越慢）。
- `rank_constant`：RRF 平滑常数，默认 60，中文短文本场景常调到 20 让头部结果权重更高。

RRF 融合分公式为 \( \text{score}(d) = \sum_{r} \frac{1}{k + \text{rank}_r(d)} \)，只依赖排名而非原始分数，天然规避了 BM25 分数与余弦相似度不同量纲难以直接相加的难题。

> `query_vector_builder` 同样会自动处理 E5 前缀，你无需手写 `query: `。

---

## 六、进阶：用 BGE-M3 强化中文语义

若 E5 中文效果不够，可换 **BGE-M3**——支持稠密 + 稀疏 + ColBERT 多向量，中文表现更强。通过 Hugging Face 集成服务注册推理端点：

```json
PUT _inference/text_embedding/bge-m3
{
  "service": "hugging_face",
  "service_settings": {
    "model_id": "BAAI/bge-m3",
    "num_allocations": 1,
    "num_threads": 1,
    "quantized": true
  }
}
```

之后把 `zh_docs` 的 `content` 字段 `inference_id` 指向 `bge-m3`（需新建索引 + reindex）。也可用 **Eland** 把任意 HF 模型导入 ES，再注册为 `elasticsearch` service 端点，得到与 E5 完全一致的 `semantic_text` 用法。

### 如何判断语义检索有没有变好

语义检索不能只看"感觉像"，建议固定一个小的中文评测集（golden set），标注 query→相关文档，用 **Recall@K / MRR** 对比三档配置：纯 IK 词法、纯 E5 语义、IK+E5 RRF 混合。只有混合方案在 Recall 和精确命中上同时占优，才说明引入语义是有收益的。

---

## 七、复盘：语义与混合检索踩坑清单

集中梳理语义层真实会踩的坑，按"现象 → 原因 → 解法"归类。

### 7.1 推理与部署层

- **`resource_not_found_exception` / 端点不可用**：E5 模型未 start deployment 就注册 inference，或 ML 内存不足部署失败。解法：先 `_ml/.../deployment/_start` 并 `wait_for_completion=true`，用 `GET _ml/info` 确认 ML 已开启。
- **许可报错 `current licensed feature is not available`**：Basic 许可不支持内置 E5/ELSER 推理。解法：升级/试用 Platinum，或改用自部署 HF 模型（`hugging_face` service / Eland）方案。
- **手动向量召回不准**：自己算 query 向量时漏了 E5 的 `query: ` 前缀，与入库的 `passage: ` 向量不在同一空间。解法：优先走 `semantic`/`query_vector_builder` 内部路径，让 ES 统一处理前缀。

### 7.2 semantic_text 层

- **给已有 text 字段加 `semantic_text` 失败**：类型不可原地变更。解法：新建索引声明字段并 reindex，或用 ingest pipeline 生成独立的 dense_vector 字段。
- **长文档召回质量差**：默认 sentence 分块粒度不合适。解法：调整 `chunking_settings`（策略/大小），或对超长文本预先按段落切分再入库。
- **换模型后旧数据不生效**：`semantic_text` 绑定 `inference_id`，历史向量仍是旧模型产出。解法：重建索引 + reindex 全量重算向量。

### 7.3 混合检索与性能层

- **RRF 头部结果不合理**：`rank_window_size` 太小丢候选，或 `rank_constant` 不适配。解法：短关键词查询把 `rank_constant` 调小（如 20）放大头部差异，`rank_window_size ≥ size×2`。
- **查询延迟升高**：E5 推理是主要开销。调优：`quantized: true` 降内存提速；`num_allocations`/`threads` 按 QPS 横向扩；对高频 query 做结果缓存。
- **写入吞吐低**：`semantic_text` 每文档每块都要推理。解法：批量 bulk、控制单文档文本长度与分块数、离线灌数时提高模型部署并发。

### 一句话决策

> 词法打底、语义补召回、RRF 做融合：先用姊妹篇的 IK 把精确命中打稳，再用 `semantic_text` + multilingual-e5 补"意思相近"的召回，最后 RRF 融合两路。中文对精度敏感就上 BGE-M3，许可与 ML 内存是绕不开的前提。
