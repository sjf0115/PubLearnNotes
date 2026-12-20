AI 编码助手很强大，但当需求只活在聊天记录里时，它的产出是不可预测的。你说"帮我加个深色模式"，AI 会自信地写出几百行代码——方向可能从一开始就是错的。SDD（Spec-Driven Development，规格驱动开发）正是为了解决这个问题而生：在写任何代码之前，先让人和 AI 就"要构建什么"达成一致。OpenSpec 则是当前最流行的轻量级 SDD 框架之一，它在你和 AI 之间加了一个薄薄的"共识层"。

这篇文章会带你搞懂 OpenSpec 的核心理念、目录模型与工件体系，并完成从安装到第一个变更归档的完整闭环。

> OpenSpec 版本：v2.4.1（2026-12-12 发布）
> 官方主页：https://openspec.dev/
> GitHub 主页：https://github.com/Fission-AI/OpenSpec
> 官方文档：https://openspec.dev/docs

## 1. 为什么 AI 时代需要 SDD

先看没有规格层时，AI 编程的典型困境：
- **模糊提示词 → 不可预测的产出**。"加个深色模式"这句话里藏着无数未言明的决策：主题状态放哪？要不要跟随系统偏好？偏好持久化到什么程度？AI 不会追问，它会替你做完所有决定，然后自信地交付一个"差不多但不是你想要的"东西。
- **需求散落在聊天记录里**。会话结束，上下文清零。下一个会话（或者下一个接手的同事）只能靠考古聊天记录来还原"当初为什么这么做"。
- **错误发现得太晚**。在一段提案里纠正一个误解是免费的；等 AI 写完 400 行代码再纠正，成本就完全不同了。

SDD 的核心主张用官方的话说就是五个词：**agree first, then build confidently**（先对齐，再放心构建）。它带来的收益是具体的：
- **提前拦截错误方向**。人和 AI 先审阅同一份计划，再动手写代码。
- **计划与代码同仓库存放**。六个月后，规格会告诉你（以及下一个 AI 会话）系统为什么是现在这个样子。
- **变更可审阅**。一个变更文件夹就是一个整洁的包裹：读提案、扫增量、查任务清单，不需要在聊天记录里考古。
- **适配存量代码库**。基于增量（delta）的描述方式，让你可以给一个 5 万行的老应用指定一处变更，而不必先把整个系统文档化。

## 2. OpenSpec 是什么

OpenSpec 是 Fission-AI 开源的 SDD 框架（TypeScript 实现，MIT 协议），官方主页给它的定位是 **轻量且可配置的规格框架**（a lightweight and configurable spec framework），在你和 AI 之间加了一个薄薄的"共识层"：你写下变更应该做什么，AI 起草细节，双方审阅同一份计划，然后才写代码。规格就是纯 Markdown——带具体场景的需求描述，没有任何需要学习的新语法。

官方主页的口号更直白：**"The spec framework for building the right thing and building it right"**——为"构建正确的东西，并正确地构建"而生的规格框架。主页把这句话拆成三层价值：
- **Refine the requirements**：打磨需求；
- **Validate that they describe the right thing**：校验规格描述是否正确；
- **Verify that the implementation matches**：验证实现与规格是否一致。

也就是说，OpenSpec 覆盖的不只是"写代码前对齐"这一个点，而是"需求 → 规格 → 实现"的完整链路：把想构建的东西写进规格，并随着工作演进，让你的团队和编码 Agent 始终保持对齐。

> 社区的采用规模也印证了这一定位（官方主页数据）：**77.0k GitHub Stars**、**每月超过 265,000 名开发者使用**、**每 2 秒就有一个新规格被创建**——用主页的话说，读完上一段的时间里，大约又有 5 个新规格诞生了。

### 2.1 设计哲学

官方 README 开宗明义地列出了五条哲学：
```
→ fluid not rigid          流动而非僵化
→ iterative not waterfall  迭代而非瀑布
→ easy not complex         简单而非复杂
→ built for brownfield not just greenfield  为存量系统而生，不只服务绿地项目
→ scalable from personal projects to enterprises  从个人项目到企业皆可扩展
```

这五条不是口号，它们直接对应了后文会讲到的机制设计：
- **流动而非僵化**：工件之间只有依赖关系，没有阶段门禁（phase gate），任何工件随时可以回头修改。
- **迭代而非瀑布**：实现过程中发现设计错了？改 `design.md` 然后继续，没有任何东西被锁死。
- **简单而非复杂**：秒级初始化，纯 Markdown 工件，按需定制。
- **为存量系统而生**：delta specs 只描述"变了什么"，不要求重述整个世界——这是 OpenSpec 区别于多数规格框架的关键设计。
- **可扩展**：个人单仓使用之外，还有面向团队的 Stores（跨仓库规划）、Presets（配置复用）等能力。

### 2.2 版本演进：从斜杠命令到 Skills

OpenSpec 的交互形态经历过三次大的演进，了解这段历史能帮你避开网上大量过时教程的坑：

| 阶段 | 交互形态 | 说明 |
| --- | --- | --- |
| 0.x（legacy） | `/openspec:proposal`、`/openspec:apply`、`/openspec:archive` | 阶段锁定式工作流，一次性生成全部工件 |
| 1.x（OPSX） | `/opsx:propose`、`/opsx:explore`、`/opsx:apply` 等 | 改为流动的动作式工作流，引入 schema 与 config.yaml |
| 2.0（2026-11） | `/openspec-propose`、`/openspec-apply-change` 等 skills | **移除全部 `/opsx:*` 命令**，技能统一安装到 `.agents/skills/`；Codex 中调用形式为 `$openspec-*` |

2.0 之后又快速迭代了几个值得关注的版本：
- **2.1 / 2.1.1**：支持全局 skills（一次安装全机可用）；技能改为随 CLI 包分发，离线、无 Git 环境也能安装。
- **2.2**：新增 `/openspec` 路由技能——用自然语言描述意图，路由器自动挑选并执行正确的技能。
- **2.3**：Lifecycle Actions，在创建/实现/归档等检查点上挂载自定义动作。
- **2.4 / 2.4.1**：Presets（跨项目复用同一套配置）与 Store 独立 checkout；更新 skills 前会保护你手工编辑过的文件。

> **本文全部采用 2.x 的 skills 命名。** 如果你看到的教程还在用 `/opsx:*`，说明它基于 1.x，命令拼写已失效（工作流思想仍然相通）。

## 3. 为什么是 OpenSpec?

AI 编码助手虽然功能强大，但如果需求仅仅停留在聊天记录里，结果往往难以预测。OpenSpec 引入了一个轻量级的规范层，让你在敲下第一行代码之前，就能与 AI 就“要构建什么”达成共识：
- 构建前先对齐 —— 在编写任何代码之前，人类与 AI 先在规范（Specs）上达成一致。
- 保持井然有序 —— 每个变更都会拥有专属文件夹，包含提案（proposal）、规范（specs）、设计（design）和任务（tasks）。
- 流畅地工作 —— 随时可以更新任何产物，没有死板的阶段门控（phase gates）限制。
- 使用你的工具 —— 通过新兴的 **skills（技能）标准** 接入各家工具，共用同一套技能文件，而不是为每个工具维护一套私有命令。官方主页的兼容清单包括：Claude Code、Codex、Cursor、GitHub Copilot、Gemini CLI、OpenCode、Cline、Continue、Devin Desktop、Kiro、Qoder、Trae、Zed Agent 等 30 多个工具，且仍在增长。

这四条承诺恰好对应了 OpenSpec 的四个核心设计：审阅闭环、变更文件夹、工件依赖图、skills 接入——接下来的章节会逐个展开。

### 3.1 与同类框架的对比

官方给出的对比口径如下：

| 框架 | 官方评价 | OpenSpec 的差异 |
| --- | --- | --- |
| Spec Kit（GitHub） | 虽然面面俱到，但太“重”了。死板的阶段门控、一堆 Markdown 文件，还得折腾 Python 环境。| 更轻量，让你能自由地迭代。|
| Kiro（AWS） | 功能确实强大，但代价是你被锁死在他们的 IDE 里，而且只能用 Claude 模型。| 能无缝接入你现有的开发工具。 |
| 什么都不用 | 如果没有规范约束，AI 编程就意味着模糊的提示词和不可预测的结果。| 在不搞繁琐形式主义（ceremony）的前提下，给你带来确定性。|

## 4. 核心概念：Specs 与 Changes

OpenSpec 的整个心智模型可以浓缩成一句话：**specs 是真相，changes 是提案，归档把提案折叠回真相。**

### 4.1 两个目录：真相与提案

初始化后，项目里会多出一个 `openspec/` 目录，核心只有两个子目录：
```mermaid
graph TB
    subgraph openspec目录
        S["specs/ 真相源：系统当前的行为"]
        C["changes/ 进行中的变更：每个变更一个文件夹"]
        A["changes/archive/ 已归档的历史变更"]
    end
    C -->|"归档时合并 delta specs"| S
    C -->|"归档时整体移入"| A
```

- **`specs/`——真相源（source of truth）**。描述系统 *现在* 如何行为，按领域（domain）组织：`auth/`、`payments/`、`ui/` 等。每个领域一个 `spec.md`，由需求（Requirement）和场景（Scenario）构成。它是"这个软件做什么"这个问题唯一公认的答案。
- **`changes/`——提案区**。想新增、修改或删除行为时，创建一个 change：一个文件夹装下这次工作的全部——提案、设计、任务清单和规格增量。**一个变更、一个文件夹、一个特性。**

这种分离带来三个直接好处：多个变更可以并行推进互不冲突；变更在影响主规格之前可以被完整审阅；归档后历史上下文完整保留。

### 4.2 Delta Specs：描述变化，而非整个世界

Delta specs 是 OpenSpec 最核心的概念，也是它擅长存量系统（brownfield）的原因。在变更文件夹里，你 **不重写整份规格**，只写一个小增量：
```
# Delta for Auth

## ADDED Requirements

### Requirement: Two-Factor Authentication
The system MUST support TOTP-based two-factor authentication.

#### Scenario: 2FA login
- GIVEN a user with 2FA enabled
- WHEN the user submits valid credentials
- THEN an OTP challenge is presented
- AND login completes only after valid OTP

## MODIFIED Requirements

### Requirement: Session Expiration
The system MUST expire sessions after 15 minutes of inactivity.
(Previously: 30 minutes)

#### Scenario: Idle timeout
- GIVEN an authenticated session
- WHEN 15 minutes pass without activity
- THEN the session is invalidated

## REMOVED Requirements

### Requirement: Remember Me
(Deprecated in favor of 2FA. Users should re-authenticate each session.)
```

三个段落对应三种操作，归档时各自执行不同的合并规则：

| 段落 | 含义 | 归档时的行为 |
| --- | --- | --- |
| `## ADDED Requirements` | 新增行为 | 追加到主规格 |
| `## MODIFIED Requirements` | 修改行为 | 替换主规格中的同名需求 |
| `## REMOVED Requirements` | 废弃行为 | 从主规格中删除；若删光了最后一个需求且变更声明了 `retire_capabilities: true`，则整个能力退役、规格文件删除 |

为什么用增量而不是全量规格？官方给出四个理由，每一个都值得展开：
- **清晰**。增量直接展示"变了什么"。读全量规格时，你得在脑子里把它和当前版本做 diff——这正是审阅者最容易出错的地方。
- **避免冲突**。两个变更可以触碰同一个规格文件而不冲突，只要它们修改的是不同需求。
- **审阅效率**。审阅者只看变化，不看未变的上下文，注意力集中在真正重要的地方。
- **存量友好**。大多数工作是修改既有行为。增量让"修改"成为一等公民，而不是事后补丁。

### 4.3 工件依赖图

每个变更文件夹包含四类工件（artifact），它们按自然顺序层层递进：
```mermaid
graph TB
    P["proposal.md 为什么 + 范围"] --> S["specs/ 变了什么（delta）"]
    P --> D["design.md 怎么做（技术方案）"]
    S --> T["tasks.md 实施步骤清单"]
    D --> T
    T --> I["implement 动手实现"]
```

| 工件 | 职责 |
| --- | --- |
| `proposal.md` | "为什么"和"做什么"：意图、范围、高层方案 |
| `specs/` | Delta specs：ADDED/MODIFIED/REMOVED 的需求 |
| `design.md` | "怎么做"：技术方案与架构决策 |
| `tasks.md` | 带复选框的实施清单 |

注意这张图不是流水线，而是 **依赖图**。它由 schema 定义，默认的 `spec-driven` schema 长这样：
```
name: spec-driven
artifacts:
  - id: proposal
    generates: proposal.md
    requires: []              # 无依赖，可以最先创建
  - id: specs
    generates: specs/**/*.md
    requires: [proposal]      # 需要 proposal 先存在
  - id: design
    generates: design.md
    requires: [proposal]      # 与 specs 平行，只依赖 proposal
  - id: tasks
    generates: tasks.md
    requires: [specs, design] # 需要两者都就绪
```

官方反复强调一句话：**"Dependencies are enablers, not gates"**（依赖是使能器，不是门禁）。它的含义是：
- 依赖关系只表示"接下来 *可以* 创建什么"，不表示"必须按顺序创建什么"。specs 和 design 都只依赖 proposal，谁先谁后无所谓；简单变更甚至可以跳过 design。
- 实现过程中发现设计错了？直接改 `design.md` 继续干。发现范围该收缩？更新 proposal。没有任何东西被锁死。
- 依赖存在的唯一目的，是让 AI 拿到它需要的上下文——没有 specs 就写不出好的 tasks——而不是把你框住。

这个设计的优点是诚实：真实工作本来就是 messy 且迭代的。代价是纪律：既然没有任何东西强制你前进，保持变更聚焦、不让它无限膨胀，就是你自己的责任了。

### 4.4 Spec 格式：行为契约，而非实现计划

主规格的结构非常克制，看一个认证领域的例子：
```
# Auth Specification

## Purpose
Authentication and session management for the application.

## Requirements

### Requirement: User Authentication
The system SHALL issue a JWT token upon successful login.

#### Scenario: Valid credentials
- GIVEN a user with valid credentials
- WHEN the user submits login form
- THEN a JWT token is returned
- AND the user is redirected to dashboard

#### Scenario: Invalid credentials
- GIVEN invalid credentials
- WHEN the user submits login form
- THEN an error message is displayed
- AND no token is issued
```

逐层拆解这个格式的设计意图：
- **`### Requirement:` 是"什么"**。陈述系统必须具有的行为，不指定实现。SHALL/MUST/SHOULD/MAY 这些 RFC 2119 关键词传达要求强度：MUST/SHALL 是绝对要求，SHOULD 是推荐但允许例外，MAY 是可选。
- **`#### Scenario:` 是"何时"**。给出可验证的具体例子，采用 GIVEN/WHEN/THEN 结构。好的场景是可测试的（你能为它写一个自动化测试），并且同时覆盖正常路径与边界情况——上面例子里"有效凭证"和"无效凭证"就是一对。
- **规格是行为契约（behavior contract）**。该写的是：用户或下游系统依赖的可观测行为、输入输出与错误条件、外部约束（安全/隐私/可靠性/兼容性）。不该写的是：内部类名函数名、库和框架选型、逐步实现细节——那些属于 `design.md` 和 `tasks.md`。

官方给了一个快速判别法：**如果实现可以改变而外部可见行为不变，那它大概率不属于规格。**

此外，OpenSpec 提倡"渐进严谨"（progressive rigor）：默认用 Lite 规格——简短的行为优先需求、清晰的边界、几个具体验收条件；只有跨团队/跨仓库变更、API 契约变更、迁移、安全隐私相关变更才升级为 Full 规格。大多数变更应该停留在 Lite 模式，避免官僚化。

### 4.5 归档：把变更折叠回真相

工作完成后执行归档，发生三件事：
1. **合并增量**。ADDED 追加、MODIFIED 替换、REMOVED 删除，delta specs 应用到对应的主规格。
2. **移入归档**。变更文件夹整体移动到 `changes/archive/`，带日期前缀（如 `2026-12-19-add-dark-mode/`）便于按时间排序。
3. **保留上下文**。所有工件原样保存在归档里——不只记录了"改了什么"，还有解释"为什么"的提案、解释"怎么做"的设计、展示工作过程的任务清单。

于是形成一个良性循环：specs 描述当前行为 → change 以增量提出修改 → 实现让修改成真 → 归档把增量合并回 specs → specs 描述新行为 → 下一个变更基于更新后的 specs 继续。规格随一次次归档有机生长，而不是靠某次"补文档运动"。

## 5. 安装与初始化

### 5.1 安装 CLI

CLI 每台机器只需安装一次，三种主流方式。

**(1) 独立安装（推荐，无依赖）**：
```bash
# macOS / Linux
curl -fsSL https://openspec.dev/cli/install.sh | sh
curl -fsSL https://openspec.dev/cli/install.sh | OPENSPEC_VERSION=v2.4.1 sh

# Windows PowerShell
irm https://openspec.dev/cli/install.ps1 | iex
```

**(2) npm**（需要 Node.js 22.20.0 或更新版本）：
```bash
npm install -g @fission-ai/openspec@latest
```
> 通过 node --version 查看版本。此外官方主页同时列出了 pnpm、bun、yarn、Nix 的等价安装方式，任选其一即可。

**(3) Homebrew**（macOS / Linux，自动携带 Node 依赖，已进 homebrew-core）：
```bash
brew install openspec
```

### 5.2 验证安装

安装完成后，通过查看版本号来验证是否安装成功：
```bash
openspec --version
```
输出版本号即说明 CLI 已在 PATH 中。安装选项（指定版本/目录）、手动下载、完整性校验、更新与卸载的完整细节，参见官方文档[OpenSpec 安装指南](https://openspec.dev/docs/installation)。

### 5.3 初始化项目

在具体的项目中使用 OpenSpec 前，需要在项目根目录下进行初始化。进入项目目录执行如下命令：
```bash
cd your-project
openspec init
```
> 默认一般是在你的代码仓库中初始化：规范和变更与它们所描述的代码放在一起，并随代码一同进行版本管理。另一种是 Beta 方案，在 Store 中初始化：一个独立的规划仓库，供多个代码仓库共享使用，适用于多仓库协作场景，或希望将规划工作与代码仓库完全隔离的情况。

如果有提示，选择你使用的编程工具：
```
Note: OpenSpec collects anonymous usage stats. Opt out: OPENSPEC_TELEMETRY=0 or openspec config set telemetry.enabled false
? Select tools to set up (87 available)
  Selected:  Qoder
  Search: [type to filter]
  ↑↓ navigate • Space toggle • Backspace remove • Enter confirm
  › [x] Qoder (selected)
    [ ] Amp
    [ ] Antigravity
    [ ] AtomCode
    [ ] Auggie (Augment CLI)
    [ ] IBM Bob
    [ ] Claude Code
    [ ] Cline
    [ ] Command Code
    [ ] CodeArts
    [ ] Codex
    [ ] DeepSeek Harness
    [ ] Devin Desktop (formerly Windsurf)
    [ ] ForgeCode
    [ ] CodeBuddy Code (CLI)
  (1/6)
```
在这我们选择 Qoder，OpenSpec 会自动安装它们所需的技能 Skills：
```
OpenSpec Setup Complete

Created: Qoder
7 skills in ~/.agents/skills/ for every project on this machine
Config: openspec/config.yaml (schema: spec-driven)
```
> 如果你希望将技能保留在项目仓库中，请改为运行 openspec init --scope project。

如果你的工具运行在 IDE 中，请重启它以加载新安装的技能。

init 在每个项目的仓库根目录生成一个 `openspec/` 文件夹：
```
openspec/
├── config.yaml     项目设置及提供给 AI 的上下文
├── specs/          你的规范（目前为空）
└── changes/        进行中的变更（目前为空）
    └── archive/    已完成的变更归档到此处
```

技能 Skills 文件的存放位置取决于你选择的安装方式：
```
.agents/skills/
├── openspec/                      输入任何请求，它会自动匹配合适的技能
├── openspec-explore/              先思考一个想法
├── openspec-propose/              发起变更提案
├── openspec-apply-change/         执行变更中的任务
├── openspec-update-change/        修改变更计划
├── openspec-sync-specs/           将变更中的规范更新同步到 specs/
├── openspec-archive-change/       将已完成的变更移入归档
├── openspec-verify-change/        检查实现是否与计划一致（默认不包含）
└── openspec-bulk-archive-change/  一次归档多个变更（默认不包含）
```

安装范围有两种选择：
- **全局安装（默认）**：技能装到本机全局目录（如 `~/.agents/skills/`），一次安装，所有项目可用。官方推荐大多数团队使用这种方式。
- **项目级安装**：`openspec init --scope project`，技能留在仓库里随 Git 提交。适合需要让托管 Agent（如 GitHub 托管的 Copilot agent）直接从仓库读取技能的场景。选择会记录在 `openspec/config.yaml` 的 `skillsScope` 中，队友拉取后不会被反复询问。

## 6. 实战：第一个变更

你不必先选定技术栈、也不需要一套完整架构就可以开始使用。在项目目录中初始化 OpenSpec，然后让 Agent 和你一起调研备选方案。在 AI 对话里输入：
```
Help me explore a task tracker from scratch. I have not picked a stack. Compare the options and help me choose the first behavior to build.
```
先确定首次变更需要实现的内容，后续架构选型暂时保留弹性空间。让 Agent 给出这一次变更的方案，再按下面流程执行。随着项目演进，你可以回过头重新调整架构。

### 6.1 一图看懂整个循环

每一次变更都遵循相同的五个步骤：你和 Agent 一起梳理想法，Agent 起草一份计划，写代码之前由你修正这份计划，Agent 依据此计划完成开发，归档操作把已上线的内容更新到规格。

![](img-open-spec-quickstart-1.png)

### 6.2 先搞清楚：命令在哪里输入

这是新手最容易绊倒的地方，OpenSpec 有两个完全不同的入口：
- **`openspec ...` 命令在终端运行**：如 `openspec init`、`openspec list`，负责安装、初始化、查看与校验。
- **`/openspec-*` 技能在 AI 助手的聊天框输入**：就是你平时让 AI 写代码的那个输入框。没有单独的"交互模式"要启动，输入斜杠命令，助手就会接管。

> 所有提示词都直接发到 AI 对话窗口，也就是你平时要代码的那个地方。示例用的自然语言编写，所以在各类工具上都能正常运行。你也可以直接调用 skill；调用语法会随工具不同而有差异。

### 6.3 不知道该问什么？从 openspec 开始

`openspec` 是一个路由技能，是 OpenSpec 所有能力的统一入口。你无需记全所有技能。调用它，说出你想做的事，它会检查你项目的真实状态，然后直接回答你，或把活儿交给为这件事专门构建的那个技能。一次提出多个需求，它会按顺序逐一完成，并在任何一步需要你点头的地方停下来。当你不确定某件事该怎么做、想知道某个变更进行到哪一步、或想一次性完成几个步骤时，就用它。当你已经清楚要用哪个技能时，就直接调用那个技能。
```
/openspec what should I do next on add-rate-limiting?
/openspec how do I make proposals always list what's out of scope?
/openspec finish the tasks on add-rate-limiting, then archive it
```

#### 6.3.1 探索（Explore）

在生成计划之前，先和 Agent 一起把想法梳理清楚。在 AI 对话中输入：
```
Help me explore how rate limiting should work in this app.
```
Explore（探索）是一种思考模式。Agent 会调查你的代码库，提出关键的问题，草拟出若干方案，并对假设提出质疑。这个模式不会编写代码。除非你让它记录下你们做出的决定，或在它主动提议时你确认同意，否则它不会产出其他内容。它的最终输出，是一个打磨的更清晰可靠的想法。这个阶段可以持续多久，完全取决于问题本身的复杂度。当整体方案感觉稳妥合适之后，再进入下一环节：
```
Propose the change we just discussed.
```
这句指令会触发 `propose`，由它承接你们刚才敲定的全部结论。你可以跳过第 2 步里的第一条提示词。

#### 6.3.2 提案（Propose）

Propose（提案）将想法转化为一份可供评审的完整的计划 plan。如果你是从 Explore 阶段过来的，该动作已经自动执行过了。如果你直接开始，想法已经在你脑中明确，可以直接发送指令：
```
Propose a change to add rate limiting.
```
Agent 会问清它需要补全的信息，然后写出一个变更目录：
```
openspec/changes/add-rate-limiting/
 ├── proposal.md      // 变更缘由，以及要改动哪些内容
 ├── specs/           // “何为完成”：可验证的需求规格
 ├── design.md        // 技术决策（只有复杂变更才会生成）
 └── tasks.md         // 实现任务检查清单
```
此时还不会生成业务代码，Propose 只输出方案。

#### 6.3.3 审查并修正计划

**在还没有写任何代码之前就修正方案**。请按如下顺序审阅文件：
- `proposal.md`：要解决的问题是否准确？改动范围大小是否合理？
- `specs/`：这是价值最高的一处阅读。如果满足这些需求，你是否认可该功能已经交付完成？
- `tasks.md`：任务清单是否完整覆盖全部规格？有没有额外增加需求范围之外的工作？

两种修改方式任选其一：
- 自己动手编辑文件。这些产出物都是普通 Markdown 文件，文件本身就代表整套计划。
- 告诉你的 Agent 存在的问题（例如：“这份规格遗漏了未登录访问的场景”），由它重新修订产出物。

#### 6.3.4 执行（Apply）

Apply（执行）根据计划生成业务代码。建议新开一个对话会话，干净的上下文窗口更利于代码实现。在 AI 对话输入：
```
Apply the add-rate-limiting change.
```
Agent 会读取变更目录，按 `tasks.md` 逐项推进，每完成一项就勾选对应的任务。
- 如果执行中断 / 上下文丢失：新开会话，再次执行该指令。它会从第一个未勾选的任务继续往下跑。
- 如果发现计划本身有问题：回到第 3 步，修改计划产出文件（两种方式任选其一），再继续执行。
- 进度全部保存在 `tasks.md` 的复选框里，不存在任何模型记忆的隐藏状态。

#### 6.3.5 归档（Archive）

归档操作做两件事：：
- 将本次变更对应的需求更新到主 `specs`；
- 并把变更目录移入归档目录（在 `/openspec/changes/archive/*` 下）。

当 `tasks.md` 里面所有复选框全部勾选完毕，在 AI 对话输入：
```
Archive the add-rate-limiting change.
```
逐步看看归档都做了什么。

##### 步骤 1：变更开发完成

开发实现已经全部做完。增量规格（本次变更新增的需求）还存放在变更目录内；此时主 `specs` 目录尚未纳入限流相关内容。
```
openspec/
├── specs/                                   (no rate-limiting spec yet)
└── changes/
    └── add-rate-limiting/
        ├── proposal.md
        ├── tasks.md                         every box checked
        └── specs/
            └── rate-limiting/
                └── spec.md                  the delta: ADDED requirements
```

##### 步骤 2：需求落进 specs/

增量规格里的每一条需求都会落到主规格中：新增的（added）往后追加，修改的（modified）替换掉旧版本。如果是新增业务，则会生成一份新的规格文件。
```
openspec/
├── specs/
│   └── rate-limiting/
│       └── spec.md                          gains "Requirement: Rate limiting"
└── changes/
    └── add-rate-limiting/
        └── specs/
            └── rate-limiting/
                └── spec.md                  the delta, source of the merge
```

##### 步骤 3：目录移入 archive/

整个变更目录（连同增量规格）会增加日期前缀，移动到 archive 归档目录，文件不会被删除。

![](img-open-spec-quickstart-2.png)

##### 步骤 4：规范描述的是"已构建出的系统"

`changes/` 目录清空，准备承接下一次变更。`specs/` 是系统能力的唯一可信源；`archive/` 保存系统一路演化的完整历史记录。

![](img-open-spec-quickstart-3.png)

## 7. 小结

OpenSpec 的全部精髓可以收拢成一个循环：**specs 记录真相 → propose 起草增量提案 → 人工审阅对齐 → apply 逐项实现 → archive 把增量折叠回真相**。它不发明新语法，不锁定工具，不设阶段门禁，只用纯 Markdown 和一张依赖图，就把"先对齐、再构建"变成了 AI 编程的默认姿势。
