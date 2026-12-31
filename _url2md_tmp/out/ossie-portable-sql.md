---
title: "Portable SQL Expressions in Apache Ossie"
url: "https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/"
requestedUrl: "https://www.dremio.com/blog/writing-portable-sql-expressions-in-apache-ossie/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/writing-portable-sql-expressions-in-apache-ossie.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:09+00:00"
summary: "Write portable OSSIE_SQL_2026 expressions in Apache Ossie, keep vendor dialects separate, and validate semantics with deterministic fixtures."
adapter: "generic"
capturedAt: "2026-12-31T05:14:18.307Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Portable SQL Expressions in Apache Ossie

Portable SQL in Apache Ossie means you write one expression once, in one defined expression language, and every consumer that implements that language can interpret it the same way. In the current pinned development snapshot (`b796238b4b296aa0817274dfef6f10d59952805b`), that portable expression language is `OSSIE_SQL_2026`, and it lives only in an expression object’s top-level `sql` field. Vendor dialect strings belong somewhere else, and Ossie treats them as opaque.

This post focuses on writing expressions that stay portable across engines and tools, while still keeping vendor specific spellings around for round trips and migrations. The goal is fewer “same model, different numbers” moments when a model moves from one system to another.

For broader Ossie context, start with the [Apache Ossie knowledge base](https://developer.dremio.com/kb/apache-ossie/). For the Dremio oriented workflow around moving and verifying models, also see [Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/) and [Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/).

## TL;DR

- Portable SQL goes in `expression.sql` and uses `OSSIE_SQL_2026` semantics.
- `expression.nonportable_dialects` is optional metadata for vendor spellings, and implementations may ignore it.
- There is no implied fallback from `nonportable_dialects` to portable `sql`. If you omit `sql`, you have no portable meaning.
- Field expressions are scalar and can only read source columns from the dataset’s `source`. Metrics are where aggregates live.
- In this development snapshot, semantics were tightened for `ROUND`, `DATEDIFF`, and `GREATEST` / `LEAST` with `NULL` arguments, because engines differ.

## What “portable” means in Ossie expressions

The Ossie core spec calls out one expression language whose semantics the specification defines: `OSSIE_SQL_2026`. The important detail is where that language appears. It is written in an expression’s top-level `sql`, not as a dialect entry. Every `dialect` value in dialect lists is treated as a vendor or third party expression language that Ossie treats as opaque, and implementations may ignore it. Registering a dialect value does not imply it is supported for querying.

That split is intentional. You can preserve vendor specific syntax for round trips, but your portable contract lives in one place.

The core spec also makes the portability boundary explicit: core semantics must not depend on extension areas, including nonportable dialect variants. A conforming implementation must not need to read `nonportable_extensions` to produce the behavior the specification defines, and behavior defined only through extensions is nonportable and must not be presented as portable Ossie behavior.

Everything in this post is grounded in the pinned development version of the spec. The spec labels `0.3.0.dev0` as draft and mutable, so treat these rules as development behavior tied to the snapshot, not as a guarantee for every downstream tool.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 234" width="820" height="234" role="img" aria-labelledby="o04-diagram-1-title o04-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-1-title">Portable vs nonportable expression paths in Ossie</title> <desc id="o04-diagram-1-desc">Authoring: Write portable meaning in expression.sql using OSSIE_SQL_2026 semantics, optionally add vendor spellings in expression.nonportable_dialects. → Validation: Schema requires at least one of sql or nonportable_dialects, but portability review requires sql because nonportable entries are opaque. → Consumption: A conforming consumer reads sql as the portable contract and may ignore nonportable_dialects entirely. → Translation: If targeting an engine with different semantics, the translator emits equivalent SQL that preserves OSSIE_SQL_2026 meaning.</desc><rect x="18" y="38" width="174" height="186" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Authoring</text> <text x="28" y="89" font-size="13" fill="#23465b">Write portable meaning</text> <text x="28" y="105" font-size="13" fill="#23465b">in expression.sql</text> <text x="28" y="121" font-size="13" fill="#23465b">using OSSIE_SQL_2026</text> <text x="28" y="137" font-size="13" fill="#23465b">semantics, optionally</text> <text x="28" y="153" font-size="13" fill="#23465b">add vendor spellings</text> <text x="28" y="169" font-size="13" fill="#23465b">in expression.nonporta</text> <text x="28" y="185" font-size="13" fill="#23465b">ble_dialects.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="186" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Validation</text> <text x="224" y="89" font-size="13" fill="#23465b">Schema requires at</text> <text x="224" y="105" font-size="13" fill="#23465b">least one of sql or</text> <text x="224" y="121" font-size="13" fill="#23465b">nonportable_dialects,</text><text x="224" y="137" font-size="13" fill="#23465b">but portability review</text> <text x="224" y="153" font-size="13" fill="#23465b">requires sql because</text> <text x="224" y="169" font-size="13" fill="#23465b">nonportable entries</text> <text x="224" y="185" font-size="13" fill="#23465b">are opaque.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="186" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Consumption</text> <text x="420" y="89" font-size="13" fill="#23465b">A conforming consumer</text> <text x="420" y="105" font-size="13" fill="#23465b">reads sql as the</text> <text x="420" y="121" font-size="13" fill="#23465b">portable contract and</text> <text x="420" y="137" font-size="13" fill="#23465b">may ignore</text> <text x="420" y="153" font-size="13" fill="#23465b">nonportable_dialects</text> <text x="420" y="169" font-size="13" fill="#23465b">entirely.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="186" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Translation</text> <text x="616" y="89" font-size="13" fill="#23465b">If targeting an engine</text> <text x="616" y="105" font-size="13" fill="#23465b">with different</text> <text x="616" y="121" font-size="13" fill="#23465b">semantics, the</text> <text x="616" y="137" font-size="13" fill="#23465b">translator emits</text> <text x="616" y="153" font-size="13" fill="#23465b">equivalent SQL that</text> <text x="616" y="169" font-size="13" fill="#23465b">preserves</text> <text x="616" y="185" font-size="13" fill="#23465b">OSSIE_SQL_2026</text> <text x="616" y="201" font-size="13" fill="#23465b">meaning.</text></svg>

Portable vs nonportable expression paths in Ossie

### The expression object has an exact structure

Both fields and metrics use an `expression` object. The spec defines a strict contract:

- `sql` is the primary portable form, written in `OSSIE_SQL_2026`.
- `nonportable_dialects` is optional and may carry vendor specific variants.
- At least one of `sql` or `nonportable_dialects` must be present. Either may stand alone.
- The top-level `sql` is the only portable form. A `nonportable_dialects` entry never stands in for it.

That last point is where many portability mistakes start. If you ship a model that only has vendor dialect expressions, you might still have a usable model inside one product, but you did not ship a portable meaning through Ossie.

### No implied fallback, and no “portable by coincidence”

Ossie treats every entry in `nonportable_dialects` as opaque. In this development version’s change history, an `OSSIE_SQL_2026` entry in `nonportable_dialects` is explicitly called out as opaque too. If you put what you think is portable SQL inside `nonportable_dialects`, you still do not have a portable expression unless the same text is in `sql`.

So when you review a model for portability, scan for missing `sql`. Do not assume that a dialect entry will be interpreted, even if the dialect string looks familiar.

### A portable model is about more than syntax

Even with the same surface syntax, engines can return different results when semantics are underspecified. The spec changes call out several places where real differences showed up in practice and the portable semantics were tightened:

- `ROUND(x, d)` ties: half away from zero.
- `/` division: true division, even for integers.
- `DATEDIFF(part, start, end)`: counts *boundaries crossed*.
- `GREATEST` and `LEAST`: follow SQL optional feature T054 behavior and return `NULL` if any argument is `NULL`.

Portable SQL, in the Ossie sense, is portable meaning. The syntax is the vehicle.

## Build a small fixture you can reason about

Portability work goes smoother when you have a tiny fixture that forces edge cases. This post uses the provided minimal fixture with two tables:

| Table | Rows |
| --- | --- |
| `orders` | `(order_id=1, net_amount=100)`   `(order_id=2, net_amount=60)` |
| `order_lines` | `(order_id=1, line_id=1)`   `(order_id=1, line_id=2)`   `(order_id=2, line_id=1)` |

The fixture is intentionally small so you can predict outputs without running anything. It also exposes a classic semantic modeling problem: fan out when you join `orders` to `order_lines`. If you sum `orders.net_amount` after a join, order 1 repeats twice and the sum becomes `260` instead of `160`.

Ossie’s core spec spends a lot of energy on name resolution and metric scoping rules that help tools keep semantics straight. Portable SQL expressions are one part of that. Writing them with the right scoping is the other part.

## Start with the core: datasets, fields, and relationships

In `0.3.0.dev0`, a standalone document represents exactly one semantic model. The document must contain `version`, `name`, and a non-empty `datasets` array. Earlier dev snapshots used a `semantic_model` wrapper, but this snapshot accepts only the flat document shape.

Here is a minimal model that expresses the fixture and sets up a relationship. The expressions shown are portable because they use `expression.sql`.

```yaml
version: 0.3.0.dev0
name: portable_sql_demo

datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: net_amount
        datatype: Decimal
        expression:
          sql: net_amount

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: line_id
        datatype: Integer
        expression:
          sql: line_id

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
```

There are a few portability relevant details packed into that YAML.

### Structured sources reduce identifier ambiguity

The core spec allows `source` to be a string, or an object with `kind`. A `kind: table` source names the table by parts, with each part taken literally as stored. That avoids inventing quoting rules inside the model file, especially when a name contains a dot.

A consumer must reject a `source` whose `kind` it does not support. That is a portability constraint that sits outside SQL. If you need maximum interchange, document the kinds your consumers accept, and do not treat string sources as universally understood because the spec says their interpretation is consumer specific.

### Relationships name fields, not source columns

In this development snapshot, relationship `from_columns` and `to_columns` contain field names declared in the datasets, not columns in the underlying tables. The spec calls this out explicitly, and the change history flags it as a breaking change within the unreleased development schema because earlier tools disagreed on what the names meant.

That design choice matters for portable SQL because it pushes you toward a stable interface. You can rename or rewrite a field expression without rewriting every relationship and metric that depends on it.

### Cardinality is informational

The relationship `cardinality` field can be `ManyToOne`, `OneToMany`, or `OneToOne`, defaulting to `ManyToOne`. The spec is clear that cardinality does not imply referential integrity, join type, or filter propagation. It is useful metadata, but it is not a substitute for correct metric definitions.

## Portable SQL for fields: keep it scalar and source scoped

A field expression is a scalar SQL expression with no aggregations. In Ossie, a dataset’s fields define the public interface of the dataset. Field expressions can only read columns of the dataset’s `source`, the way a view’s select list can only reference columns from its from clause.

The spec also draws a boundary around measures. A field expression must not refer to a measure column of the source, because a field is never a measure. Measure evaluation belongs in metrics.

Here are a few field patterns that stay portable based on the examples and rules in the core spec.

### Case normalization with LOWER

The spec includes `LOWER(email)` in a multi-dialect field example. That gives a safe baseline for portable case normalization where your target engines all support a lowercasing function in their SQL dialect. In Ossie, you place the portable form in `sql`.

```yaml
- name: email_normalized
  datatype: String
  expression:
    sql: LOWER(email)
```

Notice what is missing: casts. The spec’s cast spellings appear only in `nonportable_dialects` examples, such as `::VARCHAR` and `SAFE_CAST(... AS STRING)`. The pinned sources provided for this post do not define a portable cast syntax, so treat casting as something you either avoid in the portable layer or express through other portable constructs your consumers agree on.

### Concatenation with ||

The spec’s computed field example uses string concatenation with `||`. That gives you a portable-looking way to compose strings in the portable layer, again assuming your consumers translate `OSSIE_SQL_2026` to their target engines.

```yaml
- name: order_label
  datatype: String
  expression:
    sql: "'order_' || CAST(order_id AS VARCHAR)"
```

This example also exposes a common risk: concatenating strings and integers often needs explicit casting on some engines. Since the upstream documentation here do not define portable cast syntax, the safest portable approach is to avoid this pattern unless your translator layer defines how to lower it.

### Portable SQL vs vendor spellings in the same field

The spec’s multi-dialect field example shows the intended structure for carrying vendor spellings alongside portable SQL. The shape is exact: `nonportable_dialects` is a list of objects, each object has a `dialect` string and an `expression` string.

```yaml
- name: email_normalized
  expression:
    sql: LOWER(email)
    nonportable_dialects:
      - dialect: SNOWFLAKE
        expression: LOWER(email)::VARCHAR
      - dialect: BIGQUERY
        expression: SAFE_CAST(LOWER(email) AS STRING)
```

Two practical rules come out of the spec text:

- Do not depend on any `dialect` entry being interpreted. Implementations may ignore them.
- Do not treat these vendor spellings as a fallback for missing `sql`. The top-level `sql` is the only portable form.

If you want a model to be portable, treat `nonportable_dialects` as documentation and round trip support, not as an execution path.

## Portable SQL for metrics: aggregates live here, and scoping is strict

Metrics are where aggregation belongs. Ossie splits metrics into two placements with the same internal structure:

- **Dataset-scoped metrics** in `datasets[].metrics`, which resolve entirely within one dataset.
- **Model-scoped metrics** at the model root `metrics`, which can span datasets through relationships.

Portable SQL here is still written in `expression.sql`. The portability pitfalls are usually scoping mistakes, not syntax mistakes.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 250" width="820" height="250" role="img" aria-labelledby="o04-diagram-2-title o04-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-2-title">Name resolution and metric scoping flow</title> <desc id="o04-diagram-2-desc">Fields: Field expressions read only source columns from the dataset source and remain scalar with no aggregates. → Dataset metrics: Dataset-scoped metrics aggregate dataset fields by unqualified names and may reference physical columns as source.column. → Model metrics: Model-scoped metrics aggregate across datasets using qualified dataset.field references and can reuse dataset metrics via AGG(dataset.metric). → Result reasoning: These scoping rules prevent silent meaning changes when fields are added or when joins introduce duplication.</desc><rect x="18" y="38" width="174" height="202" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Fields</text> <text x="28" y="89" font-size="13" fill="#23465b">Field expressions read</text> <text x="28" y="105" font-size="13" fill="#23465b">only source columns</text> <text x="28" y="121" font-size="13" fill="#23465b">from the dataset</text> <text x="28" y="137" font-size="13" fill="#23465b">source and remain</text> <text x="28" y="153" font-size="13" fill="#23465b">scalar with no</text> <text x="28" y="169" font-size="13" fill="#23465b">aggregates.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="202" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Dataset metrics</text> <text x="224" y="89" font-size="13" fill="#23465b">Dataset-scoped metrics</text> <text x="224" y="105" font-size="13" fill="#23465b">aggregate dataset</text> <text x="224" y="121" font-size="13" fill="#23465b">fields by unqualified</text> <text x="224" y="137" font-size="13" fill="#23465b">names and may</text> <text x="224" y="153" font-size="13" fill="#23465b">reference physical</text> <text x="224" y="169" font-size="13" fill="#23465b">columns as</text> <text x="224" y="185" font-size="13" fill="#23465b">source.column.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="202" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Model metrics</text> <text x="420" y="89" font-size="13" fill="#23465b">Model-scoped metrics</text> <text x="420" y="105" font-size="13" fill="#23465b">aggregate across</text> <text x="420" y="121" font-size="13" fill="#23465b">datasets using</text> <text x="420" y="137" font-size="13" fill="#23465b">qualified</text> <text x="420" y="153" font-size="13" fill="#23465b">dataset.field</text> <text x="420" y="169" font-size="13" fill="#23465b">references and can</text> <text x="420" y="185" font-size="13" fill="#23465b">reuse dataset metrics</text> <text x="420" y="201" font-size="13" fill="#23465b">via</text> <text x="420" y="217" font-size="13" fill="#23465b">AGG(dataset.metric).</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="202" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Result reasoning</text> <text x="616" y="89" font-size="13" fill="#23465b">These scoping rules</text> <text x="616" y="105" font-size="13" fill="#23465b">prevent silent meaning</text> <text x="616" y="121" font-size="13" fill="#23465b">changes when fields</text> <text x="616" y="137" font-size="13" fill="#23465b">are added or when</text> <text x="616" y="153" font-size="13" fill="#23465b">joins introduce</text> <text x="616" y="169" font-size="13" fill="#23465b">duplication.</text></svg>

Name resolution and metric scoping flow

### Dataset-scoped metric: sum net amount

The simplest metric on the fixture is a dataset-scoped total of order net amounts.

```yaml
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
    metrics:
      - name: total_net_amount
        datatype: Decimal
        expression:
          sql: SUM(net_amount)
```

This follows the rules in the spec’s metric scoping section:

- In a dataset-scoped metric, an unqualified name must be a declared field of that dataset.
- It must not reference fields of other datasets.

On the fixture, `orders.total_net_amount` is deterministically `160` because it sums 100 + 60.

### Model-scoped metric: total lines vs total orders

With two datasets and a relationship, you can now define model-scoped metrics that reference fields across datasets. The key rule is that model-scoped metrics reference fields as `dataset.field`. They do not reference source columns.

```yaml
metrics:
  - name: total_order_lines
    datatype: Integer
    expression:
      sql: COUNT(order_lines.line_id)

  - name: total_orders
    datatype: Integer
    expression:
      sql: COUNT(orders.order_id)
```

On the fixture, expected results are deterministic:

- `total_order_lines` is `3` because there are three line rows.
- `total_orders` is `2` because there are two order rows.

These metrics stay away from the join duplication trap because they count identifiers at the correct grain. The spec’s cardinality metadata can help a consumer choose safe join paths, but you still want metrics that remain correct under the joins your consumers generate.

### Join fan out diagnostic: a metric that looks right and is wrong

A common diagnostic query in semantic layer work is “sum order net amount by line.” If a tool joins `order_lines` to `orders` and then sums `orders.net_amount` without compensating for duplication, order 1’s amount repeats twice.

Using the fixture, you can reason about the wrong result without running anything. Joined rows would look like this:

| order\_id | line\_id | orders.net\_amount |
| --- | --- | --- |
| 1 | 1 | 100 |
| 1 | 2 | 100 |
| 2 | 1 | 60 |

Summing the repeated `100` yields `260`. The right total is `160`. Portable SQL expression writing does not automatically solve this, but it does make the intent explicit so a conforming consumer can protect you.

The core spec’s wider semantic documents cover measure relations and evaluation concepts, and this development snapshot adds interfaces for relational and wide table querying. This post stays in the expression and scoping layer, where you can already improve outcomes by avoiding ambiguous references and by reusing metrics instead of rewriting aggregates in multiple places.

### AGG(dataset.metric): reuse a dataset metric safely

In this development snapshot, model-scoped metrics may evaluate a dataset-scoped metric using `AGG(dataset.metric)`. The rules are strict:

- The argument must be a single reference to a dataset-scoped metric written as `dataset.metric`.
- The `AGG` call must not have a `FILTER (WHERE ...)` clause.
- A model-scoped metric must not refer to a metric in any other way.

With the fixture, define a dataset metric on orders, then reuse it at model scope.

```yaml
datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    fields:
      - name: order_id
        expression:
          sql: order_id
      - name: net_amount
        expression:
          sql: net_amount
    metrics:
      - name: total_net_amount
        expression:
          sql: SUM(net_amount)

metrics:
  - name: average_order_value
    datatype: Decimal
    expression:
      sql: AGG(orders.total_net_amount) / COUNT(DISTINCT orders.order_id)
```

On the fixture, `AGG(orders.total_net_amount)` evaluates to `160` in the consuming query context. `COUNT(DISTINCT orders.order_id)` is `2`. True division is part of `OSSIE_SQL_2026` semantics in this development snapshot, so the expected mathematical result is `80`.

This is a good example of why semantics matter more than syntax. Some engines default to integer division when both arguments are integers. The spec change history calls out that `/` is true division in portable SQL. A translator that targets an integer-division engine needs to emit an equivalent expression that preserves the portable meaning.

### Dataset metrics and source.column qualification

Dataset-scoped metric expressions may reference columns of the dataset’s `source` directly as `source.column`. The qualifier is required so the meaning does not change when you later add a field with the same name.

This is a portability feature because it removes ambiguity. A dataset-scoped metric can say “I mean the physical column,” while an unqualified reference must point at a declared field.

One sharp edge is also in the spec: `source` is not reserved. If your dataset declares a field named `source`, then the name `source` resolves to that field, which prevents metrics from referencing source columns using the qualifier.

That creates a style rule worth adopting across teams: do not name a field `source`.

```yaml
metrics:
  - name: total_net_amount_physical
    expression:
      sql: SUM(source.net_amount)
```

Whether you choose `SUM(net_amount)` or `SUM(source.net_amount)` is a modeling choice. If you want all consumers to use your field definitions as the contract, prefer the unqualified field reference. If you need a metric that is tied to a physical column regardless of field definitions, use `source.column` and accept that it couples the model to the physical schema.

## Portable NULL behavior: use functions with specified semantics

NULL handling is one of the fastest ways to lose portability. In the upstream documentation for this post, the most concrete NULL contract is for `GREATEST` and `LEAST`. In this development snapshot, they follow the SQL:2023 optional feature behavior where any NULL argument yields NULL.

This matters because some engines skip NULL arguments and return the greatest of the non-NULL inputs. Under `OSSIE_SQL_2026` semantics, that would be incorrect. A translator targeting a skip-NULL engine must emit an equivalent expression that returns NULL when any argument is NULL, such as a `CASE` pattern described by the spec change history as an approach.

Here is a portable field that clamps negative values to zero using `GREATEST`, with a diagnostic twist. It behaves differently when the input is NULL, and that difference is portable by definition.

```yaml
- name: net_amount_nonnegative
  datatype: Decimal
  expression:
    sql: GREATEST(net_amount, 0)
```

Expected behavior under the portable semantics:

- If `net_amount` is `100`, the result is `100`.
- If `net_amount` is `-5`, the result is `0`.
- If `net_amount` is `NULL`, the result is `NULL`, not `0`.

The last case is where teams often get surprised, especially when an engine’s native `GREATEST` skips NULL. The portable expression is clear about intent, and the semantic contract forces the right translation.

If your business meaning requires “treat NULL as zero,” the sources provided here do not define a portable `COALESCE` contract, so you should avoid inventing one inside a portability claim. In practice, you can still encode that rule, but you should document which functions your consumers support, or use a translation layer that defines it. Keep that distinction crisp when you describe your model.

## Portable numeric semantics: ROUND ties and true division

The change history for this development snapshot calls out two numeric behaviors that varied across engines: division and rounding ties. In `OSSIE_SQL_2026`:

- `/` is true division, so `5 / 2` is `2.5`.
- `ROUND(x, d)` breaks ties half away from zero.

Even without a running engine, you can build deterministic reasoning tests that validate your translator or consumer behavior.

### Division: make integer intent explicit in your metrics

If a metric should be a decimal ratio, write it as a ratio. Use `COUNT(DISTINCT ...)` when you mean distinct, because the spec examples show that aggregate form and it avoids grain mistakes.

```yaml
- name: net_amount_per_order
  datatype: Decimal
  expression:
    sql: SUM(orders.net_amount) / COUNT(DISTINCT orders.order_id)
```

On the fixture, expected result is `160 / 2 = 80`. This remains `80` even if a target engine would otherwise do integer division, because the portable semantics define true division.

### Rounding: use edge values that expose tie rules

Rounding ties show up with values like `2.5` and `-2.5`. Under half-away-from-zero:

- `ROUND(2.5, 0)` is `3`.
- `ROUND(-2.5, 0)` is `-3`.

Here is a model-scoped metric that intentionally creates a tie by dividing two integers from the fixture, then rounds it. It is not a business metric. It is a portability probe you can keep in a test-only model or a CI-only suite of expressions.

```yaml
- name: rounding_probe
  datatype: Integer
  expression:
    sql: ROUND(COUNT(order_lines.line_id) / COUNT(DISTINCT orders.order_id), 0)
```

Reasoning from the fixture: `COUNT(order_lines.line_id)` is `3`, `COUNT(DISTINCT orders.order_id)` is `2`, true division yields `1.5`, and tie handling does not apply. The expected result is `2`.

If you need a tie for the same shape, adjust the probe to produce `2.5` from your own fixtures. The point is the protocol: pick expressions where the expected result is unambiguous under the spec’s defined semantics. Then treat differences as translation defects.

The sources provided here do not define portable literal typing or portable casts, so keep probes within the constructs the spec text explicitly discusses.

## Portable date semantics: DATEDIFF counts boundaries crossed

Date math is another portability trap. In this development snapshot, `DATEDIFF(part, start_date, end_date)` is defined to count boundaries crossed. The change history gives a concrete example: `DATEDIFF(month, DATE '2015-12-31', DATE '2016-01-01')` is `1`.

Some engines interpret date difference as whole units elapsed. Under that reading, the same dates would yield `0` months because a full month did not pass. The portable semantics pick boundary counting. Translators targeting an elapsed-unit engine must emit an equivalent expression.

Here is a portable field that expresses “months since a fixed boundary” as a demonstration expression. Whether you should model something this way is a business question. The portability question is whether the semantics are defined, and in this development snapshot, they are defined for `DATEDIFF`.

```yaml
- name: months_from_2015_12_31
  datatype: Integer
  expression:
    sql: DATEDIFF(month, DATE '2015-12-31', order_date)
```

This example relies on a `Date` typed field `order_date`. The core spec supports `datatype: Date`, and it includes an example time dimension field with that datatype.

If your consumers target engines with different native `DATEDIFF` semantics, this is exactly the kind of expression that should live in portable `sql` so the translator is forced to do the right thing.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 235" width="820" height="235" role="img" aria-labelledby="o04-diagram-3-title o04-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-3-title">DATEDIFF boundary-crossing semantics check</title> <desc id="o04-diagram-3-desc">Portable expression: Define DATEDIFF(part, start, end) in expression.sql with OSSIE_SQL_2026 semantics. → Engine difference: Some engines count whole units elapsed rather than boundaries crossed, leading to different numeric outputs. → Translator responsibility: A consumer targeting an elapsed-unit engine must emit an equivalent expression so the result matches boundary-crossing meaning. → Probe design: Use fixed DATE literals and known boundaries so expected results are unambiguous during review.</desc><rect x="18" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Portable expression</text> <text x="28" y="106" font-size="13" fill="#23465b">Define DATEDIFF(part,</text><text x="28" y="122" font-size="13" fill="#23465b">start, end) in</text> <text x="28" y="138" font-size="13" fill="#23465b">expression.sql with</text> <text x="28" y="154" font-size="13" fill="#23465b">OSSIE_SQL_2026</text> <text x="28" y="170" font-size="13" fill="#23465b">semantics.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Engine difference</text> <text x="224" y="106" font-size="13" fill="#23465b">Some engines count</text> <text x="224" y="122" font-size="13" fill="#23465b">whole units elapsed</text> <text x="224" y="138" font-size="13" fill="#23465b">rather than boundaries</text> <text x="224" y="154" font-size="13" fill="#23465b">crossed, leading to</text> <text x="224" y="170" font-size="13" fill="#23465b">different numeric</text> <text x="224" y="186" font-size="13" fill="#23465b">outputs.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Translator</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">responsibility</text> <text x="420" y="106" font-size="13" fill="#23465b">A consumer targeting</text> <text x="420" y="122" font-size="13" fill="#23465b">an elapsed-unit engine</text> <text x="420" y="138" font-size="13" fill="#23465b">must emit an</text> <text x="420" y="154" font-size="13" fill="#23465b">equivalent expression</text> <text x="420" y="170" font-size="13" fill="#23465b">so the result matches</text> <text x="420" y="186" font-size="13" fill="#23465b">boundary-crossing</text> <text x="420" y="202" font-size="13" fill="#23465b">meaning.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Probe design</text> <text x="616" y="106" font-size="13" fill="#23465b">Use fixed DATE</text> <text x="616" y="122" font-size="13" fill="#23465b">literals and known</text> <text x="616" y="138" font-size="13" fill="#23465b">boundaries so expected</text> <text x="616" y="154" font-size="13" fill="#23465b">results are</text> <text x="616" y="170" font-size="13" fill="#23465b">unambiguous during</text> <text x="616" y="186" font-size="13" fill="#23465b">review.</text></svg>

DATEDIFF boundary-crossing semantics check

### Date fields also carry a role flag via is\_time

The core spec separates datatype from temporal role. A field can have `datatype: Date` and a `dimension.is_time` flag. The default for `is_time` is derived from datatype when omitted. If datatype is one of the temporal types, `is_time` defaults to true, otherwise false. Explicit values win.

This helps portability because it avoids guessing. Your SQL expression tells consumers how to compute the value, while datatype and role help consumers present and group the value correctly.

## Diagnostic workflow: how to catch nonportable expressions early

Portable SQL expression work goes best when you treat it as a set of checks you can apply mechanically. Since Ossie models are YAML or JSON documents, these checks fit well into a code review and CI workflow.

Dremio’s posts on converter based migration and CI testing are useful context for where these checks live in a broader workflow. See Migrating semantic models with Apache Ossie converters and Testing Apache Ossie semantic models in CI for approaches to moving models and validating them in pipelines. This post focuses on what to check inside expressions so those pipelines catch real portability issues.

### Check 1: every expression that claims to be portable has sql

A model can validate with only `nonportable_dialects` and no `sql`, because the schema rule is “at least one is present.” That is fine for round trip preservation, but it is not portable. For portable intent, enforce a policy: require `expression.sql` on every field and metric, and allow `nonportable_dialects` as optional metadata.

### Check 2: nonportable\_dialects entries never imply support

The core spec says dialect values are free-form strings and may be ignored. So treat them as informational. If you maintain a translator, you can decide which dialect strings you understand. Ossie itself does not define support just because the string exists.

### Check 3: field expressions stay scalar and source scoped

Field expressions should not contain aggregates. If you see `SUM`, `COUNT`, `AVG`, it is almost certainly a metric, not a field. The spec also says field expressions refer to source columns of the dataset’s source, not to other fields. So a field that references another field name is outside what this version supports.

### Check 4: metric scoping rules are followed

Use these rules straight from the spec’s scoping section:

- Dataset-scoped metrics reference only the dataset’s declared fields by unqualified names, and may reference physical source columns via `source.column`.
- Model-scoped metrics reference fields only via `dataset.field`, and do not reference source columns.
- A model-scoped metric may evaluate a dataset-scoped metric only using `AGG(dataset.metric)`, with the argument being a single metric reference and no filter clause.

These rules make expression meaning stable when models evolve. Adding a new field should not silently change an existing metric’s name resolution.

### Check 5: avoid reserved collisions, especially source

The scoping section points out that `source` is not reserved. If a dataset declares a field named `source`, then metrics lose access to the `source.column` namespace. That is a portability hazard because it breaks a pattern other datasets may rely on.

### Check 6: build probes for semantics where engines differ

The change history is a ready-made list of semantics that varied across engines: `ROUND`, true division, `DATEDIFF`, `GREATEST` / `LEAST` NULL behavior. Add small “probe metrics” that yield unambiguous results from your fixtures. Keep them out of production catalogs if you prefer, but keep them in the same repository so translation regressions are caught by review.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 218" width="820" height="218" role="img" aria-labelledby="o04-diagram-4-title o04-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-4-title">CI-oriented portability checks for expressions</title> <desc id="o04-diagram-4-desc">Static checks: Fail review if an expression lacks sql, if field expressions contain aggregates, or if model metrics reference unqualified fields. → Semantic probes: Keep small probe metrics for true division, ROUND ties, DATEDIFF meaning, and GREATEST/LEAST NULL behavior. → Fixture evaluation: Compute expected outputs from a tiny fixture to avoid ambiguous results and catch join fan-out issues. → Regression gate: Treat any divergence from expected values as a translator or consumer defect, not as a model rewrite request.</desc><rect x="18" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Static checks</text> <text x="28" y="89" font-size="13" fill="#23465b">Fail review if an</text> <text x="28" y="105" font-size="13" fill="#23465b">expression lacks sql,</text><text x="28" y="121" font-size="13" fill="#23465b">if field expressions</text> <text x="28" y="137" font-size="13" fill="#23465b">contain aggregates, or</text> <text x="28" y="153" font-size="13" fill="#23465b">if model metrics</text> <text x="28" y="169" font-size="13" fill="#23465b">reference unqualified</text> <text x="28" y="185" font-size="13" fill="#23465b">fields.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Semantic probes</text> <text x="224" y="89" font-size="13" fill="#23465b">Keep small probe</text> <text x="224" y="105" font-size="13" fill="#23465b">metrics for true</text> <text x="224" y="121" font-size="13" fill="#23465b">division, ROUND ties,</text><text x="224" y="137" font-size="13" fill="#23465b">DATEDIFF meaning, and</text> <text x="224" y="153" font-size="13" fill="#23465b">GREATEST/LEAST NULL</text> <text x="224" y="169" font-size="13" fill="#23465b">behavior.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Fixture evaluation</text> <text x="420" y="89" font-size="13" fill="#23465b">Compute expected</text> <text x="420" y="105" font-size="13" fill="#23465b">outputs from a tiny</text> <text x="420" y="121" font-size="13" fill="#23465b">fixture to avoid</text> <text x="420" y="137" font-size="13" fill="#23465b">ambiguous results and</text> <text x="420" y="153" font-size="13" fill="#23465b">catch join fan-out</text> <text x="420" y="169" font-size="13" fill="#23465b">issues.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="170" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Regression gate</text> <text x="616" y="89" font-size="13" fill="#23465b">Treat any divergence</text> <text x="616" y="105" font-size="13" fill="#23465b">from expected values</text> <text x="616" y="121" font-size="13" fill="#23465b">as a translator or</text> <text x="616" y="137" font-size="13" fill="#23465b">consumer defect, not</text> <text x="616" y="153" font-size="13" fill="#23465b">as a model rewrite</text> <text x="616" y="169" font-size="13" fill="#23465b">request.</text></svg>

CI-oriented portability checks for expressions

## Artifacts you can reuse: a portable-expression test model and expected results

This section provides two artifacts:

1. A compact Ossie model file you can adapt for CI, focused on expression portability rules in this development snapshot.
2. A deterministic expected-results protocol derived from the fixture, so you can validate translators or consumers without guessing.

### Artifact 1: portable expression probe model

```yaml
version: 0.3.0.dev0
name: portable_sql_expression_probes

datasets:
  - name: orders
    source:
      kind: table
      identifier: [demo, public, orders]
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: net_amount
        datatype: Decimal
        expression:
          sql: net_amount
      - name: net_amount_nonnegative
        datatype: Decimal
        expression:
          sql: GREATEST(net_amount, 0)

    metrics:
      - name: total_net_amount
        datatype: Decimal
        expression:
          sql: SUM(net_amount)

  - name: order_lines
    source:
      kind: table
      identifier: [demo, public, order_lines]
    primary_key: [order_id, line_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: line_id
        datatype: Integer
        expression:
          sql: line_id

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne

metrics:
  - name: total_orders
    datatype: Integer
    expression:
      sql: COUNT(orders.order_id)

  - name: total_order_lines
    datatype: Integer
    expression:
      sql: COUNT(order_lines.line_id)

  - name: average_order_value
    datatype: Decimal
    expression:
      sql: AGG(orders.total_net_amount) / COUNT(DISTINCT orders.order_id)

  - name: rounding_probe
    datatype: Integer
    expression:
      sql: ROUND(COUNT(order_lines.line_id) / COUNT(DISTINCT orders.order_id), 0)
```

What this artifact covers, based on the pinned sources:

- Portable expressions are always in `expression.sql`.
- Field expressions are scalar, and use a function with specified NULL semantics (`GREATEST`).
- Dataset metric reuse is exercised via `AGG(orders.total_net_amount)`.
- True division is exercised by a ratio and by the rounding probe.

### Artifact 2: expected results protocol from the fixture

Use this protocol to validate an implementation that claims to interpret or translate `OSSIE_SQL_2026` expressions from this model. The protocol is phrased in terms of results you can compute by hand from the fixture.

| Probe | How to evaluate from fixture | Expected result |
| --- | --- | --- |
| `orders.total_net_amount` | Sum orders net\_amount: 100 + 60 | `160` |
| `total_orders` | Count order rows: order\_id {1,2} | `2` |
| `total_order_lines` | Count line rows: (1,1),(1,2),(2,1) | `3` |
| `average_order_value` | AGG(orders.total\_net\_amount) / COUNT(DISTINCT orders.order\_id) = 160 / 2 | `80` |
| `rounding_probe` | ROUND( total\_order\_lines / total\_orders, 0 ) = ROUND(3 / 2, 0) = ROUND(1.5, 0) | `2` |

To extend this protocol for NULL handling, add a third order row in a separate test fixture where `net_amount` is NULL, then validate that `GREATEST(net_amount, 0)` returns NULL under the portable semantics described in the spec changes. This post does not provide a full DDL or insert script because the pinned sources here do not define a standard way to provision fixtures, and inventing commands would reduce reliability.

## Sources

- [Apache Ossie Core Metadata Specification (snapshot b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [Apache Ossie Significant specification changes (snapshot b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio Developer Knowledge Base: Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- [Dremio blog: Migrating semantic models with Apache Ossie converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Dremio blog: Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)