# Auto Ontology 源码解析 01｜总览与架构：一台"两阶段"的语义编译机

> 这是《NVIDIA Auto Ontology 源码解析》系列的第 1 篇。整个系列以仓库真实源码为唯一依据（`auto-ontology-server` v1.3.0，Python 3.12+），逐模块拆解这套"从企业元数据自动编译本体、再让 Agent 基于本体问数"的引擎是如何落地的。本篇先把全局骨架讲清楚：它到底由哪几个进程组成、代码怎么分层、四个模型角色各自负责什么、以及那些藏在启动流程里的信任边界。

---

## 一、先想清楚：它解决的到底是什么问题

做过 Data Agent 的人都有体会：让模型回答"上季度华东区收入增长了多少"，真正难的地方从来不是 SQL 语法，而是**"收入"这个词到底指向哪个口径**。销售系统里的签约额、订单系统里的实付金额、财务系统里的确认收入，三个数字都"合法"，却不能互相替换。Agent 如果只靠字段名去猜，返回的结果越流畅，业务风险反而越隐蔽。

Auto Ontology 的核心主张是：**在 Agent 和物理数据之间，插入一层"经过治理、可检索、可核查"的本体（Ontology）**。这层本体回答六个问题——

| 问题 | 本体元素 | 在代码里的载体 |
| --- | --- | --- |
| 这是什么意思？ | Concept（术语） | term：名称、描述、同义词 |
| 它存在哪？ | Mapping（映射） | column attribute：把术语绑定到具体表列 |
| 它和谁相连？ | Relationship（关系） | semantic foreign key：声明主外键 + 推断并经数据验证的连接 |
| 怎么算？ | Metric（指标） | SQL attribute：挂在术语下、经审核的 SQL 片段 |
| 从哪来？ | Lineage（血缘） | 每个术语/属性都回指源表源列，每个答案都返回其 SQL |
| 能不能用？ | Certification（认证） | 专家审核后标记为 reviewed |

理解这六个元素，就理解了后面所有篇章的落点。整个仓库干的活，可以粗暴地概括成两件事：**把这六个元素从元数据里"编译"出来（Generate 阶段）**，以及**让 Agent 用这六个元素把自然语言问题"编译"成可核查的 SQL（Answer 阶段）**。

> 【配图位 1】两阶段引擎总览：Generate（元数据 → 本体）与 Answer（问题 → SQL），中间以 Postgres+pgvector 里的本体为交接点。

---

## 二、进程拓扑：四个服务 + 两个一次性迁移作业

很多人第一眼以为这是个"单体 Python 应用"，其实不是。打开 `docker-compose.yml` 会发现，一套完整部署由**四个常驻服务**和**两个一次性 Job** 组成，端口划分是理解全局的第一把钥匙：

| 组件 | 技术栈 | 职责 | 端口 |
| --- | --- | --- | --- |
| Frontend | Next.js + Better Auth + Prisma | Web UI（Chat/Catalog/Analytics/Settings）、鉴权与 RBAC、对外 API 网关 | 3000 |
| Backend | FastAPI（Python 3.12+）+ LangChain | text-to-SQL Agent、catalog 与 ontology API | 3001 |
| Ingestion service | FastAPI（Python 3.12+） | 元数据摄取与语义编译 | 3002 |
| MCP server | FastMCP | 对外只读 Agent 工具（独立子项目） | 3003 |
| Postgres + pgvector | PostgreSQL 17 | catalog、ontology、应用数据、向量库 | 5432 |

这里有个**极易被忽视、却决定生产安全的设计**：3000 和 3003 是"公网可达"的入口，而 **3001（Backend）和 3002（Ingestion）必须待在私有网络里**。原因在 `auto_ontology/server/identity.py` 里写得明明白白：

```python
INTERNAL_USER_HEADER = "x-auto-ontology-user-id"

def resolve_internal_user(request: Request, *, required: bool) -> str | None:
    """Return the Auto Ontology user id supplied by the trusted private gateway.

    FastAPI must not be publicly reachable because the header is not
    independently authenticated here.
    """
    user_id = (request.headers.get(INTERNAL_USER_HEADER) or "").strip()
    ...
```

也就是说，**Backend 完全信任 Next.js 网关转发过来的 `x-auto-ontology-user-id` 头，自己不做二次鉴权**。而 Ingestion service 的 `ingest / delete / reset / compile` 等端点更是**完全没有鉴权**。一旦你把 3001/3002 直接暴露到公网，等于把"以任意用户身份操作"和"随意重置语义层"的钥匙交了出去。这条信任边界是整个部署里最需要提前规划的地方。

再看数据流：浏览器和 REST 脚本走 3000，MCP 客户端走 3003——但 3003 并不直接持有数据库凭证，它只是**以登录用户身份回调 3000 的公开 API**。这种分层把"Agent 会用哪些工具"和"当前用户有权访问什么"彻底解耦。

> 【配图位 2】服务拓扑与信任边界：标出公网入口（3000/3003）与私有网络（3001/3002），以及 `x-auto-ontology-user-id` 头的转发路径。

### 两个迁移作业：为什么要拆成 Alembic 和 Prisma 两份

`docker-compose.yml` 里有两个 `restart: "no"` 的一次性 Job，值得单独拎出来讲，因为它体现了**多语言栈共存时的 schema 所有权划分**：

- `auto-ontology-migrate`（`command: ["migrate"]`）：跑 Backend 的 Alembic 迁移，**独占 `public` schema**（catalog + 语义层）。
- `frontend-migrate`（`prisma/migrate.sh`）：跑 Prisma `db push`，**独占 `frontend` schema**（用户、会话、设置）。

compose 文件的注释点破了要害：Alembic 的 autogenerate 被过滤到只管自己的 `public`，**这样它永远不可能提议删除一张 Prisma 表**。两套 ORM 各管一摊、互不越界，是 Python 后端 + Next.js 前端共用一个 Postgres 时避免"互相删表"事故的关键工程约束。

启动顺序上还有个细节：Backend 依赖 `auto-ontology-migrate` 的 `service_completed_successfully`（而非仅仅 `service_started`）。注释解释了原因——否则 Backend 会在 Alembic 跑完之前启动，每个 catalog 调用都 500（UndefinedTable）。这类"用更强的健康门控避免竞态"的做法，在生产编排里非常典型。

---

## 三、代码地图：11.4 万行是怎么分层的

`auto_ontology/` 包下 433 个 Python 文件、约 11.4 万行代码，按职责分成清晰的几层。先建立这张地图，后面每一篇都能对号入座：

```
auto_ontology/
├── connectors/        # 10 种数据源的统一抽象（Postgres/MySQL/Databricks/...）
├── catalog/           # 元数据摄取：抽 schema/主外键/query history，sqlglot 解析
├── semantic/          # 语义编译核心：每表 pass + 跨表 pass，产出本体
├── retrieval/         # 问答核心：text_to_sql（ReAct）、entity_coverage、kumo、interactive
├── pii_detection/     # PII 检测：规则优先 + LLM 兜底
├── vdb/               # 向量库封装（pgvector）
├── dal/               # 数据访问层：terms/attributes/tags/model_interchange(Ossie)...
├── server/            # FastAPI 后端：chat/terms/connections/... 各 router
├── ingestion_service/ # 摄取与语义编译服务（独立进程，3002）
├── infra/             # feature flags、postgres 基础设施
└── utils/             # 模型配置、embedding、rerank、llm_invoke 等横切能力
```

`mcp/` 是一个**独立子项目**（有自己的 venv 和 CI），所以 `pyproject.toml` 的 pytest 配置里专门 `--ignore=mcp`，并在注释里解释：否则 `pythonpath = ["."]` 会让 `mcp/` 目录以命名空间包的形式遮蔽掉已安装的 mcp SDK。这是个很典型的"目录名和依赖名撞车"的坑，作者用一行 addopts 规避了它。

按两阶段划分，这条地图可以这样读：

- **Generate 阶段**：`connectors/` → `catalog/` → `semantic/`（→ `pii_detection/`、`vdb/`）
- **Answer 阶段**：`retrieval/`（text_to_sql 的 ReAct 循环）→ `server/chat/`
- **对外服务**：`server/`（REST）、`mcp/`（MCP）、`dal/model_interchange.py`（Ossie 导入导出）

> 【配图位 3】代码地图分层：按 Generate / Answer / 服务三大块给目录着色。

---

## 四、四个模型角色：一套优先级链解析所有 endpoint

Auto Ontology 把 LLM 能力抽象成**四个角色**，而不是散落各处的"某个模型"。这四个角色贯穿全系列：

| 角色 | nvapi- 默认模型 | 负责什么 |
| --- | --- | --- |
| REASONING | `nvidia/nemotron-3.5-lightning-30b-a3b` | 跑问答 Agent、check_answerable、构建本体、检测 PII |
| NON_REASONING | `nvidia/nemotron-3.5-lightning-30b-a3b` | 改写追问、规划图表、写预测用的 PQL、跑交互式分析的快步骤 |
| EMBED | `nvidia/nemotron-3.5-embed-1b` | 把表/列/术语/SQL 属性索引进 pgvector，并把问题匹配到它们 |
| RERANK | `nvidia/nemotron-3.5-rerank-8b` | 编译时为桥表 SQL 属性挑选归属术语；**问答阶段不用它** |

这套角色是如何解析成真实的 endpoint/key/model 的？答案全在 `auto_ontology/utils/model_config.py`。它的设计非常值得学习——**每个角色是一个 `<PREFIX>_<FIELD>` 三元组（ENDPOINT / API_KEY / MODEL），解析遵循一条四级优先级链**：

```python
def resolve(prefix: str, field: str) -> str:
    """Order of precedence: the <prefix>_<field> env var, then the shared
    DEFAULT_MODELS_<field>, then a built-in default chosen by whether the
    triplet's API key is an sk- or nvapi- key."""
    key = f"{prefix}_{field}"
    return os.environ.get(key, "") or _default(field) or _builtin_default(prefix, key)
```

拆开来看这条链：

1. **先查角色专属变量**：比如 `REASONING_MODEL`，设了就用它。
2. **回落到共享默认**：`DEFAULT_MODELS_<FIELD>`；而 `API_KEY/ENDPOINT/MODEL` 还会进一步回落到 legacy 变量名 `NVIDIA_API_KEY / BASE_URL / MODEL_NAME`（`_LEGACY_ENV`），保证老部署不坏。
3. **最后用内置默认**：`_builtin_default` 会**先看这个三元组解析出来的 API key 前缀**——`sk-`（inference-api.nvidia.com）走一套默认（reasoning 甚至是 `claude-opus-5-5`），`nvapi-`（build.nvidia.com）走另一套（nemotron 系列）。

这个设计的工程价值在于：**最简配置只需填一组 `DEFAULT_MODELS_*`，然后只覆盖真正不同的角色**。比如你想让 EMBED 用自托管 NIM、其余走默认，只需额外设 `EMBED_ENDPOINT/EMBED_API_KEY/EMBED_MODEL` 三个变量即可。README 里反复强调的"保持 embedding 模型在摄取和查询时一致"，本质就是提醒你别在两条路径上解析出不同的 EMBED。

> 【配图位 4】模型角色解析优先级链：角色专属变量 → DEFAULT_MODELS → legacy → 按 key 前缀的内置默认。

---

## 五、启动流程：Backend 的 lifespan 里藏了三道闸

看 `auto_ontology/server/__main__.py`，Backend 的 `create_app()` 本身很薄——挂 CORS、注册十几个 router（`datasources/chat/terms/sql_attributes/model_interchange/search/...`）。真正有料的是 `lifespan`：

```python
@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 1) 拒绝在"本 build 不认识的 schema"上服务
    require_current_schema()
    # 2) 预热 chat worker 子进程池，避免第一个请求付冷启动代价
    get_pool()
    try:
        yield
    finally:
        # 3) 退出前拆掉预热的子进程，别泄漏
        shutdown_pool()
        close_store()
```

三道闸各有讲究：

- **`require_current_schema()`**：放在 lifespan 而不是 `create_app` 里，是刻意为之。注释说明——OpenAPI spec 生成器会在**完全没有数据库**的情况下构建 app，如果把 schema 校验放进构造函数就会打断 CI 的 spec 检查；而 lifespan 只在真正对外服务时才跑。这是"同一份 app 工厂，既服务于运行时也服务于工具链"的典型取舍。
- **`get_pool()` 预热**：chat worker 池本身是懒加载的，但在启动时先暖一遍，第一个 chat 请求就不必付子进程冷启动的延迟。
- **CORS 白名单**：只允许 `http://localhost:3000` 和 `http://127.0.0.1:3000`，与"Backend 只接受来自本地网关的流量"这一信任模型一致。

---

## 六、技术栈速览：从依赖看清它的能力边界

`pyproject.toml` 的依赖列表本身就是一份能力说明书，挑几个关键的说：

- **`sqlglot>=30.17.0`**：SQL 解析与跨方言转译的核心。catalog 抽取 query history、语义编译从历史 SQL 里提 SQL 属性、run_sql 校验表列名，都靠它（后续篇章会反复见到）。
- **`langchain-openai` / `langchain-nvidia-ai-endpoints` / `openai`**：模型调用层。注释特别提到 `openai` 用范围而非钉死版本，是为了能和 nemo-gym 共存——这类"依赖共存"的约束在大型工程里非常真实。
- **`psycopg[binary]` + `psycopg-pool` + `langchain-postgres`**：Postgres 访问 + pgvector 向量存储。
- **连接器矩阵**：`snowflake-connector-python`、`databricks-sql-connector[pyarrow]`、`mysql-connector-python`、`trino`、`pyhive[hive-pure-sasl]`（Kyuubi）、`pyheavydb`、`duckdb`。其中 Databricks 特意带 `[pyarrow]` extra，注释解释：否则大结果集会退化成逐行 Thrift 拉取，慢得多。
- **`apache-ossie-nvidia-auto-ontology`（git 直连）**：Apache Ossie 的转换器，Auto Ontology 用它把本体导入/导出为 Ossie YAML——这是它"可移植性"主张的技术支点（第 08 篇细讲）。
- **`hvac`**：HashiCorp Vault 客户端，用于连接凭证存储（可选）。
- **`kumo` optional-dependency**：`kumo-relational-client`，只有开启预测能力时才装（第 07 篇细讲）。

工程规范上也有个细节值得一提：`[tool.ruff]` 明确 `select = ["E4","E7","E9","F"]`，并在注释里解释为什么不跟随 ruff 0.16 扩大后的默认规则集——因为像 `BLE001/S110` 会和代码里**刻意使用的 `except Exception`（读取失败时应降级而非抛出）**冲突。这是一份"规则集与代码风格共同演进"的诚实记录。

---

## 七、本篇复盘：几个容易踩的坑

按系列惯例，把这一篇里"读源码才看得见"的坑集中放到最后：

1. **把 3001/3002 暴露到公网**：Backend 信任 `x-auto-ontology-user-id` 头、Ingestion 端点无鉴权。这是部署第一红线，必须靠网络隔离（私有网络/内网）而非应用层来兜底。
2. **两套 schema 的所有权混淆**：`public` 归 Alembic、`frontend` 归 Prisma。手动改表或写迁移时若越界，可能触发"autogenerate 提议删表"这类事故。理解 compose 里两个 migrate Job 的分工能避免很多麻烦。
3. **EMBED 模型在摄取和查询时不一致**：`model_config.resolve` 的四级回落链很灵活，但也意味着"改了 `DEFAULT_MODELS_MODEL` 却忘了 `EMBED_ENDPOINT`"会导致向量空间错配、检索质量骤降。改模型配置时务必成套核对。
4. **`require_current_schema()` 报版本不匹配**：镜像与数据库 schema 版本对不上时 Backend 会拒绝服务。这通常发生在"只升级了部分容器"或"迁移 Job 没跑成功"时——排查时应先确认 `auto-ontology-migrate` 是否 `completed_successfully`。
5. **目录名遮蔽依赖**：`mcp/` 目录会遮蔽 mcp SDK，仓库已用 pytest `--ignore=mcp` + importlib 模式规避；如果你在本地自行组织测试路径，要小心同类问题。

---

下一篇（第 02 篇）我们进入 Generate 阶段的第一站：**Catalog 摄取与多源连接器**——10 种引擎如何被抽象成统一接口、schema/主外键/query history 如何被抽取、sqlglot 在其中扮演什么角色，以及表和列是怎样被嵌入进 pgvector 的。
