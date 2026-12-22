from dataclasses import dataclass
from itertools import batched
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from langchain_core.embeddings import Embeddings
from qdrant_client import QdrantClient, models

from . import config
from .config import BATCH_SIZE
from .models import LegalChunk


def connect_qdrant() -> QdrantClient:
    """Open exactly one configured store. Never fall back on connection failure."""
    if config.QDRANT_PATH:
        if config.QDRANT_URL or config.QDRANT_API_KEY:
            raise ValueError(
                "Unset QDRANT_URL and QDRANT_API_KEY when using QDRANT_PATH"
            )
        return QdrantClient(path=str(config.ROOT / config.QDRANT_PATH))

    url = config.QDRANT_URL or config.DEFAULT_QDRANT_URL
    endpoint = urlsplit(url)
    if (
        endpoint.scheme not in {"http", "https"}
        or not endpoint.hostname
        or endpoint.username is not None
    ):
        raise ValueError("Use an HTTP(S) QDRANT_URL without embedded credentials")
    if config.QDRANT_API_KEY and endpoint.scheme != "https":
        raise ValueError("Use HTTPS when providing QDRANT_API_KEY")
    return QdrantClient(url=url, api_key=config.QDRANT_API_KEY)


def point_id(chunk_id: str) -> str:
    return str(uuid5(NAMESPACE_URL, "regulation-crowdfunding/" + chunk_id))


def collection_metadata(model: str) -> dict[str, str]:
    return {"application": "regulation-crowdfunding-rag", "embedding_model": model}


def validate_collection(
    client: QdrantClient, collection: str, model: str
) -> models.VectorParams:
    """Require the same collection schema and embedding model for reads and writes."""
    owner = collection_metadata(model)
    config = client.get_collection(collection).config
    vectors = config.params.vectors
    if (
        not isinstance(vectors, models.VectorParams)
        or vectors.distance != models.Distance.COSINE
        or vectors.multivector_config
    ):
        raise ValueError(f"{collection}: expected a single unnamed cosine vector")
    if config.metadata != owner:
        raise ValueError(
            f"{collection}: unrelated collection or different embedding model"
        )
    return vectors


@dataclass
class CorpusStatus:
    expected_points: int | None = None
    indexed_points: int | None = None
    ready: bool = False


class CorpusMismatch(ValueError):
    """Safe to report without exposing stored content or connection details."""


def point_payload(chunk: LegalChunk) -> dict:
    document = chunk.as_document()
    return {"page_content": document.page_content, "metadata": document.metadata}


def validate_corpus(
    client: QdrantClient,
    collection: str,
    chunks: list[LegalChunk],
    *,
    status: CorpusStatus | None = None,
    before_upsert: bool = False,
) -> None:
    """Before a full write allow missing or changed points, never obsolete IDs."""
    expected = {point_id(chunk.id): chunk for chunk in chunks}
    if not expected or len(expected) != len(chunks):
        raise ValueError("Expected nonempty, unique children")
    if status is not None:
        status.expected_points = len(expected)
        status.ready = False
        status.indexed_points = None
    offset = None
    indexed = 0
    extra = changed = 0
    while True:
        points, offset = client.scroll(
            collection,
            limit=128,
            offset=offset,
            with_payload=not before_upsert,
            with_vectors=False,
        )
        indexed += len(points)
        for point in points:
            chunk = expected.pop(point.id, None)
            if chunk is None:
                extra += 1
            elif not before_upsert and point.payload != point_payload(chunk):
                changed += 1
        if offset is None:
            break
    if status is not None:
        status.indexed_points = indexed
    if extra:
        raise CorpusMismatch(
            f"Found {extra} unexpected points. Set QDRANT_COLLECTION to a fresh "
            "collection, run ingestion and restart the app."
        )
    if not before_upsert and (expected or changed):
        raise CorpusMismatch(
            f"Regulatory index has {len(expected)} missing and {changed} outdated "
            "points. Run ingestion and restart the app."
        )
    if status is not None and not before_upsert:
        status.ready = True


def index_children(
    client: QdrantClient,
    collection: str,
    chunks: list[LegalChunk],
    embedder: Embeddings,
    model: str,
) -> int:
    if not chunks or len({c.id for c in chunks}) != len(chunks):
        raise ValueError("Expected nonempty, unique children")
    owner = collection_metadata(model)
    exists = client.collection_exists(collection)
    if exists:
        vectors = validate_collection(client, collection, model)
        validate_corpus(client, collection, chunks, before_upsert=True)
    dimension = None
    for batch in batched(chunks, BATCH_SIZE):
        try:
            results = embedder.embed_documents(
                [chunk.embedding_text for chunk in batch]
            )
        except Exception as exc:  # noqa: BLE001 - redact provider errors
            # Provider error bodies can include portions of a credential.
            raise RuntimeError(
                f"Embedding batch starting at {batch[0].id} failed ({type(exc).__name__})"
            ) from None
        if len(results) != len(batch) or not results[0]:
            raise ValueError(f"Missing embeddings at {batch[0].id}")
        if dimension is None:
            dimension = len(results[0])
            print(
                f"Embedding model: {model}, dimensions: {dimension}, collection: {collection}"
            )
        points = []
        for chunk, vector in zip(batch, results, strict=True):
            if len(vector) != dimension:
                raise ValueError(f"Unexpected vector dimension at {chunk.id}")
            points.append(
                models.PointStruct(
                    id=point_id(chunk.id),
                    vector=vector,
                    payload=point_payload(chunk),
                )
            )
        if not exists:
            client.create_collection(
                collection,
                vectors_config=models.VectorParams(
                    size=dimension, distance=models.Distance.COSINE
                ),
                metadata=owner,
            )
            vectors = client.get_collection(collection).config.params.vectors
            exists = True
        elif vectors.size != dimension:
            raise ValueError(
                f"{collection}: expected {dimension} dimensions, found {vectors.size}"
            )
        client.upsert(collection, points, wait=True)
    validate_corpus(client, collection, chunks)
    return len(chunks)
