在今天的这篇文章中，我们将详细介绍如何使用 Docker Compose 来部署 Neo4j 图数据库。使用 Docker Compose 部署，我们可以方便地定义和运行多容器 Docker 应用程序，把数据持久化、端口映射、网络互联、健康检查等一次性配置到位，使部署 Neo4j 变得更为简单和高效。

## 1. Neo4j 简介

Neo4j 是目前最流行的原生图数据库（Graph Database），专为存储和处理「高度连接」的数据而构建。与关系型数据库用表和行来组织数据不同，Neo4j 以**节点（Node）**、**关系（Relationship）** 和**属性（Property）** 的形式直接存储图结构数据：

- **节点**：代表实体，例如「人」「公司」「文章」，通过**标签（Label）** 分类。
- **关系**：代表实体之间的关联，例如「认识」「任职于」「发表于」，关系有方向、有类型，也可以带属性。
- **属性**：附着在节点或关系上的键值对，用来描述它们的具体信息。

Neo4j 使用声明式图查询语言 **Cypher** 来读写数据，天然适合社交网络、推荐系统、知识图谱、欺诈检测、权限管理、网络拓扑等「关系比数据本身更重要」的场景。它以客户端-服务端（Client/Server）架构运行，通过 **Bolt 协议**（默认 7687 端口）对外提供高性能的二进制通信，同时内置了基于浏览器的可视化管理工具 **Neo4j Browser**（默认 7474 端口）。

Neo4j 分为两个版本：
- **Community（社区版）**：免费开源，单数据库、单实例，适合绝大多数开发、测试与中小规模生产场景。
- **Enterprise（企业版）**：提供多数据库、集群（Causal Clustering）、在线备份、细粒度权限、指标监控等能力，需要许可证。

本文以社区版为例进行部署。

## 2. Docker Compose 简介

Docker Compose 是一个用于定义和运行多容器 Docker 应用程序的工具。通过 Compose，你可以通过一个 YAML 文件来配置应用的服务、网络和数据卷，然后使用一条命令就能创建并启动所有配置中的服务，让组织和管理容器变成一件轻而易举的事情。

在开始之前，首先需要确保已经安装了 Docker Compose，如果没有安装或者不熟悉 Compose，具体可以查阅 [Docker 实战：使用 Docker Compose 实现高效的多容器部署](https://smartsi.blog.csdn.net/article/details/138414972)。

## 3. 部署前必须了解的几个概念

在动手写 `docker-compose.yml` 之前，作为运维我们需要先搞清楚 Neo4j 官方镜像对外暴露的 **挂载点**、**端口** 和 **配置方式**，这也是最容易踩坑的地方。

### 3.1 挂载点（Mount Points）

Docker 容器是临时的（ephemeral），容器一旦被删除，写入容器内部的数据就会全部丢失。因此 **必须** 把存储挂载到容器内来实现数据持久化。Neo4j 官方镜像识别如下挂载点（均为可选，但 `/data` 对生产环境是必需的）：

| 挂载点 | 权限 | 说明 |
| --- | --- | --- |
| `/data` | 读写 | 数据库数据文件的存储目录，**持久化的核心**。不挂载 `/data` 一旦容器异常将造成不可恢复的数据丢失。 |
| `/logs` | 读写 | Neo4j 日志输出目录（`neo4j.log`、`debug.log`、`query.log` 等）。 |
| `/conf` | 读 | 配置文件目录，包含 `neo4j.conf`、`user-logs.xml`、`server-logs.xml`。 |
| `/plugins` | 读 | 插件目录，例如 APOC、Graph Data Science（GDS）。 |
| `/import` | 读 | CSV 等可导入文件的目录，供 `LOAD CSV` 和 `neo4j-admin import` 使用。 |
| `/licenses` | 读 | 企业版许可证文件目录。 |
| `/ssl` | 读 | SSL 证书目录，用于消息加密。 |
| `/metrics` | 写 | 企业版指标输出目录。 |

### 3.2 端口

Neo4j 服务端对外提供三类通信端口：

| 端口 | 协议 | 用途 |
| --- | --- | --- |
| `7474` | HTTP | Neo4j Browser 可视化管理界面 & HTTP API |
| `7687` | Bolt | 驱动程序（Driver）与 `cypher-shell` 使用的二进制协议端口 |
| `7473` | HTTPS | 启用 TLS 加密后的 HTTP 访问端口（默认关闭） |

### 3.3 通过环境变量修改配置

Neo4j 镜像默认配置是面向「学习用途」的，内存分配非常保守（页缓存和堆内存默认都只有 `512M`），生产环境必须调优。任何 `neo4j.conf` 中的配置项都可以通过环境变量传入，转换规则如下：
- 前缀加上 `NEO4J_`；
- 配置项中的点号 `.` 转换为下划线 `_`；
- 配置项中原有的下划线 `_` 需要写成两个下划线 `__`。

举几个例子：

| neo4j.conf 配置项 | 对应环境变量 |
| --- | --- |
| `server.memory.pagecache.size` | `NEO4J_server_memory_pagecache_size` |
| `server.memory.heap.max_size` | `NEO4J_server_memory_heap_max__size` |
| `server.default_listen_address` | `NEO4J_server_default__listen__address` |

此外还有几个专用的特殊环境变量：

- `NEO4J_AUTH`：设置初始用户名和密码，格式为 `neo4j/<password>`。社区版只支持 `neo4j` 这一个内置用户，用户名必须是 `neo4j`；密码中不能包含斜杠 `/`。设置为 `none` 可关闭鉴权（仅限本地测试）。
- `NEO4J_PLUGINS`：需要自动下载并安装的插件列表，格式为 JSON 数组，例如 `'["apoc"]'`。
- `NEO4J_ACCEPT_LICENSE_AGREEMENT`：使用企业版镜像时必须设置为 `yes` 以接受许可协议。

> 配置的优先级从高到低为：**环境变量 > `/conf` 挂载卷中的配置文件 > 镜像默认配置**。也就是说，如果同时用环境变量和 `neo4j.conf` 设置了同一项，环境变量会覆盖配置文件。

### 3.4 部署架构总览

本次部署的整体结构如下：Neo4j 容器加入公共网络 `pub-network`，通过端口映射对外提供 HTTP 与 Bolt 服务，同时把数据、日志、配置、导入、插件目录以绑定挂载（Bind Mount）的方式持久化到宿主机项目目录。
```mermaid
graph TB
    Client[客户端/浏览器]
    Browser[Neo4j Browser]
    Driver[应用程序 Driver]

    subgraph Host[宿主机 /opt/workspace/docker/neo4j]
        subgraph Container[neo4j 容器]
            HTTP[HTTP 7474]
            Bolt[Bolt 7687]
            DB[(Neo4j 数据库)]
        end
        DataDir[data 目录]
        LogDir[logs 目录]
        ConfDir[conf 目录]
        ImportDir[import 目录]
        PluginDir[plugins 目录]
    end

    Network[pub-network 公共网络]

    Client --> Browser
    Client --> Driver
    Browser --> HTTP
    Driver --> Bolt
    HTTP --> DB
    Bolt --> DB
    DB --> DataDir
    DB --> LogDir
    DB --> ConfDir
    DB --> ImportDir
    DB --> PluginDir
    Container --> Network
```

## 4. Docker Compose 部署 Neo4j

接下来，我们将一步步通过 Docker Compose 来部署 Neo4j。

### 4.1 创建项目目录

首先为项目创建一个目录。在这里，我们在自己的工作目录 `/opt/workspace/docker` 下创建一个名为 `neo4j` 的项目：

```shell
smartsi@localhost docker % mkdir neo4j
smartsi@localhost docker % cd neo4j
```

> 该目录是应用程序镜像的上下文，建议只包含用于运行该项目所需的资源（Compose 文件、挂载的数据/配置目录等）。

### 4.2 构建 Compose 文件

Docker Compose 简化了对整个应用程序堆栈的控制，使得在一个易于理解的 YAML 配置文件中轻松管理服务、网络和数据卷。在 `neo4j` 项目目录下创建一个 `docker-compose.yml` 文件，如下所示：

```
services:
  neo4j:
    image: neo4j:5.25-community          # 指定镜像及版本
    container_name: neo4j         # 自定义容器名，便于识别
    environment:
      NEO4J_AUTH: neo4j/admin123         # 初始用户名/密码（用户名必须是 neo4j）
      NEO4J_server_memory_pagecache_size: 1G   # 页缓存
      NEO4J_server_memory_heap_max__size: 1G   # JVM 堆最大值
      NEO4J_PLUGINS: '["apoc"]'          # 自动下载并安装 APOC 插件
    ports:
      - "7474:7474"    # HTTP / Neo4j Browser
      - "7687:7687"    # Bolt 协议
    volumes:
      - $PWD/data:/data          # 数据库文件（持久化核心）
      - $PWD/logs:/logs          # 日志
      - $PWD/conf:/conf          # 配置文件 neo4j.conf
      - $PWD/import:/import      # CSV 导入目录
      - $PWD/plugins:/plugins    # 插件目录
    healthcheck:
      test: ["CMD-SHELL", "cypher-shell -u neo4j -p admin123 'RETURN 1' || exit 1"]
      interval: 30s
      timeout: 10s
      retries: 10
      start_period: 30s
    networks:
      - pub-network

networks:  # 网络
  pub-network:
    external: true
```

这个文件定义了一个名为 `neo4j` 的服务，使用 Neo4j 官方社区版镜像，映射了容器的 7474（HTTP）和 7687（Bolt）端口到宿主机，并把数据、日志、配置、导入、插件目录持久化到宿主机。下面详细介绍具体配置。

#### 4.2.1 顶级配置

- `services`：用于定义应用服务。上边的例子只定义了一个服务 `neo4j`，Docker Compose 会将它部署在容器中。
- `networks`：用于声明服务要连接的网络 `pub-network`。`external: true` 表示该网络是在 Compose 文件之外定义的，即它已经存在，Docker Compose 不需要尝试创建它。只要加入这个网络的服务就能实现项目容器间以及跨项目通信，具体可以查阅 [Docker 实战：使用 Docker Compose 部署实现跨项目网络访问](https://smartsi.blog.csdn.net/article/details/138734487)。

#### 4.2.2 service 元素配置

`neo4j` 服务的定义中包含如下指令：
- `image`：指定要使用的 Docker 镜像及版本。这里使用 `neo4j:5.25-community`，锁定具体版本可以在生产环境中提供更高的可控性和可预测性，避免 `latest` 标签随新版本发布而变化带来的不确定性。如果需要企业版能力，可替换为 `neo4j:5.25-enterprise` 并额外设置 `NEO4J_ACCEPT_LICENSE_AGREEMENT=yes`。
- `container_name`：自定义容器名称 `neo4j`，便于在 `docker ps`、`docker logs` 等命令中识别。
- `environment`：通过环境变量以无交互方式初始化 Neo4j 配置。
  - `NEO4J_AUTH: neo4j/admin123`：设置内置用户 `neo4j` 的初始密码为 `admin123`。设置后即可跳过 Neo4j Browser 首次登录时「强制修改密码」的流程。注意用户名固定为 `neo4j`，密码不能包含 `/`。
  - `NEO4J_server_memory_pagecache_size: 1G` 和 `NEO4J_server_memory_heap_max__size: 1G`：把默认的 512M 内存调大。页缓存（pagecache）用于缓存图数据（节点、关系、属性）以减少磁盘 IO，堆内存（heap）用于事务状态、查询执行等。生产环境应根据数据量和机器内存合理设置。
  - `NEO4J_PLUGINS: '["apoc"]'`：让容器启动时自动从网络下载并安装 APOC 扩展库。如果宿主机无法访问外网，可以改为手动把插件 jar 放入挂载的 `plugins` 目录。
- `ports`：将容器端口映射到宿主机端口，使宿主机及外部客户端能够访问 Neo4j。`7474` 是 HTTP 端口，用于访问 Neo4j Browser 和 HTTP API；`7687` 是 Bolt 端口，用于驱动程序和 `cypher-shell` 通信。
- `volumes`：实现数据持久化的关键部分。使用 `$PWD/xxx` 绑定挂载，把宿主机项目目录下的 `data`、`logs`、`conf`、`import`、`plugins` 分别映射到容器内对应的 `/data`、`/logs`、`/conf`、`/import`、`/plugins`。这样即使容器被删除重建，数据和配置依然保留在宿主机上。
- `healthcheck`：容器健康检查。这里使用 `cypher-shell` 执行一条 `RETURN 1` 来判断数据库是否真正可以接受查询，比单纯用 `neo4j status`（只能反映进程是否存活）更可靠。`start_period: 30s` 给首次启动、初始化数据库留出宽限时间，避免启动阶段被误判为不健康。
- `networks`：将服务连接到 `pub-network` 网络。加入这个网络之后，其它服务就可以通过服务名 `neo4j` 找到并实现容器间以及跨项目的网络访问（内部通信直接使用 `7687` Bolt 端口，无需再映射到宿主机）。

> 出于演示目的，我们直接在 `docker-compose.yml` 中硬编码了密码等敏感信息。在生产环境中，建议使用 Docker Secrets（`NEO4J_AUTH_FILE`）或 `.env` 文件等更安全的方式来管理凭据，避免密码明文出现在配置和版本库中。

### 4.3 创建公共网络

上述配置文件中我们声明加入一个 `pub-network` 的网络，且 `external: true` 表示它必须在 Compose 文件之外已经存在。因此在部署前，需要先创建该网络（如果已创建可跳过）：
```shell
docker network create pub-network
```

### 4.4 部署

在有了 `docker-compose.yml` 文件后，在包含此文件的目录中运行 `docker compose up -d` 命令后台启动服务：
```
smarsi:neo4j smartsi$ docker compose up -d
[+] Running 7/7
 ✔ neo4j Pulled  222.5s
   ✔ 4f4fb700ef54 Pull complete      0.1s
   ✔ b95af4f2d579 Pull complete      216.2s
   ✔ 8861e715dd4a Pull complete      19.9s
   ✔ 81f45aef30b5 Pull complete      2.5s
   ✔ fe4f7fdfab79 Pull complete      2.9s
   ✔ 37a5984a0073 Pull complete      216.9s
[+] Running 1/1
 ✔ Container neo4j  Started
```

首次启动时，Neo4j 需要初始化数据库、下载并安装 APOC 插件，可能需要几十秒时间。可以通过日志观察启动过程：
```
smarsi:neo4j smartsi$ docker compose logs -f neo4j
...
neo4j  | Installing Plugin 'apoc' from /var/lib/neo4j/labs/apoc-*-core.jar to /plugins/apoc.jar
neo4j  | Applying default values for plugin apoc to neo4j.conf
neo4j  | Changed password for user 'neo4j'. IMPORTANT: this change will only take effect if performed before the database is started for the first time.
neo4j  | 2026-12-29 16:30:30.495+0000 INFO  Logging config in use: Embedded default config 'default-user-logs.xml'
neo4j  | 2026-12-29 16:30:30.499+0000 INFO  Starting...
neo4j  | 2026-12-29 16:30:31.029+0000 INFO  This instance is ServerId{b43d9408} (b43d9408-8fe6-439e-aad4-1f52357d1608)
neo4j  | 2026-12-29 16:30:31.679+0000 INFO  ======== Neo4j 5.25.1 ========
neo4j  | 2026-12-29 16:30:34.226+0000 INFO  Anonymous Usage Data is being sent to Neo4j, see https://neo4j.com/docs/usage-data/
neo4j  | 2026-12-29 16:30:34.274+0000 INFO  Bolt enabled on 0.0.0.0:7687.
neo4j  | 2026-12-29 16:30:34.628+0000 INFO  HTTP enabled on 0.0.0.0:7474.
neo4j  | 2026-12-29 16:30:34.629+0000 INFO  Remote interface available at http://localhost:7474/
neo4j  | 2026-12-29 16:30:34.631+0000 INFO  id: 7F238C3E38AA600AB840BD348BABA5CCCEB59CDC244E3F2CE967A4C8D9CCA09B
neo4j  | 2026-12-29 16:30:34.632+0000 INFO  name: system
neo4j  | 2026-12-29 16:30:34.632+0000 INFO  creationDate: 2026-12-29T16:30:32.635Z
neo4j  | 2026-12-29 16:30:34.632+0000 INFO  Started.
```
看到 `Neo4j started.` 即表示服务端已经启动完成。

### 4.5 验证部署

**第一步：检查容器状态**

使用以下命令检查容器状态，重点关注 `STATUS` 列的健康状态：
```
smarsi:neo4j smartsi$ docker compose ps
NAME      IMAGE                  COMMAND                   SERVICE   CREATED         STATUS                   PORTS
neo4j     neo4j:5.25-community   "tini -g -- /startup…"   neo4j     4 minutes ago   Up 4 minutes (healthy)   0.0.0.0:7474->7474/tcp, [::]:7474->7474/tcp, 0.0.0.0:7687->7687/tcp, [::]:7687->7687/tcp
```
当 `STATUS` 显示为 `Up ... (healthy)` 时，说明健康检查已经通过，数据库可以正常接受查询。

**第二步：通过 Neo4j Browser 访问**

在浏览器中打开 `http://localhost:7474`，会看到 Neo4j Browser 登录界面，使用如下连接信息登录：

- Connect URL：`bolt://localhost:7687`
- Username：`neo4j`
- Password：`admin123`（在 `docker-compose.yml` 中设置）

![](img-neo4j-install-1.png)

![](img-neo4j-install-2.png)

登录成功后即可在 Browser 中执行 Cypher 语句，例如创建几个节点和关系来做一次冒烟测试：

```cypher
CREATE (a:Person {name: 'Alice'})-[:KNOWS]->(b:Person {name: 'Bob'});
MATCH (n) RETURN n;
```

![](img-neo4j-install-3.png)

**第三步：通过 cypher-shell 命令行访问**

也可以直接进入容器使用 `cypher-shell` 验证：
```shell
smarsi:neo4j smartsi$ docker exec -it neo4j cypher-shell -u neo4j -p admin123
Connected to Neo4j using Bolt protocol version 5.6 at neo4j://localhost:7687 as user neo4j.
Type :help for a list of available commands or :exit to exit the shell.
Note that Cypher queries must end with a semicolon.
neo4j@neo4j> MATCH (n) RETURN count(n) AS nodes;
+-------+
| nodes |
+-------+
| 2     |
+-------+

1 row
ready to start consuming query after 35 ms, results consumed after another 0 ms
neo4j@neo4j>
neo4j@neo4j> :exit
```

**第四步：验证数据持久化**

数据持久化是生产部署的关键。可以在 Browser 中写入一些数据后，删除并重建容器，确认数据依然存在：
```
smartsi@localhost neo4j % docker compose down
smartsi@localhost neo4j % docker compose up -d
```

由于数据保存在宿主机 `data` 目录（挂载到容器 `/data`），重建容器后再次查询，之前写入的节点和关系依然完好无损。至此，一个具备数据持久化、健康检查和公共网络互联的 Neo4j 服务就部署完成了。
