# Regulatory corpus

The application searches **507 paragraphs across 25 sections**. A Qdrant match identifies a paragraph. The expert also receives its full parent section from [sections.json](processed/sections.json).

| Selected XML | Sections | Paragraphs |
| --- | ---: | ---: |
| [15 USC § 77d](selected/15-usc-77d.xml) and [§ 77d-1](selected/15-usc-77d-1.xml) | 2 | 129 |
| [17 CFR Part 227](selected/17-cfr-part-227.xml) | 22 | 371 |
| [17 CFR § 230.241](selected/17-cfr-230.241.xml) | 1 | 7 |

## Rebuild offline

Run these commands from the repository root after [setup](../README.md#run-locally).

```sh
sh scripts/extract.sh
uv run python -m app.ingestion --prepare-only
uv run python -m pytest -q tests/test_preparation.py
```

1. [Extraction](extract.py) reads [selection.toml](selection.toml), copies four subtrees from the [raw government XML](raw/), and checks each copy against its source.
2. [Preparation](../app/ingestion/pipeline.py) writes full sections to [sections.json](processed/sections.json) and paragraph records with embedding inputs to [chunks.jsonl](processed/chunks.jsonl).
3. The tests check section IDs, paragraph order, citations and coverage.

Preserve the raw snapshots and regenerate derived files. To change coverage, update the selection, ingestion inputs and tests together. Extraction leaves previously generated files in place and does not follow cross-references.

## Index in Qdrant

Verify the destination, collection and embedding model in `.env`. Stop any app using the same embedded store. Run `uv run python -m app.ingestion` and check for `Verified 507 indexed child points`. Restart the app to reload parent sections.

Indexing requires `OPENAI_API_KEY` and embeds the full corpus at API cost. Before embedding, ingestion checks for obsolete point IDs. If it finds any, it stops without deleting data. Set `QDRANT_COLLECTION` to a fresh name and run ingestion again. Use a fresh collection when changing embedding models too.

After indexing and at startup, the app checks every point ID, paragraph and metadata record against the prepared corpus. Missing or outdated records block reviews. Rerun ingestion to repair them, then restart the app and check `corpus_ready` at `/health`.
