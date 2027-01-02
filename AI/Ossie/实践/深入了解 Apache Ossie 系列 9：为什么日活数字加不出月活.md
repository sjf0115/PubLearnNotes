---
sourceUrl: "https://www.dremio.com/blog/monthly-active-users-in-apache-ossie-why-daily-counts-fail/"
sourceTitle: "Monthly Active Users in Apache Ossie: Why Daily Counts Fail"
sourceAuthor: "Alex Merced (Dremio Blog)"
publishedAt: "2026-12-28"
translated: true
---

# Apache Ossie 与月活跃用户：为什么日活数字加不出月活

周一有 2 个活跃用户，周二也有 2 个。这个月到底有多少人用过产品？只凭这两个数字，从 2 到 4 的每个答案你都能"圆"得过去。你必须知道**谁回来了**。

在信任任何月活跃用户图表之前，我会用这个问题去考验一次 Apache Ossie 导入。一个完全正确的 distinct 计数，在工具之间搬运之后照样可能得出错误的月度数字——只要仪表盘把每日结果加了起来。五行数据，就能告诉你仪表盘到底做了哪种计算。

## 五条事件、四个用户日、三个人

本例中，"活跃用户"定义为：在某个 UTC 日历周期内打开过应用的、已登录的去重用户。一个人一天可以打开多次。我们已把事件时间戳换算成 UTC 日期，每行记录一次打开。请用一个支持 `VALUES` 和日期字面量的临时数据库。

```sql
CREATE TABLE app_opens AS
SELECT * FROM (VALUES
  (1, DATE '2026-12-07', 'A'),
  (2, DATE '2026-12-07', 'A'),
  (3, DATE '2026-12-07', 'B'),
  (4, DATE '2026-12-08', 'B'),
  (5, DATE '2026-12-08', 'C')
) AS t(event_id, activity_date, user_id);
```

```mermaid
graph LR
    A["12 月 7 日<br/>A A 和 B"] --> B["12 月 8 日<br/>B 和 C"] --> C["十二月并集<br/>A B 和 C"]
```

*图 1：先读标识符，再谈计数*

用户 A 考验你会不会去掉**日内**重复；用户 B 考验你会不会去掉**跨日**重复；用户 C 只出现一次。如果你把 B 的第二次访问省掉，日计数相加就"碰巧"等于月计数了。若有人想精简夹具，这条记录正是我要留下的。

## 趁 user ID 还在，把指标定义好

以下示例使用下文链接的未发布 Apache Ossie（孵化中）`0.3.0.dev0` 规范。数据集暴露日期和标识符；指标在查询所请求的分组内对**去重用户**计数。我会取一个通用名字，比如 `active_users`，让同一个表达式既能答日的问题也能答月的问题。

```yaml
version: 0.3.0.dev0
name: engagement
datasets:
  - name: opens
    source: app_opens
    fields:
      - name: activity_date
        expression: {sql: activity_date}
      - name: user_id
        expression: {sql: user_id}
    metrics:
      - name: active_users
        expression: {sql: "COUNT(DISTINCT user_id)"}
```

```mermaid
graph LR
    A["事件行<br/>携带 user ID"] --> B["按天输出<br/>只剩一个计数"] --> C["月度查询<br/>需要跨日的身份信息"]
```

*图 2：盯住聚合之后还剩下什么*

让消费工具给出"按天的活跃用户"。然后去掉按天分组，要十二月的总数。下面两段 SQL 给你可对照的参考答案；你也可以在 Dremio 里对含这五条记录的临时表直接跑。

```sql
SELECT activity_date, COUNT(DISTINCT user_id) AS daily_users
FROM app_opens
GROUP BY activity_date
ORDER BY activity_date;
```
```sql
SELECT COUNT(DISTINCT user_id) AS december_users
FROM app_opens
WHERE activity_date >= DATE '2026-12-01'
  AND activity_date < DATE '2027-01-01';
```

## 为什么仪表盘显示 4？

按天结果是 2 和 2，月度查询返回 3。如果总数显示 4，去检查生成的 SQL——看它是不是把每日值做了外层求和。用这条查询，你可以在十二月夹具上精确复现这个错误。

```sql
WITH daily AS (
  SELECT activity_date, COUNT(DISTINCT user_id) AS people
  FROM app_opens
  GROUP BY activity_date
)
SELECT SUM(people) AS active_user_days FROM daily;
```

```mermaid
graph LR
    A["应用打开次数<br/>5 个事件"] --> B["活跃用户日<br/>4 个日内成员关系"] --> C["月度用户<br/>3 个不同的人"]
```

*图 3：三个都对的总数，回答的是三个不同的问题*

当你想要的确实是"用户日"时，4 是个有用的数字。除以 3，得到观测月份里每个活跃用户约 1.33 个活跃日。给这个数字一个**专属名字**，能防止一个参与度计算悄悄溜进受众报表。

## 能用更小的表加速吗？

保持"一个活动日期 × 一个用户"一行。对本夹具，你可以丢掉 A 在 12 月 7 日的第二次打开，两个 distinct 计数问题照样能答。如果你还需要按设备下钻，请在丢弃维度**之前**决定设备是否属于要保留的粒度——把移动端和桌面端的 distinct 计数相加，会在"两端都用"的用户身上制造同一个问题。

```sql
WITH user_days AS (
  SELECT DISTINCT activity_date, user_id FROM app_opens
)
SELECT COUNT(*) AS user_days, COUNT(DISTINCT user_id) AS people
FROM user_days;
```

```mermaid
graph LR
    A["一行一用户日<br/>保留 4 行"] --> B["一行一天<br/>丢失回访者身份"] --> C["月度对照<br/>预期 3 个用户"]
```

*图 4：选一个可复用的汇总粒度*

如果你手里只剩每日计数，想重建精确的月度受众就需要更多信息了。你可以把成员关系保留在受保护的数据集里，或者在业务接受近似、且引擎支持时改用**可合并的草图**（mergeable sketch）。精度和合并操作请分开记录。每天只留一个标量估计，你就永远没办法识别出那些共享用户。

## 批准这张图之前，我会先做两处改动

把 B 的第二次访问挪到 1 月 1 日：十二月应仍有 3 个去重用户，一月应有 1 个。然后再把 B 挪回 12 月 8 日，并把这次访问的用户 ID 换成一个新用户 D：两天的日活都还是 2，但十二月的受众升到了 4。

第二处测试才是我拿给仪表盘负责人看的那个。改动前后，**日图表长得一模一样**——只有月度总数能告诉你，工具到底有没有保留足够的信息去数清那些回来过的人。

## 技术参考

- [Apache Ossie（孵化中）核心规范，开发修订版 de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [聚合语义](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/relational_semantics.md)
- [Where Should a Metric Live in Apache Ossie? Dataset Scope vs. Model Scope](https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/)
- [Testing Apache Ossie Semantic Models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## 相关阅读

- [Apache Ossie vs 语义层：交接一份模型有什么能跟着走？](https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/)
