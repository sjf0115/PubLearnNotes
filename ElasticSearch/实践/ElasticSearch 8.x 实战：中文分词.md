# Elasticsearch 实战：中文分词（基于 8.19）

> 版本基线：Elasticsearch 8.19.x　|　插件：infinilabs/analysis-ik、analysis-smartcn、analysis-icu

中文检索的第一道门槛是**分词**：把连续中文切成有意义的词元（token），倒排索引里存什么词，直接决定 `match`/`term` 词法召回的边界。分词没做扎实，后面所有词法查询、高亮、聚合都会失真。

本文聚焦**词法层**：从 IK 的两种模式讲起，横向对比 smartcn / ICU，再落地到自定义词典、同义词、多字段设计与查询实战。
```mermaid
graph LR
    A[中文文本] --> B[Character Filter 字符过滤]
    B --> C[Tokenizer 分词器]
    C --> D[Token Filter 词元过滤]
    D --> E[倒排索引词元]
    E --> F[match / term / highlight]
```

---

## 1. 环境准备

### 1.1 启动 ES 8.19

```bash
docker run -d --name es819 \
  -p 9200:9200 -p 9300:9300 \
  -e "discovery.type=single-node" \
  -e "xpack.security.enabled=true" \
  -e "xpack.security.http.ssl.enabled=false" \
  -e "ELASTIC_PASSWORD=ChangeMe_819" \
  -e "ES_JAVA_OPTS=-Xms2g -Xmx2g" \
  docker.elastic.co/elasticsearch/elasticsearch:8.19.26
```

### 1.2 安装分词插件

先明确一条铁律：**IK 插件版本必须与 ES 版本完全一致（主.次.修订号都要对齐，如 8.19.x 对 8.19.x）**，否则节点启动直接报 `plugin ... was built for Elasticsearch version ...`。`analysis-smartcn`、`analysis-icu` 是官方插件、随 ES 版本走；IK 由社区（infinilabs）维护，需单独选对应 tag。

#### 1.2.1 安装方式

下面给出四种常见安装方式，按需选用。

**方式一：官方插件名直装（仅限官方插件）**

ES 官方仓库内置的插件可直接用插件名安装，无需 URL：
```bash
docker exec es819 bin/elasticsearch-plugin install analysis-smartcn
docker exec es819 bin/elasticsearch-plugin install analysis-icu
```

**方式二：URL 远程安装（IK 常用）**

IK 非官方插件，必须指定 release zip 的下载地址：
```bash
docker exec es819 bin/elasticsearch-plugin install \
  https://release.infinilabs.com/analysis-ik/stable/elasticsearch-analysis-ik-8.19.26.zip
```

**方式三：离线本地安装（内网 / 无外网环境）**

生产内网常无法访问外网，先在有网机器下载 zip，拷到每个节点后用 `file://` 安装：
```bash
# 先把 analysis-ik-8.19.26.zip 放到目标节点 /tmp 下
bin/elasticsearch-plugin install --batch file:///tmp/analysis-ik-8.19.26.zip
```

注意 `file://` 必须是绝对路径；`--batch` 用于跳过交互式确认。

**方式四：Dockerfile 构建自定义镜像（容器化 / K8s 首选）**

不要在运行中的容器里手动装（重建即丢失），应把插件打进镜像：
```dockerfile
FROM docker.elastic.co/elasticsearch/elasticsearch:8.19.26
RUN elasticsearch-plugin install --batch \
  https://release.infinilabs.com/analysis-ik/stable/elasticsearch-analysis-ik-8.19.26.zip
```

#### 1.2.2 安装插件

在这使用 Dockerfile 构建自定义镜像方式安装：
```shell
ARG STACK_VERSION
FROM docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}

# 构建期固化 IK 插件；URL 版本 = 基座镜像版本，二者由同一个 ARG 锁死
ARG STACK_VERSION
RUN elasticsearch-plugin install --batch \
  "https://release.infinilabs.com/analysis-ik/stable/elasticsearch-analysis-ik-${STACK_VERSION}.zip"
```
> 版本由 ARG 注入，与 .env 严格一致

通过如下命令构建镜像：
```shell
# 构建期版本和运行期版本用同一个变量注入
docker build \
  --build-arg STACK_VERSION=8.19.26 \
  -t es-ik:8.19.26 \
  -f build/Dockerfile ./build
```
`docker-compose.yml` 中 image 切换为手动构建的镜像 `es-ik:${STACK_VERSION}`：
```
services:
  # --- Master 节点 1 ---
  es-master-1:
    image: es-ik:${STACK_VERSION}
    container_name: es-master-1
    environment:
      - node.name=es-master-1
      - cluster.name=${CLUSTER_NAME}
      - node.roles=master
      - discovery.seed_hosts=es-master-2,es-master-3
      - cluster.initial_master_nodes=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms512m -Xmx512m"
      #- ELASTIC_PASSWORD=${ELASTIC_PASSWORD}
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
      - xpack.license.self_generated.type=basic
    ulimits:
      memlock:
        soft: -1
        hard: -1
    volumes:
      - es-master1-data:/usr/share/elasticsearch/data
    networks:
      - pub-network
    healthcheck:
      test: ["CMD-SHELL", "curl -s http://localhost:9200 | grep -q 'tagline' || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 5

  # --- Master 节点 2 ---
  es-master-2:
    image: es-ik:${STACK_VERSION}
    container_name: es-master-2
    environment:
      - node.name=es-master-2
      - cluster.name=${CLUSTER_NAME}
      - node.roles=master
      - discovery.seed_hosts=es-master-1,es-master-3
      - cluster.initial_master_nodes=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms512m -Xmx512m"
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
      - xpack.license.self_generated.type=basic
    ulimits:
      memlock:
        soft: -1
        hard: -1
    volumes:
      - es-master2-data:/usr/share/elasticsearch/data
    networks:
      - pub-network

  # --- Master 节点 3 ---
  es-master-3:
    image: es-ik:${STACK_VERSION}
    container_name: es-master-3
    environment:
      - node.name=es-master-3
      - cluster.name=${CLUSTER_NAME}
      - node.roles=master
      - discovery.seed_hosts=es-master-1,es-master-2
      - cluster.initial_master_nodes=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms512m -Xmx512m"
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
      - xpack.license.self_generated.type=basic
    ulimits:
      memlock:
        soft: -1
        hard: -1
    volumes:
      - es-master3-data:/usr/share/elasticsearch/data
    networks:
      - pub-network

  # --- Data 节点 1 ---
  es-data-1:
    image: es-ik:${STACK_VERSION}
    container_name: es-data-1
    environment:
      - node.name=es-data-1
      - cluster.name=${CLUSTER_NAME}
      - node.roles=data
      - discovery.seed_hosts=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms512m -Xmx512m"
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
      - xpack.license.self_generated.type=basic
    ulimits:
      memlock:
        soft: -1
        hard: -1
    volumes:
      - es-data1-data:/usr/share/elasticsearch/data
    networks:
      - pub-network
    ports:
      - "9200:9200" # 仅对外暴露一个数据节点的端口用于测试
    healthcheck:
      test: ["CMD-SHELL", "curl -s http://localhost:9200 | grep -q 'tagline' || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 5

  # --- Data 节点 2 ---
  es-data-2:
    image: es-ik:${STACK_VERSION}
    container_name: es-data-2
    environment:
      - node.name=es-data-2
      - cluster.name=${CLUSTER_NAME}
      - node.roles=data
      - discovery.seed_hosts=es-master-1,es-master-2,es-master-3
      - bootstrap.memory_lock=true
      - "ES_JAVA_OPTS=-Xms512m -Xmx512m"
      - xpack.security.enabled=false
      - xpack.security.http.ssl.enabled=false
      - xpack.security.transport.ssl.enabled=false
      - xpack.license.self_generated.type=basic
    ulimits:
      memlock:
        soft: -1
        hard: -1
    volumes:
      - es-data2-data:/usr/share/elasticsearch/data
    networks:
      - pub-network

  # kibana
  kibana:
     image: docker.elastic.co/kibana/kibana:${STACK_VERSION}
     container_name: kibana
     environment:
       - SERVERNAME=kibana
       - ELASTICSEARCH_HOSTS=http://es-data-1:9200
       - "NODE_OPTIONS=--max-old-space-size=512"
     ulimits:
       memlock:
         soft: -1
         hard: -1
     ports:
       - "5601:5601"
     networks:
       - pub-network
     depends_on:
       es-data-1:
         condition: service_healthy

volumes:
  es-master1-data:
  es-master2-data:
  es-master3-data:
  es-data1-data:
  es-data2-data:

networks:
  pub-network:
    external: true
```

#### 1.2.3 安装验证

**集群与验证要点**
- 集群中 **每一个节点都要安装**，否则请求路由到未装插件的节点会报 analyzer 不存在；
- 安装/卸载均需 **重启节点** 生效（集群滚动重启）；

可以通过如下验证插件已加载：
```bash
smarsi:es smartsi$ docker exec es-master-1 curl -s localhost:9200/_cat/plugins
es-master-2 analysis-ik 8.19.26
es-master-3 analysis-ik 8.19.26
es-data-2   analysis-ik 8.19.26
es-master-1 analysis-ik 8.19.26
es-data-1   analysis-ik 8.19.26
```
此外还可以通过如下命令验证分词效果：
```shell
curl -XPOST "localhost:9200/_analyze" -H 'Content-Type: application/json' -d'
{ "analyzer": "ik_max_word", "text": "Elasticsearch 是一款开源的分布式搜索与分析引擎" }'
```
分词结果如下所示：
```json
{
  "tokens": [
    {
      "token": "elasticsearch",
      "start_offset": 0,
      "end_offset": 13,
      "type": "ENGLISH",
      "position": 0
    },
    {
      "token": "是",
      "start_offset": 14,
      "end_offset": 15,
      "type": "CN_CHAR",
      "position": 1
    },
    {
      "token": "一款",
      "start_offset": 15,
      "end_offset": 17,
      "type": "CN_WORD",
      "position": 2
    },
    {
      "token": "一",
      "start_offset": 15,
      "end_offset": 16,
      "type": "TYPE_CNUM",
      "position": 3
    },
    {
      "token": "款",
      "start_offset": 16,
      "end_offset": 17,
      "type": "COUNT",
      "position": 4
    },
    {
      "token": "开源",
      "start_offset": 17,
      "end_offset": 19,
      "type": "CN_WORD",
      "position": 5
    },
    {
      "token": "的",
      "start_offset": 19,
      "end_offset": 20,
      "type": "CN_CHAR",
      "position": 6
    },
    {
      "token": "分布式",
      "start_offset": 20,
      "end_offset": 23,
      "type": "CN_WORD",
      "position": 7
    },
    {
      "token": "分布",
      "start_offset": 20,
      "end_offset": 22,
      "type": "CN_WORD",
      "position": 8
    },
    {
      "token": "式",
      "start_offset": 22,
      "end_offset": 23,
      "type": "CN_CHAR",
      "position": 9
    },
    {
      "token": "搜索",
      "start_offset": 23,
      "end_offset": 25,
      "type": "CN_WORD",
      "position": 10
    },
    {
      "token": "与",
      "start_offset": 25,
      "end_offset": 26,
      "type": "CN_CHAR",
      "position": 11
    },
    {
      "token": "分析",
      "start_offset": 26,
      "end_offset": 28,
      "type": "CN_WORD",
      "position": 12
    },
    {
      "token": "引擎",
      "start_offset": 28,
      "end_offset": 30,
      "type": "CN_WORD",
      "position": 13
    }
  ]
}
```

---

## 2. 理解分析器的三件套

Elasticsearch 的"分析（Analysis）"= 字符过滤器 + 分词器 + 词元过滤器。理解这三层，才能明白分词到底发生了什么：
```mermaid
graph TD
    T[Tokenizer 核心] --> |决定怎么切词| Out[词元流]
    CF[Character Filter 预处理] --> T
    T --> TF[Token Filter 后处理]
    TF --> Out
    CF -.小写/全半角/HTML剥离.-> CF
    TF -.停用词/同义词/词干/拼音.-> TF
```

- **Character Filter**：分词前改写原始字符（去 HTML、全半角归一）。
- **Tokenizer**：把字符串切成词元，是中文分词的核心（IK 本质是一个 tokenizer）。
- **Token Filter**：对切好的词元二次加工（小写、停用词、同义词展开、拼音转换）。

`_analyze` 是观察这三层效果的调试入口，任何分词调优都应从这里开始。

---

## 3. analysis-ik

### 3.1 analysis-ik 是什么

- **IK** 是一款 **基于词典** 的中文分词器，最早源自 Lucene 的 IK Analyzer；`analysis-ik` 把它集成为 Elasticsearch 插件，最初由 medcl 维护，现由 infinilabs 社区持续迭代，是中文检索的 **事实标准**。
- 与统计模型 / 神经网络分词不同，IK 走 **词典匹配 + 短信（最短切分）策略**：命中词典的词优先成词，未命中的按字或规则回退。优点是 **快、可控、可通过补词典即时纠偏**；代价是依赖词典质量，未登录词需要你自己加。
- 内置多套资源：主词典 `main.dic`（数万词条）、停用词 `stopword.dic`、量化词 `quantifier.dic`，以及姓氏、地名等辅助词典，对中文、英文、数字、日期、手机号等做了 **类型化切分**。

### 3.2 核心能力

- **两种粒度**：`ik_smart`（粗）、`ik_max_word`（细），详见第四节。
- **可定制**：本地扩展词典、停用词、远程词典热更新（详见第六节）。
- **中英数混合友好**：英文单词、数字串、日期等按规则识别，不会把 `Elasticsearch 8.19` 乱切。
- **可组合**：作为 tokenizer 与 `lowercase`、同义词、拼音等 token filter 自由组合成自定义 analyzer。

### 3.3 如何选择分词器

```mermaid
graph TD
    S[需要中文分词] --> A{能否安装第三方插件?}
    A -->|不能 受管控/云受限| B[官方 smartcn 兜底]
    A -->|能| C{是否多语言/需Unicode归一化?}
    C -->|是| D[ICU 或 ICU+IK 组合]
    C -->|否 主要中文| E[选 analysis-ik]
    E --> F{索引侧 or 搜索侧?}
    F -->|索引| G[ik_max_word 广召回]
    F -->|搜索| H[ik_smart 高精度]
    G --> I{还要 意思相近也能召回?}
    H --> I
    I -->|是| J[叠加语义检索 见姊妹篇]
```

选型清单：

- **默认选 IK**：纯中文 / 中英混合的生产检索，IK + 自定义词典几乎总是最优解。
- **退而求其次选 smartcn**：云平台受限、无法安装第三方插件时。
- **ICU 用于多语言 / 规范化**：需要跨语种 Unicode 归一化，或做大小写、假名、拼音规范化。
- **IK 内部模式**：索引 `ik_max_word`、搜索 `ik_smart`；若写入量大、存储或性能敏感，索引侧也可退到 `ik_smart`。
- **词法不够再上语义**：出现"同义不同词召不回"时，再叠加 `semantic_text`，而不是替换分词器。

### 3.4 版本与生态提醒

- Elasticsearch 官方发行版 **不自带** IK，必须单独安装，且要选与 ES 完全对应的版本（见 1.2 四种安装方式）。
- 认准维护仓库 `infinilabs/analysis-ik`，关注其对 8.x 各补丁号的支持进度。
- 商业 / 信创场景可评估其衍生发行版，分词能力基本一致。

---

## 4. IK 分词器实战

IK 提供两种模式：`ik_smart` 和 `ik_max_word`。

### 4.1 ik_smart

`ik_smart`：粗粒度，做最少切分，适合 **搜索**（查询词少而准，精度高）：
```json
curl -XPOST "localhost:9200/_analyze" -H 'Content-Type: application/json' -d'
{ "analyzer": "ik_smart", "text": "Elasticsearch 是一款开源的分布式搜索与分析引擎" }'
```

粗粒度输出更克制：
```
[elasticsearch, 是, 一, 款, 开源, 的, 分布式, 搜索, 与, 分析, 引擎]
```

### 4.2 ik_max_word

`ik_max_word`：最细粒度，穷举所有可能的词组合，适合 **索引**（写入时尽可能多埋词，提升召回）：
```json
curl -XPOST "localhost:9200/_analyze" -H 'Content-Type: application/json' -d'
{ "analyzer": "ik_max_word", "text": "Elasticsearch 是一款开源的分布式搜索与分析引擎" }'
```

细粒度输出会同时切出复合词与其子词：
```
[elasticsearch, 是, 一款, 一, 款, 开源, 的, 分布式, 搜索, 与, 分析, 引擎, ...]
```

> **推荐组合**：`analyzer: ik_max_word`（索引）+ `search_analyzer: ik_smart`（搜索）。写入时"广撒网"埋词，查询时"精准切"匹配，兼顾召回与精度。

---

## 5. IK vs SmartCN vs ICU

```mermaid
graph LR
    Q[中文文本] --> IK[ik_max_word / ik_smart]
    Q --> CN[smartcn]
    Q --> ICU[icu_analyzer]
    IK --> IKc[可自定义词典/停用词/同义词 生态最活跃]
    CN --> CNc[官方内置 无需装第三方 精度一般]
    ICU --> ICUc[多语言/Unicode 归一化强 非中文专门优化]
```

| 分析器 | 归属 | 中文效果 | 可扩展性 | 适用 |
|---|---|---|---|---|
| `ik_max_word`/`ik_smart` | 社区插件 | 好，词典可定制 | 强（自定义/远程词典） | 生产中文检索首选 |
| `smartcn` | 官方插件 | 中等 | 弱 | 不想引入第三方时的兜底 |
| `icu_analyzer` | 官方插件 | 一般（非中文专优） | 中（Unicode/语言归一化强） | 多语言混合、需规范化 |

同一句话用 smartcn 对比：
```json
curl -XPOST "localhost:9200/_analyze" -H 'Content-Type: application/json' -d'
{ "analyzer": "smartcn", "text": "Elasticsearch 是一款开源的分布式搜索与分析引擎" }'
```

> 结论：纯中文生产环境首选 IK；只有在无法安装第三方插件、或需要跨多语言统一规范化时才考虑 smartcn / ICU。

---

## 6. 自定义词典与热更新

新词（品牌、专有名词）不进词典，IK 会切错。修改 `config/analysis-ik/IKAnalyzer.cfg.xml`：
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE properties SYSTEM "http://java.sun.com/dtd/properties.dtd">
<properties>
    <comment>IK Analyzer 扩展配置</comment>
    <entry key="ext_dict">custom/mydict.dic</entry>
    <entry key="ext_stopwords">custom/stopword.dic</entry>
    <entry key="remote_ext_dict">http://your-host/words.txt</entry>
</properties>
```

- `ext_dict`：本地扩展词典（UTF-8、每行一词，如 `非凡大师`、`折叠屏`）。
- `remote_ext_dict`：远程词典，配 HTTP 服务后 IK 会按 `Last-Modified`/`ETag` 轮询热更新，**无需重启、无需 reindex**——生产强烈推荐。

远程词典服务端需正确返回 `Last-Modified` 或 `ETag` 响应头，否则 IK 无法感知变更。

---

## 7. 同义词与停用词

同义词（"手机"≈"移动电话"）在 mapping 层用 filter 定义：
```json
curl -XPUT "localhost:9200/zh_news" -H 'Content-Type: application/json' -d'
{
  "settings": {
    "analysis": {
      "filter": {
        "zh_synonym": {
          "type": "synonym_graph",
          "synonyms": ["手机, 移动电话, 智能机", "笔记本, 笔记本电脑"]
        },
        "zh_stop": {
          "type": "stop",
          "stopwords": ["的", "了", "是", "款"]
        }
      },
      "analyzer": {
        "ik_with_syn": {
          "tokenizer": "ik_max_word",
          "filter": ["zh_stop", "zh_synonym"]
        }
      }
    }
  },
  "mappings": {
    "properties": {
      "title": {
        "type": "text",
        "analyzer": "ik_max_word",
        "search_analyzer": "ik_with_syn"
      }
    }
  }
}'
```

> `synonym_graph` 必须配在 `search_analyzer`（查询期展开）。配在索引期会导致：更新同义词必须全量 reindex、词元 position 膨胀、短语查询错乱。这是高频踩坑点。

可以通过运行如下命令会看到同义词扩展和停用词过滤：
```shell
curl -XPOST "localhost:9200/zh_news/_analyze" -H 'Content-Type: application/json' -d'
{
  "analyzer": "ik_with_syn",
  "text": "这是一款智能手机"
}'
```
