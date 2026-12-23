import json
from contextlib import closing
from dataclasses import asdict
from unittest.mock import patch

import httpx
import pytest
from langchain_core.embeddings import Embeddings
from langchain_openai import ChatOpenAI
from langsmith.run_trees import RunTree
from qdrant_client import QdrantClient

from app import agent, config, orchestrator
from app.ingestion.chunking import chunk_sections
from app.ingestion.pipeline import normalize
from app.retrieval import create_search_tool
from app.schemas import AskRequest
from app.state import Intake
from app.vector_store import index_children, point_payload


class TestEmbeddings(Embeddings):
    queries: list[str]

    def embed_documents(self, texts):
        return [[1.0, 0.0] if "227.204(b)(2)" in text else [0.0, 1.0] for text in texts]

    def embed_query(self, text):
        self.queries.append(text)
        return [1.0, 0.0]


@pytest.fixture
def index(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROCESSED", tmp_path)
    embedder = TestEmbeddings()
    embedder.queries = []
    section = next(s for s in normalize() if s.section_number == "227.204")
    (tmp_path / "sections.json").write_text(
        json.dumps({section.id: asdict(section)}), encoding="utf-8"
    )
    with closing(QdrantClient(":memory:")) as client:
        index_children(
            client,
            config.COLLECTION,
            chunk_sections([section]),
            embedder,
            config.MODEL,
        )
        yield client, embedder, section


def test_search_expands_parent_once(index):
    client, embedder, section = index
    search = create_search_tool(client, embedder)
    result = search.invoke({"query": "advertising"})
    assert "17 CFR § 227.204(b)(2)" in result
    assert result.count(section.text) == 1
    assert "Instruction to paragraph (a)." in result
    assert embedder.queries == ["advertising"]
    assert client.count(config.COLLECTION).count == len(section.paragraphs)
    with pytest.raises(ValueError, match="different embedding model"):
        create_search_tool(client, embedder, model="different")


def test_missing_index_stays_missing(index):
    client, embedder, _ = index
    with pytest.raises(ValueError, match="Missing collection"):
        create_search_tool(client, embedder, collection="missing")
    assert not client.collection_exists("missing")
    assert not embedder.queries


@pytest.mark.parametrize(
    ("rounds", "mode"), [(1, "off"), (2, "sanitized"), (1, "full")]
)
def test_agent_cli_uses_only_search(index, monkeypatch, capsys, rounds, mode):
    posted = []
    monkeypatch.setattr(RunTree, "post", lambda self, **kwargs: posted.append(self))
    monkeypatch.setattr(RunTree, "patch", lambda self, **kwargs: None)
    if mode != "off":
        monkeypatch.setenv("LANGSMITH_ENDPOINT", "http://127.0.0.1:1")
        monkeypatch.setenv("LANGSMITH_API_KEY", "fake")
        monkeypatch.setenv("LANGSMITH_PROJECT", "public-project")
        monkeypatch.setenv("LANGSMITH_FULL_PROJECT", "test-project")
        monkeypatch.setenv("LANGSMITH_TRACING", "true")
        monkeypatch.setenv("LANGSMITH_TRACE_MODE", mode)
    client, embedder, section = index
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    requests = []
    # Distinct queries with the same keywords exercise the no-new-sources stop.
    queries = ["issuer advertising", "advertising issuer"]

    def respond(request):
        body = json.loads(request.content)
        turn = len(requests) - 1
        requests.append(body)
        message = {"role": "assistant", "content": "See 17 CFR § 227.204(b)(2)."}
        if turn == -1:
            message["content"] = json.dumps(
                {"decision": "review", "draft": "", "facts": ""}
            )
        elif turn == rounds + 1:
            assert section.text not in str(body)
            message["content"] = "Plain summary"
        elif turn == rounds + 2:
            message["content"] = json.dumps(
                {"questions": ["Filed?"], "limitations": []}
            )
        else:
            assert [t["function"]["name"] for t in body.get("tools", [])] == (
                ["search_regulations"] if turn < 2 else []
            )
            if turn == 0:
                assert body["tool_choice"]["function"]["name"] == "search_regulations"
            else:
                assert body["messages"][-1]["role"] == "tool"
                assert (
                    sum(
                        m["content"].count(section.text)
                        for m in body["messages"]
                        if m["role"] == "tool"
                    )
                    == 1
                )
        if 0 <= turn < rounds:
            message["content"] = None
            message["tool_calls"] = [
                {
                    "id": f"call_{turn}",
                    "type": "function",
                    "function": {
                        "name": "search_regulations",
                        "arguments": json.dumps({"query": queries[turn]}),
                    },
                }
            ]
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": message,
                        "finish_reason": "tool_calls" if 0 <= turn < rounds else "stop",
                    }
                ],
            },
        )

    monkeypatch.setattr(agent, "connect_qdrant", lambda: client)
    monkeypatch.setattr(agent, "create_embeddings", lambda: embedder)
    monkeypatch.setattr("sys.argv", ["app.agent", "What can a notice include?"])
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        chat = ChatOpenAI(
            model="gpt-5.4-mini", api_key="fake", http_client=http, max_retries=0
        )
        with (
            patch("langsmith.run_trees.get_cached_client"),
            patch.object(agent, "ChatOpenAI", return_value=chat),
        ):
            agent.main()
    output = capsys.readouterr().out
    assert "See 17 CFR § 227.204(b)(2)." in output
    assert output.count(section.source_url) == 1
    assert embedder.queries == queries[:rounds]
    assert len(requests) == rounds + 4
    if mode == "off":
        assert not posted
    elif mode == "sanitized":
        assert len(posted) == 1
        assert "question" not in posted[0].inputs
    else:
        (root,) = [r for r in posted if not r.parent_run_id]
        assert root.name == "Reg CF review"
        assert root.inputs["question"] == "What can a notice include?"
        assert root.outputs["usage"]["request_id"] == str(root.id)
        assert all(
            r.trace_id == root.id and r.session_name == "test-project" for r in posted
        )
        assert len([r for r in posted if r.run_type == "llm"]) == len(requests)
        (tool,) = [r for r in posted if r.run_type == "tool"]
        assert tool.name == "search_regulations"
        assert tool.inputs["query"] == queries[0]
        assert tool.outputs
    assert (
        output.index("Plain summary")
        < output.index("See 17 CFR")
        < output.index("Filed?")
    )


def test_ungrounded_answer_rejected(index):
    from unittest.mock import Mock

    from langchain_core.messages import AIMessage

    client, embedder, _ = index
    model = Mock()
    model.with_structured_output.return_value.invoke.return_value = Intake(
        decision="review", draft="", facts=""
    )
    model.bind_tools.return_value.invoke.return_value = AIMessage(
        content="Unsupported answer"
    )
    graph = agent.build_agent(model, create_search_tool(client, embedder))
    with pytest.raises(ValueError, match="skipped the required search"):
        agent.answer_question(AskRequest(question="Can I advertise?"), graph)
    assert not embedder.queries


@pytest.mark.parametrize("decision", ["redirect", "jurisdiction", "refuse"])
@pytest.mark.parametrize("version", ["baseline", "expanded"])
def test_boundary_before_research(index, decision, version, monkeypatch):
    monkeypatch.setattr(config, "ROUTING_PROMPT_VERSION", version)
    from unittest.mock import Mock

    client, embedder, _ = index
    model = Mock()
    model.with_structured_output.return_value.invoke.return_value = Intake(
        decision=decision, draft="", facts=""
    )
    graph = agent.build_agent(model, create_search_tool(client, embedder))
    answer = agent.answer_question(AskRequest(question="Boundary"), graph)
    messages = model.with_structured_output.return_value.invoke.call_args.args[0]
    instruction = (
        orchestrator.ROUTING if version == "baseline" else orchestrator.EXPANDED_ROUTING
    )
    assert messages[0].content == orchestrator.SAFETY + "\n" + instruction
    assert answer.answer == orchestrator.BOUNDARIES[decision]
    assert answer.outcome == decision
    assert not answer.used_retrieval and not answer.sources and not embedder.queries
    model.bind_tools.assert_not_called()


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
def test_search_depth_and_index_reuse(index, mode, monkeypatch):
    from app.hybrid_retrieval import KeywordIndex

    client, embedder, section = index
    monkeypatch.setattr(config, "RETRIEVAL_MODE", mode)
    with (
        patch("app.retrieval.KeywordIndex", wraps=KeywordIndex) as build,
        patch.object(client, "query_points", wraps=client.query_points) as query,
    ):
        search = create_search_tool(client, embedder)
        for k in (1, 3, 10):
            result = search.invoke(
                {
                    "name": search.name,
                    "type": "tool_call",
                    "args": {"query": "227.204(b)(2)"},
                    "id": "call",
                },
                config={"configurable": {"k": k, "seen_sections": [section.citation]}},
            )
            assert query.call_args.kwargs["limit"] == (10 if mode == "hybrid" else k)
            assert section.text not in result.content
            assert len(result.artifact) == min(k, len(section.paragraphs))
            first = result.artifact[0]
            assert first.score == 1
            assert first.citation.endswith("227.204(b)(2)")
            assert (first.rrf_score is not None) == (mode == "hybrid")
        assert build.call_count == int(mode == "hybrid")
        assert embedder.queries == ["227.204(b)(2)"] * 3


def test_keyword_only_and_bad_payload(index, monkeypatch):
    client, embedder, section = index
    monkeypatch.setattr(config, "RETRIEVAL_MODE", "hybrid")
    search = create_search_tool(client, embedder)
    with patch.object(client, "query_points") as query:
        query.return_value.points = []
        result = search.invoke(
            {
                "name": search.name,
                "type": "tool_call",
                "args": {"query": "227.204(b)(2)"},
                "id": "call",
            },
            config={"configurable": {"k": 1}},
        )
        (hit,) = result.artifact
        assert hit.score is hit.dense_rank is None
        assert hit.bm25_rank == 1 and hit.rrf_score == 1 / 61
        assert hit.model_dump(mode="json")["score"] is None
        assert hit.preview.rstrip("…") in section.text
        assert result.content.count(section.text) == 1
        assert (
            search.invoke({"query": "xyzzy"})
            == "The search returned no indexed passages."
        )
        query.side_effect = RuntimeError("offline")
        with pytest.raises(RuntimeError, match="offline"):
            search.invoke({"query": "227.204"})
    point = client.query_points(config.COLLECTION, query=[1.0, 0.0], limit=1).points[0]
    client.set_payload(config.COLLECTION, {"page_content": section.text}, [point.id])
    with pytest.raises(ValueError, match="does not match"):
        search.invoke({"query": "227.204"})


@pytest.mark.parametrize("mode", ["dense", "hybrid"])
def test_rejects_valid_payload_on_wrong_point(index, monkeypatch, mode):
    client, embedder, section = index
    monkeypatch.setattr(config, "RETRIEVAL_MODE", mode)
    search = create_search_tool(client, embedder)
    point = client.query_points(config.COLLECTION, query=[1.0, 0.0], limit=1).points[0]
    other = next(
        c
        for c in chunk_sections([section])
        if c.id != point.payload["metadata"]["chunk_id"]
    )
    client.overwrite_payload(config.COLLECTION, point_payload(other), [point.id])
    with pytest.raises(ValueError, match="does not match"):
        search.invoke({"query": "227.204"})
