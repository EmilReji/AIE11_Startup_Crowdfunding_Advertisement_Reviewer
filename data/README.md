# Regulatory corpus and ingestion

The source library contains **25 sections and 507 paragraphs**. The repository includes the raw XML snapshots, selected XML and prepared JSON files. To use the supplied corpus, go straight to [indexing](#index-in-qdrant).

| Selected XML | Sections | Paragraphs |
| --- | ---: | ---: |
| [15 USC § 77d](selected/15-usc-77d.xml) and [§ 77d-1](selected/15-usc-77d-1.xml) | 2 | 129 |
| [17 CFR Part 227](selected/17-cfr-part-227.xml) | 22 | 371 |
| [17 CFR § 230.241](selected/17-cfr-230.241.xml) | 1 | 7 |

Each [paragraph record](processed/chunks.jsonl) includes a stable ID, parent section ID, citation, source URL and text. The embedding input adds headings and hierarchy to the paragraph. Both [retrieval modes](../README.md#retrieval-and-routing) select paragraphs and supply the expert with the corresponding [full sections](processed/sections.json) once per turn.

## Rebuild offline

After [setup](../README.md#run-locally), run these commands from the repository root. Extraction and preparation require no API credentials or Qdrant connection.

```sh
sh scripts/extract.sh
uv run python -m app.ingestion --prepare-only
uv run python -m pytest -q tests/test_preparation.py
```

1. [Extraction](extract.py) reads [selection.toml](selection.toml), copies four subtrees from the [raw XML](raw/) into [selected/](selected/) and checks the copies against their sources. It does not follow cross-references.
2. [Preparation](../app/ingestion/pipeline.py) parses the selected files and writes `processed/sections.json` and `processed/chunks.jsonl`.
3. [Coverage tests](../tests/test_preparation.py) check section IDs, paragraph order and citations.

Preserve the raw snapshots. Regenerate derived files from the selection. Coverage changes require corresponding updates to the parser inputs and tests. Extraction leaves unrelated files in the output directory.

## Index in Qdrant

Check the [Qdrant destination](../README.md#choose-one-qdrant-destination), `QDRANT_COLLECTION` and `EMBED_MODEL` before indexing. Stop any process using the same embedded store. Full ingestion repeats preparation and uses `OPENAI_API_KEY` to embed every paragraph at API cost.

```sh
uv run python -m app.ingestion
```

For the supplied corpus, successful indexing prints `Verified 507 indexed child points`. Restart the app after indexing. Check `/health` for `corpus_ready: true` and matching `expected_points` and `indexed_points` of 507.

| Problem | Action |
| --- | --- |
| Missing or outdated paragraphs | Confirm the destination, rerun full ingestion and restart the app. |
| Obsolete point IDs or a different embedding model | Set `QDRANT_COLLECTION` to a fresh name for ingestion and the app. The indexer leaves the existing collection intact. |
| Matching counts but failed validation | Check the collection schema, embedding model metadata and paragraph payloads. The [validator](../app/vector_store.py) compares IDs and payloads as well as counts. |
