import argparse

from app.config import COLLECTION, MODEL

from .pipeline import prepare


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Prepare and index Regulation Crowdfunding"
    )
    parser.add_argument(
        "--prepare-only", action="store_true", help="Write JSON and JSONL offline"
    )
    args = parser.parse_args()
    chunks = prepare()
    if args.prepare_only:
        return

    from app.embeddings import create_embeddings
    from app.vector_store import connect_qdrant, index_children

    embedder = create_embeddings()
    client = connect_qdrant()
    try:
        count = index_children(client, COLLECTION, chunks, embedder, MODEL)
        print(f"Verified {count} indexed child points")
    finally:
        client.close()


if __name__ == "__main__":
    main()
