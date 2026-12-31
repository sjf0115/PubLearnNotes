---
title: "Apache Ossie Metadata and Extensions"
url: "https://www.dremio.com/blog/apache-ossie-extended-metadata-vs-non-portable-extensions/"
requestedUrl: "https://www.dremio.com/blog/apache-ossie-extended-metadata-vs-non-portable-extensions/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/apache-ossie-extended-metadata-vs-non-portable-extensions.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:08+00:00"
summary: "Choose between extended metadata and nonportable extensions in Apache Ossie. Check how a tool handles hidden fields, display settings and ownership labels."
adapter: "generic"
capturedAt: "2026-12-31T05:37:40.105Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie Metadata and Extensions

An analyst asks you to hide a numeric customer ID, put the revenue metric in a Finance folder and carry a custom badge into the next BI tool. I'd start by asking the analyst to try querying the hidden ID. If the analyst expects the query to fail, we have a permissions issue to address before discussing the badge.

Apache Ossie (incubating) distinguishes standard presentation hints from settings that belong to a particular application. The unreleased `0.3.0.dev0` revision uses `extended_metadata` for the former and `nonportable_extensions` for the latter. A third category, the rules that determine which rows a user may read, belongs in the system enforcing access.

## What can a receiving tool understand without a plugin?

Here is a small model for a finance team. The identifier is numeric. Adding together customer IDs would produce a number with no business meaning, so the author discourages automatic aggregation. The revenue metric has two group labels. A local reporting tool adds a blue badge and records an owner.

```
version: 0.3.0.dev0
name: billing
datasets:
  - name: invoices
    source: finance.invoices
    fields:
      - name: customer_id
        expression: {sql: cust_key}
        extended_metadata:
          hidden: true
          default_aggregation: none
      - name: amount
        expression: {sql: net_usd}
    metrics:
      - name: net_revenue
        expression: {sql: SUM(amount)}
        extended_metadata:
          group_labels: [Finance, Revenue]
          desired_direction: higher_is_better
        nonportable_extensions:
          - vendor_name: ExampleReports
            data:
              badge_color: blue
              owner: "finance-ops"
              review_code: "0012"
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o04-diagram-1-title o04-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-1-title">Sort settings by what they control</title> <desc id="o04-diagram-1-desc">Calculation: SUM of amount → Presentation: Finance and Revenue labels → Tool preferences: Blue badge and review code</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Calculation</text> <text x="28" y="89" font-size="13" fill="#23465b">SUM of amount</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Presentation</text> <text x="289" y="89" font-size="13" fill="#23465b">Finance and Revenue labels</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Tool preferences</text> <text x="550" y="89" font-size="13" fill="#23465b">Blue badge and review code</text></svg>

Sort settings by what they control

The metric already says how to calculate revenue. Removing the group labels should leave the number unchanged. The specification requires consumers to preserve the query result when extended metadata is present. A client can arrange its field picker differently without changing the meaning of the sum.

## Can a hidden field still be used?

Yes. Under this revision, `hidden: true` asks a tool to leave the field out of its field list. The field remains addressable by name. `default_aggregation: none` discourages an implicit aggregate. A user can still ask explicitly for an aggregation.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o04-diagram-2-title o04-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-2-title">Test a numeric identifier</title> <desc id="o04-diagram-2-desc">Field list: Look for the hidden field → Explicit query: Request it by name → Access check: Use a restricted identity</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Field list</text> <text x="28" y="89" font-size="13" fill="#23465b">Look for the hidden field</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Explicit query</text> <text x="289" y="89" font-size="13" fill="#23465b">Request it by name</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Access check</text> <text x="550" y="89" font-size="13" fill="#23465b">Use a restricted identity</text></svg>

Test a numeric identifier

Try a field list with an authorized analyst. Then explicitly request the identifier with that same account in a consumer that allows named references. Repeat the query against the underlying secured dataset using an identity that lacks permission. The restricted test should follow your actual access policy regardless of the field's visibility setting.

In Dremio I'd check the privileges on the dataset or view the analyst can reach, along with any applicable masking policy. Hiding a field in one client leaves other access paths open. A data owner who expects a confidential value to disappear should get evidence from the query engine.

## Where should ownership and certification go?

If a destination needs to show a particular certification icon, a vendor extension can carry that preference. For a formal certification process, record the authoritative approval, approver and expiry in the governance system. A badge copied from a six-month-old file can be perfectly preserved and already expired.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o04-diagram-3-title o04-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-3-title">What survives a round trip?</title><desc id="o04-diagram-3-desc">Recognized property: Display if supported → Unknown extension: Preserve the data object → Approval: Consult the current record</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Recognized property</text> <text x="28" y="89" font-size="13" fill="#23465b">Display if supported</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Unknown extension</text> <text x="289" y="89" font-size="13" fill="#23465b">Preserve the data object</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Approval</text> <text x="550" y="89" font-size="13" fill="#23465b">Consult the current record</text></svg>

What survives a round trip?

The specification permits a consumer to ignore unfamiliar vendor behavior while requiring it to preserve the data. Have the second tool import and export the model. Read the result and compare the extension as a parsed object. The example's review code should still be a string with two leading zeros.

```
import yaml
from pathlib import Path
def payload(path):
    model = yaml.safe_load(Path(path).read_text())
    metric = model["datasets"][0]["metrics"][0]
    return metric["nonportable_extensions"][0]["data"]
before = payload("billing.yaml")
after = payload("exported.yaml")
assert before == after
assert after["review_code"] == "0012"
```

This short test assumes one dataset, one metric and one vendor. In a larger model select by name, since tools might reorder arrays. Quote date-like values in YAML and avoid serializing the entire data object into a single string. The development schema expects a structured object.

## Which mistakes should fail review?

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o04-diagram-4-title o04-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o04-diagram-4-title">Choose the right review test</title> <desc id="o04-diagram-4-desc">Wrong property: Validate its placement → Changed amount: Compare query output → Lost badge data: Compare exported objects</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Wrong property</text> <text x="28" y="89" font-size="13" fill="#23465b">Validate its placement</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Changed amount</text> <text x="289" y="89" font-size="13" fill="#23465b">Compare query output</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Lost badge data</text> <text x="550" y="89" font-size="13" fill="#23465b">Compare exported objects</text></svg>

Choose the right review test

Move `desired_direction` onto the amount field and the schema should reject it. The same amount can support both revenue and refunds, each with a different preferred direction. Move the refund filter into the badge extension and a tool that ignores the extension could report the wrong total. Put that condition in the shared definition instead.

The question I use in a model review is simple. If I remove this setting, should the total change? If the answer is yes, show me the filter, expression or relationship that produces the change. If the answer is no, tell me whether every tool should recognize the hint or just one tool should preserve it.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Extended metadata definitions](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md#extended-metadata)
- [Adding AI Context to Apache Ossie Models: Synonyms, Instructions, and Example Questions](https://www.dremio.com/blog/adding-ai-context-to-apache-ossie-models-synonyms-instructions-and-example-questions/)
- [Apache Ossie Ontology Mappings: Connect Business Concepts to a Semantic Model](https://www.dremio.com/blog/apache-ossie-ontology-mappings-connect-business-concepts-to-a-semantic-model/)

## Related reading

- [Apache Ossie vs. a Semantic Layer: What Travels with a Model?](https://www.dremio.com/blog/apache-ossie-vs-a-semantic-layer-what-travels-with-a-model/)
- [Migrating Apache Ossie YAML to the Flat Model Format](https://www.dremio.com/blog/migrating-apache-ossie-yaml-to-the-flat-model-format/)