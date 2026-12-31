---
title: "Metric Scope in Apache Ossie"
url: "https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/"
requestedUrl: "https://www.dremio.com/blog/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/where-should-a-metric-live-in-apache-ossie-dataset-scope-vs-model-scope.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:07+00:00"
summary: "Learn where metrics should live in Apache Ossie: dataset scope vs model scope, with scoping rules, AGG reuse, and hands-on examples."
adapter: "generic"
capturedAt: "2026-12-31T05:08:28.016Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Metric Scope in Apache Ossie

**TL;DR**

- In Apache Ossie, metric placement is a semantic contract, not a styling choice. Dataset-scoped metrics resolve only inside one dataset. Model-scoped metrics resolve across datasets.
- If a metric expression needs another dataset, it belongs at model scope.
- If a metric is meant to be reusable and queryable from the dataset alone, define it in `datasets[].metrics`.
- In the Ossie core spec pinned at `b796238b4b296aa0817274dfef6f10d59952805b`, model-scoped metrics can reuse dataset-scoped metrics only through `AGG(dataset.metric)`. That `AGG` is a specification level contract and not a claim about any specific engine runtime.

## Where a metric lives is part of its meaning

Apache Ossie gives you two legal homes for a metric: dataset scope and model scope. The core spec is explicit that these two placements use the same metric object shape, yet they differ in what the expression is allowed to reference and what the metric is intended to represent. Dataset-scoped metrics belong to one dataset and resolve entirely inside it. Model-scoped metrics sit at the model root and can combine fields across datasets.

This difference matters in day to day modeling because many metric bugs show up as name resolution errors, or worse, as silently wrong ratios after a join. Ossie tries to prevent that by making scoping rules strict. The pinned development snapshot of the core spec, `0.3.0.dev0` in `b796238b4b296aa0817274dfef6f10d59952805b`, is explicit about what names are legal in each scope and how `AGG` is used when a metric needs to reuse another metric definition.

In this post, I will use one tiny e-commerce style fixture with an `orders` table and an `order_lines` table. We will model dataset-scoped metrics on `orders` and then define a model-scoped metric that has to be aware of `order_lines` to avoid a classic fan-out mistake. Along the way we will build a practical decision checklist, then a resolution matrix you can use to diagnose why an expression is invalid under the spec.

For broader context on working with Ossie models in real workflows, see these Dremio resources: [Apache Ossie knowledge base](https://developer.dremio.com/kb/apache-ossie/), [migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/), and [testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/).

## The fixture: orders and order lines

We need a fixture small enough to reason about by hand. The spec text we are using is about semantics and resolution rules. It does not ship with a runnable database. So the most useful artifact we can produce is a clear fixture and expected results you can verify in any SQL system, then ensure your Ossie model expresses the same intent.

### Tables and rows

**orders** has the required columns:

- `order_id`
- `order_date`
- `region`
- `status`
- `net_amount`

**order\_lines** links orders to line numbers. For this post we only need it to create duplication under joins.

```
orders
(order_id, net_amount)
(1, 100)
(2, 60)

order_lines
(order_id, line_number)
(1, 1)
(1, 2)
(2, 1)
```

From this, the true totals are easy:

- Total net amount across orders is `160`.
- Order count is `2`.
- Average order value is `160 / 2 = 80`.

The trap is the join. If you join `orders` to `order_lines`, order 1 appears twice and order 2 appears once. A naive `SUM(orders.net_amount)` over the joined rows yields `100 + 100 + 60 = 260`. The join changed the meaning of a sum over orders.

Ossie addresses this in two different places:

- In the core spec, by forcing metric expressions to reference only certain names depending on metric scope, and by introducing explicit rules for when a metric can reuse another metric through `AGG`.
- In the relational semantics draft, by defining `AGG()` as the function used to evaluate measures in a query interface, with guarantees about de-duplication based on row identity. This is a specification for a query interface, not an implementation claim.

## Dataset scope vs model scope in the Ossie core spec

The Ossie core spec defines two metric placements:

- **Dataset-scoped metrics** under `datasets[].metrics`.
- **Model-scoped metrics** under the model root `metrics`.

The spec also defines name resolution across three levels: source columns, dataset fields, and metrics. Fields are the public interface of a dataset. Keys, relationships, and model-scoped metrics reference fields rather than source columns. Dataset-scoped metrics reference their own dataset fields by unqualified name and can reference source columns only via `source.column`, with additional restrictions for measure relations.

These rules are not academic. They force you to decide whether a metric is a property of one dataset, or a cross-dataset concept that depends on relationships and join paths.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 218" width="820" height="218" role="img" aria-labelledby="o03-diagram-1-title o03-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-1-title">How names resolve by scope in Ossie</title> <desc id="o03-diagram-1-desc">Source columns: Physical columns in the dataset source table or query. Field expressions read these columns. → Dataset fields: The dataset interface. Keys, relationships, and model metrics reference fields, not source columns. → Dataset metrics: Declared under datasets[].metrics. Expressions use unqualified field names and may use source.column in limited forms. → Model metrics: Declared at the model root. Expressions use qualified dataset.field names and may reuse dataset metrics only via AGG(dataset.metric).</desc><rect x="18" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Source columns</text> <text x="28" y="89" font-size="13" fill="#23465b">Physical columns in</text> <text x="28" y="105" font-size="13" fill="#23465b">the dataset source</text> <text x="28" y="121" font-size="13" fill="#23465b">table or query. Field</text> <text x="28" y="137" font-size="13" fill="#23465b">expressions read these</text> <text x="28" y="153" font-size="13" fill="#23465b">columns.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Dataset fields</text> <text x="224" y="89" font-size="13" fill="#23465b">The dataset interface.</text><text x="224" y="105" font-size="13" fill="#23465b">Keys, relationships,</text><text x="224" y="121" font-size="13" fill="#23465b">and model metrics</text> <text x="224" y="137" font-size="13" fill="#23465b">reference fields, not</text> <text x="224" y="153" font-size="13" fill="#23465b">source columns.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Dataset metrics</text> <text x="420" y="89" font-size="13" fill="#23465b">Declared under</text> <text x="420" y="105" font-size="13" fill="#23465b">datasets[].metrics.</text><text x="420" y="121" font-size="13" fill="#23465b">Expressions use</text> <text x="420" y="137" font-size="13" fill="#23465b">unqualified field</text> <text x="420" y="153" font-size="13" fill="#23465b">names and may use</text> <text x="420" y="169" font-size="13" fill="#23465b">source.column in</text> <text x="420" y="185" font-size="13" fill="#23465b">limited forms.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Model metrics</text> <text x="616" y="89" font-size="13" fill="#23465b">Declared at the model</text> <text x="616" y="105" font-size="13" fill="#23465b">root. Expressions use</text> <text x="616" y="121" font-size="13" fill="#23465b">qualified</text> <text x="616" y="137" font-size="13" fill="#23465b">dataset.field names</text> <text x="616" y="153" font-size="13" fill="#23465b">and may reuse dataset</text> <text x="616" y="169" font-size="13" fill="#23465b">metrics only via</text> <text x="616" y="185" font-size="13" fill="#23465b">AGG(dataset.metric).</text></svg>

How names resolve by scope in Ossie

### A practical decision checklist

When you ask “where should this metric live”, I like to start with three questions. Each maps cleanly to what the spec allows.

**1) Can the metric be computed from one dataset alone**

If the expression can be written using only that dataset’s declared fields, it can live in that dataset. If it needs any other dataset field, it cannot. The spec states that a dataset-scoped metric must not reference another dataset’s field. If it must, it belongs at model scope.

**2) Do you want the metric to be queryable on the dataset relation**

The relational semantics draft maps dataset-scoped metrics to measure columns on the dataset relation, while model-scoped metrics are not exposed as measure columns in that interface. The core spec itself does not mandate any specific query exposure, yet this difference is a good modeling heuristic when you plan to publish dataset relations to SQL consumers.

**3) Does the metric represent a ratio across different inputs**

Many teams treat any ratio as “derived” and push it to model scope by default. That leads to bloated model-root metric lists. A better dividing line is whether the numerator and denominator aggregate the same base rows.

- If both parts aggregate orders, it can be dataset-scoped on `orders`.
- If one part aggregates orders and the other aggregates order lines, or customers, or tickets, it is cross-dataset and belongs at model scope.

This distinction also keeps you honest about averages. An “average order value” computed as `SUM(net_amount) / COUNT(order_id)` is an average over orders. A ratio like `SUM(net_amount) / COUNT(order_lines)` is not an average order value. It is revenue per line. Same shape, different meaning.

## Build the Ossie model: datasets, fields, relationships

The spec snapshot we are using is `0.3.0.dev0` and is labeled draft and mutable. That matters because you should treat this as development behavior, not as something every tool supports today. For this post, we stay inside what the core spec defines for metric scoping and name resolution.

### Minimal model YAML

This model defines two datasets, `orders` and `order_lines`, plus a relationship. The key point is that the relationship columns are dataset field names, not source columns. The spec is explicit that `relationships[].from_columns` and `relationships[].to_columns` name fields declared in those datasets.

```yaml
version: 0.3.0.dev0
name: commerce_orders

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
      - name: region
        expression:
          sql: region
        datatype: String
      - name: status
        expression:
          sql: status
        datatype: String
      - name: net_amount
        expression:
          sql: net_amount
        datatype: Decimal

  - name: order_lines
    source: sales.public.order_lines
    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
      - name: line_number
        expression:
          sql: line_number
        datatype: Integer

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
```

A few details here are doing work for us:

- Each dataset declares fields. The spec notes that a dataset with no fields “exposes nothing to keys, relationships, or model-scoped metrics.”
- We declared `orders.primary_key`. In the relational semantics draft, `primary_key` is cited as a natural source of row identity for measures. The core spec itself does not require a query engine to use it that way, yet the declaration is still valuable for interoperability.
- We kept the model short so expression resolution is obvious.

## Dataset-scoped metrics on orders

A dataset-scoped metric belongs to one dataset and its expression resolves entirely within it. The core spec is strict about what names are legal in that expression:

- Unqualified names must be declared fields of the dataset.
- Source columns must be qualified as `source.column`.
- A dataset-scoped metric must not reference another dataset’s fields.

For our fixture, the simplest useful metrics are:

- `total_net_amount` as `SUM(net_amount)`
- `order_count` as `COUNT(order_id)`
- `avg_order_value` as `SUM(net_amount) / COUNT(order_id)`
```yaml
datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
      - name: region
        expression:
          sql: region
      - name: status
        expression:
          sql: status
      - name: net_amount
        expression:
          sql: net_amount

    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)
        datatype: Decimal
        description: Sum of net_amount across order rows.

      - name: order_count
        expression:
          sql: COUNT(order_id)
        datatype: Integer
        description: Count of order rows.

      - name: avg_order_value
        expression:
          sql: SUM(net_amount) / COUNT(order_id)
        datatype: Decimal
        description: Average net_amount per order row.
```

This is a good fit for dataset scope because the metric definitions need only order level data. If your team later adds a field like `is_completed` derived from `status`, these metrics still resolve, because they reference stable field names.

### Expected results on the fixture

Using the fixture values:

- `orders.total_net_amount` should be `160`.
- `orders.order_count` should be `2`.
- `orders.avg_order_value` should be `80`.

These expected values are independent of any specific engine. They are a direct consequence of the fixture definition.

## The diagnostic core: name resolution and why expressions fail

Most “metric scope” confusion shows up as one of these symptoms:

- A dataset metric references another dataset by accident.
- A model metric uses unqualified field names and collides, or resolves nowhere.
- A metric tries to reference another metric directly, which the spec disallows except through a very specific `AGG` form.

The core spec’s name resolution section lays out a clean mental model:

- Field expressions read source columns.
- Metrics read fields.
- Model-level constructs do not reach through a dataset to its source columns.

Here is a concrete matrix you can use during review. Each row is an expression form. Each column is where the expression appears. “Valid” here means valid per the spec rules in this snapshot.

| Expression form | Field expression   in a dataset | Dataset-scoped metric   in that dataset | Model-scoped metric   at model root |
| --- | --- | --- | --- |
| `net_amount` | Valid (source column reference) | Valid only if `net_amount` is a declared field | Invalid, must qualify as `orders.net_amount` |
| `orders.net_amount` | Invalid, field expressions cannot reference other fields or datasets | Invalid, dataset metrics use unqualified field names | Valid |
| `source.net_amount` | Not applicable in field expressions, fields name source columns without `source.` | Valid (names a source column of this dataset) | Invalid, model metrics cannot reference source columns |
| `SUM(net_amount)` | Invalid, fields must be scalar with no aggregations | Valid | Invalid, must be `SUM(orders.net_amount)` |
| `SUM(orders.net_amount)` | Invalid | Invalid | Valid |
| `orders.total_net_amount` | Invalid | Invalid, dataset metric cannot reference a metric directly | Invalid, model metric cannot reference a dataset metric directly |
| `AGG(orders.total_net_amount)` | Invalid | Invalid, dataset metrics do not use this form for other metrics | Valid (allowed reuse mechanism) |

The two rows involving `orders.total_net_amount` are where many teams trip. The spec states that model-scoped metrics may evaluate a dataset-scoped metric only through `AGG(dataset.metric)`. A bare reference to a dataset metric is not supported. This is intentional. It prevents a model-scoped metric from accidentally treating a metric like a row level value.

## When model scope is required: cross-dataset concepts

Now let’s define a metric that truly depends on another dataset. We will compute revenue per line, which mixes order revenue with line counts. This is not the same as average order value. It answers a different question and it depends on `order_lines`.

We need two components:

- Total revenue, which is order level.
- Total line count, which is line level.

Even before writing Ossie YAML, you can see why dataset scope is not enough. If you put this metric on `orders`, it needs `order_lines`. The core spec says that is invalid for a dataset-scoped metric. The metric belongs at model scope, where the expression can reference `orders.net_amount` and `order_lines.line_number` using fully qualified names.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 235" width="820" height="235" role="img" aria-labelledby="o03-diagram-2-title o03-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-2-title">Why revenue per line forces model scope</title> <desc id="o03-diagram-2-desc">Need two grains: Revenue is at order grain. Lines are at order_line grain. → Join creates duplication risk: Orders joined to lines duplicates order rows, so naive sums over joined rows inflate order revenue. → Scope boundary: Dataset-scoped metrics cannot reference another dataset. Cross-dataset ratios belong at model scope. → Model metric expression: Define revenue_per_line as SUM(orders.net_amount) / COUNT(order_lines.line_number) using qualified field references.</desc><rect x="18" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Need two grains</text> <text x="28" y="106" font-size="13" fill="#23465b">Revenue is at order</text> <text x="28" y="122" font-size="13" fill="#23465b">grain. Lines are at</text> <text x="28" y="138" font-size="13" fill="#23465b">order_line grain.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Join creates</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">duplication risk</text> <text x="224" y="106" font-size="13" fill="#23465b">Orders joined to lines</text> <text x="224" y="122" font-size="13" fill="#23465b">duplicates order rows,</text><text x="224" y="138" font-size="13" fill="#23465b">so naive sums over</text> <text x="224" y="154" font-size="13" fill="#23465b">joined rows inflate</text> <text x="224" y="170" font-size="13" fill="#23465b">order revenue.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Scope boundary</text> <text x="420" y="106" font-size="13" fill="#23465b">Dataset-scoped metrics</text> <text x="420" y="122" font-size="13" fill="#23465b">cannot reference</text> <text x="420" y="138" font-size="13" fill="#23465b">another dataset.</text><text x="420" y="154" font-size="13" fill="#23465b">Cross-dataset ratios</text> <text x="420" y="170" font-size="13" fill="#23465b">belong at model scope.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Model metric</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">expression</text> <text x="616" y="106" font-size="13" fill="#23465b">Define</text> <text x="616" y="122" font-size="13" fill="#23465b">revenue_per_line as</text> <text x="616" y="138" font-size="13" fill="#23465b">SUM(orders.net_amount)</text> <text x="616" y="154" font-size="13" fill="#23465b">/ COUNT(order_lines.li</text> <text x="616" y="170" font-size="13" fill="#23465b">ne_number) using</text> <text x="616" y="186" font-size="13" fill="#23465b">qualified field</text> <text x="616" y="202" font-size="13" fill="#23465b">references.</text></svg>

Why revenue per line forces model scope

### Define a model-scoped metric using dataset fields

```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(orders.net_amount) / COUNT(order_lines.line_number)
    datatype: Decimal
    description: Revenue divided by the number of order lines.
```

This is legal at model scope because model-scoped metric expressions can combine fields across datasets using `dataset.field` references. The spec also states model-scoped metrics cannot reference source columns, so we stick to fields.

On the fixture, the expected result is:

- Total revenue is `160`.
- Total lines is `3`.
- Revenue per line is `160 / 3`, which is approximately `53.3333`.

Notice what we avoided. If we had tried to put this in `orders.metrics` as:

```yaml
metrics:
  - name: revenue_per_line
    expression:
      sql: SUM(net_amount) / COUNT(order_lines.line_number)
```

That fails the dataset-scoped metric rule because it references another dataset. Dataset scope is not “the default place to put metrics.” Dataset scope is where a metric can stand on its own dataset relation.

## Reusing dataset metrics from model metrics using AGG

Model scope is also where you build a curated vocabulary of cross-dataset metrics. The spec allows model-scoped metrics to reuse dataset-scoped metrics, yet only through a specific mechanism: `AGG(dataset.metric)`, where the argument is a single dataset metric reference and the call has no `FILTER (WHERE ...)` clause.

The spec is also explicit about what is not allowed:

- You cannot refer to a dataset-scoped metric as `orders.total_net_amount` without wrapping it in `AGG`.
- You cannot apply `AGG` to a field in a model-scoped metric. In that scope, `AGG` is reserved for evaluating a dataset-scoped metric reference.
- You cannot apply `AGG` to a model-scoped metric.

This gives you a clean layering: dataset-scoped metrics define reusable measures on one dataset. Model-scoped metrics can use those as building blocks.

### Example: average order value as a model-scoped metric that reuses dataset metrics

We already have `orders.total_net_amount` and `orders.order_count` as dataset metrics. A model-scoped metric can reuse them:

```yaml
metrics:
  - name: avg_order_value_model
    expression:
      sql: AGG(orders.total_net_amount) / AGG(orders.order_count)
    datatype: Decimal
    description: Average order value computed from dataset-scoped metrics.
```

Is this better than keeping `avg_order_value` at dataset scope. Sometimes yes. If you want one canonical average order value at the model layer, this pattern lets you keep the core measures on `orders` and define curated ratios at model scope.

Is it required. No. It is a modeling choice.

On the fixture, the expected result remains `80`.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o03-diagram-3-title o03-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-3-title">Reusing dataset metrics safely from model metrics</title> <desc id="o03-diagram-3-desc">Base measures on the dataset: Define orders.total_net_amount and orders.order_count as dataset-scoped metrics. → No direct metric reference: Model metrics cannot use a bare orders.total_net_amount reference. The spec disallows it. → AGG as the reuse gate: Model metrics may reuse dataset metrics only as AGG(orders.total_net_amount). → Derived ratio at model scope: Define avg_order_value_model as AGG(orders.total_net_amount) / AGG(orders.order_count).</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Base measures on</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">the dataset</text> <text x="28" y="106" font-size="13" fill="#23465b">Define orders.total_ne</text> <text x="28" y="122" font-size="13" fill="#23465b">t_amount and</text> <text x="28" y="138" font-size="13" fill="#23465b">orders.order_count as</text> <text x="28" y="154" font-size="13" fill="#23465b">dataset-scoped</text> <text x="28" y="170" font-size="13" fill="#23465b">metrics.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">No direct metric</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">reference</text> <text x="224" y="106" font-size="13" fill="#23465b">Model metrics cannot</text> <text x="224" y="122" font-size="13" fill="#23465b">use a bare orders.tota</text> <text x="224" y="138" font-size="13" fill="#23465b">l_net_amount</text> <text x="224" y="154" font-size="13" fill="#23465b">reference. The spec</text> <text x="224" y="170" font-size="13" fill="#23465b">disallows it.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">AGG as the reuse</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">gate</text> <text x="420" y="106" font-size="13" fill="#23465b">Model metrics may</text> <text x="420" y="122" font-size="13" fill="#23465b">reuse dataset metrics</text> <text x="420" y="138" font-size="13" fill="#23465b">only as AGG(orders.tot</text> <text x="420" y="154" font-size="13" fill="#23465b">al_net_amount).</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Derived ratio at</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">model scope</text> <text x="616" y="106" font-size="13" fill="#23465b">Define</text> <text x="616" y="122" font-size="13" fill="#23465b">avg_order_value_model</text> <text x="616" y="138" font-size="13" fill="#23465b">as AGG(orders.total_ne</text> <text x="616" y="154" font-size="13" fill="#23465b">t_amount) / AGG(orders</text><text x="616" y="170" font-size="13" fill="#23465b">.order_count).</text></svg>

Reusing dataset metrics safely from model metrics

## The join trap in practice: why metric scope and evaluation semantics meet

So far, scope decisions were driven by “can I reference the names I need.” In real analytics systems, the harder question is “will this metric stay correct when a user joins other tables.” The Ossie documents you have in the upstream documentation handle that question in two layers:

- The core spec defines how you declare metrics and what expressions are allowed where, including `AGG(dataset.metric)` as the legal reuse mechanism for model-scoped metrics.
- The relational semantics draft specifies a query interface where dataset-scoped metrics are measures and are evaluated using `AGG()` with correctness guarantees.

Here is the key connection to scope:

- If a metric is dataset-scoped, the relational semantics draft treats it as a measure column on that dataset relation. That measure is evaluated through `AGG()` in consuming queries.
- If a metric is model-scoped, the relational semantics draft says model-scoped metrics are not exposed as measure columns in that interface. They have no declared home relation there.

This means dataset-scoped metrics are the ones that participate directly in the “measure” contract described in the relational semantics draft. That contract centers on a row identity that prevents join duplication from inflating measures. The draft defines evaluation semantics based on the set of source rows that an output group derives from, and it states guarantees including slice and dice responsiveness and no duplication across joins.

This post does not claim any specific engine implements those guarantees. It is still valuable as a modeling guide because it tells you what Ossie is trying to standardize at the query interface level. Dataset scope aligns naturally with that measure concept. Model scope aligns with cross-dataset calculations that might need a deliberate home relation in a query layer, or a wide table interface, depending on the consumer.

### A concrete sanity check using the fixture

Take `orders.total_net_amount`. If a consumer query joins orders to order\_lines, we already saw that a raw `SUM(orders.net_amount)` over joined rows yields `260` and is wrong for total order revenue.

The relational semantics draft describes a different consumption pattern: measures are evaluated through `AGG(measure)` so that joins do not inflate results. In that world, the measure’s row identity prevents the duplicate joined rows from being counted twice. Again, that is a spec statement about the query interface, not a runtime promise from Dremio or any other system.

So how does this relate back to scoping. If you keep total revenue as a dataset-scoped metric, it can become a measure in a dataset relation. If you instead define total revenue at model scope as `SUM(orders.net_amount)`, that metric is not a dataset measure in the relational interface draft. A tool could still compute it, yet it would be outside the measure contract described in that document.

Scope does not magically fix fan-out. Scope does determine whether you can participate in a measure based query interface that is designed to avoid fan-out errors.

## Common modeling mistakes and how the spec helps you catch them

### Mistake 1: putting cross-dataset metrics on a dataset

This is the most common. Someone wants “revenue per customer” and writes it inside `orders.metrics` because it feels like an order metric. The spec includes an explicit invalid example of this pattern, where the dataset-scoped metric references `customers.id` and is therefore invalid by rule. The fix is to move it to model scope, or to fold the join into a dataset source relation in a separate modeling step.

In our fixture world, the analogous mistake is trying to define revenue per line on `orders`. It needs `order_lines`. It belongs at model scope.

### Mistake 2: using unqualified names in model metrics

Model-scoped metrics must qualify fields as `dataset.field`. If you write `SUM(net_amount)` at model scope, the spec says that is invalid because model-scoped metrics reference fields by multi-part name. This avoids ambiguity when two datasets have the same field name.

Practical diagnostic rule: if your expression is in the model root `metrics` array, scan for any bare identifiers. They should almost always be qualified with a dataset name. The exception is function names, literals, and keywords.

### Mistake 3: treating ratios as averages

This shows up in executive dashboards all the time. Teams compute something like:

```sql
SUM(orders.net_amount) / COUNT(order_lines.line_number)
```

and label it “Average Order Value.” That metric is revenue per line, not average order value. The proper average order value is:

```sql
SUM(orders.net_amount) / COUNT(orders.order_id)
```

In Ossie terms:

- The true average order value can be dataset-scoped on orders.
- Revenue per line is inherently cross-dataset in our model and belongs at model scope.

Scope becomes a forcing function. It nudges you to name and define cross-dataset ratios explicitly, rather than hiding them inside an orders metric list where a consumer expects order grain meaning.

## A hands-on validation protocol you can run in any environment

The upstream documentation define the interchange format and the semantics. They do not prescribe a command line tool or a required validator invocation. So instead of inventing commands, here is a protocol you can apply with whatever tools you already use to validate Ossie YAML and to query your warehouse tables.

### Protocol steps

1. **Load the fixture rows** into two tables named by your `source` pointers. Use any method your database supports. Omitted detail: the exact load statements depend on the database.
2. **Verify baseline numbers** directly on `orders` without joins:
	```sql
	SELECT
	  SUM(net_amount) AS total_net_amount,
	  COUNT(order_id) AS order_count,
	  SUM(net_amount) / COUNT(order_id) AS avg_order_value
	FROM orders;
	```
	Expected result on the fixture: `160`, `2`, `80`.
3. **Demonstrate the fan-out trap** by joining to `order_lines`:
	```sql
	SELECT
	  SUM(o.net_amount) AS sum_over_joined_rows
	FROM orders o
	JOIN order_lines l ON o.order_id = l.order_id;
	```
	Expected result on the fixture: `260`.
4. **Verify the cross-dataset ratio** for revenue per line:
	```sql
	SELECT
	  SUM(o.net_amount) AS revenue,
	  COUNT(l.line_number) AS line_count,
	  SUM(o.net_amount) / COUNT(l.line_number) AS revenue_per_line
	FROM orders o
	JOIN order_lines l ON o.order_id = l.order_id;
	```
	Expected result on the fixture: revenue `160`, line\_count `3`, revenue\_per\_line `160/3`.
5. **Review Ossie expression legality** using the matrix earlier in this post. This is a spec compliance check. If a metric expression violates the scoping rules, fix the YAML rather than relying on a consumer to interpret intent.

What this protocol gives you is confidence that your metric definitions match the business meaning you intend, before you bring any semantic layer implementation into the picture.

## How I decide the “right” home for a metric in Ossie

There is no single right answer for every team, yet the spec does give you hard boundaries that lead to consistent decisions.

### Put it in dataset scope when the dataset owns the grain

If the metric is naturally defined at the dataset’s grain, dataset scope is the right home. Total revenue over orders belongs to orders. Order count belongs to orders. A completion rate defined as completed orders divided by total orders also belongs to orders, assuming all inputs are order fields.

Dataset scope also keeps metrics close to the fields they use. Since fields and dataset metrics share one namespace within a dataset, you also get an early collision check if you accidentally define a metric name that overlaps a field name.

### Put it in model scope when the metric needs a relationship to mean anything

If the metric needs data from more than one dataset, model scope is the spec compliant home. Even if you think of it as an “orders metric,” Ossie cares about what the expression references, not which dashboard it appears on.

Model scope is also where you can use the explicit metric reuse pattern `AGG(dataset.metric)`. That gives you a way to avoid duplicating definitions and it preserves the idea that dataset metrics are the base measures.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 251" width="820" height="251" role="img" aria-labelledby="o03-diagram-4-title o03-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o03-diagram-4-title">Scope driven debugging flow for a failing metric expression</title> <desc id="o03-diagram-4-desc">Locate the metric home: Check whether the metric is under datasets[].metrics or model-root metrics. → Check identifier shape: Dataset metrics should reference fields unqualified. Model metrics should qualify as dataset.field. → Check metric reuse rules: Only model metrics may use AGG(dataset.metric). Dataset metrics cannot reference other metrics that way. → Fix by moving or rewriting: If references cross datasets, move to model scope. If you need reuse, define dataset metrics and combine them at model scope with AGG(dataset.metric).</desc><rect x="18" y="38" width="174" height="203" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Locate the metric</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">home</text> <text x="28" y="106" font-size="13" fill="#23465b">Check whether the</text> <text x="28" y="122" font-size="13" fill="#23465b">metric is under</text> <text x="28" y="138" font-size="13" fill="#23465b">datasets[].metrics or</text> <text x="28" y="154" font-size="13" fill="#23465b">model-root metrics.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="203" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Check identifier</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">shape</text> <text x="224" y="106" font-size="13" fill="#23465b">Dataset metrics should</text> <text x="224" y="122" font-size="13" fill="#23465b">reference fields</text> <text x="224" y="138" font-size="13" fill="#23465b">unqualified. Model</text> <text x="224" y="154" font-size="13" fill="#23465b">metrics should qualify</text> <text x="224" y="170" font-size="13" fill="#23465b">as dataset.field.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="203" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Check metric reuse</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">rules</text> <text x="420" y="106" font-size="13" fill="#23465b">Only model metrics may</text> <text x="420" y="122" font-size="13" fill="#23465b">use</text> <text x="420" y="138" font-size="13" fill="#23465b">AGG(dataset.metric).</text><text x="420" y="154" font-size="13" fill="#23465b">Dataset metrics cannot</text> <text x="420" y="170" font-size="13" fill="#23465b">reference other</text> <text x="420" y="186" font-size="13" fill="#23465b">metrics that way.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="203" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Fix by moving or</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">rewriting</text> <text x="616" y="106" font-size="13" fill="#23465b">If references cross</text> <text x="616" y="122" font-size="13" fill="#23465b">datasets, move to</text> <text x="616" y="138" font-size="13" fill="#23465b">model scope. If you</text> <text x="616" y="154" font-size="13" fill="#23465b">need reuse, define</text> <text x="616" y="170" font-size="13" fill="#23465b">dataset metrics and</text> <text x="616" y="186" font-size="13" fill="#23465b">combine them at model</text> <text x="616" y="202" font-size="13" fill="#23465b">scope with</text> <text x="616" y="218" font-size="13" fill="#23465b">AGG(dataset.metric).</text></svg>

Scope driven debugging flow for a failing metric expression

## Sources

- [Apache Ossie core spec (pinned revision b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Relational Query Interface for Ossie Models (pinned revision b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/relational_semantics.md)
- [Significant specification changes (pinned revision b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio developer knowledge base: Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio blog: Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio blog: Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## Continue with the next example

- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Writing Portable SQL Expressions in Apache Ossie](https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/)