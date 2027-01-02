---
sourceUrl: "https://www.dremio.com/blog/apache-ossie-extended-metadata-vs-non-portable-extensions/"
sourceTitle: "Apache Ossie Extended Metadata vs Non-portable Extensions"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

# Apache Ossie 的扩展元数据 vs 不可移植扩展

一位分析师请你：藏起一个数字型的客户 ID、把营收指标放进 Finance 文件夹、再带一个自定义徽章迁移到下一个 BI 工具。我会先请这位分析师试着去查询那个被隐藏的 ID。如果他预期这个查询会失败，那我们要先解决的是权限问题，再来谈徽章的事。

Apache Ossie（孵化中）区分了两类东西：标准的展示提示（presentation hints），和属于某个特定应用的设置。未发布的 `0.3.0.dev0` 修订版用 `extended_metadata` 装前者，用 `nonportable_extensions` 装后者。还有第三类——决定某个用户能读哪些行的规则——它的地盘在实施访问控制的那个系统里。

## 接收工具不打插件，能看懂哪些东西？

下面是一个给财务团队用的小模型。客户标识符是数字型：把 customer ID 加起来只会得到一个毫无业务含义的数，所以作者劝阻自动聚合。营收指标带了两个分组标签。另外，某个本地报表工具还想给它加一个蓝色徽章、并记录一个负责人。

```yaml
version: 0.3.0.dev0
name: billing
datasets:
  - name: invoices
    source: finance.invoices
    fields:
      - name: customer_id
        expression: {sql: cust_key}
        extended_metadata:
          hidden: true
          default_aggregation: none
      - name: amount
        expression: {sql: net_usd}
    metrics:
      - name: net_revenue
        expression: {sql: SUM(amount)}
        extended_metadata:
          group_labels: [Finance, Revenue]
          desired_direction: higher_is_better
        nonportable_extensions:
          - vendor_name: ExampleReports
            data:
              badge_color: blue
              owner: "finance-ops"
              review_code: "0012"
```

```mermaid
graph LR
    A["计算<br/>amount 求 SUM"] --> B["展示<br/>Finance 与 Revenue 标签"] --> C["工具偏好<br/>蓝色徽章与评审编号"]
```

*图 1：按"控制的是什么"给设置归类*

指标本身已经说明了营收怎么算。把分组标签删掉，算出来的数字应该纹丝不动。规范要求消费方：面对扩展元数据时，必须保持查询结果不变。客户端尽可以把字段选择器排成另一副样子——但那改变不了求和的含义。

## 被隐藏的字段还能用吗？

能。在这个修订版下，`hidden: true` 只是请求工具把这个字段从字段列表里省掉，字段依然可以按名字寻址。`default_aggregation: none` 只是在劝阻隐式聚合——用户照样可以显式地要求一个聚合。

```mermaid
graph LR
    A["字段列表<br/>找一找<br/>那个隐藏字段"] --> B["显式查询<br/>按名字<br/>直接点它"] --> C["访问检查<br/>换一个<br/>受限身份来查"]
```

*图 2：测试一个数字标识符*

拿一个有权限的分析师账号试试字段列表；再在允许按名引用的消费工具里，用同一个账号显式查询那个标识符。然后换一个没有权限的身份，对底层受保护的数据集重复这个查询。这个受限测试应当遵循你真实的访问策略，而**不是**跟着字段的可见性设置走。

在 Dremio 里，我会去检查分析师能够触达的那个数据集或视图上的特权（privilege），以及任何适用的脱敏策略。在一个客户端里藏起字段，别的访问路径照样敞着。如果数据负责人指望一个机密值"从此消失"，他应该去查询引擎那里要证据。

## 归属与认证信息该放哪儿？

如果目标端需要展示某个特定的认证图标，厂商扩展（vendor extension）尽可以把这个偏好带过去。但如果确实有一套正式的认证流程，那就把权威的批准记录、审批人和有效期记在治理系统里。从一个六个月前的文件里复制出来的徽章，可以被完美保留——同时也早就过期了。

```mermaid
graph LR
    A["被识别的属性<br/>支持即展示"] --> B["未知的扩展<br/>原样保留<br/>data 对象"] --> C["审批状态<br/>去查<br/>当前的权威记录"]
```

*图 3：什么东西能挺过一轮往返？*

规范允许消费方忽略自己不认识的厂商行为，但同时要求它把数据保留下来。可以让第二个工具把模型导入再导出，读一读结果，把扩展当作**解析后的对象**来比对。示例里的 `review_code` 应该仍然是一个带两个前导零的字符串。

```python
import yaml
from pathlib import Path
def payload(path):
    model = yaml.safe_load(Path(path).read_text())
    metric = model["datasets"][0]["metrics"][0]
    return metric["nonportable_extensions"][0]["data"]
before = payload("billing.yaml")
after = payload("exported.yaml")
assert before == after
assert after["review_code"] == "0012"
```

这个简短的测试假设了只有一个数据集、一个指标、一个厂商。模型更大时请按名字来选取，因为工具可能会重排数组。YAML 里长得像日期的值要加引号，也别把整个 data 对象序列化成一坨字符串——开发版 schema 期望的是一个结构化对象。

## 哪些错误应该在评审时被毙掉？

```mermaid
graph LR
    A["属性放错位置<br/>校验它的挂载点"] --> B["数字变了<br/>比对查询输出"] --> C["徽章数据丢了<br/>比对导出后的对象"]
```

*图 4：为每类错误选对评审测试*

把 `desired_direction` 挪到 amount 字段上，schema 应该把它拒掉。同一个 amount 既可以支撑营收、也可以支撑退款，而两者各自偏好的方向并不相同。再把退款过滤条件塞进徽章扩展里试试——一个忽略该扩展的工具就会报出错误的总额。这样的条件应该放进共享定义里。

我在模型评审时只用一个问题。把这个设置删掉，总额该不该变？如果该变，请把产生这个变化的过滤条件、表达式或关系指给我看。如果不该变，那就告诉我：是每个工具都应当认识这条提示，还是只需要某一个工具把它原样保留。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [扩展元数据定义](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#extended-metadata)
- [给 Apache Ossie 模型添加 AI 上下文：同义词、指令与示例问题](https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/)
- [Apache Ossie Ontology Mappings: Connect Business Concepts to a Semantic Model](https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/)

## 相关阅读

- [Apache Ossie vs. a Semantic Layer: What Travels with a Model?](https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/)
