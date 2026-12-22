from unittest.mock import Mock, patch

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from app.agent import answer_question, build_agent
from app.schemas import AskRequest, Usage
from app.state import FollowUp, Intake, Turn
from app.tracing import export_trace, trace_mode


def test_full_tracing_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACE_MODE", "full")
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert trace_mode() == "off"
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    assert trace_mode() == "full"
    monkeypatch.setenv("LANGSMITH_TRACE_MODE", "unknown")
    assert trace_mode() == "sanitized"
    monkeypatch.delenv("LANGSMITH_TRACE_MODE")
    assert trace_mode() == "sanitized"
    monkeypatch.setenv("LANGSMITH_TRACE_MODE", "full")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    assert trace_mode() == "off"


def test_sanitized_trace(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    turn = Turn(AskRequest(question="Private ad"))
    turn.searches = [("search_regulations", "Private search")]
    turn.record("memory", "Read 1 previous reviews")
    turn.record("search_regulations", "Retrieved 3 new paragraphs")
    with patch("langsmith.run_trees.get_cached_client") as client:
        send = client.return_value.create_run
        monkeypatch.setenv("LANGSMITH_TRACING", "false")
        export_trace(turn, Usage())
        assert not send.called
        monkeypatch.setenv("LANGSMITH_TRACING", "true")
        export_trace(turn, Usage())
        assert send.call_count == 3
        assert "Private" not in str(send.call_args_list)
        assert "Retrieved 3" in str(send.call_args_list)


@pytest.fixture
def full_client(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("LANGSMITH_TRACE_MODE", "full")
    monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
    monkeypatch.setenv("LANGSMITH_PROJECT", "public-demo")
    with patch("langsmith.run_trees.get_cached_client") as client:
        yield client.return_value


def test_full_project_collision_falls_back_to_sanitized(full_client, monkeypatch):
    monkeypatch.setenv("LANGSMITH_FULL_PROJECT", " PUBLIC-DEMO ")
    assert trace_mode() == "sanitized"
    model = Mock()
    model.with_structured_output.return_value.invoke.return_value = Intake(
        decision="redirect", facts="", draft=""
    )
    answer_question(AskRequest(question="Private draft"), build_agent(model, Mock()))
    assert "Private draft" not in str(full_client.method_calls)
    assert (
        full_client.create_run.call_args_list[0].kwargs["session_name"] == "public-demo"
    )


@pytest.mark.parametrize("operation", ["create_run", "update_run"])
def test_trace_failure_preserves_review(full_client, operation, caplog):
    def fail_root(**fields):
        if fields["name"] == "Reg CF review":
            raise RuntimeError("private export failure")

    getattr(full_client, operation).side_effect = fail_root
    model = Mock()
    route = model.with_structured_output.return_value.invoke
    route.return_value = Intake(decision="redirect", facts="", draft="")
    result = answer_question(AskRequest(question="Other"), build_agent(model, Mock()))
    assert result.outcome == "redirect"
    route.assert_called_once()
    assert "private export failure" not in caplog.text
    assert "RuntimeError" in caplog.text
    if operation == "create_run":
        assert full_client.create_run.call_count == 1
        full_client.update_run.assert_not_called()


@pytest.mark.parametrize("fail_export", [False, True])
def test_full_trace_redacts_nested_errors_and_preserves_exception(
    full_client, fail_export, caplog
):
    model = Mock()
    failure = ValueError("private provider details")
    model.with_structured_output.return_value.invoke.side_effect = failure
    if fail_export:
        full_client.update_run.side_effect = RuntimeError("private transport error")
    with pytest.raises(ValueError) as caught:
        answer_question(AskRequest(question="Synthetic"), build_agent(model, Mock()))
    assert caught.value is failure
    assert "private transport error" not in caplog.text
    assert "private provider details" not in str(full_client.method_calls)
    updates = [call.kwargs for call in full_client.update_run.call_args_list]
    assert {u["name"] for u in updates} >= {"Reg CF review", "LangGraph", "intake"}
    assert all(u["error"] == "Run failed" for u in updates)
    assert all(u["session_name"] == "reg-cf-evaluation" for u in updates)


def test_handled_tool_error_is_redacted_in_full_trace(full_client):
    @tool
    def search_regulations(query: str) -> str:
        """Search the regulatory corpus."""
        raise RuntimeError("private tool details")

    model = Mock()
    model.with_structured_output.return_value.invoke.side_effect = [
        Intake(decision="review", facts="", draft=""),
        FollowUp(questions=[], limitations=[]),
    ]
    model.bind_tools.return_value.invoke.return_value = AIMessage(
        content="",
        tool_calls=[{"name": "search_regulations", "args": {"query": "ad"}, "id": "1"}],
    )
    model.invoke.return_value = AIMessage(content="No evidence")
    result = answer_question(
        AskRequest(question="Synthetic"), build_agent(model, search_regulations)
    )
    assert result.outcome == "review"
    assert "private tool details" not in str(full_client.method_calls)
    updates = {
        call.kwargs["name"]: call.kwargs
        for call in full_client.update_run.call_args_list
    }
    assert updates["search_regulations"]["error"] == "Run failed"
    assert updates["Reg CF review"]["error"] is None
    assert updates["Reg CF review"]["outputs"] == result.model_dump(mode="json")
