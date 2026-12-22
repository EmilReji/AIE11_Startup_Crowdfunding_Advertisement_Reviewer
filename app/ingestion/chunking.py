from app.config import TOKEN_LIMIT
from app.models import LegalChunk, LegalSection


def chunk_sections(sections: list[LegalSection]) -> list[LegalChunk]:
    chunks = []
    seen = set()
    for section in sections:
        for order, p in enumerate(section.paragraphs, 1):
            if (
                p.order != order
                or p.id in seen
                or not p.text.strip()
                or p.text not in section.text
            ):
                raise ValueError(f"Duplicate, empty or inconsistent paragraph {p.id}")
            seen.add(p.id)
            citation = section.citation + (p.label or "")
            context = [*section.hierarchy, citation, section.heading, *p.hierarchy]
            embedding_text = "\n".join(context) + "\n\n" + p.text
            # Byte-level BPE cannot produce more tokens than UTF-8 bytes.
            # This offline upper bound avoids downloading tokenizer data.
            if len(embedding_text.encode()) > TOKEN_LIMIT:
                raise ValueError(
                    f"{p.id}: cannot guarantee input fits {TOKEN_LIMIT} tokens"
                )
            chunks.append(
                LegalChunk(
                    p.id,
                    section.id,
                    section.source_type,
                    section.title_number,
                    section.section_number,
                    p.label,
                    citation,
                    section.heading,
                    section.hierarchy + p.hierarchy,
                    p.text,
                    embedding_text,
                    section.source_url,
                    order,
                )
            )
    return chunks
