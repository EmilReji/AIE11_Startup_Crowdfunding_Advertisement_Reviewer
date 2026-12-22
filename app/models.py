from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from langchain_core.documents import Document

Source = Literal["statute", "regulation"]


@dataclass
class LegalParagraph:
    id: str
    label: str | None
    text: str
    order: int
    hierarchy: list[str]


@dataclass
class LegalSection:
    id: str
    source_type: Source
    title_number: int
    section_number: str
    citation: str
    heading: str
    hierarchy: list[str]
    source_url: str
    text: str
    paragraphs: list[LegalParagraph]


@dataclass
class LegalChunk:
    id: str
    parent_id: str
    source_type: Source
    title_number: int
    section_number: str
    paragraph_label: str | None
    citation: str
    heading: str
    hierarchy: list[str]
    text: str
    embedding_text: str
    source_url: str
    order: int

    def as_document(self) -> "Document":
        from langchain_core.documents import Document

        metadata = asdict(self)
        metadata["chunk_id"] = metadata.pop("id")
        return Document(
            id=self.id, page_content=metadata.pop("text"), metadata=metadata
        )


def paragraph(
    parent: str,
    order: int,
    markers: list[str],
    text: str,
    headings: list[str],
    *,
    continuation: bool = False,
) -> LegalParagraph:
    label = "".join(f"({m})" for m in markers) or None
    key = ":".join(markers) if label and not continuation else f"block:{order:03}"
    return LegalParagraph(f"{parent}:{key}", label, text, order, headings)
