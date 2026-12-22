from contextlib import closing
from uuid import UUID

import pytest
from langchain_core.embeddings import Embeddings
from qdrant_client import QdrantClient, models

from app.config import BATCH_SIZE
from app.ingestion.chunking import chunk_sections
from app.ingestion.pipeline import normalize
from app.vector_store import (
    CorpusMismatch,
    CorpusStatus,
    index_children,
    point_id,
    validate_corpus,
)


class Fake(Embeddings):
    def __init__(self, size=3):
        self.calls = []
        self.size = size

    def embed_documents(self, texts):
        self.calls.append(texts)
        return [[1.0, len(t) / 1000, *([0.5] * (self.size - 2))] for t in texts]

    def embed_query(self, text):
        raise AssertionError("No query or dimension probes")


def test_persistent_upsert_and_search(tmp_path):
    chunks = chunk_sections(normalize())
    for _ in range(2):
        client = QdrantClient(path=str(tmp_path))
        try:
            fake = Fake()
            assert index_children(client, "test", chunks, fake, "fake") == len(chunks)
            assert [s for batch in fake.calls for s in batch] == [
                c.embedding_text for c in chunks
            ]
            assert max(map(len, fake.calls)) == BATCH_SIZE
            assert client.count("test", exact=True).count == len(chunks)
            child = chunks[0]
            key = point_id(child.id)
            assert UUID(key).version == 5
            point = client.retrieve("test", [key], with_vectors=True)[0]
            assert len(point.vector) == 3
            assert point.payload["page_content"] == child.text
            meta = point.payload["metadata"]
            assert meta["chunk_id"] == child.id and meta["parent_id"] == child.parent_id
            assert meta["embedding_text"] == child.embedding_text
            hits = client.query_points("test", query=point.vector, limit=1).points
            assert hits[0].payload["page_content"]
            with pytest.raises(ValueError, match="dimensions"):
                index_children(client, "test", chunks, Fake(4), "fake")
        finally:
            client.close()


@pytest.mark.parametrize(
    "distance,message",
    [(models.Distance.DOT, "cosine"), (models.Distance.COSINE, "unrelated")],
)
def test_foreign_collection(distance, message):
    client = QdrantClient(":memory:")
    client.create_collection(
        "test", vectors_config=models.VectorParams(size=3, distance=distance)
    )
    fake = Fake()
    with pytest.raises(ValueError, match=message):
        index_children(client, "test", chunk_sections(normalize()), fake, "fake")
    assert not fake.calls and client.count("test").count == 0
    client.close()


@pytest.fixture
def connection_settings(monkeypatch):
    from app import config

    monkeypatch.setattr(config, "QDRANT_URL", "")
    monkeypatch.setattr(config, "QDRANT_API_KEY", None)
    monkeypatch.setattr(config, "QDRANT_PATH", "")
    return config


@pytest.mark.parametrize(
    ("url", "key"), [("", None), ("https://cluster.example:6333", "test-key")]
)
def test_server_connection(connection_settings, monkeypatch, url, key):
    from unittest.mock import patch

    from app.vector_store import connect_qdrant

    monkeypatch.setattr(connection_settings, "QDRANT_URL", url)
    monkeypatch.setattr(connection_settings, "QDRANT_API_KEY", key)
    with patch("app.vector_store.QdrantClient") as client:
        connect_qdrant()
        client.assert_called_once_with(url=url or "http://127.0.0.1:6333", api_key=key)


def test_embedded_connection(connection_settings, monkeypatch, tmp_path):
    from app.vector_store import connect_qdrant

    monkeypatch.setattr(connection_settings, "ROOT", tmp_path)
    monkeypatch.setattr(connection_settings, "QDRANT_PATH", "local")
    client = connect_qdrant()
    try:
        assert client.get_collections().collections == []
        assert (tmp_path / "local").is_dir()
    finally:
        client.close()
    monkeypatch.setattr(connection_settings, "QDRANT_URL", "http://localhost:6333")
    with pytest.raises(ValueError, match="Unset"):
        connect_qdrant()


def test_no_plaintext_api_key(connection_settings, monkeypatch):
    from app.vector_store import connect_qdrant

    monkeypatch.setattr(connection_settings, "QDRANT_API_KEY", "test-key")
    with pytest.raises(ValueError, match="HTTPS"):
        connect_qdrant()


def test_obsolete_points_stop_reindex_before_embedding():
    chunks = chunk_sections(normalize())[:3]
    fake = Fake()
    with closing(QdrantClient(":memory:")) as client:
        index_children(client, "test", chunks, fake, "fake")
        fake.calls.clear()
        with pytest.raises(CorpusMismatch, match="fresh collection"):
            index_children(client, "test", chunks[:-1], fake, "fake")
        assert not fake.calls and client.count("test").count == 3


def test_same_count_wrong_ids_and_changed_content():
    chunks = chunk_sections(normalize())[:4]
    status = CorpusStatus()
    with closing(QdrantClient(":memory:")) as client:
        index_children(client, "test", chunks[:3], Fake(), "fake")
        with pytest.raises(CorpusMismatch, match="unexpected"):
            validate_corpus(client, "test", chunks[1:], status=status)
        assert not status.ready and status.expected_points == status.indexed_points == 3
        client.set_payload("test", {"page_content": "stale"}, [point_id(chunks[0].id)])
        with pytest.raises(CorpusMismatch, match="1 outdated"):
            validate_corpus(client, "test", chunks[:3], status=status)
        assert not status.ready
        index_children(client, "test", chunks, Fake(), "fake")
        validate_corpus(client, "test", chunks, status=status)
        assert status.ready and status.indexed_points == 4
