---
title: "Apache Ossie vs. a Semantic Layer"
url: "https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:04+00:00"
summary: "Follow a revenue metric from Apache Ossie YAML into a query engine. See which definitions travel, which permissions stay local and how to compare the results."
adapter: "generic"
capturedAt: "2026-12-31T05:41:21.399Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie vs. a Semantic Layer

Ask two teams for net revenue and you can get two different numbers from exactly the same Iceberg table. One team subtracts refunds on the day the original order was placed. The other subtracts them on the day the refund was processed. I'd ask them to agree on the reporting date before moving either definition into a shared file.

Apache Ossie (incubating) gives teams a common format for exchanging semantic definitions. A semantic layer takes a request for a business measure, resolves its meaning and helps produce a result. You can use Ossie to communicate how you define revenue. Someone still has to decide which dates belong in the report.

## What can I hand to another team?

Imagine a source with one row per order. The source owner updates the refund amount on that row. We want revenue attributed to the order date, including any subsequent refunds associated with the order. Here's a small model using the unreleased `0.3.0.dev0` specification at revision `de8a508`. Check your importer against that revision before adopting this shape. The development format can change.

```
version: 0.3.0.dev0
name: shop
datasets:
  - name: orders
    source: sales.public.orders
    fields:
      - name: ordered_on
        expression: {sql: order_date}
      - name: net_amount
        expression: {sql: "gross - COALESCE(refund, 0)"}
metrics:
  - name: net_revenue
    expression: {sql: "SUM(orders.net_amount)"}
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o01-diagram-1-title o01-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-1-title">Follow a definition through the model</title> <desc id="o01-diagram-1-desc">Source: gross 100 and refund 15 → Field: net_amount equals 85 → Metric: Sum the selected orders</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Source</text> <text x="28" y="89" font-size="13" fill="#23465b">gross 100 and refund 15</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Field</text> <text x="289" y="89" font-size="13" fill="#23465b">net_amount equals 85</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Metric</text> <text x="550" y="89" font-size="13" fill="#23465b">Sum the selected orders</text></svg>

Follow a definition through the model

The recipient can see the source reference, the field names and the calculation. The model makes a decision about nulls. A missing refund counts as zero. A missing gross amount still yields a null net amount. Ask the receiving team to explain both cases before they import anything.

## What does the semantic layer still have to do?

A tool consuming the document has to find `sales.public.orders` in its environment. It has to understand the SQL expression, apply the requested grouping, choose the joins it needs and send a query to an engine. The engine needs credentials to read the data. Each of those steps can vary between installations.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o01-diagram-2-title o01-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-2-title">Trace a request for January sales</title> <desc id="o01-diagram-2-desc">Reader: Chooses the order month → Semantic layer: Resolves the metric → Engine: Reads authorized rows</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Reader</text> <text x="28" y="89" font-size="13" fill="#23465b">Chooses the order month</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Semantic layer</text> <text x="289" y="89" font-size="13" fill="#23465b">Resolves the metric</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Engine</text> <text x="550" y="89" font-size="13" fill="#23465b">Reads authorized rows</text></svg>

Trace a request for January sales

If you're using Dremio to query Iceberg, you can build a reference result in SQL against the table or a governed view. Use the same identity and snapshot that the downstream tool will use. This gives you a comparison even when the downstream application has no native importer for the development format.

```
SELECT order_date, SUM(gross - COALESCE(refund, 0)) AS net_revenue
FROM sales.public.orders
GROUP BY order_date
ORDER BY order_date;
```

## A refund that changes last month's answer

Give order 41 a January 31 order date, a gross amount of 100 and a refund of 15 recorded February 2. Give order 42 a February 1 date and a gross amount of 60 with no refund. Query after the refund posts. The example model produces 85 for January and 60 for February.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o01-diagram-3-title o01-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-3-title">Two ways to place the same refund</title> <desc id="o01-diagram-3-desc">Order date: January 85, February 60 → Cash movement: January 100, February 45 → Two-month total: Both return 145</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Order date</text> <text x="28" y="89" font-size="13" fill="#23465b">January 85, February 60</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Cash movement</text> <text x="289" y="89" font-size="13" fill="#23465b">January 100, February 45</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Two-month total</text> <text x="550" y="89" font-size="13" fill="#23465b">Both return 145</text></svg>

Two ways to place the same refund

A cash activity report would recognize the refund in February. You'll need a separate transaction date for that calculation. You can't reconstruct the date from the current refund amount alone. This is why I'd include the two monthly answers with the file. Checking only the total of 145 lets both implementations pass.

## What belongs in the handoff?

- Send the model and its exact schema revision. List the expression dialects the receiving tool needs to support.
- Identify the physical table or view each source maps to in each environment. Include the date and snapshot used for the comparison.
- Include the two example orders and expected monthly values. Ask the recipient to run the test with an identity that can see both rows.
- Repeat with a restricted account. Confirm that the engine enforces the intended policy even if someone types a field name manually.
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o01-diagram-4-title o01-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-4-title">Check the receiving tool</title> <desc id="o01-diagram-4-desc">Definition: Inspect imported expressions → Result: Compare both months → Access: Repeat as a restricted user</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Definition</text> <text x="28" y="89" font-size="13" fill="#23465b">Inspect imported expressions</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Result</text> <text x="289" y="89" font-size="13" fill="#23465b">Compare both months</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Access</text> <text x="550" y="89" font-size="13" fill="#23465b">Repeat as a restricted user</text></svg>

Check the receiving tool

I'd keep the refund example with the model as long as the metric exists. The next time finance asks why January changed in February, the team can point to the order date, the refund and the calculation that places the adjustment in January.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Relational semantics](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/relational_semantics.md)
- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Governing Apache Ossie Semantic Models in Apache Polaris: APIs, Privileges, and Scope](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)

## Related reading

- [Apache Ossie Dataset Sources: Table, View, or SQL Query?](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
- [Apache Ossie Extended Metadata vs. Non-Portable Extensions](https://www.dremio.com/blog/apache-ossie-extended-metadata-vs-non-portable-extensions/)