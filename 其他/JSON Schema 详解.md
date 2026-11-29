JSON Schema 详解
1. 是什么

JSON Schema 是一种用 JSON 来描述 JSON 数据结构的语言（本身也是 JSON）。它回答三个问题：

这份数据长什么样（类型、字段、嵌套结构）
哪些是合法的（必填、取值范围、格式、字段间依赖）
各字段是什么意思（title、description，供人和 LLM 阅读）

一份 schema 同时是文档、校验规则和生成约束，这是它最大的价值。

{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "用户",
  "type": "object",
  "properties": {
    "name": { "type": "string", "minLength": 1 },
    "age":  { "type": "integer", "minimum": 0 },
    "email": { "type": "string", "format": "email" }
  },
  "required": ["name", "email"],
  "additionalProperties": false
}
2. 核心概念

关键字（keyword）驱动：schema 由关键字组成，每个关键字独立断言一条规则，同层关键字之间是 AND 关系——全部通过才算合法。未知关键字会被忽略（这也是它可扩展的原因）。

空 schema 与布尔 schema：

{} 或 true：接受任何值
false：拒绝任何值（常用于禁止某字段）

校验结果：只有"通过/不通过"，不修改数据。不做类型转换（"3" 不等于 3），不做默认值填充（default 只是注解）。

3. 关键字分类速查
3.1 类型与通用
关键字 作用
type string / number / integer / boolean / object / array / null，可传数组表示多选："type": ["string", "null"]
enum 值必须在列表中："enum": ["red", "green", "blue"]
const 值必须等于某个常量（draft-06+）
3.2 字符串
关键字 示例
minLength / maxLength 长度范围（按 Unicode 字符数）
pattern 正则："pattern": "^[A-Z]{2}\\d{4}$"
format 语义格式：date-time、date、email、uri、uuid 等

注意：format 默认只是注解，多数校验器需显式开启 format 校验才真正检查。

3.3 数值
关键字 说明
minimum / maximum 闭区间边界
exclusiveMinimum / exclusiveMaximum 开区间边界（draft-06 起为数值）
multipleOf 必须是某数的倍数："multipleOf": 0.01（金额两位小数）
3.4 数组
关键字 说明
items 每个元素的 schema
minItems / maxItems 元素个数范围
uniqueItems 元素不可重复
contains / minContains / maxContains 至少/恰好 N 个元素满足某 schema
prefixItems（2020-12） 元组式校验：前几个位置各用不同 schema
{
  "type": "array",
  "prefixItems": [
    { "type": "string" },
    { "type": "number" }
  ],
  "items": false
}

→ 只接受 ["a", 1] 这种"恰好两元素、第一位字符串第二位数字"的元组。

3.5 对象（最常用）
关键字 说明
properties 已知字段各自的 schema
required 必填字段名列表（只查存在性，不查值）
additionalProperties 未声明字段的规则；false = 封闭对象
patternProperties 按字段名正则匹配："^x-": { "type": "string" }
propertyNames 约束字段名本身
minProperties / maxProperties 字段数量范围
dependentRequired 有 A 就必须有 B："dependentRequired": { "credit_card": ["billing_address"] }
dependentSchemas 有 A 时整个对象追加一份 schema
3.6 组合逻辑
关键字 语义
allOf 全部满足（AND）
anyOf 至少一个满足（OR）
oneOf 恰好一个满足（XOR，多个满足也报错）
not 取反

典型用法——"字符串或字符串数组"：

{ "anyOf": [
  { "type": "string" },
  { "type": "array", "items": { "type": "string" } }
] }
3.7 条件（draft-07+）
{
  "if":   { "properties": { "country": { "const": "CN" } }, "required": ["country"] },
  "then": { "required": ["id_card"] },
  "else": { "required": ["passport"] }
}

注意 if 里通常要加 required：否则字段缺失时 properties 断言空过，if 会误判为真。

3.8 注解（不参与校验）

title、description、default、examples、deprecated、readOnly / writeOnly。它们服务于文档生成和 LLM 提示——给模型的 schema 里，description 往往比约束本身更影响输出质量。

4. 组织与复用
$id 与 $ref

$id 给 schema 一个唯一标识（URI），$ref 引用另一份 schema：

{
  "$id": "https://example.com/schemas/order",
  "type": "object",
  "properties": {
    "shipping": { "$ref": "#/$defs/address" },
    "billing":  { "$ref": "#/$defs/address" }
  },
  "$defs": {
    "address": {
      "type": "object",
      "properties": {
        "city": { "type": "string" },
        "zip":  { "type": "string", "pattern": "^\\d{6}$" }
      },
      "required": ["city"]
    }
  }
}
#/$defs/address 是 JSON Pointer，指向本文档内的定义
$ref 也可以指向外部文件/URL：{ "$ref": "common.json#/address" }
$defs（2019-09+，draft-07 叫 definitions）就是"定义仓库"，本身不产生校验
$schema

声明用哪个版本的规范解释本文档，如你之前问的 http://json-schema.org/draft-07/schema。校验器据此选择关键字语义。

递归结构

$ref 指向自身即可表达树形数据：

{
  "$id": "https://example.com/tree",
  "type": "object",
  "properties": {
    "value": { "type": "number" },
    "children": { "type": "array", "items": { "$ref": "#" } }
  }
}
5. 版本演进
版本 要点
draft-04 老项目常见，exclusiveMinimum 还是布尔值
draft-06 const、contains、propertyNames，exclusive 边界改数值
draft-07 if/then/else、readOnly/writeOnly、contentEncoding；生态兼容性最广
2019-09 definitions→$defs、dependentRequired/Schemas、$recursiveRef、vocab 机制
2020-12 prefixItems 取代数组式 items、$dynamicRef；当前推荐的新项目默认

实践建议：对接 LLM API / 老工具链选 draft-07 语义子集；自建内部契约选 2020-12。

6. 生态与典型用途

校验库：Python jsonschema / fastjsonschema，JS ajv（最快，支持 JIT），Java networknt/json-schema-validator，Go santhosh-tekuri/jsonschema。

典型场景：

API 契约：OpenAPI 3.1 的请求/响应体 schema 就是完整的 JSON Schema 2020-12
LLM 结构化输出：function calling / structured output 的参数定义（注意各厂商只支持子集，如不支持 if/then/else、要求全字段 required）
配置校验：VS Code 靠 schema 给 settings.json、tsconfig.json 提供补全和报错；GitHub 的 SchemaStore 收录了数百个常用配置 schema
代码/表单生成：Pydantic 可导出 schema；react-jsonschema-form 直接从 schema 渲染表单
数据管道：ETL 入库前校验、消息队列 payload 契约（如 Kafka + Schema Registry）
7. 常见坑
required 只查字段存在：{"name": null} 能过 "required": ["name"]，要限值得另加 type
additionalProperties 看不见兄弟 schema：它只识别同一层的 properties/patternProperties，管不到 allOf 里声明的字段——组合封闭对象时容易误伤
oneOf 报错难读：多个分支都失败时错误信息是"全部不满足"，调试不如 anyOf + 显式判别字段（discriminator 模式）
format 默认不校验、default 不填充、不做类型强转——这三件事都要业务代码自己做
浮点 multipleOf：0.1 的倍数校验可能因浮点误差出意外，金额建议用整数分或字符串
正则方言：规范推荐 ECMA-262 正则，Python 库的 \d 等行为可能有细微差异
8. 一个综合示例
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "https://example.com/schemas/query-request",
  "title": "指标查询请求",
  "type": "object",
  "properties": {
    "intent": { "enum": ["query", "compare"] },
    "metric": { "type": "string", "description": "指标名，需对齐指标字典" },
    "time_range": {
      "type": "object",
      "properties": {
        "start": { "type": "string", "format": "date" },
        "end":   { "type": "string", "format": "date" }
      },
      "required": ["start", "end"],
      "additionalProperties": false
    },
    "compare_target": { "type": "string" },
    "limit": { "type": "integer", "minimum": 1, "maximum": 1000, "default": 100 }
  },
  "required": ["intent", "metric", "time_range"],
  "additionalProperties": false,
  "if": { "properties": { "intent": { "const": "compare" } }, "required": ["intent"] },
  "then": { "required": ["compare_target"] }
}

这一份文件同时完成：给 LLM 的输出约束（去掉 if/then 后的子集）、服务端入参校验、接口文档生成、缺槽追问的依据——这正是它作为"单一事实来源"的意义。
