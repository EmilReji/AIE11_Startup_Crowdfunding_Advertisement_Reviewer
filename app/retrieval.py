"""Read-only paragraph search with local parent section expansion."""

from langchain_core.embeddings import Embeddings
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool
from pydantic import TypeAdapter
from qdrant_client import QdrantClient

from . import config
from .ingestion.chunking import chunk_sections
from .models import LegalSection
from .schemas import Source
from .vector_store import CorpusStatus, validate_collection, validate_corpus


def create_search_tool(
    client: QdrantClient,
    embedder: Embeddings,
    *,
    status: CorpusStatus | None = None,
    collection: str = config.COLLECTION,
    model: str = config.MODEL,
) -> BaseTool:
    sections_path = config.PROCESSED / "sections.json"
    if not sections_path.is_file():
        raise FileNotFoundError(
            f"Missing {sections_path}. Run uv run python -m app.ingestion --prepare-only"
        )
    parents = TypeAdapter(dict[str, LegalSection]).validate_json(
        sections_path.read_bytes()
    )
    if any(key != section.id for key, section in parents.items()):
        raise ValueError("Invalid section IDs")
    chunks = chunk_sections(list(parents.values()))
    if status is not None:
        status.expected_points = len(chunks)
    if not client.collection_exists(collection):
        raise ValueError(
            f"Missing collection {collection}. Check your Qdrant destination."
        )
    vectors = validate_collection(client, collection, model)
    validate_corpus(client, collection, chunks, status=status)

    @tool(response_format="content_and_artifact")
    def search_regulations(
        query: str, config: RunnableConfig
    ) -> tuple[str, list[Source]]:
        """Search indexed US Regulation Crowdfunding rules and statutes with a focused natural-language query."""
        if not query.strip():
            raise ValueError("Expected a nonempty search query")
        vector = embedder.embed_query(query)
        if len(vector) != vectors.size:
            raise ValueError(f"Query dimension does not match {collection}")
        hits = client.query_points(
            collection,
            query=vector,
            limit=config.get("configurable", {}).get("k", 3),
            with_payload=True,
            with_vectors=False,
        ).points
        matches = []
        sources = []
        sections = {}
        for hit in hits:
            payload = hit.payload or {}
            meta = payload.get("metadata", {})
            parent = parents.get(meta.get("parent_id"))
            text = payload.get("page_content")
            if not parent or not text or text not in parent.text:
                raise ValueError(f"Point {hit.id} does not match {sections_path}")
            matches.append(f"{meta['citation']} — {text}")
            citation = parent.citation
            sources.append(
                Source(
                    chunk_id=meta["chunk_id"],
                    citation=meta["citation"],
                    section=citation,
                    heading=parent.heading,
                    url=parent.source_url,
                    score=hit.score,
                    preview=text[:320] + ("…" if len(text) > 320 else ""),
                )
            )
            if citation in config.get("configurable", {}).get("seen_sections", []):
                continue
            sections[citation] = f"{citation} — {parent.heading}\n{parent.text}"

        if not matches:
            return "The search returned no indexed passages.", []
        evidence = "\n\n".join(
            ["Matching paragraphs", *matches, "Full sections", *sections.values()]
        )
        return evidence, sources

    return search_regulations
