---
title: "Apache Ossie 语义层在蚂蚁的落地实践"
author: "王小军（蚂蚁集团 · 蚂蚁数据语义层平台负责人）"
url: "https://mp.weixin.qq.com/s/rwJ-3WGIxU1dis7G7xG7pw"
date: "2026-12-28"
source: "微信公众号 · DataFunSummit"
---

# Apache Ossie 语义层在蚂蚁的落地实践

**导读**　语义层并非 AI 时代才出现。从业务世界到业务模型、本体与知识图谱、语义模型，再到物理模型，数据建设始终需要把业务事实映射为可计算的资产。其中，L2 语义模型包含明细模型和指标模型：前者定义逻辑表、字段、粒度与关联，后者规定度量、聚合、时间口径和业务限定。更广义的业务本体也能提供语义知识，但建设语义模型并不要求先拥有完整知识图谱。

**主要内容包括以下几个部分：**

1. SQL 能执行，业务答案为什么还会错
2. 从协议到工程闭环，语义资产如何保持可信
3. 从模型规模到 SQL 准确率，落地结果如何验证
4. 从追求数量转向质量运营，下一步补齐业务本体

![语义层建设全景](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDrW99bibI9klL2aEZIJ7BulbuL0bUyE2cI17Z9hnEat1xsic5N7mqlJq1ypz1O3fzicaJuCPvzx4TUOw8CRQkibH8tuVzNuK0b5lkw/640?wx_fmt=png&from=appmsg)

蚂蚁把数据资产和业务知识汇入资产知识图谱，再由业务域沉淀语义模型。建设既可以从需求出发，依次完成定义、实现和校验，也可以从已有表、SQL 和报表逆向还原口径；后者是当前的重要来源。平台与业务团队共同承担建设，数据研发和数据架构人员需要把业务概念映射到物理表，并把以往依赖个人经验的隐性规则写清楚。企业统一资产库则为跨团队共享、版本管理与治理提供位置。

![资产到语义模型的沉淀路径](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDrDiaHEvj8ONDqeKP35mQROzpn4yNqLOLHVXJP4gXdDFl4eYMaib4sRDbRpjvuFTOMf3UWb82pz3kfumMpOrbBE1StmykrCFOoSk/640?wx_fmt=png&from=appmsg)

## 1. SQL 能执行，业务答案为什么还会错

同一句"5月5日角标渠道的公域算法渗透率是多少"，大模型即使拿到完整表结构，也可能写出可执行却算错口径的 SQL：它不知道"角标"属于哪一级渠道，也不知道默认按 PV 还是 UV、行业是否需要汇总。蚂蚁语义层平台负责人王小军介绍了基于 Apache Ossie 构建语义层的实践：把业务定义、计算规则和物理实现沉淀为可验证的语义契约，再通过构建、治理与按需交付，让数据应用和 Agent 使用同一套业务口径。

![业务口径歧义示例](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDq0tv4Hzjdewyxt082ltibOfxicicvfmxvXY9oYia3CaK8TfVeU59JWT1SrrCkUsqCIxdjK7ofwZE3rVMCB3FE9UGsS4DgB0hZraX8/640?wx_fmt=png&from=appmsg)

"角标渠道的公域算法渗透率"是一个典型的业务歧义。仅凭 Schema，模型可能把"角标"误当一级渠道，选用 UV 字段，并漏掉行业汇总范围。该示例的约定是：角标属于"首页宫格"下的二级渠道；未明确问用户数时默认采用 PV；未指定行业时读取 ALL 汇总行，且不得与行业明细混算。计算结果按百分数保留两位小数，分母为零时返回 NULL。纠正这些条件后，SQL 才符合本例业务定义。

这些知识需要比自然语言文档更稳定的载体。Apache Ossie 以 Dataset、Field、Dimension、Metric、Relationship 和 AIContext 等对象表达数据集、维度、指标、关联路径及模型所需的额外说明；蚂蚁通过 Ant-OSI 扩展 Filter 等企业场景能力。业务概念与物理字段、Join 基数、指标依赖、默认口径和已验证查询由此可以共同进入可交换、可校验的语义包。

![Ossie 语义对象模型](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDrHCWkz1eHv7l8lJcN3NkadPRpbLtQOaibvicL5Ir2zOSk46eRw6o3tcZaONFxyo6TrVgBt9vD27q47RqU5ccClhNfKNROA1OvTI/640?wx_fmt=png&from=appmsg)

以算法渗透率为例，物理层既有曝光明细，也有按渠道、行业和日期汇总的数据集，以及预计算结果表。语义定义将曝光次数作为原子指标，用算法曝光限定形成派生指标，再计算"算法曝光次数÷总曝光次数"的复合指标；在粒度一致的前提下，系统可选取等价物理实现。用户提问经解析后映射到指标、维度和限制条件，降低把字段名误当业务定义的风险。不过，协议格式正确只是起点，模型仍可能存在聚合、口径和边界错误。

![指标定义与物理实现映射](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDoU6wt9PhyZEG0C94TroH4bxPjskJdQlukgxVuKZSLib6SkTpicvInTuYG38HO8dyib8vqLAplteNIUGhJ3j4jC5RtTzrSZLTugWA/640?wx_fmt=png&from=appmsg)

![协议正确仍可能出错的场景](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDq8ug3UiaPiaYbZYn82yHSyGKHD7GibupNWJNWcsy1oPKvSXcrsI5Ud1Lv3qoxcWFyvAnvYCh5AzepPmFSNPlq5QRo3rGNyevYLjw/640?wx_fmt=png&from=appmsg)

## 2. 从协议到工程闭环，语义资产如何保持可信

蚂蚁将平台概括为"1＋3＋N"：1 是协议、六维质量标准和语义模型库构成的核心；3 是供给、治理、消费三项工程能力；N 是 BI、自助分析、数据研发、数据治理和 Data Agent 等消费场景。协议约束模型能表达什么，质量标准判断能否被信任，工程链路负责让契约被正确生产、发布与使用。

![1＋3＋N 平台架构](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDo5icLI1RHBS1xhulR9P7u3WT4FAicMzjofuzUYP6dmYUL611cjXqmKCFibsNQJdBeiaGJwqqASMzpoDehbIlWdKlfUM7Wic9ZuqcwY/640?wx_fmt=png&from=appmsg)

企业场景暴露了标准表达能力的缺口。Ant-OSI 使用 imports 引用公共语义定义，减少同一维度、限定的重复维护；Granularity Model 显式声明混合粒度，避免把渠道汇总行与行业明细行再次相加；Equivalent Definitions 允许同一指标挂接不同物理实现，由粒度、范围等约束决定选用路径。此外，面向 Ossie 社区提出的 Shared Filters、Shared Dimensions、Metric References，分别处理公共过滤条件、跨数据集维度一致性和层级化指标复用，属于提案，不能等同于全部已进入公共标准。

![Ant-OSI 扩展能力](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDqPVbFOcKGZowbPaof0zEQlE2ibRZ50s0UWERD3t2FNDibJc7IM8keOZu1zuBVddDDiciaxcg1ZOmB6CjgQQsCnZbVdD0V9WGp2ylc/640?wx_fmt=png&from=appmsg)

![社区提案能力](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDrSQ1xfl9s4o9snNZSyicYvGSLZkfxlD9SQRiblg3KA0BRdOCUrwE1jtyZRNzLN28t9eqpCOG8rTGbQA3yn7r1mApVT5A1y4htQI/640?wx_fmt=png&from=appmsg)

![表达能力缺口对照](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDrUEUhfpz3eQEOWtEacC6WprCyRJdbm6qW5aNqHcZxHP1lxKeApiaMHqAWWTq2QIMkibsxTIiaicPJfoTpEGrCxnDawXZF86gTQJDo/640?wx_fmt=png&from=appmsg)

质量标准分六维递进：Q1 检查结构和引用，Q2 检查聚合、粒度及 Join 基数，Q3 对齐业务权威口径，Q4 补齐默认值与异常边界，Q5 判断相似指标能否明确区分，Q6 保证版本、证据和责任可追溯。发布前再通过质量门禁与真实问题集验收。仅能编译的模型，仍可能因 PV/UV 选错、比率直接平均或关联扇出而给出失真结果。

![六维质量标准](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDrQ6vmuXH2Ff6RiaHJCicq2KDUd23DB1nvantdOyT2p7TjXAeXmsSG1Zpz32ZXu7lYyTsJEDQYOCCS9UNLHC2BnnIzl6HunGohMU/640?wx_fmt=png&from=appmsg)

存量资产的逆向建模沿证据逐层推进：先采集表结构、SQL/ETL、血缘、枚举与数据分布；再挖掘单表的业务对象、粒度、维度和指标；随后对齐跨表关系与口径；最后生成语义模型及溯源、质量记录。AI 可以提出候选定义，但来源不足或口径有冲突时，必须交由业务负责人确认。这样既能复用已有资产，也能沿加工链路追问某个指标定义的依据。

![逆向建模流程](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDo1xmiaIS9a57uqJaPQDHunYg9uU07QIqHtxAvckNzyrNgcMibmSvyO3lzMGYk3yazgsWESXYpB4qyuWFERlyjjjEtQrqcSTh9xU/640?wx_fmt=png&from=appmsg)

![证据链逐层推进](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDoZZNeK87mGoL9UABFMDPl9HkAgXgBUsEf8hJ8P7ibXib62vQJAoO2RibrtuPjPQVaVnKc9OrRFKkye6yGWWXea7MYicJAa445jaus/640?wx_fmt=png&from=appmsg)

为约束多步骤的建模过程，蚂蚁参考 OpenSpec 引入 SDD 规约驱动机制：Explore 建立证据基线，Propose 比较候选方案，Approve 固化人工决策，Apply 生成契约，Verify 完成校验，Archive 保存证据和决策；Push 发布需要独立授权。新增需求则走正向路径，在需求分析、建模设计、开发实现、质量校验、发布变更和消费验证中持续维护语义定义，要求 Spec、Ant-OSI 模型与最终 SQL 的口径一致。

![SDD 规约驱动机制](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDqRy1oA9Y4RshjbQh7j1cracTLjs5RBep8CE2yjyEdHibq1KLygwic5FFJibWZt90y4U6fakTg5Vmbk7DGy7II3vsLZwlBUbJO9Nk/640?wx_fmt=png&from=appmsg)

![正向研发全流程](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDpx3q99iczcuF4q097CU5oZbcdq5rjhv0XMUDUvxJ8Kq9IV4ASslHWW6D7lQfiaJBBpZwnGF2aCj9dYxeD1Vr5RHPYSxGF9mn0sw/640?wx_fmt=png&from=appmsg)

模型发布后还要持续保鲜。底层表或字段变化、业务口径调整、消费反馈都可以触发巡检；平台据证据链分析影响、形成修复建议，自动修复或交由 Owner 决策，并经过回归测试与审批后更新已发布版本。历史版本、变更原因及替代关系需要保留，不能把旧模型静默留在生产消费链路中。

![模型保鲜与巡检](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDqdduyPOaBTxN5xJVMia1icBK8jxPmwOHruA52AIMjEydWQ5WUWRPHWgIPUhPJNF6ek6uLoZnjHsqxUW9F0ptGp2WauvfoxHQogQ/640?wx_fmt=png&from=appmsg)

消费端采用"最小充分语义"：先识别问题意图，以全文索引和向量检索并行召回候选要素，再按语义模型整体相关性校正、重排，补齐指标依赖、Join 路径、过滤规则、适用范围和权限，裁剪出当前任务需要的语义子图。遇到口径冲突或权限不足，应澄清或拒答；条件明确后再生成、执行并校验查询。这样比把整份模型文件一次性交给 Agent 更容易控制噪声与误选。

![最小充分语义检索](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDrUvfBuRJib4bStpkTWbXbOVwQxVmkLpSjyC0L1yHEnsK8stuantf43flicPabW9mibq2A93iaZV8ko0lmxegZQsBOob1sicNoZk2Wc/640?wx_fmt=png&from=appmsg)

![语义子图裁剪与交付](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDqANHuOyunTTMAueXzGIaJxDNatyPxlkO8sOXWic6IFLYmzhUQoWs8PZlU0pURriakEfXWTqtVITekibUWURpPptW7Pw9Q8mia1aMA/640?wx_fmt=png&from=appmsg)

## 3.　从模型规模到 SQL 准确率，落地结果如何验证

在已建设的体系中，蚂蚁沉淀了 250 多个语义模型，覆盖 30 多个业务域、15000 多个业务指标和 1500 多个数据集，语义上下文服务周调用量约 2500。自动化构建让部分模型从天级工作缩短至小时级或分钟级。产品侧已提供模型查看、血缘定位、质量与保鲜处理等能力，但模型数量和调用量只能说明覆盖范围，不能直接代表回答正确。

![建设规模总览](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDqYT4ILeBXgtMBficq0yxGqeRnySAiakXJDsnibWdVYC1dmJprAeWn3JuulxGicBPgsBdb5qAzKaiaLU0FFLnhZKjPt6TIOtjwg7lib4/640?wx_fmt=png&from=appmsg)

![语义平台产品能力](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDqQsjYMWlBdufGOx6gPgngReEwiaN8F61YCvEhxvkLfBibkPIg4eOR83ZKmklkicyMkMR3Dkx1jKCndibX7qaYVel5mcZfic3dFyLbQ/640?wx_fmt=png&from=appmsg)

内部消融评测使用业务方常问的 100 道数据问题，模型配置为 OpenAI gpt-5.6-sol / medium，以相同配置比较生成 SQL 的正确率：只给元数据时为 60%，加入语义模型升至 81%，再补充业务知识达到 88%，距离 95% 的业务目标还有 7 个百分点。这里衡量的是指定问题集上的 SQL 正确率，并非全部生产查询的成功率。外部配对研究在部分场景也报告了约 17—27 个百分点的收益，但研究、厂商公开评测与内部结果在样本和口径上不能直接合并。

![消融评测结果](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDrYqneS7fT2NOh6sC16LC8oYNdqesP5OMtDMMf0r0dM87olVibg1ECq3xRX23LRibeRlPUdDicbBTiaFVBRA3mtkOE1JVbuTdicsa7Q/640?wx_fmt=png&from=appmsg)

逆向构建案例中，平台从某张存量表出发，沿上游加工链路梳理口径和明细、汇总、应用表的关系，再提取原子指标、业务限定、维度及派生指标。生成的语义模型可视化后，指标依赖、物理映射和不同实现路径能够一并检查。这类自动化流程的前提，是证据链完整且关键口径获得确认。

![逆向构建案例](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDokYVC9CE7Or4GZsKmA3248uGOkvpsZibFcvUQA8VYicToYEHicZqMIcRkcoLibtWmr9peWQEdibPt7VeKh1IicGtubt6uMhsEnPCdr4/640?wx_fmt=png&from=appmsg)

![语义模型可视化](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDrxdc6EJUpcnmQ7j6LoxwHSTBwP1JzUUN9K8ZYplNVwxoc8zgQbGvCAt6rJgddGpLnPysjIKH65CJfrkHptxbw9WeMg6huODbA/640?wx_fmt=png&from=appmsg)

正向研发以"两轮充电省钱卡退卡率"为例，业务要求按合作方和卡有效期类型拆分。规范定义累计退卡量、累计发卡量以及"退卡率＝累计退卡量÷累计发卡量"，明确首次事件、卡号去重、累计窗口与分母为零返回 NULL；比率不能跨粒度直接求平均。交付时逐项对齐 Spec、Ant-OSI、SQL 字段和质量规则，示例中 3 项指标、2 个维度完成覆盖，4 条 DQC 规则通过检查；所示研发周期由约 1 个工作日缩至约 1 小时，属于该案例结果。

![正向研发案例](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDq28KF6KfonoG9SDd8ibkQlzaiaFomG0tHeJm4auc0eibr3HhRhibcaqbRLRYZfR4ZCcWekpBJR0uDN8U5hwzQ9fa9x9jVu083yHK4/640?wx_fmt=png&from=appmsg)

## 4.　从追求数量转向质量运营，下一步补齐业务本体

早期建设偏重模型数量，暴露出默认口径缺失、重复定义、相似指标难区分以及旧规则长期留存等问题。模型一旦规模化，这些缺陷会相互放大：一份错误的语义定义可能被多个 Agent 和报表重复消费。蚂蚁随之把六维质量标准、构建期校验、场景验收和运行期巡检组合起来；不符合发布条件的模型要阻断上线，已经发布但过期或缺少责任人的模型则需要修复、迁移或退出。

![质量运营的问题暴露](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDpK3YCibfvgKwzvnhfK8T2eBIokDpuG7Zr0wZ3lT0numZBBJNRFjnbUQgwmZMnBwxD0Ivm4RXQAt1N9rOpAX5g1yRsUDg2EWzyY/640?wx_fmt=png&from=appmsg)

实际推进时，团队先挑选高频且有权威答案的业务问题，限定首批模型范围与负责人，由 AI 挖掘证据并生成候选规则，由人决定核心口径、风险和权限。模型通过真实问题验证后再接入 BI、API 或 Agent；消费中的错误、用户纠正和资产变更会回到 Owner 判断、契约修订与回归测试。一次修复不仅改动当前模型，也应该沉淀为下一次发布可执行的检查项。

![质量运营闭环](https://mmbiz.qpic.cn/sz_mmbiz_png/1IxFwEbkQDrsvckbSYNC2Gejvgw3ya3hWbe7UYWdhzHsmEunuU99egbTNO5mtBDTjUhibDw3S7vr6kFHvnyxgyGfwmLwibVWo64njvV87x6N4/640?wx_fmt=png&from=appmsg)

后续建设方向包括将业务对象与关系构成的本体关联到语义模型，继续深化资产知识图谱、沉淀组织中的隐性规则，并探索由反馈驱动的受控语义自迭代。这些仍属于未来计划。回到"角标渠道渗透率"这类问题，决定答案能否被业务接受的，是渠道层级、默认口径、汇总粒度和异常规则是否有明确来源、经业务确认，并在变化后仍保持一致。语义层的价值最终体现在这条可追溯的取数链路中。

![未来建设方向](https://mmbiz.qpic.cn/mmbiz_png/1IxFwEbkQDoSDytAS6TWGzbW3iba6mAuWPFeUMh1VxaLSPyQJQenJtTkyVW3AGXAgGWlmfbwBbmvQSPZNxya5SkH9RbfmqFLO4a8OfuEDK9s/640?wx_fmt=png&from=appmsg)

以上就是本次分享的内容，谢谢大家。
