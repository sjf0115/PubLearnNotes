---
title: "Apache Ossie Dataset Sources"
url: "https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-dataset-sources-table-view-or-sql-query.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:05+00:00"
summary: "Compare three ways to define an orders dataset in Apache Ossie. Test source resolution, view ownership and SQL portability before moving the model."
adapter: "generic"
capturedAt: "2026-12-31T05:36:10.445Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie Dataset Sources

The orders dataset has three rows. One is canceled. Should an analyst get two rows or three when they open the dataset? Before you write a single metric in Apache Ossie, you have to decide who gets to answer that question.

I use a table when I want consumers to decide which orders count. I use a governed view when the business has agreed that canceled orders must be excluded from a particular dataset. A query string can help me try out a rule before I ask someone to maintain the view.

## Start with a source where the choice matters

Here's a small SQL fixture for a scratch database. Run the statements in an empty schema. The two paid orders are worth 65 together. The canceled order takes the total to 165 if you include it. The difference is large enough to spot in a preview.

```
CREATE TABLE orders_raw AS
SELECT * FROM (VALUES
  (1, 'paid', 40),
  (2, 'canceled', 100),
  (3, 'paid', 25)
) AS t(order_id, order_status, amount);
CREATE VIEW paid_orders AS
SELECT order_id, order_status, amount
FROM orders_raw WHERE order_status = 'paid';
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o02-diagram-1-title o02-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-1-title">Keep the grain visible</title> <desc id="o02-diagram-1-desc">Raw orders: 3 rows worth 165 → Paid orders: 2 rows worth 65 → Difference: Order 2 accounts for 100</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Raw orders</text> <text x="28" y="89" font-size="13" fill="#23465b">3 rows worth 165</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Paid orders</text> <text x="289" y="89" font-size="13" fill="#23465b">2 rows worth 65</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Difference</text> <text x="550" y="89" font-size="13" fill="#23465b">Order 2 accounts for 100</text></svg>

Keep the grain visible

I use the unreleased Apache Ossie `0.3.0.dev0` core specification pinned below. The structured table reference is a development feature. An earlier consumer may accept only strings. Confirm the version your reader supports before you change a working file.

## When should the model point straight at a table?

This document exposes the amount on every order. Try it in a scratch session where the unqualified name resolves to the fixture. The field expression reads a column of the source. The metric reads the field you declared.

```
version: 0.3.0.dev0
name: checkout
datasets:
  - name: orders
    source:
      kind: table
      identifier: [orders_raw]
    fields:
      - name: amount
        expression: {sql: amount}
    metrics:
      - name: order_value
        expression: {sql: SUM(amount)}
```

The expected result is 165. If the reader returns 65, look for a saved filter or row policy. Check the table your session resolved before editing the metric. Another schema can contain a table with the same name and a different definition of a completed order.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o02-diagram-2-title o02-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-2-title">Three names for one calculation</title> <desc id="o02-diagram-2-desc">Physical relation: orders_raw → Logical dataset: orders → Dataset metric: order_value</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Physical relation</text> <text x="28" y="89" font-size="13" fill="#23465b">orders_raw</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Logical dataset</text> <text x="289" y="89" font-size="13" fill="#23465b">orders</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Dataset metric</text> <text x="550" y="89" font-size="13" fill="#23465b">order_value</text></svg>

Three names for one calculation

With a multipart identifier, each entry is one name. `[sales, public, orders_raw]` contains three parts. `[sales, "public.orders_raw"]` contains two. A literal dot inside an entry stays inside that name. The specification leaves the meaning of the leading positions to the consumer. Confirm how your tool interprets its catalog and schema.

## What changes if I use a view?

Replace the source block with the following fragment. You can keep the field and metric unchanged. The view has already selected which orders reach the aggregation.

```
source:
  kind: table
  identifier: [paid_orders]
```

The structured table form also names views. A consumer that supports the form can resolve this relation by its identifier. The expected total becomes 65. I'd rename the exposed metric to `paid_order_value` before distributing this version. A reader opening the metric picker deserves to know what happened to the canceled order.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o02-diagram-3-title o02-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-3-title">Who owns a change to the filter?</title><desc id="o02-diagram-3-desc">Physical table: Report author chooses rows → Shared view: View owner changes SQL → Embedded query: Model maintainer edits text</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Physical table</text> <text x="28" y="89" font-size="13" fill="#23465b">Report author chooses rows</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Shared view</text> <text x="289" y="89" font-size="13" fill="#23465b">View owner changes SQL</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Embedded query</text> <text x="550" y="89" font-size="13" fill="#23465b">Model maintainer edits text</text></svg>

Who owns a change to the filter?

If your team builds virtual datasets in Dremio, inspect the view SQL and test the reader's access from a fresh session. A recipient of the Ossie document still needs access to the view in the target environment. A name in a file won't recreate the view there.

## When is a SQL string worth using?

For a short experiment with a consumer that recognizes SQL strings, replace the same source with this expression.

```
source: "SELECT order_id, order_status, amount FROM orders_raw WHERE order_status = 'paid'"
```

The draft leaves interpretation of a string to the consuming tool. Some readers may try to look up a table literally named after the query. A schema validation pass can't settle that question. Ask the tool to show you the SQL it issued or the relation it tried to locate.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o02-diagram-4-title o02-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o02-diagram-4-title">Run the receiving system's checks</title> <desc id="o02-diagram-4-desc">Raw table: Expect 165 → View: Expect 65 → SQL string: Expect 65 if supported</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Raw table</text> <text x="28" y="89" font-size="13" fill="#23465b">Expect 165</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">View</text> <text x="289" y="89" font-size="13" fill="#23465b">Expect 65</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">SQL string</text> <text x="550" y="89" font-size="13" fill="#23465b">Expect 65 if supported</text></svg>

Run the receiving system's checks

I would add a fourth order with a null status before handing off the file. An explicit equality check still selects only paid orders. A teammate who rewrites the rule to include everything except known cancellations may treat unknown statuses differently. Write down which outcome finance expects. That decision usually outlives the original choice of table, view or query.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Dataset source rules](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#source)
- [Writing Portable SQL Expressions in Apache Ossie](https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/)
- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)

## Related reading

- [Apache Ossie Name Resolution: Which Status Did You Mean?](https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/)
- [Migrating Apache Ossie YAML to the Flat Model Format](https://www.dremio.com/blog/migrating-apache-ossie-yaml-to-the-flat-model-format/)