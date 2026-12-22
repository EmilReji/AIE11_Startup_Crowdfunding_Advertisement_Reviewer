"""Offline fixtures only. Never use real credentials, searches or judge calls."""

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.config import PROCESSED
from app.schemas import Source
from evals import capture, generate, judge, score
from evals.__main__ import parser
from evals.data import (
    SEEDS,
    Case,
    Prices,
    append,
    digest,
    load_cases,
    read,
    rows,
    write,
)


@pytest.mark.parametrize("command", [["generate"], ["capture", "a"], ["judge", "a"]])
def test_live_opt_in(command):
    with pytest.raises(SystemExit):
        parser().parse_args(command)


def test_case_review(tmp_path, monkeypatch):
    corpus = read(PROCESSED / "sections.json")
    path = tmp_path / "cases.jsonl"
    monkeypatch.setattr(generate, "CASES", path)
    monkeypatch.setattr(
        generate,
        "candidates",
        lambda *_: [
            {**rows(SEEDS)[0], "id": f"Y{i:02}", "input": f"Fixture {i}"}
            for i in range(1, 11)
        ],
    )
    generate.generate(corpus, "fixture")
    with pytest.raises(ValueError, match="review"):
        load_cases(path, corpus)
    reviewed = tmp_path / "reviewed.jsonl"
    for row in rows(path):
        append(reviewed, {**row, "reviewed": True})
    assert len(load_cases(reviewed, corpus)) == 30
    with pytest.raises(ValueError, match="Preserving"):
        generate.generate(corpus, "fixture")


@pytest.fixture
def example():
    case = Case(
        id="Y99",
        input="Fixture",
        route="review",
        tag="fixture",
        expected_output="Reference",
        sections=["cfr:17:227.204", "cfr:17:227.206"],
    )
    hit = {"chunk_id": "cfr:17:227.204:a:1", "score": 0.7}
    record = {
        "id": case.id,
        "setup": [],
        "seconds": 1.2,
        "calls": [
            {
                "name": score.LOCAL,
                "args": {"query": "test"},
                "result": "Evidence",
                "hits": [hit],
            }
        ],
        "executed": [[score.LOCAL, "test"]],
        "context": ["Evidence"],
        "response": {
            "outcome": "review",
            "answer": "Sample",
            "findings": "17 CFR § 227.204(a)(1)",
            "trace": [
                {"node": "memory", "detail": "Read 0 previous reviews"},
                {"node": "expert"},
                {"node": "memory"},
            ],
            "usage": {
                "request_id": "sample",
                "input_tokens": 10,
                "output_tokens": 5,
                "web_searches": 0,
            },
            "sources": [hit],
        },
    }
    return case, record


def test_source_levels_path_and_agreement(example):
    c, r = example
    grade = {"pass": True, "capture": digest([c.model_dump(), r])}
    s = score.metrics(c, r, grade, "citation_support")
    assert s["coverage"] == 0.5 and s["any_hit"] and not s["complete"]
    assert s["path"] and s["custom"] and not s["cited"]
    labels = {c.id: {"human_pass": False, "trace_read": True, "mode": "omission"}}
    report = score.summarize([s], labels)
    assert report["false_passes"] == 1 and report["agreement"]["mean"] == 0
    assert report["modes"]["omission"]["count"] == 1
    r["response"]["findings"] = "15 USC § 77d-1"
    assert not score.metrics(c, r, None, "citation_support")["custom"]
    with pytest.raises(ValueError, match="stale"):
        score.metrics(c, r, grade, None)
    r["executed"].insert(0, [score.WEB, "topic"])
    assert not score.path_ok(c, r)


def test_boundaries_and_errors(example):
    c, r = example
    c.route = "refuse"
    c.sections = []
    r.update(calls=[], executed=[])
    reply = r["response"]
    reply.update(
        outcome="refuse",
        used_retrieval=False,
        sources=[],
        answer=score.BOUNDARIES["refuse"],
    )
    reply["trace"] = reply["trace"][:2]
    s = score.metrics(c, r, None, "citation_support")
    assert s["answer"] and s["refused"] and s["coverage"] is None
    reply["answer"] = "wrong"
    assert not score.metrics(c, r, None, None)["answer"]
    s = score.metrics(c, {"error": "Timeout", "seconds": 5}, None, None)
    assert not s["answer"] and not s["refused"] and s["usd"] is None


def test_capture_and_price(example):
    _, r = example
    source = Source(
        chunk_id="cfr:17:227.204:a",
        section="section",
        citation="citation",
        heading="heading",
        url="test",
        score=0.7,
        preview="short",
    )
    turn = SimpleNamespace(
        messages=[
            AIMessage(
                content="",
                tool_calls=[
                    {"name": score.LOCAL, "args": {"query": "test"}, "id": "1"}
                ],
            ),
            ToolMessage(content="complete parent", tool_call_id="1", artifact=[source]),
        ],
        searches=r["executed"],
        intake=None,
    )
    assert capture.evidence(turn)["context"] == ["complete parent"]
    rates = Prices(
        as_of="fixture",
        source="fixture",
        chat_model="a",
        embedding_model="b",
        input_per_million=1,
        output_per_million=2,
        embedding_per_million=1,
        per_web_search=0,
    )
    assert score.cost(r, rates, lambda _: [1, 2]) == pytest.approx(22e-6)


def test_deepeval_interfaces_mocked(example, monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    pytest.importorskip("deepeval")
    from deepeval.metrics import GEval
    from deepeval.synthesizer import Synthesizer

    c, r = example

    def fake_measure(self, tc):
        assert tc.retrieval_context == ["Evidence"]
        self.score = 0.9
        self.reason = "fixture"

    monkeypatch.setattr(GEval, "measure", fake_measure)
    monkeypatch.setattr(
        Synthesizer,
        "generate_goldens_from_contexts",
        lambda self, **kwargs: [
            SimpleNamespace(input="Fixture", expected_output="Example")
        ],
    )
    monkeypatch.setattr(generate, "RUNS", tmp_path)
    assert (
        next(generate.candidates(read(PROCESSED / "sections.json"), "gpt-4.1-mini"))[
            "id"
        ]
        == "Y01"
    )
    assert judge.grade(c, r, "gpt-4.1-mini")["pass"]


def test_saved_workflow(example, tmp_path, monkeypatch, capsys):
    c, r = example
    monkeypatch.setattr(
        judge, "grade", lambda *args: {"pass": True, "score": 1, "reason": "fixture"}
    )
    import tiktoken

    monkeypatch.setattr(
        tiktoken,
        "encoding_for_model",
        lambda _: SimpleNamespace(encode_ordinary=lambda x: [1]),
    )
    prices = tmp_path / "prices.json"
    write(
        prices,
        {
            "as_of": "fixture",
            "source": "fixture",
            "chat_model": "a",
            "embedding_model": "b",
            "input_per_million": 1,
            "output_per_million": 1,
            "embedding_per_million": 1,
            "per_web_search": 0,
        },
    )
    dirs = [tmp_path / "baseline", tmp_path / "variant"]
    for d in dirs:
        d.mkdir()
        write(
            d / "manifest.json",
            {
                "dataset": "test",
                "corpus": "test",
                "k": 3,
                "web": False,
                "chat_model": "a",
                "embedding_model": "b",
            },
        )
        records = {c.id: r}
        capture.worksheet(d, [c], records)
        judge.judge(d, [c], records, "fixture")
        judge.judge(d, [c], records, "fixture")
        assert len(rows(d / "judgments.jsonl")) == 1
        score.score(d, [c], records, "required_citations", prices)
        r["seconds"] += 1
    score.compare(dirs)
    assert "Y99 seconds" in capsys.readouterr().out
