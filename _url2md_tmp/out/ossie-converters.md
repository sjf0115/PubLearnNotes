---
title: "Apache Ossie Converter Migration Guide"
url: "https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/"
requestedUrl: "https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/11/d06-apache-ossie-converters.webp"
siteName: "Dremio"
publishedAt: "2026-11-17T15:24:03+00:00"
summary: "Migrate semantic models with Apache Ossie converters while preserving metrics, relationships, SQL dialects, AI context, and vendor-specific extensions."
adapter: "generic"
capturedAt: "2026-12-31T13:44:03.212Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie Converter Migration Guide

Apache Ossie converters create a hub-and-spoke migration path between semantic platforms. The hard part is not producing valid YAML. The hard part is proving that metric meaning, join behavior, SQL dialects, AI context, and unsupported vendor metadata survive the trip. This article gives a hands-on migration and interoperability guide for importing and exporting semantic models through Apache Ossie converters, with concrete steps, tests, and operational advice.

TL;DR

- Use an inventory and portability classification before any converter run.
- Convert to Ossie core only when you can map vendor features to the core spec; preserve vendor extras in extensions.
- Run round-trip fidelity tests for metrics, joins, and SQL samples, not only YAML validation.
- Do a parallel run and controlled cutover with measurements for numerical equivalence and query behavior.
- Expect and plan for dialect fallback and unsupported metadata; do not assume lossless translation.

## How Apache Ossie converters fit into a migration strategy

Answer, up front: Ossie converters let you import and export semantic models between supported vendors by converting vendor format into the Ossie interchange format, and vice versa. The supplied project readme and repository document the converters and the core spec. The practical work is proving that the converted model behaves the same when used for metrics, joins, and SQL generation in your environment.

Apache Ossie is a project with a core specification; converters are an implementation set that map vendor artifacts into that spec. The primary repository contains the converters code and the README that lists supported formats. The Ossie core specification defines the flat, single-document shape that the converters produce; that shape is one Ossie document per semantic model. See the project readme and the core spec for the authoritative descriptions.

Key practical cautions you must accept before starting: converters do not guarantee lossless translation for every vendor feature; one Ossie document represents one semantic model in the current flat shape; dialect fallback must be tested rather than assumed; unsupported metadata should be preserved in extensions instead of silently discarded; and migration must measure numerical equivalence as well as schema validity. These cautions come from the converter project documentation and the core spec, which I cite in the Sources section.

## Inventory and portability classification

First step, inventory. You cannot migrate what you have not cataloged. Create a machine-readable inventory of:

- Models and their identifiers (logical names, owners, tags)
- Metrics, with definitions including aggregation type, filters, and expressions
- Dimensions and hierarchies
- Join definitions: left/right, cardinality assumptions, enforced keys
- SQL-derived tables or custom SQL sources and their dialects
- Vendor-specific metadata and extensions (annotations, access controls, UI hints)
- Example queries and reports that must continue to produce the same numbers

Portability classification is a mapping from each inventory item to one of three buckets: Core portable, Portable with extension, Not portable. Be explicit about why an item is placed in each bucket.

- Core portable: maps cleanly to Ossie core constructs as defined in the core spec. Example: a simple metric with sum of a numeric column and no vendor-only features.
- Portable with extension: cannot be represented in the core fields but can be expressed as preserved metadata in a vendor extension section, or as an extension field as allowed by the spec. Example: vendor UI hints or security labels that Ossie core does not define but that you want to preserve for reimport into the original platform.
- Not portable: cannot be expressed in Ossie without losing semantics, or is an implementation detail of a vendor engine that will have to be reimplemented. Example: proprietary in-memory aggregation hint that affects execution and not captured in model semantics.

Record the rationale. For each metric, state whether numerical equivalence is provable via expression translation, or whether differences must be expected because of dialect or function differences.

## Import, validate, and normalize workflow

High level workflow: import vendor model into Ossie using the appropriate converter, run structural validation against the Ossie core spec, normalize the document (move vendor extras into an extension field rather than removing them), then run functional tests against a local copy of your query set. The converter repository README lists supported vendor converters and usage. The core spec is the authoritative source for validation rules.

### Concrete implementation steps

These steps are explicitly illustrative. Exact CLI invocations depend on the converter toolchain you install from the repository. Replace example commands with the project CLI you have installed.

1. Prepare environment: check out the ossie-converters repository and any vendor-specific adapter repositories. Verify versions of the converters and the core spec you will target. The converter README lists supported formats and instructions for building. Confirm the converter commit or release you will run, and record it in your migration plan.
2. Export vendor model: use vendor export tools to produce the canonical vendor model artifact(s). Include all metadata exports available. For each export, preserve the exact artifact and timestamp for traceability.
3. Run converter import: run the converter to produce an Ossie YAML document. Example, illustrative:
	```
	<!-- language: text -->
	# illustrative only: replace with your converter CLI
	ossie-converter import --from vendorA --input vendorA-export.json --output model.ossie.yaml
	```
4. Validate against core spec: use the Ossie core spec validator or schema validation step documented in the core-spec repository. If the project provides a validator, run it. Otherwise, validate that required core keys exist per the spec document. Record all schema errors.
5. Normalize: move vendor-only fields into an explicit extensions block. Do not discard unsupported metadata. The core spec allows an extensions area; use it to preserve vendor metadata for future reimport or audit.
6. Annotate dialects and functions: for any SQL expressions or functions that depend on a dialect, annotate them with the vendor dialect and add a test case to your round-trip suite. The converter README and core spec describe where dialects should be recorded.
7. Store artifact in version control and an artifact repository that supports immutable storage. Tag with converter version and core-spec version.

Validation should not stop at YAML. Run SQL samples and metric calculations against a test database that mirrors production semantics as closely as possible. The converter README and core spec do not guarantee functional equivalence; you must test it.

## Round-trip comparison

Round-trip testing is where you prove, or find, differences. The round-trip process exports from source vendor to Ossie and back into a target vendor or back into the source. The converter repository documents import and export directions. The core spec documents what the Ossie document must contain after import. For each round-trip, build a comparison plan:

- Structural comparison: compare model boundaries, lists of metrics and dimensions, join definitions, and extensions presence.
- Semantic comparison: compare metric expressions and filter logic. If expressions use functions that are vendor-specific, note functional differences.
- Numerical validation: run a representative set of queries and compare returned numbers to source results with tolerances for floating point differences.
- Behavioral tests: run query plans that exercise join order, null semantics, and aggregate behavior.

Concrete comparison example, illustrative only: export metric "total\_revenue" from Vendor A, convert to Ossie, import to Vendor B, run SELECT total\_revenue FROM model LIMIT 1 in both systems and compare values across a curated dataset. If Vendor B computes totals using a different default null-handling rule, you will see divergences. That is expected; record it and map a fix: either adjust the Ossie expression to replicate original semantics, or accept a behavioral difference and document for reimplementation in the target.

### Round-trip fidelity test checklist

- YAML validates against core spec
- All vendor metadata preserved in extensions
- Metric expressions exist and have an annotated dialect
- Sample queries return numerically equivalent results within a defined tolerance
- Join semantics produce the same row counts for critical queries
- Any not-portable items are flagged with mitigation plans

Failure modes to watch for: dropped vendor-only annotations, untranslated SQL functions, changed join cardinality due to different default join types, and mismatched aggregation null handling. In many cases, converters can preserve information but cannot reimplement engine-specific behavior; that is why you must test.

## Parallel run and controlled cutover

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 220" width="100%" style="max-width:860px;height:auto;font-family:Inter,system-ui,sans-serif" role="img" aria-label="Four-stage process for Ossie hub-and-spoke conversion path: Inventory and portability classification, Import, validate, and normalize workflow, Round-trip comparison, Parallel run and controlled cutover."><defs><marker id="ar" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#4A5568"></path></marker><marker id="art" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#00B4A0"></path></marker></defs><text x="20" y="28" font-size="12.5" font-weight="700" fill="#4A5568" letter-spacing="0.4">OSSIE HUB-AND-SPOKE CONVERSION PATH</text> <rect x="20" y="74" width="165" height="78" rx="8" fill="#F7FAFC" stroke="#2B6CB0" stroke-width="1.5"></rect><text x="102.5" y="109.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">1</text> <text x="102.5" y="127.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Inventory and portability…</text> <path d="M185 113 L220 113" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><rect x="220" y="74" width="165" height="78" rx="8" fill="#F7FAFC" stroke="#00B4A0" stroke-width="1.5"></rect><text x="302.5" y="109.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">2</text> <text x="302.5" y="127.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Import, validate, and norm…</text> <path d="M385 113 L420 113" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><rect x="420" y="74" width="165" height="78" rx="8" fill="#F7FAFC" stroke="#6B46C1" stroke-width="1.5"></rect><text x="502.5" y="109.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">3</text> <text x="502.5" y="127.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Round-trip comparison</text> <path d="M585 113 L620 113" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><rect x="620" y="74" width="165" height="78" rx="8" fill="#E6FFFA" stroke="#DD6B20" stroke-width="1.5"></rect><text x="702.5" y="109.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">4</text> <text x="702.5" y="127.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Parallel run and controlle…</text> <text x="20" y="198" font-size="12" fill="#4A5568">Each stage produces evidence that can stop the rollout before the next boundary.</text></svg>

Ossie hub-and-spoke conversion path.

Once round-trip tests reach acceptable fidelity, move to a parallel run. Do not cut over purely on schema validation. A safe pattern is a canary set of reports or dashboards that are driven by both the original platform and the target (imported from Ossie). Compare numbers continuously for a defined period. After a successful parallel run, perform a controlled cutover with rollback plans.

### Phased migration plan

Phasing example: pick low-risk subject areas first, then mid-risk with more complex metrics, then business-critical areas last. Use the phased plan to refine converters, extensions, and mapping rules.

## Decision table for migration actions

Use this decision table to map inventory classification to actions.

| **Portability** | **Action** | **Who** | **Metrics** |
| --- | --- | --- | --- |
| Core portable | Convert to Ossie core; validate; include in parallel run | Data engineering | Numerical equivalence, schema validation pass |
| Portable with extension | Convert to Ossie; preserve vendor metadata in extensions; add reimplementation ticket for target | Data engineering + Model owner | Extensions preserved, functional tests added |
| Not portable | Do not convert automatically; create reimplementation or alternative plan | Model owner, Architecture | Mitigation plan, manual implementation tests |

## Failure modes and mitigation

- Dropped metadata: Mitigation, move vendor fields to extensions and verify presence post-conversion.
- Dialect mismatch: Mitigation, annotate dialect and provide translation adapter or rewrite expressions in target dialect.
- Aggregation differences: Mitigation, add numerical tolerance checks and unit tests that compare pre- and post-migration values.
- Join cardinality changes: Mitigation, add row-count tests and protect critical joins via explicit join conditions in Ossie expressions.
- Operator or function missing in target: Mitigation, preserve original expression, add fallback UDF or emulation layer in the target engine, document behavioral difference.

## Validation plan and operating metrics

Validation activities must include automated checks and human review. Monitoring should continue after cutover. Suggested validation plan items and operating metrics follow.

### Validation plan

1. Pre-conversion: inventory completeness, source query baseline capture for critical reports, and converter version locking.
2. Post-conversion structural validation: Ossie YAML schema validation per core spec.
3. Functional validation: run curated sample queries and compare results numerically with tolerances documented per metric.
4. Behavioral validation: row-count and join tests for critical relationships.
5. Security/privilege validation: ensure access control metadata is preserved in extensions and map to target privileges in your target platform. See governing guidance for using Ossie with a policy engine in the governance article link below for operational context.
6. Cutover validation: parallel run for a defined window with continuous comparison and alerting on regressions.

### Operating metrics to track

- Conversion success rate: percent of models that pass schema validation on first run.
- Round-trip fidelity rate: percent of metrics that match numerically within tolerance.
- Extension preservation rate: percent of vendor metadata preserved into extension blocks.
- Cutover regression rate: percent of reports failing comparisons during parallel run.
- Time to troubleshoot: Mean time to resolve mismatches found during round-trip tests.

Version-specific cautions: the Ossie core spec and converters can change between releases. Always record the converter commit or release and the core-spec version you used. The Ossie and ossie-converters repositories are the authoritative sources; check them when you plan a migration. If you need governance guidance for using Ossie models with an external policy or authorization API, see the Dremio article that covers governing Ossie models with Apache Polaris APIs, privileges, and scope. Also see the Dremio announcement about Apache Ossie incubating for context on the project maturity and goals. For Polaris background, use the Dremio guide to Polaris.

## Test Fixtures and Failure Injection for Converter Validation

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 290" width="100%" style="max-width:860px;height:auto;font-family:Inter,system-ui,sans-serif" role="img" aria-label="Risk and control diagram for Portable core and custom extensions."><defs><marker id="ar" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#4A5568"></path></marker><marker id="art" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#00B4A0"></path></marker></defs><text x="20" y="28" font-size="12.5" font-weight="700" fill="#4A5568" letter-spacing="0.4">PORTABLE CORE AND CUSTOM EXTENSIONS</text> <rect x="20" y="58" width="500" height="52" rx="8" fill="#F7FAFC" stroke="#DD6B20" stroke-width="1.5"></rect><text x="270.0" y="80.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Risk 1</text> <text x="270.0" y="98.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Converters do not guarantee lossless translation for ever…</text> <path d="M520 84 L598 84" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><rect x="598" y="58" width="192" height="52" rx="8" fill="#E6FFFA" stroke="#00B4A0" stroke-width="1.5"></rect><text x="694.0" y="89.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Test it</text> <rect x="20" y="130" width="500" height="52" rx="8" fill="#F7FAFC" stroke="#6B46C1" stroke-width="1.5"></rect><text x="270.0" y="152.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Risk 2</text> <text x="270.0" y="170.0" text-anchor="middle" font-size="11.5" fill="#4A5568">One Ossie document represents one semantic model in the c…</text> <path d="M520 156 L598 156" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><rect x="598" y="130" width="192" height="52" rx="8" fill="#E6FFFA" stroke="#00B4A0" stroke-width="1.5"></rect><text x="694.0" y="161.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Bound it</text> <rect x="20" y="202" width="500" height="52" rx="8" fill="#F7FAFC" stroke="#2B6CB0" stroke-width="1.5"></rect><text x="270.0" y="224.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Risk 3</text> <text x="270.0" y="242.0" text-anchor="middle" font-size="11.5" fill="#4A5568">Dialect fallback must be tested rather than assumed</text> <path d="M520 228 L598 228" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><rect x="598" y="202" width="192" height="52" rx="8" fill="#E6FFFA" stroke="#00B4A0" stroke-width="1.5"></rect><text x="694.0" y="233.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Monitor it</text></svg>

Portable core and custom extensions.

Answer first: start with synthetic fixtures that exercise edge cases, then inject targeted failures to confirm converters preserve semantics and produce actionable errors. This section gives reproducible failure injection patterns, what to assert, and how to interpret results.

Create test fixtures that mirror the three-layer structure you use in production: schema definitions, calculated measures, and presentation metadata. Use the Apache Ossie core spec document to craft fixtures that intentionally stress each required property and optional extension. The Ossie converters repository README provides the converter entry points you will call to perform translation; the Ossie core spec defines the expected document shape and required fields that validation must check.

### Fixture categories

- Happy path fixtures: minimal valid semantic models with simple measures and dimensions.
- Complex calculation fixtures: nested expressions, window functions, time intelligence expressions, and vendor specific SQL snippets placed in expression text to test dialect handling.
- Metadata-heavy fixtures: large sets of labels, descriptions, tags, and presentation groups, including vendor proprietary properties mapped into Ossie extensions.
- Schema edge fixtures: nullable vs non-nullable mismatches, array and map types, nested record fields and deeply nested column paths.
- Concurrent-change fixtures: two variants of the same model that differ only in ordering or whitespace to test idempotency and normalization stability.

Pick at least one fixture from each category. Keep filenames clear, for example: test-fixtures/complex-calc-2026-11-01.json.

### Failure injection patterns

- Drop required fields: remove the model identifier or top level semantics key and assert the converter returns a deterministic validation error rather than succeeding silently.
- Introduce incompatible types: change a column type from integer to struct and confirm the converter either maps using an explicit rule or surfaces a type compatibility error.
- Dialect escape sequences: insert vendor SQL with nonstandard quoting and confirm dialect fallback behavior. Do not assume automatic handling; capture the failure and document a remediation.
- Large metadata payloads: add 10kB labels or repeated arrays to test extension preservation and performance impacts.
- Unsupported feature flags: add vendor-only features that have no mapping; assert that the converter records them to extension metadata rather than discarding.

When an injected failure occurs, log the full Ossie converter input and output plus any intermediate normalized document. Keep these artifacts as part of the test report so engineers have a concrete starting point for fixes or for adding explicit translations to the converter codebase.

## Operational Evidence and Acceptance Criteria for Migration Stages

Answer plainly: define pass/fail criteria per migration stage, require numerical equivalence for measures, and collect operational evidence during parallel runs. This reduces subjective "looks right" signoffs.

### Acceptance criteria per stage

- Import and Validation: converter must produce a syntactically valid Ossie document conforming to the Ossie core spec. Use the spec's required fields as pass conditions. See the Ossie core spec for the authoritative field list.
- Normalization: the normalized document must preserve all unsupported vendor metadata within the Ossie extensions field. No supported property should be shifted to extensions without an explicit mapping rule.
- Round-trip Comparison: after converting to Ossie and back to the target vendor format, key schema attributes (column names, types, nullability) and measure definitions must match the original or differ only in documented, acceptable ways. Numerics must compare equal within the chosen tolerance.
- Parallel Run: queries produced by the original and migrated semantic models must return numerically equivalent results for a representative query set, and performance degradation must be within predefined limits per query class.

Record acceptance evidence as an artifact bundle: original model, converted Ossie JSON, normalized JSON, re-exported vendor model, executed SQL traces, query logs, and numeric comparison reports. Store the bundle with a timestamped identifier and metadata about the converter version used. The Ossie converters repository is the place to source the exact converter version you used for repeatability.

### Representative query set and numerical equivalence

Build a query set that samples these categories: exact aggregations, filtered aggregations, joins with null-propagation edge cases, time-based windows, and expressions with casts. For each query, record three numbers: absolute difference, relative difference, and a boolean pass/fail against tolerance. Choose tolerances per metric type: money fields expect tighter relative tolerance than approximate floats used for scores.

Additionally, include sanity queries that exercise semantics like default filters and row-level security stamps. If the converter changes filter semantics, the numerical equivalence checks will expose the difference quickly.

## Test Harness Implementation and CI Integration

Answer first: implement a test harness that wraps converter calls, executes queries in both systems, and produces machine-readable reports. Integrate this harness into CI so migrations are reproducible and converter changes are validated automatically.

### Components of the harness

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 225" width="100%" style="max-width:860px;height:auto;font-family:Inter,system-ui,sans-serif" role="img" aria-label="Validation contract for Round-trip fidelity test."><defs><marker id="ar" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#4A5568"></path></marker><marker id="art" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#00B4A0"></path></marker></defs><text x="20" y="28" font-size="12.5" font-weight="700" fill="#4A5568" letter-spacing="0.4">ROUND-TRIP FIDELITY TEST</text> <rect x="20" y="76" width="165" height="70" rx="8" fill="#F7FAFC" stroke="#2B6CB0" stroke-width="1.5"></rect><text x="102.5" y="107.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Declare</text> <text x="102.5" y="125.0" text-anchor="middle" font-size="11.5" fill="#4A5568">versioned contract</text> <path d="M185 111 L220 111" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><rect x="220" y="76" width="165" height="70" rx="8" fill="#F7FAFC" stroke="#6B46C1" stroke-width="1.5"></rect><text x="302.5" y="107.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Execute</text> <text x="302.5" y="125.0" text-anchor="middle" font-size="11.5" fill="#4A5568">controlled fixture</text> <path d="M385 111 L420 111" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><rect x="420" y="76" width="165" height="70" rx="8" fill="#F7FAFC" stroke="#DD6B20" stroke-width="1.5"></rect><text x="502.5" y="107.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Compare</text> <text x="502.5" y="125.0" text-anchor="middle" font-size="11.5" fill="#4A5568">expected state</text> <path d="M585 111 L620 111" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><rect x="620" y="76" width="165" height="70" rx="8" fill="#E6FFFA" stroke="#00B4A0" stroke-width="1.5"></rect><text x="702.5" y="107.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Gate</text> <text x="702.5" y="125.0" text-anchor="middle" font-size="11.5" fill="#4A5568">ship or stop</text> <path d="M700 146 C700 202 105 202 105 146" stroke="#DD6B20" stroke-width="1.8" fill="none" marker-end="url(#ar)" stroke-dasharray="5 4"></path><text x="405" y="196" text-anchor="middle" font-size="11.5" fill="#4A5568">A failed result returns with evidence. It does not become an undocumented exception.</text></svg>

Round-trip fidelity test.

- Converter runner: a script or small program that loads a vendor model, invokes the appropriate converter in the Apache Ossie converters project, and writes the Ossie JSON output. The converters README lists available converters and invocation patterns.
- Validator: a module that checks the output JSON against the Ossie core spec, returning a machine-readable pass/fail and a list of missing or extra fields.
- Normalizer: deterministic normalization that sorts arrays in a documented order and collapses whitespace in expressions so round-trip comparisons are stable.
- Round-trip exporter: invokes the reverse conversion back to the vendor model where supported. If a reverse converter does not exist, the harness marks this as a documented limitation and fails the round-trip stage but proceeds to downstream validation that operates directly on Ossie documents.
- Query executor: runs the representative query set against both source and migrated semantic layers. Depending on the environment, this might execute SQL directly against the target systems or use the system APIs to run semantic queries. Capture execution plans when available.
- Comparator and reporter: computes numerical and schema diffs, produces JSON reports, and emits HTML for human review.

Wrap these components with an orchestrator that executes a defined pipeline: import, validate, normalize, round-trip (if applicable), deploy to staging, run queries, compare results. Make each step idempotent and emit a stable artifact at the end.

### CI practices and scheduling

Place the harness in a CI job that runs on pull requests to the converter codebase and on a nightly schedule for a small selection of canonical fixtures. For large migrations, establish a scheduled job that re-runs the full fixture suite weekly while teams prepare cutovers. Keep the CI runs lightweight by sampling from the full fixture set for pull requests and using full runs for nightly or pre-cutover validation.

Make the CI produce artifact bundles referenced in the migration ticket so reviewers can reproduce failures locally using the exact converter commit. Link the converter commit SHA in the acceptance evidence metadata to ensure traceability. The Ossie converters GitHub repository should be the single source for the converter code used in CI.

## Decision Boundaries and When to Pause a Migration

Answer first: pause when numerical equivalence fails for critical metrics, when unsupported features are widespread, or when round-trip fidelity falls below your threshold. This section defines thresholds and actions.

### Hard stop conditions

- Critical metric breaches: any top five business KPIs show numerical differences beyond agreed tolerances in a parallel run. Treat this as a hard stop.
- Unsupported vendor feature frequency: if more than X percent of semantic models use a vendor feature that the converter cannot map and the feature affects query semantics, pause and either extend the converter or postpone those models. Set X according to your portfolio; 10 to 20 percent is a reasonable starting point.
- Round-trip failure rate: if more than Y percent of models fail round-trip fidelity checks due to schema mismatches, investigate the converter rules or normalization steps. Set Y conservatively, for example 5 percent, for an initial migration.

### Soft pause conditions and mitigation actions

- Performance regressions: if migrated queries are slower by more than Z percent on average for a query class, consider targeted optimization or isolation of those models. Z can vary by use case: 20 percent for interactive dashboards, 50 percent for aggregated batch reports.
- Operator confusion: if support teams raise repeated issues around presentation grouping or label loss, produce a remediation plan that includes UI mapping adjustments and documentation updates.
- Extension metadata piling up: if the extensions store grows such that core properties are continually placed into extensions, add an explicit mapping sprint to the converter backlog instead of proceeding with migration.

For each pause condition, create a structured action item with an owner, deadline, required artifacts, and a risk decision. Keep decisions recorded in the migration runbook for auditability.

### Decision matrix for automation

Automate cutover gating with a simple rule engine that consumes CI reports. Use these inputs: percentage of models passing round-trip, percentage of critical queries passing numerical equivalence, number of unsupported features discovered, and performance delta percentiles. Map these to actions: automated proceed, manual review, or stop.

Example automated rule set, to be tuned by your organization:

```
{
  "proceed": {
    "round_trip_pass_pct": ">=95",
    "critical_queries_pass_pct": ">=98",
    "unsupported_feature_pct": "<=5",
    "median_perf_delta_pct": "<=10"
  },
  "manual_review": {
    "round_trip_pass_pct": "80-95",
    "critical_queries_pass_pct": "90-98",
    "unsupported_feature_pct": "5-15"
  },
  "stop": {
    "round_trip_pass_pct": "<80",
    "critical_queries_pass_pct": "<90",
    "unsupported_feature_pct": ">15",
    "critical_metric_breach": true
  }
}
```

These numbers are illustrative. Tune thresholds using a pilot migration and record the rationale for chosen thresholds in your runbook.

## FAQ

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 300" width="100%" style="max-width:860px;height:auto;font-family:Inter,system-ui,sans-serif" role="img" aria-label="Operational feedback loop for Phased semantic-model migration."><defs><marker id="ar" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#4A5568"></path></marker><marker id="art" markerWidth="10" markerHeight="10" refX="8" refY="3.5" orient="auto"><path d="M0,0 L8,3.5 L0,7 z" fill="#00B4A0"></path></marker></defs><text x="20" y="28" font-size="12.5" font-weight="700" fill="#4A5568" letter-spacing="0.4">PHASED SEMANTIC-MODEL MIGRATION</text> <rect x="60" y="62" width="205" height="62" rx="8" fill="#F7FAFC" stroke="#2B6CB0" stroke-width="1.5"></rect><text x="162.5" y="89.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Observe</text> <text x="162.5" y="107.0" text-anchor="middle" font-size="11.5" fill="#4A5568">capture evidence</text> <rect x="555" y="62" width="205" height="62" rx="8" fill="#F7FAFC" stroke="#00B4A0" stroke-width="1.5"></rect><text x="657.5" y="89.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Compare</text> <text x="657.5" y="107.0" text-anchor="middle" font-size="11.5" fill="#4A5568">use a baseline</text> <rect x="555" y="205" width="205" height="62" rx="8" fill="#F7FAFC" stroke="#6B46C1" stroke-width="1.5"></rect><text x="657.5" y="232.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Diagnose</text> <text x="657.5" y="250.0" text-anchor="middle" font-size="11.5" fill="#4A5568">find the boundary</text> <rect x="60" y="205" width="205" height="62" rx="8" fill="#F7FAFC" stroke="#DD6B20" stroke-width="1.5"></rect><text x="162.5" y="232.0" text-anchor="middle" font-size="14" font-weight="600" fill="#1A202C">Act</text> <text x="162.5" y="250.0" text-anchor="middle" font-size="11.5" fill="#4A5568">change one variable</text> <path d="M265 93 L555 93" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><text x="410.0" y="86.0" text-anchor="middle" font-size="11" fill="#4A5568">measured result</text> <path d="M657 124 L657 205" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><text x="657.0" y="157.5" text-anchor="middle" font-size="11" fill="#4A5568">unexpected change</text> <path d="M555 236 L265 236" stroke="#00B4A0" stroke-width="1.8" fill="none" marker-end="url(#art)"></path><text x="410.0" y="229.0" text-anchor="middle" font-size="11" fill="#4A5568">smallest safe response</text> <path d="M162 205 L162 124" stroke="#4A5568" stroke-width="1.8" fill="none" marker-end="url(#ar)"></path><text x="162.0" y="157.5" text-anchor="middle" font-size="11" fill="#4A5568">new baseline</text></svg>

Phased semantic-model migration.

1. **Q: Do converters guarantee lossless translation?**
	A: No. The converters and the core spec do not guarantee lossless translation for every vendor feature. The project documentation explicitly cautions this. Use extensions to preserve metadata and plan reimplementation for engine-specific behavior.
2. **Q: How is a semantic model represented in Ossie?**
	A: As of the current core spec, one Ossie document represents one semantic model in a flat shape. The core spec describes the required and optional keys; consult the spec for details.
3. **Q: What should I do with vendor-specific metadata?**
	A: Preserve vendor-specific metadata in the permitted extensions block rather than discarding it. The converter README and core spec provide guidance that extensions exist for this purpose. This makes reimport or audit possible.
4. **Q: How do I trust metric equivalence?**
	A: You do not trust equivalence by looking at YAML. Run numerical validation: curated queries, known aggregates, and tolerance checks. Include edge cases like nulls and distinct counts.
5. **Q: What about SQL dialect differences?**
	A: Dialect fallback must be tested. Annotate every expression with a dialect tag where the converter cannot translate semantics. Implement translation adapters or adjust the expression in the target platform.
6. **Q: Are there automated validators I can use?**
	A: The Ossie core-spec repository provides the normative specification. The converter repository README documents converter tooling. If the converters include a validator, use it; otherwise validate structural compliance programmatically against the spec. You must still perform runtime functional tests.

## Concrete worked migration material

The following subsections give the mandatory worked material you must include in any operational migration plan: Inventory and portability classification, an import/validate/normalize workflow, round-trip comparison details, and a parallel run cutover plan. Each section includes explicit checks and expected artifacts.

### Inventory and portability classification, worked example

Artifact: CSV or JSON of models with these fields: model\_id, owner, metric\_id, metric\_expression, metric\_type, join\_id, join\_left\_key, join\_right\_key, dialect, vendor\_metadata\_keys, portability\_bucket, portability\_rationale.

Check: every model has at least one representative query recorded and a metric marked critical or non-critical. Portability rationale must cite the core spec clause when claiming core portability, or cite why an extension is needed.

### Import, validate, and normalize workflow, worked example

1. Store vendor export in an artifact store with checksum.
2. Run converter CLI to produce ossie YAML, recording the converter version and commit.
3. Run structural validator: check for required keys listed in the core spec. Produce a diff of missing keys.
4. Move vendor-only fields into an extensions object; if you cannot programmatically identify them, produce a manual mapping document.
5. Run the functional tests: for each critical metric, run the curated query in source and target and store results with timestamps and environment identifiers.

### Round-trip comparison, worked example

Artifacts: original vendor export, ossie YAML, re-exported vendor model from Ossie import into target, query result sets for source and target.

1. Structural diff of models: use JSON/YAML diff tools to check lists of metrics and dimensions.
2. Expression diff: compare expressions token-by-token and flag dialect-specific functions.
3. Numerical diff: for each metric, compute relative error. Define acceptable threshold; for currency sums, typical tolerance is 0.0 if integers or exact decimals are used, otherwise a small epsilon for floating arithmetic. Document the threshold per metric type.
4. Behavioral diff: compare row counts on join-heavy test queries.

### Parallel run and controlled cutover, worked example

1. Pick 5 to 15 representative reports for the canary set, covering each critical model.
2. Route these reports to both source and target; schedule automated comparisons daily for a 2 week window.
3. Alert if any metric deviates beyond its defined threshold; investigate and freeze cutover if alerts exceed a configured limit.
4. After successful window, migrate remaining reports in waves with the same pattern. Maintain the ability to roll back per report for at least one billing cycle.

## Version-specific cautions

Ossie is an Apache project; the core spec and converters evolve. Always record the commit or release for both ossie and ossie-converters you used. The core spec is authoritative for what Ossie documents may contain; behavior of converters can differ. If a feature appears unsupported in the converters, verify whether the converter version intentionally excludes it or whether a mapping exists in a newer commit. The project repositories are the authoritative sources for these details.

## Keep learning

For a deeper treatment, download [Apache Polaris: The Definitive Guide](https://hello.dremio.com/wp-apache-polaris-guide-reg.html), co-authored by Alex Merced and available free from Dremio.

Use [Dremio's Apache Polaris guide](https://www.dremio.com/resources/guides/what-is-apache-polaris/) as the evergreen reference for the wider architecture and terminology.

## Sources

- [Apache Ossie Converters repository](https://github.com/apache/ossie-converters/), primary converter code and README describing supported formats and usage.
- [Ossie Converters README](https://github.com/apache/ossie-converters/blob/main/README.md), converter usage notes and supported directions.
- [Apache Ossie repository](https://github.com/apache/ossie/), project repository for the Ossie interchange format and reference materials.
- [Ossie Core Specification](https://github.com/apache/ossie/blob/main/core-spec/spec.md), authoritative document describing the Ossie document shape and fields.
- [Dremio blog post announcing Apache Ossie incubating](https://www.dremio.com/blog/apache-ossie-incubating-the-new-name-for-open-semantic-interchange/), context on project goals and status.
- [Dremio guidance on governing Ossie models with Apache Polaris](https://www.dremio.com/blog/governing-apache-ossie-semantic-models-in-apache-polaris-apis-privileges-and-scope/), governance and privilege mapping context.
- [Testing Apache Ossie Semantic Models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/), which provides a CI validation workflow for converted models.
- [Dremio guide to Apache Polaris](https://www.dremio.com/resources/guides/what-is-apache-polaris/), background on Polaris as a related governance tool.

Practical recommendation: do the inventory and portability classification first, and lock converter and core-spec versions before writing any migration automation. Preserve all vendor metadata in extensions; do not assume automatic reimplementation of engine-specific behavior. Use round-trip numerical tests and a phased parallel run to establish operational confidence before cutting over production reports. That single practical step avoids the majority of migration surprises and gives a traceable rollback path if you encounter untranslatable semantics.