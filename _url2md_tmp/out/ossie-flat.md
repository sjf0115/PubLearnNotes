---
title: "Apache Ossie YAML Migration"
url: "https://www.dremio.com/blog/migrating-apache-ossie-yaml-to-the-flat-model-format/"
requestedUrl: "https://www.dremio.com/blog/migrating-apache-ossie-yaml-to-the-flat-model-format/"
author: "Alex Merced"
coverImage: "https://www.dremio.com/wp-content/uploads/2026/12/migrating-apache-ossie-yaml-to-the-flat-model-format.webp"
siteName: "Dremio"
publishedAt: "2026-12-28T16:47:09+00:00"
summary: "Split an older semantic_model array into individual Apache Ossie documents. Validate the development schema and protect existing files during migration."
adapter: "generic"
capturedAt: "2026-12-31T13:44:07.819Z"
conversionMethod: "defuddle"
kind: "generic/article"
language: "en-US"
---

# Apache Ossie YAML Migration

The most expensive line in a model migration can be `models[0]`. A file with sales and returns goes into a converter. A valid sales file comes out. The job finishes successfully and the returns team loses its model.

The development version of Apache Ossie moves the contents of each semantic model to the document root. If you own older files with a `semantic_model` array, count the models before you change the YAML. The revision I use here is `0.3.0.dev0` at commit `de8a508`. Apache marks it as unreleased and subject to change. Keep your existing production files until your readers support the target revision.

## How many files should you get?

Use this small legacy-shaped input as `legacy.yaml`. It deliberately contains two models. A single input file should produce two separate output files. This is a structural example for a migration test. For a real export, preserve a copy of the schema the original writer used.

```
semantic_model:
  - name: sales
    datasets:
      - name: orders
        source: shop.orders
  - name: returns
    datasets:
      - name: refunds
        source: shop.refunds
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o05-diagram-1-title o05-diagram-1-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-1-title">Split the wrapper once</title> <desc id="o05-diagram-1-desc">Input: One file with two entries → First output: sales uses shop.orders → Second output: returns uses shop.refunds</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Input</text> <text x="28" y="89" font-size="13" fill="#23465b">One file with two entries</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">First output</text> <text x="289" y="89" font-size="13" fill="#23465b">sales uses shop.orders</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Second output</text> <text x="550" y="89" font-size="13" fill="#23465b">returns uses shop.refunds</text></svg>

Split the wrapper once

The sales document should look like this. The second document gets its own version and name. Removing the wrapper while leaving an array at the root fails the current schema. Replacing the array with a single object under `semantic_model` fails too.

```
version: 0.3.0.dev0
name: sales
datasets:
  - name: orders
    source: shop.orders
```

## Which changes need human review?

Earlier documents may declare `dialects` and `vendors` at the root. Keep a record of both before dropping those declarations. The target revision places alternate SQL in `nonportable_dialects` on individual expressions. The portable SQL goes in `sql`. A tool that previously stored its only portable expression in a dialect entry needs an explicit conversion.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o05-diagram-2-title o05-diagram-2-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-2-title">Inspect nested content</title> <desc id="o05-diagram-2-desc">Old dialect entries: Select portable SQL → Custom extensions: Review vendor data objects → Field references: Resolve against new names</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Old dialect entries</text> <text x="28" y="89" font-size="13" fill="#23465b">Select portable SQL</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Custom extensions</text> <text x="289" y="89" font-size="13" fill="#23465b">Review vendor data objects</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Field references</text> <text x="550" y="89" font-size="13" fill="#23465b">Resolve against new names</text></svg>

Inspect nested content

Review `custom_extensions` before renaming them to `nonportable_extensions`. The payload must be an object. A string containing JSON needs parsing and review. Watch for YAML dates and timestamps that become native Python objects. The destination accepts JSON-compatible values within extension data. Keep identifiers like `"0012"` quoted.

## A conservative splitter for simple files

Use a fresh directory with Python 3, PyYAML and jsonschema. Save the pinned schema linked below as `ossie-schema.json`. This program handles the simple case above. It stops when it finds declarations requiring review, a repeated model name or an existing destination. It creates a new output directory only after checking every model. Use a YAML loader that rejects duplicate mapping keys for untrusted or unaudited files. This example assumes unique keys in the input.

```
from pathlib import Path
import json, yaml
from jsonschema import Draft202012Validator
doc = yaml.safe_load(Path("legacy.yaml").read_text())
if set(doc) != {"semantic_model"}:
    raise ValueError("Review root declarations before splitting")
models = doc["semantic_model"]
if not isinstance(models, list) or not models:
    raise ValueError("Expected a nonempty model list")
schema = json.loads(Path("ossie-schema.json").read_text())
validator = Draft202012Validator(schema)
pending = {}
for model in models:
    if "version" in model:
        raise ValueError("Review embedded version")
    target = {"version": "0.3.0.dev0", **model}
    validator.validate(target)
    key = target["name"].casefold()
    if key in pending:
        raise ValueError("Duplicate model name")
    pending[key] = target
out = Path("ossie-review")
out.mkdir(exist_ok=False)
for i, model in enumerate(pending.values(), 1):
    with (out / f"model-{i}.yaml").open("x") as stream:
        yaml.safe_dump(model, stream, sort_keys=False)
    print(i, model["name"])
```
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o05-diagram-3-title o05-diagram-3-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-3-title">Protect the source files</title> <desc id="o05-diagram-3-desc">Read: Keep the legacy file intact → Validate: Check every model first → Write: Create numbered files once</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">Read</text> <text x="28" y="89" font-size="13" fill="#23465b">Keep the legacy file intact</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Validate</text> <text x="289" y="89" font-size="13" fill="#23465b">Check every model first</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Write</text> <text x="550" y="89" font-size="13" fill="#23465b">Create numbered files once</text></svg>

Protect the source files

The numbered filenames avoid treating model names as filesystem paths. If a write fails halfway through, leave the partial folder out of your import process. Check the files, then retry in a fresh directory. The script refuses to overwrite the earlier output. For a production pipeline I would publish a manifest only after every file has been read back and validated.

## What should you compare after splitting?

Open both outputs and count datasets, fields, relationships and metrics by model name. Compare the lists of sources as well. Two valid documents could still point to the same source if a conversion step accidentally reused a connection.

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 820 122" width="820" height="122" role="img" aria-labelledby="o05-diagram-4-title o05-diagram-4-desc" style="max-width:100%;height:auto;background:#fff;font-family:Arial,sans-serif"><title id="o05-diagram-4-title">Review the result at three levels</title> <desc id="o05-diagram-4-desc">File count: Two documents → Names: sales and returns → Data: Check orders and refunds</desc> <rect x="18" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="28" y="62" font-size="15" font-weight="700" fill="#082641">File count</text> <text x="28" y="89" font-size="13" fill="#23465b">Two documents</text> <path d="M260 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="279" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="289" y="62" font-size="15" font-weight="700" fill="#082641">Names</text> <text x="289" y="89" font-size="13" fill="#23465b">sales and returns</text> <path d="M521 91h13m-5-5 5 5-5 5" fill="none" stroke="#007a83" stroke-width="2"></path><rect x="540" y="38" width="239" height="74" rx="9" fill="#edf8fa" stroke="#a0cdd3"></rect><text x="550" y="62" font-size="15" font-weight="700" fill="#082641">Data</text> <text x="550" y="89" font-size="13" fill="#23465b">Check orders and refunds</text></svg>

Review the result at three levels

In the old and new readers, select one known order that has a corresponding refund. Verify the amount in sales and the adjustment in returns independently. Keep a copy of both outputs with the original examples. When the next development revision changes the document format, the refund gives you a quick way to detect a converter that silently dropped the second model.

## Technical references

- [Apache Ossie (incubating) core specification, development revision de8a508](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/spec.md)
- [Earlier array specification](https://github.com/apache/ossie/blob/faf581054dcf7964d5fe0ceae7d6f415c8ce32a5/core-spec/spec.md)
- [Pinned JSON Schema](https://github.com/apache/ossie/blob/de8a50873c2a7c16e56d0167d317026aa78cbcd4/core-spec/ossie-schema.json)
- [Migrating Semantic Models with Apache Ossie Converters](https://www.dremio.com/blog/migrating-semantic-models-with-apache-ossie-converters/)
- [Testing Apache Ossie Semantic Models in CI](https://www.dremio.com/blog/testing-apache-ossie-semantic-models-in-ci/)

## Related reading

- [Apache Ossie Dataset Sources: Table, View, or SQL Query?](https://www.dremio.com/blog/apache-ossie-dataset-sources-table-view-or-sql-query/)
- [Apache Ossie Extended Metadata vs. Non-Portable Extensions](https://www.dremio.com/blog/apache-ossie-extended-metadata-vs-non-portable-extensions/)