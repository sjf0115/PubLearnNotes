# 深入理解 Apache Calcite（三）：SqlParser 源码剖析 —— JavaCC、Parser.jj 与 SQL 方言扩展

> **本篇在总图中的位置**：① Parse 段深挖。SQL 文本 → SqlNode 语法树。
> **难度**：★★ 进阶 | **基准版本**：Calcite 1.42.0

---

## 1. 场景引入

两个真实需求把你逼到 Parser 层：

- 平台要支持 `SHOW TABLES LIKE 'ods_%'` 这类管理语法——标准 SQL 里没有，Calcite 默认 Parser 直接抛 `SqlParseException`；
- 你想给 SQL 加一个私有 hint 语法 `SELECT /*+ ROUTE(slave) */ ...` 的强结构化版本。

改还是不改？怎么改？改完怎么升级维护？——本篇把 Parser 的 internals 拆开，最后给出一套完整的自定义语法工程方法，以及一份"什么时候不该改语法"的决策清单。

## 2. SqlNode 家族：语法树的解剖学

Parse 的产物是一棵 `SqlNode` 树。核心家族（`org.apache.calcite.sql` 包）：

```
SqlNode (抽象基类: pos, getKind(), unparse(), accept(visitor))
├── SqlCall            —— 一切"操作符+操作数"结构
│   ├── SqlSelect      —— SELECT（特化：keywordList + selectList/from/where/groupBy...）
│   ├── SqlJoin        —— JOIN（left/right/joinType/condition）
│   ├── SqlBasicCall   —— 通用调用：a + b、f(x)、AND、AS、行构造...
│   ├── SqlOrderBy     —— 带 ORDER BY/LIMIT 的查询包装
│   └── SqlWith        —— WITH cte AS (...)
├── SqlIdentifier      —— 标识符（可多段：DEMO.ORDERS.AMOUNT，names 是列表）
├── SqlLiteral         —— 字面量（数值/字符/日期/NULL/布尔...）
├── SqlNodeList        —— 节点列表（selectList、GROUP BY 列表...）
└── SqlDynamicParam    —— 动态参数 ?
```

三个关键设计：

**（1）SqlKind 是"语法类别"的统一枚举。** `SqlNode.getKind()` 返回 `SqlKind.SELECT/JOIN/IDENTIFIER/PLUS/...`。遍历时按 Kind 分派比 instanceof 更稳（第 4/12 篇的校验器、第 14 篇的转换器都靠它）。注意 Kind 有归属分类：`SqlKind.AGGREGATE_FUNCTIONS`、`SqlKind.COMPARISON` 等 EnumSet 让"这是不是聚合函数"这类判断一行搞定。

**（2）SqlCall 的操作数分两栏。** `operandList`（位置操作数，如 `a+b` 的 a、b）与 `keywordList`（关键字槽位，如 SqlSelect 的 FROM/WHERE/GROUP BY）。SqlSelect 之所以特化成独立类，就因为 SELECT 的槽位太多且语义固定——`getSelectList()/getFrom()/getWhere()` 等访问器背后都是 keywordList 的固定下标。

**（3）一切皆 SqlOperator。** `SqlCall.getOperator()` 返回操作符对象：`+` 是 `SqlStdOperatorTable.PLUS`，JOIN 是 `SqlJoinOperator`。操作符携带名称、Kind、优先级、unparse 模板、（以及第 4 篇要用的）类型检查与推导策略。**语法与语义在 SqlOperator 上会师**——这也是"注册函数就能扩展'语法'"的原理。

动手看一眼（用第 2 篇工程）：

```java
SqlNode n = planner.parse("SELECT o.AMOUNT + 1 FROM DEMO.ORDERS o WHERE o.ID > 1000");
SqlSelect select = (SqlSelect) n;
SqlIdentifier col = (SqlIdentifier) ((SqlBasicCall) select.getSelectList().get(0)).operand(0);
System.out.println(col.names);      // [o, AMOUNT] —— 两段式，尚未绑定到真实表！
System.out.println(col.getKind());  // IDENTIFIER
```

注意 `col.names = [o, AMOUNT]`：**Parse 阶段标识符只是字符串列表**，`o` 是哪个表、AMOUNT 是第几列什么类型，一概不知。绑定是下一段 Validate 的事——这个边界感非常重要，第 11 篇血缘为什么必须 validate 之后才能做，根子就在这。

## 3. JavaCC 五分钟速成

Calcite 的解析器不是手写的，由 **JavaCC**（Java Compiler Compiler，经典的 LL(k) 解析器生成器）从语法描述文件生成。读懂 Parser.jj 只需要三个概念：

**（1）Token 定义**——词法规则：

```
TOKEN : { < SELECT: "SELECT" > | < FROM: "FROM" > }
TOKEN : { < IDENTIFIER: <LETTER> (<LETTER>|<DIGIT>)* > }
```

词法层把字符流切成 token 流。保留字在这里定义——**你新增关键字若与现有 IDENTIFIER 冲突，就在这里埋雷**（第 9 节坑 1）。

**（2）产生式**——语法规则，形如 BNF，内嵌 Java 动作代码：

```
SqlNode SqlSelect() :
{ SqlNodeList selectList; SqlNode from; ... }   // 声明区
{
  <SELECT> selectList = SelectList()
  [ <FROM> from = FromClause() ]                // [] 表示可选
  [ <WHERE> where = Expression() ]
  { return new SqlSelect(pos, ..., selectList, from, ...); }  // 动作：构造 SqlNode
}
```

**（3）LOOKAHEAD**——LL 解析器向前看几个 token 来消除分支二义性。`LOOKAHEAD(2)` 表示多看一个 token 再决定走哪条产生式。SQL 里大量 `(` 开头的分支（子查询 vs 行构造 vs 括号表达式）靠它区分。**LOOKAHEAD 不足是自定义语法最常见的错误来源**：解析器静默走错分支，报出莫名其妙的错。

## 4. 代码生成链路：模板 + 配置，而非直接维护 .jj

直接看 Calcite 仓库，你会发现 core 模块里**没有现成的 Parser.jj**，只有：

```
core/src/main/codegen/
├── templates/Parser.jj     ← 语法模板（含 FreeMarker 占位符）
├── config.fmpp             ← 默认配置：关键字表、产生式插入点、类名...
└── data/
    ├── default_config.fmpp
    └── Parser.jj 相关数据文件（关键字列表、非保留字列表、join 类型...）
```

构建时 Gradle 任务用 **FMPP（FreeMarker 文本预处理器）** 把 `config.fmpp` 的数据注入 `Parser.jj` 模板，产出完整的 `.jj`，再交给 JavaCC 生成 `org.apache.calcite.sql.parser.impl.SqlParserImpl`（两万余行，在 `build/javacc` 下，发布 jar 里是编译好的 class）。

**为什么不直接维护 .jj？** 因为 Calcite 要支持"一套语法骨架，多种方言配置"：

- 关键字哪些是保留字、哪些可作标识符（MySQL 和 Oracle 差异巨大）→ 配置数据；
- 方言额外产生式（如 calcite-server 的 DDL、babel 的多方言兼容）→ 模板的 `implementationFiles` / `statementParserMethods` 插入点；
- 生成的解析器类名/包名 → 配置项。

**这个机制对二次开发是重大利好：官方把"扩展点"设计进了模板**。calcite-server（DDL/DML）、calcite-babel（宽容方言）都是不动 core、只给自己一份 config.fmpp + 增量产生式文件生成的独立 Parser。我们照抄这个姿势。

链路全景：

```
你的 config.fmpp ──┐
你的 extra.jj 片段 ─┤→ FMPP 渲染 → 完整 Parser.jj → JavaCC → MyParserImpl.java → javac
core 的 Parser.jj 模板 ┘        (gradle 任务)      (gradle 任务)
```

## 5. 源码走读：一次 parse 的调用栈

`SqlParser` 是门面，真活在全在生成类里：

```java
// sql/SqlParser.java
public SqlNode parseQuery() throws SqlParseException {
  return parse(SqlParserImpl::parseSqlStmtEof);  // 委托给生成的 impl
}
```

`SqlParserImpl`（生成物）继承 `SqlAbstractParserImpl`（手写基类，提供 token 管理、位置换算、报错包装）。断点走一条 `SELECT a FROM t`：

```
SqlParser.parseQuery
└─ SqlParserImpl.parseSqlStmtEof
   └─ SqlStmtEof → OrderedQueryOrExpr → LeafQueryOrExpr → LeafQuery
      └─ SqlSelect                          ← SELECT 产生式
         ├─ SelectList → SelectItem → Expression → ...（a 走标识符分支）
         ├─ FromClause → TableRef → CompoundIdentifier（t）
         └─ new SqlSelect(pos, keywordList, selectList, from, ...)
```

两个值得注意的细节：

- **表达式解析是优先级驱动的**：`Expression → AndExpression → ... → UnaryExpression → PrimaryExpression`，每层对应一档优先级，`a + b * c` 的树形由产生式层级天然决定，不需要运行期算优先级。
- **SqlParserPos 全程跟踪**：每个节点记录行列号（含跨行区间）。报错信息 `Encountered "FROM" at line 1, column 12` 就来自这里。自定义语法时**务必把 pos 传对**，否则用户报错定位全乱（第 9 节坑 3）。

产物自检工具：`SqlNode.toSqlString(SqlDialect)` 反向输出 SQL（unparse）。**parse→unparse 往返一致性**是验证解析正确性的最廉价手段：

```java
SqlNode n = parser.parseQuery(sql);
String back = n.toSqlString(CalciteSqlDialect.DEFAULT).getSql();
// back 与 sql 语义应一致（格式/引号可能不同）；再 parse(back) 应得到同构树
```

第 14 篇方言转换会把这个"往返"升级为跨方言的生产工具，并讨论往返不等价的坑。

## 6. 实战：给 Calcite 加一个 SHOW TABLES 语法

目标：支持 `SHOW TABLES`（可选 `LIKE 'pattern'`），parse 产出自定义 `SqlShowTables` 节点。完整工程步骤如下（照抄 calcite-server 的构建姿势）。

### Step 1：自定义 SqlNode

```java
package com.example.calcite.parser;

import org.apache.calcite.sql.*;
import org.apache.calcite.sql.parser.SqlParserPos;
import org.apache.calcite.sql.util.SqlVisitor;
import org.apache.calcite.sql.validate.SqlValidator;
import org.apache.calcite.sql.validate.SqlValidatorScope;
import org.apache.calcite.util.Litmus;
import java.util.List;

public class SqlShowTables extends SqlCall {
  public static final SqlSpecialOperator OPERATOR =
      new SqlSpecialOperator("SHOW TABLES", SqlKind.OTHER_DDL);
  private final SqlCharStringLiteral likePattern;   // 可为 null

  public SqlShowTables(SqlParserPos pos, SqlCharStringLiteral likePattern) {
    super(pos);
    this.likePattern = likePattern;
  }
  @Override public SqlOperator getOperator() { return OPERATOR; }
  @Override public SqlKind getKind() { return SqlKind.OTHER_DDL; }
  @Override public List<SqlNode> getOperandList() {
    return likePattern == null ? java.util.Collections.emptyList()
        : java.util.Collections.singletonList(likePattern);
  }
  @Override public void unparse(SqlWriter writer, int leftPrec, int rightPrec) {
    writer.keyword("SHOW"); writer.keyword("TABLES");
    if (likePattern != null) { writer.keyword("LIKE"); likePattern.unparse(writer, 0, 0); }
  }
  @Override public void validate(SqlValidator validator, SqlValidatorScope scope) {
    // 管理语句无需关系校验；第4篇会解释 validate 分派机制
  }
}
```

### Step 2：增量语法片段

`src/main/codegen/includes/parserImpls.ftl`（FreeMarker 片段，会被插入模板的产生式区）：

```
SqlNode SqlShowTables() :
{
    SqlParserPos pos;
    SqlCharStringLiteral pattern = null;
}
{
    <SHOW> { pos = getPos(); } <TABLES>
    [ <LIKE> pattern = StringLiteral() ]
    {
        return new SqlShowTables(pos.plus(getPos()), pattern);
    }
}
```

### Step 3：自己的 config.fmpp

复制 core 的 `core/src/main/codegen/config.fmpp` 到自己工程，改三处：

```
data: {
  parser: {
    package: "com.example.calcite.parser.impl",
    class: "MyParserImpl",
    # 新增关键字（SHOW/TABLES 在默认配置已是非保留字，需提为保留或确认词法可达）
    keywords: [ "SHOW", "TABLES", "LIKE" ]
    # 把自定义产生式挂到"语句"分支
    statementParserMethods: [ "SqlShowTables()" ]
    implementationFiles: [ "parserImpls.ftl" ]
    ...其余照抄默认配置...
  }
}
```

### Step 4：Gradle 生成链（关键任务示意）

```groovy
// build.gradle 关键片段：fmpp 渲染 → javacc 编译 → 加入 sourceSets
configurations { fmpp }
dependencies {
  fmpp 'net.sourceforge.fmpp:fmpp:0.9.16'
  javacc 'net.java.dev.javacc:javacc:7.0.13'
}
// 1) 用 core 的模板 + 自己的 config 渲染出完整 Parser.jj（JavaExec 跑 fmpp.tools.CommandLine）
// 2) JavaExec 跑 javacc 生成 MyParserImpl.java 到 build/generated
// 3) sourceSets.main.java.srcDir 'build/generated/javacc'
```

完整可运行的 build.gradle 较长，此处不贴全量——**直接对照 calcite-server 模块的 build.gradle 抄**（它就是"模板+增量配置"生成链的官方完整范例：fmpp 任务、javacc 任务、sourceSets 接线一应俱全），把其中的包名/类名/implementationFiles 换成自己的即可。

### Step 5：接入与验证

```java
SqlParser.Config myConfig = SqlParser.config()
    .withParserFactory(MyParserImpl::new)     // 换上生成的解析器
    .withLex(Lex.MYSQL);
SqlParser parser = SqlParser.create("SHOW TABLES LIKE 'ods_%'", myConfig);
SqlNode node = parser.parseStmt();            // 注意 parseStmt 不是 parseQuery
System.out.println(node.getKind());           // OTHER_DDL
System.out.println(node.toSqlString(CalciteSqlDialect.DEFAULT)); // SHOW TABLES LIKE 'ods_%'
```

执行语义（真正列出 schema 里的表）不在 Parser 职责内：拿到 `SqlShowTables` 节点后，在你的网关层直接读 `SchemaPlus.getTableNames()` 返回结果即可——**这正是"语法扩展"与"语义实现"分离的工程姿势**。

## 7. 方言三件套：Lex / Quoting / Conformance

不改一行语法，仅靠配置就能改变解析行为——三个旋钮：

**Lex**（`org.apache.calcite.config.Lex`）：标识符策略打包预设（下表为 1.42.0 实测枚举属性值）：

| 预设 | 引用符（quoting） | 未引用标识符转（unquotedCasing） | 匹配大小写敏感 | 典型对应 |
|---|---|---|---|---|
| MYSQL | BACK_TICK（`` ` ``） | UNCHANGED | 否 | MySQL |
| ORACLE | DOUBLE_QUOTE（`"`） | TO_UPPER | 是 | Oracle |
| JAVA | BACK_TICK（`` ` ``） | UNCHANGED | 是 | Java 风格（区分大小写） |
| BIG_QUERY | BACK_TICK_BACKSLASH | UNCHANGED | 否 | BigQuery |

注意 **JAVA 预设的引用符是反引号而非双引号**（与直觉相反，实测 `Lex.JAVA.quoting == BACK_TICK`）；要双引号+大小写敏感的组合，用 `SqlParser.config().withQuoting(Quoting.DOUBLE_QUOTE).withCaseSensitive(true)` 自定义，别想当然套预设。

**Quoting / Casing / CaseSensitive**：Lex 只是这三项（加 charset/conformance）的打包，可用 `SqlParser.config().withQuoting(...).withUnquotedCasing(...).withCaseSensitive(...)` 逐项微调。

**Conformance**（`SqlConformanceEnum`）：**语法与语义宽容度**。DEFAULT/STRICT_2003/LENIENT/PRAGMATIC_2003/MYSQL_5/ORACLE_10... 控制诸如"GROUP BY 能否引用 SELECT 别名""ORDER BY 能否用序号""是否允许 MINUS 代替 EXCEPT"等上百个开关。同一 SQL：

```sql
SELECT amount AS a FROM orders GROUP BY a
```

`LENIENT` 下合法（MySQL 行为），`STRICT_2003` 下报错——差异发生在 validate（第 4 篇），但 Conformance 是 parse 配置的一部分，贯穿两阶段。**1.42.0 实测**：LENIENT 通过；STRICT_2003 抛 `CalciteContextException: At line 1, column 41: Column 'a' not found in any table`（报错位置精确到别名引用处——SqlParserPos 的价值）。

**实验建议**：用第 2 篇工程，同一条带别名 GROUP BY 的 SQL 换三种 conformance 跑 `planner.validate`，记录报错差异。这张"行为差异表"在方言迁移（第 14 篇）时价值千金。

## 8. 决策清单：什么时候不该改语法

改 Parser 的成本不在写产生式，而在**长期维护**：Calcite 每次升级，你的 Parser.jj 增量可能与上游模板冲突；生成链（fmpp/javacc 版本）也要跟着维护。所以先问三个替代方案：

| 需求形态 | 首选方案 | 成本 | 例 |
|---|---|---|---|
| 新函数/新操作符 | **注册 SqlOperator/UDF**（第 4 篇） | 低：不动语法，`f(x)` 天然可解析 | ST_DISTANCE(a,b)、MASK(col) |
| 新语句但可伪装成函数调用 | 表函数/过程调用语法借用 | 低 | `SELECT * FROM TABLE(show_tables('ods_%'))` |
| 语义级限制/改写 | validate 后遍历 SqlNode（第 4/12 篇） | 低 | 禁止 SELECT *、自动加过滤 |
| 真正的新语法结构 | **自定义 Parser（本篇姿势）** | 高：生成链+升级合并 | SHOW TABLES、私有 hint 子句 |
| 兼容多种既有方言 | **babel parser**（现成的，别自己攒） | 零 | 血缘平台解析 Hive/Spark/MySQL 混杂 SQL |

经验法则：**能落在"函数"形态的需求，永远不要动语法**。Flink 这么大体量的方言扩展，真正 fork Parser 的部分也只占其 SQL 扩展的一小块。

## 9. 坑与排查

1. **保留字冲突**：新关键字 `SHOW` 若同时还在 nonReservedKeywords 列表里，`SHOW` 作为列名的旧 SQL 会突然解析失败。决策：提为保留字（破坏兼容）还是靠 LOOKAHEAD 区分（`LOOKAHEAD(2) SqlShowTables() | SqlSelect()`）。生产建议后者+回归测试。
2. **LOOKAHEAD 不足走错分支**：症状是"报错位置莫名其妙"。调试法：给 JavaCC 开 `DEBUG_PARSER=true` 生成带 trace 的解析器，观察分支决策；或二分缩短 SQL 定位最小复现。
3. **pos 传错**：`new SqlShowTables(getPos(), ...)` 只记了尾 token 位置，报错区间跨不到句首。规范写法 `pos.plus(getPos())`（起始 pos 在首个关键字处捕获）。
4. **IDE 找不到生成类**：`MyParserImpl` 在 build 目录，需把 `build/generated/javacc` 标记为 generated sources root；千万别手改生成物——下次构建即被覆盖。
5. **parseQuery vs parseStmt**：`parseQuery` 只接受查询表达式，SHOW/DDL 类语句要用 `parseStmt`。自定义语句"parse 报 Encountered SHOW"先查这个。

## 10. 小结

1. SqlNode 是**纯语法树**：标识符只是字符串列表，一切调用统一为 SqlOperator + operandList/keywordList；
2. 解析器由 **Parser.jj 模板 + config.fmpp + FreeMarker + JavaCC** 生成，扩展点是官方设计好的——照 calcite-server 姿势做增量，不 fork 模板；
3. Lex/Quoting/Conformance 三旋钮不改语法即可适配大量方言差异；
4. 决策优先级：注册函数 > 借用函数语法 > validate 后改写 > 自定义 Parser > babel。

**验收自测**：

1. `SqlIdentifier("o","AMOUNT")` 在 parse 后与 validate 后有什么本质区别？哪个阶段才知道它是 ORDERS 表的第 3 列？
2. 你要支持 `MASK_PHONE(col)`，需要动 Parser.jj 吗？为什么？
3. 自定义 SHOW TABLES 后，`SELECT show FROM t`（show 作列名）解析失败了，给出两种修复思路及兼容性取舍。

**下一篇预告**：《SqlValidator 源码剖析》——语法树如何被"绑定语义"：Scope 找名字、Namespace 定行类型、deriveType 推类型，三大支柱一次讲透，顺带把 UDF 注册与企业 SQL 规范校验做出来。

---

*源码引用基于 calcite-1.42.0 tag：`sql/SqlParser.java`、`sql/SqlAbstractParserImpl.java`、`core/src/main/codegen/`。生成类 SqlParserImpl 以模板+配置为准，不直接阅读生成物。第 7 节 Lex 属性表与 Conformance 差异实验已实测验证；第 6 节自定义 Parser 实战为工程方法描述（生成链需 Gradle 环境，未在本系列验证环境实跑，落地时以 calcite-server 构建为准）。*
