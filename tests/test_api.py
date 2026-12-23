from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import AIMessage
from qdrant_client import QdrantClient

from app import agent, api, config
from app.agent import build_agent
from app.ingestion.pipeline import prepare
from app.retrieval import create_search_tool
from app.state import FollowUp, Intake
from app.vector_store import index_children


@pytest.fixture
def web(monkeypatch, tmp_path, request):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(config, "PROCESSED", tmp_path)
    mode = getattr(request, "param", "dense")
    monkeypatch.setattr(config, "RETRIEVAL_MODE", mode)
    paragraphs = prepare(tmp_path)

    @contextmanager
    def local_agent(status):
        store = QdrantClient(":memory:")
        try:
            embedder = Mock()
            embedder.embed_documents.side_effect = lambda texts: [
                [1.0, 0.0] if "17 CFR § 227.204" in text else [0.0, 1.0]
                for text in texts
            ]
            embedder.embed_query.return_value = [1.0, 0.0]
            index_children(store, config.COLLECTION, paragraphs, embedder, config.MODEL)
            model = Mock()
            model.with_structured_output.return_value.invoke.side_effect = [
                Intake(decision="review", draft="", facts=""),
                FollowUp(questions=[], limitations=[]),
            ]
            model.invoke.return_value = AIMessage(content="Summary")
            model.bind_tools.return_value.invoke.side_effect = [
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "search_regulations",
                            "args": {"query": "227.205"},
                            "id": "call_1",
                        }
                    ],
                ),
                AIMessage(content="See 17 CFR § 227.204."),
            ]
            yield build_agent(model, create_search_tool(store, embedder, status=status))
        finally:
            store.close()

    monkeypatch.setattr(api, "open_agent", local_agent)
    with TestClient(api.app) as client:
        yield client


def test_page_and_question(web):
    assert "Review a crowdfunding ad" in web.get("/").text
    health = web.get("/health").json()
    assert health["agent_ready"] and health["corpus_ready"]
    assert health["trace_mode"] == "off" and not health["tracing_configured"]
    assert web.get("/ready").status_code == 200
    assert health["expected_points"] == health["indexed_points"] == 507
    library = web.get("/sections").json()
    assert len(library) == 25
    assert any(s["citation"] == "17 CFR § 230.241" for s in library)
    assert "/ask" in web.get("/openapi.json").json()["paths"]
    response = web.post("/ask", json={"question": "What may I advertise?", "k": 2})
    assert response.status_code == 200
    data = response.json()
    assert data["findings"] == "See 17 CFR § 227.204."
    assert data["used_retrieval"]
    assert len(data["sources"]) == 2
    assert all(
        s["url"].endswith("section-227.204") and s["preview"] for s in data["sources"]
    )
    assert [s["node"] for s in data["trace"]] == [
        "memory",
        "orchestrator",
        "search_regulations",
        "expert",
        "clarifier",
        "orchestrator",
        "memory",
    ]
    assert "httponly" in response.headers["set-cookie"].lower()
    assert web.delete("/session").status_code == 204
    assert "review" not in web.cookies
    stale = web.post(
        "/ask", headers={"X-Review-Continuation": "true"}, json={"question": "Yes"}
    )
    assert stale.status_code == 409


@pytest.mark.parametrize(
    ("mode", "notice"),
    [
        ("full", "Full LangSmith tracing is on."),
        ("sanitized", "LangSmith records a sanitized summary"),
        ("off", "LangSmith isn’t recording reviews"),
    ],
)
def test_startup_status_on_refresh(web, monkeypatch, mode, notice):
    monkeypatch.setattr(api, "trace_mode", lambda: mode)
    for _ in range(2):
        page = web.get("/")
        assert page.headers["cache-control"] == "no-store"
        assert notice in page.text
        assert '<p id="status" role="status"></p>' in page.text
        assert "fetch('/health'" not in page.text
        assert "Could not reach the review service" not in page.text


def test_validation_and_sanitized_error(web, monkeypatch):
    for body in (
        {"question": "  "},
        {"question": "test", "k": 11},
        {"question": "a" * 4001},
    ):
        assert web.post("/ask", json=body).status_code == 422
    monkeypatch.setattr(
        api, "answer_question", Mock(side_effect=RuntimeError("private detail"))
    )
    response = web.post("/ask", json={"question": "test"})
    assert response.status_code == 502
    assert "private detail" not in response.text


def test_page_without_credentials(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(api.app) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert (
            "The review service is temporarily unavailable."
            in page.text.split("<script>")[0]
        )
        assert not client.get("/health").json()["agent_ready"]
        assert client.post("/ask", json={"question": "test"}).status_code == 503


def test_incomplete_index_blocks_reviews(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setattr(config, "PROCESSED", tmp_path)
    chunks = prepare(tmp_path)
    store = QdrantClient(":memory:")
    embedder = DeterministicFakeEmbedding(size=8)
    index_children(store, config.COLLECTION, chunks[:32], embedder, config.MODEL)
    monkeypatch.setattr(agent, "connect_qdrant", lambda: store)
    monkeypatch.setattr(agent, "create_embeddings", lambda: embedder)
    with TestClient(api.app) as client:
        health = client.get("/health").json()
        assert not health["agent_ready"] and not health["corpus_ready"]
        assert client.get("/ready").status_code == 503
        assert health["expected_points"] == 507
        assert health["indexed_points"] == 32
        assert "475 missing" in health["detail"]
        assert client.post("/ask", json={"question": "test"}).status_code == 503
        assert client.get("/health").json() == health


def test_paused_and_limited_requests_do_not_call_agent(web, monkeypatch):
    limits = api.app.state.limits
    answer = Mock()
    monkeypatch.setattr(api, "answer_question", answer)
    limits.enabled = False
    assert web.get("/ready").status_code == 200
    assert not web.get("/health").json()["reviews_enabled"]
    assert "Reviews are paused." in web.get("/").text.split("<script>")[0]
    assert web.post("/ask", json={"question": "test"}).status_code == 503
    limits.enabled = limits.active = True
    assert web.post("/ask", json={"question": "test", "k": 4}).status_code == 422
    limits.daily = 1
    with limits.admit("first", 3):
        pass
    assert web.post("/ask", json={"question": "test"}).status_code == 429
    answer.assert_not_called()


def test_public_cookie_and_untrusted_host(web, monkeypatch):
    assert web.get("/", headers={"Host": "unknown.example"}).status_code == 400
    monkeypatch.setenv("RENDER", "true")
    response = web.post("/ask", json={"question": "test"})
    assert "secure" in response.headers["set-cookie"].lower()


@pytest.mark.parametrize("web", ["hybrid"], indirect=True)
def test_hybrid_api_scores(web):
    response = web.post("/ask", json={"question": "Review paid promotion."})
    assert response.status_code == 200
    sources = response.json()["sources"]
    assert len(sources) == 3
    assert all(s["rrf_score"] > 0 for s in sources)
    assert any(s["score"] is None and s["bm25_rank"] == 1 for s in sources)
    assert any(s["score"] == 1 and s["dense_rank"] == 1 for s in sources)
