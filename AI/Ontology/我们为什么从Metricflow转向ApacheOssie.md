# 我们为什么从Metricflow转向ApacheOssie

> 作者：数据杂货铺　|　发布日期：2026-11-06　|　原文链接：https://mp.weixin.qq.com/s/2ctiOqaF5Apo7rpbe2aT9A

---

“

传统语义层为 BI 的单次查询而生，Agent 需要的却是一套支持连续分析、可组合、可验证的语义计算

——  QCon 上海 2026

前两周在 QCon 做了一场关于《如何构建 AI Native 的数据语义层》的分享。这里做一个简单的总结。

从一年多前开始做 Datus Agent，我们就把语义层作为核心上下文之一，最初使用 MetricFlow，后来自己维护了一个增强版本，直到今年初开始基于 Apache Ossie 构建 Dosi。这个过程中，随着模型能力提升和客户场景的深入，我们对语义层的理解也发生了很大的变化。

这次分享主要讨论四个问题：传统语义层在 Agent 场景下遇到了什么挑战？为什么我们选择 Apache Ossie 并重新实现了一个 Semantic Runtime？如何让语义层进入 Agent 的 Reasoning Loop？以及如何在语义层之上构建 Ontology，让 Agent 能够进一步理解业务？

📌 本文看点

01

传统语义层的问题

02

重写Semantic Runtime

03

Reasoning loop和本体

01

CHALLENGES

### 从查出指标到解释变化，语义层需要重新设计

Semantic Layer 已经不是一个新概念，从早期的 Kylin、Cube 通过预计算加速 BI，到 MetricFlow、Airbnb Minerva 这样的统一指标平台，再到现在几乎所有的数据平台都在尝试把 Semantic Layer 作为 AI 的核心上下文，语义层已经经历了几代产品形态的变化。

在 Datus 的早期实践中，我们发现 NL2Metrics 相对于直接 NL2SQL，在准确率和指标口径一致性上有显著优势。但是随着 Agent 从简单的问数逐渐走向更复杂的数据分析，传统语义层的能力开始不够用了。

举个例子，用户问「为什么这个季度的收入下降了 18%？」Agent 需要先查询指标趋势，然后按照区域、渠道、商品等维度拆解，进一步查询异常订单明细，完成归因，最后验证分析结论。一个简单的问题往往需要 6～11 次工具调用，而每一步都可能产生新的 SQL。

![](https://mmbiz.qpic.cn/mmbiz_jpg/z5utgRyuJ3v4jfaHAx74gb1ol6QhLcoGsmFBUDMgiauw68bZufG3RfHTR3bqBnFIxLA5b197qiaHpiajhUspdedickBJaXtNCCwDcunVZGtMNwg/640?wx_fmt=jpeg&from=appmsg)

这里有几个很容易被忽略的问题：

首先是**指标和明细查询之间的口径漂移**。比如 revenue 定义中排除了 cancelled 订单，但是 Agent 在下钻明细时重新写了一条 SQL，忘记了这个过滤条件。两个查询单独看起来都没有问题，最终却无法对账。

![](https://mmbiz.qpic.cn/sz_mmbiz_jpg/z5utgRyuJ3sFO8KdfBXU3F4yCzHQrmPf1sUXM0X2NOWRnw5qHb0Cq8micRhDSuTzjialz9y59bGWpBXC6S7NIvQicGY2cSpuia6rc9qRxaYicy8Y/640?wx_fmt=jpeg&from=appmsg)

— 断点一：指标查对了，下钻就错了

其次是 SQL 能执行，但结果不正确。尤其是复杂 JOIN 带来的 fan-out、不同事实表的粒度错配，以及 AVG、COUNT DISTINCT 这类不可简单相加的指标。对于这些问题，大模型即使能够理解，也很难保证每次生成的 SQL 都正确。SQL 的执行成功并不意味着业务计算正确。

还有一个普遍的问题是指标膨胀。我们在客户那里见过成千上万甚至几万个指标，其中很多只是 GMV 加上不同的国家、平台、用户类型过滤，或者 retention\_7d、retention\_14d、retention\_30d 这样的不同窗口。指标越多，Agent 就越依赖 RAG 在一堆相似名字里寻找正确的定义，最终甚至可能比直接写 SQL 更困难。

最后是错误处理。早期 MetricFlow 返回的 Python Traceback 对开发者可能还有用，但是对 Agent 并不友好。一个拼写错误可能返回几十行堆栈，模型只能猜测错误原因，然后反复重试，浪费大量 Token。

我觉得这些问题的核心是：

「传统语义层主要围绕 BI 的单次指标查询设计，而 Agent 需要的是一套能够支持连续分析、可组合、可验证的语义计算能力。」

02

RUNTIME

### 构建一个 Apache Ossie Semantic Runtime

我们最终选择了 **Apache Ossie**，其中最重要的原因还是开放标准。

过去几年几乎每家数据库、BI 工具和指标平台都有自己的指标 DSL，定义之间无法交换。Apache Ossie 试图建立一个开放的指标定义规范，让用户能够用一份 YAML 描述业务语义，并在 Snowflake、dbt、Tableau 等不同系统之间交换。

这件事让我想到了 Iceberg。Iceberg 让不同的计算引擎能够访问同一份数据，而 Apache Ossie 希望让不同的数据库和 Agent 能够理解同一份指标定义。规范本身不负责执行，因此我们基于 Ossie 构建了一个轻量的 SQL 编译器 **Dosi**。

Dosi 的架构其实跟数据库的 Planner 非常相似，从 YAML 解析成 Semantic IR，生成 Logical Plan，再转换为 SQL AST，最终编译成不同数据库方言的 SQL。目前支持 16+ 种 SQL 方言，Agent 只需要指定指标、维度、过滤条件，就能得到稳定的查询结果。

![](https://mmbiz.qpic.cn/sz_mmbiz_jpg/z5utgRyuJ3tq876icbUolVMOvCdTkMgrbva0vnHcADdOqic5FG0b2Bxiaic6GUfdHMhGZAxztBm4bToLicvicicp3Y3fNf2TZnogKKKxaFCKibb11DA/640?wx_fmt=jpeg&from=appmsg)

— 从语义模型到 SQL：一条稳定的 SQL 生成旅程

这里面有几个我认为比较重要的工程设计。

第一个：JOIN 和粒度的正确性

Semantic Model 中定义了 dataset 的主键、关联关系和基数，Planner 可以根据这些信息决定如何安全地生成 SQL。如果两个对象之间存在多条关联路径，比如 Flight 到 Airport 可以通过出发机场、到达机场或者 Route 关联，系统会明确返回所有候选路径，而不是猜测其中一条。

![](https://mmbiz.qpic.cn/mmbiz_jpg/z5utgRyuJ3sDDicwiaGDjDubtn56rADeT0gibIl0acia0vYRO3FcWGtgKbJWIKziaY83DZoSOoRXy8RtQoR9Pv7Tib90nB0yqW7cickLiagv5RUsEck/640?wx_fmt=jpeg&from=appmsg)

— 关联路径选择：歧义是错误，不是猜测

对于多个事实表的指标组合，Planner 会先在各自的粒度上完成聚合，再对齐粒度进行 JOIN，从而避免 fan-out。无法保证正确性的查询就直接拒绝，返回结构化错误。

第二个：指标代数（Metric Algebra）

不同的指标有不同的数学性质，SUM、COUNT 是可加的，AVG 可以通过 SUM/COUNT 重构，COUNT DISTINCT 则通常需要回到原始数据重新计算。这些能力可以从指标表达式中推导出来，让 Agent 在上卷、下钻、归因之前就知道哪些操作是合法的。

有了这套能力，我们就可以进一步压缩指标体系。比如 retention(7)、retention(14)、retention(30)，其实可以通过一个参数化 retention 指标来表达；同环比、滚动窗口、累计指标也可以通过窗口和组合算子生成。

「我们不需要几千个离散指标，而需要少量稳定、可组合、能够表达复杂业务逻辑的指标。」

这样不仅能降低维护成本，也能让 Agent 更容易找到正确的指标，并通过血缘完成多层次的分析。

第三个：性能

过去 BI 的一次查询可能只调用一次语义层，编译延迟并不明显，但 Agent 在 Reasoning Loop 中可能需要连续调用十几次，而现在 OLAP 数据库本身已经能实现亚秒级查询，语义层反而可能成为瓶颈。

我们用 Rust 重写了 Dosi，在同一套 DuckDB 数据集上进行了对比测试。Dosi 的冷启动约 60ms，而 MetricFlow 约 3 秒；在一个包含五个滚动窗口的查询中，Dosi 生成的 SQL 执行耗时 12ms，MetricFlow 为 220ms，Cube 为 1920ms。这里除了引擎的启动和编译性能，生成 SQL 的结构也带来了明显差异。

12ms

Dosi · 五窗口查询

220ms

MetricFlow

1920ms

Cube

这些性能上的取舍，也是我们坚持让 Dosi 保持轻量的原因。它只负责语义编译和规划，数据计算仍然交给底层数据库，不引入额外的存储和缓存。

03

REASONING LOOP

### 让 Semantic Layer 进入 Agent 的 Reasoning Loop

有了一个好的编译器，接下来就是如何让 Agent 使用它。

我们为 Dosi 提供了 CLI、MCP、Python 和 API 接口，核心工具主要包括指标发现（list/describe）、SQL 编译、指标查询（query）、明细查询（select）、归因（attribute）和校验。

在工具设计上，我们没有在 Dosi 中集成复杂的 RAG，因为一个组织良好的指标体系，本身就可以通过 list、describe 和渐进式披露让 Agent 理解业务。复杂的搜索、权限和上下文管理可以交给上层 Agent。

同时我们也没有要求 Agent 完全放弃 SQL。对于已经定义好的指标，优先通过语义层生成稳定的 SQL；对于尚未建模的业务，依然可以使用 NL2SQL 进行探索，然后把有价值的 SQL 逐渐固化为语义模型。两种方式可以长期共存，用户可以在灵活性和确定性之间做权衡。

另一个重要的设计是让指标查询和明细查询共享同一套语义模型。传统 Semantic Layer 更多关注聚合查询，而 Agent 在完成指标分析之后，经常需要继续查看原始明细。通过 Dosi select，Agent 能够沿用相同的关联路径、字段定义和粒度，并显式选择是否继承指标过滤条件，避免下钻时丢失口径。

在归因方面，我们也提供了确定性的 attribute 工具。对于可加指标可以按照维度直接拆分，对于比率指标可以拆解结构变化和表现变化，对于复杂的乘积和嵌套指标则可以使用 Shapley 等算法。引擎负责计算与对账，Agent 负责根据业务上下文解释结果。

这里我觉得还有一个重要的方向，就是 Ontology。

「本体可以理解为一种更确定性的 RAG，也是构建在语义层之上的业务导航。」

现在的 RAG 更多通过 Embedding 相似度寻找上下文，但是两个对象在文字描述上相似，并不代表它们在业务上存在关联。Ontology 则可以通过 Concept、Property、Relationship 和 Rule，把这些关系明确地描述出来。

比如一个 Flight 对象可以通过 departs\_from 和 arrives\_at 两个不同的关系连接到 Airport，这些关系有明确的方向、角色和基数。Ontology 还可以定义值域、业务规则，以及对象和指标之间的映射关系，让 Agent 在探索之前就知道应该沿哪一条路径查询。

我们目前在 Apache Ossie 的 Ontology Working Group 中也参与了一些设计和实现。这里一个比较有价值的方向是跨 Semantic Model 的 Concept Mapping。通常一个 Semantic Model 对应一个业务域，由一个团队维护，但是很多真正有价值的业务问题往往存在于不同业务域之间，比如供应链、销售和运营的关联。人的业务理解边界是有限的，通过 Ontology 建立跨域关系以后，Agent 就能够在更大的业务范围里探索和发现问题。

在我们的实现中，Ontology 最终仍然会映射到已有的 Semantic Model，由 Dosi 的 Planner 生成 SQL。这样可以最大程度复用已经构建好的指标体系，而不需要重新建立一个庞大且独立的本体系统。

![](https://mmbiz.qpic.cn/sz_mmbiz_jpg/z5utgRyuJ3vm2thjHUsyCsQshCDfwpjpiamZEbuWw9zicU9N7vM3LvT9T0LiaTGujrf6XIMhthztpUauF678QIG4CvGAlad4CxIiaPvb6ZLsPNg/640?wx_fmt=jpeg&from=appmsg)

— Ontology：构建在语义层之上，提升确定性

04

CASE STUDY

### 从指标到业务分析：一个端到端的案例

分享的最后，我们用一个电商数据集演示了「为什么 Q2 收入下降」的完整分析过程。

Agent 首先查询 revenue，发现收入从 Q1 的 972 万美元下降到 Q2 的 797 万美元，降幅 18%。接着按照 Region 和 Category 拆分，通过归因工具发现 West 区域贡献了 71.5% 的下降。进一步查询明细后，发现这个区域的订单取消率从 8.2% 上升到了 27.9%，最后通过 SQL 和归因结果对账，验证了整个分析链路。

![](https://mmbiz.qpic.cn/mmbiz_jpg/z5utgRyuJ3t4wib2tBDhj95UCPfsqt2tiajD1sgL1HvibeLiagIWibrypMBNWGVjMTFfBq2KJVy0FCSk4QYUR3Bm885dZIbegDCwXoo8LpBSw6WY/640?wx_fmt=jpeg&from=appmsg)

我们还对比了直接 NL2SQL、只有指标查询接口、完整 Semantic Runtime 三种方式。比较有意思的是，现在 Claude 本身的 SQL 生成能力已经非常强，即使直接 NL2SQL，也能完成大部分查询。但是前两种方式依然会出现一些难以察觉的错误，比如漏掉 cancelled 过滤，或者时间窗口少了一天。这些 SQL 都可以成功执行，结果也非常合理，很可能直接进入最终报告。

完整 Semantic Runtime 的最大价值就在于把这些错误尽可能前移到编译和规划阶段，让 Agent 能够明确地发现并修正问题，而不是依赖模型碰运气。

另外一个案例是我们在 Datus Studio 中构建的 Ethereum 指标体系。仅使用 4 张物理表、15 个原子指标，通过组合与窗口计算构建出 50 个派生指标，并形成完整的指标血缘。Agent 可以沿着指标的计算关系逐层归因，最终追溯到原始数据。

我们甚至在客户实践中发现，原来几十张 ADS 表里有相当一部分只是为了方便人理解而提前加工出来的宽表。如果指标体系能够清晰表达这些关联和聚合逻辑，很多表可能都不需要被长期物化。未来由语义层反向驱动数仓的按需物化和优化，也是我们希望继续探索的方向。

好的指标体系本身，就是对数据和业务逻辑的一种压缩

我越来越这样觉得。相比把成千上万条 SQL 全部交给模型理解，通过少量原子指标、组合规则和业务关系构建出来的语义体系，更容易被 Agent 消费，也更容易维护和验证。

∞

SUMMARY

### 总结

这次分享最后我用三句话总结了我们的思考：

01语义层已经成为 Data Agent 的共识，而语义层的质量决定了 Data Agent 的下限。

模型能力会持续提升，但是业务口径、计算正确性和数据之间的关系，仍然需要稳定的语义基础。

02Semantic Runtime 负责将业务语义编译为正确的 SQL，Agent 负责检索、调用和发现。

通过 Apache Ossie 的开放规范和 Dosi 的确定性执行能力，我们希望让任何 Agent 都可以在不同的数据系统上复用相同的业务定义。

03Ontology 是语义层之上的业务导航。

它能够把业务对象、关系和规则规范化，让 Agent 在更加可信、可控的基础上进行跨域分析，进一步从问数走向发现问题、探索业务规则和优化 Workflow。

最后，欢迎感兴趣的同学可以直接在 Claude Code、Codex 中体验Dosi 

Datus Agenthttps://github.com/Datus-ai/Datus-agent

Dosihttps://dosi.datus.ai/

Apache Ossiehttps://ossie.apache.org/

END

|  |  |
| --- | --- |
| Image | Image |