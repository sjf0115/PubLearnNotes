# QwenPaw-Data 实现细节系列 · 第 13 篇：Skill-Hub 技能体系

> 涉及源码：
> - `packages/qwenpaw-data-skills/`（`README.md` / `pyproject.toml` / `skills/{routing,planning,workflows,atomic,domains,meta,runtime}/*/SKILL.md`）
> - `skills/meta/skill-hub-guide/SKILL.md`（技能体系总纲）
> - `skills/routing/data-intent-router/SKILL.md`（L0 意图路由）
> - `host/core/utils/skill.py`（`discover_builtin_skills` / `builtin_skills_version` / frontmatter 校验）
> - `host/core/domain/skill_manager.py`（`SkillManager` 唯一写路径 + revision）
> - `skills/.qwenpaw-data-builtin-version`（内置技能刷新戳）

前面 12 篇讲的多是"引擎"——图记忆怎么检索、DAG 怎么跑、事件怎么流。但真正决定分析质量的是**方法论**:一个指标异常了该先做什么、留存分析要锚定什么、报告版式长什么样。QwenPaw-Data 把这些专家经验沉淀成一个**纯资产包 `qwenpaw-data-skills`**。这一篇讲技能如何组织、如何被 Host 装载与版本刷新、以及如何安全地增删改。

## 1. 一个"纯资产包"意味着什么

`qwenpaw-data-skills` 的 `pyproject.toml` 几乎不带运行时代码依赖——只有 `jinja2`,分析库(`pandas/numpy/scikit-learn/scipy/ruptures`)全放在 optional extras 里。`README.md` 一句话定性:

> This is a pure asset package. Bundled skill definitions live directly in `skills/` and are loaded by QwenPawData host packages from either the source checkout or the installed wheel metadata.

也就是说:**技能是数据,不是代码**。每个技能 = 一个目录 + 一份 `SKILL.md`(YAML frontmatter + Markdown 执行步骤)+ 可选 `references/`(参考资料)+ `scripts/`(可执行脚本)。打包时 `[tool.hatch.build.targets.wheel.force-include]` 把整个 `skills/` 塞进 wheel 的 `qwenpaw_data_skills/skills` 路径:

```toml
"skills" = "qwenpaw_data_skills/skills"   # 一份权威 bundle,避免 wheel 里重复打包
```

`utils/skill.py` 的 `_skills_package_root` 有两段回退:先找**源码 checkout**(`packages/qwenpaw-data-skills/skills`,开发态),再找**已安装 wheel**(`distribution("qwenpaw-data-skills").locate_file(...)`,生产态)。这让"改技能即时生效"与"发布后随包分发"共用同一套发现逻辑。

## 2. 六层分层与一份 SKILL.md 规范

`skill-hub-guide`(meta 层,加载其它任何技能前必须先读)给出技能体系。物理目录即分层:

| 层 | 目录 | 职责 | 代表技能 |
| --- | --- | --- | --- |
| L0 路由 | `routing/` | 判定任务类型并分发 | `data-intent-router` |
| L1 规划 | `planning/` | 需求→结构化可执行计划 | `analysis-plan-builder` |
| Workflows | `workflows/` | 编排原子技能完成整流程 | `fetch-data` / `bi-metric-analysis` / `report-reproduction` |
| Atomic | `atomic/` | 单一独立分析动作 | `bi-anomaly-detection` / `bi-retention-rate` / `bi-report-generation` |
| Domains | `domains/` | 特定数据源/工具规则 | `cm-skills` / `query-odps` |
| Meta | `meta/` | 仓库使用与协作约定 | `skill-hub-guide` |
| Runtime | `runtime/` | 运行时策略(Host 实现) | `runtime-guide` / `interaction-strategy` |

注意最后一行的坑:`discover_builtin_skills` 里 **`if group == "runtime": continue`**——runtime 目录的技能被打包(向后兼容),但**不作为 agent 可选的数据技能暴露**,因为运行时策略实际由 Host 代码实现。二次开发新技能时,按能力归属放进对应目录并在总纲表登记。

`SKILL.md` 的硬规范由 `utils/skill.py` 强制。frontmatter 必须含 `name` 和 `description`:

```python
def require_skill_document(name: str, content: str) -> str:
    safe = require_safe_name(name)
    meta = parse_skill_frontmatter_text(content, source="SKILL.md")   # 无 YAML 头直接报错
    raw = meta.get("name")
    if raw != raw.strip():
        raise ValueError("... name must not contain surrounding whitespace")
    if raw != safe:
        raise ValueError(f"frontmatter name {raw!r} must equal skill name {safe!r}")
    return safe
```

**目录名 == frontmatter `name`**,且 `name` 不能带首尾空格。这条纪律的意义在于:内置技能发现用 `rglob("SKILL.md")` 扁平扫描,身份完全靠 frontmatter `name`(`_skill_relpath`/`normalize_rel_path` 又保证路径不含 `..`/绝对),重名直接 `RuntimeError` 报冲突,杜绝两个技能抢同一个名字。

一个 atomic 技能的正文结构(`bi-anomaly-detection`)很典型:`## 执行步骤` 分 1/2/3 步,每步给输入(如"至少含日期列+指标列的 CSV")、决策表(日环比/周同比/移动平均的适用场景)、以及"若上游已产出数据则直接使用,否则自行取数"——**技能之间靠数据落盘衔接,而非函数调用**。

## 3. L0 路由:一次请求如何落到链路

`data-intent-router` 是整条链的第一道闸。它的判定规则是"依次检查,命中即停"的决策树:

```mermaid
flowchart TD
    Q["用户请求"] --> R{"L0 路由：依次检查，命中即停"}
    R -->|1 查询类| C1["1a 元数据查询(字段含义/表结构/关联) · 1b 数据查询(直接取值)"]
    R -->|2 分析类| C2["2a BI业务分析 · 2b 数据探索 · 2c 统计建模<br/>2d 定量计算 · 2e 报告生成 · 2f 报告复现"]
    R -->|3| C3["非数据任务"]
```

边界规则写得极细,体现专家判断:复合意图("查 DAU 并分析下降原因")以分析类为准;**"用户提供了已有报告要求复现"归 2f 而非 2a**——区别在"2a 从业务问题出发自行决定分析内容,2f 以已有报告为对照逐 Section 复现比对",且判定依据是"用户指令,而非会话里是否上传了文件"。

2a 命中后,`skill-hub-guide` 给出标准链路:`analysis-plan-builder` 出计划 → `fetch-data` 取数落盘 → `bi-metric-analysis` 编排一串原子技能:

```mermaid
flowchart TD
    Obs["bi-metric-observation"] --> Anom["bi-anomaly-detection"]
    Anom -->|无外部阈值| Adapt["bi-adaptive-threshold<br/>自适应算阈值"]
    Anom -->|发现异常| Drill["bi-dimension-drilldown"]
    Drill --> Attr["bi-attribution-analysis<br/>(定位哪个维度)"]
    Attr -.->|可选| Causal["bi-causal-attribution<br/>(从文档证据解释为什么)"]
    Attr -.->|可选| Time["bi-time-impact-attribution<br/>(量化事件影响度)"]
    Anom -->|未见异常| NewDim["bi-new-dimension-analysis"]
    Attr --> Rpt["[如需] bi-report-generation<br/>出 HTML 报告"]
    NewDim --> Rpt
```

这套编排哲学是第 4 篇的"参数优先级"落地:**用户显式指定 > 域知识包 > 语义层接口 > SKILL 默认值**;也是第 9 篇 SOP/DAG 的**内容来源**——路由与规划技能产出的,正是 Host 编排引擎要执行的那张图。核心原则还有一条反直觉但关键:**"按需调用,禁止一次性预读所有 SKILL"**——按当前子任务逐个加载,省 token 也防串味。

## 4. 装载与刷新:builtin-version 才是真相

技能怎么进到每个 agent 的工作区?`SkillManager.__init__` 把落点定在 `SkillStoreRepo(paths.skills)`——即第 10 篇的 `{...}/{agent}/workspace/skills`。刷新靠 `skills/.qwenpaw-data-builtin-version` 这个文件:

> Host uses this pack revision, **not its own package version**, to refresh each agent's installed built-ins.

`builtin_skills_version()` 读这个戳,并额外把每个 `qwenpaw_data.skill_packs` entry point 指向的第三方技能包做 **SHA-256 内容摘要**拼进版本号:

```python
version = path.read_text().strip()
for pack in entry_points(group="qwenpaw_data.skill_packs"):
    digest = hashlib.sha256()
    for file in sorted(root.rglob("*")):
        digest.update(file.relative_to(root).as_posix().encode())
        digest.update(file.read_bytes())
    version += f":{pack.name}:{digest.hexdigest()}"
```

含义:内置技能的"版本"由**内容**决定,不由发布号决定。改一个技能的任意字节 → 摘要变 → Host 判定需刷新。README 要求"改 OSS 内置技能时在同一个 commit 里 bump `.qwenpaw-data-builtin-version`"。而"没有版本戳的旧 OSS 安装刷新一次;无标记的自定义技能不会被替换或删除"——**用户的技能绝不被静默覆盖**。`discover_builtin_skills` 用 `@lru_cache(maxsize=1)` 缓存,一个进程扫一次。

## 5. 唯一写路径:先记账再落盘

`skill_manager.py` 顶部一句话定纲:**"The only write path for agent skills: disk change plus its revision."** 所有变更都汇到 `_write`,而 `_write` 坚持"记录先于写入":

```python
async def _write(self, name, files, *, origin, source_ref="", note=""):
    """Record first, then write: a failed write leaves no orphan revision."""
    await self._ensure_base(name)                       # 首次变更补 install 基线
    revision = await self._append(name, files=files, origin=origin, ...)
    self.store.replace_files(name, files)               # 记完 revision 才动磁盘
    return revision
```

顺序反过来会怎样?若先写盘后记账,记录失败 → 磁盘改了却没 revision 可回滚,历史断裂。先记账则最坏是"记了 revision 但没写成",可被后续修正,不会产生"改了却无法追溯"的孤儿。`_ensure_base` 保证种子/导入技能在第一次改动时补一条 `origin="install"` 的基线版本,历史永远完整。

`apply_files` 实现了乐观并发控制:

```python
async def apply_files(self, name, files, *, expect, origin, ...):
    merged = {item.relative_path: item.content for item in self.store.read_files(name)}
    for item in expect:
        if merged.get(normalize_rel_path(item.relative_path), "") != item.content:
            raise SkillConflictError(f"skill file changed since it was read: ...")
    for item in files:
        merged[normalize_rel_path(item.relative_path)] = item.content
    return await self._write(name, [...merged sorted...], origin=origin, ...)
```

调用方带上"我读到的旧内容 `expect`",写前逐字节比对,不一致就抛 `SkillConflictError`——这正是第 12 篇 RSI 生成技能修订候选时的并发保护:两个进化提案不会互相静默覆盖。且它**只改指定文件,其余文件保留**(`merged` 从磁盘全量起底再局部覆盖)。

安全边界还体现在:

```python
async def save(self, name, content, ...):
    if self.store.info(name).source == "builtin":
        raise PermissionError(f"cannot modify builtin skill: {name}")   # 内置只读
    require_skill_document(name, content)                               # 强制规范
async def uninstall(self, name):
    if self.store.info(name).source == "builtin":
        raise PermissionError(f"cannot uninstall builtin skill: {name}")
```

内置技能对人只读;`revert(name, revision_no)` 从历史取某版快照再 `_write` 回去(记 `origin="revert"`),支持一键回滚。`enable/disable` 不删文件,只在 `SkillStateRepository` 记 disabled 名单——禁用可逆、不丢内容。

```mermaid
flowchart LR
    P0["内置打包<br/>skills/ + .qwenpaw-data-builtin-version"] --> D["discover_builtin_skills<br/>(扁平扫 SKILL.md, 跳过 runtime, 重名报错)"]
    D --> INS["安装进 {agent}/workspace/skills<br/>(builtin source, 只读)"]
    INS --> WM["SkillManager 写路径<br/>记 revision → 写盘"]
    WM --> OPS["history / revert / enable-disable"]
    WM --> RSI["RSI (第 12 篇) 生成候选"]
    RSI --> AP["apply_files (expect 防冲突)"]
    AP --> EVO["技能进化"]
```

## 复盘

- **技能是资产不是代码**:改方法论=改 Markdown,不必动引擎;但脚本(`scripts/`)一旦点名且文件存在就**必须调用,不得编造脚本**(核心原则 2)。
- **目录名必须等于 frontmatter name**:`require_skill_document` 强校验,发现用 `rglob` 扁平扫、以 name 为身份,重名直接崩——别指望目录层级做隔离。
- **`runtime/` 不暴露给 agent**:它被打包但不作可选数据技能(`group=="runtime": continue`),运行时策略由 Host 实现,别把它当普通技能选。
- **刷新看内容戳不看发布号**:`.qwenpaw-data-builtin-version` + entry point 包的 SHA 摘要决定是否需要重装;漏 bump 会导致生产环境技能不更新。
- **自定义技能永不被静默覆盖**:无版本戳的旧内置只刷一次,用户技能不替换不删除——升级内置时要意识到两条轨。
- **唯一写路径 + 先记账后写盘**:绕过 `_write` 直接改文件会撕裂 revision 历史;顺序颠倒会产生"改了没法回滚"的孤儿。
- **apply_files 是乐观锁**:必须带 `expect`(读到时的内容),漏传等于放弃冲突检测;它只覆盖给定文件,其余保留。
- **内置技能只读**:人工 `save`/`uninstall` 对 `source=="builtin"` 直接 `PermissionError`;要改内置得走资产包发布流程,别在运行期动手。
- **禁止一次性预读所有技能**:按需加载既省 token 又防串扰,这是 `skill-hub-guide` 明确的行为约束。

**小结**:本篇拆解了系统的"知识层"——技能以纯资产包形态承载专家方法论,六层分工 + L0 路由把一句自然语言引向确定的分析链路;`.qwenpaw-data-builtin-version` 的内容摘要机制让 Host 精确刷新内置,而 `SkillManager` 的"先记账后写盘 + expect 乐观锁 + 内置只读"保证了人写与 RSI 自动进化的技能都能安全演进。下一篇文章第 14 篇《安全模型与前端/CLI/发布治理》,我们收束全局:RBAC 权限矩阵、scoped API keys 与 fail-closed、每 workspace 独立 Neo4j + 行级 scope,以及 Console 门户、CLI 命令组与 SBOM/审计/`verify.sh` 发布治理。
