# Elasticsearch 实战：中文语义搜索（基于 8.19）

> 版本基线：Elasticsearch 8.19.x　|　模型：intfloat/multilingual-e5、BAAI/bge-m3　|　能力：Inference API、semantic_text、RRF

词法分词解决"字面命中"，但中文里大量检索需求是**含义相近、用词不同**："手机没信号" vs "移动设备无服务"、"集群写得慢" vs "索引吞吐优化"——它们没有共同词元，纯 `match` 永远召不回。这就是语义检索要解决的问题。

Elasticsearch 8.19 通过 **Inference API + `semantic_text` 字段**，把"调用模型 → 生成向量 → 写入 dense_vector"全部下沉到索引层，让语义检索第一次变得"像配一个分词器一样简单"。

本文聚焦**语义层**：如何在你已部署好的 ES 集群上开启 ML 推理、如何做模型选型、如何用 `semantic_text` 自动向量化、如何用 RRF 做词法 + 语义混合检索。

- 集群部署（3 master + 2 data + Kibana）请参考姊妹篇《ElasticSearch 8.x 实战：使用 Docker Compose 部署 ElasticSearch 集群》，本文只讲**为语义搜索需要对该集群做的增补**。
- 中文词法分词（IK、词典、同义词）见姊妹篇《Elasticsearch 8.x 实战：中文分词》。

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

## 一、部署与集群增补

### 1.1 起点：已部署的多节点集群

本文假定你已按集群篇拉起 `es-cluster`：3 个 master 节点（`node.roles=master`）+ 2 个 data 节点（`node.roles=data`）+ Kibana，`STACK_VERSION=8.19.0`，且集群篇为便于测试设置了 `xpack.security.enabled=false`、`xpack.license.self_generated.type=basic`。

后续命令统一用两个变量，若沿用集群篇的**关闭认证**则把 `AUTH` 留空：

```bash
ES="http://localhost:9200"
AUTH="-u elastic:elastic123456"   # 集群篇关闭了 security，可置为 AUTH=""
```

> 更快的方式：直接在 Kibana Dev Tools（`http://localhost:5601`）里执行本文的 REST 请求，无需 `curl` 与鉴权。

### 1.2 增补一：为推理准备 ML 角色（关键）

集群篇的节点角色只有 `master` 和 `data`，**没有 `ml` 角色**——而内置 E5 / ELSER 的推理必须以 ML 节点承载。这是把"能跑的日志集群"改造成"能跑语义检索集群"的第一个必改点。

推荐用**专用 ML 节点**做角色分离，避免推理内存挤占数据节点的查询/聚合：

```
  # docker-compose.yml 中新增一个 dedicated ML 节点
  es-ml-1:
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
    container_name: es-ml-1
    environment:
      - node.name=es-ml-1
      - cluster.name=${CLUSTER_NAME}
      - node.roles=ml
      - discovery.seed_hosts=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms2g -Xmx2g"          # E5-base 量化后单副本建议 ≥ 1GB，按需放大
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
    ulimits:
      memlock: { soft: -1, hard: -1 }
    networks:
      - pub-network
```

若不想加节点，也可把某个 data 节点角色改为 `data,ml`（`node.roles=data,ml`）。两种方式都要确保：

```
- xpack.ml.enabled=true    # 8.x 默认开启，若集群篇/基础镜像显式关闭需改回 true
```

改完 `docker-compose up -d`，确认 ML 节点已加入且 ML 能力就绪：

```bash
curl -s $AUTH "$ES/_cat/nodes?v&h=name,roles,ml.machine_memory,ml.max_open_jobs"
curl -s $AUTH "$ES/_ml/info" | head -c 300
```

```mermaid
graph TD
    subgraph es-cluster
      M1[es-master-1 master]
      M2[es-master-2 master]
      M3[es-master-3 master]
      D1[es-data-1 data]
      D2[es-data-2 data]
      ML1[es-ml-1 ml 新增]
    end
    Q[semantic_text 写入/查询] --> D1
    D1 -->|调用推理| ML1
```

### 1.3 增补二：解锁许可（关键）

集群篇用的是 **basic 许可**，而内置 ELSER / E5 的托管推理 **需要 Platinum/Enterprise 或试用许可**，basic 下会报 `current licensed feature ... is not available`。评估阶段可直接起一个 30 天试用：
```bash
curl -s $AUTH -X POST "$ES/_license?ack=true" \
  -H "Content-Type: application/json" \
  -d '{ "type": "trial" }'

# 确认许可已生效
curl -s $AUTH "$ES/_license" | grep -o '"type"[^,]*'
```

> 生产环境应导入正式订阅 license（`POST _license` 带上 `license` 内容），而非依赖试用到期。若完全无法获得授权许可，则只能走自建服务方案（如 Eland 导入 + 外部推理服务），功能与运维成本更高。

### 1.4 增补三：安装 IK 分词插件

混合检索需要 IK 词法字段。IK 属节点级插件，**每个数据/ML 所在节点都要装、装完滚动重启**，安装方式与版本对齐规则见姊妹篇《中文分词》第 1.2 节。

---

## 二、模型选择

语义检索的效果，八成取决于模型选得对不对。ES 8.19 里可选的中文语义模型主要是三类。

### 2.1 三类模型对比

```mermaid
graph LR
    M{选哪个模型} --> E[E5 稠密向量 dense]
    M --> L[ELSER 稀疏向量 sparse]
    M --> B[BGE-M3 混合向量]
    E --> Em[多语言含中文 semantic_text默认 需ML部署]
    L --> Lm[可解释/自包含 主要面向英文 中文有限]
    B --> Bm[中文最强 dense+sparse+colbert 需自行导入]
```

| 维度 | multilingual-e5 | ELSER v2 | BGE-M3 |
|---|---|---|---|
| 向量类型 | 稠密 dense | 稀疏 sparse | 稠密 + 稀疏 + 多向量 |
| 中文效果 | 好 | 有限（偏英文） | 优（中文常最佳） |
| 向量维度 | small 384 / base 768 / large 1024 | 稀疏词项权重 | 1024 |
| 部署来源 | 内置 `elasticsearch` service | 内置 `.elser_model_2` | `hugging_face` service / Eland 导入 |
| 可解释性 | 低 | 高（可见命中词项） | 中 |
| `semantic_text` 默认 | ✅ 是（默认 e5-small） | 需指定 | 需指定 |
| 许可要求 | Platinum/trial | Platinum/trial | 需 ML inference 授权 |
| 资源开销 | 中（按 small/base/large 递增） | 中 | 较高 |
| 前缀要求 | 需 `query:`/`passage:` | 无需 | 建议按官方说明 |

### 2.2 选型决策

- **默认首选 multilingual-e5**：多语言、`semantic_text` 原生默认、部署链路最顺，绝大多数中文场景从这里开始。
- **要可解释 / 想省一次稠密索引 / 主要英文**：选 ELSER 稀疏向量。
- **中文精度敏感、E5 不够用**：换 BGE-M3（见第六节）。
- **模型规格**（E5 为例）：
	- `e5-small`（384 维）：资源受限、QPS 高、对极致精度不敏感——也是 `semantic_text` 的内置默认。
	- `e5-base`（768 维）：效果 / 成本均衡，生产常用（本文示例）。
	- `e5-large`（1024 维）：精度优先、内存充足时用。

> 经验：先用 `semantic_text` + 默认 e5-small 跑通闭环并建一个中文评测集，再按 Recall/MRR 决定是否升级到 e5-base/large 或 BGE-M3。不要一上来就上最大模型。

---

## 三、部署 E5 并注册推理端点

`elasticsearch` service 的 E5 需要先把模型部署到 ML 节点，再注册 inference endpoint。

```bash
# 1) 启动模型部署（deployment_id 自取，全集群唯一；模型注册名把 / 换成 __）
curl -s $AUTH -X POST \
  "$ES/_ml/trained_models/intfloat__multilingual-e5-base/deployment/_start?deployment_id=zh_e5&allocations=1&threads=1&wait_for_completion=true"

# 2) 注册文本向量推理端点
curl -s $AUTH -X PUT "$ES/_inference/text_embedding/my-e5" \
  -H "Content-Type: application/json" -d '{
    "service": "elasticsearch",
    "model_id": "intfloat/multilingual-e5-base",
    "deployment_id": "zh_e5",
    "service_settings": { "num_allocations": 1, "num_threads": 1, "quantized": true }
  }'
```

这两步顺序很关键：**先 start deployment，再 put inference**。`inference endpoint` 只是"指向已部署模型的调用别名"，模型没起来就注册端点，后续调用会报 `resource_not_found_exception`。

验证端点可用（返回 `inference_results[].embedding_vector`）：

```json
POST _inference/text_embedding/my-e5
{
  "input": ["如何优化分布式搜索集群的写入吞吐"]
}
```

> **E5 前缀陷阱**：E5 训练时用 `query: ` / `passage: ` 前缀区分"查询"与"文档"，二者向量才落在同一空间。当通过 `semantic_text` / `query_vector_builder` 的内部路径调用时，ES 会自动加前缀；只有你**手动**用裸 `_inference` 或 Eland 自己算向量时，才需要手工加前缀。这是最容易踩的语义坑。

集群规模提示：`allocations` 是每个 ML 节点上的模型分配数，多 ML 节点 + 高 QPS 时应相应调大并配合 `num_allocations` 横向扩展；`quantized: true` 用 INT8 量化显著降低内存与延迟。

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

`title` 走姊妹篇的 IK 词法，`content` 走 `semantic_text` 语义——两种能力在同一个索引里并存，为后面 RRF 混合做准备。写入时无需任何向量字段，直接塞原文：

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
- 一路 `knn`：通过 `query_vector_builder` 让 ES 现场把 query 向量化，做语义近邻（同样自动处理 E5 前缀）。
- `rank_window_size`：每路取前 N 名参与融合（越大越全但越慢）。
- `rank_constant`：RRF 平滑常数，默认 60，中文短文本场景常调到 20 让头部结果权重更高。

RRF 融合分公式为 \( \text{score}(d) = \sum_{r} \frac{1}{k + \text{rank}_r(d)} \)，只依赖排名而非原始分数，天然规避了 BM25 分数与余弦相似度不同量纲难以直接相加的难题。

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

## 七、复盘：语义与集群部署踩坑清单

集中梳理语义层与集群改造真实会踩的坑，按"现象 → 原因 → 解法"归类。

### 7.1 集群部署与许可层

- **`_ml/info` 显示 ML 未开启 / 部署模型报 `no ml node`**：集群沿用了集群篇的 `master`+`data` 角色，没有 `ml` 角色或 `xpack.ml.enabled=false`。解法：按 1.2 新增 dedicated ML 节点或给某 data 节点加 `ml` 角色并开启 `xpack.ml.enabled`。
- **`current licensed feature ... is not available`**：集群篇的 basic 许可不支持内置 E5/ELSER 推理。解法：`POST _license` 起 trial 或导入企业 license（见 1.3）。
- **ML 节点 OOM / 部署卡在 `STARTING`**：堆内存或 `machine_memory` 不足。解法：给 ML 节点更大 `-Xmx` 与主机内存、`quantized: true`、降低 `allocations`。
- **curl 401 / 连接被拒**：沿用集群篇 `xpack.security.enabled=false` 却仍带 `-u`，或反之。解法：按部署实际认证情况设置 `AUTH`，或改用 Kibana Dev Tools。
- **Kibana 连不上新节点**：新 ML 节点未加入 `pub-network` 外部网络。解法：确认 compose `networks` 与集群篇同名。

### 7.2 推理与 semantic_text 层

- **`resource_not_found_exception` / 端点不可用**：E5 未 start deployment 就注册 inference。解法：先 `_start` 且 `wait_for_completion=true`，再 `PUT _inference`。
- **手动向量召回不准**：自己算 query 向量时漏了 E5 的 `query: ` 前缀。解法：优先走 `semantic`/`query_vector_builder` 内部路径，让 ES 统一处理前缀。
- **给已有 text 字段加 `semantic_text` 失败**：类型不可原地变更。解法：新建索引声明字段并 reindex，或用 ingest pipeline 生成独立 dense_vector 字段。
- **长文档召回质量差**：默认 sentence 分块粒度不合适。解法：调整 `chunking_settings`，或超长文本预按段落切分再入库。
- **换模型后旧数据不生效**：`semantic_text` 绑定 `inference_id`，历史向量仍是旧模型产出。解法：重建索引 + reindex 全量重算向量。

### 7.3 混合检索与性能层

- **RRF 头部结果不合理**：`rank_window_size` 太小丢候选，或 `rank_constant` 不适配。解法：短关键词查询把 `rank_constant` 调小（如 20）放大头部差异，`rank_window_size ≥ size×2`。
- **查询延迟升高**：E5 推理是主要开销。调优：`quantized: true`；`num_allocations`/`threads`/ML 节点数按 QPS 横向扩；对高频 query 做结果缓存。
- **写入吞吐低**：`semantic_text` 每文档每块都要推理。解法：批量 bulk、控制单文档文本长度与分块数、离线灌数时提高模型部署并发。

### 一句话决策

> 先在集群篇基础上补三件事——加 `ml` 角色、解锁 Platinum/trial 许可、装 IK；然后模型默认用 multilingual-e5（`semantic_text` 开箱即用），中文要更准就上 BGE-M3；最后用 RRF 把 IK 词法与语义融合。许可与 ML 内存，是语义搜索绕不开的前提。
