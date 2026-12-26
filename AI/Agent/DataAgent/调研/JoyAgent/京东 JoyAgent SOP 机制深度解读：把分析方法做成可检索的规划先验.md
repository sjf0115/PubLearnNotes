> 京东开源的 [joyagent-jdgenie](https://github.com/jd-opensource/joyagent-jdgenie)（JoyDataAgent）在诊断分析里放了一个很实用的机制——**SOPPlan**：把分析师沉淀好的分析流程存进向量库，用户提问时召回相似 SOP，按匹配度柔性注入到「规划」阶段，让 LLM 的自由发挥变成「有参考的发挥」。
>
> 本文以源码为准（`genie-tool/genie_tool/tool/plan_sop.py`、`genie-tool/genie_tool/util/qdrant_utils.py`、`genie-backend` 的 `PlanSolveHandlerImpl / PlanningAgent / ExecutorAgent / SopRecallService` 等），把这条链路从**数据结构 → 入库 → 召回 → 决策 → 渲染 → 服务出口 → 编排注入**逐层拆到底，最后提炼出可迁移到我们 DataAgent 的方案参考。

---

## 1. SOP 是什么，解决什么问题

### 1.1 一句话定位

README_DataAgent 里对它的定义是：

> **SOPPlan：除了通用的诊断分析功能，此外还支持用户预定义分析流程。基于用户预定义分析流程，升级 Plan & Solve 模式为 SOPPlan 模式。**

它针对的痛点是：诊断分析类问题「没有固定答案、无法用例行报表呈现」。如果直接让 LLM 自由规划，同一个问题十次能生成十种质量参差的分析计划，专家早就固化好的分析套路（先定位异动 → 再维度下钻 → 再关联归因）每次都要模型重新想一遍，还经常漏步骤。

SOP 的本质不是硬编码 workflow 引擎，而是——

> **检索增强的规划先验（Retrieval-Augmented Planning）**：把领域分析经验向量化存起来，提问时召回相似 SOP，按置信度柔性注入 Prompt。

### 1.2 端到端全景

```mermaid
graph TB
    subgraph UI["用户 / 前端"]
        A["预定义 SOP 列表"]
        Q["用户 query"]
    end
    subgraph PY["Python 工具层 genie-tool"]
        ING["SOP 入库：双向量写 Qdrant"]
        SC["PlanSOP.sop_choose"]
        RC["双路召回 name + sop_string"]
        DM["三档决策 _get_filter_mode"]
        RD["渲染 choosed_sop_string"]
        API["POST /v1/tool/sopRecall"]
    end
    subgraph JAVA["Java 编排层 genie-backend"]
        SR["SopRecallService"]
        HS["PlanSolveHandlerImpl.handleSopRecall"]
        CTX["AgentContext.sopPrompt"]
        PA["PlanningAgent"]
        EA["ExecutorAgent"]
    end
    A --> ING
    Q --> SR --> HS --> SC
    SC --> RC --> DM --> RD --> API --> HS
    ING -.向量召回.-> RC
    HS -->|"替换 sop 占位符"| CTX
    CTX --> PA
    CTX --> EA
    PA --> LOOP["Plan 与 Execute 主循环"]
    LOOP --> EA
```

涉及的核心文件清单（源码阅读地图）：

| 层 | 文件 | 职责 |
|----|------|------|
| 数据结构 | `genie_tool/tool/plan_sop.py` `SOPDict` | SOP 的内存表示 |
| 入库 | `genie_tool/util/qdrant_utils.py` `test()` | 双向量写入 Qdrant |
| 召回+决策+渲染 | `genie_tool/tool/plan_sop.py` `PlanSOP` | 整个 Python 侧核心 |
| Prompt 模板 | `genie_tool/prompt/plan_sop.yaml` | 三档模式的指令文案 |
| 服务出口 | `genie_tool/api/tool.py` `/sopRecall` | 对 Java 暴露 HTTP |
| 召回客户端 | `com/jd/genie/service/SopRecallService.java` | Java 调 Python |
| 编排 | `com/jd/genie/service/impl/PlanSolveHandlerImpl.java` | SOP 注入 + 主循环 |
| 注入落点 | `PlanningAgent.java` / `ExecutorAgent.java` | 把 SOP 塞进 Prompt |

---

## 2. 数据结构层：SOPDict 与「三层语义」

一条 SOP 在 Python 侧用 [SOPDict](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-tool/genie_tool/tool/plan_sop.py#L43-L69) 承载：

```python
@dataclass
class SOPDict:
    sop_id: int
    sop_name: str        # 名称 —— 抓「问题意图」
    sop_type: str
    description: str
    sop_string: str      # 内容全文 —— 抓「步骤语义」
    sop_json_string: str # 结构化原始定义
    vector_type: str     # 标记这条向量是 name 还是 sop_string
    score: float = None
    parameters: dict = None

    def __init__(self, **kwargs):
        field_names = {f.name for f in fields(self.__class__)}
        dataclass_kwargs = {k: v for k, v in kwargs.items() if k in field_names}
        extra_kwargs = {k: v for k, v in kwargs.items() if k not in field_names}
        for key, value in dataclass_kwargs.items():
            setattr(self, key, value)
        for key, value in extra_kwargs.items():   # 额外字段也照单全收
            setattr(self, key, value)
```

**第一个设计细节**：这个自定义 `__init__` 会把「不在字段清单里的额外 key」也 `setattr` 上去。这意味着召回结果 payload 里任何 Qdrant 附带的字段（比如租户 id、标签）都不会丢，也不会报错——**对上游存储 schema 的演进高度宽容**。这是工程上很务实的一手：召回层不因字段增减而崩。

一条 SOP 真正的「内容」藏在 `sop_json_string`，它是这样的三层结构（取自源码 `__main__` 与 `qdrant_utils.test()` 样例）：

```json
{
  "sop_name": "对销售数据进行综合分析",
  "sop_desc": "对销售数据进行综合分析",
  "sop_steps": [
    { "title": "进行销售趋势分析",
      "steps": ["使用分析工具，按月/季度/年统计销售额、利润等，识别周期性变化。"] },
    { "title": "进行客户细分分析",
      "steps": ["使用分析工具，对公司、消费者、小型企业等不同客户群体进行对比分析。"] },
    { "title": "报告呈现",
      "steps": ["基于前面步骤的分析和结论，进行汇总展示最终的 HTML 报告"] }
  ]
}
```

**「三层语义」是整套机制的骨架**：

```mermaid
graph LR
    N[sop_name 名称<br/>= 什么问题] --> D[sop_desc 描述<br/>= 何时该用]
    D --> S[sop_steps 步骤<br/>= title 分组 + 子步骤]
```

- **name/desc** 回答「这是解决哪类问题的」——用于召回匹配意图；
- **steps[].title** 回答「分几个阶段」——用于给计划分段；
- **steps[].steps[]** 回答「每阶段具体做什么」——用于给执行器下达任务。

值得注意：子步骤里出现了 `{{分析工具}}`、`{{html工具}}` 这样的占位符——**SOP 是「方法模板」而非「最终计划」**，工具名要到运行时才由 LLM 结合可用工具落地。这个设计让同一份 SOP 能跨不同工具集复用。

---

## 3. 入库层：一条 SOP 拆成两个向量点

召回质量的前提是入库结构。`qdrant_utils.py` 的 `test()` 演示了 SOP 如何被写进 Qdrant（collection `sop_plan`，`Distance.COSINE`，`vector_size=1024`）：

```python
_sops = [{
    "description": sop["sop_desc"],
    "sop_id": str(index),
    "sop_name": sop["sop_name"],
    "sop_json_string": json.dumps(sop, ensure_ascii=False),
    # 关键：sop_string = 名称 + 描述 + 各步骤标题与内容拼平
    "sop_string": sop["sop_name"] + "\n" + sop["sop_desc"]
                  + "\n".join([step["title"] + "\n".join(step["steps"]) for step in sop["sop_steps"]]),
    "sop_type": "list",
} for index, sop in enumerate(SOP1)]

for index, sop in enumerate(_sops):
    # ① 名称向量
    sop.update({"vector_type": "name"})
    points.append({"id": index + 1,
                   "vector": emb_client.get_vector(sop["sop_name"]),
                   "payload": sop})
    # ② 内容向量
    sop.update({"vector_type": "sop_string"})
    points.append({"id": index + len(_sops) + 1,
                   "vector": emb_client.get_vector(sop["sop_string"]),
                   "payload": sop})
qd_recall.insert(points=points)
```

**这是最值得抄的一笔**：同一条 SOP 会被 embedding 成**两个向量点**写进同一个 collection——

```mermaid
graph TB
    SOP[一条 SOP] --> P1[点1: 向量 = embed of sop_name<br/>vector_type=name]
    SOP --> P2[点2: 向量 = embed of sop_string<br/>vector_type=sop_string]
    P1 --> QD[(Qdrant sop_plan)]
    P2 --> QD
```

为什么要两个点？因为**「名称匹配」和「内容匹配」是两种不同的相似度信号**：

- 用户问「分析产品销量」——短、口语化，靠 **name 向量**命中「对销售数据进行综合分析」这类标题；
- 用户贴了一大段需求描述——靠 **sop_string 向量**命中「步骤语义是否贴合」。

`vector_type` 就是区分这两类点的过滤标签，召回时各查一次。**双 id 命名（`index+1` 与 `index+len+1`）保证名称点与内容点在 Qdrant 里 id 不冲突**，且 payload 完整携带原 SOP，召回后无需回查。

> Embedding 走 `EmbeddingClient`（`normalize=True` 归一化），配合 COSINE 距离，归一化向量的余弦相似度通常落在约 [0,1]（一般非负），这正是后面 0.9/0.2 阈值能成立的基础。

---

## 4. 召回层：双路召回 + rerank 降级

[PlanSOP.sop_choose()](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-tool/genie_tool/tool/plan_sop.py#L127-L189) 是 Python 侧总入口，第一步就是召回，且有**两条互斥路径**：

```python
def sop_choose(self, query, sop_list=[]):
    SOP_QDRANT_ENABLE = os.getenv('SOP_QDRANT_ENABLE', "").lower() == "true"
    if not SOP_QDRANT_ENABLE and sop_list:
        # 降级路径：无 Qdrant，用 BGE rerank 对候选直接打分
        name_scores = get_rerank(query=query, doc_list=[s["sop_name"] for s in sop_list], url=self.bge_rerank_url)
        step_scores = get_rerank(query=query, doc_list=[s["sop_string"] for s in sop_list], url=self.bge_rerank_url)
        for name_score, steps_score, sop in zip(name_scores, step_scores, sop_list):
            sop["score"] = name_score + steps_score      # 双信号求和
            sop_name_recall.append(SOPDict(**sop))
    else:
        # 正常路径：Qdrant 双向量类型各召回一次
        sop_name_recall  = self.sop_recall(query, vector_type="name")
        sop_steps_recall = self.sop_recall(query, vector_type="sop_string")

    all_sop_recall = sop_name_recall + sop_steps_recall
    all_sop_recall = self.sop_dedup(all_sop_recall)       # 按 sop_id 去重
    all_sop_recall = sorted(all_sop_recall, key=lambda x: x.score, reverse=True)
    all_sop_recall = all_sop_recall[:self.max_recall_sop_number * 2]
    ...
```

逐段拆解：

1. **两条路径产出同构的「带 score 的 SOP 列表」**。有 Qdrant 走向量召回；没 Qdrant 就把用户预定义的 `sop_list` 丢给 BGE rerank，`score = name_score + steps_score`（名称相关性 + 内容相关性双打分求和）。**殊途同归**，下游决策逻辑完全不用关心分数从哪来。
2. **`sop_dedup` 按 `sop_id` 去重**——因为 name 路和 sop_string 路很可能召回到同一条 SOP（它俩是同一 SOP 的两个向量点），合并后必须按 `sop_id` 折叠，保留先出现的那条。
3. **排序后取 `max_recall_sop_number * 2`（即 10 条）** 作为候选池，交给下一步决策再收窄。多召回一点、决策再筛，是 RAG 的常规「召回-精排」两段式。

`_get_filter_mode` 之前的这套「双路召回 + 去重 + 排序」，与 `qdrant_utils.test()` 里的「双向量入库」是**严格对应的**——入库埋了几个 vector_type，召回就按几个 vector_type 查。

### 4.1 `sop_recall` 内部还有第三种兜底：内置默认 SOP

`else` 分支调用的 [sop_recall()](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-tool/genie_tool/tool/plan_sop.py#L191-L239) 本身又是一个三岔口，读源码时极易漏掉：

```python
def sop_recall(self, query, vector_type="name") -> str | None:
    SOP_QDRANT_ENABLE = os.getenv('SOP_QDRANT_ENABLE', None)  # 注意：这里是原始字符串
    if SOP_QDRANT_ENABLE:
        if qdrant_url:                       # ① 走 TR_QDRANT_URL 远程召回（threshhold=-1，不截断）
            _sops = get_qd_server_recall(..., threshhold=-1)
        else:                                # ② 走本地 QdrantRecall.search（按 vector_type 过滤）
            _sops = qdrant_recall_obj.search(query_vector, filters)
    else:
        # ③ 关键：两者都没配时，返回一条【硬编码内置 SOP】
        _sops = [{"sop_name": "对销售数据进行综合分析", ..., "score": 0.636863648891449}]
```

这条兜底 SOP 的 `score` 被写死为 **0.6368**，恰好落在 `0.2 < 0.6368 < 0.9` 区间——也就是说：**当既没启用 Qdrant、`sop_list` 又为空时，joyagent 并不会退回「无 SOP 自由规划」，而是用这条内置的「销售综合分析」流程作为 COMMON 模式先验**。（此点极易误判，详见复盘。）

### 4.2 默认部署下 rerank 分支其实不触发

再强调一个集成事实：**Java 侧根本不传 `sopList`**。[SopRecallRequest.java](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-backend/src/main/java/com/jd/genie/agent/dto/SopRecallRequest.java) 只有 `requestId + query` 两个字段，而 Python `SopChooseRequest.sop_list` 默认为空列表。于是 `sop_choose(query, sop_list=[])` 里 `if not SOP_QDRANT_ENABLE and sop_list:` 的第二个条件恒假——**BGE rerank 那条「降级路径」在默认 Java 集成下几乎不会被触发**，线上实际只走 `sop_recall`（Qdrant 或内置兜底）。所以更准确的描述是：`sop_choose` 有「主路径 + 理论上的 rerank 分支」，而默认部署只跑主路径。

---

## 5. 决策层：三档模式（整套机制的灵魂）

这是 SOPPlan 最核心的设计。[_get_filter_mode()](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-tool/genie_tool/tool/plan_sop.py#L242-L263) 用**候选池里的最高分**决定「对模型的约束强度」：

```python
def _get_filter_mode(self, recall_sops):
    choosed_sop = recall_sops
    if not recall_sops:
        filter_mode = SOP_MODE.NO_SOP_MODE
    elif recall_sops[0].score > self.high_query_similarity_threshold:      # > 0.9
        filter_mode = SOP_MODE.HIGH_MODE
        choosed_sop = recall_sops[:self.high_recall_sop_number]            # 取 top2
    elif recall_sops[0].score < self.no_sop_similarity_threshold:          # < 0.2
        filter_mode = SOP_MODE.NO_SOP_MODE
        choosed_sop = recall_sops[:self.max_recall_sop_number]             # 取 top5
    else:
        filter_mode = SOP_MODE.COMMON_MODE
        choosed_sop = recall_sops[:self.max_recall_sop_number]             # 取 top5
    return filter_mode, choosed_sop
```

阈值都是文件顶部的常量（可被 `PlanSOP.__init__` 覆盖）：

```python
DEFAULT_HIGH_QUERY_SIMILARITY_THRESHOLD = 0.9   # 高相关
DEFAULT_NO_SOP_SIMILARITY_THRESHOLD = 0.2       # 快速判无 SOP
MAX_RECALL_SOP_NUMBER = 5
HIGH_RECALL_SOP_NUMBER = 2
```

> 一个前提：无论远程 `get_qd_server_recall` 还是本地 `QdrantRecall.search`，其 `score_threshold` 都传的是 **-1**，即**向量库侧几乎不做截断、能召回的都召回**；0.9/0.2 这两道线完全是 `_get_filter_mode` 拿到候选后做的**事后判定**。

三档模式本质是一个**基于置信度的软熔断**：

```mermaid
graph TB
    S["最高召回 score"] --> C1{"score 大于 0.9 ?"}
    C1 -->|是| H["HIGH_MODE<br/>必须严格照 SOP 出计划<br/>取 top2"]
    C1 -->|否| C2{"score 小于 0.2 ?"}
    C2 -->|是 或 召回为空| N["NO_SOP_MODE<br/>不注入具体流程<br/>自由规划"]
    C2 -->|否| M["COMMON_MODE<br/>参考 top5 SOP 再生成"]
```

- **HIGH（强匹配）**：几乎确定用户就是要这条 SOP，直接命令模型「严格生成如 SOP 所示的计划」。省 token、锁稳定、防跑偏。
- **COMMON（弱匹配）**：沾边但不完全对，让模型「参考」这些 SOP 自行组合，兼顾检索的客观性与生成的灵活性。
- **NO_SOP（无匹配）**：最高分都低于 0.2，说明库里根本没有相关流程，与其硬凑一条误导模型，不如退回纯自由规划。

**灵魂在于「用最高分而非每条分数分档」且「低分直接放弃而非勉强参考」**——宁可不用先验，也不被错误先验带偏。这是「先验」与「灵活性」之间的平衡阀，是整套设计最值得学习的地方。

---

## 6. 渲染层：三套 Prompt + 文本拼装 + 正则防坑

定完模式，`sop_choose` 从 [plan_sop.yaml](file:///Users/smartsi/学习/Code/source/joyagent-jdgenie/genie-tool/genie_tool/prompt/plan_sop.yaml) 取对应指令，再把 SOP 展开成模型易读文本。

### 6.1 三套模式 Prompt

```python
plan_sop_prompts = get_prompt("plan_sop")   # 从 yaml 加载
if sop_mode == SOP_MODE.HIGH_MODE:
    prompt = plan_sop_prompts["high_mode_prompt"]
elif sop_mode == SOP_MODE.COMMON_MODE and len(choosed_sop) > 0:
    prompt = Template(plan_sop_prompts["common_mode_prompt"]).render(sop_length=len(choosed_sop))
else:
    prompt = plan_sop_prompts["no_sop_mode_prompt"]
choosed_sop_string += prompt
```

三份文案措辞严格度递减（yaml 原文）：

| 模式 | 指令文案（节选） |
|------|------------------|
| high_mode | 「以下是…SOP，你**必须调用工具，严格生成如 SOP 所示**的计划列表（禁止在输出中提及 SOP 编号）」 |
| common_mode | 「以下是…SOP，**参考**提供的 `{{sop_length}}` 个 SOP，使用工具来生成解决用户问题的计划列表…」 |
| no_sop_mode | 「你有丰富的世界知识和经验…你必须生成一个计划来完成，格式如下：执行顺序1. 任务标题: …」（只给格式示例，不注入具体流程） |

**细节**：COMMON 用 Jinja2 `Template(...).render(sop_length=...)` 把「参考几条」动态写进文案——数量本身就是给模型的提示（参考 2 条 vs 5 条，模型自由度不同）。三份文案都反复强调「**禁止在输出中提及 SOP 编号**」，防止模型在给用户的报告里蹦出「根据 SOP-2」这种内部实现细节。

### 6.2 把结构化 SOP 摊平成线性文本

```python
for sop_index, sop in enumerate(choosed_sop):
    json_sop = safe_literal_eval(sop.sop_json_string)     # ① 安全解析 JSON 字符串
    sop_desc = json_sop.get("sop_name", "")
    sop_name = json_sop.get("sop_desc", "")
    if sop_desc.strip() != "":
        choosed_sop_string += f"\n标准执行流程（SOP）编号{sop_index+1}，名为 {sop_name}，描述为{sop_desc}，步骤如下：\n"
    else:
        choosed_sop_string += f"\n标准执行流程（SOP）编号{sop_index+1}，名为 {sop_name}，步骤如下：\n"

    step_number = 1
    sop_steps = json_sop.get("sop_steps", [])
    for sop_index, sop_step in enumerate(sop_steps):        # ⚠️ 复用外层 sop_index 变量名
        step_title = re.sub(r'^\d+[\.、，。]', '', sop_step["title"])   # ② 去掉手写序号
        for step in sop_step["steps"]:
            step = re.sub(r'[:：]', '-', step)                          # ③ 冒号转短横线
            choosed_sop_string += f"执行顺序{step_number}. {step_title}: {step}".strip() + "\n"
            step_number += 1
```

最终 `choosed_sop_string` 长这样（HIGH 模式）：

```
以下是提供给你的标准作业程序SOP…必须严格生成如 SOP 所示的计划列表…

标准执行流程（SOP）编号1，名为 对销售数据进行综合分析，步骤如下：
执行顺序1. 进行销售趋势分析: 使用分析工具，按月/季度/年统计销售额、利润等，识别周期性变化。
执行顺序2. 进行客户细分分析: 使用分析工具，对公司、消费者、小型企业等不同客户群体进行对比分析。
...
```

> 注意「执行顺序N. **标题: 步骤**」里标题与步骤之间那个冒号是**格式串自带的分隔符**（保留），只有步骤内容里再出现的冒号才被 ③ 换成短横线；标题/内容里的斜杠 `/`、顿号 `、` 都不受影响。

**两处正则看似琐碎，实为防坑关键**：

- ② `re.sub(r'^\d+[\.、，。]', '', title)`——去掉分析师写标题时自带的手写序号「1.」「2、」，**否则会和系统重新编号「执行顺序N」打架**，模型看到「执行顺序1. 1. 标题」会懵。
- ③ `re.sub(r'[:：]', '-', step)`——把步骤内容里的冒号全换成短横线，**因为「执行顺序N. 标题: 步骤」用冒号作字段分隔符**，内容里再有冒号会让模型误判分隔边界、把一句话拆错。

① 的 `safe_literal_eval` 也很务实：先 `ast.literal_eval`，失败则用 `json_repair` 修复 LLM/存储常见的 JSON 语法破损再解析——**对脏数据有韧性**。

> ⚠️ 这里藏着源码一个**变量名交叉赋值 bug**：上面渲染循环里（源码 `plan_sop.py` L167-L168）`sop_desc = json_sop.get("sop_name", "")`、`sop_name = json_sop.get("sop_desc", "")`——两个变量的取值恰好取反，导致渲染出的「名为 X，描述为 Y」里 X 实际是 `sop_desc`、Y 实际是 `sop_name`。只因样例中 name 与 desc 内容相同才没暴露，属于潜在隐患（详见复盘）。此外内层步骤循环 `for sop_index, sop_step ...` 复用了外层的 `sop_index` 变量名，是命名瑕疵。

---

## 7. 服务出口层：/sopRecall API

Python 侧把整个 `PlanSOP` 包成一个 HTTP 端点供 Java 调用（`genie_tool/api/tool.py`）：

```python
@router.post("/sopRecall")
async def post_sop_recall(body: SopChooseRequest):
    request_id = body.request_id
    query = body.query
    sop_list = body.sop_list
    pl_sop = PlanSOP(request_id)
    sop_mode, choosed_sop_string = pl_sop.sop_choose(query=query, sop_list=sop_list)
    return {"code": 200, "data": {"sop_mode": sop_mode, "choosed_sop_string": choosed_sop_string}, ...}
```

请求协议 `SopChooseRequest`（`genie_tool/model/protocal.py`）：`request_id`、`query`、`sop_list`（默认空）。返回体就两样东西：**模式 `sop_mode` + 渲染好的 `choosed_sop_string`**。职责切得很干净——Python 只管「该用什么先验、先验长什么样」，不碰规划本身。

---

## 8. 编排层：Java 注入 + Plan & Execute

### 8.1 触发与初始化

`MultiAgentServiceImpl.buildAgentRequest()` 决定谁走 SOPPlan：

```java
request.setAgentType(req.getDeepThink() == 0 ? 5 : 3);          // 3=PLAN_SOLVE, 5=普通
request.setSopPrompt(request.getAgentType() == 3 ? genieConfig.getGenieSopPrompt() : "");
```

**只有 `deepThink != 0`（走 Plan&Solve）才初始化 `sopPrompt`**。而 `genie_sop_prompt` 配置项（application.yml）默认值就是一个占位符：

```yaml
genie_sop_prompt: '
  {{sop}}
  '
```

### 8.2 召回结果注入 context

`PlanSolveHandlerImpl.handle()` 第一步就是 `handleSopRecall`：

```java
private void handleSopRecall(AgentContext agentContext, AgentRequest request) {
    try {
        SopRecallResponse sopResponse = sopRecallService.sopRecall(request.getRequestId(), request.getQuery());
        if (sopRecallService.isValidSopResult(sopResponse)) {
            String sopContent = sopResponse.getData().getChoosed_sop_string();
            String sopMode = sopResponse.getData().getSop_mode();
            // 用召回文本替换占位符
            String sopPrompt = agentContext.getSopPrompt().replace("{{sop}}", sopContent);
            agentContext.setSopPrompt(sopPrompt);
        }
    } catch (Exception e) {
        log.error("{} SOP召回处理异常", request.getRequestId(), e);
        // 召回失败不影响主流程，继续执行
    }
}
```

`SopRecallService` 就是发一个 HTTP POST 到 Python 的 `/v1/tool/sopRecall`（超时 3000ms），`isValidSopResult` 校验 `choosed_sop_string` 非空。

**工程底线**：整段裹在 try/catch，**召回失败静默退化**——`{{sop}}` 没被替换（或替换为空），主链路仍能当无 SOP 自由规划跑，绝不因向量库连不上让整个任务崩。

### 8.3 双期注入：规划期 + 执行期

`PlanningAgent` 构造时把 `{{sopPrompt}}` 替换进 system / nextStep Prompt。而 `PlanningPrompt.SYSTEM_PROMPT` 开头就是它：

```java
public static final String SYSTEM_PROMPT =
    "\n{{sopPrompt}}\n\n===\n# 环境变量\n## 当前日期\n{{date}}\n\n# 当前可用的文件名及描述\n{{files}}\n\n# 约束\n- 调用planning生成任务列表...\n";
```

`ExecutorAgent` 构造时**同样注入** `{{sopPrompt}}` 和额外的 `{{executorSopPrompt}}`（可按场景配不同执行侧文案）。

```mermaid
graph TB
    CTX[AgentContext.sopPrompt<br/>= 渲染好的 SOP 先验] --> PA[PlanningAgent<br/>system/nextStep 注入]
    CTX --> EA[ExecutorAgent<br/>+ executorSopPrompt 注入]
    PA -->|生成计划| LOOP[主循环]
    LOOP -->|拆子任务| EA
```

**为什么规划期和执行期都要注入？** 只在规划期注入，子任务交给 Executor 单独跑 ReAct 时它看不到 SOP，容易「跑着跑着偏离原计划」。双期注入是一道保险，让执行器每步都带着方法约束。

### 8.4 Plan & Execute 主循环

`handle()` 的主体（精简）：

```java
PlanningAgent planning = new PlanningAgent(agentContext);
ExecutorAgent executor = new ExecutorAgent(agentContext);
SummaryAgent summary = new SummaryAgent(agentContext);

String planningResult = planning.run(agentContext.getQuery());
while (stepIdx <= maxStepNum) {
    List<String> planningResults = Arrays.stream(planningResult.split("<sep>"))...;  // 拆子任务
    if (planningResults.size() == 1) {
        executorResult = executor.run(planningResults.get(0));
    } else {
        // 多子任务：克隆 slaveExecutor，线程池并行跑，再合并 memory
        for (String task : planningResults) {
            ExecutorAgent slaveExecutor = new ExecutorAgent(agentContext);
            ...
            ThreadUtil.execute(() -> { tmpTaskResult.put(task, slaveExecutor.run(task)); ... });
        }
        ThreadUtil.await(taskCount);
    }
    planningResult = planning.run(executorResult);   // 结果回填 → 动态更新计划
    if ("finish".equals(planningResult)) { summary...; break; }
}
```

关键点：

- 计划由 `PlanningTool` 管理，命令集 `create / update / mark_step / finish`，`Plan.create(title, steps)` 存步骤与 `step_status`。
- 子任务用 `<sep>` 分隔，**多个无依赖子任务会克隆出多个 slave Executor 并行执行**，再把各自的 memory 增量合并回主 executor。
- 每轮执行结果回填给 Planning，Planning 可 **update 动态改写后续计划**（也支持 `isColseUpdate` 关闭动态更新、固定按 SOP 顺序走）。

```mermaid
sequenceDiagram
    participant U as 用户
    participant H as PlanSolveHandler
    participant P as PlanningAgent
    participant X as Executor 并行
    participant S as SummaryAgent
    U->>H: deepThink query
    H->>H: handleSopRecall 注入 sopPrompt
    H->>P: run query 生成计划
    P-->>H: 子任务A 与 子任务B 以 sep 分隔
    H->>X: 并行执行 A 与 B（带 SOP 先验）
    X-->>P: 执行结果回填
    P->>P: update / mark_step / finish
    P-->>H: finish
    H->>S: summaryTaskResult
    S-->>U: 最终报告
```

---

## 9. 设计精髓提炼

把整条链路读下来，joyagent 的 SOP 有 6 个可直接迁移的设计决策：

1. **三层数据结构**（name / desc / steps[title+steps]）——意图、触发条件、可执行动作分离，天然适配「先匹配意图、再展开步骤」。
2. **一条 SOP 拆双向量点入库**（name 向量 + content 向量，`vector_type` 区分）——短 query 靠名称、长 query 靠内容，双信号互补。
3. **三档置信度软熔断**（0.9 强约束 / 0.2 放弃 / 中间参考）——先验与灵活性的平衡阀，宁缺毋滥。
4. **SOP 只是文本先验，不是硬编排**——最终计划仍由 LLM 生成，SOP 提供的是「参考系」而非「死流程」，`{{工具}}` 占位符留待运行时落地。
5. **召回失败多级兜底**（Java try/catch + `{{sop}}` 占位符 + Qdrant 缺失时 `sop_recall` 的内置默认 SOP）——健壮性拉满，绝不因先验缺失拖垮主流程。
6. **规划期 + 执行期双注入** + 「禁止提及 SOP 编号」——防跑偏同时防内部机制泄露。

---

## 10. 为我们 DataAgent 提供的方案参考

joyagent 的 SOP 停在「诊断分析流程 + 纯文本步骤」。结合我们已有的 **OKF 语义层**与**查数 JSON Schema**，可在此基础上做三点升级（详细设计另文展开）：

| 参考点 | joyagent 现状 | 我们的升级 |
|--------|--------------|-----------|
| **步骤绑定语义** | 纯文字「用分析工具做趋势分析」 | 每步带 `query_ref`，直接引用 OKF 的 `measure/dim` member，可翻译进查数 JSON Schema |
| **召回信号** | name + content 双向量 | 再加一路 **`trigger.semantic_entities` 实体命中**，复用查数链路的选表/解析产出 |
| **意图路由** | 无前置分类 | 召回前加 L0 意图分类：**简单取数走单步、诊断分析才触发 SOP**，避免简单问题复杂化 |

而 joyagent 已验证的**三档模式、双向量召回、降级容错、正则清洗、双期注入**这几点，可作为我们 SOP 机制的地基直接复用——尤其是**三档阈值**，是我们最该抄、也最需要按自己语义层重新校准的一处（它的 0.2/0.9 是针对 COSINE 归一化向量分调的，换成分布不同的规则通道必须重调）。

---

## 11. 复盘：源码阅读中的坑与边界

集中记录读 joyagent 源码时发现的细节陷阱与机制边界，供二次开发参考。

- **`_get_filter_mode` 只看 `recall_sops[0].score`（最高分）分档，不看整体分布。** 极端情况下第一条恰好高相关（>0.9）就进 HIGH，但此时 `choosed_sop` 已收窄到 top2，风险可控；反之若最高分在 0.2~0.9，会把 top5 全丢给模型「参考」，模型可能缝合出四不像计划。**上线要监控 COMMON 模式下的计划质量方差。**
- **阈值 0.9 在纯向量 COSINE 下很难稳定达到。** 名称向量高度相似才可能触发 HIGH，实际大多落在 COMMON。这意味着 HIGH 是「精确命中」的稀有快路径，不是常态——调参时别指望大面积走 HIGH。
- **未启用 Qdrant 时会强套一条内置「销售 SOP」，而非退回自由规划。** 这是最容易误判的一点：`sop_recall` 在 `SOP_QDRANT_ENABLE` 未设置时，返回的是**硬编码内置 SOP（score 写死 0.6368）**，落在 0.2~0.9 之间 → 进 **COMMON_MODE**，把「对销售数据进行综合分析」这套流程当成先验注入。**换言之：一个做 HR 人才流动分析的用户，若没配 Qdrant，会莫名其妙被套上销售分析的 SOP 模板。** 二次开发若要「无匹配即自由规划」，必须显式改掉这条内置兜底，否则 NO_SOP 几乎不会因召回为空而触发。
- **`sop_string` 拼接顺序敏感。** 入库用「名称+描述+各步 title+steps」拼平做 content 向量，若分析师把长篇背景写在 desc 里，会稀释步骤语义、拉低内容召回精度。**desc 应尽量精炼，细节交给 steps。**
- **`safe_literal_eval` 依赖 `json_repair`。** `sop_json_string` 若是 LLM 生成的，可能带非法 JSON；解析失败会走 json_repair 兜底，但仍可能吞掉结构错误。**入库前最好强校验 schema，而非全靠运行时修复。**
- **`ExecutorAgent` 并行是按 `<sep>` 拆后克隆 slave，共享同一 `AgentContext`。** 多子任务并行时 `taskProductFiles`、产物文件写入需注意隔离（源码里每轮先 `clear()`），**自定义工具若写文件要防并发覆盖**。
- **双期注入会重复消耗 token。** 规划器和每个执行器都带 `{{sopPrompt}}`，多子任务并行时 SOP 文本被复制多份进 context。长 SOP 要控制注入条目数（HIGH 只取 2 条正是这个考量）。
- **SOP 不改变「模型是否真的会调对工具」。** 它只是规划先验；若底层工具能力或语义层缺失（如指标口径不全），SOP 写得再好也执行不出来。**SOP 的上限由语义层和执行层决定，它只负责把「方法」补齐。**
- **`SOP_QDRANT_ENABLE` 在两处判定方式不一致（代码异味）。** `sop_choose` 用的是 `os.getenv('SOP_QDRANT_ENABLE',"").lower()=="true"`（布尔），而 `sop_recall` 用的是 `os.getenv('SOP_QDRANT_ENABLE',None)` 后直接 `if` 判真。Python 里非空字符串恒为真，故当环境变量被显式设为字符串 `"false"` 时，`sop_choose` 认为「未启用」、`sop_recall` 却仍会去连 Qdrant——两边语义打架。部署时要么设为空/不设置，要么设为 `true`，别用 `false` 这种非空假值。
- **变量名交叉 + 循环变量复用（潜在 bug）。** `sop_choose` 渲染时把 `sop_name`/`sop_desc` 的取值写反（见 6.2 注），只因二者常相等而隐身；内层 `for sop_index, sop_step` 又复用了外层 `sop_index`。这些不影响主线，但迁移实现时应修正。

---

**参考来源**

- joyagent-jdgenie 源码：`genie-tool/genie_tool/tool/plan_sop.py`、`genie-tool/genie_tool/util/qdrant_utils.py`、`genie-tool/genie_tool/prompt/plan_sop.yaml`、`genie-tool/genie_tool/api/tool.py`、`genie-tool/genie_tool/model/protocal.py`
- genie-backend 源码：`PlanSolveHandlerImpl.java`、`SopRecallService.java`、`PlanningAgent.java`、`ExecutorAgent.java`、`PlanningPrompt.java`、`PlanningTool.java`、`MultiAgentServiceImpl.java`、`application.yml`
- [JoyAgent-JDGenie GitHub](https://github.com/jd-opensource/joyagent-jdgenie) / README_DataAgent.md
