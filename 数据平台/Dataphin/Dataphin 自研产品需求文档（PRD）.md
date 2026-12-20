# Dataphin 类产品自研 —— 产品需求文档（PRD）

> 面向对象：产品、后端（Java/Spring）、前端（React/TS）、大数据引擎（Spark / Flink / OLAP）、平台/基础架构团队
> 文档目标：以阿里云智能数据建设与治理 Dataphin 为对标，输出一份可指导自研的完整产品需求与设计说明。
> 资料来源：Dataphin 官方帮助中心（help.aliyun.com/zh/dataphin）产品导航、数仓规划、规范建模、资产治理、数据服务等公开文档，结合 OneData / OneID / 维度建模（Ralph Kimball）方法论。

## 修订记录

| 版本 | 日期 | 作者 | 说明 |
| --- | --- | --- | --- |
| v0.1 | 2026-06 | 数据平台组 | 初稿：全平台完整对标 PRD |

---

## 1. 产品概述

### 1.1 背景与定位

Dataphin 是阿里巴巴 OneData 数据治理方法论的产品化输出，为企业提供"数据建设 → 数据治理 → 数据运营 → 数据消费"（Data x AI）全链路能力，深度适配湖仓一体架构，支持多云复杂环境，帮助企业高效构建标准化、资产化、服务化的数据资产体系。

我们要自研的产品（内部代号 **DataForge**，下文统称"本平台"）定位为**企业级智能数据建设与治理平台**，核心价值主张：

1. **设计即开发**：指标/模型在定义阶段即确定计算口径，定义完成即自动生成生产任务，保证口径一致、提升研发效率。
2. **规范建模（OneData）**：以维度建模为理论基座，通过"业务对象/业务活动 → 维度逻辑表/事实逻辑表 → 原子指标/派生指标/汇总逻辑表"的抽象，解决数据口径混乱、重复加工、指标不一致问题。
3. **建治一体化**：数据标准、数据质量、数据安全、元数据/血缘、资源治理与研发流程深度融合，治理规则嵌入开发发布全链路。
4. **双环境隔离**：Dev / Prod 物理或逻辑隔离，通过发布流打通，保障生产稳定。
5. **数据服务化**：模型与指标一键生成数据 API，支撑消费侧（BI、应用、Agent）。

### 1.2 目标用户与角色

| 角色 | 诉求 | 主要使用模块 |
| --- | --- | --- |
| 平台管理员 | 租户/用户/角色/资源/引擎配置、安全合规 | 管理中心 |
| 数据架构师 | 数仓顶层规划、主题域、命名规范、标准定义 | 数仓规划、数据标准 |
| 数据建模师 | 概念建模、维度/事实表、指标定义 | 规范建模 |
| 数据研发工程师 | 离线/实时任务开发、即席查询、调度配置 | 数据研发、调度运维 |
| 数据质量/安全负责人 | 质量规则、分类分级、脱敏、审计 | 资产治理 |
| 数据分析师/业务 | 找数、看数、用数、自助分析 | 数据地图、数据服务、消费 |
| 应用开发者/Agent | 通过 API 消费数据资产 | 数据服务 |

### 1.3 竞品对标

| 能力域 | Dataphin | DataWorks | 本平台策略 |
| --- | --- | --- | --- |
| 规范建模（自动派生任务） | 强（核心卖点） | 弱（偏手工 SQL） | 对标 Dataphin，作为差异化重点 |
| 数据集成 | 强 | 强 | 引擎化（类 SeaTunnel/Flink CDC） |
| 调度 | 强 | 强 | 自研 DAG 调度 + 补齐 DolphinScheduler 能力 |
| 治理套件 | 强 | 中 | 对标，标准/质量/安全/成本四件套 |
| 数据服务 | 强 | 中 | 对标，SQL 配表生成 API |
| 开放生态/AI | 中 | 中 | 预留 ChatBI / 语义层 / Agent 接口 |

### 1.4 术语表（Glossary）

| 术语 | 英文 | 释义 |
| --- | --- | --- |
| 数据板块 | Biz Unit / Data板块 | 最大逻辑空间，按业务线/主题划分命名空间 |
| 主题域 | Data Domain | 板块下的业务分类，是建模的归类容器 |
| 项目 | Project | 物理协作空间，绑定计算源/数据源，归属于板块 |
| 数据源 | Data Source | 平台可读写的外部存储/数据库连接 |
| 计算源 | Compute Source | 项目运行任务所用的计算引擎（如 Spark、Flink、MaxCompute、StarRocks） |
| 业务对象 | Business Object | 概念建模中的实体（如"客户""商品"），分普通/层级/枚举/虚拟 |
| 业务活动 | Business Activity | 概念建模中的事件/行为（如"下单""支付"），生成事实表 |
| 维度逻辑表 | Dim Logical Table | 由业务对象派生，承载维度属性 |
| 事实逻辑表 | Fact Logical Table | 由业务活动派生，承载过程与度量 |
| 原子指标 | Atomic Metric | 业务过程 + 度量 + 聚合方式的标准化口径（如"支付金额"） |
| 衍生原子指标 | Derived Atomic Metric | 原子指标间二次计算（C = A/B） |
| 业务限定 | Business Filter | 标准化 where 条件（不含时间） |
| 统计周期 | Time Period | 标准化时间范围（近1天/近7天/自然月…） |
| 派生指标 | Derived Metric | 原子指标 + 业务限定 + 统计周期 + 统计粒度 |
| 汇总逻辑表 | Summary Logical Table | 同一统计粒度下派生指标的归属表 |
| 规范/落标 | Standard / Mapping | 数据标准定义与实际资产的对齐映射 |
| 血缘 | Lineage | 数据从来源到产出的依赖链路 |

---

## 2. 总体架构

### 2.1 业务架构分层

```mermaid
graph TB
  subgraph 消费层
    A1[数据服务 API] 
    A2[自助分析/BI]
    A3[ChatBI / Agent 语义层]
    A4[标签/人群]
  end
  subgraph 治理层
    G1[数据标准]
    G2[数据质量]
    G3[数据安全]
    G4[元数据/血缘/数据地图]
    G5[资源/成本治理]
  end
  subgraph 建设层
    B1[数仓规划]
    B2[规范建模]
    B3[数据研发 离线/实时]
    B4[发布管理]
    B5[调度运维]
  end
  subgraph 集成层
    I1[离线同步]
    I2[实时同步 CDC]
    I3[整库迁移]
    I4[元数据采集]
  end
  subgraph 底座
    P1[管理中心 用户/角色/权限/租户]
    P2[引擎适配 Spark/Flink/OLAP]
    P3[存储 HDFS/对象/湖格式]
    P4[调度内核]
    P5[元数据库]
  end
  I1 --> B3
  I2 --> B3
  B1 --> B2 --> B3 --> B4 --> B5
  B5 --> G4
  G1 --> B2
  G2 --> B5
  G3 --> B3
  B5 --> A1
  G4 --> A2
  A1 --> A3
  P1 --> B1
  P2 --> B3
  P3 --> I1
```

### 2.2 技术架构（微服务 + 引擎 + 存储）

```mermaid
graph LR
  FE[前端 Web React/TS] --> GW[API 网关 鉴权/限流]
  GW --> SVC[业务微服务群 Spring Boot/Cloud]
  SVC --> META[(元数据/配置库 MySQL/PG)]
  SVC --> CACHE[(Redis 缓存/会话)]
  SVC --> MQ[[Kafka/Pulsar 事件总线]]
  SVC --> SCHED[调度中心 Scheduler]
  SCHED --> ENG[引擎适配层]
  ENG --> SPARK[Spark 离线]
  ENG --> FLINK[Flink 实时]
  ENG --> OLAP[StarRocks/Doris/ClickHouse]
  ENG --> FS[(HDFS/S3/Paimon/Iceberg)]
  COLLECT[元数据/血缘采集器] --> META
  SVC --> OBJ[(对象存储 日志/产物)]
```

**分层职责：**

- **接入层**：前端控制台 + OpenAPI（RESTful，供 SDK / 第三方 / Agent 调用），统一经 API 网关做认证（OAuth2 / AK-SK）、鉴权、限流、审计埋点。
- **应用服务层（微服务）**：按域拆分——`planning`（规划）、`modeling`（建模）、`dev`（研发）、`integration`（集成）、`publish`（发布）、`scheduler`（调度运维）、`governance`（标准/质量/安全/成本）、`metadata`（元数据/血缘/地图）、`dataservice`（数据服务）、`auth`（用户权限租户）、`approval`（审批流）。
- **引擎适配层（核心解耦点）**：抽象统一的 `ComputeEngine` / `StorageEngine` 接口，屏蔽 Spark / Flink / MaxCompute / StarRocks / Doris / Hive 差异；SQL 方言翻译层；任务提交与状态回采。
- **调度内核**：DAG 依赖解析、定时触发、实例生成、重试/补数、资源隔离、优先级队列。
- **元数据底座**：技术元数据（库表字段）、业务元数据（指标/标准/模型）、操作元数据（任务/实例/血缘），统一元模型（参考 Dataphin 元数据仓库共享模型 dim/fact 表设计）。

### 2.3 部署形态

| 形态 | 描述 | 适用 |
| --- | --- | --- |
| 全托管 SaaS | 平台控制面 + 计算存储均由我们托管 | 中小团队快速接入 |
| 半托管 | 控制面托管，计算/存储在客户 VPC | 数据不出域的大型企业 |
| 私有化 | 全栈交付到客户 IDC/专有云 | 强合规、金融/政企 |

本平台底座以云原生（K8s + Helm）交付，控制面无状态、支持多租户隔离（库级/Schema 级/行级三种隔离策略可选）。

### 2.4 端到端数据流（核心场景）

```mermaid
sequenceDiagram
  participant U as 建模师/研发
  participant M as 建模服务
  participant GEN as 任务生成器
  participant PB as 发布服务
  participant SC as 调度中心
  participant EG as 引擎
  participant GOV as 治理服务
  U->>M: 定义业务对象/活动/原子指标/派生指标
  M->>GEN: 触发"设计即开发"生成 SQL 任务
  GEN-->>U: 预览逻辑表/物理表 DDL 与计算脚本
  U->>PB: 提交发布(dev->prod)
  PB->>GOV: 依赖检查/规范校验/质量规则校验
  PB->>SC: 发布成功注册周期任务
  SC->>EG: 按调度提交 Spark/Flink 作业
  EG-->>SC: 回传执行结果/血缘/元数据变更
  SC->>GOV: 触发质量校验/异常告警
```

---

## 3. 信息架构与全局对象模型

平台采用"逻辑空间 + 物理空间"的双层全局架构（对标 Dataphin 数仓规划）。

```mermaid
graph TB
  T[租户 Tenant] --> BU[数据板块 BizUnit]
  BU --> DD[主题域 DataDomain]
  BU --> PROJ[项目 Project]
  PROJ --> CS[计算源 ComputeSource]
  PROJ --> DS[数据源 DataSource]
  PROJ --> ENV{环境 Dev / Prod}
  CS --> EG[Spark/Flink/OLAP 集群]
  DS --> SRC[业务库/文件/消息]
```

**对象层级与约束：**

- **租户（Tenant）**：最高隔离单元，包含用户、角色、资源、计量。
- **数据板块（BizUnit）**：逻辑命名空间；同一板块内指标/维度定义全局唯一、可跨项目复用。基础版可不含板块（仅项目+源）。
- **主题域（DataDomain）**：板块下的业务分类树（如交易域、用户域、商品域），建模对象归属于主题域。
- **项目（Project）**：物理协作与权限边界，模式分 `Basic`（单环境）与 `Dev-Prod`（双环境）；项目绑定默认计算源，可引用多数据源；项目归属某板块后才能启用规范建模。
- **计算源 / 数据源**：资源层配置，支持连通性测试、白名单、加密存储凭证。
- **统计周期 / 粒度 / 时间周期**：跨项目公共定义（对标 Dataphin"公共定义"），供指标建模引用，保证全局口径统一。

> 设计要点：**板块保证语义一致性，项目保证协作与资源隔离**。指标、维度、标准等"业务语义对象"沉淀在板块层；任务、资源、成员权限沉淀在项目层。

---

## 4. 功能需求（建设链路）

> 需求编号规则：`FR-<模块>-<序号>`；优先级 P0=必须（MVP）、P1=重要、P2=增强。

### 4.1 数仓规划（Planning）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-PLAN-01 | 数据板块管理（增删改查、绑定项目） | P0 | 逻辑命名空间，控制语义边界 |
| FR-PLAN-02 | 主题域管理（树形分层、负责人） | P0 | 建模归类容器，可多级 |
| FR-PLAN-03 | 项目管理（Basic / Dev-Prod 模式、成员、默认计算源） | P0 | 协作与权限边界 |
| FR-PLAN-04 | 数据源管理（多类型、连通性测试、凭证加密） | P0 | 见下方数据源矩阵 |
| FR-PLAN-05 | 计算源管理（Spark/Flink/OLAP/Hive/MaxCompute 注册与集群绑定） | P0 | 引擎适配层注册 |
| FR-PLAN-06 | 公共定义：统计周期、粒度（维度）、时间周期模板 | P0 | 供指标建模引用，全局口径统一 |
| FR-PLAN-07 | 命名规范/元数据规则（表名、字段名、分层 s/dwd/dws/ads 前缀） | P1 | 强约束落地 OneData 规范 |
| FR-PLAN-08 | 沙箱白名单与网络连通配置 | P1 | 对标 Dataphin IP 白名单机制 |
| FR-PLAN-09 | 湖仓一体存储配置（Paimon/Iceberg/Hudi Catalog） | P2 | 现代湖仓底座 |

**数据源支持矩阵（首期）**：MySQL、PostgreSQL、Oracle、SQL Server、ClickHouse、StarRocks/Doris、Kafka、Hive、HDFS、OSS/S3、Elasticsearch、MongoDB。以 SPI 插件化 Reader/Writer 扩展（参考自研 DataX/SeaTunnel 经验）。

### 4.2 数据集成 / 数据引入（Integration）

```mermaid
graph LR
  SRC[源端 业务库/消息/文件] --> RV[Reader 插件]
  RV --> XF[转换/脱敏/字段映射]
  XF --> WV[Writer 插件]
  WV --> DST[目标 数仓/湖/OLAP]
  CDC[Flink CDC 实时] --> DST
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-INTG-01 | 离线同步任务（字段映射、分区、增量/全量、限流、脏数据阈值） | P0 | 类 DataX，支持断点续传 |
| FR-INTG-02 | 实时同步（CDC，整库/分表，schema 变更感知） | P0 | 基于 Flink CDC |
| FR-INTG-03 | 整库迁移/一键绑库上云 | P1 | 批量生成同步任务 |
| FR-INTG-04 | 通道/资源组管理（独享/共享集成资源） | P1 | 隔离大流量同步 |
| FR-INTG-05 | 元数据采集（定时扫描源端表结构入元数据仓库） | P0 | 供数据地图 |
| FR-INTG-06 | 同步任务运行监控、日志、失败重跑 | P0 | 运维可视 |
| FR-INTG-07 | 传输加密、敏感字段即时脱敏 | P1 | 与安全联动 |

### 4.3 规范建模（Modeling）—— 差异化核心

规范建模遵循 Ralph Kimball 维度建模，实践"设计即开发"。仅绑定数据板块的项目可用。

```mermaid
graph TB
  BO[业务对象] --> DLT[维度逻辑表]
  BA[业务活动] --> FLT[事实逻辑表]
  BA --> AM[原子指标]
  AM --> DAM[衍生原子指标]
  AM --> DM[派生指标]
  BF[业务限定] --> DM
  TP[统计周期] --> DM
  DLT --> DM
  DM --> SLT[汇总逻辑表]
  SLT --> AUTO[自动生成物理表与计算任务]
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-MODL-01 | 概念建模：业务对象（普通/层级/枚举/虚拟）、业务活动 | P0 | 建模入口，对象类型决定表类型 |
| FR-MODL-02 | 维度逻辑表（含主键、关联维度、属性字段、计算逻辑） | P0 | 描述业务对象维度属性 |
| FR-MODL-03 | 事实逻辑表（关联业务对象、字段、度量、过程） | P0 | 描述业务活动 |
| FR-MODL-04 | 原子指标（业务过程+度量+聚合方式+计算逻辑） | P0 | 口径标准化，定义即开发 |
| FR-MODL-05 | 衍生原子指标（原子指标二次表达式，如 A/B） | P1 | 多元计算 |
| FR-MODL-06 | 业务限定（标准化 where 条件，不含时间） | P0 | 条件限制标准化 |
| FR-MODL-07 | 派生指标 = 原子指标 + 业务限定 + 统计周期 + 统计粒度 | P0 | 指标生产主战场 |
| FR-MODL-08 | 汇总逻辑表（同统计粒度/时效的派生指标聚合，主键=粒度维度组合） | P0 | 自动生成汇总表 |
| FR-MODL-09 | 注册上挂指标（外部已存在物理表指标登记） | P1 | 兼容存量 |
| FR-MODL-10 | 模型/指标版本管理与影响分析 | P1 | 变更前血缘/下游影响评估 |
| FR-MODL-11 | 逻辑表→物理表 DDL 自动映射与物化策略（自动/手动） | P0 | "设计即开发"的落地关键 |
| FR-MODL-12 | 指标目录/检索/复用推荐 | P2 | 减少重复定义 |

**建模引擎关键设计（务必深入实现）：**

1. **元模型驱动生成 SQL**：派生指标不手写 SQL，而由"原子指标计算逻辑 + 业务限定 + 统计周期 + 粒度维度"经模板引擎拼装生成，保证同源一致。需实现 SQL AST 组装与方言翻译（Spark SQL / Flink SQL / StarRocks）。
2. **逻辑表与物理表解耦**：逻辑表定义字段语义与关联关系；物理层按物化策略生成 Hive/Paimon 表并产出 ETL 任务，字段变更触发下游任务依赖刷新。
3. **维度一致性（Conformed Dimension）**：同一维度在板块内唯一，多事实表引用同一维度逻辑表主键，保证跨域可分析。
4. **约束校验**：派生指标必须引用同板块原子指标；汇总逻辑表主键唯一性；指标命名/口径冲突检测。

### 4.4 数据研发 / 数据处理（Development）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-DEV-01 | 离线计算任务（SQL/Spark/MapReduce 脚本，Web IDE 编辑器，语法高亮/补全/格式化） | P0 | 手写加工补充建模 |
| FR-DEV-02 | 实时计算任务（Flink SQL / DataStream 开发、调试、部署、State 管理） | P0 | 流批一体 |
| FR-DEV-03 | 即席查询（Ad-hoc，临时执行不落库） | P0 | 研发调试/分析 |
| FR-DEV-04 | 计算模板/参数化（调度参数、系统变量、占位符） | P1 | 复用与动态化 |
| FR-DEV-05 | Python / Shell / 自定义任务节点 | P1 | 异构处理 |
| FR-DEV-06 | 代码版本（Git 集成/提交历史/对比/回滚） | P0 | 研发资产可控 |
| FR-DEV-07 | 资源文件/UDF 管理（注册、引用、跨项目共享） | P1 | 扩展计算能力 |
| FR-DEV-08 | 任务依赖声明（跨任务/跨项目/跨周期依赖） | P0 | 供调度 DAG |
| FR-DEV-09 | 智能辅助：SQL 生成/解释/优化、自然语言取数（ChatBI 接口预留） | P2 | Data x AI |

### 4.5 发布管理（Publish）

```mermaid
graph LR
  DEV[Dev 开发环境提交] --> CHK[发布检查 依赖/规范/质量/冲突]
  CHK -->|通过| APPR[审批 可选]
  APPR --> PUB[发布到 Prod]
  PUB --> REG[注册周期任务/更新线上版本]
  CHK -->|失败| BACK[驳回并定位]
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-PUB-01 | 待发布对象列表（任务/模型/数据源变更/资源） | P0 | 跨环境迁移清单 |
| FR-PUB-02 | 发布前依赖与完整性检查（上游是否已发布/缺失） | P0 | 阻断生产事故 |
| FR-PUB-03 | Dev→Prod 对象版本一致性对比与 diff | P0 | 可视变更 |
| FR-PUB-04 | 发布包/批量发布（按主题域/项目打包） | P1 | 高效上线 |
| FR-PUB-05 | 发布审批流（可配置，接入审批中心） | P1 | 合规 |
| FR-PUB-06 | 发布回滚 | P1 | 快速止损 |

### 4.6 调度运维（Scheduling & O&M）

```mermaid
graph TB
  CRON[定时触发] --> DAG[DAG 依赖解析]
  DAG --> TASK[任务实例化]
  TASK --> QUEUE[资源/优先级队列]
  QUEUE --> SUBMIT[提交引擎]
  SUBMIT --> RUN[运行]
  RUN -->|失败| RETRY[自动重试]
  RUN -->|成功| DOWN[触发下游]
  RETRY --> ALARM[告警]
  SUPPLY[补数据] --> DAG
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-SCH-01 | 周期调度（分钟/小时/日/周/月/Cron） | P0 | 调度内核 |
| FR-SCH-02 | 任务依赖调度（上游成功触发下游、跨周期依赖、分支/归并） | P0 | DAG 引擎 |
| FR-SCH-03 | 实例运维（查看、暂停/恢复、终止、置成功、优先级调整） | P0 | 生产运维 |
| FR-SCH-04 | 失败自动重试（次数/间隔/告警） | P0 | 稳定性 |
| FR-SCH-05 | 补数据 / 数据回刷（按时间范围批量重跑并控制并发） | P0 | Dataphin 关键运维能力 |
| FR-SCH-06 | 实时任务运维（Checkpoint、Savepoint、重启、延迟监控） | P0 | Flink 作业管理 |
| FR-SCH-07 | 调度资源/租户资源队列与隔离 | P1 | 多租户 SLA |
| FR-SCH-08 | 全局运行看板 + 甘特图 + 关键路径 | P1 | 可观测 |
| FR-SCH-09 | 基线（Baseline）保障与破线告警 | P2 | 重点产出时效保障 |

### 4.7 监控告警（Monitor & Alert）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-ALRT-01 | 告警规则（任务失败/超时/延迟/质量校验失败/资源水位） | P0 | 多触发条件 |
| FR-ALRT-02 | 告警渠道（邮件/短信/钉钉/企微/Webhook/飞书） | P0 | 通知矩阵 |
| FR-ALRT-03 | 告警接收组/值班表/静默/升级策略 | P1 | 降噪与升级 |
| FR-ALRT-04 | 监控大盘与指标采集（Prometheus 暴露） | P1 | 平台自监控 |

---

## 5. 功能需求（治理与服务链路）

### 5.1 资产管理：数据地图 / 元数据 / 血缘

```mermaid
graph TB
  COLLECT[采集器 技术元数据] --> MR[元数据仓库]
  DEV[研发/建模/调度] --> LIN[血缘事件总线]
  LIN --> MR
  BIZ[业务元数据 指标/标准/owner] --> MR
  MR --> MAP[数据地图 检索]
  MR --> LINEAGE[血缘/影响分析]
  MR --> PORTAL[资产目录/详情页]
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-META-01 | 技术元数据管理（库/表/字段/分区/存储信息，自动+手动采集） | P0 | 元数据底座 |
| FR-META-02 | 业务元数据（表/字段业务描述、owner、标签、关联指标） | P0 | 资产化 |
| FR-META-03 | 血缘解析（表级/字段级，来自 SQL AST 解析与调度依赖） | P0 | 治理核心 |
| FR-META-04 | 全局检索与发现（按名称/标签/主题域/owner） | P0 | 找数 |
| FR-META-05 | 资产详情（基本信息/字段/血缘图/产出任务/质量概况/使用情况） | P0 | 看数 |
| FR-META-06 | 影响分析（变更下游传播图） | P1 | 发布前评估 |
| FR-META-07 | 资产目录/资产运营（上架、申请、评分、热门） | P2 | 消费运营 |

**血缘实现要点**：基于 SQL 解析（Calcite/Spark Catalyst AST）提取源表→目标表、字段→字段映射，叠加调度依赖生成全链路血缘，写入图存储（Neo4j 或元数据库邻接表）。

### 5.2 数据标准（Data Standard）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-STD-01 | 词根/命名术语库（统一业务名词→英文缩写） | P0 | 字段命名规范源头 |
| FR-STD-02 | 数据标准定义（标准集/标准项、值域、数据类型、参考数据） | P0 | 口径规范 |
| FR-STD-03 | 码表/字典（枚举值管理，如性别/省份代码） | P0 | 参考数据 |
| FR-STD-04 | 落标映射（标准与表/字段建立对应关系） | P0 | 标准落地 |
| FR-STD-05 | 落标稽核（自动检查未达标资产、告警） | P1 | 治理闭环 |
| FR-STD-06 | 建模/研发时标准推荐与强约束 | P1 | 与建模联动 |

### 5.3 数据质量（Data Quality）

```mermaid
graph LR
  RULE[规则定义] --> TASK[质量校验任务]
  TASK -->|定时/触发| EXEC[抽样 SQL 执行]
  EXEC --> RES[校验记录]
  RES -->|强规则| BLOCK[阻断下游]
  RES -->|弱规则| WARN[告警不阻断]
  RES --> REPORT[质量报告/评分]
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-QUL-01 | 质量规则模板（完整性/唯一性/有效性/一致性/准确性/及时性） | P0 | 内置常用模板 |
| FR-QUL-02 | 自定义 SQL 规则 + 阀值/比较方式 | P0 | 灵活校验 |
| FR-QUL-03 | 强规则（失败阻断下游任务）/弱规则（仅告警） | P0 | Dataphin 关键机制 |
| FR-QUL-04 | 调度触发（任务产出后自动校验）与定时校验 | P0 | 与调度联动 |
| FR-QUL-05 | 校验记录/问题工单/修复跟踪 | P1 | 闭环 |
| FR-QUL-06 | 质量报告与资产质量评分 | P1 | 量化治理 |

### 5.4 数据安全（Data Security）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-SEC-01 | 数据分类分级（敏感类型定义、分级标签） | P0 | 合规基座 |
| FR-SEC-02 | 敏感数据自动识别（基于内容/正则/算法，支持血缘继承上游分级） | P1 | 降低人工成本 |
| FR-SEC-03 | 脱敏算法（掩码/替换/哈希/加密/区间化，默认脱敏策略） | P0 | 查询/导出/服务均生效 |
| FR-SEC-04 | 权限管理（库/表/字段级，行级/列级） | P0 | 与鉴权中心联动 |
| FR-SEC-05 | 数据权限申请与审批（临时/固定授权） | P1 | 自助合规 |
| FR-SEC-06 | 审计日志（访问/导出/变更行为） | P1 | 可追溯 |

### 5.5 资源治理（成本与存储）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-COST-01 | 存储治理（大表/重复表/冷数据/小文件识别与建议） | P1 | 降本 |
| FR-COST-02 | 计算治理（高耗时/失败任务/倾斜分析） | P1 | 优化 |
| FR-COST-03 | 生命周期管理（分区过期、自动归档/删除） | P1 | 自动化 |
| FR-COST-04 | 资源用量计量与账单（按项目/团队） | P2 | FinOps |

### 5.6 数据服务（Data Service）

```mermaid
graph LR
  TBL[表/指标] --> API[SQL 配置生成 API]
  API --> GW[数据服务网关]
  APP[应用 AppKey] --> AUTHZ[授权/限流/计费]
  AUTHZ --> GW
  GW --> RES[统一返回 JSON/分页]
  GW --> MKT[API 市场]
```

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-API-01 | 生成 API（SQL 模式/向导模式，支持多表 Join、参数、返回字段） | P0 | 零代码开发 |
| FR-API-02 | API 版本/分组/发布/下线管理 | P0 | 生命周期 |
| FR-API-03 | 应用与授权（AppKey/AppSecret、API 绑定、额度） | P0 | 消费管控 |
| FR-API-04 | 网关能力（认证/限流/熔断/缓存/日志） | P0 | 生产级 |
| FR-API-05 | 多数据源查询路由（OLAP/MySQL/HBase） | P1 | 统一出口 |
| FR-API-06 | API 市场/文档/在线调试 | P1 | 消费体验 |
| FR-API-07 | 服务监控（调用量/成功率/延迟） | P1 | 可观测 |

### 5.7 管理中心（Management Center）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-AUTH-01 | 租户管理（多租户隔离、计量、配额） | P0 | SaaS 基座 |
| FR-AUTH-02 | 用户与组织（同步 LDAP/OAuth/钉钉企微） | P0 | 身份源 |
| FR-AUTH-03 | RBAC 角色权限（平台级/项目级/资源级） | P0 | 预置角色见 6.4 |
| FR-AUTH-04 | 审批中心（可配置审批流：发布/权限/上线） | P1 | 合规 |
| FR-AUTH-05 | 操作审计日志 | P0 | 安全可追溯 |
| FR-AUTH-06 | 安全设置（密码策略/登录限制/会话超时） | P1 | 基线安全 |
| FR-AUTH-07 | 消息渠道与告警配置 | P1 | 通知中心 |

### 5.8 智能应用与扩展（Data x AI，预留）

| 编号 | 需求 | 优先级 | 说明 |
| --- | --- | --- | --- |
| FR-AI-01 | 语义层/指标定义对外 API（供 Agent 查数，参考 Cube Query Format） | P2 | 对接 DataAgent |
| FR-AI-02 | ChatBI 自然语言取数 | P2 | NL2SQL |
| FR-AI-03 | 标签平台/人群圈选（与自研画像平台集成） | P2 | 复用现有 UserProfile 能力 |

---

## 6. 核心数据模型

> 以下为控制面（元数据/配置）核心实体设计示意，字段为关键项；实际建表需补充 tenant_id、created_at、updated_at、created_by、is_deleted 等通用字段。

### 6.1 全局对象关系（ER 概念）

```mermaid
erDiagram
  TENANT ||--o{ BIZ_UNIT : owns
  BIZ_UNIT ||--o{ DATA_DOMAIN : contains
  BIZ_UNIT ||--o{ PROJECT : binds
  PROJECT }o--|| COMPUTE_SOURCE : uses
  PROJECT ||--o{ DATA_SOURCE_REF : references
  DATA_DOMAIN ||--o{ BIZ_OBJECT : defines
  DATA_DOMAIN ||--o{ BIZ_ACTIVITY : defines
  BIZ_OBJECT ||--o{ DIM_LOGICAL_TABLE : materializes
  BIZ_ACTIVITY ||--o{ FACT_LOGICAL_TABLE : materializes
  BIZ_ACTIVITY ||--o{ ATOMIC_METRIC : measures
  ATOMIC_METRIC ||--o{ DERIVED_METRIC : composed
  DIM_LOGICAL_TABLE ||--o{ DERIVED_METRIC : granularity
  DERIVED_METRIC }o--|| SUMMARY_LOGICAL_TABLE : belongs
  SUMMARY_LOGICAL_TABLE ||--o{ TASK : generated_by
  TASK ||--o{ TASK_INSTANCE : runs_as
```

### 6.2 元数据模型（Metadata）

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| meta_table | id, project_id, db_name, table_name, table_type(维度/事实/汇总/外部), owner, biz_desc, layer(s/dwd/dws/ads), env | 表级元数据 |
| meta_column | id, table_id, col_name, col_type, biz_type, is_pk, is_partition, sensitive_level, std_id | 字段级元数据 |
| meta_lineage | id, src_type/table/column, dst_type/table/column, task_id, lineage_type(table/column) | 血缘边 |

### 6.3 指标模型（Metric，设计即开发核心）

| 表 | 关键字段 | 说明 |
| --- | --- | --- |
| atomic_metric | id, biz_unit_id, biz_activity_id, measure_field, agg_type(sum/count/max/min/count_distinct), calc_logic, name_cn, name_en | 原子指标 |
| business_filter | id, name, condition_sql(标准化 where) | 业务限定 |
| time_period | id, name, range_expr(近1天/自然月...) | 统计周期 |
| derived_metric | id, atomic_metric_id, filter_ids, time_period_id, granularity_dim_ids, summary_table_id | 派生指标 |
| summary_logical_table | id, biz_unit_id, granularity(dim组合),时效,主键=维度pk | 汇总逻辑表 |

### 6.4 权限模型（RBAC）

预置角色：超级管理员、平台管理员、安全管理员、项目管理员、开发者、运维、建模师、质量/安全负责人、访客。

| 表 | 关键字段 |
| --- | --- |
| sys_user / sys_role / sys_permission | 标准 RBAC：user_role、role_permission |
| resource_grant | id, subject(user/role), resource_type(table/column/datasource/api), resource_id, action(read/write/apply/owner), expire_at |

### 6.5 任务调度模型

| 表 | 关键字段 |
| --- | --- |
| task | id, project_id, type(offline/realtime/integration/quality), sql/script_ref, cron, deps(task_id[]), priority, resource_group, owner |
| task_instance | id, task_id, biz_date, status(等待/运行/成功/失败/终止), attempt, start_at, end_at, engine_job_id |
| task_dependency | id, upstream_task_id, downstream_task_id, dep_type(跨周期/同周期) |

---

## 7. 关键接口设计（OpenAPI 样例）

> RESTful，统一前缀 `/api/v1`，鉴权头 `Authorization: Bearer <token>` 或 AK/SK 签名。

**创建派生指标：**

```
POST /api/v1/metrics/derived
{
  "bizUnitId": 1001,
  "name": "最近7天_已支付_订单金额",
  "atomicMetricId": 2001,
  "businessFilterIds": [3001],
  "timePeriodId": 4001,
  "granularityDimIds": [5001, 5002]
}
// 201 返回：{ derivedMetricId, summaryTableId, generatedTaskId }
```

**创建并发布离线任务（略述）：** `POST /api/v1/tasks` → `POST /api/v1/tasks/{id}/submit` → `POST /api/v1/publish`（含依赖检查）。

**数据服务 API 调用：** `GET /dataservice/v1/apis/{apiId}?dt=2026-06-19&city=杭州`，返回 `{ code, data:[...], total, page }`。

**元数据/血缘查询：** `GET /api/v1/lineage?assetId=&direction=up/down&depth=3`。

> 对外 OpenAPI 需版本化、幂等、分页、限流；并为 DataAgent 预留语义层指标查询端点（参考 Cube Query Format）。

---

## 8. 非功能需求（NFR）

| 维度 | 目标 |
| --- | --- |
| 性能 | 控制面 API P99 < 500ms；元数据检索 < 1s；调度干支支撑 10w+ 日实例 |
| 可用性 | 控制面 99.9%；无状态服务多副本；元数据库主从/高可用 |
| 可扩展 | 微服务水平扩展；引擎/数据源 SPI 插件化；调度分片 |
| 多租户 | 租户级资源隔离与配额，数据隔离（库/Schema/行级） |
| 安全 | 传输/存储加密、凭证 KMS、最小权限、全链路审计 |
| 可观测 | 日志/指标/链路（OpenTelemetry），任务与血缘可追溯 |
| 兼容性 | 多云/混合云；引擎多版本兼容 |

---

## 9. 技术选型与实现方案

| 层 | 选型 | 理由 |
| --- | --- | --- |
| 后端 | Java 17 + Spring Boot 3 / Spring Cloud | 生态成熟、团队熟悉 |
| 前端 | React + TypeScript + AntV/X6(血缘图) + Monaco(编辑器) | 企业级中后台标配 |
| 控制面数据库 | MySQL/PostgreSQL | 事务元数据 |
| 缓存/会话 | Redis | 高性能 |
| 事件总线 | Kafka/Pulsar | 血缘/任务状态解耦 |
| 调度内核 | 自研（参考 DolphinScheduler 主从/分片） | 可控、支持补数/基线 |
| 离线引擎 | Spark + Hive/Paimon | 批一体、湖仓 |
| 实时引擎 | Flink + Flink CDC | 流式同步与计算 |
| OLAP | StarRocks/Doris/ClickHouse | 交互式查询与服务 |
| SQL 解析 | Calcite / Spark Catalyst | 血缘与方言翻译 |
| 元数据集成 | 自建元仓 + 可选 DataHub | 参考 Dataphin 元数据共享模型 |
| 部署 | Kubernetes + Helm/Operator | 云原生交付 |

---

## 10. 里程碑与迭代规划

```mermaid
gantt
  title DataForge 版本演进
  dateFormat  YYYY-MM
  section M1 基础底座
  管理中心/权限/规划      :2026-07, 2M
  section M2 建设链路
  数据集成+离线研发        :2026-09, 2M
  调度运维+发布            :2026-10, 2M
  section M3 规范建模
  维度/事实/指标/自动派生   :2026-12, 3M
  section M4 治理
  元数据/血缘/标准/质量/安全 :2027-03, 3M
  section M5 服务与AI
  数据服务/实时/ChatBI预留  :2027-06, 2M
```

- **M1**：管理中心 + 数仓规划（租户/用户/权限/板块/项目/源）——平台地基。
- **M2**：集成 + 离线研发 + 调度 + 发布——打通最小闭环。
- **M3**：规范建模（差异化核心）——指标"设计即开发"。
- **M4**：治理套件（地图/血缘/标准/质量/安全）——建治一体。
- **M5**：实时 + 数据服务 + AI 预留——开放消费。

---

## 11. 风险与开放问题

1. **规范建模复杂度高**：自动派生 SQL + 多方言翻译 + 逻辑表物化是最大技术风险，建议先做 Spark SQL 单方言 MVP。
2. **血缘准确性**：跨引擎 SQL 解析易遗漏，需多引擎适配与兼容存量手工登记。
3. **强规则阻断调度耦合**：质量与调度的同步阻断语义需严谨设计，避免雪崩。
4. **多租户性能**：共享控制面下的隔离与噪声 neighbor 需资源组与限流保障。
5. **合规边界**：数据安全/脱敏/审计需对齐等保/GDPR/个保法。
6. **开放问题**：是否兼容客户已有 DataWorks/Hive 元数据导入？实时与离线口径一致性如何保障？

---

## 12. 附录

- 参考：阿里云 Dataphin 帮助中心《数仓规划》《规范建模》《资产治理》《数据服务》系列文档。
- 方法论：OneData / OneID / Kimball 维度建模。
- 本 PRD 为全平台蓝图，实际开发应按里程碑拆分为子模块详细设计（含 UI 原型、接口契约、表结构 DDL、状态机）。

> 说明：本文为自主设计的 PRD（非对官方文档的忠实转译），重点借鉴 Dataphin 的模块划分与方法论，具体实现以本平台里程碑为准。
