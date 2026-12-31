---
sourceUrl: "https://www.dremio.com/blog/migrating-apache-ossie-yaml-to-the-flat-model-format/"
sourceTitle: "Apache Ossie YAML Migration"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

# Apache Ossie YAML 迁移：把 semantic_model 数组拆成扁平模型文档

模型迁移里最贵的一行代码可能是 `models[0]`。一个同时装着 sales 和 returns 两个模型的文件进了转换器，一个合法的 sales 文件出来了，任务显示成功——returns 团队的模型没了。

Apache Ossie 开发版把每个语义模型的内容移到了**文档根部**。如果你手上还有带 `semantic_model` 数组的旧文件，改 YAML 之前先数一数有几个模型。本文使用的修订版是 commit `de8a508` 处的 `0.3.0.dev0`，Apache 标注其未发布、可能变化。在你的读端支持目标修订版之前，别动现有的生产文件。

## 你应该得到几个文件？

把下面这个旧形状输入存为 `legacy.yaml`。它刻意包含两个模型：单个输入文件应产出两个独立的输出文件。这是一个用于迁移测试的结构性示例；真实导出时，请保留原写入方所用 schema 的副本。

```yaml
semantic_model:
  - name: sales
    datasets:
      - name: orders
        source: shop.orders
  - name: returns
    datasets:
      - name: refunds
        source: shop.refunds
```

```mermaid
graph LR
    A["输入<br/>一个文件两个条目"] --> B["第一份输出<br/>sales 用 shop.orders"] --> C["第二份输出<br/>returns 用 shop.refunds"]
```

*图 1：包装层只拆一次*

sales 那份文档应该长这样。第二份文档有自己的 version 和 name。拆掉包装层却让根部剩一个数组——过不了当前 schema；把数组换成 `semantic_model` 下单个对象——同样过不去。

```yaml
version: 0.3.0.dev0
name: sales
datasets:
  - name: orders
    source: shop.orders
```

## 哪些改动需要人工评审？

较早的文档可能在根部声明 `dialects` 和 `vendors`。删掉这些声明之前，两者都要留档。目标修订版把备选 SQL 放进各个表达式上的 `nonportable_dialects`，可移植 SQL 则放在 `sql`。此前把唯一可移植表达式存在某个 dialect 条目里的工具，需要一次显式转换。

```mermaid
graph LR
    A["旧 dialect 条目<br/>挑出可移植 SQL"] --> B["custom extensions<br/>评审厂商数据对象"] --> C["字段引用<br/>按新名字解析"]
```

*图 2：检查嵌套内容*

把 `custom_extensions` 改名为 `nonportable_extensions` 之前先评审一遍。载荷必须是对象；一段装着 JSON 的字符串需要解析和评审。留意 YAML 日期与时间戳——它们会变成 Python 原生对象，而目标端扩展数据只接受 JSON 兼容的值。像 `"0012"` 这样的标识符要保持引号。

## 一个针对简单文件的保守拆分器

用一个新目录，备好 Python 3、PyYAML 和 jsonschema。把下方链接的钉选 schema 存为 `ossie-schema.json`。下面这个程序处理上面那种简单情形：遇到需要评审的根部声明、重复的模型名、或已存在的目标目录，它就停下；只有全部模型校验通过，才创建输出目录。对不可信或未审计的文件，请使用拒绝重复映射键的 YAML 加载器——本示例假设输入键唯一。

```python
from pathlib import Path
import json, yaml
from jsonschema import Draft202012Validator
doc = yaml.safe_load(Path("legacy.yaml").read_text())
if set(doc) != {"semantic_model"}:
    raise ValueError("Review root declarations before splitting")
models = doc["semantic_model"]
if not isinstance(models, list) or not models:
    raise ValueError("Expected a nonempty model list")
schema = json.loads(Path("ossie-schema.json").read_text())
validator = Draft202012Validator(schema)
pending = {}
for model in models:
    if "version" in model:
        raise ValueError("Review embedded version")
    target = {"version": "0.3.0.dev0", **model}
    validator.validate(target)
    key = target["name"].casefold()
    if key in pending:
        raise ValueError("Duplicate model name")
    pending[key] = target
out = Path("ossie-review")
out.mkdir(exist_ok=False)
for i, model in enumerate(pending.values(), 1):
    with (out / f"model-{i}.yaml").open("x") as stream:
        yaml.safe_dump(model, stream, sort_keys=False)
    print(i, model["name"])
```

```mermaid
graph LR
    A["读<br/>旧文件保持原样"] --> B["校验<br/>先过一遍全部模型"] --> C["写<br/>编号文件只写一次"]
```

*图 3：保护源文件*

用编号文件名，是为了不把模型名字当文件系统路径使。写到一半失败时，那个半成品目录不要进导入流程——先检查文件，再到新目录重试。脚本本身拒绝覆盖已有输出。生产级流水线里，我会在每个文件都读回并校验之后才发布 manifest。

## 拆分之后应该比对什么？

打开两份输出，按模型名清点 datasets、fields、relationships 和 metrics，源清单也要比对。若某个转换步骤意外复用了连接，两份合法文档可能指向同一个 source。

```mermaid
graph LR
    A["文件数<br/>两份文档"] --> B["名字<br/>sales 和 returns"] --> C["数据<br/>核对 orders 与 refunds"]
```

*图 4：在三个层面检查结果*

在旧读端和新读端各选一笔**有对应退款记录的已知订单**，分别独立核验 sales 里的金额和 returns 里的退款调整。两份输出连同原始样例一起留档。下一次开发修订版改动文档格式时，这笔退款就能帮你快速发现"悄悄丢掉第二个模型"的转换器。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [更早的数组版规范](https://github.com/apache/ossie/blob/faf581054dcf7964d5fe0ceae7d6f415c8ce32a5/core-spec/spec.md)
- [钉选的 JSON Schema](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/ossie-schema.json)
- [Migrating Semantic Models with Apache Ossie Converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Testing Apache Ossie Semantic Models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## 相关阅读

- [Apache Ossie 数据集的 source：表、视图，还是 SQL 查询？](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
