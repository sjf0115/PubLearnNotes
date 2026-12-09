## 1. 架构设计：为什么选择 3 节点？

在分布式系统中，Elasticsearch 采用“多数决”原则来选举 Master 节点并防止脑裂。
*   **高可用**：3 节点集群允许 1 个节点故障而不影响集群的写入和查询能力。
*   **选举机制**：满足 `(N/2) + 1` 的选举法定人数（3 节点时需要 2 个节点存活）。

#### 节点角色规划

为了追求极致的稳定性，生产环境建议进行 **角色分离**：
*   **Master 节点（3个）**：仅负责集群元数据管理，不存数据，资源消耗低，需保证绝对稳定。
*   **Data 节点（2-3个）**：负责数据存储和搜索计算，根据数据量横向扩展。

---

## 2. 核心部署：Docker Compose 编排

我们将使用 `docker-compose` 来编排一个包含 **3个 Master 节点 + 2个 Data 节点** 的生产级集群。

### 2.1 目录结构

创建一个项目目录，例如 `es`，并创建如下结构：
```text
es/
├── docker-compose.yml
├── .env               # 环境变量配置
└── certs/             # (可选) 存放证书
```

### 2.2 配置环境变量 (.env)

在 `.env` 文件中，为 `ELASTIC_PASSWORD` 和 `KIBANA_PASSWORD` 变量指定密码：
```
# 设置 elastic 超级用户的密码（必须包含字母数字，至少6位）
ELASTIC_PASSWORD=elastic123456
# 设置 Kibana 系统用户的密码
KIBANA_PASSWORD=kibana123456
```
密码必须由字母和数字组成，不能包含特殊字符，例如 `!` 或 `@`。


在 `.env` 文件中，将 `STACK_VERSION` 设置为当前 Elastic Stack 版本：
```
# Elastic Stack 版本
STACK_VERSION=8.13.4
```

默认情况下，Docker Compose 配置会在所有网络接口上暴露端口 9200。为避免将端口 9200 暴露给外部主机，在 `.env` 文件中将 `ES_PORT` 设置为 127.0.0.1:9200。这样可以确保 Elasticsearch 只能从宿主机访问：
```
#ES_PORT=9200
ES_PORT=127.0.0.1:9200
```

完整环境变量如下所示：
```ini
# 设置 elastic 超级用户的密码（必须包含字母数字，至少6位）
ELASTIC_PASSWORD=elastic123456
# 设置 Kibana 系统用户的密码
KIBANA_PASSWORD=kibana123456

# Elastic Stack 版本
STACK_VERSION=8.13.4

# ES_PORT=9200
ES_PORT=127.0.0.1:9200

# 集群名称
CLUSTER_NAME=es-cluster
# 内存限制（根据宿主机情况调整）
MEM_LIMIT=1073741824  # 1GB
```
> xpack.security.enabled=false 那么密码可以不用配置


### 2.3 编写 docker-compose.yml

这是核心配置文件，定义了节点角色、网络通信和持久化卷。
```
services:
  # --- Master 节点 1 ---
  es-master-1:
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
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
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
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
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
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
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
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
    image: docker.elastic.co/elasticsearch/elasticsearch:${STACK_VERSION}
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

### 2.4 启动集群

在项目目录下执行：
```bash
docker-compose up -d
```
*注意：首次启动由于需要选举 Master 和初始化集群，可能需要 1-2 分钟。*

---

## 3. 验证与 Kibana 接入

访问 `http://localhost:5601` 即可使用 Kibana 管理你的集群。

---
