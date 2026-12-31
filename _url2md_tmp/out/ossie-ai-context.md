---
title: "Add AI Context to Apache Ossie Models"
url: "https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/"
requestedUrl: "https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:10+00:00"
summary: "Learn how to use ai_context in Apache Ossie semantic models to guide agents with synonyms, instructions, and examples using an orders fixture."
adapter: "generic"
capturedAt: "2026-12-31T05:34:02.005Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Add AI Context to Apache Ossie Models

Apache Ossie semantic models can carry “AI context” alongside datasets, fields, relationships, and metrics. At the pinned development snapshot `b796238b4b296aa0817274dfef6f10d59952805b`, `ai_context` is a first class field at multiple levels and it can be either a simple string or a structured object with three recommended keys: `instructions`, `synonyms`, and `examples`.

This post is about using those exact shapes to reduce ambiguity in natural language questions, steer metric selection, and make intent clearer without changing query results. Everything here is anchored in the Ossie core specification draft (`0.3.0.dev0`) and its defined metadata semantics. Where runtime behavior depends on a consumer, I call that out directly.

### TL;DR

- Ossie `ai_context` can be a string or an object with `instructions`, `synonyms`, `examples`.
- You can attach `ai_context` at model, dataset, relationship, field, and metric level.
- Use `instructions` to define business meaning and ownership, use `synonyms` to map user language, use `examples` to show the “right” question forms.
- Keep AI context separate from governance and permissions. Ossie also defines “extended metadata” like `hidden` and it explicitly is not access control.

If you are working through governance questions around semantic models and AI agents, pair this post with Dremio context on governance and access scope. Here are the relevant starting points: [Governing Apache Ossie Semantic Models in Apache Polaris: APIs, Privileges, and Scope](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/), [Semantic Layer Governance: Control What AI Agents Access](https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/), and the [Dremio Developer Knowledge Base for Apache Ossie](https://developer.dremio.com/kb/apache-ossie/).

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 219" width="820" height="219" role="img" aria-labelledby="o05-diagram-1-title o05-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-1-title">Where ai_context fits in an Ossie model</title> <desc id="o05-diagram-1-desc">Model root: Global instructions set defaults like what “revenue” means and when to ask clarifying questions. → Dataset level: Grain and domain language, plus warnings about when the dataset should not be used for certain calculations. → Field and metric level: Synonyms and examples map user terms to specific columns and aggregations. → Relationship level: Join guidance warns about row multiplication and suggests safer question patterns.</desc><rect x="18" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Model root</text> <text x="28" y="106" font-size="13" fill="#23465b">Global instructions</text> <text x="28" y="122" font-size="13" fill="#23465b">set defaults like what</text> <text x="28" y="138" font-size="13" fill="#23465b">“revenue” means and</text> <text x="28" y="154" font-size="13" fill="#23465b">when to ask clarifying</text> <text x="28" y="170" font-size="13" fill="#23465b">questions.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Dataset level</text> <text x="224" y="106" font-size="13" fill="#23465b">Grain and domain</text> <text x="224" y="122" font-size="13" fill="#23465b">language, plus</text> <text x="224" y="138" font-size="13" fill="#23465b">warnings about when</text> <text x="224" y="154" font-size="13" fill="#23465b">the dataset should not</text> <text x="224" y="170" font-size="13" fill="#23465b">be used for certain</text> <text x="224" y="186" font-size="13" fill="#23465b">calculations.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Field and metric</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">level</text> <text x="420" y="106" font-size="13" fill="#23465b">Synonyms and examples</text> <text x="420" y="122" font-size="13" fill="#23465b">map user terms to</text> <text x="420" y="138" font-size="13" fill="#23465b">specific columns and</text> <text x="420" y="154" font-size="13" fill="#23465b">aggregations.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Relationship level</text> <text x="616" y="106" font-size="13" fill="#23465b">Join guidance warns</text> <text x="616" y="122" font-size="13" fill="#23465b">about row</text> <text x="616" y="138" font-size="13" fill="#23465b">multiplication and</text> <text x="616" y="154" font-size="13" fill="#23465b">suggests safer</text> <text x="616" y="170" font-size="13" fill="#23465b">question patterns.</text></svg>

Where ai\_context fits in an Ossie model

## What Ossie actually specifies about AI context (and what it does not)

The Ossie core specification describes a semantic model document with required keys `version`, `name`, and `datasets`. It also defines optional `ai_context` at the model root, and repeats `ai_context` as optional at several levels: dataset, relationship, field, and metric. The goal is to attach additional context “for AI tools” without changing the core semantic meaning of fields and metrics.

At the pinned snapshot, `ai_context` is allowed to be:

- a simple string, for quick notes
- or an object

The spec’s “AI Context Structure” section shows a structured object with three recommended keys:

- `instructions` as a string
- `synonyms` as an array
- `examples` as an array

The word “recommended” matters. The spec defines that `ai_context` is a string or object but it does not define strict runtime behavior for how an agent must consume it. A consumer might ignore it, partially use it, or use it heavily in ranking and disambiguation. Your job when authoring is to create context that remains correct even when it is used imperfectly.

### AI context is metadata, not execution semantics

Ossie is careful about separating metadata from semantics. The clearest example is `extended_metadata` which “does not change query results” and explicitly states that `hidden` “is not access control” and consumers “MUST NOT rely on it to protect data.” That exact warning applies as a mindset for `ai_context` too. Context can guide, but it does not enforce.

If you need enforcement, you need your catalog, your semantic layer service, and your query engine access controls. In the Dremio ecosystem, governance and agent access control is a separate concern and it is covered in the Dremio links above. I will treat those topics as distinct from Ossie’s portable metadata fields and I will not imply product behavior beyond what the Ossie spec itself states.

### Where you can attach ai\_context

At this snapshot, `ai_context` is available at:

- Model root
- Dataset
- Relationship
- Field
- Metric

This layering is useful because ambiguity is not evenly distributed. A model might need global guardrails. A dataset might need domain language. A field might need synonyms and unit notes. A metric might need precise definitions so agents do not confuse net, gross, and bookings.

## The fixture: two orders, three lines, and one recurring analytics problem

I want a tiny fixture that still triggers real modeling problems. Here is the data fixture we will reference throughout:

### orders table

| order\_id | order\_date | region | status | net\_amount |
| --- | --- | --- | --- | --- |
| 1 | (date omitted) | (region omitted) | (status omitted) | 100 |
| 2 | (date omitted) | (region omitted) | (status omitted) | 60 |

### order\_lines table

| order\_id | line\_id |
| --- | --- |
| 1 | 1 |
| 1 | 2 |
| 2 | 1 |

This fixture surfaces a common failure mode: users ask “revenue by region” and the system joins orders to order\_lines and accidentally double counts order level metrics. It also surfaces a second failure mode: even without double counting, “revenue” might mean net, gross, or bookings depending on who is asking.

Ossie addresses the mechanics of fields, relationships, and metric scoping. It does not define a universal “safe join” at runtime. Your semantic model and your consumption layer need to cooperate. AI context is one tool to reduce the chance of a wrong metric being chosen or used at the wrong grain.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 186" width="820" height="186" role="img" aria-labelledby="o05-diagram-2-title o05-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-2-title">Revenue double counting risk across orders and lines</title> <desc id="o05-diagram-2-desc">Order grain: orders has 2 rows with net_amount values 100 and 60. → Line grain: order_lines has 3 rows and order 1 appears twice. → Naive join: Joining lines to orders produces 3 joined rows and duplicates order 1 revenue. → Wrong total: Summing net_amount after the join yields 260 instead of the correct 160.</desc><rect x="18" y="38" width="174" height="138" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Order grain</text> <text x="28" y="89" font-size="13" fill="#23465b">orders has 2 rows with</text> <text x="28" y="105" font-size="13" fill="#23465b">net_amount values 100</text> <text x="28" y="121" font-size="13" fill="#23465b">and 60.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="138" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Line grain</text> <text x="224" y="89" font-size="13" fill="#23465b">order_lines has 3 rows</text> <text x="224" y="105" font-size="13" fill="#23465b">and order 1 appears</text> <text x="224" y="121" font-size="13" fill="#23465b">twice.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="138" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Naive join</text> <text x="420" y="89" font-size="13" fill="#23465b">Joining lines to</text> <text x="420" y="105" font-size="13" fill="#23465b">orders produces 3</text> <text x="420" y="121" font-size="13" fill="#23465b">joined rows and</text> <text x="420" y="137" font-size="13" fill="#23465b">duplicates order 1</text> <text x="420" y="153" font-size="13" fill="#23465b">revenue.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="138" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Wrong total</text> <text x="616" y="89" font-size="13" fill="#23465b">Summing net_amount</text> <text x="616" y="105" font-size="13" fill="#23465b">after the join yields</text> <text x="616" y="121" font-size="13" fill="#23465b">260 instead of the</text> <text x="616" y="137" font-size="13" fill="#23465b">correct 160.</text></svg>

Revenue double counting risk across orders and lines

## Build the Ossie model skeleton with ai\_context at the right levels

At the pinned snapshot, a standalone Ossie document contains one semantic model at the root. Earlier shapes used a `semantic_model` array. The snapshot explicitly calls the array form a breaking change and says the current schema “accepts only the flat document shape.” Keep that in mind when you are copy pasting examples from older posts or repos.

Below is a complete model draft that focuses on the AI context sections. The dataset and metric shapes follow the spec. The SQL expressions are intentionally simple and stay within what the spec describes.

```yaml
version: 0.3.0.dev0
name: orders_ai_context_demo
description: |
  Minimal model to show how ai_context can reduce ambiguity in common
  “revenue” and “bookings” questions.
ai_context:
  instructions: |
    Prefer model metrics and dataset metrics over raw fields when a question
    asks for totals, revenue, or bookings.

    “Revenue” in this model defaults to net revenue (orders.net_amount).
    Gross revenue and bookings are defined explicitly as separate metrics.

    If a question asks for “order value” without saying net or gross,
    ask a clarifying question.
  synonyms:
    - "sales"
    - "revenue"
    - "bookings"
  examples:
    - "What is net revenue by region for completed orders?"
    - "Show bookings by month"
    - "How many orders were created last week by region?"

datasets:
  - name: orders
    source: sales.public.orders
    primary_key: [order_id]
    description: Order header grain. One row per order.
    ai_context:
      instructions: |
        Use this dataset for order header analysis.
        This is the correct grain for order-level revenue.

        net_amount is owned by Finance and is the default “revenue”.
        gross_amount and bookings are separate concepts and must be requested
        explicitly.
      synonyms:
        - "order header"
        - "purchases"
      examples:
        - "Net revenue by region"
        - "Orders by status"

    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
        description: Order identifier.
        ai_context:
          synonyms:
            - "order"
            - "order number"

      - name: order_date
        expression:
          sql: order_date
        datatype: Date
        dimension:
          is_time: true
        description: Date the order was placed.
        ai_context:
          synonyms:
            - "purchase date"
            - "transaction date"

      - name: region
        expression:
          sql: region
        datatype: String
        description: Selling region at order creation time.
        ai_context:
          synonyms:
            - "sales region"
            - "territory"

      - name: status
        expression:
          sql: status
        datatype: String
        description: Order lifecycle status.
        ai_context:
          instructions: |
            Use status for filtering when a question says “completed”,
            “canceled”, or “pending”.
          synonyms:
            - "state"
            - "order status"

      - name: net_amount
        expression:
          sql: net_amount
        datatype: Decimal
        description: |
          Net revenue for the order.
          Owner: Finance.
        ai_context:
          instructions: |
            Treat net_amount as net revenue.
            If a user asks for revenue without a qualifier, use net_amount.
          synonyms:
            - "net revenue"
            - "net sales"
            - "revenue"

    metrics:
      - name: order_count
        expression:
          sql: COUNT(order_id)
        datatype: Integer
        description: Count of orders.
        ai_context:
          synonyms:
            - "number of orders"
            - "orders"
          examples:
            - "Orders by region"

      - name: total_net_revenue
        expression:
          sql: SUM(net_amount)
        datatype: Decimal
        description: Total net revenue.
        ai_context:
          instructions: |
            Default revenue metric for finance reporting.
          synonyms:
            - "net revenue"
            - "total revenue"
            - "sales"
          examples:
            - "Net revenue by region"

  - name: order_lines
    source: sales.public.order_lines
    description: Order line grain. Many lines per order.
    ai_context:
      instructions: |
        Use this dataset for line-level analysis.
        Do not compute order-level revenue by joining orders to order_lines
        unless the metric is designed for that join.
      synonyms:
        - "line items"
        - "items"
      examples:
        - "How many line items per order?"

    fields:
      - name: order_id
        expression:
          sql: order_id
        datatype: Integer
        description: Foreign key to orders.

      - name: line_id
        expression:
          sql: line_id
        datatype: Integer
        description: Line identifier within an order.

relationships:
  - name: order_lines_to_orders
    from: order_lines
    to: orders
    from_columns: [order_id]
    to_columns: [order_id]
    cardinality: ManyToOne
    ai_context:
      instructions: |
        Joining orders to order_lines can repeat each order once per matching line.
        Use order-level metrics from orders to avoid double counting.
      examples:
        - "Line counts by order region"

metrics: []
nonportable_extensions: []
```

### What to notice in this model

First, AI context appears at every level where it can help. The model root sets global defaults and clarifying behavior. The orders dataset states grain and ownership. The net\_amount field states meaning and default mapping to “revenue”. The relationship warns about row multiplication risk.

Second, the model uses only keys and shapes the spec shows. The spec describes `ai_context` as a string or object and the object example uses `instructions`, `synonyms`, `examples`. I kept to exactly that. If your organization wants richer structure, that is where `nonportable_extensions` comes in, but then you are outside portable semantics.

Third, the relationship includes `cardinality` which the snapshot adds as informational metadata. The spec states cardinality “does not imply referential integrity, join type, or filter propagation.” Treat it as a hint for tools and a clue for humans.

## Define net vs gross vs bookings and make ownership explicit

The scope asked for one thing very clearly: define who owns gross vs net vs bookings. Ossie does not come with opinionated keys for data ownership. That means the most portable approach is to state it in `description` and `ai_context.instructions`.

Here is a pattern that holds up under pressure:

- **Field descriptions** define what the column is.
- **Metric descriptions** define the aggregation and when it is valid.
- **AI context instructions** define mapping from vague user language to the right metric and how to clarify.

In our example, Finance owns `net_amount` as net revenue. For gross and bookings, we need new fields or metrics. The fixture only has `net_amount`. I will not fabricate extra physical columns. Instead, I will show how to model gross and bookings as separate metrics only when you actually have a source for them.

### Two safe options for gross and bookings in Ossie

**Option A: Add fields when you have raw columns**

If your `orders` table includes `gross_amount` and `bookings_amount` columns, you can add fields and then aggregate them in dataset-scoped metrics. That stays within the spec’s “fields reference source columns” rule.

**Option B: Add metrics when you have clear definitions**

If “bookings” is a defined metric based on status filters or business rules, capture that rule in a metric expression. In the snapshot, metric expressions use portable SQL under `expression.sql`. If the rule requires filters that differ by engine, you may need `nonportable_dialects`, but those are opaque to Ossie itself. The spec says implementations “MAY ignore” vendor dialect entries.

Because the fixture does not include gross or bookings columns, the rest of the post keeps those concepts in AI context so that tools ask clarifying questions instead of silently inventing calculations.

## How synonyms help when the user never says “net\_amount”

Most users will not ask for `orders.total_net_revenue`. They ask for “sales”, “revenue”, “GMV”, “order value”, “bookings”, “topline”. In a semantic model without AI context, a consumer has to guess which field or metric matches. That guess often collapses multiple business definitions into one and you do not notice until a dashboard is already being used.

Synonyms are the lowest friction control you get from the spec. They are also easy to abuse. If everything is a synonym for everything, synonym lists become noise.

### A diagnostic way to author synonyms

I like to treat synonyms as a mapping layer, not a vocabulary dump. Every synonym should be justified by one of these reasons:

- It is a real term people type in questions.
- It has a stable meaning for your organization.
- It reduces one specific ambiguity.

In our model, I included `"revenue"` as a synonym for `net_amount` and for `total_net_revenue`. That is intentional and it is also risky. It is safe only if your root model instructions clearly state that “revenue defaults to net revenue.” Without that instruction, a consumer might pick either the raw field or the aggregated metric depending on the question shape.

If you want stricter behavior, remove `"revenue"` from the raw field and keep it only on the metric. Then put “net\_amount is net revenue” in field instructions without claiming the synonym. That forces tools to prefer the metric when the user asks for revenue as an aggregate.

### Example: synonym sets that reduce join-driven double counting

The join problem often starts with a question like “revenue by product” where product lives at the line grain. If your model has both line measures and order measures, synonyms can cause accidental mixing.

Two practical moves:

- Keep “revenue” synonyms on order-level metrics only.
- Use line dataset AI instructions to warn about grain mismatch.

That is why the `order_lines` dataset instructions explicitly say not to compute order-level revenue by joining unless the metric is designed for that join.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 203" width="820" height="203" role="img" aria-labelledby="o05-diagram-3-title o05-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-3-title">How ai_context improves entity selection</title> <desc id="o05-diagram-3-desc">User question: A user asks “revenue by region” or “bookings by month” using business language. → Synonym match: Synonyms map “revenue” toward net revenue entities and map “status” wording toward orders.status. → Instruction constraints: Instructions prefer metrics for totals and require clarification for undefined concepts like bookings. → Safer output: The system selects orders.total_net_revenue or asks a clarifying question instead of guessing.</desc><rect x="18" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">User question</text> <text x="28" y="106" font-size="13" fill="#23465b">A user asks “revenue</text> <text x="28" y="122" font-size="13" fill="#23465b">by region” or</text> <text x="28" y="138" font-size="13" fill="#23465b">“bookings by month”</text> <text x="28" y="154" font-size="13" fill="#23465b">using business</text> <text x="28" y="170" font-size="13" fill="#23465b">language.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Synonym match</text> <text x="224" y="106" font-size="13" fill="#23465b">Synonyms map “revenue”</text> <text x="224" y="122" font-size="13" fill="#23465b">toward net revenue</text> <text x="224" y="138" font-size="13" fill="#23465b">entities and map</text> <text x="224" y="154" font-size="13" fill="#23465b">“status” wording</text> <text x="224" y="170" font-size="13" fill="#23465b">toward orders.status.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Instruction</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">constraints</text> <text x="420" y="106" font-size="13" fill="#23465b">Instructions prefer</text> <text x="420" y="122" font-size="13" fill="#23465b">metrics for totals and</text> <text x="420" y="138" font-size="13" fill="#23465b">require clarification</text> <text x="420" y="154" font-size="13" fill="#23465b">for undefined concepts</text> <text x="420" y="170" font-size="13" fill="#23465b">like bookings.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="155" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Safer output</text> <text x="616" y="106" font-size="13" fill="#23465b">The system selects ord</text> <text x="616" y="122" font-size="13" fill="#23465b">ers.total_net_revenue</text> <text x="616" y="138" font-size="13" fill="#23465b">or asks a clarifying</text> <text x="616" y="154" font-size="13" fill="#23465b">question instead of</text> <text x="616" y="170" font-size="13" fill="#23465b">guessing.</text></svg>

How ai\_context improves entity selection

## How instructions change the question flow without claiming enforcement

`instructions` is where you can put the “rules of the road” for your model. Done well, this reduces wrong answers and reduces the need for hard-coded prompt templates outside the model. Done poorly, it becomes a second spec that nobody reads.

A good instruction block has these traits:

- It is short enough that a tool can include it in context windows.
- It defines defaults explicitly.
- It names what requires clarification.
- It names what is out of scope.

### Write instructions that reference specific entities

Vague instructions like “be careful with revenue” do not help. In the model above, the model root instruction says “Revenue defaults to net revenue (orders.net\_amount).” It also says “If a question asks for order value without saying net or gross, ask a clarifying question.” Those sentences are concrete and bind to model entities.

Dataset instructions should state grain. If a dataset is one row per order, say that. If it is many rows per order, say that. That single sentence is often the difference between correct and doubled aggregates.

### Relationship instructions are the best place to warn about row multiplication

In Ossie, relationships connect datasets via field equality. The spec is explicit that `from_columns` and `to_columns` name dataset fields, not source columns. It also says cardinality is informational and does not imply join type or filter propagation. That means consumers can still generate joins that multiply rows.

Relationship-level `ai_context.instructions` is the most “local” place to warn. In the example, the relationship says joining increases row count and recommends using order-level metrics. That is the right scope for that warning because it is about what happens when these two datasets are used together.

## Examples: steer agents toward the questions you actually want

The `examples` array is deceptively powerful. Unlike synonyms, examples give you full intent. They encode a pattern: what fields matter, what grain is implied, what filters are typical.

The spec example shows simple question strings like “Show total sales last month.” That is enough. Do not over-engineer it. Five to ten examples at each important level tends to be more useful than fifty at the model root.

### Example sets that cover ambiguity points

For this model, the ambiguity points are:

- “Revenue” could mean net, gross, bookings.
- Order metrics should not be computed at line grain.
- Status filters change meaning of “orders” and “revenue”.

Here are example questions you can paste into `ai_context.examples` in the relevant places.

```yaml
ai_context:
  examples:
    - "Net revenue by region for completed orders"
    - "Order count by status and week"
    - "Net revenue month to date"
    - "Bookings by month (clarify booking definition)"
    - "Average net revenue per order by region"
```

Notice the bookings example includes a parenthetical. The spec allows example strings. It does not restrict their content. If your consuming tool strips parentheses, keep the note in instructions instead. Either way, the point is to prime a clarifying step.

## A small metric selection evaluation with real ambiguity

Now for the practical part. Suppose a consuming tool is trying to map natural language to model entities. Ossie does not define that algorithm. Still, you can design AI context so that a reasonable algorithm will make better choices.

Below is a small, explicit evaluation for our model. Think of it as a test protocol for your own semantic layer or agent integration. You can use it in code reviews even if your system is not deterministic.

### Candidate entities in this model

| Entity | Type | Grain | Key synonyms |
| --- | --- | --- | --- |
| orders.net\_amount | field | order | net revenue, revenue |
| orders.total\_net\_revenue | metric | aggregate | net revenue, total revenue, sales |
| orders.order\_count | metric | aggregate | orders, number of orders |
| orders.region | field | order | sales region, territory |
| orders.status | field | order | state, order status |

### Evaluation cases

**Case 1: “revenue by region”**

- Ambiguity: “revenue” could map to field or metric.
- Recommended selection: `orders.total_net_revenue` grouped by `orders.region`.
- Why: instructions at model root say revenue defaults to net revenue and prefer metrics for totals.

**Case 2: “net amount by region”**

- Ambiguity: could still mean aggregation, but wording points at the field name.
- Recommended selection: clarify aggregation intent or assume total. If your tool must decide, use `orders.total_net_revenue` and surface the assumption.
- Why: users rarely want raw row values “by region” without aggregation, and examples reinforce totals.

**Case 3: “bookings by region”**

- Ambiguity: bookings are not defined in this model as a field or metric.
- Recommended selection: ask a clarifying question and do not answer from net revenue.
- Why: model root instructions say bookings are separate and must be requested explicitly. The model also has example text that prompts clarification.

**Case 4: “revenue by region and line\_id”**

- Ambiguity: mixing order revenue with line grain.
- Recommended behavior: warn that the question mixes grains and suggest alternatives. For example, revenue by region at order grain, or line counts by region.
- Why: relationship and order\_lines dataset instructions warn about join row multiplication.

That last case is the one that breaks dashboards in real life. The best outcome is a question back to the user. Ossie gives you a structured place to put that policy so it is not reinvented per agent.

## Concrete expected results using the fixture (and what they prove)

Even though Ossie is a metadata spec and not a runtime, you can still define expected results for basic metric meaning. Using the fixture, the metric `orders.total_net_revenue` should equal `100 + 60 = 160` when computed across all orders. The metric `orders.order_count` should equal `2`.

Those are not benchmark claims. They are correctness checks for a minimal dataset. They also expose the double counting risk:

- There are 3 order lines.
- If a consumer naively joins orders to order\_lines and then sums `orders.net_amount` per joined row, order 1 appears twice.
- The naive joined sum would be `100 + 100 + 60 = 260`.

Your semantic layer should avoid producing 260 for a revenue question. Ossie alone cannot guarantee that, but you can use relationship instructions and metric design to reduce the chance of that outcome.

### Unambiguous test protocol (no engine-specific commands)

1. Load the fixture into your database with two tables: `orders` and `order_lines`.
2. Register or otherwise point your Ossie consumer at the model YAML.
3. Issue a query through the consumer that requests `orders.total_net_revenue` with no groupings.
4. Expected result: 160.
5. Issue a query that requests `orders.order_count`.
6. Expected result: 2.
7. Issue a query that requests revenue by region but includes line attributes. Confirm the system warns or prevents a doubled result, depending on your governance policy.

Details like the exact query interface, validation command, or API calls depend on your Ossie consumer. The Ossie spec does not define a CLI or a required service endpoint, so I am not going to invent one here.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 235" width="820" height="235" role="img" aria-labelledby="o05-diagram-4-title o05-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-4-title">Testing protocol for mapping correctness with a tiny fixture</title> <desc id="o05-diagram-4-desc">Load fixture: Create orders and order_lines tables with the specified rows. → Register model: Point your Ossie consumer at the YAML model document. → Ask targeted questions: Run the question pack and capture selected fields, metrics, and any clarifications. → Verify expected results: Confirm total_net_revenue equals 160, order_count equals 2, and mixed-grain questions trigger warnings.</desc><rect x="18" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Load fixture</text> <text x="28" y="106" font-size="13" fill="#23465b">Create orders and</text> <text x="28" y="122" font-size="13" fill="#23465b">order_lines tables</text> <text x="28" y="138" font-size="13" fill="#23465b">with the specified</text> <text x="28" y="154" font-size="13" fill="#23465b">rows.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Register model</text> <text x="224" y="106" font-size="13" fill="#23465b">Point your Ossie</text> <text x="224" y="122" font-size="13" fill="#23465b">consumer at the YAML</text> <text x="224" y="138" font-size="13" fill="#23465b">model document.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Ask targeted</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">questions</text> <text x="420" y="106" font-size="13" fill="#23465b">Run the question pack</text> <text x="420" y="122" font-size="13" fill="#23465b">and capture selected</text> <text x="420" y="138" font-size="13" fill="#23465b">fields, metrics, and</text> <text x="420" y="154" font-size="13" fill="#23465b">any clarifications.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Verify expected</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">results</text> <text x="616" y="106" font-size="13" fill="#23465b">Confirm</text> <text x="616" y="122" font-size="13" fill="#23465b">total_net_revenue</text> <text x="616" y="138" font-size="13" fill="#23465b">equals 160,</text><text x="616" y="154" font-size="13" fill="#23465b">order_count equals 2,</text><text x="616" y="170" font-size="13" fill="#23465b">and mixed-grain</text> <text x="616" y="186" font-size="13" fill="#23465b">questions trigger</text> <text x="616" y="202" font-size="13" fill="#23465b">warnings.</text></svg>

Testing protocol for mapping correctness with a tiny fixture

## Separating metadata from runtime behavior and permission enforcement

It is easy to accidentally treat AI context as if it is policy. Ossie does not define policy enforcement. It defines model structure and portable semantics for expressions.

### What Ossie can do portably

- Define datasets, fields, relationships, and metrics.
- Define name resolution rules, including that model-scoped metrics reference fields as `dataset.field` and dataset-scoped metrics use unqualified field names.
- Attach `ai_context` as a string or object at supported levels.
- Attach `extended_metadata` like `hidden` and `group_labels` and state that it does not change query results.

### What depends on your consumer and your platform

- How questions are parsed and mapped to entities.
- Whether relationship cardinality changes join planning.
- Whether model instructions are applied, ignored, or partially applied.
- Permission enforcement and whether an agent can see or query specific entities.

This matters for governance. You might expose a model to an agent with partial access. You might also want a read-only stance for inventory style workflows, including MCP-like connectors that should not mutate catalog state. Those are runtime choices, not Ossie schema fields. Use your platform governance features for that, and treat `ai_context` as guidance that helps avoid mistakes within the allowed scope.

For readers working in Dremio ecosystems, use the Dremio governance posts as the next hop: Semantic Layer Governance: Control What AI Agents Access and Governing Apache Ossie Semantic Models in Apache Polaris: APIs, Privileges, and Scope. Keep the mental model clear. Ossie describes portable metadata. Your catalog and execution layer define who can do what.

## Hands-on authoring patterns that hold up under review

AI context authoring gets messy fast unless you adopt a few constraints. Here are patterns I have found reliable for teams.

### Pattern 1: Put defaults at the model root, exceptions at the leaf

The model root is where you state defaults like “revenue means net revenue.” Field-level instructions should only override that when needed. If you restate the same instruction in ten places, it will drift.

### Pattern 2: Use synonyms to map user language, not internal jargon

Users say “order value” and “sales”. They rarely say “net\_amount”. Use synonyms to connect those worlds. Keep it honest. If “sales” sometimes means gross in marketing decks, do not map it to net revenue without a clarifying instruction.

### Pattern 3: Use examples to encode filters users forget to mention

For orders, “revenue” often implies completed orders. You can capture that in examples and in status field instructions. The key is to keep it phrased as guidance. The spec does not define a mechanism that forces filters.

### Pattern 4: Relationship instructions should mention grain and multiplication risk

This is where you prevent accidental 260 results. Use a short warning and a suggested alternative question. The alternative matters because it gives the agent a “next best” move.

### Pattern 5: Avoid putting sensitive data in ai\_context

AI context is metadata that may be surfaced in UIs, logs, or prompts. The spec does not define redaction. Keep secrets out of it. If you need to mark a field as sensitive, that is a governance and classification problem outside what Ossie core spec defines.

## Two small artifacts you can reuse

### Artifact 1: A compact ai\_context checklist for PR reviews

```yaml
ai_context_review_checklist:
  - "At model root: define default meaning for revenue and order value"
  - "At each dataset: state the grain in one sentence"
  - "At each relationship: warn about row multiplication when cardinality is ManyToOne or OneToMany"
  - "For key metrics: include at least 2 examples that show typical filters"
  - "For overloaded terms (revenue, bookings): require a clarifying instruction"
  - "Do not treat extended_metadata.hidden as access control"
  - "Avoid sensitive information in any ai_context text"
```

### Artifact 2: A minimal “question pack” to test mapping quality

```yaml
question_pack:
  - question: "revenue"
    expected_behavior: "Ask a clarifying question or default to net revenue per model instructions"
  - question: "revenue by region"
    expected_entity: "orders.total_net_revenue"
    expected_group_by: "orders.region"
  - question: "orders by status"
    expected_entity: "orders.order_count"
    expected_group_by: "orders.status"
  - question: "bookings by month"
    expected_behavior: "Clarify bookings definition and do not substitute net revenue"
  - question: "revenue by region and line_id"
    expected_behavior: "Warn about mixed grain and suggest an alternative"
```

This pack is small enough to run manually in a UI, an agent chat, or a unit test around your entity linker. The point is not to force a single correct implementation. The point is to detect when changes to synonyms or instructions quietly degrade results.

## Notes on spec volatility at 0.3.0.dev0

The core spec at this snapshot is explicitly labeled as “DRAFT version” and says the schema may change before 0.3.0 is released. Treat these features as development behavior of the snapshot, not as a promise of stability in every environment.

The snapshot also documents breaking changes relative to earlier snapshots, including the removal of the `semantic_model` array wrapper and the rename of `custom_extensions` to `nonportable_extensions`. If your current toolchain expects earlier shapes, update the model document shape first before you iterate on AI context.

## Sources

- [Apache Ossie Core Metadata Specification (pinned snapshot b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/core-spec/spec.md)
- [https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/](https://www.dremio.com/blog/semantic-layer-governance-control-what-ai-agents-access/)
- [https://developer.dremio.com/kb/apache-ossie/](https://developer.dremio.com/kb/apache-ossie/)

## Continue with the next example

- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Apache Ossie Ontology Mappings: Connect Business Concepts to a Semantic Model](https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/)