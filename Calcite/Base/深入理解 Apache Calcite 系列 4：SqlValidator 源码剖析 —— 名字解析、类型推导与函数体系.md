# 深入理解 Apache Calcite（四）：SqlValidator 源码剖析 —— 名字解析、类型推导与函数体系

> **本篇在总图中的位置**：② Validate 段深挖。SqlNode（语法）→ SqlNode（语义绑定）。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0

---

## 1. 场景引入

第 3 篇结尾我们看到：parse 后的 `o.AMOUNT` 只是字符串列表 `["o","AMOUNT"]`。但下面这些判断，字符串是做不到的：

- `o.AMOUNT + 'abc'` 该不该报错？（类型检查）
- `SELECT *` 的 `*` 到底是哪些列？（展开）
- `GROUP BY a` 里的 `a` 是 SELECT 别名还是源表列？（作用域决议）
- `SUM(x)` 和自定义 `MY_SUM(x)` 谁合法？参数几个？返回什么类型？（函数决议）

这些全是 **Validate** 的活。生产上它更是两类场景的地基：第 11 篇列级血缘（必须先绑定语义才算得准）、第 12 篇安全网关的 L2 规范校验层。本篇拆开三大支柱，然后做两个实战：UDF 注册、企业 SQL 规范校验。

## 2. validate 前后：眼见为实

先用第 2 篇工程做个对比实验：

```java
Planner planner = Frameworks.getPlanner(config);
SqlNode parsed = planner.parse("SELECT * FROM ORDERS WHERE AMOUNT > 100");

// 实验1：* 展开了吗？——打印仍是 *（展开是惰性的，见下）
System.out.println(((SqlSelect) parsed).getSelectList());     // [*]

// 实验2：validateAndGetType 一步拿到"语义绑定后的树 + 输出行类型"
// （1.42.0 实测：Planner 接口没有 getValidator()，用这个方法）
Pair<SqlNode, RelDataType> vt = planner.validateAndGetType(parsed);
System.out.println(((SqlSelect) vt.left).getSelectList());    // [*] —— 仍是 *！
System.out.println(vt.right);
// 实测输出:
// RecordType(INTEGER ID, INTEGER USER_ID, INTEGER PRODUCT_ID,
//            DECIMAL(19, 0) AMOUNT, DATE ORDER_DATE, INTEGER TENANT_ID)
```

两个实测细节值得注意：

- **AMOUNT 的类型是 `DECIMAL(19, 0)` 而不是建表时声明的精度**——第 2 篇 `MemoryTable.getRowType` 用 `builder.add(name, SqlTypeName.DECIMAL)` 未指定精度/标度，类型工厂给了默认精度。要精确控制须用 `b.add(name, typeFactory.createSqlType(SqlTypeName.DECIMAL, 10, 2))`。**类型声明的精度会一路影响 validate 的 CAST 推导与执行期表示**，生产 Adapter 务必显式给精度。
- 若想要 validator 实例本身（如调 `getValidatedNodeType` 查任意子节点类型），须经 `SqlValidatorUtil.newValidator(...)` 自建或从 `PlannerImpl` 内部上下文取——门面 Planner 不直接暴露。

**关键认知：validate 的产物主要是"同一棵树 + 旁路语义表"。** SqlValidatorImpl 内部维护 `Map<SqlNode, RelDataType> nodeToTypeMap`、`Map<SqlNode, SqlValidatorScope> scopes`、`Map<SqlNode, SqlValidatorNamespace> namespaces`——语义信息记在这些 map 里。`*` 的展开发生在"询问行类型"时（Namespace 惰性展开），unparse 仍显示 `*`。

但树**并非完全不变**：第 2 篇现象 1 已实测到两处改写——标识符补全（`ORDERS`→`DEMO.ORDERS`）与隐式 CAST 插入（`>100`→`>CAST(100 AS DECIMAL(19,0))`）。所以准确的说法是：**形状大体不变、语义挂在 map 里、少数规范化改写会动树**。做 SqlNode 巡检（第 7 节方案二）时要意识到树里可能已有 CAST 包裹。

## 3. 三大支柱

### 3.1 Scope：名字在哪找（作用域链）

`SqlValidatorScope` 回答"这个标识符在当前位置指向谁"。家族：

```
SqlValidatorScope
├── EmptyScope            —— 根
├── CatalogScope          —— schema 级（找表名）
├── SelectScope           —— SELECT 的 FROM 范围（找列名/表别名）
├── JoinScope             —— JOIN 两侧
├── AggregatingScope      —— 带 GROUP BY 的 SELECT（聚合合法性检查）
├── OrderByScope          —— ORDER BY（可见 SELECT 别名！）
└── WithScope             —— CTE 可见性
```

`resolve` 沿作用域链查找。**SQL 那些"反直觉"的别名规则，答案全在 scope 结构里**：

```sql
SELECT amount AS a FROM orders
WHERE a > 100        -- 报错！WHERE 用 SelectScope 的 FROM 范围，看不到 SELECT 别名
ORDER BY a           -- OK！OrderByScope 把 selectList 别名纳入可见范围
GROUP BY a           -- 看 Conformance：LENIENT 允许（聚合 scope 特判），STRICT 拒绝
```

走读入口：`SqlValidatorImpl#resolve` → `scope.resolve(names, ...)` → `DelegatingScope.resolve` 逐级委托 → 命中后 `fullyQualify` 把 `o.AMOUNT` 补全为 `DEMO.ORDERS.AMOUNT`。**第 11 篇血缘提取时用的正是"fully-qualified 后的标识符"**。

### 3.2 Namespace：每个查询节点"是什么形状"

`SqlValidatorNamespace` 描述一个关系源的**行类型**：

- `TableNamespace`：表的 rowType（来自 Schema）；
- `SelectNamespace`：子查询/顶层 SELECT 的输出 rowType（selectList 推导+别名）；
- `JoinNamespace`：两侧 rowType 拼接（第 2 篇 `$9` 序号的来源！）；
- `SetopNamespace`：UNION 各分支类型统一后的 rowType；
- `WithItemNamespace`：CTE。

`*` 展开：`SelectNamespace.getRowType()` 遇到星号时向 FROM 的 namespace 要全部字段。**展开依赖元数据完整**——表缺列定义，`*` 就展不开（第 11 篇"哑元数据"必须给全 rowType 的原因）。

### 3.3 deriveType：表达式类型的递归推导

`SqlValidatorImpl#deriveType(scope, call)` 自底向上：

```
deriveType(o.AMOUNT + 1)
├── deriveType(o.AMOUNT)  → resolve 绑定列 → 从 Namespace rowType 取 DECIMAL(10,2)
├── deriveType(1)         → SqlLiteral → INTEGER
└── PLUS 操作符的返回类型推导: SqlReturnTypeInference
    → DECIMAL 加法精度规则（RelDataTypeSystem 的 decimal plus 推导）：
      整数位 = max(10-2, 1-0) + 1 = 9，标度 = max(2,0) = 2 → DECIMAL(11,2)
```

函数/操作符的类型逻辑挂在 SqlOperator 上，两个策略接口：

- `SqlOperandTypeChecker`：参数检查（个数、类型族）。`OperandTypes.NUMERIC_NUMERIC`、`OperandTypes.family(SqlTypeFamily...)`、`CompositeOperandTypeChecker` 组合；
- `SqlReturnTypeInference`：返回类型推导。`ReturnTypes.ARG0`（同第一参数）、`ReturnTypes.INTEGER`、自定义 lambda。

**函数从哪来？SqlOperatorTable 查找链**：

```
ChainedSqlOperatorTable
├── SqlStdOperatorTable      —— 标准操作符/函数（反射收集静态字段）
├── 自定义 ReflectiveSqlOperatorTable —— 你的 UDF 静态注册表
└── CatalogReader 提供的 schema 函数 —— SchemaPlus.add("F", function)
```

`SqlStdOperatorTable` 用反射把 `public static final SqlOperator` 字段自动收进表——所以注册标准风格 UDF 只需"写个静态字段"。查找按名称（受 caseSensitive 影响）收集所有同名候选，再按参数类型做**重载决议**（`SqlUtil.lookupOverloads`），选最特化匹配；歧义则报错。

### 3.4 隐式类型强制（TypeCoercion）

`'123' > 100` 为什么能过？validate 中 `TypeCoercionImpl` 在类型不匹配时尝试**插入隐式 CAST**（改写 SqlNode！这是 validate 会改树的少数场景之一）：字符串→数值、UNION 分支找公共类型、CASE 分支统一、IN 列表对齐。开关在 `SqlConformance#allowTypeCoercion`。

生产提示：迁移场景（第 14 篇）里隐式转换规则是方言差异重灾区——Hive 的字符串转数字宽容度与 Trino 完全不同，"validate 能过"不代表"目标引擎语义相同"。

## 4. 类型系统一页通

| 概念 | 类 | 说明 |
|---|---|---|
| SQL 类型枚举 | `SqlTypeName` | INTEGER/VARCHAR/DECIMAL/DATE/TIMESTAMP/ARRAY/MAP/ROW... |
| 类型实例 | `RelDataType` | 含精度/标度/可空性/charset；StructKind 区分 ROW 字段 |
| 类型工厂 | `RelDataTypeFactory`(Impl: SqlTypeFactoryImpl) | **类型要经工厂创建**（内部有 canonical 缓存），别 new |
| 行类型 | `RelDataType`(isStruct) | 表/查询输出的 RecordType |

Java ↔ SQL 内部表示映射（执行期约定，第 2 篇坑 3 的完整版，第 9 篇再展开）：

| SQL 类型 | Java 内部表示 | 备注 |
|---|---|---|
| DATE | `int` | epoch day |
| TIME | `int` | 当日毫秒 |
| TIMESTAMP | `long` | epoch millis |
| DECIMAL | `BigDecimal` | |
| VARCHAR/CHAR | `String` | |
| INTERVAL_DAY | `int`/`long` | 按月/按毫秒两族 |
| ARRAY/MAP/ROW | `List`/`Map`/`Object[]` | |

## 5. CatalogReader：元数据从 Schema 到 validator 的通路

```
SchemaPlus (你注册的表/函数/子schema)
   └─ CalciteSchema (包装, 含缓存)
        └─ CalciteCatalogReader (实现 SqlOperatorTable + 表解析)
             ├─ getTable(names) → CalciteSchema.getTable → 你的 Table.getRowType
             └─ getOperatorList(name) → schema 函数 + 内置表
```

validator 拿到的"世界"就是 CatalogReader。**它不碰真实数据**——只要 rowType，不需要一行记录。第 11 篇的"哑表 Schema"（只有结构没有数据）能撑起完整 validate，理论依据在此。

多 schema 路径解析顺序：`config.defaultSchema` + `schemaPaths`（Frameworks config 的 `sqlValidatorConfig` 可设多条搜索路径，类似 Oracle current_schema 列表）。

## 6. 实战 A：UDF 注册的三种姿势

### 姿势 1：反射函数（最常用，5 分钟上线）

```java
package com.example.calcite.udf;

public class MyFuncs {
  /** eval 方法名固定；参数/返回类型即 SQL 签名 */
  public static String maskPhone(String s) {
    return s == null ? null : s.replaceAll("(\\d{3})\\d{4}(\\d{4})", "$1****$2");
  }
  /** 重载：不同参数个数自动成为重载候选 */
  public static String maskPhone(String s, Integer keep) { /* ... */ return s; }
}

// 注册（第2篇 DemoSchema.create() 里加一行）：
demo.add("MASK_PHONE", ScalarFunctionImpl.create(MyFuncs.class, "maskPhone"));
```

查询 `SELECT MASK_PHONE('13812345678')` → `138****5678`。类型检查/推导由反射签名自动生成。**局限**：返回类型只能是固定 Java 类型映射；可变参数、依赖参数的返回类型（如 LPAD 的精度）做不了。

### 姿势 2：显式 SqlFunction（完全控制类型策略）

```java
public static final SqlFunction MY_LEFT = new SqlFunction(
    "MY_LEFT",
    SqlKind.OTHER_FUNCTION,
    ReturnTypes.ARG0_NULLABLE_VARYING,          // 返回类型=第一参数(可变长、可空)
    null,                                        // 操作数类型推断(可选)
    OperandTypes.family(SqlTypeFamily.CHARACTER, SqlTypeFamily.INTEGER),
    SqlFunctionCategory.STRING);
// 注册到自定义 operator table 或 schema
```

需要"返回类型随参数变"（如 CAST/窗口函数/自定义 JSON 函数）时写 `SqlReturnTypeInference` lambda：`callBinding -> typeFactory.createSqlType(...)`。第 12 篇脱敏函数、第 13 篇可上卷聚合标记都会用到显式注册。

### 姿势 3：表函数（简版）

`TableFunctionImpl.create(...)` 注册返回 `QueryableTable`/`ScannableTable` 的静态方法，SQL 写作 `SELECT * FROM TABLE(my_tf(x))`。第 3 篇决策清单里"SHOW TABLES 伪装成表函数"的替代方案即此。深入实现涉及参数绑定与运行时求值，第 6 篇 Adapter 体系后再回看更顺。

## 7. 实战 B：企业 SQL 规范校验（禁止 SELECT * / 必须带分区过滤）

两种实现位置，先给结论：**推荐方案二（validate 后遍历）**。

### 方案一：扩展 SqlValidatorImpl（侵入式）

覆写 `validateSelectList`，发现 `SqlIdentifier.isStar()` 抛自定义异常。优点：报错带精确 pos、与原生校验一体。缺点：SqlValidatorImpl 构造链复杂（要自己拼 operatorTable/catalogReader/typeFactory/conformance），且**升级易碎**——内部方法签名变动频繁。仅当你需要深度定制校验语义（如私有类型规则）才值得。

### 方案二：validate 后遍历 SqlNode（推荐）

```java
package com.example.calcite.guard;

import org.apache.calcite.sql.*;
import org.apache.calcite.sql.util.SqlBasicVisitor;

/** 规范：禁止 SELECT *；报错含位置 */
public class NoStarGuard extends SqlBasicVisitor<Void> {
  @Override public Void visit(SqlCall call) {
    if (call instanceof SqlSelect) {
      for (SqlNode item : ((SqlSelect) call).getSelectList()) {
        if (item instanceof SqlIdentifier && ((SqlIdentifier) item).isStar()) {
          throw new IllegalArgumentException(
              "禁止 SELECT *（规范 SEC-001），位置 " + item.getParserPosition());
        }
      }
    }
    return super.visit(call);   // 继续递归子查询/CTE
  }
}

// 使用：先 validate（保证 * 可被展开、语义正确），再巡检
SqlNode validated = planner.validate(planner.parse(sql));
validated.accept(new NoStarGuard());
```

要点：**先 validate 再巡检**——validate 帮你把语法糖归一（如 `t.*` 的形态）、把不合法 SQL 提前拦掉，巡检器只需面对"语义正确的规范树"。同理可写"必须带分区过滤"（检查 WHERE 里是否含分区列谓词——注意这需要知道分区列元数据，以及 OR/NOT 下的语义判断，朴素版查存在性，严格版要到 RelNode 层做谓词分析，第 12 篇 L3 会升级）。

这个 Guard 就是第 12 篇安全网关 L2 层的雏形。

## 8. 报错溯源：从异常栈到机制

| 报错 | 抛出点（1.42.0） | 机制 | 第一反应 |
|---|---|---|---|
| `Object 'X' not found within 'Y'` | SqlValidatorImpl#newValidationError → handleUnresolvedIdentifier | Scope/CatalogReader 找不到表 | 大小写/schema 路径（第 2 篇排查树） |
| `Column 'X' not found in any table` | 同上（列级） | SelectScope.resolve 失败 | 别名限定；validate 阶段而非 parse |
| `Column 'X' is ambiguous` | SqlValidatorImpl#resolve | 多源同名 | 加表别名 |
| `Cannot apply '+' to arguments of type ...` | SqlUtil#newSignatureError | OperandTypeChecker 拒绝且 coercion 失败 | 显式 CAST；查类型声明 |
| `No match found for function signature F(...)` | SqlUtil#lookupOverloads 空 | 重载决议无候选 | 函数没注册/参数类型族不符/大小写 |
| `Expression 'X' is not being grouped` | AggregatingScope | 非聚合列不在 GROUP BY | 加 GROUP BY 或聚合包裹 |

训练方法：故意构造每类错误，断点停在抛出点，看调用栈里 Scope/Namespace/deriveType 谁在场——**报错栈就是三大支柱的活体解剖图**。

## 9. 坑与排查

1. **重载决议优先级**：同名函数多候选时选"最特化"；反射注册的重载与显式注册混用易出歧义。规则：一个函数名尽量一套注册姿势。
2. **函数名大小写**：`caseSensitive=true` 时 `mask_phone` 找不到 `MASK_PHONE`。统一大写注册+Lex 配套。
3. **隐式转换的双刃**：validate 插入的 CAST 会改变树——做 SqlNode 巡检（方案二）时要意识到你看到的树可能已含 `CAST(...)` 包裹，模式匹配别只认裸列。
4. **validate 不是幂等黑盒**：对已 validate 的树重复 validate 一般安全，但 coercion 已插入的 CAST 不会再变；跨 planner 复用节点会因 scope map 丢失而报错——**节点与 validator 实例绑定**，别跨实例混用。
5. **`getValidatedNodeType` 只对"查询类"节点有效**：对 SqlInsert 等要取目标 namespace；第 11 篇处理 INSERT 时会踩到。

## 10. 小结

1. validate = 同一棵 SqlNode + 旁路语义表（nodeToTypeMap/scopes/namespaces）；`*` 展开是惰性的；
2. 三大支柱：**Scope 找名字、Namespace 定形状、deriveType 推类型**；SQL 别名/作用域怪规则都能在 Scope 家族里找到答案；
3. 函数体系 = SqlOperatorTable 查找链 + OperandTypeChecker/ReturnTypeInference；UDF 三姿势按控制力递增；
4. 企业规范校验推荐"validate 后 SqlNode 巡检"，侵入 Validator 仅用于深度定制；
5. CatalogReader 只要 rowType 不要数据——**无数据语义分析**的理论地基（第 11 篇）。

**验收自测**：

1. `WHERE a > 1` 看不到 SELECT 别名而 `ORDER BY a` 可以——用 Scope 家族解释，并指出对应类名。
2. 写一个返回类型"与第一参数相同但强制 NOT NULL"的 UDF，需要哪个策略接口？反射姿势能做到吗？
3. 为什么列级血缘不能在 parse 后的树上做？说出至少两个 validate 才具备的信息。

**下一篇预告**：《从 SQL 到关系代数》——全系列枢纽：RelNode/RexNode 双 IR 解剖、SqlToRelConverter 与子查询去关联走读，以及那个贯穿到安全网关的实战：RelShuttle 多租户自动过滤。

---

*源码引用基于 calcite-1.42.0：`sql/validate/SqlValidatorImpl.java`、`SqlValidatorScope.java`、`SqlValidatorNamespace.java`、`sql/fun/SqlUtil.java`、`sql/SqlStdOperatorTable.java`、`sql/validate/implicit/TypeCoercionImpl.java`、`prepare/CalciteCatalogReader.java`。第 2 节实验与 UDF 注册已实测运行通过。*
