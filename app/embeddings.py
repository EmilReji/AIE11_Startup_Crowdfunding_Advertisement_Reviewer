import os

from langchain_openai import OpenAIEmbeddings

from .config import BATCH_SIZE, MODEL


def create_embeddings() -> OpenAIEmbeddings:
    if MODEL not in {"text-embedding-3-small", "text-embedding-3-large"}:
        raise ValueError(f"Unsupported EMBED_MODEL: {MODEL}")
    if not os.getenv("OPENAI_API_KEY"):
        raise ValueError("Set OPENAI_API_KEY for OpenAI embeddings")
    # The complete inputs are bounded in chunking.py. Send the strings unchanged.
    return OpenAIEmbeddings(
        model=MODEL,
        check_embedding_ctx_length=False,
        chunk_size=BATCH_SIZE,
        request_timeout=10,
        max_retries=1,
    )
