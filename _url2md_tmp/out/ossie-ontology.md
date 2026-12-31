---
title: "Ossie Ontology Mappings for Customer and Order"
url: "https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model.webp"
siteName: "Dremio"
publishedAt: "2026-12-17T15:35:12+00:00"
summary: "Learn Apache Ossie ontology mappings with hands-on YAML for Customer and Order, identity vs role mapping, validation, and traceability."
adapter: "generic"
capturedAt: "2026-12-31T05:45:36.016Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Ossie Ontology Mappings for Customer and Order

Ontology mappings are the missing join between business language and a semantic model. In Apache Ossie, you define business concepts in an ontology, you define datasets and fields in a semantic model, then you write a separate mapping document that states exactly how a dataset field like `ORDERS.net_amount` becomes an `Amount` value, and how that value becomes the final role in an ontology relationship like `Order.net_amount`.

This post focuses on the mapping document shape in the current Ossie development snapshot pinned at commit `b796238b4b296aa0817274dfef6f10d59952805b`. That snapshot is versioned as `0.3.0.dev0` and is explicitly unreleased and mutable, so treat every behavior here as development behavior, not as a guarantee across all readers, catalogs, or query engines. The mapping spec itself makes room for vendor specific extensions, and ontology resolution is implementation specific.

For broader context on Ossie and how Dremio talks about open semantic interchange, start with these Dremio links:

- [Apache Ossie incubating: the new name for Open Semantic Interchange](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/)
- [Governing Apache Ossie semantic models in Apache Polaris](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [Apache Ossie knowledge base](https://developer.dremio.com/kb/apache-ossie/)

## TL;DR

- An Ossie ontology defines concepts and relationships with business meaning.
- An Ossie mapping document is a separate file that references exactly one ontology and exactly one semantic model, then maps model fields to ontology concepts and relationships.
- Identity mapping is about finding the object. In Ossie this is driven by identifying relationships declared via `identify_by`.
- Role mapping is about supplying objects into relationship roles. In Ossie this is expressed via link mapping trees that avoid repeating the same “how do I find the Order object” logic in every relationship.
- Document validation is schema level. Population rules like non empty identifiers, multiplicity, and `requires` constraints exist in the ontology spec, but enforcement depends on the consumer.

## What Ossie means by ontology and mapping

In the Ossie ontology specification, an ontology is a hierarchical conceptual model built from concepts, relationships, and business rules. Concepts are either `EntityType` or `ValueType`, and every concept has a non empty unique `name`. Relationships are grouped under the concept that plays their first role, and each relationship is identified by concatenating concept name and relationship name, like `Person.earns`. Relationships have set semantics and links do not contain nulls. These details come directly from the ontology specification in the pinned snapshot (`0.3.0.dev0`) at [ontology/ontology.md](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/ontology/ontology.md).

Mappings are addressed in the same document under “Ontology mappings”. The key point is that mappings are now meant to be standalone mapping documents validated against `ontology/mapping.json`, and embedded mappings inside the ontology document are deprecated. The ontology spec states that the deprecated `ontology_mappings` list is accepted only so existing documents continue to validate, but new work should use separate mapping documents. That separation is reinforced in the spec changes log for `0.3.0.dev0` ([docs/spec\_changes.md](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)), which calls out separating ontology, model, and mapping documents as an intentional change.

The mapping document shape is simple at the top. It carries a `version`, a `name`, references to an ontology document and a semantic model document, then a list of `concept_mappings`. Each concept mapping can map objects, links, or both, depending on what part of the ontology you are populating.

That is the heart of the workflow: you keep the ontology stable in business terms, you keep the semantic model stable in dataset terms, and you connect them with a mapping document that can change as your physical storage changes.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 235" width="820" height="235" role="img" aria-labelledby="o06-diagram-1-title o06-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-1-title">From datasets to business concepts with a mapping document</title> <desc id="o06-diagram-1-desc">Semantic model: Datasets like ORDERS and ORDER_LINES expose fields such as order_id, net_amount, and line_nr. → Ontology: Business concepts like Order, Amount, and OrderLineItem define meaning, identity, and constraints. → Mapping document: A standalone file references one model and one ontology, then maps fields to concepts and relationships. → Resolver and consumer: An implementation resolves the references, validates shapes, and uses mappings to interpret data as ontology objects and links.</desc><rect x="18" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Semantic model</text> <text x="28" y="106" font-size="13" fill="#23465b">Datasets like ORDERS</text> <text x="28" y="122" font-size="13" fill="#23465b">and ORDER_LINES expose</text> <text x="28" y="138" font-size="13" fill="#23465b">fields such as</text> <text x="28" y="154" font-size="13" fill="#23465b">order_id, net_amount,</text><text x="28" y="170" font-size="13" fill="#23465b">and line_nr.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Ontology</text> <text x="224" y="106" font-size="13" fill="#23465b">Business concepts like</text> <text x="224" y="122" font-size="13" fill="#23465b">Order, Amount, and</text> <text x="224" y="138" font-size="13" fill="#23465b">OrderLineItem define</text> <text x="224" y="154" font-size="13" fill="#23465b">meaning, identity, and</text> <text x="224" y="170" font-size="13" fill="#23465b">constraints.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Mapping document</text> <text x="420" y="106" font-size="13" fill="#23465b">A standalone file</text> <text x="420" y="122" font-size="13" fill="#23465b">references one model</text> <text x="420" y="138" font-size="13" fill="#23465b">and one ontology, then</text> <text x="420" y="154" font-size="13" fill="#23465b">maps fields to</text> <text x="420" y="170" font-size="13" fill="#23465b">concepts and</text> <text x="420" y="186" font-size="13" fill="#23465b">relationships.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Resolver and</text> <text x="616" y="78" font-size="15" font-weight="700" fill="#082641">consumer</text> <text x="616" y="106" font-size="13" fill="#23465b">An implementation</text> <text x="616" y="122" font-size="13" fill="#23465b">resolves the</text> <text x="616" y="138" font-size="13" fill="#23465b">references, validates</text> <text x="616" y="154" font-size="13" fill="#23465b">shapes, and uses</text> <text x="616" y="170" font-size="13" fill="#23465b">mappings to interpret</text> <text x="616" y="186" font-size="13" fill="#23465b">data as ontology</text> <text x="616" y="202" font-size="13" fill="#23465b">objects and links.</text></svg>

From datasets to business concepts with a mapping document

## The concrete goal: Customer and Order with a separate mapping document

We are going to model two business concepts:

- **Customer**: an entity concept that represents a buyer.
- **Order**: an entity concept representing a customer order.

We will also include an **OrderLineItem** concept because it is the cleanest way to demonstrate compound identity mapping in Ossie using `referent_mappings`. The ontology spec has an explicit example of a compound identifier concept (`OrderLineItem`) with identifying relationships `nr` and `order`, and then shows exactly how nested referent mappings work to build that identity. We will follow that pattern closely so we do not invent the identity mechanism.

On the semantic model side, the example fixture is:

- `orders`: (order\_id=1, net\_amount=100), (order\_id=2, net\_amount=60)
- `order_lines`: (order\_id=1, line\_nr=1), (order\_id=1, line\_nr=2), (order\_id=2, line\_nr=1)

The mapping document will use dataset fields in expressions such as `ORDERS.order_id` and `ORDERS.net_amount`, and will use a second dataset `ORDER_LINES` with `ORDER_LINES.order_id` and `ORDER_LINES.line_nr`. The ontology spec describes mapping expressions as SQL expressions over fields of one or more datasets, and examples use a `DATASET.FIELD` style like `LINEITEMS.L_ORDERKEY` and `METRICS.SALES`. We will mirror that style.

## Step 1: Define the ontology in business language

Below is a small ontology file that defines `Customer`, `Order`, and `OrderLineItem`, plus the value types needed by our fixture: `OrderId`, `LineNr`, and `Amount`. This follows the pinned ontology schema:

- The root key is `concepts`, not `ontology`, consistent with the `0.3.0.dev0` breaking change described in the spec changes log.
- Concepts use `name` for their own name.
- Value types extend built in value concepts like `Integer` and `Decimal`.
- Entity types can declare `identify_by` naming one or more identifying relationships.
```yaml
name: CommerceOntology
version: 0.3.0.dev0
description: Business ontology for customers and orders.
concepts:
  - name: OrderId
    type: ValueType
    extends: [Integer]
    description: Business identifier for an order.

  - name: LineNr
    type: ValueType
    extends: [Integer]
    description: Line number within an order.

  - name: Amount
    type: ValueType
    extends: [Decimal]
    description: Monetary amount.
    requires:
      - "Amount > 0.0"

  - name: Customer
    type: EntityType
    description: A customer in the commerce domain.
    # Intentionally left without identify_by in this minimal example.
    # The fixture data provided for this post has no customer key.

  - name: Order
    type: EntityType
    description: A customer order.
    identify_by: [nr]
    relationships:
      - name: nr
        roles:
          - concept: OrderId
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderId}"

      - name: net_amount
        roles:
          - concept: Amount
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} has net amount {Amount}"

  - name: OrderLineItem
    type: EntityType
    description: A line item within an order.
    identify_by: [nr, order]
    requires:
      - "OrderLineItem.nr"
      - "OrderLineItem.order"
    relationships:
      - name: nr
        roles:
          - concept: LineNr
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} has line number {LineNr}"

      - name: order
        roles:
          - concept: Order
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} belongs to {Order}"
```

### Why Customer is present even if we cannot populate it from the fixture

A mapping document can only map what your semantic model exposes. The fixture given for this post includes orders and order lines, but no customer identifier. Rather than inventing a customer key or inventing dataset columns, this ontology keeps `Customer` as a business concept placeholder and focuses the working mapping on `Order` and `OrderLineItem`.

That separation is a practical benefit of having an ontology. You can carry stable business definitions even when a particular semantic model does not contain all the datasets needed to populate every concept.

## Step 2: Describe the semantic model datasets and fields

The mapping spec references “the Ossie core semantic model spec” for how datasets and fields are declared, and the ontology spec mapping section assumes dataset field names exist for expressions to reference. The core semantic model document is not included in the upstream documentation for this post, so I will not claim an exact complete semantic model file shape here.

What we can state with confidence from the upstream documentation is the naming convention used in mapping expressions. In the ontology mapping examples, expressions reference dataset names and fields like `PERSONS.SSN`, `LINEITEMS.L_ORDERKEY`, and `METRICS.SALES`. So for our fixture, we will assume the semantic model exposes datasets named `ORDERS` and `ORDER_LINES` with fields:

- `ORDERS.order_id`
- `ORDERS.net_amount`
- `ORDER_LINES.order_id`
- `ORDER_LINES.line_nr`

If you need the exact semantic model YAML and its schema validated shape, use the Apache Ossie documentation and the Dremio Ossie knowledge base as your starting point: [https://developer.dremio.com/kb/apache-ossie/](https://developer.dremio.com/kb/apache-ossie/). Any additional keys beyond dataset and field naming are omitted here on purpose.

## Step 3: Write a standalone mapping document

The pinned ontology specification defines a mapping document as a separate file with these required pieces:

- `version`, `name`
- `ontology_ref` and `semantic_model_ref` with a required `name` and optional `iri`
- `concept_mappings`, each mapping a concept to `object_mappings` and or `link_mappings`

Here is a mapping document that does three things:

1. Maps `Order` objects by mapping `ORDERS.order_id` to the identifying value type (`OrderId`) used by the identifying relationship `Order.nr`.
2. Maps the relationship `Order.net_amount` by providing an `Amount` computed from `ORDERS.net_amount`.
3. Maps `OrderLineItem` objects using compound identity, mapping the line number and mapping the associated `Order` object by nesting referent mappings the same way the ontology spec shows for `OrderLineItem`.
```yaml
version: 0.3.0.dev0
name: CommerceModelToOntologyMapping
description: Maps ORDERS and ORDER_LINES datasets into the CommerceOntology.

ontology_ref:
  name: CommerceOntology
  iri: ./commerce.ontology.yaml

semantic_model_ref:
  name: CommerceSemanticModel
  iri: ./commerce.semantic_model.yaml

concept_mappings:
  - concept: Order

    # Identity mapping: Order objects are located through Order.nr, which is a simple identifier.
    object_mappings:
      - expression: ORDERS.order_id

    # Role mapping: map fields into relationships grouped under Order.
    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.nr
              expression: ORDERS.order_id
        children:
          - object_mapping:
              concept: Amount
              expression: ORDERS.net_amount
            relationship: net_amount

  - concept: OrderLineItem

    # Compound identity mapping: uses identifying relationships nr and order.
    object_mappings:
      - referent_mappings:
          - relationship: nr
            expression: ORDER_LINES.line_nr
          - relationship: order
            referent_mappings:
              - relationship: Order.nr
                expression: ORDER_LINES.order_id
```

### What this mapping document is doing, in Ossie terms

The ontology spec splits mapping mechanics into object mappings and link mappings.

**Object mappings** populate the objects of a concept. The spec states that when a concept is a value type, or an entity type with a simple identifier, an object mapping can be just a SQL expression. It even gives the `Person` example where `Person` has a simple identifier through `Person.nr`, and the mapping uses `expression: PERSONS.SSN` to locate persons. Our `Order` concept is modeled the same way: it has `identify_by: [nr]` and `Order.nr` links an `Order` to an `OrderId` value type. That is why `expression: ORDERS.order_id` is enough for `Order` object mapping.

**Referent mappings** exist for entity concepts that are not simply identified by a single value type. The ontology spec’s mapping section describes referent mappings as a list keyed by identifying relationship names, each giving an expression that computes the identifying values, and it includes a detailed compound identity example for `OrderLineItem`. Our `OrderLineItem` mapping follows that structure closely, including the nested mapping under `order` because `Order` is itself an entity.

**Link mappings** populate relationships grouped under the concept. The spec defines link mappings as a tree structure where each node maps to tuples of objects, and optionally names a relationship whose links include those tuples. This is how you avoid rewriting the “find the Order object” logic for every relationship under `Order`. In our mapping, the root node maps to `Order` via `Order.nr` and then a child node maps the `Amount` role and names the `net_amount` relationship.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 219" width="820" height="219" role="img" aria-labelledby="o06-diagram-2-title o06-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-2-title">Link mapping tree for Order.net_amount</title> <desc id="o06-diagram-2-desc">Root tuple: Map to the Order object by referent mapping through the identifying relationship Order.nr using ORDERS.order_id. → Child tuple extension: Add the Amount object by mapping ORDERS.net_amount to concept Amount. → Relationship population: Name relationship net_amount at the child node to create (Order, Amount) links. → Reuse: The root Order mapping can be reused for additional Order relationships without repeating identity logic.</desc><rect x="18" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Root tuple</text> <text x="28" y="106" font-size="13" fill="#23465b">Map to the Order</text> <text x="28" y="122" font-size="13" fill="#23465b">object by referent</text> <text x="28" y="138" font-size="13" fill="#23465b">mapping through the</text> <text x="28" y="154" font-size="13" fill="#23465b">identifying</text> <text x="28" y="170" font-size="13" fill="#23465b">relationship Order.nr</text> <text x="28" y="186" font-size="13" fill="#23465b">using ORDERS.order_id.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Child tuple</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">extension</text> <text x="224" y="106" font-size="13" fill="#23465b">Add the Amount object</text> <text x="224" y="122" font-size="13" fill="#23465b">by mapping</text> <text x="224" y="138" font-size="13" fill="#23465b">ORDERS.net_amount to</text> <text x="224" y="154" font-size="13" fill="#23465b">concept Amount.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Relationship</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">population</text> <text x="420" y="106" font-size="13" fill="#23465b">Name relationship</text> <text x="420" y="122" font-size="13" fill="#23465b">net_amount at the</text> <text x="420" y="138" font-size="13" fill="#23465b">child node to create</text> <text x="420" y="154" font-size="13" fill="#23465b">(Order, Amount) links.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Reuse</text> <text x="616" y="106" font-size="13" fill="#23465b">The root Order mapping</text> <text x="616" y="122" font-size="13" fill="#23465b">can be reused for</text> <text x="616" y="138" font-size="13" fill="#23465b">additional Order</text> <text x="616" y="154" font-size="13" fill="#23465b">relationships without</text> <text x="616" y="170" font-size="13" fill="#23465b">repeating identity</text> <text x="616" y="186" font-size="13" fill="#23465b">logic.</text></svg>

Link mapping tree for Order.net\_amount

## Identity mapping versus role mapping: how to debug the difference

Most mapping failures I see in practice come down to confusing object identity with relationship roles. Ossie’s mapping schema forces you to separate them, which is good, but it also means you need a method to diagnose which side is wrong.

### Identity mapping: can you name the object unambiguously

Identity mapping is about answering: “What is an Order object in this model, and how do I reference it again later?” In the Ossie ontology spec, the mechanism for preferred identifiers is:

- Entity types are referenced using one or more identifying relationships.
- The `identify_by` array lists the names of relationships that form the preferred identifier.
- Identifying relationships are always binary, and their first role is played by the entity being referenced.

In our ontology, `Order` is identified by `nr`. That relationship is binary, and it links `Order` to `OrderId`.

In our mapping, we rely on that by setting:

```yaml
object_mappings:
  - expression: ORDERS.order_id
```

If a consumer cannot build stable `Order` objects from that expression, then every downstream relationship that needs an `Order` will wobble.

Concrete diagnostic checks you can apply without any special tooling:

- **Check identifier completeness**: does every row that participates in order facts have a non null order id value. The ontology spec says relationship links do not contain nulls. A consumer might reject nulls, drop rows, or error out.
- **Check identifier uniqueness**: a `OneToOne` multiplicity on `Order.nr` describes a functional constraint. The ontology spec defines `OneToOne` as many to one in both directions for binary relationships. If two different orders share the same `OrderId`, the identifier collapses.
- **Check type alignment**: `OrderId` extends `Integer`. If your field is a string, you either cast in the mapping expression or change the ontology value type. The mapping spec calls the expression SQL, so casting is in scope of the expression language supported by the consumer, but the exact portable function set is outside the supplied ontology mapping text.

### Role mapping: can you populate a relationship’s last role reliably

Role mapping is about constructing relationship links as tuples. For example, our `Order.net_amount` relationship is binary. Its first role is `Order` and its second role is `Amount`. A link mapping for it has to reliably provide both objects.

The link mapping tree is designed to encode that structure. In our mapping, the root node yields `(Order)` tuples and the child node yields `(Order, Amount)` tuples by extending the parent tuple with an `Amount`.

If your `Order` identity mapping is correct but your `Order.net_amount` results still look wrong, focus on the last role:

- **Value type constraints**: our `Amount` concept includes `requires: [ "Amount > 0.0" ]`. The ontology spec describes `requires` as expressions that constrain a concept’s population. Whether a given consumer enforces `requires` is implementation specific. If enforced, zeros and negatives would be rejected or filtered.
- **Multiplicity expectations**: `ManyToOne` on `Order.net_amount` indicates each Order has at most one Amount in that role. If your dataset produces two different net amounts per order id, you are creating conflicting links.
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 219" width="820" height="219" role="img" aria-labelledby="o06-diagram-3-title o06-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-3-title">Debug flow for identity mapping vs role mapping</title> <desc id="o06-diagram-3-desc">Confirm identity inputs: Validate that identifying fields like ORDERS.order_id are present and stable for every relevant row. → Confirm identifier rules: Check ontology identify_by and multiplicity such as OneToOne for Order.nr to avoid collisions. → Confirm role values: Validate the last role expressions such as ORDERS.net_amount and any value type constraints like Amount &gt; 0.0. → Confirm tuple shape: Ensure the link mapping level matches relationship arity so tuples are built with the right number of roles.</desc><rect x="18" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Confirm identity</text> <text x="28" y="78" font-size="15" font-weight="700" fill="#082641">inputs</text> <text x="28" y="106" font-size="13" fill="#23465b">Validate that</text> <text x="28" y="122" font-size="13" fill="#23465b">identifying fields</text> <text x="28" y="138" font-size="13" fill="#23465b">like ORDERS.order_id</text> <text x="28" y="154" font-size="13" fill="#23465b">are present and stable</text> <text x="28" y="170" font-size="13" fill="#23465b">for every relevant</text> <text x="28" y="186" font-size="13" fill="#23465b">row.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">Confirm identifier</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">rules</text> <text x="224" y="106" font-size="13" fill="#23465b">Check ontology</text> <text x="224" y="122" font-size="13" fill="#23465b">identify_by and</text> <text x="224" y="138" font-size="13" fill="#23465b">multiplicity such as</text> <text x="224" y="154" font-size="13" fill="#23465b">OneToOne for Order.nr</text> <text x="224" y="170" font-size="13" fill="#23465b">to avoid collisions.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Confirm role values</text> <text x="420" y="106" font-size="13" fill="#23465b">Validate the last role</text> <text x="420" y="122" font-size="13" fill="#23465b">expressions such as</text> <text x="420" y="138" font-size="13" fill="#23465b">ORDERS.net_amount and</text> <text x="420" y="154" font-size="13" fill="#23465b">any value type</text> <text x="420" y="170" font-size="13" fill="#23465b">constraints like</text> <text x="420" y="186" font-size="13" fill="#23465b">Amount &gt; 0.0.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="171" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Confirm tuple shape</text> <text x="616" y="106" font-size="13" fill="#23465b">Ensure the link</text> <text x="616" y="122" font-size="13" fill="#23465b">mapping level matches</text> <text x="616" y="138" font-size="13" fill="#23465b">relationship arity so</text> <text x="616" y="154" font-size="13" fill="#23465b">tuples are built with</text> <text x="616" y="170" font-size="13" fill="#23465b">the right number of</text> <text x="616" y="186" font-size="13" fill="#23465b">roles.</text></svg>

Debug flow for identity mapping vs role mapping

## Reference resolution and schema validation: what is guaranteed by the spec

The mapping document has two different kinds of correctness checks: checks the schema validator can do, and checks that require evaluating expressions and populations.

### Schema validation is about document shape and required fields

The ontology spec says mapping documents are validated against `ontology/mapping.json`. From the mapping section in the supplied spec text, we can ground a few strict requirements:

- `version` and `name` exist and are non empty.
- `ontology_ref.name` must be non empty and equal to the referenced ontology document’s own `name`. The spec calls this “the reference’s identity”.
- `semantic_model_ref.name` must be non empty and equal to the semantic model document’s own `name`.
- `concept_mappings` is required.
- Within each concept mapping, at least one of `object_mappings` or `link_mappings` must be present.

The spec changes log also calls out stricter validation around non empty identifiers, IRIs, references, and mapping SQL expressions. That means a development era consumer that pins this revision can reject empty strings earlier during schema validation. See the entry “Non-empty ontology identifiers” in docs/spec\_changes.md.

### Reference resolution is implementation specific

The mapping spec describes `iri` under `ontology_ref` and `semantic_model_ref` as an optional location for resolution, with a relative reference resolved against the mapping document location or base IRI, and with the `iri` being omittable where a catalog resolves documents by name.

That last phrase matters. The spec allows multiple resolution strategies, so the behavior you see depends on the catalog or resolver that is reading your files. If you are putting these documents into a catalog, verify how it resolves by `name`, how it handles relative IRIs, and whether it pins versions. The spec itself does not promise a single behavior.

### Cross-document uniqueness of mappings

The spec changes log includes an interoperability rule that matters if you have a catalog of many mappings: “At most one mapping document per semantic model and ontology.” This is described as a rule that spans documents, so per-document validation does not check it, and the log notes that a catalog that resolves documents by `name` should reject a second mapping document for the same pair.

This has a direct operational implication. If you find two mapping files in a repository that both reference the same `ontology_ref.name` and `semantic_model_ref.name`, merge them. Otherwise a consumer could face conflicting answers for the same concept mapping.

## Traceability: a mapping table you can hand to a data steward

Mappings are easier to govern when you can show lineage from semantic model fields to ontology relationships. Below is a traceability table for the example mapping. Each row points to a specific fragment of the mapping document and names the ontology target and the semantic model field used.

| Ontology target | Mapping type | Semantic model field expression | Where in mapping |
| --- | --- | --- | --- |
| Order (object identity via Order.nr) | Object mapping (simple identifier) | `ORDERS.order_id` | `concept_mappings[Order].object_mappings[0].expression` |
| Order.nr (identifying relationship) | Referent mapping inside link mapping root | `ORDERS.order_id` | `concept_mappings[Order].link_mappings[0].object_mapping.referent_mappings[0]` |
| Order.net\_amount (relationship) | Link mapping (role mapping for Amount) | `ORDERS.net_amount` | `concept_mappings[Order].link_mappings[0].children[0]` |
| OrderLineItem (object identity via nr, order) | Object mapping (compound identifier) | `ORDER_LINES.line_nr` and `ORDER_LINES.order_id` | `concept_mappings[OrderLineItem].object_mappings[0].referent_mappings` |
| OrderLineItem.nr (identifying relationship) | Referent mapping | `ORDER_LINES.line_nr` | `referent_mappings[0]` |
| OrderLineItem.order (identifying relationship) | Nested referent mapping to entity Order | `ORDER_LINES.order_id` | `referent_mappings[1].referent_mappings[0]` |

Traceability tables like this are also where governance systems can attach approval state. Dremio’s perspective on governing Ossie semantic models and access scope is covered in the Polaris governance post linked earlier, which is useful background for how teams think about privilege boundaries even when mappings remain separate artifacts.

## Expected results using the provided fixture

This section gives an unambiguous test protocol. It does not assume a particular engine, catalog, or validator. Instead it states what the mapping asserts should happen when a consumer evaluates it, using the fixture rows provided for this post.

### Fixture data

Represent the fixture as two logical datasets exposed by the semantic model:

```sql
-- ORDERS
-- order_id | net_amount
-- 1        | 100
-- 2        | 60

-- ORDER_LINES
-- order_id | line_nr
-- 1        | 1
-- 1        | 2
-- 2        | 1
```

### What objects should exist

If a consumer evaluates `concept_mappings[Order].object_mappings` against `ORDERS`, the object identity rule says `Order` objects are identified by `Order.nr` and values of `OrderId`. The mapping expression is `ORDERS.order_id`. From the fixture, that yields two orders:

- `Order` with `OrderId` 1
- `Order` with `OrderId` 2

If a consumer evaluates `concept_mappings[OrderLineItem].object_mappings` against `ORDER_LINES`, the compound identity says `OrderLineItem` objects are identified by the pair (`nr`, `order`), where:

- `nr` uses `ORDER_LINES.line_nr`
- `order` refers to an `Order` object located by `Order.nr` using `ORDER_LINES.order_id`

From the fixture, that yields three line item identities:

- (order\_id=1, line\_nr=1)
- (order\_id=1, line\_nr=2)
- (order\_id=2, line\_nr=1)

### What relationship links should exist

From the `Order` link mapping tree, the child node names `relationship: net_amount` and maps `concept: Amount` using `ORDERS.net_amount`.

So, for each order identity, one `Order.net_amount` link should exist:

- Order 1 has net amount 100
- Order 2 has net amount 60

Because the ontology declares `Amount > 0.0`, both values satisfy the constraint. Again, whether a given consumer enforces `requires` constraints at load time, query time, or not at all is implementation specific.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 235" width="820" height="235" role="img" aria-labelledby="o06-diagram-4-title o06-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o06-diagram-4-title">Expected objects and links from the fixture</title> <desc id="o06-diagram-4-desc">Order objects: Two Order identities: OrderId 1 and OrderId 2 derived from ORDERS.order_id. → OrderLineItem objects: Three compound identities: (1,1), (1,2), (2,1) derived from ORDER_LINES.order_id and ORDER_LINES.line_nr. → Order.net_amount links: Two links: (Order 1, Amount 100) and (Order 2, Amount 60) derived from ORDERS.net_amount. → Constraint check: Amount requires Amount &gt; 0.0, which the fixture satisfies, with enforcement dependent on the consumer implementation.</desc><rect x="18" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect> <text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Order objects</text> <text x="28" y="106" font-size="13" fill="#23465b">Two Order identities:</text><text x="28" y="122" font-size="13" fill="#23465b">OrderId 1 and OrderId</text> <text x="28" y="138" font-size="13" fill="#23465b">2 derived from</text> <text x="28" y="154" font-size="13" fill="#23465b">ORDERS.order_id.</text><path d="M195 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="214" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="224" y="62" font-size="15" font-weight="700" fill="#082641">OrderLineItem</text> <text x="224" y="78" font-size="15" font-weight="700" fill="#082641">objects</text> <text x="224" y="106" font-size="13" fill="#23465b">Three compound</text> <text x="224" y="122" font-size="13" fill="#23465b">identities: (1,1),</text><text x="224" y="138" font-size="13" fill="#23465b">(1,2), (2,1) derived</text> <text x="224" y="154" font-size="13" fill="#23465b">from</text> <text x="224" y="170" font-size="13" fill="#23465b">ORDER_LINES.order_id</text> <text x="224" y="186" font-size="13" fill="#23465b">and</text> <text x="224" y="202" font-size="13" fill="#23465b">ORDER_LINES.line_nr.</text><path d="M391 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="410" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="420" y="62" font-size="15" font-weight="700" fill="#082641">Order.net_amount</text> <text x="420" y="78" font-size="15" font-weight="700" fill="#082641">links</text> <text x="420" y="106" font-size="13" fill="#23465b">Two links: (Order 1,</text><text x="420" y="122" font-size="13" fill="#23465b">Amount 100) and (Order</text> <text x="420" y="138" font-size="13" fill="#23465b">2, Amount 60) derived</text> <text x="420" y="154" font-size="13" fill="#23465b">from</text> <text x="420" y="170" font-size="13" fill="#23465b">ORDERS.net_amount.</text><path d="M587 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path> <rect x="606" y="38" width="174" height="187" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="616" y="62" font-size="15" font-weight="700" fill="#082641">Constraint check</text> <text x="616" y="106" font-size="13" fill="#23465b">Amount requires Amount</text> <text x="616" y="122" font-size="13" fill="#23465b">&gt; 0.0, which the</text> <text x="616" y="138" font-size="13" fill="#23465b">fixture satisfies,</text><text x="616" y="154" font-size="13" fill="#23465b">with enforcement</text> <text x="616" y="170" font-size="13" fill="#23465b">dependent on the</text> <text x="616" y="186" font-size="13" fill="#23465b">consumer</text> <text x="616" y="202" font-size="13" fill="#23465b">implementation.</text></svg>

Expected objects and links from the fixture

## Two common mapping problems and how to reason about them

### Problem 1: Your link mapping tree compiles, but relationships look empty

In Ossie terms, this often means the root object mapping did not resolve the entity objects the tree depends on. In our example, if the referent mapping for `Order.nr` does not match the object mapping for `Order`, you can end up with two different “order identity” interpretations.

Notice we used `ORDERS.order_id` twice, once in `Order.object_mappings`, and once inside the link mapping root referent mapping. That duplication is intentional in this minimal example to keep the identity rule consistent. When you build larger trees, keep a checklist:

- The referent mapping relationship name matches the identifying relationship name as it is referenced. In the ontology mapping examples, relationships can be referenced as `Item.nr` or just `nr` Order.nr explicitly to make it unambiguous.
- The expression uses the correct dataset for the relationship. For the order lines identity mapping, the nested `Order.nr` mapping uses `ORDER_LINES.order_id`, not `ORDERS.order_id`, because that identity is being computed from the `ORDER_LINES` dataset rows.

### Problem 2: Compound identity collapses and you lose distinct line items

Compound identity mappings make it easy to accidentally leave out one component. In our ontology, `OrderLineItem.identify_by` includes both `nr` and `order`. If your mapping only supplies `line_nr` but does not supply the associated order, then line number 1 would collide across different orders.

The ontology spec’s example is explicit about nesting referent mappings when one component of the compound key is itself an entity. We followed that nesting. If you see collisions, validate that your mapping includes:

- One referent mapping per identifying relationship listed in `identify_by`.
- A nested referent mapping whenever the identifying relationship points to an entity type, since an entity cannot be referenced directly and must be referenced using its identifying relationships.

## Where Dremio fits, and what is implementation specific

Apache Ossie is an open source specification effort under the Apache umbrella. Dremio participates in the ecosystem and writes about Ossie because interoperable semantic metadata matters.

At the same time, the spec is careful about leaving certain behaviors up to implementations. From the supplied spec text, resolution of referenced documents can be done by IRI or by catalog name resolution. Enforcement of ontology business rules such as `requires`, multiplicity, and derived rules is described in the ontology language, but the mapping text does not claim every consumer must enforce every rule at the same time or in the same way.

So when you evaluate a Dremio feature or any other vendor integration around Ossie mappings, ask three concrete questions:

- How are mapping documents resolved, by URI, by catalog name, or both.
- Which ontology rules are validated at ingest time versus query time, and which are advisory.
- How mapping expressions are parsed, since the mapping spec says expressions are SQL expressions but does not embed a full SQL dialect definition inside the ontology mapping section.

If you want more Dremio context around Ossie as open semantic interchange, use the incubating overview post and the Polaris governance post linked at the start.

## Artifacts you can reuse

### 1) Ontology file: commerce.ontology.yaml

This is the ontology artifact from earlier, provided again as a standalone copy/paste unit.

```yaml
name: CommerceOntology
version: 0.3.0.dev0
description: Business ontology for customers and orders.
concepts:
  - name: OrderId
    type: ValueType
    extends: [Integer]
    description: Business identifier for an order.

  - name: LineNr
    type: ValueType
    extends: [Integer]
    description: Line number within an order.

  - name: Amount
    type: ValueType
    extends: [Decimal]
    description: Monetary amount.
    requires:
      - "Amount > 0.0"

  - name: Customer
    type: EntityType
    description: A customer in the commerce domain.

  - name: Order
    type: EntityType
    description: A customer order.
    identify_by: [nr]
    relationships:
      - name: nr
        roles:
          - concept: OrderId
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderId}"

      - name: net_amount
        roles:
          - concept: Amount
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} has net amount {Amount}"

  - name: OrderLineItem
    type: EntityType
    description: A line item within an order.
    identify_by: [nr, order]
    requires:
      - "OrderLineItem.nr"
      - "OrderLineItem.order"
    relationships:
      - name: nr
        roles:
          - concept: LineNr
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} has line number {LineNr}"

      - name: order
        roles:
          - concept: Order
        multiplicity: ManyToOne
        verbalizes:
          - "{OrderLineItem} belongs to {Order}"
```

### 2) Mapping file: commerce.mapping.yaml

This is the mapping artifact from earlier, also as a standalone copy/paste unit. It assumes your semantic model has datasets `ORDERS` and `ORDER_LINES` exposing the specified fields.

```yaml
version: 0.3.0.dev0
name: CommerceModelToOntologyMapping
description: Maps ORDERS and ORDER_LINES datasets into the CommerceOntology.

ontology_ref:
  name: CommerceOntology
  iri: ./commerce.ontology.yaml

semantic_model_ref:
  name: CommerceSemanticModel
  iri: ./commerce.semantic_model.yaml

concept_mappings:
  - concept: Order
    object_mappings:
      - expression: ORDERS.order_id

    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.nr
              expression: ORDERS.order_id
        children:
          - object_mapping:
              concept: Amount
              expression: ORDERS.net_amount
            relationship: net_amount

  - concept: OrderLineItem
    object_mappings:
      - referent_mappings:
          - relationship: nr
            expression: ORDER_LINES.line_nr
          - relationship: order
            referent_mappings:
              - relationship: Order.nr
                expression: ORDER_LINES.order_id
```

### 3) Test protocol and expected outputs

Use this checklist to confirm a consumer is interpreting the mapping in the expected way. This is tool-agnostic and does not assume a particular CLI or runtime.

1. **Schema validation**: Validate `commerce.ontology.yaml` against the ontology schema and `commerce.mapping.yaml` against `ontology/mapping.json` for the pinned revision. Confirm non empty strings for all identifiers and expressions, reflecting the stricter validation noted in the spec changes log.
2. **Reference resolution**: Confirm that the mapping document can resolve `ontology_ref` and `semantic_model_ref` either through the `iri` values or through catalog resolution by `name`, depending on your implementation.
3. **Object identity**:
	- Confirm that evaluating `Order` identity produces exactly two distinct `Order` objects with identifiers 1 and 2.
		- Confirm that evaluating `OrderLineItem` identity produces exactly three objects: (1,1), (1,2), (2,1).
4. **Relationship links**: Confirm that evaluating `Order.net_amount` produces exactly two links: (Order 1, Amount 100) and (Order 2, Amount 60).
5. **Constraint behavior**: If your consumer enforces concept `requires` constraints, confirm that amounts less than or equal to 0.0 would be rejected or filtered if introduced into the fixture. If your consumer treats `requires` as advisory, record that as an implementation detail.

## Map a customer identifier from two datasets

The order-lines example explains why compound identifiers matter. Customer data adds a different test. A customer row and an order row can identify the same customer from two different source fields. With a shared identifier, both references resolve to the same business object. A repeat purchase then adds another order for that customer.

Use a fixture with customer keys 41 and 42. Order 1 and order 2 belong to customer 41. Order 3 belongs to customer 42. The expected ontology population has two customers, three orders, and three order-to-customer links. Trace order 2 back to customer 41 by its identifier. Counting physical references to customer 41 as separate customer objects would create the wrong population.

Define business identity and the relationship in the ontology. The customer key comes from the same domain in both inputs. If each source system assigns its own customer numbers, resolve those numbers to a shared key before making this assertion.

```yaml
version: 0.3.0.dev0
name: CustomerOrderOntology
concepts:
  - name: CustomerKey
    type: ValueType
    extends: [Integer]
  - name: OrderKey
    type: ValueType
    extends: [Integer]
  - name: Customer
    type: EntityType
    identify_by: [key]
    relationships:
      - name: key
        roles:
          - concept: CustomerKey
        multiplicity: OneToOne
        verbalizes:
          - "{Customer} is identified by {CustomerKey}"
  - name: Order
    type: EntityType
    identify_by: [key]
    relationships:
      - name: key
        roles:
          - concept: OrderKey
        multiplicity: OneToOne
        verbalizes:
          - "{Order} is identified by {OrderKey}"
      - name: placed_by
        roles:
          - concept: Customer
        multiplicity: ManyToOne
        verbalizes:
          - "{Order} was placed by {Customer}"
```

The semantic model names the source-backed fields. Keep the identifiers visible even when the immediate analytical use case only asks for order counts. A mapping expression needs the key that connects the logical row to a customer object.

```yaml
version: 0.3.0.dev0
name: CustomerOrderModel
datasets:
  - name: CUSTOMERS
    source: demo.customers
    primary_key: [customer_id]
    fields:
      - name: customer_id
        datatype: Integer
        expression:
          sql: customer_id
  - name: ORDERS
    source: demo.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        datatype: Integer
        expression:
          sql: order_id
      - name: customer_id
        datatype: Integer
        expression:
          sql: customer_id
```

The mapping references both documents. The customer population uses the customer dataset. The relationship mapping refers to the existing Customer identifier using the order’s customer field. The relationship is grouped under the Order concept because an order supplies the first role.

```yaml
version: 0.3.0.dev0
name: CustomerOrderMapping
ontology_ref:
  name: CustomerOrderOntology
semantic_model_ref:
  name: CustomerOrderModel
concept_mappings:
  - concept: Customer
    object_mappings:
      - expression: CUSTOMERS.customer_id
  - concept: Order
    object_mappings:
      - expression: ORDERS.order_id
    link_mappings:
      - object_mapping:
          referent_mappings:
            - relationship: Order.key
              expression: ORDERS.order_id
        children:
          - relationship: placed_by
            object_mapping:
              referent_mappings:
                - relationship: Customer.key
                  expression: ORDERS.customer_id
```

Repeat the check with a missing customer key and with two source rows claiming the same customer key. Decide how your consumer should handle each case. An orphan check over the source rows can identify unresolved order references before a model reaches a downstream consumer. Record whether the consumer rejects the mapping, reports the unmatched reference, or has another documented behavior. The pinned JSON schema can verify the shape of all three documents. The expected population and link counts are separate acceptance checks for a consumer that interprets those documents.

## Sources

- [Apache Ossie Ontology Specification (pinned revision b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/ontology/ontology.md)
- [Apache Ossie significant specification changes (pinned revision b796238b4b296aa0817274dfef6f10d59952805b)](https://github.com/apache/ossie/blob/b796238b4b296aa0817274dfef6f10d59952805b/docs/spec_changes.md)
- [Dremio blog: Apache Ossie incubating](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/)
- [Dremio blog: governing Apache Ossie semantic models in Apache Polaris](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/)
- [Dremio developer knowledge base: Apache Ossie](https://developer.dremio.com/kb/apache-ossie/)

## Continue with the next example

- [Build Your First Apache Ossie Semantic Model in YAML](https://www.dremio.com/blog/build-your-first-apache-ossie-semantic-model-in-yaml/)
- [Adding AI Context to Apache Ossie Models: Synonyms, Instructions, and Example Questions](https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/)