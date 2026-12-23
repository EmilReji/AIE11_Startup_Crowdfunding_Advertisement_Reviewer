from dataclasses import replace

import pytest

from app.hybrid_retrieval import KeywordIndex, RankedHit, fuse, tokenize
from app.ingestion.chunking import chunk_sections
from app.ingestion.pipeline import normalize


def test_citation_tokens():
    assert tokenize("§ 227.204(b)(2)") == ["227.204(b)(2)", "227.204(b)", "227.204"]
    assert tokenize("Rule 204(b)") == tokenize("227.204(b)")
    assert tokenize("Rule 204.") == ["227.204"]
    assert tokenize("Rule 204(b)(2)") == tokenize("227.204(b)(2)")
    assert tokenize("Rule 241") == ["230.241"]
    assert tokenize("17 CFR 230.241") == ["17", "cfr", "230.241"]
    assert tokenize("Rule 506") == ["rule", "506"]
    assert "227.502" not in tokenize("Regulation D Rule 502")
    assert "227.502" not in tokenize("Rule 502 of Reg. D")
    assert tokenize("77d‑1") == ["77d-1"]
    assert tokenize("204") == ["204"]
    assert tokenize("77D-1(a), FORM  C / A") == ["77d-1(a)", "77d-1", "form c/a"]
    assert tokenize("77d") == ["77d"]


def test_keyword_matches():
    chunk = chunk_sections(normalize())[0]
    chunks = [
        replace(chunk, id=key, citation=citation, heading=heading, text="body")
        for key, citation, heading in [
            ("b", "227.204(b)", "Notices"),
            ("a", "227.204(b)", "Notices"),
            ("c", "77d-1", "Funding"),
            ("d", "77d", "Other"),
            ("e", "227.205", "Promoters"),
        ]
    ]
    index = KeywordIndex(chunks)
    for query in ("", " !§?", "unrelated"):
        assert index.search(query, 3) == []
    assert index.search("Rule 204", 1) == ["a"]
    assert index.search("notices", 3) == ["a", "b"]
    assert index.search("77d", 3) == ["d"]
    assert index.search("77d 77d funding", 3) == index.search("77d funding", 3)


def test_fusion_deduplicates_before_ranking():
    assert fuse(["z", "z", "a"], ["x", "a", "x"], 3) == [
        RankedHit("a", 2, 2, 2 / 62),
        RankedHit("x", None, 1, 1 / 61),
        RankedHit("z", 1, None, 1 / 61),
    ]
    assert fuse(["z", "a"], [], 1) == [RankedHit("z", 1, None, 1 / 61)]
    assert fuse([], [], 3) == []


@pytest.mark.parametrize("name", ["RETRIEVAL_MODE", "ROUTING_PROMPT_VERSION"])
def test_unknown_mode(monkeypatch, name):
    from runpy import run_path

    from app import config

    monkeypatch.setenv(name, "typo")
    with pytest.raises(ValueError, match=name):
        run_path(config.__file__)


def test_corpus_rule_aliases_and_canonical_boost():
    chunks = chunk_sections(normalize())
    sections = {c.id: c.section_number for c in chunks}
    index = KeywordIndex(chunks)
    for number in set(sections.values()):
        if "." in number:
            assert tokenize("Rule " + number.split(".")[1]) == [number]
    assert sections[index.search("Rule 241", 1)[0]] == "230.241"
    for query in ("227.304", "227.305", "227.304 227.305"):
        plain = index.search(query, len(chunks), boost_citations=False)
        boosted = index.search(query, len(chunks))
        first = [
            next(key for key in plain if sections[key] == n) for n in query.split()
        ]
        assert boosted == [k for k in plain if k in first] + [
            k for k in plain if k not in first
        ]
    assert index.search("advertising", 10) == index.search(
        "advertising", 10, boost_citations=False
    )


def test_offline_replay_keeps_rejected_candidates():
    from evals.retrieval_diagnostics import replay

    chunks = chunk_sections(normalize())
    index = KeywordIndex(chunks)
    call = {"args": {"query": "227.304"}, "hits": [{"chunk_id": chunks[0].id}]}
    keywords, ranked = replay(index, call, 1, True)
    assert keywords == index.search("227.304", 1)
    assert len(ranked) > 1
    assert [h.chunk_id for h in ranked if h.dense_rank] == [chunks[0].id]
    assert next(h for h in ranked if h.bm25_rank == 1).chunk_id == keywords[0]
