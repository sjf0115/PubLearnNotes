---
title: "Semantic layer: The definitive guide for AI and BI"
url: "https://www.dremio.com/blog/semantic-layer-the-definitive-guide/"
requestedUrl: "https://www.dremio.com/blog/semantic-layer-the-definitive-guide/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/semantic-layer-data-sources-to-bi-tools-diagram.webp"
siteName: "Dremio"
publishedAt: "2026-05-01T13:01:58+00:00"
summary: "See how semantic layer architecture works, how standalone tools compare with platform-native options, and how to build one for BI and AI agents."
adapter: "generic"
capturedAt: "2026-12-31T13:43:51.700Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Semantic layer: The definitive guide for AI and BI

The term "semantic layer" has been part of the data industry's vocabulary for over 35 years. It first appeared in a 1991 patent filing by Business Objects, and it has since been reinvented, abandoned, and reinvented again across three distinct eras of data architecture.

Today, it sits at the center of one of the most consequential design debates in the industry: should the semantic layer be a standalone product you bolt onto your stack, or a native capability of the platform that already manages your data?

This guide covers the full arc: what a semantic layer is, where it came from, how it split into two competing architectural approaches, and what each approach means for the accuracy of AI-generated answers.

**Key highlights:**

- A semantic layer maps physical data (tables, columns, joins, and filters) to the business terms people use, such as revenue or churn rate, so every BI tool, notebook, and AI agent works from one definition.
- Semantic layers began as proprietary BI features in the 1990s, faded during the self-service BI era, and returned as standalone products (AtScale, Cube, dbt) or as features of the data platform itself.
- AI agents need three things from a semantic layer: business context, access rules, and fast execution. A standalone service often relies on other systems for execution and access checks, so teams need to verify that each system applies the same definitions and policies.
- Dremio, now part of SAP, builds the AI semantic layer into the Agentic Lakehouse, and Apache Ossie (incubating) defines a portable format for sharing semantic models between tools that support it.

## What is a semantic layer?

A semantic layer is an abstraction that maps the physical structure of your data (table names, column names, join logic, filter conditions) to the business terms that people actually use (revenue, churn rate, active customer, cost per acquisition). It sits between the raw data and every consumer of that data: BI dashboards, AI agents, Python notebooks, Excel spreadsheets, and custom applications.

The semantic layer has three core functions:

### 1\. Metric consistency

Revenue is the classic semantic layer example. When the finance team says "revenue," they mean recognized revenue net of refunds. When the sales team says "revenue," they mean bookings including pending deals. Without a semantic layer, both teams write their own SQL, get different numbers, and spend the next two weeks arguing about which dashboard is right. A semantic layer defines "revenue" once, in one place, and every downstream consumer uses that definition.

### 2\. Access governance

The semantic layer controls who sees what. A marketing analyst querying customer data should not see Social Security numbers. A regional manager should only see data for their region. These rules (row-level security, column masking, role-based access) are defined at the semantic layer and enforced consistently regardless of which tool is doing the querying.

### 3\. Query abstraction

Business users and AI agents should not need to know that "customer churn rate" requires joining three tables, filtering out test accounts, calculating a 90-day rolling window, and dividing by the active customer count from the prior period. The semantic layer encapsulates that logic in a reusable definition. Consumers ask for "churn rate" and get the right answer.

## How the semantic layer evolved

The semantic layer started in proprietary BI tools in the 1990s, ran alongside [OLAP cubes](https://www.dremio.com/wiki/olap-cube/), and nearly disappeared when self-service BI tools took over in the 2010s. Each stage explains a choice data architects still face today: who owns the business definitions, and which tools can read them.

### The origin story: Business Objects, 1991

The semantic layer was invented to solve a simple problem: business users could not write SQL.

In 1991, Business Objects filed a patent for a "relational database access system using semantically dynamic objects." The product feature was called "Universes." It worked like this: a data architect would build a metadata model that mapped physical database tables and join paths into business-friendly objects ("Customer," "Product," "Sales Amount"). Report builders could then drag and drop these objects to create queries without touching SQL.

This was a significant advance. Before Universes, generating a report from a relational database required either a developer who understood the schema or a business user willing to learn SQL. Business Objects eliminated that requirement entirely.

### Proprietary semantic layers in every BI tool

IBM's Cognos followed with "Framework Manager," which served the same purpose: map the physical database into a logical, business-friendly model. SAP built InfoProviders and BEx queries on top of SAP BW. Microsoft introduced SQL Server Analysis Services.

Every major enterprise BI vendor in the 1990s built some version of a BI semantic layer. But they all shared the same fundamental limitation: **the semantic layer was proprietary and locked to a single vendor's BI tool.** If you built your metrics in Business Objects Universes, those definitions did not carry over to Cognos. If you modeled your data in SSAS, Tableau could not read it. The semantic layer existed, but it was a walled garden.

### OLAP cubes: The implicit semantic layer

Running parallel to the relational semantic layer was the OLAP (Online Analytical Processing) cube. Products like SQL Server Analysis Services, Cognos TM1, and Oracle Essbase pre-computed data into multidimensional structures: dimensions (Customer, Product, Time), measures (Revenue, Quantity, Profit), and hierarchies (Year > Quarter > Month > Day).

The cube itself functioned as a semantic layer. Business users did not query tables; they navigated dimensions. They did not write SQL; they used MDX (Multidimensional Expressions) or simply clicked through pivot-table interfaces. The business logic was baked into the cube's structure.

OLAP cubes worked well for their era. Pre-computing aggregations meant that analytical queries returned in seconds, even on the hardware of the early 2000s. But they had three fatal weaknesses:

1. **Rigidity.** Adding a new dimension or changing a hierarchy required rebuilding the cube, which could take hours for large datasets. Business requirements change faster than cubes can be rebuilt.
2. **Cost.** Cubes stored pre-aggregated copies of data. For large organizations, this meant maintaining terabytes of redundant, pre-computed data on expensive storage.
3. **Specialization.** Operating an OLAP cube required specialized skills (MDX, cube design, aggregation strategies) that most data teams did not have.

As cloud data warehouses like Snowflake, BigQuery, and Redshift made raw compute cheap and fast, the need for pre-aggregation declined. You could run the analytical query directly against the detail data and get results in seconds. The cube's primary value proposition, speed through pre-computation, was no longer unique.

### The self-service era and the loss of the semantic layer

The 2010s brought a dramatic shift. Self-service BI tools like Tableau and Power BI connected directly to databases, bypassing the data semantic layer entirely. This was marketed as democratization: give every analyst direct access to the data, and they will find their own insights.

For small teams, this worked. For organizations with more than a handful of analysts, it created a problem that the industry calls "metric drift." Without a centralized semantic layer, each analyst wrote their own SQL. Each SQL query embedded its own business logic. Revenue was calculated five different ways by five different people, and no one could agree on which number was correct.

The first response to metric drift came from Looker, which introduced LookML in 2012. LookML was a code-based semantic layer: you defined your metrics, dimensions, and relationships in version-controlled YAML-like files. This was a meaningful evolution because it separated the semantic logic from the BI tool's proprietary format. But LookML was still tied to Looker's ecosystem. If you used Tableau or Power BI as your primary BI tool, LookML did not help.

**The takeaway:**

- Skipping the semantic layer does not eliminate the need for one. It just distributes the problem across every team and every dashboard, where it becomes harder to find and harder to fix.

## The modern resurgence: Two divergent paths

By 2020, the semantic layer was back. But it returned in two fundamentally different architectural forms, and the choice between them has significant consequences for how your data platform operates.

- **Path 1: The semantic layer as a standalone product.** Companies like AtScale, Cube, and dbt (via MetricFlow) built the semantic layer as a separate service that sits between your data warehouse and your BI tools. You deploy it as its own infrastructure, manage it as its own system, and integrate it with your existing stack.
- **Path 2: The semantic layer as a platform feature.** Dremio integrated the semantic layer directly into its query engine and data catalog. There is no separate service to deploy. The semantic layer is a native capability of the same platform that stores, governs, and queries your data.

Both approaches solve the metric consistency problem. They differ in how they solve it, what they require operationally, and how well they extend to [AI-driven analytics](https://www.dremio.com/agenticai/).

### Path 1: The semantic layer as a standalone product

AtScale, Cube, and dbt illustrate three approaches to [semantic layer products](https://www.dremio.com/blog/semantic-layer-tools/). In [dbt Labs’ 2025 State of Analytics Engineering survey](https://www.getdbt.com/resources/state-of-analytics-engineering-2025), 27% of respondents said they planned to increase investment in semantic layer tooling over the following year.

#### AtScale

AtScale positions itself as a "universal semantic layer" for large enterprises. It creates a virtualization layer across multiple data warehouses (Snowflake, BigQuery, Databricks), presenting a unified semantic model to BI tools. Its strongest feature is native MDX and DAX compatibility, which makes it a strong fit for organizations that rely heavily on Excel or SQL Server Analysis Services (SSAS).

AtScale excels when you have data spread across multiple warehouses and need a single semantic model that works across all of them. The tradeoff is infrastructure complexity and licensing cost. AtScale requires dedicated infrastructure, and its enterprise pricing model reflects its positioning.

#### Cube

[Cube](https://cube.dev/) is an open-source, API-first semantic layer designed for developers building data applications. It exposes REST, GraphQL, and SQL APIs. Cube also documents [MDX access](https://docs.cube.dev/reference/core-data-apis/mdx-api) for Excel in preview on eligible Cube Cloud plans and a [DAX API](https://docs.cube.dev/reference/core-data-apis/dax-api) for Power BI. Cube's pre-aggregation engine can deliver sub-second responses for complex queries by pre-computing results and caching them.

Cube excels when your primary consumer is a custom application, not a BI tool. The tradeoff is operational overhead: Cube runs as a separate server, requires its own infrastructure, and demands expertise in designing pre-aggregation strategies to achieve optimal performance.

#### dbt Semantic Layer (MetricFlow)

The dbt Semantic Layer, powered by MetricFlow (acquired from Transform in 2023), lets teams define metrics as code in YAML files within their existing dbt projects. Metrics are version-controlled, reviewed via pull requests, and deployed alongside your dbt transformations.

The dbt Semantic Layer excels when your team is already a dbt shop and wants metrics managed in the same Git-based workflow as transformations. The tradeoff is that it uses the dbt platform (formerly dbt Cloud) for its managed serving layer and your data platform for query execution. On Enterprise plans, dbt offers [result caching and declarative caching](https://docs.getdbt.com/docs/use-dbt-semantic-layer/sl-cache) in your data platform. Test concurrency with your expected workload if you plan to serve embedded analytics.

### The structural tradeoff of standalone products

All three standalone products share the same architectural limitation: they exist as a separate layer of infrastructure that must integrate with your data catalog, your governance system, and your query engine.

This means:

- **Another service to operate.** Your team configures, monitors, and upgrades the service.
- **Policy integration.** Map identities and verify that the semantic layer and underlying data platform enforce the expected access rules.
- **Query execution.** Standalone semantic layers typically rely on an external warehouse or engine for most queries. Cube can serve eligible queries from pre-aggregated results.
- **Model changes.** Coordinate schema and policy updates with the semantic models that depend on them.

For teams with a single data warehouse, a strong DevOps practice, and a primary use case that matches one of these products, standalone semantic layers work well. For teams managing federated data across multiple sources, or teams building AI-driven analytics, the gap between "definition" and "execution" creates friction that compounds over time.

### Path 2: The semantic layer as a platform feature

The alternative is to build the semantic layer into the same platform that manages your data catalog, governs access, and executes queries. This is the approach Dremio, now part of SAP, takes with the [Agentic Lakehouse](https://www.dremio.com/blog/the-ai-foundation-of-the-agentic-lakehouse/).

In Dremio, the semantic layer is not a separate product you bolt on. It is a native set of capabilities (views, wikis, labels, lineage, knowledge graph) that are integrated with the [Open Catalog](https://www.dremio.com/platform/open-catalog/) (built on Apache Polaris), the MPP query engine (built on Apache Arrow), and the governance system (Fine-Grained Access Control, row-level security, column masking).

In this design, the query platform applies the configured access rules when users and agents query the same views and datasets.

## How Dremio's semantic layer works

Dremio's [AI Semantic Layer](https://www.dremio.com/ai-semantic-layer/) is built from five components that work together: views, wikis, labels, lineage, and the knowledge graph, with semantic search built on top.

### Views (Virtual datasets)

Views are the foundation. A view is a SQL-defined virtual dataset that encapsulates business logic: joins, filters, calculations, and transformations. You write the SQL once, and every consumer (BI tool, AI agent, Python notebook) queries the view instead of the raw tables.

Dremio recommends a three-layer architecture for views:

- **Preparation layer.** One view per source table. Handles type casting, column renaming, null handling. A direct 1:1 mapping of raw data into clean, standardized form.
- **Business layer.** Shared business logic. This is where you define "active customer" (customers with at least one order in the last 90 days, excluding test accounts), "revenue" (order\_amount minus refunds, in USD), and every other metric that needs a single definition.
- **Application layer.** Tailored datasets for specific consumers. A marketing dashboard view joins customer demographics with campaign performance. An AI agent view exposes the most commonly asked metrics with rich column-level documentation.

Because views are virtual, they do not copy or move data. They execute against the underlying data at query time, using Dremio's [federated query engine](https://www.dremio.com/blog/why-agentic-analytics-requires-federation-virtualization-and-the-lakehouse-how-dremio-delivers/) to pull from S3, PostgreSQL, Snowflake, MongoDB, or any connected source. Change the underlying data, and the view reflects it immediately.

### Wikis

Wikis are Markdown-formatted documentation attached directly to spaces, sources, folders, tables, views, and columns. They serve two audiences: human analysts browsing the catalog, and AI agents generating SQL.

A wiki for a view called analytics.customer\_health might contain:

Dremio can also auto-generate wiki content. The platform samples table data, analyzes column distributions, and produces context-rich descriptions using [generative AI](https://www.dremio.com/generative-ai/). This is particularly valuable for large data estates where manually documenting hundreds of tables is impractical.

### Labels

Labels classify data assets and help people find them through [semantic search](https://www.dremio.com/blog/unlocking-the-power-of-ai-enabled-semantic-search-in-dremio/). Use labels such as Finance or PII to identify data, then configure and test access rules separately.

Like wikis, labels can be AI-suggested. Dremio analyzes column names, data patterns, and content to recommend labels like contains-email or likely-PII.

### Lineage

Dremio automatically tracks the flow of data from source to view to consumer. You can see which raw tables feed into which business views, and which dashboards or AI queries consume those views.

Lineage is critical for impact analysis. Before changing the schema of a source table, you can trace all downstream dependencies and understand exactly what will break. Without automated lineage, this analysis requires manually reading SQL definitions and hoping you did not miss one.

### Knowledge graph

The knowledge graph is the newest addition to Dremio's data semantic layer. It operates at a higher level than individual wikis and labels, building a connected graph of entity relationships, metric definitions, and usage patterns.

The [knowledge graph](https://www.dremio.com/wiki/knowledge-graph/) works in three ways:

1. **Pattern detection.** It analyzes query patterns across your organization to detect implicit definitions. If 80% of queries that reference "active customers" use the same WHERE clause (last\_order\_date > CURRENT\_DATE - INTERVAL '90' DAY AND account\_type!= 'test'), the knowledge graph surfaces that pattern as a candidate definition.
2. **User-defined context.** You can provide business context as structured markdown files. These files define entities, relationships, and business rules that the knowledge graph ingests and makes available to AI agents.
3. **Relationship mapping.** The knowledge graph connects related entities (customers are related to orders, orders contain products, products belong to categories) and exposes those relationships to AI agents, enabling more accurate multi-table SQL generation.

### Semantic search

Semantic search lets users and AI agents discover data assets using natural language. Instead of browsing a schema tree looking for a table called dwh\_fact\_cust\_ord\_line\_item, you search for "customer orders by product category" and find the relevant view, complete with its wiki documentation and labels.

Semantic search indexes wikis, labels, column names, table descriptions, and view definitions. It is the entry point for both human exploration and AI agent data discovery.

## How semantic layer architecture affects AI agents

In the same dbt Labs survey, 30% of respondents reported using AI to ask questions about data in natural language. About one-third of that group used a semantic layer. Shared definitions give an agent a documented metric to query when terms such as “churn” have several plausible meanings.

### What an AI agent needs to answer a business question

An AI agent that receives the question "What was our customer churn rate by region last quarter?" needs three things to produce an accurate answer:

1. **Context.** What does "churn rate" mean in this organization? What table contains the data? Which columns are relevant? What filters should be applied? The semantic layer's wikis, labels, views, and knowledge graph provide this context.
2. **Access.** Can this user see the churn data? Are there row-level filters based on their role? Are any columns masked? The governance system enforces these rules.
3. **Execution speed.** The user expects an answer in seconds, not minutes. The query engine needs to be fast enough for interactive use.

### Where standalone and integrated architectures differ

In a standalone semantic layer architecture, the service provides business context and typically delegates execution to a warehouse or query engine. Access controls may live in the service, catalog or warehouse. Test that the agent gets the same results and restrictions as other clients.

In Dremio's architecture, all three are co-located. The [AI Agent](https://www.dremio.com/ai-agent/) reads the wikis, labels, and view definitions from the semantic layer, generates SQL that respects governance rules, and executes the query on the built-in MPP engine. The entire loop happens within a single governed platform.

### How external AI tools connect through MCP

Dremio's [MCP Server](https://docs.dremio.com/current/developer/mcp-server/) extends this to external AI tools. ChatGPT, Claude Desktop, or any custom agent that supports the Model Context Protocol can connect to Dremio and query through the same governed semantic layer. The external AI agent receives the same business context, respects the same governance rules, and gets the same fast query execution as the built-in AI Agent.

The semantic layer teaches the AI your business language so it generates the right SQL, not generic SQL.

## Platform vs product: A side-by-side comparison

| Dimension | Standalone products (AtScale, Cube, dbt) | Platform-integrated (Dremio) |
| --- | --- | --- |
| **Infrastructure** | Separate server or service to deploy | Built into the platform |
| **Governance** | Must integrate with external catalog and warehouse | Native FGAC, row-level security, column masking |
| **Query execution** | Depends on external warehouse or engine | Built-in MPP engine (Apache Arrow) |
| **Metric definitions** | YAML files, code, or GUI-based models | SQL views in the catalog |
| **AI readiness** | Requires separate MCP adapter or API integration | Native AI Agent + MCP Server |
| **Data access** | Single warehouse or requires federation setup | Federated queries across 30+ sources |
| **Performance optimization** | Pre-aggregation (Cube) or warehouse-dependent (dbt) | [Reflections](https://www.dremio.com/blog/5-ways-dremio-reflections-outsmart-traditional-materialized-views/) (autonomous, transparent acceleration) |
| **Sync lag** | Possible lag between definition changes and enforcement | Real time; definitions and execution are the same system |
| **Best for** | Teams with a single warehouse and specific tooling needs | Teams with diverse data sources, AI-driven analytics, or multi-engine requirements |

### When a standalone product fits

- You use one warehouse and mainly need consistent BI metrics.
- Your team already uses dbt and wants to manage metrics alongside transformations.
- You are building embedded analytics and want Cube’s pre-aggregations.
- You rely on Excel and MDX and want AtScale’s native MDX and DAX support.

### When the platform approach fits

- Your data lives across multiple sources (S3, PostgreSQL, Snowflake, MongoDB) and you need federated access
- You want governance rules defined once and enforced everywhere, including for AI agents
- You are building or planning AI-driven analytics (AI Agent, MCP, natural language querying)
- You want to eliminate the operational overhead of managing a separate semantic layer product
- You need the semantic layer, the catalog, and the query engine to operate as a single governed system

## How to build a semantic layer: A practical framework

If you are starting from scratch or migrating from an ad-hoc metric landscape, here is a practical framework for building a semantic layer:

- **Step 1: Identify your top 10 metrics.** Not all metrics need to be in the semantic layer on day one. Start with the metrics that cause the most confusion: revenue, churn, active users, cost per acquisition, NPS. These are the metrics where two teams have two different SQL queries and two different numbers.
- **Step 2: Build the layered view architecture.** For each metric, create the three-layer view stack in Dremio. Preparation views clean the source data. Business views encode the agreed-upon logic. Application views tailor the output for specific consumers.
- **Step 3: Add wikis and labels.** Document each view and its columns. Define what the metric means, who owns it, how it is calculated, and what filters are applied. Tag columns with labels like PII, Finance, or Approved.
- **Step 4: Configure governance.** Apply Fine-Grained Access Control: row-level security for multi-tenant data, column masking for sensitive fields, and role-based access for views. These rules are enforced at query time for every consumer, including AI agents.
- **Step 5: Connect AI interfaces.** Enable the [Dremio AI Agent](https://www.dremio.com/blog/5-steps-to-supercharge-your-analytics-with-dremios-ai-agent-and-apache-iceberg/) for your team. Set up the MCP Server for external AI tools. The wikis and labels you added in Step 3 become the context that makes AI-generated SQL accurate.
- **Step 6: Expand.** Add the next 10 metrics. Build knowledge graph definitions for complex entity relationships. Let Autonomous Reflections learn from query patterns and accelerate the most common queries automatically.

## Build your semantic layer with Dremio

Dremio, now part of SAP, builds the AI semantic layer into the Agentic Lakehouse. Metric definitions, access rules, and query execution run in one platform, so your BI tools and AI agents read the same governed definitions.

The platform runs on open standards: Apache Iceberg for your tables, Apache Polaris for the catalog, and Apache Ossie (incubating) for semantic models that other engines and tools can read. [Zero-ETL federation](https://www.dremio.com/platform/intelligent-query-engine/federation/) queries data where it lives, and Dremio's MCP server connects agents such as Claude and ChatGPT to the same definitions.

To plan a semantic layer your AI agents can use, download these free Dremio guides:

- [Download a free copy of "Agentic AI for Dummies"](https://hello.dremio.com/wp-resources-agentic-ai-for-dummies-reg.html)
- [Download a free copy of "The Architecture Your AI Analytics Agent Actually Needs"](https://hello.dremio.com/wp-resources-agentic-analytics-guide-reg.html)

[Talk to the Dremio team](https://www.dremio.com/contact/) about building your semantic layer on your existing data sources, with zero data movement and native AI agent support.

## Frequently asked questions

### How does a semantic layer work?

A data semantic layer maps business terms to tables, joins, filters, and calculations. When a dashboard or AI agent asks for net revenue, it uses the same approved calculation and the query engine applies access policies for the caller. If sales needs a different measure, such as booked revenue, define it separately.

### What are the requirements for a semantic layer?

Start with reliable source data, stable keys and agreed metric definitions. For each metric, document its owner, grain, calculation, dimensions, and filters. Choose a query engine and an interface your BI tools or agents can use, then test representative results and permissions before rollout.

### When should you use a semantic layer?

Use one when several teams or tools calculate the same metrics, when dashboards disagree, or when AI agents need business context and governed access. Start with a few measures that already cause confusion and validate them against known results.

### Does a semantic layer replace a data warehouse?

A data warehouse semantic layer defines how to interpret and query the data. The warehouse or lakehouse still stores data and supplies compute for queries. Some platforms combine the two capabilities so teams can manage definitions and access in one place.

### What is Apache Ossie (incubating)?

[Apache Ossie (incubating)](https://ossie.apache.org/updates/ossie-enters-apache-incubator/) is the Apache Incubator project formerly known as Open Semantic Interchange. Its open YAML specification describes metrics, dimensions, relationships, and business concepts so tools that implement the specification can exchange semantic models. Each runtime still handles query execution and access policies.

### Is there an open source semantic layer?

Yes. [Cube Core](https://github.com/cube-js/cube) and [MetricFlow](https://github.com/dbt-labs/metricflow) are open source examples. An open semantic layer can also use a portable specification such as Apache Ossie (incubating). Check separately which serving APIs, caching, and governance features are available in the deployment you plan to use.