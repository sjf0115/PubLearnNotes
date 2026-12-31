---
title: "Apache Ossie Name Resolution"
url: "https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-name-resolution-which-status-did-you-mean/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-name-resolution-which-status-did-you-mean.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:07+00:00"
summary: "Resolve duplicate field names in Apache Ossie with an orders and customers example. Trace source columns, dataset fields and qualified references in metrics."
adapter: "generic"
capturedAt: "2026-12-31T05:39:19.928Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie Name Resolution

I can write a perfectly valid expression for status and still give the analyst the wrong answer. A customer with a suspended account can have a paid order. Filtering on the customer's current status answers a different question from filtering on the order's status when it was placed.

Apache Ossie gives those two fields distinct addresses. Where you write the expression determines how you refer to them. The examples below use the unreleased `0.3.0.dev0` core specification at the revision linked below.

## A customer whose account changed after checkout

Set up two customers. Customer 7 is suspended and customer 9 is active. Order 81 belongs to customer 7 and is paid. Order 82 belongs to customer 9 and is pending. Deliberately choose different values for every status. With two active customers and two completed orders, the wrong expression might look right.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o03-diagram-1-title o03-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-1-title">Read the records side by side</title> <desc id="o03-diagram-1-desc">Order 81: Paid by customer 7 → Customer 7: Currently suspended → Question: Which status matters?</desc><rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Order 81</text> <text x="28" y="89" font-size="13" fill="#23465b">Paid by customer 7</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Customer 7</text> <text x="289" y="89" font-size="13" fill="#23465b">Currently suspended</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Question</text> <text x="550" y="89" font-size="13" fill="#23465b">Which status matters?</text></svg>

Read the records side by side

The warehouse stores these columns as `o_id`, `c_id` and `status` in orders and `c_id` and `status` in customers. The following model gives both datasets an `id` and a `status`. The relationship uses the field that represents the buyer on each order.

```
version: 0.3.0.dev0
name: fulfillment
datasets:
  - name: orders
    source: shop.orders
    fields:
      - name: id
        expression: {sql: o_id}
      - name: buyer
        expression: {sql: c_id}
      - name: status
        expression: {sql: status}
    metrics:
      - name: order_count
        expression: {sql: COUNT(id)}
  - name: customers
    source: shop.customers
    fields:
      - name: id
        expression: {sql: c_id}
      - name: status
        expression: {sql: status}
relationships:
  - name: buyer_account
    from: orders
    to: customers
    from_columns: [buyer]
    to_columns: [id]
    cardinality: ManyToOne
metrics:
  - name: buyers
    expression: {sql: "COUNT(DISTINCT orders.buyer)"}
```

## Why does status refer to itself?

Inside a field definition, `expression.sql: status` reads the source column. The public field that expression creates can also be called `status`. You can rename the public field to `payment_status` without changing the column in the underlying table. An expression elsewhere in the model that refers to the field has to follow the rename.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o03-diagram-2-title o03-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-2-title">Trace a field through a rename</title> <desc id="o03-diagram-2-desc">Stored column: status → Published field: payment_status → Model reference: orders.payment_status</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Stored column</text> <text x="28" y="89" font-size="13" fill="#23465b">status</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Published field</text> <text x="289" y="89" font-size="13" fill="#23465b">payment_status</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Model reference</text> <text x="550" y="89" font-size="13" fill="#23465b">orders.payment_status</text></svg>

Trace a field through a rename

I would give the fields distinct display names even if the internal names stay the same. A BI tool can show “Payment status” and “Account status” next to one another. Someone choosing a filter should be able to see the difference without opening the YAML.

## What can a metric see?

The `order_count` metric lives inside orders. In its expression, `COUNT(id)` counts non-null values of the declared order field. The physical name `o_id` is accessible there as `source.o_id`. A model-level metric uses a qualified field name such as `orders.id`. Substituting `orders.o_id` fails the name resolution rule because the dataset never exposed a field called `o_id`.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o03-diagram-3-title o03-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-3-title">Three references to one order number</title> <desc id="o03-diagram-3-desc">Field expression: o_id → Dataset metric: COUNT(id) → Model metric: COUNT(orders.id)</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Field expression</text> <text x="28" y="89" font-size="13" fill="#23465b">o_id</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Dataset metric</text> <text x="289" y="89" font-size="13" fill="#23465b">COUNT(id)</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Model metric</text> <text x="550" y="89" font-size="13" fill="#23465b">COUNT(orders.id)</text></svg>

Three references to one order number

A JSON Schema validator can confirm that your expression contains a string and still pass `COUNT(orders.o_id)`. To catch the error, parse the references with a semantic validator or compile the expression in a reader that supports this revision. Keep an invalid example alongside your valid one so you can tell if the tool merely stores the expression as text.

## How should the join keys resolve?

Resolve `buyer` within orders and `id` within customers. Changing the first entry to `id` produces a syntactically plausible relationship between an order number and a customer number. The names exist, so even a resolver can accept the wrong business key.

```
WITH orders(o_id, c_id, status) AS (
  VALUES (81, 7, 'paid'), (82, 9, 'pending')
), customers(c_id, status) AS (
  VALUES (7, 'suspended'), (9, 'active')
)
SELECT o.o_id, o.status AS payment_status, c.status AS account_status
FROM orders o LEFT JOIN customers c ON o.c_id = c.c_id
ORDER BY o.o_id;
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o03-diagram-4-title o03-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-4-title">Inspect the join result</title> <desc id="o03-diagram-4-desc">Correct key: 81 finds customer 7 → Wrong key: 81 has no match → Control: Check both account statuses</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Correct key</text> <text x="28" y="89" font-size="13" fill="#23465b">81 finds customer 7</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Wrong key</text> <text x="289" y="89" font-size="13" fill="#23465b">81 has no match</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Control</text> <text x="550" y="89" font-size="13" fill="#23465b">Check both account statuses</text></svg>

Inspect the join result

Run the SQL again with `o.o_id = c.c_id`. Both account statuses become null. The left join still returns two rows. This is why I check the actual status values when reviewing a relationship. A row count of two can hide a model that lost every customer in the sample.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Name resolution rules](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#name-resolution)
- [Where Should a Metric Live in Apache Ossie? Dataset Scope vs. Model Scope](https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/)
- [Apache Ossie Relationships: How Join Cardinality Can Double-Count Revenue](https://www.dremio.com/blog/apache-ossie-relationships-how-join-cardinality-can-double-count-revenue/)

## Related reading

- [Apache Ossie Dataset Sources: Table, View, or SQL Query?](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
- [Monthly Active Users in Apache Ossie: Why Daily Counts Fail](https://www.dremio.com/blog/monthly-active-users-in-apache-ossie-why-daily-counts-fail/)