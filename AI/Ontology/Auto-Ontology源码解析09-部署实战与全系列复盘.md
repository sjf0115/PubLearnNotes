# Auto Ontology 源码解析 09（收官）｜部署实战与全系列复盘：把闭环跑起来，把哲学收回来

> 系列第 09 篇，也是最后一篇。前八篇我们自内而外走完了 Auto Ontology：元数据摄取（02）、语义编译的每表与跨表 Pass（03/04）、ReAct 问答 Agent（05）、可回答性检查（06）、PII 与 KumoRFM 两套特种能力（07）、以及对外服务与 Ossie 互操作（08）。第 01 篇立的flag——「从企业元数据自动编译本体、再让 Agent 基于本体问数」——至此每一块都拆到了源码级。
>
> 这一篇做两件事：**先把系统真正跑起来**（环境变量矩阵、Docker 镜像、compose 拓扑、schema 版本闸、Helm/K8s 发布），再把散落在九篇里的设计哲学**收束成几条可复用的工程原则**。部署这一层看似是「配置活」，但 Auto Ontology 在这里的注释密度依然惊人——因为「一个进程该不该在 schema 不匹配时启动」「容器健康检查该探活还是探就绪」「迁移该由谁跑」这些问题，每一个答错都会让系统以「最坏的方式」静默失败。

---

## 一、环境变量矩阵：四大模型角色 + 一组默认回退

`.env.example` 有 220 行，是整个系统配置的地图。最核心的设计是**模型端点的「三元组 + 默认回退」**。

系统有四个模型角色（第 05 篇讲 ReAct 时提过）：`REASONING`（主推理）、`NON_REASONING`（实体抽取等轻量任务）、`EMBED`（嵌入）、`RERANK`（重排）。每个角色是一个三元组：

```
<PREFIX>_ENDPOINT (URL) / <PREFIX>_API_KEY / <PREFIX>_MODEL
```

关键规则：**任何一个字段没设，就回退到对应的 `DEFAULT_MODELS_` 值**。所以一组 `DEFAULT_MODELS_` 三元组就能为所有角色提供共享的 endpoint/key/model，你只需单独设置那些「需要和默认不同」的字段。

```bash
# 默认三元组——下面每个角色的每个字段的回退源
DEFAULT_MODELS_API_KEY=nvapi-...
DEFAULT_MODELS_ENDPOINT=https://integrate.api.nvidia.com/v1
DEFAULT_MODELS_MODEL=nvidia/nemotron-...

# EMBED 必须显式设置：不设就会回退到上面的 chat 模型，而嵌入和检索必须用同一个模型
EMBED_MODEL=nvidia/nemotron-...-embed-1b

# RERANK 的 endpoint 不同：NVIDIA API catalog 的重排服务在 ai.api.nvidia.com，不是 integrate
RERANK_ENDPOINT=https://ai.api.nvidia.com/v1/retrieval/.../reranking
```

两个必须记住的坑写在注释里：**EMBED 必须显式设**（摄取和查询要用同一个嵌入模型，否则向量空间不一致，检索全乱）；**RERANK 的 endpoint 域名不同**（`ai.api.nvidia.com` 而非 `integrate.api.nvidia.com`）。

### 1.1 存储、网关与凭证

- **Postgres/pgvector**：`POSTGRES_HOST/PORT/USER/PASSWORD/DATABASE`。注意 compose 里有个「主机端口 vs 网络内端口」的区分——`.env` 的 `POSTGRES_PORT` 是主机侧映射，容器内永远是 `5432`。
- **`CONNECTION_STRINGS`**：要摄取的源库连接串（Snowflake/Postgres 等），这是第 02 篇多源连接器的输入。
- **网关与凭证**：`APP_URL`（用户访问的确切 origin）、`AUTO_ONTOLOGY_MCP_PUBLIC_URL`（MCP 服务公网 origin，Better Auth 把 access token 绑到 `${URL}/mcp`，必须和客户端连的 URL 精确一致）、`AUTO_ONTOLOGY_ADMIN_EMAIL/PASSWORD`（首个 admin）、`AUTH_SECRET`。
- **Vault（可选）**：四个必需变量全设齐，连接凭证才存进 Vault 而非 catalog 行；**部分配置被忽略、当作未加密**——这是一个「全有或全无」的安全开关，不留半吊子状态。
- **KumoRFM（可选）**：`KUMO_RFM_API_KEY` 是「打开预测分支」的总开关（启动时评估一次），不设就彻底禁用 KumoRFM；`KUMO_MAX_TABLES/ROWS_PER_TABLE/PREVIEW_ROWS/ENTITIES` 是第 07 篇讲过的构图预算。

### 1.2 一组「成本 vs 正确性」的功能开关

`.env.example` 里有一批默认关闭的开关，它们全在做同一笔交易——**用「始终发生的查询成本」换「抓住静默错误的能力」**：

| 开关 | 默认 | 权衡 |
| --- | --- | --- |
| `DB_PROBE_PROACTIVE` | off | 每个带分类过滤的查询跑几次廉价 DISTINCT 探测，抓错误字面量 |
| `DB_PROBE_JSONB_PATH_CHECK` | off | 对 JSONB `->`/`->>` 跑 `jsonb_object_keys` 探测，抓幻觉 key（仅 PG） |
| `DB_PROBE_JOIN_PATH_CHECK` | off | 对 SEMANTIC_FK 图跑存在性检查，抓两个「看着像」的标识列之间的幻觉 join |
| `PREVENT_SEMANTIC_FK_DB_QUERIES` | false | 设 true 则推断外键只凭名字和描述接受、不查数据（仓库查询太贵时） |
| `DETECT_VACUOUS_GROUP_BY` | —— | 拒绝「按每行已唯一的列 GROUP BY」这种聚合恒等于空操作的 SQL；元数据不全时会误伤 |
| `HUB_SIBLING_EXPANSION_ENABLED` | off | 拉进与锚表共享 hub 的表，避免描述弱的结构相关表被过早丢弃（多花 Neo4j + 嵌入成本） |

还有一对「必须联动」的开关值得单独点名：`INTENT_VALIDATION_JOINS_VALIDATED_ELSEWHERE` 默认跟随 `DB_PROBE_JOIN_PATH_CHECK`——当那个确定性检查开着时，join 合法性已被覆盖，这个 LLM 检查就用更宽松的措辞；关掉时它回退到自己判合法性。注释明确警告：**「`INTENT_VALIDATION_JOINS_VALIDATED_ELSEWHERE=true` 且 `DB_PROBE_JOIN_PATH_CHECK=false`」是不推荐的组合，那样就没有任何东西检查 join 合法性了。**

`load_env()` 本身极简（`env.py` 只有 18 行）：从仓库根的 `.env` 加载进进程环境。所有入口（server、ingestion service、migrate）共享这一步。版本号 `get_app_version()` 的优先级是：`APP_VERSION` 环境变量（Helm chart 从 chart 版本注入，好和前端头部显示的版本一致）→ 已安装包版本 → `"unknown"`。

> 【配图位 1】环境变量矩阵总览：中心「DEFAULT_MODELS 三元组」向四个模型角色（REASONING/NON_REASONING/EMBED/RERANK）回退，旁挂存储（Postgres/pgvector）、源库（CONNECTION_STRINGS）、网关凭证、Vault、KumoRFM、功能开关六组。用「回退箭头 + 分组色块」。

---

## 二、Docker 镜像：多阶段、非 root、一个分派入口

`Dockerfile`（155 行）是一个教科书级的生产镜像，几个点值得逐一看：

### 2.1 多阶段 + uv，且版本要成对 bump

- **两阶段**：builder 装依赖闭包到 `/opt/venv`，runtime 只拷贝 `/opt/python` 和 `/opt/venv` + 源码，镜像干净。
- **用 uv 而非 pip**：`uv sync --no-dev --no-install-project`，带 `--mount=type=cache` 缓存层。
- **Python 与 uv 版本必须成对 bump**：注释写得很直白——镜像用的是 uv 托管的 CPython，而每个 uv 发布只认它被 cut 时存在的 patch 版本，所以 `PYTHON_VERSION=3.12.16` 需要 `uv >= 0.13`，否则构建失败。`UV_PYTHON` 覆盖 `.python-version`（那是给本地开发用的 `"3.12"`），保证镜像拿到的是精确的 `PYTHON_VERSION`。

### 2.2 构建期就校验权限资源

runtime 阶段有一行「让构建失败」的自检：

```dockerfile
RUN python -c "from auto_ontology.server.users.permissions import permissions_for_role; \
    assert 'group:read' in permissions_for_role('admin')"
```

如果生成的权限资源缺失或非法，**镜像直接构建失败**——把一个本该在运行时才暴露的配置错误，提前到了构建期。

### 2.3 一个镜像，三种模式

entrypoint 是个分派器，用第一个参数在三种模式间选择：

```sh
mode="${1:-server}"
case "$mode" in
  server)            exec python -m auto_ontology.server ;;
  ingestion_service) exec python -m auto_ontology.ingestion_service ;;
  migrate)           exec alembic upgrade head ;;   # 只拥有 public schema
esac
```

同一个镜像既能当后端、又能当摄取服务、还能当一次性迁移 Job——靠 `command` 区分。非 root 运行（`auto_ontology` 用户，uid 1000），用 `tini` 做 init 收尸僵尸进程。

### 2.4 健康检查：探活，不探就绪

`HEALTHCHECK` 探的是 `/api/health/live` 而**不是** `/api/health`，理由是一整段注释：后者是**就绪探针**，它查 Postgres，库不可达时返回 503。Docker 没有「就绪」概念，HEALTHCHECK 只产生一个二元的容器状态，所以把它指向就绪探针会让「一次数据库抖动」把容器标记为 unhealthy，进而让任何 `condition: service_healthy` 的下游（compose 里的前端）拒绝启动——**明明后端跑得好好的**。重启进程修不了「数据库不可达」，这正是 health router 把 live 和 ready 拆开的原因。

---

## 三、compose 拓扑：迁移竞态与健康门

`docker-compose.yml`（178 行）定义了完整拓扑：`postgres`(pgvector/pg17) + `pgadmin` + `auto-ontology`(后端) + `ingestion-service` + `auto-ontology-migrate`(一次性) + `frontend-migrate`(一次性) + `auto-ontology-frontend`。

最值得学的是**迁移竞态的处理**。后端 `depends_on` 迁移 Job 用的是 `service_completed_successfully`：

```yaml
auto-ontology:
  depends_on:
    postgres:
      condition: service_started
    # 没有这条，后端会在 Alembic 跑完之前启动，
    # 于是每个 catalog 调用都 500（UndefinedTable）。
    # auto-ontology-migrate 等的是 service_healthy（更强的门），
    # 所以后端否则总会赢得这场竞态。
    auto-ontology-migrate:
      condition: service_completed_successfully
    ingestion-service:
      condition: service_started
```

两个迁移 Job 分别拥有不同的 schema：**Alembic 拥有 `public`（catalog + 语义层），Prisma 拥有 `frontend`**，两者的 autogenerate 都被过滤到各自的 schema，所以 Alembic 永远不会提议删掉一张 Prisma 表，两者顺序无关。`frontend-migrate` 的包装脚本还有个细节：仅当 `conversation_analytics` 表早于必需的 `user_id` 列时才清空它，然后跑 `prisma db push` 但**不带** `--accept-data-loss`，所以它仍会拒绝删掉 Prisma schema 之外的表。

前端 `depends_on` 后端用的是 `service_healthy`（不只是 started）：因为前端的 seed-admin 会在 boot 时把 admin 用户同步到后端，后端没在 `:3001` 接受连接就会失败。

> 【配图位 2】docker-compose 启动时序：postgres(healthy) → 两个 migrate Job（public/frontend schema，completed_successfully）→ 后端(live 探活) + ingestion-service → 前端(等后端 healthy)。标注「迁移竞态」与「live vs ready」两个关键点。

---

## 四、schema 版本闸：宁可拒绝启动，也不静默 500

`dal/schema_version.py`（182 行）是第 08 篇 `lifespan` 里那句 `require_current_schema()` 的实现，它解决的问题被 docstring 描述为「以最坏的方式静默失败」：

> 进程启动了，`/api/health` 因为连接正常而返回 `200 {"status":"ok"}`，然后每个 catalog 端点都答 `500 UndefinedTable`，而没有任何东西指向病因。

它的规则是「两个调用方，一条规则」：schema 不匹配时**服务器拒绝启动**，且 `/api/health` 报告它。核心是 `SchemaState` 对「数据库说的」和「代码期望的」做比较，`current` 只有在**两者都已知且相等**时才为真——一个未知的 expected（磁盘上找不到迁移）算「不 current」而非「没问题」，因为「一个把迁移藏起来的打包错误应该吵闹，而不是静默放行」。

三个设计点极其见功力：

1. **它刻意不做迁移。** 从应用进程里 apply DDL 会和「每个正在做同样事的副本」竞态，这正是 chart 把迁移跑成独立 Job 的原因。**报告不匹配对任意多个进程都安全；修复它是运维的决定。**
2. **区分「没迁移」和「连不上」。** `SchemaState.unreachable` 与 `applied is None` 分开，因为两者需要不同的建议：一个未迁移的库靠跑迁移修，一个连不上的库不是——告诉运维去迁移一个谁都连不上的库，会把他们带向错误的路。`_is_missing_table` 靠 psycopg 的 `UndefinedTable` **类名**匹配（而非 import），这样换驱动时会降级成「unreachable」这个保守读法，而不是在错误路径里抛新错。
3. **head revision 缓存。** `head_revision()` 用 `lru_cache`，因为迁移脚本不会在一个运行中的进程下改变，而读它们要扫目录 + import 每个版本文件。发现多个 head（分支历史）返回 `None`——运维得先做 merge，这一切才有意义。

`_raise_for` 被拆成独立函数，理由也很实在：**措辞是唯一重要的部分**（它是运维唯一看到的东西），断言它不该需要在每个失败状态下都立起一个数据库。

---

## 五、K8s/Helm 发布：把同一套规则搬上集群

`DEPLOYMENT.md` + `helm/` 走的是 NGC 发布路径。产物发布在公共 NGC Catalog 的 `nvidia` org 下：后端+摄取镜像 `nvcr.io/nvidia/auto-ontology`、前端镜像、MCP 镜像、以及 Helm chart。每个 release 用 chart 版本给镜像打 tag，chart 又把自己的镜像 pin 到那个 tag——**版本三方对齐**。

安装流程的关键点：

- **secret 放进 values 文件**，且要在编辑器里建（而非命令行），好让它们不进 shell history 和进程参数；`chmod 600`；不进 git。
- **`adminEmail`/`adminPassword` 是必需的**：自助注册被禁用，所以它们创建第一个 admin，缺了安装直接失败。
- chart 的 `auto_ontology.waitForCatalogSchema` init container 施加的，正是第四节那条「schema 匹配才让后端启动」的规则——**在进程内为不用 Helm 的人重述一遍**（`python -m auto_ontology.server`、docker compose、裸容器）。livenessProbe 指 `/api/health/live`、readinessProbe 指 `/api/health`，和 Dockerfile 的健康检查哲学一致。

`Makefile` 提供镜像构建/发布与 schema 迁移的封装：`make migrate`（`alembic upgrade head`）、`make migrate-check`（CI 里跑，schema 漂移就失败——「一个提交了 schema 变更却没带迁移的改动，在部署前是隐形的」）、`make migrate-revision`（从 `dal/schema.py` autogenerate）。多架构发布默认 `linux/amd64,linux/arm64`。

---

## 六、全系列复盘：把闭环连起来

九篇走完，Auto Ontology 的完整闭环是这样的：

```
企业元数据
  │  ① 摄取（02）：多源连接器 → Catalog（物理层）
  ▼
Catalog（databases/schemas/tables/columns + FK/joins）
  │  ② 语义编译（03 每表 Pass + 04 跨表 Pass）
  │     每表：Term/ColumnAttribute/SqlAttribute/CustomAnalysis
  │     跨表：SemanticFK、join path、近似拷贝表(siblings)
  ▼
语义层（本体）  ←──（07）PII 检测给敏感列打标、扣值、抹向量
  │  ③ 问答（05 ReAct Agent）
  │     模型自选工具：retrieve / run_sql / submit / grep / predict
  │     确定性四道闸校验 SQL；预算旋钮兜底
  │  ④ 可回答性（06）：抽实体 → 检索候选 → 确定性打覆盖率
  │  ⑤ 预测（07）：predict 工具 → 构图 → text-to-PQL → KumoRFM
  ▼
答案（SQL 结果 / 预测 / 信息性回答）
  │  ⑥ 对外（08）：REST/SSE 服务、信任边界、Ossie 双向互操作
  │  ⑦ 部署（09）：Docker/compose/Helm、schema 版本闸、环境变量矩阵
  ▼
可问答、可预测、可交换的企业本体
```

### 6.1 贯穿九篇的六条工程原则

把这九篇里反复出现的设计决策收束一下，其实是同六条原则在不同层的投影：

**原则一：确定性优先，模型兜底。**
- PII：规则先判，拿不准才叫 LLM（07）。
- 覆盖率打分：0 次 LLM，纯看 ColumnAttribute（06）。
- SQL 校验：四道确定性闸门在模型作答之前（05）。
- PQL：静态 lint + 廉价 parse 挡坏查询，只把真跑不出的错交给修复循环（07）。
> 能用零成本、可解释、可复现的手段解决的，绝不惊动模型或后端。

**原则二：拒绝优于损坏，fail-safe 而非 fail-open。**
- PII 模型犹豫即判敏感、后端不可用即 REVIEW（07）。
- 预测读表失败即拒绝、population 过大即拒绝、图缺表即拒绝（07）。
- Ossie metric 重名拒绝导出、格式嗅探默认走更严的 Ossie 路径防删库（08）。
- schema 不匹配拒绝启动（09）。
> 宁可说「我不确定/我答不了/我不启动」，也不给一个看起来完整实则错误的答案。

**原则三：把「能修」和「修不了」分开，别浪费重试。**
- ReAct 的重复调用计数但不执行、超预算单次作答（05）。
- PQL 修复循环的六类 `break`（population/GPU 容量/后端 500/退化 COUNT…）直接停（07）。
- PII 的 fallback 列不标 processed、下次重试（07）。
> 重试预算要花在「重写有可能修好」的地方，而不是一个再怎么写都改不了的事实上。

**原则四：诚实呈现，不藏错误。**
- 预测结果明说「只给 N 个中的 M 个打了分」（07）。
- SQL 校验的 did-you-mean、tables_not_shown 把问题摊开（05）。
- Budget「拒绝而非截断」，不做「截断到能跑」这种把错误藏起来的事（07）。
> 一个在切片上算出、却当成全体呈现的总数，是读者看不出来的错误——所以宁可标注，不可粉饰。

**原则五：旁路增强不连累主干。**
- PII 环节失败不标记 ingest/compilation 失败（07）。
- 预测失败返回优雅 dict，聊天不硬报错（07）。
- 导出连不上库就降级用保存的方言、embed key 缺失就跳过 flush（08）。
> 特种能力永远是增强，不是主链依赖；一个可选环节的故障不该拖垮整条流水线。

**原则六：明确边界，各司其职。**
- 认证在网关、授权在 FastAPI，用「无头即不检查」把「私网可信」写进逻辑（08）。
- 迁移由独立 Job 跑、应用进程只报告不修复（09）。
- Alembic 拥有 public、Prisma 拥有 frontend，互不越界（09）。
- 探活归探活、探就绪归就绪（09）。
> 每个组件只做自己该做的事，把「谁负责什么」显式地写进代码结构，而不是靠约定。

### 6.2 这套系统给「AI 应用工程」的启示

如果把 Auto Ontology 当成一个「企业级 AI 应用」的样本来读，它最大的启示是：**真正难的不是让模型跑起来，而是让模型跑不起来的时候，系统依然诚实、安全、可运维。**

九篇源码里，模型调用只占一小部分，包裹它的是一层又一层确定性护栏、预算闸、fail-safe 兜底、版本门、信任边界。这恰恰是「demo」和「生产系统」的分水岭。ReAct Agent 那段 docstring 说得好——它既是线上服务，又是 RL 环境，trajectory 即训练数据。**一个好的 AI 系统架构，会让「运行时」和「可改进性」共用同一套代码路径**，而不是两套。

---

## 七、本篇复盘：部署坑清单

1. **EMBED 三元组必须显式设。** 不设会回退到 chat 模型，而摄取和查询必须用同一个嵌入模型，否则向量空间不一致、检索全乱。
2. **RERANK 的 endpoint 域名不同。** 在 `ai.api.nvidia.com` 而非 `integrate.api.nvidia.com`，照抄默认三元组的 endpoint 会 404。
3. **Python 与 uv 版本要成对 bump。** 镜像用 uv 托管的 CPython，`PYTHON_VERSION` 指定的 patch 版本必须被该 uv 发布认识，否则构建失败。
4. **Docker HEALTHCHECK 探 live，不探 ready。** 探就绪探针会让一次数据库抖动把容器标 unhealthy，连累 `service_healthy` 的下游拒绝启动。live/ready 必须拆开。
5. **后端要等迁移 `service_completed_successfully`。** 否则后端在 Alembic 跑完前启动，每个 catalog 调用都 500（UndefinedTable），且没有指向病因的线索。
6. **迁移别由应用进程做。** 多副本会互相竞态 apply DDL。应用只「报告不匹配并拒绝启动」，修复交给独立 Job / 运维。
7. **schema 闸要区分「没迁移」和「连不上」。** 两者建议相反：前者跑迁移，后者不是——别把运维指向错误的路。`UndefinedTable` 靠类名匹配，换驱动时降级成保守的「unreachable」。
8. **两个 schema 的迁移工具要各管各的。** Alembic 管 public、Prisma 管 frontend，autogenerate 都过滤到自己 schema，否则一方会提议删另一方的表。
9. **`INTENT_VALIDATION_JOINS_VALIDATED_ELSEWHERE=true` + `DB_PROBE_JOIN_PATH_CHECK=false` 是危险组合。** 那样没有任何东西检查 join 合法性。这两个开关默认联动，别手动拆散。
10. **Vault 是「全有或全无」。** 四个必需变量没设齐就当作未加密，不留半配置状态；secret 放 values 文件并 `chmod 600`，别进命令行/shell history/git。
11. **admin 邮箱/密码是安装必需项。** 自助注册被禁用，缺了 Helm 安装直接失败；用户若非通过 `localhost:3000` 访问，`appUrl` 要设成那个确切 origin。
12. **CI 里要跑 `make migrate-check`。** 一个提交了 schema 变更却没带迁移的改动，在部署前是隐形的——`alembic check` 让它当场失败。

---

## 八、结语：九篇之后

从第 01 篇的架构总览，到这一篇的部署与复盘，我们把 NVIDIA Auto Ontology 从「企业元数据」到「可问答、可预测、可交换的本体」这条完整闭环，逐块拆到了源码级。

如果要用一句话概括这九篇的收获：**Auto Ontology 的价值不在于它会调多少个模型，而在于它用大量确定性工程，把「不可靠的模型」包裹成了一个「可靠的系统」。** 规则兜在模型前面、护栏立在作答之前、拒绝优于损坏、诚实优于粉饰、边界清晰各司其职——这些原则不属于某个具体模块，而是贯穿摄取、编译、问答、预测、服务、部署每一层的共同底色。

这也是我们做企业级 AI 应用时，最该从这个项目里带走的东西。

> 全系列完。九篇文章均基于 `NVIDIA/auto-ontology` 最新源码逐段校准，插图将以占位符标注的位置后续统一补齐。
