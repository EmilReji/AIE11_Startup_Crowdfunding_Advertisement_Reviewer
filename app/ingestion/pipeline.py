import json
from dataclasses import asdict
from pathlib import Path
from statistics import mean

from app.config import PROCESSED, SELECTED
from app.models import LegalChunk, LegalSection

from .chunking import chunk_sections
from .ecfr import parse_ecfr
from .usc import parse_usc


def normalize() -> list[LegalSection]:
    sections = [parse_usc(SELECTED / f"15-usc-{n}.xml") for n in ("77d", "77d-1")]
    sections.extend(parse_ecfr(SELECTED / "17-cfr-part-227.xml"))
    sections.extend(parse_ecfr(SELECTED / "17-cfr-230.241.xml"))
    seen = set()
    for section in sections:
        if section.id in seen or not all(
            (
                section.heading,
                section.text,
                section.paragraphs,
                section.citation,
                section.source_url,
            )
        ):
            raise ValueError(f"Duplicate or incomplete section {section.id}")
        seen.add(section.id)
    if len(sections) != 25 or "cfr:17:230.241" not in seen:
        raise ValueError(
            f"Expected 25 sections including § 230.241, found {len(sections)}"
        )
    return sections


def prepare(output: Path = PROCESSED) -> list[LegalChunk]:
    sections = normalize()
    chunks = chunk_sections(sections)
    output.mkdir(parents=True, exist_ok=True)
    parents = {s.id: asdict(s) for s in sections}
    (output / "sections.json").write_text(
        json.dumps(parents, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    with (output / "chunks.jsonl").open("w", encoding="utf-8") as stream:
        for chunk in chunks:
            print(json.dumps(asdict(chunk), ensure_ascii=False), file=stream)
    print(f"4 selected XML files → {len(sections)} parents → {len(chunks)} children")
    for kind in ("statute", "regulation"):
        subset = [s for s in sections if s.source_type == kind]
        print(
            f"{kind}: {len(subset)} parents, {sum(len(s.paragraphs) for s in subset)} children"
        )
    for name in ("text", "embedding_text"):
        lengths = [len(getattr(c, name)) for c in chunks]
        print(
            f"{name} characters (min/mean/max): {min(lengths)}/{mean(lengths):.1f}/{max(lengths)}"
        )
    print(
        f"Max embedding UTF-8 bytes: {max(len(c.embedding_text.encode()) for c in chunks)}"
    )
    print(
        f"Unnumbered or ambiguous: {sum(c.paragraph_label is None for c in chunks)}; splits: 0"
    )
    return chunks
