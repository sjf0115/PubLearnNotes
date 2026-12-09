# 标签值字典（code ↔ name）技术方案

> 面向画像平台的标签取值「业务语义化」能力：数据永远存 `code`，展示与语义交互永远用 `name`。

## 一、需求分析

### 1.1 问题背景

很多枚举型标签的真实取值是**无语义的编码**，例如「安装渠道」标签在 ClickHouse 明细里存的是 `10001 / 10002 / 10003`。这带来两类长期痛点：

- **展示不可读**：标签分布、人群圈选结果、投递明细里全是裸码，业务方看不懂。
- **语义交互易错**：用户或 AI 用「华为应用市场」这类自然语言去圈选时，如果直接把它当作过滤值下发到 ClickHouse，会与库里真实存储的 `10001` 不匹配，**静默返回 0 人**——这是最难排查的一类问题。

### 1.2 目标与铁律

| 目标 | 说明 |
| --- | --- |
| 可读展示 | 分布 / 计划卡片 / 结果预览一律显示业务名 `name` |
| 可靠圈选 | 自然语言 `name` 能确定性反查回 `code` 再过滤 |
| 低维护成本 | 小枚举随手内联，公共枚举一处维护多处复用 |

由此确立一条贯穿全案的**铁律**：

> **存储层与查询条件永远使用 `code`；只有面向人（或面向 LLM 语义）的展示层才翻译成 `name`。**

### 1.3 关键约束（决定了架构形态）

分布数据来自 **ClickHouse**，而字典（code→name）维护在 **MySQL**。二者不在同一引擎，无法在一条 SQL 里 JOIN 翻译。因此翻译**只能发生在应用层**——这是本方案所有设计的出发点。

---

## 二、方案设计总览

### 2.1 混合映射模型（a + c）

我们同时支持两种映射来源，用标签上的 `code_source` 字段做**三态互斥**切换：

| `code_source` | 含义 | 映射数据存放位置 | 适用场景 |
| --- | --- | --- | --- |
| `0` | 无映射 | —— | 取值本身可读（如年龄、金额），直接展示 code |
| `1` | 标签内联 | `LabelConfig.value_mapping`（存在 `config` JSON 里） | 该标签独有的小枚举，随标签走，无需共享 |
| `2` | 共享码表 | `profile_meta_label_value_code`（按 `dict_type` 归组） | 渠道、性别等公共值域，一处维护多处引用 |

- **内联（1）** 解决"就三五个值、不想建码表"的轻量诉求；
- **共享码表（2）** 解决"同一套值域被 N 个标签引用"的复用与维护一致性。

二者互斥：一个标签要么内联、要么引用码表，避免歧义。

### 2.2 分层职责

```
展示/语义消费方                统一翻译入口                 存储
────────────────────────────────────────────────────────────────
标签分布(LabelService)   ┐                          ┌ 内联: config.value_mapping
计划卡片(GroupWorkflow)  ├─▶  LabelValueDictService  ├─▶  共享: profile_meta_label_value_code
AI 圈选(SlotResolver)    ┘    (缓存 + 分流 + 兜底)   ┘    (MySQL) / ClickHouse 明细(存 code)
```

`LabelValueDictService` 是**唯一**的 code↔name 翻译入口，所有消费方都经过它，保证行为一致、缓存集中、兜底统一。

---

## 三、数据模型设计

### 3.1 标签主表扩展（`profile_meta_label`）

在标签表上新增两个字段，与既有的 `config` 协同：

```sql
`code_source` INT NOT NULL DEFAULT 0
    COMMENT '标签值映射来源:0-无,1-标签内联(config.value_mapping),2-共享码表',
`dict_type`   VARCHAR(64) DEFAULT NULL
    COMMENT '共享码表类型码(code_source=2 时指向 profile_meta_dict_type.dict_type)',
`config`      TEXT NOT NULL
    COMMENT '标签计算规则,不同创建方式不同规则'
```

> `config` 之所以是 `TEXT` 而非 `VARCHAR(500)`，是为了容纳内联映射 JSON——详见末尾复盘。

对应 Java 模型 [Label](file:///Users/smartsi/学习/Code/profile-platform/profile-web/src/main/java/com/data/profile/web/model/Label.java) 增加 `codeSource` / `dictType`；内联映射挂在 [LabelConfig](file:///Users/smartsi/学习/Code/profile-platform/profile-web/src/main/java/com/data/profile/web/model/LabelConfig.java) 上：

```java
// 标签值内联映射(code_source=1)：code -> name，数组以保留展示顺序
@SerializedName("value_mapping")
private List<ValueItem> valueMapping;

public static class ValueItem {
    private String code;   // 值码，如 10001
    private String name;   // 业务名，如 华为应用市场
    private Integer sort;  // 展示排序
}
```

用**数组**而非 Map 承载，是为了保留业务希望的展示顺序（如渠道按占比或字典序）。

### 3.2 共享码空间注册表（`profile_meta_dict_type`）

承载"值域类型"本身的元信息，`dict_type` 是稳定英文/拼音码，`type_name` 是中文名：

```sql
CREATE TABLE IF NOT EXISTS `profile_meta_dict_type`(
    `dict_type` VARCHAR(64) NOT NULL COMMENT '码空间稳定标识, 如 app_channel',
    `type_name` VARCHAR(128) NOT NULL COMMENT '码空间中文名, 如 安装渠道',
    `remark`    VARCHAR(512) COMMENT '备注',
    ...
    UNIQUE (`dict_type`)
) COMMENT '画像-标签值码空间注册表';
```

设计要点：**用稳定的英文 `dict_type` 作为引用键，中文名可随意改而不影响标签绑定关系**。标签只认 `dict_type`，`type_name` 仅用于前端下拉展示。

### 3.3 值域码表明细（`profile_meta_label_value_code`）

```sql
CREATE TABLE IF NOT EXISTS `profile_meta_label_value_code`(
    `dict_type` VARCHAR(64) NOT NULL COMMENT '所属码空间',
    `code`      VARCHAR(128) NOT NULL COMMENT '值码, 如 10001',
    `name`      VARCHAR(255) NOT NULL COMMENT '业务名, 如 华为应用市场',
    `sort`      ... , `ext` ... , `is_valid` ... ,
    UNIQUE KEY `uk_type_code` (`dict_type`, `code`),
    KEY `idx_dict_type` (`dict_type`)
) COMMENT '画像-标签值域码表';
```

`(dict_type, code)` 唯一，保证一个值域内 code 不重复；`idx_dict_type` 支撑按类型整体读取。

---

## 四、核心实现逐段拆解

### 4.1 统一翻译入口：`LabelValueDictService`

这是全案的心脏，职责是：**按 `code_source` 分流加载 code→name 映射，带短 TTL 缓存，对外提供正查/反查/候选/失效四类能力。**

#### （1）分流加载 `loadCodeToName`

```java
private Map<String, String> loadCodeToName(String labelId) {
    Label label = labelMapper.selectByLabelId(labelId);
    if (label == null || label.getCodeSource() == null
            || label.getCodeSource() == CODE_SOURCE_NONE) {
        return Collections.emptyMap();               // code_source=0：无映射
    }
    Map<String, String> map = new LinkedHashMap<>(); // 保序
    if (label.getCodeSource() == CODE_SOURCE_INLINE) {
        LabelConfig config = label.getConfig();       // 内联：读 config.value_mapping
        ...
    } else if (label.getCodeSource() == CODE_SOURCE_DICT) {
        String dictType = label.getDictType();        // 共享：按 dict_type 读码表
        List<LabelValueCode> rows = labelValueCodeMapper.selectByDictType(dictType);
        ...
    }
    return map;
}
```

用 `LinkedHashMap` 保证与存储顺序一致（内联的数组顺序 / 码表的 `sort` 升序）。

#### （2）读缓存 `codeToNameMap`

```java
public Map<String, String> codeToNameMap(String labelId) {
    CacheEntry entry = cache.get(labelId);
    long now = System.currentTimeMillis();
    if (entry != null && entry.expireAt > now) {
        return entry.codeToName;                     // 命中且未过期
    }
    Map<String, String> map = loadCodeToName(labelId);
    cache.put(labelId, new CacheEntry(map, now + TTL_MILLIS)); // TTL 5 分钟
    return map;
}
```

缓存是 `ConcurrentHashMap<String, CacheEntry>`。之所以要有 TTL：字典可能在平台外被直接改库，5 分钟兜底能自然刷新；而平台内的正常变更则靠下面的**主动失效**保证即时。

#### （3）四类对外能力

| 方法 | 作用 | 兜底行为 |
| --- | --- | --- |
| `displayName(labelId, code)` | code→name 展示 | 未命中返回**原始 code** |
| `codeForName(labelId, nameOrCode)` | name→code 反查 | 先判是否本身就是 code；再按 name 忽略大小写反查；都不中返回 `null` |
| `optionsFor(labelId)` | 有序候选（下拉/AI 澄清用） | 无映射返回空列表 |
| `invalidate / invalidateAll` | 主动失效缓存 | —— |

`codeForName` 的**先判 code 再判 name**很关键：AI 可能直接给出合法 code，也可能给中文名，两条路径都要能落回正确 code，否则又会 0 人。

### 4.2 码表维护：`DictService` + `DictController`

[DictService](file:///Users/smartsi/学习/Code/profile-platform/profile-web/src/main/java/com/data/profile/web/service/DictService.java) 提供码空间与明细的 CRUD。核心是 `saveValues` 的**全量覆盖 + 缓存失效**：

```java
@Transactional(rollbackFor = Exception.class)
public void saveValues(String dictType, List<LabelValueCode> values) {
    labelValueCodeMapper.deleteByDictType(dictType);   // 先删
    ... // 清洗空 code、补 sort/is_valid 后 batchInsert（再插）
    labelValueDictService.invalidateAll();             // 整体失效缓存
}
```

- **先删后插**的全量覆盖，比 diff 更新更简单可靠，配合事务保证原子性；
- 保存后调用 `invalidateAll()`：因为一个 `dict_type` 可能被多个标签引用，精确定位"哪些 labelId 受影响"成本高，直接整体失效最简单可靠（下次读时按需重建）。
- `saveType` 只改中文名，**不影响 code→name 映射结果**，故无需失效。

[DictController](file:///Users/smartsi/学习/Code/profile-platform/profile-web/src/main/java/com/data/profile/web/controller/DictController.java) 暴露 REST：

```
GET  /dict/types                       码空间列表（下拉）
POST /dict/type                        保存码空间（新增/更新中文名备注）
GET  /dict/type/{dictType}/values      某码空间明细
POST /dict/type/{dictType}/values      全量保存明细
GET  /dict/label/{labelId}/options     某标签解析后的候选值（合并内联/共享结果）
```

最后这个 `/dict/label/{labelId}/options` 是给**圈选值下拉**用的：无论标签是内联还是共享，前端只管拿一份统一候选，屏蔽了 `code_source` 差异。

### 4.3 持久化与 JSON 类型处理

`config` 列存的是 JSON，通过 [LabelConfigHandler](file:///Users/smartsi/学习/Code/profile-platform/profile-web/src/main/java/com/data/profile/web/handler/LabelConfigHandler.java)（继承 Gson TypeHandler）与 `LabelConfig` 对象互转。项目采用**全局** `type-handlers-package` 注册，因此 `LabelMapper.xml` 里即使 `#{config,jdbcType=LONGVARCHAR}` 不显式写 typeHandler 也能正确序列化 `value_mapping`：

```xml
<result column="code_source" jdbcType="INTEGER" property="codeSource" />
<result column="dict_type"   jdbcType="VARCHAR" property="dictType" />
<result column="config" jdbcType="LONGVARCHAR"
        typeHandler="com.data.profile.web.handler.LabelConfigHandler"/>
```

`code_source` / `dict_type` 在 insert / update / where 条件里均做了 `<if test="... != null">` 动态列支持。

> 序列化约定：后端 HTTP 走 Jackson `SNAKE_CASE`，因此前端提交必须用 `code_source` / `dict_type` / `value_mapping`；而 `LabelConfig` 内部用 Gson + `@SerializedName("value_mapping")`。两套序列化各管各的边界，字段名对齐是易错点（见复盘）。

### 4.4 三大消费场景接入

#### 场景 A：标签分布读时翻译（`LabelService`）

分布统计来自 ClickHouse（存的是 code），在组装返回结果时逐项翻译：

```java
String code = value == null ? "-" : String.valueOf(value);
item.setValue(code);                                              // 原始 code 保留
item.setDisplayName(labelValueDictService.displayName(labelId, code)); // 展示名
```

`value` 与 `displayName` 同时下发：前端展示 `displayName`，需要回传条件时用 `value`。同时标签**编辑保存后**调用 `invalidate(labelId)`，保证下次分布读取用最新映射。

#### 场景 B：AI 圈选 name→code 反查（`SlotResolver`）

这是防止"静默 0 人"的关键一环。在把 LLM 抽取的过滤值 coerce 成实际下发值之前，先做反查：

```java
String valueForCoerce = v;
if (label.getCodeSource() != null
        && label.getCodeSource() != LabelValueDictService.CODE_SOURCE_NONE) {
    String code = labelValueDictService.codeForName(labelId, v);
    if (code == null) {                       // 既不是合法 code 也不是已知 name
        rc.invalid(path + ".values",
            "取值「" + v + "」不在标签「" + labelName + "」的可选值中，请从候选中选择",
            valueCandidates(labelId));         // 附可点候选，转为结构化澄清
        return null;
    }
    valueForCoerce = code;                     // 命中 → 用规范 code 继续
}
String coerced = coerceValue(valueForCoerce, dataType, rc, path + ".values");
```

设计哲学延续 SlotResolver 的一贯原则：**绝不在不确定时猜测下发，而是转成带候选的结构化澄清**。`valueCandidates` 直接复用 `optionsFor`（截断到 15 条），让用户点选正确的 name。

#### 场景 C：人群计划卡片展示名（`GroupWorkflowAgent`）

确定性执行前的计划预览，把条件值渲染为业务名，让审批人看懂：

```java
for (String v : values) {
    display.add(labelValueDictService.displayName(node.getLabelId(), v));
}
```

### 4.5 前端统一组件：`LabelValueMapping.vue`

三个标签创建页（数据集导入 / 文件上传 / 自定义）都需要配置值映射。为避免三份重复实现、保证交互统一，抽出共享组件 [LabelValueMapping.vue](file:///Users/smartsi/学习/Code/profile-platform/profile-ui/src/views/label/components/LabelValueMapping.vue)。

组件内部维护 `code_source / dict_type / value_mapping` 三态本地状态，通过 `defineExpose` 单向暴露两个方法给父组件（**刻意不用 v-model 双向绑定**，规避 watch 回环）：

```ts
// 提交时父组件读取归一化模型
const getModel = (): ValueMappingModel => {
  if (local.code_source === 1)
    return { code_source: 1,
      value_mapping: local.value_mapping.filter(r => r.code && r.name)
        .map((r, i) => ({ code: r.code, name: r.name, sort: i })) };
  if (local.code_source === 2)
    return { code_source: 2, dict_type: local.dict_type || undefined };
  return { code_source: 0 };
};
// 编辑回填
const setValue = (m?: ValueMappingModel | null) => { ... }
```

三页接入的**差异点**由 `allowInline` prop 控制：

| 页面 | `allowInline` | 原因 |
| --- | --- | --- |
| `create-datasource` | `true` | `config` 是对象，可安全并入 `value_mapping` |
| `create-upload` | `true` | `config` 是 `{physical_path, origin_path}` 对象，可并入 |
| `create-custom` | **`false`** | `config` 存的是**表达式字符串**，无处安放 `value_mapping`，故只开放共享码表 |

> 这是本方案一个重要边界：自定义标签的 `config` 语义与内联映射冲突，因此禁用内联、仅用共享码表（详见复盘）。

---

## 五、缓存与一致性策略

| 变更动作 | 失效范围 | 触发方 |
| --- | --- | --- |
| 标签编辑保存 | `invalidate(labelId)` 单点 | `LabelService.update` |
| 码空间明细保存 | `invalidateAll()` 整体 | `DictService.saveValues` |
| 码空间中文名/备注保存 | 不失效（不影响映射结果） | `DictService.saveType` |
| 平台外直接改库 | TTL 5 分钟自然兜底刷新 | `LabelValueDictService` |

一致性策略是"**主动失效为主、TTL 兜底为辅**"：平台内所有会改变 code→name 结果的写操作都主动失效；对平台外的旁路写入，靠短 TTL 收敛。

---

## 六、关键设计取舍

1. **翻译只在应用层**：受 ClickHouse / MySQL 跨引擎约束，无法 SQL JOIN 翻译，故集中于 `LabelValueDictService`。
2. **存储永远 code**：即便展示用 name，`value`（code）始终随结果下发，保证圈选/回传链路不被语义化污染。
3. **内联 vs 共享二选一**：`code_source` 三态互斥，避免同一标签映射来源歧义。
4. **`dict_type` 用稳定英文码**：中文名可变、引用关系不动。
5. **全量覆盖 + 整体失效**：码表保存用先删后插而非 diff，牺牲少量写性能换取实现简单与正确性。
6. **AI 反查失败转澄清**：宁可不下发、给用户候选，也不猜测导致 0 人静默错误。

---

## 七、踩坑与复盘（集中）

### 7.1 `config` 列 `VARCHAR(500)` 装不下内联映射
内联 `value_mapping` 存进 `config` JSON，粗算约 10 条映射（每条 code+中文 name）就会撑爆 500 字符。**解决**：`init.sql` 将 `config` 改为 `TEXT`；已建库需手动 `ALTER TABLE profile_meta_label MODIFY COLUMN config TEXT NOT NULL ...`。

### 7.2 自定义标签 `config` 是表达式字符串，不能塞 `value_mapping`
`create-custom` 的 `config` 存的是四则运算/规则**表达式字符串**（非对象），若并入 `value_mapping` 会破坏表达式解析。**解决**：组件对该页传 `:allow-inline="false"`，只保留共享码表；若要支持内联，需把自定义标签 `config` 从字符串重构为 `{expression, value_mapping}` 对象——属既有结构改造，单独评估。

### 7.3 两步向导 `v-if` 卸载导致映射丢失
`LabelValueMapping` 挂在向导第一步，进入第二步时若用 `v-if` 会卸载组件、`mappingRef` 变 null，提交时映射读不到。**解决**：第一步容器由 `v-if` 改为 `v-show` 保活。

### 7.4 前端 snake_case 与后端字段对齐
HTTP 走 Jackson `SNAKE_CASE`，前端提交必须 `code_source`/`dict_type`/`value_mapping`；组件 `getModel` 的 fallback 若缺字段会触发 TS 联合类型报错。**解决**：fallback 补全 `dict_type: undefined, value_mapping: undefined`。

### 7.5 AI 圈选"静默 0 人"
LLM 直接给中文名当过滤值下发，与库中 code 不匹配返回 0 人且无报错。**解决**：`SlotResolver` 在 coerce 前 `codeForName` 反查，命中转 code，未命中转结构化澄清并附候选。

### 7.6 缓存陈旧
码表被外部直接改库或标签编辑后展示未更新。**解决**：写操作主动失效 + TTL 5 分钟兜底（见第五章）。

### 附：同批关联修复（非值字典本体）
本功能联调期间还修复了两个群组预估问题：
- **空规则组**：前端 `getGroupRule()` 过滤掉 `rules` 为空的组，`validate()` 增加"至少一条规则"校验，避免后端 `规则组中没有规则`。
- **ClickHouse `NO_COMMON_TYPE`**：群组结果表 `entity_id` 为 String、标签实体字段可能为 Int64，`UNION/INTERSECT` 无公共超类型；`RuleToSqlTranslator` 对各分支 `entity_id` 统一 `toString(...)` 归一为 String。

---

## 八、上线操作（手动）

项目无 Flyway/Liquibase，`init.sql` 为手动脚本。

- **全新库**：直接执行更新后的 `init.sql`（已含 `code_source`/`dict_type`、`config TEXT`、两张码表）。
- **存量库**：
  ```sql
  ALTER TABLE profile_meta_label
      ADD COLUMN code_source INT NOT NULL DEFAULT 0 COMMENT '...',
      ADD COLUMN dict_type VARCHAR(64) DEFAULT NULL COMMENT '...',
      MODIFY COLUMN config TEXT NOT NULL COMMENT '...';
  -- 再执行 profile_meta_dict_type / profile_meta_label_value_code 的 CREATE TABLE
  ```
