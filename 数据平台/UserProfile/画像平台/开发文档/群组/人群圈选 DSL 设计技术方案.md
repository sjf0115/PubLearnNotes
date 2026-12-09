# 人群圈选 DSL 设计技术方案

> 本方案以当前仓库源码为准整理，覆盖「可视化配置 → 规则模型 → 序列化存储 → SQL 翻译执行」链路上的同一套圈选 DSL 契约。
> 核心实现：
> - 规则模型：`profile-web/src/main/java/com/data/profile/web/model/GroupRule.java`、`Rule*.java`、`Event.java`
> - 翻译执行：`profile-web/src/main/java/com/data/profile/web/utils/RuleToSqlTranslator.java`、`task/GroupTask.java`
> - 序列化：`handler/GroupRuleHandler.java`、`resources/mybatis/mapper/GroupMapper.xml`
> - 可视化配置：`profile-ui/src/views/group/components/GroupRuleConfig.vue`

---

## 1. 需求分析：圈选为什么必须有一门 DSL

人群圈选的业务本质：**在某个实体（用户 / 设备 / 会员）上，用一组布尔条件筛出实体 ID 集合，并把结果物化成一张可复用的人群表。**

平台提供三种创建方式（`GroupType`，`profile-common/.../enums/GroupType.java`）：

| 枚举 | code | type 字符串 | 规则载体 |
|---|---|---|---|
| RULE | 1 | `rule` | `RuleExpression`（结构化 DSL，本方案主体） |
| UPLOAD | 2 | `upload` | `uuidFileKey` / `fileList`（不走 DSL） |
| SQL | 3 | `sql` | `sqlText`（裸 SQL 旁路） |

`GroupRule` 是一个「三合一信封」：同一个 JSON 字段 `group_rule` 里用 `type` 区分装的是规则树、文件键还是 SQL 文本。真正需要 DSL 的只有 `type=rule`。

DSL 要同时满足三类诉求：

| 关注方 | 诉求 | 冲突点 |
|---|---|---|
| 可视化配置页 | 类型强、层级浅、能双向回显 | 用户想任意嵌套，UI 不想做递归编辑器 |
| 元数据库 | 可序列化、可迁移、结构稳定 | JSON 结构一旦落库就不能破坏兼容 |
| 分析引擎（ClickHouse） | 必须能翻译成集合代数 | 任意布尔表达式（含 NOT、差集）翻译代价高 |

收敛结果：**用一层「固定层级的规则树」作为唯一权威表示，前端向它做单向投影，翻译器把它向 SQL 做单向投影。**

---

## 2. 圈选 DSL 设计

### 2.1 结构总览

```
GroupRule (type = "rule")
└── expression : RuleExpression          ← 规则表达式：一个规则表达式包含多个规则组
    └── rule_groups : [RuleGroup]        ← 规则组：一个规则组包含多个规则
        └── rules : [Rule]               ← 规则：支持 4 种 type
            │
            ├─ type=1 标签规则 ─┐
            ├─ type=2 群组规则 ─┴─→ filter_expression : RuleFilterExpression
            │                                └── filter_groups : [RuleFilterGroup]
            │                                        └── filters : [RuleFilter]   ← 叶子
            ├─ type=3 事件规则 ──→ filter_expression + event : RuleEvent
            │                                ├── event   : Event
            │                                ├── measure : RuleMeasure
            │                                └── period  : RuleTimePeriod
            └─ type=4 行为序列规则 ─→ events : [RuleSequence]
                                             ├── event            : RuleEvent
                                             └── filter_expression: RuleFilterExpression
```

四个层次各司其职，**没有任何一层是递归的**：

| 层次 | 类 | 承载语义 | 组合逻辑字段 | 对应 JSON Schema |
|---|---|---|---|---|
| L1 规则表达式 | `RuleExpression` | 若干条 **完整人群子查询** 之间的组合 | `logic` | expression |
| L2 规则组 | `RuleGroup` | 同一业务意图下的规则聚类 | `logic` | rule_groups  |
| L3 规则 | `Rule` | 一条可独立求值的圈选单元（4 种类型） | — | rules |
| L4 过滤表达式 | `RuleFilterExpression` | 规则内部的过滤器组组合 | `logic` | filter_expression |
| L5 过滤器组 | `RuleFilterGroup` | 同表谓词的布尔组合 | `logic` | filter_groups |
| L6 过滤条件 | `RuleFilter` | 属性 + 操作符 + 操作值 | — | filters |

> GroupRule

L3~L6 这四层（`Rule` 以下）之所以存在，是为了给「标签规则内部」留出**同表谓词合并**的物理优化空间（见 5.2），而不是为了表达力。

### 2.2 规则表达式：RuleExpression

```java
public class RuleExpression {
    private String logic;                    // 序列化后 rule_groups
    @SerializedName("rule_groups")
    private List<RuleGroup> ruleGroups;
}
```

- 一个规则表达式包含**多个规则组**，`logic ∈ {AND, OR}` 决定这些规则组之间怎么组合。
- 它是 `GroupRule.expression` 的内容，也是翻译器 `translate(expression, context)` 的唯一入口。
- 落库时外面必然包一层 `GroupRule`，因此完整 JSON 是 `{"type":"rule","expression":{...}}`；本文示例中单独展示 `expression` 内部。

### 2.3 规则组：RuleGroup

```java
public class RuleGroup {
    private String logic;              // AND / OR
    private List<Rule> rules;          // 一个规则组包含多个规则
}
```

- 一个规则组包含**多个规则**，组内 `logic` 决定这些规则之间的组合。
- 规则组是「业务可读性单元」：配置页上一个可折叠的规则卡片，就是一个 `RuleGroup`。
- L1 与 L2 都有 `logic`，语义相同（集合组合）但作用域不同：L1 管「组与组」，L2 管「组内规则与规则」。两层叠加即可表达 \((A \land B) \lor (C \land D)\) 这类两段式布尔。

### 2.4 规则：Rule

```java
public class Rule {
    private String type;                              // 1/2/3/4
    @SerializedName("filter_expression")
    private RuleFilterExpression filterExpression;    // 标签 / 群组 / 事件规则使用
    private RuleEvent event;                          // 事件规则独有
    @JsonProperty("events")
    private List<RuleSequence> events;                // 行为序列规则独有
}
```

**支持 4 种规则（type）：**

| type | 规则种类 | 使用的载体 | 执行层支持 |
|---|---|---|---|
| `1` | 标签规则 | 仅 `filterExpression` | 已实现 |
| `2` | 群组规则 | 仅 `filterExpression` | 已实现 |
| `3` | 事件规则 | `filterExpression` + `event` | **未实现**（抛异常） |
| `4` | 行为序列规则 | 仅 `events` | **未实现**（抛异常） |

三个载体字段互斥，由 `type` 判别。这是 DSL 的**扩展位设计**：模型先于执行器落地，让「未实现」在运行期显式暴露（`translateRule` 的 `"3"/"4"` 分支直接 `throw new UnsupportedOperationException`），而不是静默返回错误人群。

### 2.5 标签规则与群组规则：只有过滤条件表达式

这两类规则**只有过滤条件表达式 `RuleFilterExpression`**，没有独有结构。过滤条件通过三级结构表达：

```
RuleFilterExpression  (logic)          ← 过滤器组之间怎么组合
  └── RuleFilterGroup (logic)          ← 组内过滤条件之间怎么组合
        └── RuleFilter                 ← 过滤条件：属性 + 操作符 + 操作值
```

```java
public class RuleFilterExpression {
    private String logic;
    @SerializedName("filter_groups")
    private List<RuleFilterGroup> filterGroups;
}
public class RuleFilterGroup {
    private String logic;
    @SerializedName("filters")
    private List<RuleFilter> filters;
}
public class RuleFilter {
    private int type;                   // 1-标签, 2-群组, 3-事件属性
    private String id;                  // 标签 / 群组 ID
    private String name;                // 标签 / 群组名称（展示用）
    private String op;                  // 操作符
    @SerializedName("support_ops")
    private List<String> supportOps;    // 支持的操作符（见 10.3）
    private List<String> values;        // 操作值
}
```

要点：

- **过滤条件表达式只支持 3 种属性类型**：`1` 标签、`2` 群组、`3` 事件属性。其中 `3` 事件属性是 `RuleFilter.type` 注释里预留的第三种，翻译器尚未处理（落到 `throw new UnsupportedOperationException("不支持的过滤类型: " + filter.getType())`）。
- **`RuleFilter` 是叶子**，语义为「某实体的某属性，满足某操作符，取值某集合」。`id` 是权威标识，`name` 只为回显与调试存在——**规则求值只认 `id`**，标签改名不影响已有人群。
- **两级 `logic` 的运算域不同**（这是全套 DSL 最容易读错的一点）：

| 字段 | 运算对象 | 翻译产物 |
|---|---|---|
| `RuleExpression.logic` | 若干条独立人群子查询 | `INTERSECT` / `UNION` |
| `RuleGroup.logic` | 若干条独立人群子查询 | `INTERSECT` / `UNION` |
| `RuleFilterExpression.logic` | 若干条独立人群子查询 | `INTERSECT` / `UNION` |
| `RuleFilterGroup.logic` | **同一张表上的若干谓词** | SQL 里的 `WHERE a AND b` / `WHERE a OR b` |

即 L1/L2/L4 是「行间集合布尔」，L5 是「行内谓词布尔」。整套 DSL 因此**不需要 ANY / ALL / EXISTS 这类相关子查询语义**——所有布尔组合都被集合运算吸收：

```
条件 A ∧ 条件 B  ≡  set(A) ∩ set(B)
条件 A ∨ 条件 B  ≡  set(A) ∪ set(B)
```

- 标签规则与群组规则共用同一套三级结构，差别只在 `RuleFilter.type` 与 `id` 指向（标签 ID vs 人群 ID）。这让「人群交并差」不需要任何新语法——把 `type` 换成 2 即可。

### 2.6 事件规则：过滤条件表达式 + 独有的 RuleEvent

**事件规则需要使用过滤条件表达式 `RuleFilterExpression` 以及独有的 `RuleEvent`**——前者限定「哪些人」（人群侧过滤），后者描述「做过什么」（行为侧聚合）。

```java
public class RuleEvent {
    private Event event;                 // 事件
    private RuleMeasure measure;         // 指标
    private RuleTimePeriod period;       // 时间周期范围
}
```

**事件规则包含事件(Event)、指标(RuleMeasure)、时间周期(RuleTimePeriod)三部分：**

```java
public class Event {                     // 事件元数据（profile_meta_event）
    private String eventId; private String eventName; private String eventDesc;
    private String eventRules;           // 事件自身的规则定义（非圈选 DSL）
    private String datasetId;            // 事件明细所在数据集
    private Integer status; private Long id;
    private String owner; private String creator; private String modifier;
    private Date gmtCreate; private Date gmtModified;
    private Integer sourceType;
}
public class RuleMeasure {               // 指标
    private String id; private String name;
    private String type;                 // 聚合方式：count / users
    private String op;                   // 比较符：> >= = < <=
    private List<String> values;         // 阈值
}
public class RuleTimePeriod {            // 时间周期
    private int type;                    // 快捷时间：今天/昨天/本周/上周/本月/上月/今年/去年/
                                         //           过去5/7/14/30/60/90/180天/自定义
    private Long beginTimestamp;         // 开始毫秒时间戳
    private Long endTimestamp;           // 结束毫秒时间戳
    private String unit;                 // 粒度：year/month/day/hour/minute/second
    private int amount;                  // 周期度量
}
```

三段式对应一句自然语言：「**在 [period] 内，做过 [event] 的人，其 [measure] 满足 op values**」。

配置页（`GroupRuleConfig.vue` 事件规则分支）提供的输入项与 DSL 字段的对应：

| UI 控件 | 前端字段 | 落到 DSL |
|---|---|---|
| 时间范围（含昨天/过去7/30/90天快捷） | `time_range` | `event.period`（`beginTimestamp`/`endTimestamp`） |
| 做过 / 没做过 | `happen_type`（`done`/`not_done`） | **当前未落 DSL**（见 10.4） |
| 选择事件 | `event_code` | `event.event.eventId` / `eventName` |
| 总次数 / 总人数 | `metric`（`total_count`/`total_users`） | `event.measure.name` + `type`（`count`/`users`） |
| `>= > = < <=` | `operator` | `event.measure.op` |
| 数值输入 | `value` | `event.measure.values` |

生成的 JSON 片段（`convertToBackendRule` 的 `case 'event'`）：

```json
{
  "type": "3",
  "filter_expression": { "logic": "AND", "filter_groups": [] },
  "event": {
    "event":   { "eventId": "E_PAY", "eventName": "支付成功" },
    "measure": { "name": "总次数", "type": "count", "op": "gte", "values": ["3"] },
    "period":  { "type": 2, "beginTimestamp": 1730332800000,
                 "endTimestamp": 1732924800000, "unit": "day", "amount": 0 }
  }
}
```

注意 `filter_groups` 是**空数组**而非缺省：配置页当前不在事件规则里附加人群过滤，但结构必须存在，以保证「事件规则 = 过滤表达式 + RuleEvent」这一模型契约稳定，未来加上人群过滤不需要改 DSL。

### 2.7 行为序列规则：只需要 List\<RuleSequence\>

**行为序列规则只需要 `List<RuleSequence>`**，不复用外层任何过滤结构：

```java
public class RuleSequence {
    @SerializedName("event")
    private RuleEvent ruleEvent;                          // 该步骤的事件 + 指标 + 周期
    @SerializedName("filter_expression")
    private RuleFilterExpression ruleFilterExpression;    // 该步骤的属性过滤
}
```

- **行为序列包含多个事件 `RuleEvent`**：`Rule.events` 是一个有序列表，列表顺序即业务上的「依次发生过」。
- 每个序列项自带一个 `RuleEvent` 和一个 `RuleFilterExpression`，即**过滤能力下沉到每一步**，而不是整条序列共享一个人群过滤。设计合理性：序列各步往往来自不同事件表，共享过滤表达式反而需要把过滤条件重复注入每一步。
- 由于每一项内部又是一个完整的 `RuleEvent`（含 `period`），DSL 天然支持「步骤间时间差」表达（如 7 日内注册、30 日内首购），执行层实现 `windowFunnel` 时可直接消费，无需改模型。

配置页生成结果（`case 'sequence'`）：

```json
{
  "type": "4",
  "events": [
    { "event": { "event": { "eventId": "E_REGISTER", "eventName": "注册" } },
      "filter_expression": { "logic": "AND", "filter_groups": [] } },
    { "event": { "event": { "eventId": "E_FIRST_PAY", "eventName": "首次支付" } },
      "filter_expression": { "logic": "AND", "filter_groups": [] } }
  ]
}
```

UI 约束「序列至少 2 个事件」（少于 2 个时删除按钮隐藏），与「序列」语义一致。

### 2.8 完整示例

一个顶层 `logic=OR`、四种规则类型都出现一次的 `RuleExpression`：

```json
{
  "logic": "OR",
  "rule_groups": [
    {
      "logic": "AND",
      "rules": [
        {
          "type": "1",
          "filter_expression": {
            "logic": "AND",
            "filter_groups": [
              {
                "logic": "AND",
                "filters": [
                  {
                    "type": 1,
                    "id": "L1",
                    "name": "最近30天消费金额",
                    "op": "gt",
                    "support_ops": ["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in"],
                    "values": ["1000"]
                  },
                  {
                    "type": 1,
                    "id": "L2",
                    "name": "常驻城市",
                    "op": "in",
                    "support_ops": ["eq", "ne", "contains", "not_contains", "is_null", "is_not_null"],
                    "values": ["北京", "上海"]
                  }
                ]
              }
            ]
          }
        },
        {
          "type": "2",
          "filter_expression": {
            "logic": "AND",
            "filter_groups": [
              {
                "logic": "AND",
                "filters": [
                  { "type": 2, "id": "G100", "name": "高活跃用户",
                    "op": "=", "support_ops": ["="], "values": ["是"] }
                ]
              }
            ]
          }
        }
      ]
    },
    {
      "logic": "AND",
      "rules": [
        {
          "type": "3",
          "filter_expression": { "logic": "AND", "filter_groups": [] },
          "event": {
            "event":   { "eventId": "E_PAY", "eventName": "支付成功" },
            "measure": { "name": "总次数", "type": "count", "op": "gte", "values": ["3"] },
            "period":  { "type": 2, "beginTimestamp": 1730332800000,
                         "endTimestamp": 1732924800000, "unit": "day", "amount": 0 }
          }
        }
      ]
    },
    {
      "logic": "AND",
      "rules": [
        {
          "type": "4",
          "events": [
            { "event": { "event": { "eventId": "E_REGISTER", "eventName": "注册" } },
              "filter_expression": { "logic": "AND", "filter_groups": [] } },
            { "event": { "event": { "eventId": "E_FIRST_PAY", "eventName": "首次支付" } },
              "filter_expression": { "logic": "AND", "filter_groups": [] } }
          ]
        }
      ]
    }
  ]
}
```

读法（自顶向下）：

```
( (消费金额 > 1000 且 城市 ∈ {北京,上海})  且  属于人群《高活跃用户》 )
        OR  ( 近30天内支付成功次数 ≥ 3 )
        OR  ( 依次发生过：注册 → 首次支付 )
```

第一规则组的两个标签 `filters` 落在同一个 `RuleFilterGroup` 里，因此它们会被合并进**同一条 WHERE**（前提是这两个标签底层指向同一数据集）；这是三级结构存在的唯一理由，也是配置页「组内逻辑」开关的物理落点。

---

## 3. 字典与约束

### 3.1 操作符字典

权威来源三处对齐：REST `GET /group/config/label`（`GroupController.getLabelConfig`）、执行层 `RuleToSqlTranslator.buildCondition`、以及前端算子下拉（按 `types` 过滤）。

| code | 展示名 | 适用标签数据类型 | SQL 片段 |
|---|---|---|---|
| `eq` | `=` | 1,2,3 | `f = 'v'` |
| `ne` | `≠` | 1,2,3 | `f != 'v'` |
| `gte` | `≥` | 2,3 | `f >= 'v'` |
| `gt` | `>` | 2,3 | `f > 'v'` |
| `lte` | `≤` | 2,3 | `f <= 'v'` |
| `lt` | `<` | 2,3 | `f < 'v'` |
| `contains` | 包含 | 1 | `f LIKE '%v%'` |
| `not_contains` | 不包含 | 1 | `f NOT LIKE '%v%'` |
| `is_null` | 为空 | 1 | `f IS NULL` |
| `is_not_null` | 不为空 | 1 | `f IS NOT NULL` |
| `in` | 在范围内 | 2,3 | `f IN ('a','b')` |
| `not_in` | 不在范围内 | 2,3 | `f NOT IN ('a','b')` |

数据类型约定：`1` 文本、`2` 数值、`3` 时间。`buildCondition` 是**白名单式**的：`default` 分支抛 `IllegalArgumentException("不支持的操作符: " + op)`，未知算子绝不下发到引擎。

### 3.2 群组型过滤的特殊约定

`RuleFilter.type=2`（在人群里 / 不在人群里）由 UI 的 `relation` 翻译而来：

```
relation = 'in'      → op = '=',  values = ['是']
relation = 'not_in'  → op = '!=', values = ['是']
```

`values=['是']` 是**纯展示占位**：翻译器对 `type=2` 走 `translateGroupRule` 分支，完全忽略 `op` 与 `values`，只取 `filter.id` 去解析人群结果表。因此当前 DSL 里 `not_in`（排除人群）**在语义上是失效的**——它不会被翻译成 `EXCEPT`（见 10.1）。

### 3.3 结构约束清单

| 约束 | 强制位置 | 违反后果 |
|---|---|---|
| `Rule.type` 与载体字段匹配 | 前端 `convertToBackendRule` / 翻译器分派 | 翻译器抛「未知的规则类型」 |
| `RuleFilterExpression` 在 type=1/2/3 必须非空 | `translateLabelRule` / `translateGroupRule` | `IllegalArgumentException("filterExpression 不能为空")` |
| `RuleFilterGroup.filters` 非空 | `translateFilterGroup` | `IllegalArgumentException("过滤器组中没有过滤条件")` |
| 除判空算子外 `values` 非空 | `requireFirstValue` / `quoteList` | `IllegalArgumentException("操作符 X 要求至少一个值")` |
| 规则不自引用 | `GroupTask.collectReferencedGroupIds` | `IllegalStateException("存在自引用")` |
| 被引用人群已跑过 | `analysisEngineService.tableExists` | `IllegalStateException("尚未执行圈选，请先执行该群组")` |
| 标签元数据可解析 | `MetadataContext.resolveLabelMeta` | `IllegalStateException("标签元数据未找到")` |

---

## 4. 序列化与持久化

### 4.1 双通道都保持 snake_case

DSL 有两套序列化器，必须保证键名一致，否则「前端提交的 JSON」和「落库的 JSON」会分叉：

- **REST 通道**：`profile-web/src/main/resources/config/prod/application.yml` 配置 `spring.jackson.property-naming-strategy: SNAKE_CASE`，全局把 `filterExpression` 映射成 `filter_expression`。
- **持久化通道**：`GroupRuleHandler extends GsonTypeHandler<GroupRule>`，用 Gson 序列化，靠字段上的 `@SerializedName` 保证 snake_case。

### 4.2 落库

```
profile_meta_group.group_rule   (建表声明 VARCHAR(500)，MyBatis 以 LONGVARCHAR 传输)
        ↑
GroupMapper.xml:
  <result column="group_rule" property="groupRule" jdbcType="LONGVARCHAR"
          typeHandler="com.data.profile.web.handler.GroupRuleHandler"/>
```

`GsonTypeHandler` 通过反射读取子类的泛型参数完成反序列化，所以 `GroupRuleHandler` 是个空壳类：

```java
public class GroupRuleHandler extends GsonTypeHandler<GroupRule> { }
```

写入路径：`GroupRequest` →（MapStruct）`GroupConverter.request2do` → `Group.groupRule` → TypeHandler → JSON 字符串。读取路径完全对称，`GroupTask` 拿到的已经是反序列化好的对象树。

---

## 5. DSL → SQL 翻译与执行

### 5.1 翻译入口与元数据注入

```java
public static String translate(RuleExpression expression, MetadataContext context)
```

`RuleToSqlTranslator` 是**纯静态工具类、非 Spring Bean**：无状态、不查库、可单测。所有外部信息通过 `MetadataContext` 注入：

- `labelMetaMap: labelId → {datasetId, fieldName, entityField}`，表名按约定 `"profile_dataset_" + datasetId`
- `groupTableMap: groupId → 结果表名`，缺省回退 `"profile_group_" + groupId`

由 `GroupService.buildMetadataContext(expression)` 遍历规则树**按需收集**（`collectMetadata` 只处理 `filter.type==1/2`），即只解析规则里真正引用到的标签，不做全量元数据加载。

### 5.2 逐层翻译算法

**`translate`（L1）**：`logic` 转成连接符 `" INTERSECT "` / `" UNION "`，对每个 `RuleGroup` 递归；**只有一个组时直接返回不加括号**（`size()==1` 短路）。这个短路在每一层都存在，是生成 SQL 可读性的关键。

**`translateRuleGroup`（L2）**：与 L1 结构完全对称。之所以复制而非复用，是因为泛型不同（`RuleGroup` vs `RuleExpression`），项目选择了显式复制。

**`translateRule`（L3）**：按 `type` 分派，`1`→`translateLabelRule`，`2`→`translateGroupRule`，`3`/`4`→明确抛 `UnsupportedOperationException`。

**`translateLabelRule`（L4）→ `translateFilterGroup`（L5）** 是最值得细看的一环：

```java
// 按 datasetId 分桶，同一数据集的 filter 合并到一条 SQL
Map<String, List<RuleFilter>> filtersByDataset = new LinkedHashMap<>();
for (RuleFilter filter : filterGroup.getFilters()) {
    if (filter.getType() == 1) {
        LabelMeta meta = context.resolveLabelMeta(filter.getId());
        filtersByDataset.computeIfAbsent(meta.getDatasetId(), k -> new ArrayList<>()).add(filter);
    } else if (filter.getType() == 2) {
        filtersByDataset.computeIfAbsent("__group__" + filter.getId(), k -> new ArrayList<>()).add(filter);
    }
}
```

做了两件重要的事：

1. **同数据集谓词合并**。同一个 `RuleFilterGroup` 里来自同一张 `profile_dataset_{id}` 的多个标签，合并成一条 `SELECT DISTINCT {entityField} FROM 表 WHERE c1 AND c2`，而不是各查一次再 `INTERSECT`。这是整条链路最有效的优化：一条标签规则从「N 次扫描 + N-1 次集合运算」降到「1 次扫描」。
2. **用 `"__group__"` 魔法前缀给人群过滤器独占一桶**，防止它被合并进标签查询。因为人群结果表结构只有 `entity_id`，与数据集表不同构。前缀是内部实现细节，不会泄漏到 SQL。

分桶后桶间仍按 `logic` 做 `INTERSECT`/`UNION`——注意这里**复用了同一个 `logic` 变量同时决定「桶内 WHERE 连接符」与「桶间集合连接符」**（见 10.2）。

**统一输出契约**：所有子查询都以 `AS entity_id` 输出——标签侧 `SELECT DISTINCT {entityField} AS entity_id`，人群侧 `SELECT DISTINCT entity_id FROM profile_group_x`。这是 `INTERSECT`/`UNION` 能在 ClickHouse 成立的前提（集合运算要求两侧列名列数一致），也是裸 SQL 旁路必须遵守的接口。

**`translateGroupRule`（type=2 规则）**：遍历所有 `filterGroups` 里的 `type==2` 过滤器，每个产出一条 `SELECT DISTINCT entity_id FROM {人群结果表}`，再按 `filterExpression.logic` 组合。

### 5.3 谓词构造与注入防护

```java
private static String escape(String value) {
    // 先转义反斜杠，再转义单引号，顺序不可颠倒
    return value.replace("\\", "\\\\").replace("'", "\\'");
}
private static String escapeLike(String value) {
    return escape(value).replace("%", "\\%").replace("_", "\\_");
}
```

先 `\` 后 `'`：若反过来，`\'` 中的反斜杠会被二次转义成 `\\'`，导致闭合引号被吃掉，直接构成注入点。`escapeLike` 在此基础上再转义 `%` 与 `_`，防止用户输入的 `%` 被当通配符扫全表。

需要指出：这是**手工转义而非参数化查询**，且所有值一律加引号（`quote()`），数值条件也会生成 `amount > '1000'`（见 10.5）。

### 5.4 预估与正式执行

同一份 `translate` 产物被两个场景复用，只差外层包装：

```
预估（GroupService.estimateRuleGroupCount）
  SELECT COUNT(DISTINCT entity_id) FROM ( <subQuery> )

正式（GroupTask.run）
  1 加载 Group + GroupRule
  2 自引用检测 / 被引用人群结果表存在性校验
  3 buildMetadataContext(expression)
  4 subQuery = RuleToSqlTranslator.translate(expression, context)
  5 DROP  tmp 表 → CREATE tmp 表
  6 INSERT INTO tmp SELECT DISTINCT entity_id FROM (subQuery)
  7 swapTables(result, tmp)        ← 原子交换
  8 DROP tmp（此时装的是旧数据）
  9 SELECT COUNT(*) FROM result → updateGroupCount 回写
```

「写临时表 + 原子交换」是圈选结果发布的关键：交换前所有读者看到的仍是上一版完整人群，不会出现「先 TRUNCATE 再慢慢 INSERT」造成的中间空窗。人群表 `profile_group_{id}` 因此成为整套 DSL 的**物化产物与复用单元**——`type=2` 规则引用的正是它。

### 5.5 裸 SQL 旁路

`type=sql` 不进 DSL，`GroupTask` 直接取 `sqlText` 当子查询。守卫在 `GroupService.create`：

```java
String[] forbidden = {"DROP ", "DELETE ", "ALTER ", "TRUNCATE ", "INSERT ", "UPDATE ", "CREATE "};
// 命中关键字 → 拒绝
String dryRunSql = "SELECT entity_id FROM (" + sqlText + ") LIMIT 0";
analysisEngineService.executeStatement(dryRunSql);   // 语法 + 输出列名校验
```

关键字黑名单带尾空格（避免误伤名为 `create_time` 的列）；`LIMIT 0` dry-run 既验语法，又强制子查询必须产出 `entity_id` 列——与 DSL 的 `AS entity_id` 契约对齐。它是「旁路」而非「替代」：灵活但不结构化、无法做血缘分析，所以 DSL 仍是主路径。

---

## 6. 可视化配置的投影与回显

`GroupRuleConfig.vue` 维护的是一个**扁平两层交互模型**，与后端 6 层 DSL 不同构：

```ts
interface GroupRule {                 // 单条规则（前端视角）
  rule_type: 'tag' | 'group' | 'event' | 'sequence'
  tag_id?; tag_data_type?; operator?; value?          // 标签
  group_id?; relation?                                // 群组（in / not_in）
  event_code?; happen_type?; time_range?; metric?     // 事件
  sequence_events?: SequenceEvent[]                   // 行为序列
}
interface RuleGroup {
  inner_logic: 'AND' | 'OR'   // 组内规则之间的逻辑 → 后端 RuleGroup.logic
  logic: 'AND' | 'OR'         // 与其他规则组的逻辑 → 后端 RuleExpression.logic
  rules: GroupRule[]
}
```

正向投影 `getGroupRule()`：

```js
{ type: 'rule',
  expression: {
    logic: groupsLogic.value,                          // 全局统一的组间逻辑
    rule_groups: ruleGroups.map(g => ({
      logic: g.inner_logic,
      rules: g.rules.map(convertToBackendRule) })) } }
```

`convertToBackendRule` 按 `rule_type` 分派，每条前端规则被展开成「一个 Rule + 一个 filter_expression + 一个 filter_group + 一个 filter」的四重单元素嵌套——因为后端要求 `Rule` 内部必须有 `RuleFilterExpression`，而 UI 在这一层不提供布尔组合能力。

- `tag`：`filter.type=1`，`op` 直接透传算子码（`mapOperatorToBackend` 即 `op || 'eq'`，不做符号转换），`value` 单值化为 `[String(value)]`
- `group`：`filter.type=2`，`relation` → `op='='/'!='`、`values=['是']`
- `event`：`Rule.type=3`，`filter_groups` 留空 + `event{event,measure,period}`
- `sequence`：`Rule.type=4`，只填 `events[]`

**回显是有损的**。`parseBackendRule` 对 tag/group 只读 `filter_expression.filter_groups[0].filters[0]`——即**只还原每层第一个元素**。因此通过 API 或批量脚本写入的多过滤器规则组，在编辑页打开时会被截断显示；保存一次即丢失其余条件。这是交互模型与权威 DSL 不同构的必然代价，也是「复杂规则建议只读预览 + 复制重建」的产品理由。

另外 `handleTagChange` 会在切换标签时清空 `operator`，`getTagOperators(dataType)` 按 `types` 过滤算子下拉——**算子与数据类型的合法性校验在前端就完成一轮**，与 3.1 的字典同源。

---

## 7. 校验与失败矩阵

DSL 合法性由四道闸门顺序把关，每道的失败代价与处理策略不同：

| 闸门 | 位置 | 检查内容 | 失败表现 |
|---|---|---|---|
| G1 提交结构 | 前端 `validate()` + Jackson 反序列化 | 至少一个规则组、字段类型 | 表单拦截 / 400 |
| G2 创建语义 | `GroupService.create` | 重名、SQL 旁路关键字与 dry-run | 抛业务异常，返回错误文案 |
| G3 预估 | `estimateGroupCount` → 翻译器 | 元数据可解析、算子合法、值非空 | 创建即失败（预估在落库前） |
| G4 执行 | `GroupTask.run` → 翻译器 | 规则表达式非空、自引用、引用表存在、type 已实现 | 任务实例失败，日志含翻译 SQL |

G3 提前到落库之前是关键设计：**用户提交规则时就会跑一次完整翻译 + 查询**，任何结构错误在创建阶段暴露，不会留下「人群建好了但永远跑不出来」的脏数据。

权限与审计：

- REST 侧敏感端点显式标注 `@RequiresPermission`：`group:edit`、`group:delete`、`group:execute`。
- 创建成功后自动 `resourceGrantService.grantOwner("09", groupId, ...)` 授予创建者 MANAGE 权限，并触发 `lineageService.refreshLineage(AssetType.GROUP, groupId)` 血缘采集——DSL 里的 `type=1/2` 引用是血缘边的来源。

---

## 8. 设计决策记录（ADR）

**ADR-1：固定层级而非通用表达式树**
- 决策：`Rule` 以下只允许两级过滤结构，不做递归。
- 理由：L4/L5 承担的是「同数据集谓词合并」的物理优化职责，与布尔表达力无关；把它开放成递归会让翻译器需要处理跨层混合布尔 + 跨表 JOIN 推导，收益不明确。
- 代价：回显有损（第 6 节）；无法表达 `(A∧B)∨(C∧D)` 之外的组合形态。

**ADR-2：集合运算（INTERSECT/UNION）而非 JOIN / GROUP BY HAVING**
- 备选：`SELECT id ... GROUP BY id HAVING cond1 AND cond2`，或按数据集推导 JOIN 键。
- 选择集合运算：跨数据集无需推导连接键，翻译器与元数据耦合最小，正确性最容易推理。
- 代价：SQL 长度与条件数成正比；依赖 `AS entity_id` 统一输出契约。

**ADR-3：模型先行、执行器后补（type=3/4 显式未实现）**
- `RuleEvent` / `RuleSequence` / `RuleMeasure` / `RuleTimePeriod` 全套模型已定义，前端已可配置，翻译器直接抛 `UnsupportedOperationException`。
- 理由：让「未实现」在运行期显式暴露，比静默返回错误人群安全；同时把 DSL 契约提前固化，避免未来实现时反推结构。
- 风险：配置页能配出跑不了的人群。当前唯一的兜底是 G3 预估闸门——预估同样会抛异常，用户至少不会创建成功。

**ADR-4：`name` 字段只服务展示，求值只认 `id`**
- `RuleFilter.name`、`RuleEvent.event.eventName`、`RuleMeasure.name` 都是冗余展示字段，翻译器一律不读。
- 收益：标签/事件改名不影响已有人群语义；代价：`name` 可能与真实名漂移，回显时需以 `id` 反查（前端 `getTagName`/`getGroupName` 正是这么做的）。

**ADR-5：`GroupRule` 做三合一信封而非三张表**
- `type` 判别 + 可选字段，让三种创建方式共用一条 `group_rule` 列与一套 CRUD。
- 代价：`GroupRule` 里存在互斥的空字段，校验逻辑散落在 `GroupService.create` / `estimateGroupCount` / `GroupTask` 三处按 `type` 分支。

---

## 9. 已知局限与 Roadmap

| 现状 | 影响 | 演进方向 |
|---|---|---|
| 事件规则（type=3）未实现 | 行为圈选只能配不能跑 | `translateEventRule`：按 `Event.datasetId` 定位明细表，`measure.type=count→count()` / `users→uniqExact(entity_id)`，`period` → 时间范围谓词，`measure.op + values` → `HAVING` |
| 行为序列（type=4）未实现 | 序列圈选不可用 | `translateSequenceRule`：ClickHouse `windowFunnel(window)(ts, cond1, cond2...)`，各步 `period` 提供窗口与条件 |
| 不支持 NOT / 差集 | 「排除某人群」只能靠 `relation=not_in`，但翻译器忽略 `op`（见 3.2） | 引入 `EXCEPT` 分支，或给 `RuleFilter` 增加 `negate` 布尔位 |
| 嵌套深度受限于固定层级 | 复杂布尔式无法表达 | 若确有需要，应扩展 `RuleFilterGroup` 支持嵌套并同步升级翻译器为递归下降 |
| `group_rule` 声明 `VARCHAR(500)` | 复杂规则截断风险 | 提升为 `TEXT` / `LONGTEXT` |
| 手工转义非参数化 | 防护依赖转义正确性 | 翻译器返回 `SQL + params` 二元组，迁移到参数绑定 |
| 前端回显只读首个 filter | 编辑页有损 | 交互模型升级为真正的递归编辑器 |
| 时间窗不是标签侧一等公民 | 「最近30天消费金额」只能把时间压进标签名 | 给 `RuleFilter` 增加可选 `period`，复用 `RuleTimePeriod` |

---

## 10. 踩坑复盘

**10.1 `type=2` 的 `not_in` 语义静默失效**
UI 允许选「不包含某人群」，`convertToBackendRule` 也确实写了 `op='!='`、`values=['是']`。但 `translateGroupRule` 只取 `filter.id` 拼 `SELECT DISTINCT entity_id FROM profile_group_x`，**完全不看 `op`**。结果：「不包含」和「包含」生成一模一样的 SQL，用户以为做了排除，实际人群被错误放大。这类「DSL 字段写了但执行器不消费」的静默失效最难发现，因为没有任何报错。建议：要么实现 `EXCEPT`，要么在翻译器里对 `op='!='` 显式抛未实现，而不是默默按 `=` 处理。同类问题也存在于 `RuleFilter.type=3`（事件属性）——注释里声明支持，翻译器里没有分支。

**10.2 同一个 `logic` 变量在两处复用**
`translateFilterGroup` 里同一个 `logic` 既当 WHERE 连接符、又当桶间集合连接符。目前所有产出路径（前端 `convertToBackendRule`、`GroupService` 侧组装）在这一层填的都是常量 `"AND"`，所以看不出问题。但如果放开 L5 的 OR，跨数据集场景会产生「`(表A WHERE a) UNION (表B WHERE b)`」这种**与用户直觉（同一行同时满足 a、b）不符**的结果。扩展前必须显式拆分这两个用途，或补一致性校验。这是「一个字段两种运算域」设计的固有陷阱。

**10.3 `support_ops` 是只写不读的僵尸字段**
全仓搜索 `support_ops` / `supportOps` 只有 4 处命中，全在 Java 侧写入与模型声明，前端与翻译器均不消费。它原本的设计意图应是「回显时告诉前端该标签支持哪些算子」，但前端实际是动态调 `/group/config/label` 按 `tag_data_type` 过滤算子的，两套机制并存。风险：新读者会以为它参与校验，扩展时误改它。建议要么接入使用、要么从 DSL 中删除。

**10.4 `happen_type`（做过 / 没做过）在 UI 有、DSL 无**
事件规则下拉提供 `done` / `not_done`，但 `GroupRule` 前端 interface 里的 `happen_type` **在 `convertToBackendRule` 的 `case 'event'` 中完全没有被使用**——选了「没做过」也会生成「做过」的规则。与 10.1 同属「UI 能力超出 DSL 表达力」的静默丢失，且更隐蔽（连落库字段都没有）。修复方向：`RuleEvent` 增加 `happenType` 字段，或复用 `measure.op` 的否定语义并让翻译器消费。

**10.5 `quote()` 一刀切带来的隐式转换**
`buildCondition` 里 `eq/gt/...` 全部走 `quote(value)`，数值标签最终生成 `amount > '1000'`。ClickHouse 能隐式转换、结果正确，但在 MergeTree 上这类字符串字面量比较对主键索引与分区裁剪不如数字字面量友好。这是「翻译器不理解数据类型」这一简洁性选择付出的性能代价，标签量大时会显现。修复需要把 `LabelMeta` 扩展出 `dataType` 字段供 `buildCondition` 判分支。

**10.6 `group_rule` 列长度与 Gson 静默丢字段**
建表声明 `VARCHAR(500)` 而 6 层 DSL 极易超宽：十条条件就能写到上千字符。MySQL 严格模式会报错、非严格模式**静默截断**，截断后的 JSON 反序列化直接失败，症状表现为「人群能建不能跑」。同理要警惕 `GsonTypeHandler`：Gson 对未知字段和缺失字段都宽容，DSL 新增字段而 Java 模型忘加，落库读回后该字段无声消失且无任何异常。因此**新增 DSL 字段必须同步改模型类**，并建议加一条「写入 JSON → 读回 → 再序列化」的等价性断言测试。

**10.7 Gson 与 Jackson 注解混用**
`Rule.events` 用的是 `@JsonProperty("events")`，而同类的 `Rule.filterExpression` 用 `@SerializedName("filter_expression")`。当前靠 Jackson 全局 `SNAKE_CASE` 策略碰巧对齐（`events` 本身无驼峰差异），一旦某个链路改用裸 Gson 做 REST 输出，`filterExpression` 会退回驼峰，导致「前端提交 JSON」与「后端返回 JSON」结构不一致，`parseBackendRule` 静默读到 `undefined`。规范做法：**同一模型内统一使用一种序列化器的注解**，或两个注解同时标注。

**10.8 `RuleTimePeriod.type` 的语义漂移**
字段注释写的是「快捷时间：今天/昨天/…/自定义」，暗示一个枚举序号；而前端 `convertToBackendRule` 硬编码 `type: 2` 并在注释里称「绝对时间」，同时 `unit:'day', amount:0`。两套语义（快捷时间序号 vs 绝对/相对时间标志）混用同一个 `int` 字段，且执行层尚未消费所以一直没暴露。实现事件规则翻译前，必须先把这个字段定义成显式枚举（如 `ABSOLUTE` / `RELATIVE` / `QUICK`），否则翻译器无法判断到底该用 `beginTimestamp` 还是 `unit + amount`。
