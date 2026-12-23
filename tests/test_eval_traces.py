"""Real graph callbacks with in-memory models, tools and LangSmith transport."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agent import build_agent
from app.schemas import Source
from app.state import FollowUp, Intake
from evals import capture, verify
from evals.data import Case, keyed, read, write
from evals.traces import revision


@tool(response_format="content_and_artifact")
def search_regulations(query: str):
    """Search the test corpus."""
    return "full text", [
        Source(
            chunk_id="cfr:17:227.204:a",
            section="section",
            citation="citation",
            heading="heading",
            url="fixture",
            score=0.7,
            preview="short",
        )
    ]


def graph():
    chat = FakeMessagesListChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "tool1",
                        "name": "search_regulations",
                        "args": {"query": "draft"},
                    }
                ],
            ),
            AIMessage(
                content="Finding",
                usage_metadata={
                    "input_tokens": 5,
                    "output_tokens": 2,
                    "total_tokens": 7,
                },
                response_metadata={"headers": {"Authorization": "secret header"}},
            ),
            AIMessage(content="Plain explanation"),
        ]
    )
    model = Mock()
    model.bind_tools.return_value = chat
    model.invoke = chat.invoke
    model.with_structured_output.return_value.invoke.side_effect = [
        Intake(decision="review", draft="draft", facts=""),
        FollowUp(questions=[], limitations=[]),
    ] * 2
    return build_agent(model, search_regulations)


@pytest.fixture
def case():
    return Case(
        id="Y99",
        input="What about this draft?",
        setup=["first draft"],
        sections=["cfr:17:227.204"],
        tag="fixture",
        route="review",
        expected_output="Reference",
    )


def test_saved_spans_and_verification(monkeypatch, case, tmp_path):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    monkeypatch.setenv("LANGSMITH_TRACE_MODE", "full")
    monkeypatch.setattr(capture, "open_agent", lambda: nullcontext(graph()))
    with patch("langsmith.run_trees.get_cached_client") as cached:
        client = cached.return_value
        capture.capture(tmp_path, [case], {})
        started = {
            call.kwargs["id"]: call.kwargs for call in client.create_run.call_args_list
        }
        updates = [
            {
                **started[call.kwargs["run_id"]],
                **{
                    k: v
                    for k, v in call.kwargs.items()
                    if v is not None or k == "parent_run_id"
                },
            }
            for call in client.update_run.call_args_list
        ]
        client.get_run_url.return_value = "https://example.org/private"
        client.read_project.return_value.id = "project"

        def lookup(*, trace_id, project_id):
            assert project_id == "project"
            return [
                SimpleNamespace(**r) for r in updates if str(r["trace_id"]) == trace_id
            ]

        client.list_runs.side_effect = lookup
        assert verify.verify(tmp_path), read(tmp_path / "trace_verification.json")
        assert client.list_runs.call_count == 2
        turns = read(tmp_path / "traces/Y99.json")["turns"]
        assert [t["target"] for t in turns] == [False, True]
        spans = turns[1]["spans"]
        llms = [s for s in spans if s["kind"] == "llm"]
        assert len(llms) == 3 and llms[1]["tokens"][0]["total_tokens"] == 7
        assert llms[1]["prompts"][0][-1]["content"] == "full text"
        assert "secret header" not in str(turns)
        assert any(s["kind"] == "tool" and s["output"] == "full text" for s in spans)
        md = (tmp_path / "reports/Y99.md").read_text()
        assert (
            "Setup 1" in md
            and "Plain explanation" in md
            and "https://example.org/private" in md
        )
        assert read(tmp_path / "manifest.json")["git"] == revision()
        assert len(keyed(tmp_path / "captures.jsonl")) == 1
        updates[:] = [r for r in updates if r["run_type"] != "tool"]
        monkeypatch.setattr(verify, "sleep", lambda _: None)
        assert not verify.verify(tmp_path)
        assert (
            read(tmp_path / "trace_verification.json")["checks"][0]["status"]
            == "incomplete"
        )
        client.list_runs.side_effect = lambda **kw: []
        assert not verify.verify(tmp_path)
        assert (
            read(tmp_path / "trace_verification.json")["checks"][0]["status"]
            == "missing"
        )


def test_failure_preserves_partial_data(tmp_path, case):
    model = Mock()
    model.with_structured_output.return_value.invoke.side_effect = RuntimeError(
        "private details"
    )
    result = capture.scenario(
        build_agent(model, search_regulations),
        case.model_copy(update={"setup": []}),
        tmp_path,
    )
    assert result["error"] == "RuntimeError"
    assert result["trace"][0]["node"] == "memory"
    assert "private details" not in (tmp_path / "traces/Y99.json").read_text()
    capture.worksheet(tmp_path, [case], {case.id: result})
    assert (
        read(tmp_path / "review.json")[case.id]["request_id"]
        == result["usage"]["request_id"]
    )
    write(tmp_path / "manifest.json", {"project": "private"})
    write(tmp_path / "cases.json", [case.model_dump()])
    with patch(
        "langsmith.run_trees.get_cached_client",
        side_effect=RuntimeError("private details"),
    ):
        assert not verify.verify(tmp_path)
    assert "private details" not in (tmp_path / "trace_verification.json").read_text()
    assert "RuntimeError" in (tmp_path / "reports/Y99.md").read_text()


@pytest.mark.parametrize("dirty", [True, False])
def test_resume_keeps_initial_dirty_flag(monkeypatch, tmp_path, case, dirty):
    monkeypatch.setattr(capture, "trace_mode", lambda: "full")
    monkeypatch.setattr(capture, "revision", lambda: {"commit": "abc", "dirty": dirty})
    monkeypatch.setattr(capture, "open_agent", lambda: nullcontext(graph()))
    capture.capture(tmp_path, [case], {})
    monkeypatch.setattr(
        capture, "revision", lambda: {"commit": "abc", "dirty": not dirty}
    )
    monkeypatch.setattr(
        capture, "open_agent", Mock(side_effect=AssertionError("replay"))
    )
    capture.capture(tmp_path, [case], {})
    assert read(tmp_path / "manifest.json")["git"] == {"commit": "abc", "dirty": dirty}
    with pytest.raises(ValueError, match="Configuration changed"):
        capture.capture(tmp_path, [case], {"different": "corpus"})
    monkeypatch.setattr(capture, "revision", lambda: {"commit": "def", "dirty": dirty})
    with pytest.raises(ValueError, match="Configuration changed"):
        capture.capture(tmp_path, [case], {})


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
@pytest.mark.parametrize("prompt", ["baseline", "expanded"])
def test_experiment_manifest(monkeypatch, tmp_path, mode, prompt):
    monkeypatch.setattr(capture, "trace_mode", lambda: "full")
    monkeypatch.setattr(capture.config, "RETRIEVAL_MODE", mode)
    monkeypatch.setattr(capture.config, "ROUTING_PROMPT_VERSION", prompt)
    capture.capture(tmp_path, [], {})
    manifest = read(tmp_path / "manifest.json")
    assert manifest["retrieval_mode"] == mode
    assert manifest["routing_prompt_version"] == prompt
    assert manifest["k"] == 3
    if mode == "hybrid":
        assert manifest["hybrid"] == {
            "dense_depth": 10,
            "bm25_depth": 10,
            "rrf_k": 60,
            "tokenizer_version": 2,
            "citation_boost": "best_paragraph_per_named_section",
        }
    else:
        assert manifest["hybrid"] is None
    for field, value in [
        ("RETRIEVAL_MODE", "hybrid" if mode == "dense" else "dense"),
        ("ROUTING_PROMPT_VERSION", "expanded" if prompt == "baseline" else "baseline"),
    ]:
        with monkeypatch.context() as patcher:
            patcher.setattr(capture.config, field, value)
            with pytest.raises(ValueError, match="Configuration changed"):
                capture.capture(tmp_path, [], {})


def test_score_labels():
    from evals.reports import passage_label

    assert passage_label({"citation": "A", "score": 0.75}) == "A · 0.7500"
    assert (
        passage_label(
            {"citation": "B", "score": None, "bm25_rank": 1, "rrf_score": 1 / 61}
        )
        == "B · RRF 0.016393 · BM25 #1"
    )
