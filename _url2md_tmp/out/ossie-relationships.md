---
title: "Ossie Relationships: Join Cardinality Traps"
url: "https://www.dremio.com/blog/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:06+00:00"
summary: "Apache Ossie relationships record join cardinality, yet joins can still fan out and double count revenue. Diagnose and fix with proven SQL patterns."
adapter: "generic"
capturedAt: "2026-12-31T05:42:42.437Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Ossie Relationships: Join Cardinality Traps

## TLDR

- A join can multiply rows even when the business relationship is clear, so summing money after the join can double count.
- Apache Ossie relationships can record join direction and `cardinality`, but in the pinned dev spec that field is informational and does not guarantee safe aggregation or automatic join behavior.
- The fix is to match your metric to the fact grain. If revenue lives at the order grain, aggregate on orders before joining to order lines, or compute line level revenue and sum that instead.
- `SUM(DISTINCT ...)` can look tempting, yet it can undercount when different orders share the same amount.

## Join cardinality is where double counting starts

When a dashboard shows revenue that looks too high, the first suspect is often the join. A join that connects an order header to order lines is expected, yet it still multiplies the order header row. If your revenue metric lives on the order header, a plain `SUM` over the joined result can count the same order revenue once per line.

This post uses a small fixture where the wrong answer is **260** and the correct answer is **160**. It also ties that failure mode to how Apache Ossie defines relationships and cardinality in its current development snapshot `b796238b4b296aa0817274dfef6f10d59952805b`.

Three useful background links from the Dremio ecosystem if you are working with Ossie semantic models end to end:

- [Apache Ossie knowledge base](https://developer.dremio.com/kb/apache-ossie/)
- [Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

Those links help with workflow. The core logic in this post comes from the Ossie core spec and relational semantics draft, which are explicit that cardinality is informational and that safe measure evaluation depends on measure semantics, not on hoping the join behaves.

## The fixture: two orders, three lines, one subtle problem

Here is the minimal data set. Two orders. First order has two lines. Second order has one line. Net amount is stored on the order header.

| Table | Rows |
| --- | --- |
| `orders` | (order\_id=1, net\_amount=100), (order\_id=2, net\_amount=60) |
| `order_lines` | (order\_id=1, line\_id=1), (order\_id=1, line\_id=2), (order\_id=2, line\_id=1) |

At the business level, this is a textbook one to many relationship. One order has many lines. The join key is `order_id`.

At the SQL level, the join duplicates the `orders` row for order 1 because there are two matching line rows. If you sum `orders.net_amount` after that join, order 1 contributes 100 twice.

That is how you get 260 instead of 160.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o02-diagram-1-title o02-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-1-title">Fan out in the fixture join</title> <desc id="o02-diagram-1-desc">Stage 1: Base relations: orders has 2 rows at order grain, order_lines has 3 rows at line grain. → Stage 2: Join on order_id: Order 1 matches two line rows, so the joined result contains two copies of the order 1 header row. → Stage 3: SUM over joined rows: SUM(orders.net_amount) adds 100 twice plus 60 once, yielding 260 instead of 160. → Stage 4: Root cause label: Metric grain is order, query grain becomes order line after the join.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Stage 1: Base</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">relations</text> <text x="28" y="106" font-size="13" fill="#23465b">orders has 2 rows at</text> <text x="28" y="122" font-size="13" fill="#23465b">order grain,</text><text x="28" y="138" font-size="13" fill="#23465b">order_lines has 3 rows</text> <text x="28" y="154" font-size="13" fill="#23465b">at line grain.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Stage 2: Join on</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">order_id</text> <text x="224" y="106" font-size="13" fill="#23465b">Order 1 matches two</text> <text x="224" y="122" font-size="13" fill="#23465b">line rows, so the</text> <text x="224" y="138" font-size="13" fill="#23465b">joined result contains</text> <text x="224" y="154" font-size="13" fill="#23465b">two copies of the</text> <text x="224" y="170" font-size="13" fill="#23465b">order 1 header row.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Stage 3: SUM over</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">joined rows</text> <text x="420" y="106" font-size="13" fill="#23465b">SUM(orders.net_amount)</text> <text x="420" y="122" font-size="13" fill="#23465b">adds 100 twice plus 60</text> <text x="420" y="138" font-size="13" fill="#23465b">once, yielding 260</text> <text x="420" y="154" font-size="13" fill="#23465b">instead of 160.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Stage 4: Root cause</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">label</text> <text x="616" y="106" font-size="13" fill="#23465b">Metric grain is order,</text><text x="616" y="122" font-size="13" fill="#23465b">query grain becomes</text> <text x="616" y="138" font-size="13" fill="#23465b">order line after the</text> <text x="616" y="154" font-size="13" fill="#23465b">join.</text></svg>

Fan out in the fixture join

## Reproduce the bug with independently checkable SQL

The goal here is a query you can validate in any SQL engine that supports common table expressions and `VALUES`. If your engine uses a different `VALUES` syntax, adapt only the table construction.

### 1) Create the fixture with CTEs

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT 1 AS ok;
```

This just defines the two relations we need.

### 2) The wrong revenue query

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  SUM(o.net_amount) AS revenue_wrong
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id;
```

**Expected result**

```
revenue_wrong
-------------
260
```

Why 260? The join result has three rows. Order 1 appears twice, order 2 appears once. The sum becomes 100 + 100 + 60.

### 3) Inspect the joined rows to see the duplication

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  o.order_id,
  o.net_amount,
  l.line_id
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
ORDER BY o.order_id, l.line_id;
```

**Expected result**

```
order_id | net_amount | line_id
-------- | ---------- | -------
1        | 100        | 1
1        | 100        | 2
2        | 60         | 1
```

Once you see this row set, the math is obvious. Still, this mistake ships all the time because the query reads like it should work, and because the join itself is correct.

## Where cardinality fits in Apache Ossie relationships

Apache Ossie models can declare relationships between datasets. In the pinned core spec snapshot, a relationship carries `from`, `to`, join columns, and an optional `cardinality` field. The relationship schema is defined in the Ossie core spec under Relationships.

The spec defines `cardinality` values as `ManyToOne`, `OneToMany`, or `OneToOne`. It also states that the default is `ManyToOne`, and that cardinality is informational and does not imply referential integrity, join type, or filter propagation. Many to many is unsupported in the interchange metadata. Source: [Apache Ossie core spec](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md).

That last sentence matters for revenue bugs. Even if you declare the order to lines relationship as one to many, that declaration does not by itself prevent double counting. It is a description of intent, and consumers may use it as a hint, yet the spec does not turn it into automatic safe aggregation.

There is a second relevant document. The relational semantics draft describes how correct measure evaluation is achieved using measure semantics and an `AGG()` function that prevents duplication through joins. It also calls out that plain SQL aggregation over joined tables can silently double count and that correctness requires a contract between the engine and the consumer. Source: [Relational Query Interface for Ossie Models](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md).

Put the two together:

- Relationships and cardinality help describe model shape.
- Correct measures require measure semantics. Cardinality alone does not do it.
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 219" width="820" height="219" role="img" aria-labelledby="o02-diagram-2-title o02-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-2-title">Where Ossie relationship cardinality sits</title> <desc id="o02-diagram-2-desc">Stage 1: Declare datasets and fields: Relationships reference dataset fields, not physical source columns, per Ossie name resolution. → Stage 2: Declare relationship: orders_to_order_lines with from, to, join columns, and cardinality OneToMany. → Stage 3: What cardinality means: It describes maximum matches per side, per core spec cardinality table. → Stage 4: What it does not do: It is informational and does not imply referential integrity, join type, filter propagation, or safe aggregation rewrites.</desc><rect x="18" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Stage 1: Declare</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">datasets and fields</text> <text x="28" y="106" font-size="13" fill="#23465b">Relationships</text> <text x="28" y="122" font-size="13" fill="#23465b">reference dataset</text> <text x="28" y="138" font-size="13" fill="#23465b">fields, not physical</text> <text x="28" y="154" font-size="13" fill="#23465b">source columns, per</text> <text x="28" y="170" font-size="13" fill="#23465b">Ossie name resolution.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Stage 2: Declare</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">relationship</text> <text x="224" y="106" font-size="13" fill="#23465b">orders_to_order_lines</text> <text x="224" y="122" font-size="13" fill="#23465b">with from, to, join</text> <text x="224" y="138" font-size="13" fill="#23465b">columns, and</text> <text x="224" y="154" font-size="13" fill="#23465b">cardinality OneToMany.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Stage 3: What</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">cardinality means</text> <text x="420" y="106" font-size="13" fill="#23465b">It describes maximum</text> <text x="420" y="122" font-size="13" fill="#23465b">matches per side, per</text> <text x="420" y="138" font-size="13" fill="#23465b">core spec cardinality</text> <text x="420" y="154" font-size="13" fill="#23465b">table.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Stage 4: What it</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">does not do</text> <text x="616" y="106" font-size="13" fill="#23465b">It is informational</text> <text x="616" y="122" font-size="13" fill="#23465b">and does not imply</text> <text x="616" y="138" font-size="13" fill="#23465b">referential integrity,</text><text x="616" y="154" font-size="13" fill="#23465b">join type, filter</text> <text x="616" y="170" font-size="13" fill="#23465b">propagation, or safe</text> <text x="616" y="186" font-size="13" fill="#23465b">aggregation rewrites.</text></svg>

Where Ossie relationship cardinality sits

### A relationship declaration for the fixture

This YAML is a minimal Ossie model showing orders and order lines plus a relationship. It sticks to the document shape in the dev version `0.3.0.dev0` where the model object is at the root and `datasets` is required. The relationship uses `OneToMany` from orders to order lines, because each order row can match many order line rows. All identifiers in `from_columns` and `to_columns` refer to dataset fields, per the Name Resolution section in the same spec.

```yaml
version: 0.3.0.dev0
name: order_demo
datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: net_amount
        expression:
          sql: net_amount

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: line_id
        expression:
          sql: line_id

relationships:
  - name: orders_to_order_lines
    from: orders
    to: order_lines
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: OneToMany
```

Two spec details that are easy to miss:

- `from_columns` and `to_columns` name fields declared in the datasets, not physical source columns. That is explicit in the spec. Source: [core spec Name Resolution and Relationships notes](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md).
- `cardinality` defaults to `ManyToOne` if omitted, so if you assume the direction without reading it you can invert the intended meaning. Source: [core spec Cardinality](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md).

The key message for this post is simple. Declaring `orders_to_order_lines` with `OneToMany` does not change what `SUM(o.net_amount)` means in plain SQL after a join. It is still a sum over the joined rows.

## Diagnose the metric mistake by naming the grain

Every fact table has a grain, meaning the real world entity represented by one row. In this fixture:

- `orders` is at the order grain. One row per order.
- `order_lines` is at the order line grain. One row per line item.

If `net_amount` lives on `orders`, it is an order grain measure. A sum of order grain measures expects one row per order. Once you join to lines, you no longer have one row per order.

That is the full bug. The join is correct. The metric is valid. The combination is invalid because the row set no longer matches the measure grain.

### Row counts per order are the simplest diagnostic

When you suspect fan out, ask the join result one question. How many joined rows per order header row?

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  o.order_id,
  COUNT(*) AS joined_rows
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
GROUP BY o.order_id
ORDER BY o.order_id;
```

**Expected result**

```
order_id | joined_rows
-------- | ----------
1        | 2
2        | 1
```

If `joined_rows` is ever greater than 1 for the grain of the metric you plan to sum, you have a double counting risk.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o02-diagram-3-title o02-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-3-title">Diagnostic flow for double counted revenue</title> <desc id="o02-diagram-3-desc">Stage 1: Check join row counts: Group joined rows by order_id to see if any order fans out beyond 1. → Stage 2: Verify metric stability: Count distinct net_amount per order_id to confirm the value is constant at order grain. → Stage 3: Compare totals: Compare SUM(net_amount) on orders alone versus SUM after the join to quantify inflation. → Stage 4: Choose correction: Preaggregate orders to one row per order or move the metric to line grain if line data supports it.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Stage 1: Check join</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">row counts</text> <text x="28" y="106" font-size="13" fill="#23465b">Group joined rows by</text> <text x="28" y="122" font-size="13" fill="#23465b">order_id to see if any</text> <text x="28" y="138" font-size="13" fill="#23465b">order fans out beyond</text> <text x="28" y="154" font-size="13" fill="#23465b">1.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Stage 2: Verify</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">metric stability</text> <text x="224" y="106" font-size="13" fill="#23465b">Count distinct</text> <text x="224" y="122" font-size="13" fill="#23465b">net_amount per</text> <text x="224" y="138" font-size="13" fill="#23465b">order_id to confirm</text> <text x="224" y="154" font-size="13" fill="#23465b">the value is constant</text> <text x="224" y="170" font-size="13" fill="#23465b">at order grain.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Stage 3: Compare</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">totals</text> <text x="420" y="106" font-size="13" fill="#23465b">Compare</text> <text x="420" y="122" font-size="13" fill="#23465b">SUM(net_amount) on</text> <text x="420" y="138" font-size="13" fill="#23465b">orders alone versus</text> <text x="420" y="154" font-size="13" fill="#23465b">SUM after the join to</text> <text x="420" y="170" font-size="13" fill="#23465b">quantify inflation.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Stage 4: Choose</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">correction</text> <text x="616" y="106" font-size="13" fill="#23465b">Preaggregate orders to</text> <text x="616" y="122" font-size="13" fill="#23465b">one row per order or</text> <text x="616" y="138" font-size="13" fill="#23465b">move the metric to</text> <text x="616" y="154" font-size="13" fill="#23465b">line grain if line</text> <text x="616" y="170" font-size="13" fill="#23465b">data supports it.</text></svg>

Diagnostic flow for double counted revenue

## Fix 1: Preaggregate at the correct grain, then join

The most portable fix is to aggregate orders before the join to order lines. You choose the grain that matches the measure, compute a stable revenue number at that grain, then join for slicing or filtering.

There are many ways to do it. Here is a pattern that is easy to check.

### Preaggregate orders to one row per order

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
orders_one_row AS (
  SELECT
    order_id,
    SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
)
SELECT
  SUM(o1.order_revenue) AS revenue_correct
FROM orders_one_row o1
JOIN order_lines l
  ON o1.order_id = l.order_id;
```

**Expected result**

```
revenue_correct
---------------
160
```

This works because `orders_one_row` has one row per order, and `order_revenue` is stable per order. Even though the join duplicates rows again, the duplication happens after you have already rolled the order to a single row.

This pattern scales. If your report groups by a line attribute such as product category, you preaggregate orders at order grain, then join to a bridge that maps orders to categories, then decide how you want to allocate order revenue across categories. Allocation is a business rule. It is not something the database can infer from cardinality metadata.

### Preaggregation is also where semantic layers usually land

When teams build a governed metric like revenue, they often want it to survive slicing across dimensions without fans outs. The relational semantics draft for Ossie explains why plain SQL sums over joined tables are error prone and proposes a measure model where measures are evaluated with an `AGG()` function that de duplicates join duplication based on source row identity. Source: [Relational Query Interface](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md).

That draft is a spec for how a semantic layer could expose measures to tools. It is not a statement about how every product behaves today. It is a draft interface for the Ossie semantics working group. Treat it as reference material, not as a promise of behavior in your stack.

## Fix 2: Move the money to the line grain, then sum lines

Sometimes order revenue really does belong at the line grain, because you can compute it from line level fields like quantity and price. In that case, summing after the join makes sense, because the join does not inflate the value. The money is on the same grain as the rows being summed.

Our fixture does not include `unit_price` or `quantity`, so we cannot compute line revenue honestly. That is a real world constraint worth calling out. You cannot fix a grain mismatch by pure SQL if the data model does not carry the detail needed to express the metric at the target grain.

If you do have that detail, the correct pattern is:

- Compute line revenue from line columns.
- Sum line revenue over the joined rows.

This is the exact reason many data models carry both order header totals and line totals. They support different analytics without allocations or implicit assumptions.

## The tempting pitfall: SUM(DISTINCT net\_amount)

Once people see duplication, they often reach for `SUM(DISTINCT o.net_amount)`. It looks like it cancels duplication, and for our fixture it does produce 160.

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
)
SELECT
  SUM(DISTINCT o.net_amount) AS revenue_distinct_amount
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id;
```

**Expected result in this fixture**

```
revenue_distinct_amount
-----------------------
160
```

The issue is that `DISTINCT` applies to the amount values, not to orders. If two different orders both have `net_amount = 100`, `SUM(DISTINCT ...)` counts 100 once. That is undercounting revenue. The failure mode is silent and common in real data, where rounded totals repeat.

If you want distinctness, distinctness needs to be keyed on the order identifier. One portable approach is to preaggregate at order grain as shown earlier. Another is to use a subquery that selects one row per order and then sum those values.

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
joined AS (
  SELECT
    o.order_id,
    o.net_amount
  FROM orders o
  JOIN order_lines l
    ON o.order_id = l.order_id
),
dedup_to_order AS (
  SELECT
    order_id,
    MAX(net_amount) AS net_amount
  FROM joined
  GROUP BY order_id
)
SELECT
  SUM(net_amount) AS revenue_correct
FROM dedup_to_order;
```

**Expected result**

```
revenue_correct
---------------
160
```

`MAX` is used here because `net_amount` is constant per `order_id` in this fixture. In a real model, pick an expression that is valid for your data. Better yet, dedup earlier by using a stable orders relation before you join.

## Where Apache Ossie helps and where it stays neutral

Ossie helps by giving a consistent place to declare datasets, fields, metrics, and relationships. It defines how names resolve and it defines what a relationship record contains. In the dev core spec, relationship cardinality is explicitly limited to `ManyToOne`, `OneToMany`, and `OneToOne`, and it is explicitly informational. Source: [core spec Relationships and Cardinality](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md).

That informational stance is healthy. Your data can violate the declared relationship. Late arriving data, backfills, upstream bugs, or merges can all turn one to many into many to many for a period of time. The spec does not promise enforcement.

It also matters for expectations when you connect a tool to a model. A relationship declaration does not imply:

- a specific join type
- automatic join selection
- filter propagation rules
- any revenue safe aggregation rewrite

The relational semantics draft goes deeper on a different axis. It proposes a contract where measures carry source row identity and are evaluated via `AGG()` so joins do not inflate them. It calls out fan out and chasm trap issues and states a no duplication guarantee for measure evaluation. Source: [Relational Query Interface, Guarantees G1 and G2](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md).

That draft also describes consumer obligations, including that a consuming tool must evaluate measures through `AGG()` and should not reaggregate the results client side. That is a different layer of the stack than relationship metadata. It is a query interface contract. Source: [Relational Query Interface, Consumer obligations](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md).

When you design with Ossie, it helps to keep these layers separate in your head:

- The core spec defines a portable semantic model document.
- The relational semantics draft defines how an engine could expose measures to SQL tools in a way that prevents duplication through joins.
- Any given product may implement some parts, none, or all, depending on maturity and release.
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 252" width="820" height="252" role="img" aria-labelledby="o02-diagram-4-title o02-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-4-title">Correctness layers: metadata vs measure semantics</title> <desc id="o02-diagram-4-desc">Stage 1: Relationship metadata: Ossie core spec models tables and relationships with optional cardinality, intended for interchange and discovery. → Stage 2: Plain SQL risk: SUM over a joined row set can double count when the join duplicates the fact row. → Stage 3: Measure semantics proposal: Relational semantics draft proposes measures evaluated through AGG() that de-duplicate by source row identity. → Stage 4: Practical takeaway: Even with declared cardinality, validate metric grain and use preaggregation patterns unless your engine provides measure semantics.</desc><rect x="18" y="38" width="174" height="204" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Stage 1:</text><text x="28" y="78" font-size="15" font-weight="700" fill="#082641">Relationship</text> <text x="28" y="94" font-size="15" font-weight="700" fill="#082641">metadata</text> <text x="28" y="123" font-size="13" fill="#23465b">Ossie core spec models</text> <text x="28" y="139" font-size="13" fill="#23465b">tables and</text> <text x="28" y="155" font-size="13" fill="#23465b">relationships with</text> <text x="28" y="171" font-size="13" fill="#23465b">optional cardinality,</text><text x="28" y="187" font-size="13" fill="#23465b">intended for</text> <text x="28" y="203" font-size="13" fill="#23465b">interchange and</text> <text x="28" y="219" font-size="13" fill="#23465b">discovery.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="204" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Stage 2: Plain SQL</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">risk</text> <text x="224" y="123" font-size="13" fill="#23465b">SUM over a joined row</text> <text x="224" y="139" font-size="13" fill="#23465b">set can double count</text> <text x="224" y="155" font-size="13" fill="#23465b">when the join</text> <text x="224" y="171" font-size="13" fill="#23465b">duplicates the fact</text> <text x="224" y="187" font-size="13" fill="#23465b">row.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="204" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Stage 3: Measure</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">semantics proposal</text> <text x="420" y="123" font-size="13" fill="#23465b">Relational semantics</text> <text x="420" y="139" font-size="13" fill="#23465b">draft proposes</text> <text x="420" y="155" font-size="13" fill="#23465b">measures evaluated</text> <text x="420" y="171" font-size="13" fill="#23465b">through AGG() that de-</text> <text x="420" y="187" font-size="13" fill="#23465b">duplicate by source</text> <text x="420" y="203" font-size="13" fill="#23465b">row identity.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="204" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Stage 4: Practical</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">takeaway</text> <text x="616" y="123" font-size="13" fill="#23465b">Even with declared</text> <text x="616" y="139" font-size="13" fill="#23465b">cardinality, validate</text> <text x="616" y="155" font-size="13" fill="#23465b">metric grain and use</text> <text x="616" y="171" font-size="13" fill="#23465b">preaggregation</text> <text x="616" y="187" font-size="13" fill="#23465b">patterns unless your</text> <text x="616" y="203" font-size="13" fill="#23465b">engine provides</text> <text x="616" y="219" font-size="13" fill="#23465b">measure semantics.</text></svg>

Correctness layers: metadata vs measure semantics

## Hands on checklist for double counted revenue

This is a small set of queries you can run against your own schema to localize the issue. Replace table and column names as needed.

### 1) Identify the grain of the money column

Ask whether the amount is constant per order id, per line id, per invoice id, or something else. You can test constancy with a grouped count of distinct values.

```sql
SELECT
  order_id,
  COUNT(DISTINCT net_amount) AS distinct_amounts_per_order
FROM orders
GROUP BY order_id
ORDER BY distinct_amounts_per_order DESC;
```

**Protocol**

- If any order shows a value greater than 1, then `net_amount` is not stable at the order grain, and dedup with `MAX` becomes suspect.
- If every order shows 1, then the amount is stable per order, and you can safely preaggregate orders to one row per order.

### 2) Measure the fan out of the join

```sql
SELECT
  o.order_id,
  COUNT(*) AS rows_after_join
FROM orders o
JOIN order_lines l
  ON o.order_id = l.order_id
GROUP BY o.order_id
ORDER BY rows_after_join DESC;
```

**Protocol**

- If `rows_after_join` is greater than 1, any order grain measure summed after the join will be inflated unless you preaggregate or otherwise dedup to order grain.

### 3) Validate the correct total with a no join query

```sql
SELECT SUM(net_amount) AS revenue_orders_only FROM orders;
```

This is the baseline truth if the business definition of revenue is order net amount and there are no filters that require line level attributes.

### 4) If you need line filters, preaggregate then apply the line filter

The pattern depends on your filter. If the filter is at line grain, you need a list of qualifying orders first.

```sql
WITH qualifying_orders AS (
  SELECT DISTINCT order_id
  FROM order_lines
  WHERE 1 = 1
  -- add your line level filter here
),
orders_one_row AS (
  SELECT order_id, SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
)
SELECT SUM(o1.order_revenue) AS revenue_filtered_by_lines
FROM orders_one_row o1
JOIN qualifying_orders q
  ON o1.order_id = q.order_id;
```

This is the same grain discipline, with the join used to select orders rather than to multiply the order header row set and then sum over it.

## How to express the relationship and still stay honest about correctness

It is still worth declaring the relationship in Ossie. It improves model interchange and discovery. It can also help a consumer understand which join paths are intended. The relationship record is clear in the core spec, including that `from_columns` and `to_columns` are field names and that cardinality is a maximum matching rows statement, not enforcement. Source: [core spec Relationships](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md).

The honest part is to avoid treating relationship metadata as an automatic fix for fan out. If your revenue is order grain and your report joins to lines, you still need a revenue definition that respects that grain. That can be done through preaggregation patterns, or through a semantic layer that implements measure semantics like the relational semantics draft describes.

From the Dremio workflow angle, Ossie is often part of a pipeline where models are generated, converted, and validated. The Dremio posts on converting and testing Ossie semantic models are useful if you want a repeatable process for model changes, especially when relationship changes might impact downstream queries:

- Migrating semantic models with Apache Ossie converters
- Testing Apache Ossie semantic models in CI

Those posts are about process. This post is about the math you still need to validate.

## Runnables: one file you can paste into your SQL editor

This is a single script that produces the wrong number and then the corrected number using preaggregation. It is designed for copy and paste.

```sql
WITH
orders AS (
  SELECT * FROM (VALUES
    (1, 100),
    (2,  60)
  ) AS t(order_id, net_amount)
),
order_lines AS (
  SELECT * FROM (VALUES
    (1, 1),
    (1, 2),
    (2, 1)
  ) AS t(order_id, line_id)
),
wrong AS (
  SELECT SUM(o.net_amount) AS revenue_wrong
  FROM orders o
  JOIN order_lines l
    ON o.order_id = l.order_id
),
orders_one_row AS (
  SELECT order_id, SUM(net_amount) AS order_revenue
  FROM orders
  GROUP BY order_id
),
correct AS (
  SELECT SUM(o1.order_revenue) AS revenue_correct
  FROM orders_one_row o1
  JOIN order_lines l
    ON o1.order_id = l.order_id
)
SELECT * FROM wrong
UNION ALL
SELECT * FROM correct;
```

**Expected result**

```
revenue_wrong
-------------
260
160
```

If your engine requires column alignment for `UNION ALL` with the same column name, keep it as is. If it returns two identical column headers, that is fine. The point is the pair of numbers.

## Sources

- [Apache Ossie core spec, snapshot b796238b4b296aa0817274dfef6f10d59952805b](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Relational Query Interface for Ossie Models, snapshot b796238b4b296aa0817274dfef6f10d59952805b](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)
- [Dremio developer knowledge base: Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio blog: Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio blog: Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)