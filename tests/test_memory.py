import json
from unittest.mock import Mock

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app import memory
from app.agent import answer_question, build_agent
from app.schemas import AskRequest
from app.state import FollowUp, Intake


def test_thread_lifecycle(monkeypatch):
    seen = []
    model = Mock()

    def respond(messages):
        if model.with_structured_output.call_args.args[0] is Intake:
            data = json.loads(messages[1].content)
            if data["request"] == "fail":
                raise RuntimeError("sensitive error")
            seen.append(data["history"])
            return Intake(decision="review", facts="", draft="")
        return FollowUp(questions=["Filed?"], limitations=[])

    model.with_structured_output.return_value.invoke.side_effect = respond

    def expert(messages):
        if isinstance(messages[-1], ToolMessage):
            return AIMessage(content="No evidence")
        return AIMessage(
            content="",
            tool_calls=[
                {"name": "search_regulations", "args": {"query": "ad"}, "id": "test"}
            ],
        )

    model.bind_tools.return_value.invoke.side_effect = expert
    search = Mock()
    search.name = "search_regulations"
    search.invoke.return_value = ToolMessage(
        content="none", tool_call_id="test", artifact=[]
    )
    graph = build_agent(model, search)
    sessions = memory.Sessions(graph.checkpointer)

    def submit(key, text):
        with sessions.acquire(key) as cookie:
            thread = memory.checkpoint_id(cookie)
            assert thread != cookie
            response = answer_question(AskRequest(question=text), graph, thread)
            assert not response.sources
            assert (
                "turn"
                not in graph.get_state({"configurable": {"thread_id": thread}}).values
            )
            return cookie

    first = submit("untrusted", "my ad")
    assert first != "untrusted"
    with pytest.raises(RuntimeError, match="sensitive error"):
        submit(first, "fail")
    assert "sensitive error" not in repr(graph.checkpointer.writes)
    assert submit(first, "follow up") == first
    assert seen[-1][0]["question"] == "my ad"
    assert seen[-1][0]["questions"] == ["Filed?"]
    other = submit(None, "separate")
    assert not seen[-1]
    for i in range(6):
        submit(first, str(i))
    assert len(seen[-1]) == memory.HISTORY_LIMIT
    first_config = {"configurable": {"thread_id": memory.checkpoint_id(first)}}
    assert len(list(graph.get_state_history(first_config))) == 1
    with sessions.acquire(first):
        with pytest.raises(memory.SessionBusy):
            submit(first, "concurrent")
        with pytest.raises(memory.SessionBusy):
            sessions.reset(first)
    sessions.reset(first)
    assert not graph.checkpointer.get(first_config)
    assert submit(first, "fresh") != first and not seen[-1]
    monkeypatch.setattr(memory, "monotonic", lambda: float("inf"))
    sessions.expire()
    assert not sessions.expires
    assert not graph.checkpointer.get(
        {"configurable": {"thread_id": memory.checkpoint_id(other)}}
    )
