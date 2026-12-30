# 深入理解 Apache Calcite（六）：Schema 与 Adapter 体系 —— 把任何数据源变成 SQL 表

> **本篇在总图中的位置**：⑤ Execute 的数据供给侧 + ④ Optimize 的下推目标。IR 之下，数据从哪来。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0 | **实战**：REST API Adapter + 三源联邦查询

---

## 1. 场景引入

第 2 篇的 `MemoryTable` 能跑，但你马上会问三个问题：

- 数据在 REST 接口后面，每次查询都要拉全量再过滤吗？能不能把 `WHERE id=1003` **推给接口**？
- 优化器怎么知道我的表有 4 行还是 4 亿行？（统计信息）
- JDBC 源明明自己能执行 JOIN，为什么 plan 里是 Calcite 在内存做 JOIN？（下推深度）

答案都在 **Schema/Table 抽象的分层设计** 里。本篇讲透四条实现路线，然后手写一个带谓词/投影/limit 下推的 REST Adapter，最后把内存表、REST 表、JDBC 表联邦成一条 SQL。

## 2. 四层抽象与注册机制

```
SchemaPlus（可写门面）
  └─ Schema（只读接口: getTable/getSubSchema/getFunctionNames）
       └─ Table（getRowType + 某种"可查询"能力）
            └─ 扫描/翻译/表达式 三种能力形态（见第3节）
```

- `Schema`：命名空间。`getTable(name)` 返回 Table，`getSubSchema` 嵌套，`getFunctionNames` 暴露 UDF；
- `SchemaPlus`：注册门面。`add(name, table)` / `add(name, new AbstractSchema())`（建子 schema，返回 SchemaPlus）/ `add(name, function)`（第 4 篇 UDF 注册处）。**注意没有 `addSubSchema(String)` 方法**（1.42.0 实测，老博客常见误传）；
- `Table`：**核心契约只有 `getRowType(typeFactory)`**——告诉 validator"我长什么形状"（第 4 篇 CatalogReader 只要这个）。数据怎么来，由你额外实现的接口决定。

两种装配方式：

**代码注册**（第 2 篇姿势）：`rootSchema.add("DEMO", new AbstractSchema()).add("ORDERS", table)`。

**model.json 声明式**（JDBC 姿势）：

```json
{
  "version": "1.0",
  "defaultSchema": "DEMO",
  "schemas": [
    { "name": "DEMO", "type": "custom",
      "factory": "com.example.calcite.DemoSchemaFactory",
      "operand": { "endpoint": "https://api.example.com" } },
    { "name": "MYSQL", "type": "jdbc",
      "jdbcUrl": "jdbc:mysql://host:3306/db", "jdbcUser": "u", "jdbcPassword": "p" }
  ]
}
```

`type=custom` 走 `SchemaFactory` SPI（实现 `create(SchemaPlus, Map operand, parent)`），这是**生产 Adapter 的标准交付形态**：用户只改 JSON，不碰代码。`jdbc:calcite:model=path/to/model.json` 加载。

## 3. 四条 Table 实现路线（能力阶梯）

**核心问题：优化器能"看见"你多少能力，就能把多少计算推给你。**

| 路线 | 接口 | 优化器可见能力 | 下推深度 | 适用 |
|---|---|---|---|---|
| ① 全扫 | `ScannableTable.scan(root)` | 只有 rowType | 无：全量拉回，Filter/Project 都在 Calcite 侧 | 小表/字典表/原型 |
| ② 谓词下推 | `FilterableTable.scan(root, List<RexNode>)` | rowType + 可接受谓词 | Filter：返回"可下推谓词"的**补集**（见下） | 支持条件查询的 API |
| ③ 谓词+投影 | `ProjectableFilterableTable.scan(root, filters, int[] projects)` | + 列裁剪 | Filter + Project | 列式源/宽表 API |
| ④ 完整翻译 | `TranslatableTable.toRel(ctx, tableName)` → 自定义 RelNode + Convention + 规则 | **任意算子**（Join/Agg/Sort 都可定义物理版） | 无上限：优化器按规则+代价决定推什么 | JDBC/ES/Druid 等"自己有查询能力"的源 |
| （旁路）表达式树 | `QueryableTable.asQueryable()` → linq4j Expression | 表达式级 | 由 linq4j 解释/编译 | 内存集合/嵌套数据，了解即可 |

**路线②的关键契约（新手必踩）**：`scan(root, filters)` 传入的 filters 是**优化器希望你处理的谓词列表（mutable！）**。你要把**自己能处理的从列表里 remove 掉**，剩下的 Calcite 会在上层再过滤一遍。所以：

- 全部 remove = 你保证精确处理了全部谓词（结果必须精确，否则多返回行=错误结果）；
- 不 remove = Calcite 兜底再过滤（你可以"宽松处理"，比如只做粗筛）——**这是安全网：拿不准就留在列表里**。

路线③同理多了 projects 数组（null=全列）。**limit 下推**：路线②③没有 limit 参数，但 `DataContext` 拿不到 LIMIT；真正的 limit/排序/聚合下推要走路线④（自定义 Sort/Agg 物理算子+规则）。JDBC adapter 正是路线④的教科书。

## 4. 两个参照系走读

### 4.1 JdbcSchema/JdbcTable（路线④教科书）

```
JdbcSchema（Schema实现）
  └─ getTable → JdbcTable（TranslatableTable）
       ├─ getRowType: 读 JDBC DatabaseMetaData（列名/类型映射 SqlTypeName）
       ├─ toRel → JdbcTableScan（Convention=JdbcConvention）
       └─ getStatistic: 可选行数估计
JdbcConvention 携带 SqlDialect（目标库方言）
优化规则（adapter/jdbc/rules/）:
  JdbcFilterRule   : LogicalFilter + JdbcTableScan → JdbcFilter（谓词进 SQL WHERE）
  JdbcProjectRule  : → JdbcProject（列裁剪进 SELECT）
  JdbcJoinRule     : 两侧同 JdbcConvention 才可合并 → JdbcJoin（JOIN 进源端！）
  JdbcAggregateRule/ JdbcSortRule ...
执行: JdbcRelImplementor 把 Jdbc 物理树 unparse 成一条目标方言 SQL（RelToSqlConverter + SqlDialect），
     经 JDBC 执行，结果流回 Calcite。
```

三个值得抄的设计：

1. **Convention 携带方言对象**：`JdbcConvention.of(dialect, expression, name)`——同库同方言的算子才允许合并下推（`JdbcJoinRule` 检查两侧 convention 的 dataSource 相同），**跨库 JOIN 自动留在 Calcite 侧**。这就是"联邦查询哪部分在源端算"的决策机制；
2. **SqlDialect 处理方言差异**：引号/函数名/类型转换/LIMIT 语法（第 14 篇主角）；
3. **谓词翻译白名单**：不是所有 RexCall 都能翻译成目标 SQL（如 Calcite 特有函数），翻译失败则不下推——**宁可少推，不可错推**（第 8 节坑 1）。

### 4.2 csv adapter（路线①极简教材）

`CsvTable` 实现 `ScannableTable`（新版走 TranslatableTable+EnumerableTableScan，原理相同）：getRowType 从 CSV 头推断类型，scan 逐行解析返回 `Enumerable<Object[]>`。**几十行撑起一个数据源**——写 Adapter 的心理门槛应该被它打掉。`CsvSchemaFactory` 则是 model.json `type=custom` 的最小范例（扫描目录、按文件名建表）。

## 5. 统计信息：喂给 CBO 的第一口粮

```java
@Override public Statistic getStatistic() {
  // 1.42.0 实测签名：of(double rowCount, List<ImmutableBitSet> uniqueKeys)
  return Statistics.of(
      4_000_000d,                       // rowCount
      ImmutableList.of());              // uniqueKeys（无唯一键声明）
  // 另有 of(rowCount, keys, List<RelCollation>) 与
  // of(Double, keys, List<RelReferentialConstraint>, List<RelCollation>) 重载
}
```

通路：`Table.getStatistic` → `RelMdRowCount`（经 RelMetadataQuery）→ VolcanoPlanner 代价估算 → join 顺序/算法选择。**不实现会怎样**：默认 rowCount=100（`RelMdRowCount` 对未知 scan 的兜底），优化器把你的大表当小表，join 顺序可能灾难（第 8 篇实验、第 10 篇事故复盘）。**生产 Adapter 至少给 rowCount**；列级 NDV/min/max 更高级的统计走自定义 MetadataProvider（第 8 篇）。

## 6. 实战 A：REST API Adapter（路线③ + 下推白名单）

场景：订单服务提供 `GET /orders?user_id=&min_amount=&fields=&page_size=`，分页返回 JSON。把它变成 SQL 表 `API.ORDERS`。

### 6.1 设计决策

- 路线③ `ProjectableFilterableTable`：支持列裁剪（fields 参数）+ 谓词下推；
- **白名单**：只下推 `USER_ID = 常量`、`AMOUNT >= 常量`（接口支持的两个参数）；其余谓词（如 `AMOUNT < x`、OR、函数包裹）**留在 filters 列表** 让 Calcite 兜底；
- 分页拉全量：接口无"返回全部"能力时循环翻页，**行数熔断** 防失控（生产清单第 7 节）；
- rowCount 估计：接口若返回 total 用之，否则给保守估计。

### 6.2 实现

```java
package com.example.calcite.rest;

import org.apache.calcite.DataContext;
import org.apache.calcite.linq4j.*;
import org.apache.calcite.rel.type.RelDataType;
import org.apache.calcite.rel.type.RelDataTypeFactory;
import org.apache.calcite.rex.*;
import org.apache.calcite.schema.ProjectableFilterableTable;
import org.apache.calcite.schema.Statistic;
import org.apache.calcite.schema.Statistics;
import org.apache.calcite.schema.impl.AbstractTable;
import org.apache.calcite.sql.fun.SqlStdOperatorTable;
import org.apache.calcite.sql.type.SqlTypeName;
import org.apache.calcite.util.ImmutableBitSet;

import java.util.*;

public class RestOrdersTable extends AbstractTable
    implements ProjectableFilterableTable {

  private final RestClient client;   // 你的 HTTP 封装（Jackson 解析 JSON → Object[]）
  private static final String[] COLS = {"ID","USER_ID","PRODUCT_ID","AMOUNT","ORDER_DATE","TENANT_ID"};
  private static final SqlTypeName[] TYPES = {
      SqlTypeName.INTEGER, SqlTypeName.INTEGER, SqlTypeName.INTEGER,
      SqlTypeName.DECIMAL, SqlTypeName.DATE, SqlTypeName.INTEGER};

  public RestOrdersTable(RestClient client) { this.client = client; }

  @Override public RelDataType getRowType(RelDataTypeFactory tf) {
    RelDataTypeFactory.Builder b = tf.builder();
    for (int i = 0; i < COLS.length; i++) b.add(COLS[i], TYPES[i]);
    return b.build();
  }

  @Override public Statistic getStatistic() {
    return Statistics.of(client.estimatedTotal(), ImmutableList.of());
  }

  @Override public Enumerable<Object[]> scan(DataContext root,
      List<RexNode> filters, int[] projects) {
    // ── 1. 谓词下推白名单：能翻译的 remove，不能的留给 Calcite ──
    Integer userIdEq = null;
    java.math.BigDecimal amountGe = null;
    Iterator<RexNode> it = filters.iterator();
    while (it.hasNext()) {
      RexNode f = it.next();
      if (!(f instanceof RexCall)) continue;
      RexCall call = (RexCall) f;
      // 只认 "列 op 常量" 形态（列在左；RexUtil 已把常量规范到右侧的场景需双向判断，此处从简）
      if (call.getOperands().size() != 2) continue;
      RexNode l = call.getOperands().get(0), r = call.getOperands().get(1);
      if (!(l instanceof RexInputRef) || !(r instanceof RexLiteral)) continue;
      int idx = ((RexInputRef) l).getIndex();
      RexLiteral lit = (RexLiteral) r;
      if (call.getOperator() == SqlStdOperatorTable.EQUALS && idx == 1) {
        userIdEq = ((Number) lit.getValue()).intValue();
        it.remove();                              // 接口精确支持 → 移除
      } else if (call.getOperator() == SqlStdOperatorTable.GREATER_THAN_OR_EQUAL
                 && idx == 3) {
        amountGe = (java.math.BigDecimal) lit.getValue();
        it.remove();
      }
      // 其余形态不动 → Calcite 上层兜底过滤（安全网）
    }

    // ── 2. 投影下推 ──
    final int[] proj = projects;   // null = 全列
    final Integer uid = userIdEq;
    final java.math.BigDecimal ge = amountGe;

    // ── 3. 拉数（分页循环 + 熔断），惰性执行 ──
    return new AbstractEnumerable<Object[]>() {
      @Override public Enumerator<Object[]> enumerator() {
        List<Object[]> all = client.fetchOrders(uid, ge,
            proj == null ? null : namesOf(proj), 100_000 /*行数熔断*/);
        if (proj != null) {
          List<Object[]> cut = new ArrayList<>(all.size());
          for (Object[] row : all) {
            Object[] r2 = new Object[proj.length];
            for (int i = 0; i < proj.length; i++) r2[i] = row[proj[i]];
            cut.add(r2);
          }
          all = cut;
        }
        return Linq4j.enumerator(all);
      }
    };
  }

  private String[] namesOf(int[] proj) {
    String[] n = new String[proj.length];
    for (int i = 0; i < proj.length; i++) n[i] = COLS[proj[i]];
    return n;
  }
}
```

注册：`root.add("API", new AbstractSchema()).add("ORDERS", new RestOrdersTable(client))`。

### 6.3 验证下推（explain 实证）

```sql
SELECT ID, AMOUNT FROM API.ORDERS WHERE USER_ID = 1 AND AMOUNT >= 100 AND TENANT_ID = 100
```

看物理 plan：`EnumerableTableScan(table=[[API, ORDERS]])` 的 digest/attributes 中应体现 filters/projects 已传入（`EnumerableTableScan` 对 ProjectableFilterableTable 会在执行期把上层 Filter/Project 残余传回 scan——注意：**路线②③的下推发生在"执行期参数传递"，plan 文本上 Filter 可能仍在**，用日志/HTTP 抓包确认实际请求参数是最终裁判）。断言方式：

- RestClient 记录收到的请求参数：`user_id=1&min_amount=100&fields=ID,AMOUNT` ✔
- `TENANT_ID=100` 未出现在请求里、但结果正确（Calcite 兜底过滤）✔

**这就是白名单契约的价值：接口能力边界清晰，语义正确性由框架兜底。**

### 6.4 升级预告

要把 JOIN/AGG 也推给 REST 侧（如果接口支持）？路线③到顶了——第 8 篇把它升级为路线④：自定义 `RestConvention` + `RestTableScan` + 下推规则集 + `computeSelfCost`，让 Volcano 按代价决定下推深度。

## 7. 实战 B：三源联邦查询

装配：`DEMO`（内存，第 2 篇）+ `API`（REST，本篇）+ `MYSQL`（JdbcSchema，model.json 或代码 `JdbcSchema.create(root, "MYSQL", dataSource, null, null)`）。

```sql
SELECT u.REGION, SUM(o.AMOUNT) AS TOTAL
FROM DEMO.USERS u
JOIN API.ORDERS o   ON o.USER_ID = u.ID
JOIN MYSQL.PRODUCTS p ON p.ID = o.PRODUCT_ID
WHERE o.AMOUNT > 100
GROUP BY u.REGION
```

plan 形态（Volcano + Jdbc 规则 + Enumerable 规则）：

```
EnumerableAggregate(group=[{REGION}], TOTAL=[SUM(...)])
  EnumerableHashJoin(condition=[...], joinType=[inner])     ← 跨源汇合点：Calcite 内存
    EnumerableHashJoin(...)                                  ← USERS(内存) ⨝ ORDERS(REST)
      EnumerableTableScan(DEMO.USERS)
      EnumerableTableScan(API.ORDERS)      ← REST 侧已按白名单过滤
    JdbcTableScan(MYSQL.PRODUCTS)          ← 或 JdbcProject/Filter：MySQL 侧裁剪+过滤
```

**数据汇合位置读法**：`Jdbc*` 算子=源端执行；`Enumerable*`=Calcite 进程内执行。两个不同 JdbcConvention（不同库）之间的 Join 不会被 JdbcJoinRule 合并——自动留在 Enumerable 层。**跨源 JOIN 的内存边界=汇合点两侧的行数**，这是第 10 篇容量模型的核心。

执行验证：三源各造少量数据，跑通并核对结果；观察 MySQL 侧实际收到的 SQL（打开 JdbcSchema 日志或数据库 general log）确认下推。

## 8. 生产清单与坑

**生产清单**：

1. 连接管理：JDBC 用连接池（DataSource 传入 JdbcSchema）；REST client 设超时/重试/熔断；
2. **下推白名单文档化**：每个 Adapter 明确"可下推算子/函数清单"，测试覆盖"不可下推形态兜底正确"；
3. 行数熔断与超时：scan 内部限流（本篇 100_000），DataContext 取消标志检查（第 9/10 篇）；
4. Schema 缓存与刷新：JdbcSchema 元数据有缓存，表结构变更后需重建 schema 或清缓存；REST 表结构变更走配置热更；
5. 凭据：model.json 不落明文密码，SchemaFactory operand 支持环境变量/密钥服务引用；
6. 类型映射表评审：源类型→SqlTypeName→Java 内部表示三段都要对（第 4 篇映射表）。

**坑与排查**：

1. **下推语义错译（最危险）**：源端 `=` 对 NULL/大小写/尾空格的行为与 SQL 标准不同（如 MySQL utf8mb4_general_ci 的 `'a'='A'` 为真）。remove 了谓词=承诺精确语义——**collation 敏感的谓词不要下推**，留兜底。结果不一致事故的第一排查点。
2. **类型映射失真**：MySQL UNSIGNED BIGINT 超出 Java long；DECIMAL 精度丢失；TIMESTAMP 时区（JDBC 连接串 serverTimezone 与 DataContext timeZone 双重影响）。逐列核对三段映射。
3. **分页 vs LIMIT 语义**：REST 分页是"稳定排序下的窗口"，无排序保证时翻页可能重复/丢行——拉全量场景要求接口提供稳定游标。
4. **filters 列表忘了 remove 或全 remove**：忘 remove=性能损失（重复过滤，结果仍对）；错 remove=**结果错误**。测试断言"下推后结果 == 不下推结果"是黄金用例。
5. **Enumerable 惰性陷阱**：scan 返回的 Enumerable 每次 enumerate 都会重新拉数；同一 scan 被多次枚举（如 nested loop join 内侧）=重复 HTTP 调用。生产 Adapter 考虑物化缓存或升级为路线④让优化器选 hash join。

## 9. 小结

1. Table 契约核心只有 rowType；**数据能力由附加接口声明，优化器按声明下推**；
2. 四条路线能力阶梯：Scannable→Filterable→ProjectableFilterable→Translatable+Convention；filters 列表的 remove 契约是安全网；
3. JdbcSchema 是路线④教科书：Convention 携带方言、同库才合并下推、SqlDialect 翻译、白名单防错推；
4. 统计信息至少给 rowCount，否则 CBO 把你的大表当 100 行小表；
5. 联邦 plan 读法：物理算子的 Convention 前缀=执行位置；跨源汇合点是内存边界。

**验收自测**：

1. `FilterableTable.scan` 的 filters 列表你 remove 了一半，另一半谁处理？如果你 remove 了一个你其实处理不精确的谓词，后果是什么？
2. 两个不同 MySQL 库的表 JOIN，JdbcJoinRule 会把它推到源端吗？为什么？plan 里如何看出汇合位置？
3. 你的 REST 表不实现 getStatistic，Volcano 会按多少行估算？可能导致什么 plan 事故？

**下一篇预告**：《规则驱动优化》——下推不是魔法是规则：RelOptRule 的 operand 匹配、HepPlanner 的 DAG 与 fixpoint，以及手写分区裁剪规则 + "规则为什么不触发"排查清单。

---

*源码引用基于 calcite-1.42.0：`schema/`（Schema/Table/ScannableTable/FilterableTable/ProjectableFilterableTable/TranslatableTable/Statistic）、`adapter/jdbc/`（JdbcSchema/JdbcTable/JdbcConvention/rules/）、`adapter/csv/`、`rel/metadata/RelMdRowCount.java`。Statistics.of 签名、SchemaPlus.add 注册方式、默认 rowCount=100 兜底均已实测核对；REST Adapter 端到端依赖真实 HTTP 服务，本篇未实跑。*
