"""Replay saved dense searches locally. No provider calls or run file changes."""

import argparse

from pydantic import TypeAdapter

from app.config import PROCESSED
from app.hybrid_retrieval import CANDIDATE_DEPTH, KeywordIndex, fuse
from app.ingestion.chunking import chunk_sections
from app.models import LegalSection

from .data import RUNS, digest, keyed, read


def replay(index, call, k, boost):
    dense = [hit["chunk_id"] for hit in call["hits"]]
    keywords = index.search(
        call["args"]["query"], CANDIDATE_DEPTH, boost_citations=boost
    )
    ranked = fuse(dense, keywords, len(dense) + len(keywords))
    return keywords[:k], ranked


def diagnose(directory, details=False):
    manifest = read(directory / "manifest.json")
    corpus = read(PROCESSED / "sections.json")
    cases = read(directory / "cases.json")
    if manifest.get("retrieval_mode", "dense") != "dense":
        raise ValueError(
            "Replay requires dense captures. Hybrid hits are already fused."
        )
    if digest(corpus) != manifest["corpus"] or digest(cases) != manifest["dataset"]:
        raise ValueError("Corpus or frozen cases differ from the captured run")
    parents = TypeAdapter(dict[str, LegalSection]).validate_python(corpus)
    chunks = chunk_sections(list(parents.values()))
    index = KeywordIndex(chunks)
    sections = {chunk.id: chunk.parent_id for chunk in chunks}
    records = keyed(directory / "captures.jsonl")
    k = manifest["k"]
    print(
        f"Partial RRF replay using only saved dense hits (up to {k}), not live hybrid results."
    )
    for case in cases:
        case_id = case["id"]
        calls = [
            c for c in records[case_id]["calls"] if c["name"] == "search_regulations"
        ]
        if not calls:
            continue
        found = {"keyword": [set(), set()], "partial_rrf": [set(), set()]}
        for number, call in enumerate(calls, 1):
            for i, mode in enumerate(("plain", "boosted")):
                keywords, ranked = replay(index, call, k, bool(i))
                found["keyword"][i].update(sections[key] for key in keywords)
                found["partial_rrf"][i].update(sections[h.chunk_id] for h in ranked[:k])
                if details:
                    for rank, hit in enumerate(ranked, 1):
                        print(
                            case_id,
                            number,
                            mode,
                            hit.chunk_id,
                            f"dense={hit.dense_rank} keyword={hit.bm25_rank}",
                            f"partial_rrf={rank} selected={rank <= k}",
                        )
        for name, (before, after) in found.items():
            gold = set(case["sections"])
            gained = sorted(gold & (after - before))
            lost = sorted(gold & (before - after))
            if gained or lost:
                print(case_id, name, "gained", gained, "lost", lost)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", nargs="?", default="baseline")
    parser.add_argument(
        "--details", action="store_true", help="Include all candidate ranks"
    )
    args = parser.parse_args()
    diagnose(RUNS / args.version, args.details)
