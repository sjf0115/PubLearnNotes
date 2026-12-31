---
title: "First Apache Ossie Semantic Model in YAML"
url: "https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/"
requestedUrl: "https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/build-your-first-apache-ossie-semantic-model-in-yaml.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:04+00:00"
summary: "Build a first Apache Ossie semantic model YAML for orders, add fields and a net_revenue metric, validate against the 0.3.0.dev0 schema."
adapter: "generic"
capturedAt: "2026-12-31T06:04:38.002Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# First Apache Ossie Semantic Model in YAML

Apache Ossie gives you a portable way to describe a semantic model in JSON or YAML. The idea is simple: define datasets, define the fields a consumer is allowed to use, then define metrics on top of those fields. If you keep the YAML small and valid, you can store it in git, review it like code, and validate it with a schema before it ever reaches a BI tool or agent.

This post walks through one complete YAML document for one dataset called `orders`. You will define six fields and one dataset scoped metric. You will also build a tiny fixture and compute the expected results so you can sanity check your model logic without guessing.

Everything here is pinned to the Apache Ossie development snapshot at commit `b796238b4b296aa0817274dfef6f10d59952805b`. That snapshot reports itself as `0.3.0.dev0` and labels the core specification as a draft where the schema may change before release.

If you want background on the project and where it sits in the ecosystem, start with Dremio’s announcement post [Apache Ossie, incubating the new name for Open Semantic Interchange](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/). If you are thinking ahead to automation, also read [Testing Apache Ossie semantic models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/). For a Dremio oriented landing page and pointers, bookmark [developer.dremio.com/kb/apache-ossie](https://developer.dremio.com/kb/apache-ossie/).

## TL;DR

- You are authoring one YAML document with required root fields `version`, `name`, and `datasets` according to the `0.3.0.dev0` schema at the pinned commit.
- The dataset must declare its `fields` because keys, relationships, and metrics reference fields, not raw source columns, in this snapshot.
- Your dataset scoped metric `net_revenue` will be `SUM(net_amount)`.
- You will validate the YAML against the JSON Schema from the same pinned snapshot. Use any JSON Schema Draft 2020-12 validator, with details left to your environment.

## What counts as a valid Ossie model in this snapshot

At this pinned snapshot, a standalone JSON or YAML document represents exactly one semantic model. The schema requires:

- `version` set to the constant `0.3.0.dev0`
- `name` as a non empty string
- `datasets` as a non empty array

Everything else at the root is optional, including `description`, `relationships`, `metrics`, and `nonportable_extensions`. Also important: the schema disallows unknown keys at the document root. If you add an extra top level property that the schema does not recognize, validation should fail.

Within `datasets`, each dataset requires:

- `name`
- `source`

The other dataset keys are optional, including `primary_key`, `fields`, and `metrics`. For this tutorial, you will add all three because it makes the model more useful and it lets you catch mistakes earlier.

One more snapshot specific detail you will see in the YAML: expression objects use `expression.sql` for the portable form, and optionally `expression.nonportable_dialects` for opaque vendor variants. In this snapshot, `nonportable_dialects` is the accepted key in the schema. A different key name will not validate.

Those rules matter because the most common early failure mode is not logic. It is shape. The file looks like YAML, but it does not match the schema, so tools downstream either reject it or interpret it in a consumer specific way.

## The dataset and fixture you are modeling

You are modeling an `orders` dataset with:

- `order_id` (primary key)
- `order_date`
- `region`
- `status`
- `net_amount`
- `net_revenue` (metric, dataset scoped)

To keep your mental model clean, treat the dataset source as one table or view that already has the columns you need. That matches the core pattern in the spec: fields read source columns, then metrics read fields.

Here is the tiny fixture you will use for expected results. Two orders, and a separate order lines table that exists only to demonstrate a common diagnostic trap around joins and double counting.

### Fixture rows

| table | order\_id | order\_date | region | status | net\_amount | line\_id |
| --- | --- | --- | --- | --- | --- | --- |
| orders | 1 | 2026-12-15 | East | shipped | 100 |  |
| orders | 2 | 2026-12-16 | West | processing | 60 |  |
| order\_lines | 1 |  |  |  |  | 1 |
| order\_lines | 1 |  |  |  |  | 2 |
| order\_lines | 2 |  |  |  |  | 1 |

The order lines rows match the fixture you were given: `(1,1)`, `(1,2)`, `(2,1)`. Order 1 has two lines. Order 2 has one line.

That detail is going to matter later when you sanity check `net_revenue`.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o01-diagram-1-title o01-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-1-title">From raw rows to modeled orders dataset</title> <desc id="o01-diagram-1-desc">Fixture rows: Two orders plus three order_lines rows define a tiny truth set for expected results. → Choose dataset grain: Treat orders as the fact table at order header grain keyed by order_id. → Expose only needed columns: Declare fields for order_id, order_date, region, status, net_amount so metrics can reference them. → Define a single metric: Add net_revenue as SUM(net_amount) to match the business definition at the order grain.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Fixture rows</text> <text x="28" y="106" font-size="13" fill="#23465b">Two orders plus three</text> <text x="28" y="122" font-size="13" fill="#23465b">order_lines rows</text> <text x="28" y="138" font-size="13" fill="#23465b">define a tiny truth</text> <text x="28" y="154" font-size="13" fill="#23465b">set for expected</text> <text x="28" y="170" font-size="13" fill="#23465b">results.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Choose dataset</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">grain</text> <text x="224" y="106" font-size="13" fill="#23465b">Treat orders as the</text> <text x="224" y="122" font-size="13" fill="#23465b">fact table at order</text> <text x="224" y="138" font-size="13" fill="#23465b">header grain keyed by</text> <text x="224" y="154" font-size="13" fill="#23465b">order_id.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Expose only needed</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">columns</text> <text x="420" y="106" font-size="13" fill="#23465b">Declare fields for</text> <text x="420" y="122" font-size="13" fill="#23465b">order_id, order_date,</text><text x="420" y="138" font-size="13" fill="#23465b">region, status,</text><text x="420" y="154" font-size="13" fill="#23465b">net_amount so metrics</text> <text x="420" y="170" font-size="13" fill="#23465b">can reference them.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Define a single</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">metric</text> <text x="616" y="106" font-size="13" fill="#23465b">Add net_revenue as</text> <text x="616" y="122" font-size="13" fill="#23465b">SUM(net_amount) to</text> <text x="616" y="138" font-size="13" fill="#23465b">match the business</text> <text x="616" y="154" font-size="13" fill="#23465b">definition at the</text> <text x="616" y="170" font-size="13" fill="#23465b">order grain.</text></svg>

From raw rows to modeled orders dataset

## Write the complete semantic model YAML

This is the full YAML document. It contains exactly one dataset. There are no relationships and no model scoped metrics. That keeps the scope tight while still showing the mechanics you will use in bigger models.

Two authoring choices to notice:

- The dataset declares `primary_key` using the dataset field name `order_id`. In this snapshot, keys name fields, not source columns.
- The metric references the field `net_amount` by unqualified name. In this snapshot, dataset scoped metrics reference their dataset fields by single part names.
```yaml
version: 0.3.0.dev0
name: first_orders_model
description: Simple orders semantic model with one dataset and one metric
ai_context:
  instructions: "Use this model for basic order analysis such as revenue by date, region, and status."

datasets:
  - name: orders
    description: Order header level facts
    source:
      kind: table
      identifier: [sales, public, orders]

    primary_key: [order_id]

    fields:
      - name: order_id
        display_name: Order ID
        description: Unique identifier for an order
        datatype: Integer
        expression:
          sql: order_id
        extended_metadata:
          default_aggregation: none

      - name: order_date
        display_name: Order Date
        description: Calendar date when the order was placed
        datatype: Date
        dimension:
          is_time: true
        expression:
          sql: order_date
        extended_metadata:
          default_time_granularity: day

      - name: region
        display_name: Region
        description: Sales region for the order
        datatype: String
        expression:
          sql: region

      - name: status
        display_name: Status
        description: Current order status
        datatype: String
        expression:
          sql: status

      - name: net_amount
        display_name: Net Amount
        description: Net order amount used for revenue reporting
        datatype: Decimal
        expression:
          sql: net_amount
        extended_metadata:
          default_aggregation: sum

    metrics:
      - name: net_revenue
        display_name: Net Revenue
        description: Sum of net_amount across orders
        datatype: Decimal
        expression:
          sql: SUM(net_amount)
        extended_metadata:
          desired_direction: higher_is_better
          group_labels: [Revenue]

relationships: []
metrics: []
```

That YAML is intentionally plain. It still demonstrates a few important parts of the pinned snapshot.

### Why the metric uses SUM(net\_amount) and not SUM(source.net\_amount)

In this snapshot, dataset scoped metric expressions must reference declared fields using single part names. The spec also allows dataset scoped metrics to reference source columns using `source.column`, but that is optional and it is a separate namespace rule. For this first model, keep the metric defined in terms of fields.

That one habit pays off later. When you decide to change how `net_amount` is calculated, you edit the field expression in one place, and the metric keeps working because it is defined on the field, not on the raw source column.

### Why declare fields at all

In the pinned snapshot, constructs above a dataset, like keys, relationships, and model scoped metrics, refer to dataset fields, not source columns. That is a deliberate design choice described in the spec’s name resolution section. The dataset fields are the public interface of the dataset.

If you skip `fields`, you will still have a dataset object, but it will not expose any field names for keys, relationships, or portable metrics to use. A dataset with no fields is a dead end for most semantic use cases.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o01-diagram-2-title o01-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-2-title">Name resolution pipeline in the pinned snapshot</title> <desc id="o01-diagram-2-desc">Source columns: Field expressions read columns from the dataset source relation. → Dataset fields: Fields become the dataset’s public interface for keys and metrics. → Dataset-scoped metrics: Metrics aggregate dataset fields using single-part field names like SUM(net_amount). → Portable contract: Anything outside fields and metrics does not reach through to raw source columns in portable form.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Source columns</text> <text x="28" y="106" font-size="13" fill="#23465b">Field expressions read</text> <text x="28" y="122" font-size="13" fill="#23465b">columns from the</text> <text x="28" y="138" font-size="13" fill="#23465b">dataset source</text> <text x="28" y="154" font-size="13" fill="#23465b">relation.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Dataset fields</text> <text x="224" y="106" font-size="13" fill="#23465b">Fields become the</text> <text x="224" y="122" font-size="13" fill="#23465b">dataset’s public</text> <text x="224" y="138" font-size="13" fill="#23465b">interface for keys and</text> <text x="224" y="154" font-size="13" fill="#23465b">metrics.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Dataset-scoped</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">metrics</text> <text x="420" y="106" font-size="13" fill="#23465b">Metrics aggregate</text> <text x="420" y="122" font-size="13" fill="#23465b">dataset fields using</text> <text x="420" y="138" font-size="13" fill="#23465b">single-part field</text> <text x="420" y="154" font-size="13" fill="#23465b">names like</text> <text x="420" y="170" font-size="13" fill="#23465b">SUM(net_amount).</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Portable contract</text> <text x="616" y="106" font-size="13" fill="#23465b">Anything outside</text> <text x="616" y="122" font-size="13" fill="#23465b">fields and metrics</text> <text x="616" y="138" font-size="13" fill="#23465b">does not reach through</text> <text x="616" y="154" font-size="13" fill="#23465b">to raw source columns</text> <text x="616" y="170" font-size="13" fill="#23465b">in portable form.</text></svg>

Name resolution pipeline in the pinned snapshot

## Expected results for the fixture

You do not need a running engine to do basic correctness checks. With a tiny fixture, you can compute the expected values by hand and treat them as your first diagnostic tool.

### Expected output: net\_revenue at the dataset grain

`net_revenue` is defined as `SUM(net_amount)` across orders. With the fixture orders `100` and `60`, the expected result is `160`.

| metric | expected\_value |
| --- | --- |
| orders.net\_revenue | 160 |

### Expected output: net\_revenue grouped by region

Region is a dimension field. If you group by `region`, you should get one row per region present in the data.

| region | orders.net\_revenue |
| --- | --- |
| East | 100 |
| West | 60 |

### Expected output: net\_revenue grouped by order\_date

Because `order_date` is a time dimension, most consumers will treat it as a date axis. In the YAML you also set `extended_metadata.default_time_granularity` to `day`. In this snapshot, extended metadata does not change query results. It is a hint for consumers.

| order\_date | orders.net\_revenue |
| --- | --- |
| 2026-12-15 | 100 |
| 2026-12-16 | 60 |

### A diagnostic trap: joining to order\_lines and double counting

The fixture includes order lines to show a classic failure mode. If a consumer or analyst joins orders to order\_lines at the line grain and then sums an order header amount, order 1 will appear twice because it has two lines.

If you take the joined rows and sum the order header `net_amount` per joined row, you get:

- order 1 appears two times, contributing 100 twice
- order 2 appears one time, contributing 60 once

That yields `100 + 100 + 60 = 260`, which is wrong relative to the definition of net revenue at the order grain.

This tutorial’s YAML does not model relationships. Still, keeping a fixture like this on hand is useful because it tells you what questions to ask when a number looks inflated. You trace the query grain, then you ask whether the aggregation is happening at the right level.

Apache Ossie’s specification includes work on relational and wide table semantics in this development cycle. This post stays focused on the core YAML because that is the first thing you need to get right.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o01-diagram-3-title o01-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-3-title">Sanity checking revenue and spotting double counting</title> <desc id="o01-diagram-3-desc">Correct aggregation: SUM(net_amount) across orders gives 160 for the fixture. → Introduce join expansion: Joining orders to order_lines duplicates order 1 because it has two lines. → Wrong result signal: Summing header net_amount per joined row yields 260, a fast indicator of grain mismatch. → Diagnostic conclusion: Trace query grain and joins before blaming metric definitions.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Correct aggregation</text> <text x="28" y="106" font-size="13" fill="#23465b">SUM(net_amount) across</text> <text x="28" y="122" font-size="13" fill="#23465b">orders gives 160 for</text> <text x="28" y="138" font-size="13" fill="#23465b">the fixture.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Introduce join</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">expansion</text> <text x="224" y="106" font-size="13" fill="#23465b">Joining orders to</text> <text x="224" y="122" font-size="13" fill="#23465b">order_lines duplicates</text> <text x="224" y="138" font-size="13" fill="#23465b">order 1 because it has</text> <text x="224" y="154" font-size="13" fill="#23465b">two lines.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Wrong result signal</text> <text x="420" y="106" font-size="13" fill="#23465b">Summing header</text> <text x="420" y="122" font-size="13" fill="#23465b">net_amount per joined</text> <text x="420" y="138" font-size="13" fill="#23465b">row yields 260, a fast</text> <text x="420" y="154" font-size="13" fill="#23465b">indicator of grain</text> <text x="420" y="170" font-size="13" fill="#23465b">mismatch.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Diagnostic</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">conclusion</text> <text x="616" y="106" font-size="13" fill="#23465b">Trace query grain and</text> <text x="616" y="122" font-size="13" fill="#23465b">joins before blaming</text> <text x="616" y="138" font-size="13" fill="#23465b">metric definitions.</text></svg>

Sanity checking revenue and spotting double counting

## Validate the YAML against the pinned schema

Before you argue about metric logic, validate the document shape. In this pinned snapshot, the project ships a JSON Schema for a single model document. The schema declares:

- The root is an object with required keys `version`, `name`, `datasets`.
- `version` is a constant string equal to `0.3.0.dev0`.
- `additionalProperties` is `false` at the root and for most nested objects, so stray keys should fail validation.
- Expressions are objects that must contain at least one of `sql` or `nonportable_dialects`.
- Extended metadata objects have a fixed set of keys and reject unknown ones.

### Confirmed workflow for validation

The schema is JSON Schema Draft 2020-12. The confirmed workflow is:

1. Load your YAML as JSON data.
2. Validate that JSON data against the pinned Ossie schema from the same snapshot.
3. Fail your build when validation fails.

This post does not name a specific validator binary or library because that choice depends on your language and build system, and the upstream schema does not mandate a tool. What matters is the protocol: Draft 2020-12 validation against the pinned schema, with no extra keys allowed.

### What to look for when validation fails

Most early failures cluster in a few places. Here is how I debug them.

### Failure mode 1: wrong top level shape

If your file still uses an older wrapper like a `semantic_model` array, the pinned schema will reject it. In this snapshot, one document equals one model at the root. When you see an error that says the root has an unexpected property, inspect your first indentation level.

### Failure mode 2: version mismatch

The schema pins `version` to `0.3.0.dev0`. If you copied a version string from another blog post or repo, validation should catch it.

### Failure mode 3: stray keys under expression

In this snapshot, the expression object accepts only `sql` and `nonportable_dialects`. If you use a different key, validation should fail. This matters when you are reading older examples and translating them forward.

### Failure mode 4: extended\_metadata keys on the wrong object type

Extended metadata is split between fields and metrics. For example, `desired_direction` belongs on metrics, while `default_aggregation` belongs on fields. If you put them on the wrong type, the schema should reject it because the extended metadata objects have different allowed keys.

### Failure mode 5: extra keys that feel harmless

If you are used to flexible YAML configs, this will catch you. The schema uses `additionalProperties: false` in many places. A typo like `displayName` instead of `display_name` is not a warning. It is invalid.

That strictness is a feature. It keeps the portable contract crisp across tools. It also pushes vendor specific state into `nonportable_extensions`, where the core spec says portable semantics must not depend on the extension payload.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o01-diagram-4-title o01-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o01-diagram-4-title">Validation loop for Ossie YAML documents</title> <desc id="o01-diagram-4-desc">Pin the snapshot: Keep schema and spec aligned to commit b796238b4b296aa0817274dfef6f10d59952805b and version 0.3.0.dev0. → Parse YAML to JSON: Load the YAML as JSON data in your chosen environment. → Validate with Draft 2020-12: Validate against the pinned JSON Schema, failing on unknown keys and wrong shapes. → Review errors by location: Fix common issues like wrong root shape, version mismatch, or incorrect expression keys.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Pin the snapshot</text> <text x="28" y="106" font-size="13" fill="#23465b">Keep schema and spec</text> <text x="28" y="122" font-size="13" fill="#23465b">aligned to commit b796</text> <text x="28" y="138" font-size="13" fill="#23465b">238b4b296aa0817274dfef</text> <text x="28" y="154" font-size="13" fill="#23465b">6f10d59952805b and</text> <text x="28" y="170" font-size="13" fill="#23465b">version 0.3.0.dev0.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Parse YAML to JSON</text> <text x="224" y="106" font-size="13" fill="#23465b">Load the YAML as JSON</text> <text x="224" y="122" font-size="13" fill="#23465b">data in your chosen</text> <text x="224" y="138" font-size="13" fill="#23465b">environment.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Validate with Draft</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">2020-12</text> <text x="420" y="106" font-size="13" fill="#23465b">Validate against the</text> <text x="420" y="122" font-size="13" fill="#23465b">pinned JSON Schema,</text><text x="420" y="138" font-size="13" fill="#23465b">failing on unknown</text> <text x="420" y="154" font-size="13" fill="#23465b">keys and wrong shapes.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Review errors by</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">location</text> <text x="616" y="106" font-size="13" fill="#23465b">Fix common issues like</text> <text x="616" y="122" font-size="13" fill="#23465b">wrong root shape,</text><text x="616" y="138" font-size="13" fill="#23465b">version mismatch, or</text> <text x="616" y="154" font-size="13" fill="#23465b">incorrect expression</text> <text x="616" y="170" font-size="13" fill="#23465b">keys.</text></svg>

Validation loop for Ossie YAML documents

## Authoring choices that keep your first model sane

### Use the structured table source when you can

The pinned snapshot allows `source` to be either a string or an object. The object form `{kind: table, identifier: [...]}` avoids parsing rules around dots inside identifiers because each identifier part is a separate array element. The schema also says a consumer must reject a `kind` it does not support. For your first model, stick to `kind: table`.

### Keep field expressions scalar

Fields are row level attributes. Field expressions should be scalar SQL expressions. Aggregations belong in metrics. If you embed aggregates in fields, you will end up with confusing behavior across consumers because the field is no longer a row level attribute.

### Pick datatypes for intent, not physical storage

The datatype in Ossie is a logical type. It is not a promise about the underlying database type. For example, you set `net_amount` to `Decimal` because you mean exact money arithmetic, even though the warehouse might store it with a specific precision and scale. The schema also allows you to omit datatype when it is unknown.

### Use dimension.is\_time with datatype together

In the pinned snapshot, `dimension.is_time` is a role marker, independent of datatype. If you set datatype to `Date` and omit `dimension.is_time`, the spec says `is_time` defaults to true. For a first model, it is fine to be explicit since it makes the YAML easier to read in code review.

### Do not treat extended\_metadata as logic

The spec states that extended metadata must not change query results. You can add group labels, defaults, and hidden flags, but those are consumer hints. If you need logic, put it in expressions.

### Stay disciplined about naming

In this snapshot, field names and dataset scoped metric names share one namespace within the dataset. That means you cannot name a field and a metric both `net_revenue`. Pick a naming convention early and stick to it. I like snake case for identifiers and title case for display names because it keeps references stable and UIs friendly.

## Artifacts you can copy into a repo

These artifacts are designed to support the job of this article: author one YAML file, validate it, and sanity check expected metric values with a tiny fixture.

### 1) Semantic model YAML file

Save the YAML from earlier as something like `first_orders_model.ossie.yml`. The name is up to you. The important part is that it stays one model per file for this snapshot.

### 2) Fixture data as CSV

These CSVs match the fixture table shown earlier. You can load them into any scratch database, local engine, or dataframe tool you already use. This post does not prescribe commands.

```
# orders.csv
order_id,order_date,region,status,net_amount
1,2026-12-15,East,shipped,100
2,2026-12-16,West,processing,60
```
```
# order_lines.csv
order_id,line_id
1,1
1,2
2,1
```

### 3) Expected results file

Save this as a simple text file in your repo so code review has an obvious truth table to compare against.

```
# expected_results.txt
# Metric: orders.net_revenue
# Definition: SUM(net_amount)
# Fixture orders: (1,100), (2,60)
# Expected net_revenue: 160

# Diagnostic join scenario
# If orders is joined to order_lines and net_amount is summed per joined row:
# order 1 repeats twice due to two lines, order 2 repeats once
# Incorrect sum would be: 100 + 100 + 60 = 260
```

### Validation protocol for CI

The Dremio post on CI testing lays out the motivation for validating Ossie models in automation, and it is worth reading before you wire anything up: Testing Apache Ossie semantic models in CI.

At a protocol level, keep it simple:

1. Pin the schema version and snapshot you are validating against. For this post, that is `0.3.0.dev0` at commit `b796238b4b296aa0817274dfef6f10d59952805b`.
2. Validate the YAML file against the JSON Schema for that snapshot.
3. Fail when invalid. Do not try to guess what the author meant.
4. Optionally add a second check that evaluates a few fixture queries in your own environment. That is outside Ossie itself and depends on your engine, so document it as a local extension to your workflow.

This keeps the semantic model portable, while still letting you add environment specific tests on top.

## Where this goes next

Once you are comfortable with a single dataset model, the next step is adding a second dataset like `order_lines` and defining a relationship between them. That is where join paths and grain awareness start to matter, and it is where semantic layers earn their keep.

For project level context and evolving documentation, keep an eye on the Apache Ossie resources page at [developer.dremio.com](https://developer.dremio.com/kb/apache-ossie/) and the ongoing discussion captured in the Dremio post about the project rename and incubation: Apache Ossie, incubating the new name for Open Semantic Interchange.

Just remember what you pinned. This post is written against a development snapshot. If you move your pin forward, validate again and assume breaking changes are possible until the spec labels a release as stable.

## Sources

- Dremio Blog: Apache Ossie, incubating the new name for Open Semantic Interchange
- Dremio Blog: Testing Apache Ossie semantic models in CI
- Dremio Developer Knowledge Base: [Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)
- Apache Ossie core specification and schema (development snapshot): commit `b796238b4b296aa0817274dfef6f10d59952805b`, including the core spec, JSON Schema, and curated change log used as reference for document shape and validation rules.