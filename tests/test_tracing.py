from unittest.mock import patch

from app.schemas import AskRequest, Usage
from app.state import Turn
from app.tracing import export_trace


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
