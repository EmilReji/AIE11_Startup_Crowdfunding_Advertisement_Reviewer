import re
from pathlib import Path
from xml.etree import ElementTree as ET

from app.models import LegalSection, paragraph

LEVELS = {"subsection", "paragraph", "subparagraph", "clause", "subclause", "item"}


def parse_usc(path: Path) -> LegalSection:
    root = ET.parse(path).getroot()
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    if root.tag != "section":
        raise ValueError(f"{path}: expected USLM section")
    number = root.find("num").attrib["value"].replace("–", "-")
    parent = f"usc:15:{number}"
    # In these sections, repeated superscripts refer to inline editorial notes.
    footnotes = {n.findtext("num") for n in root.findall(".//note[@type='footnote']")}

    def mixed(node: ET.Element) -> str:
        parts = [node.text or ""]
        for child in node:
            if not (
                child.get("class") == "footnoteRef"
                or child.tag == "note"
                and child.get("type") == "footnote"
                or child.tag == "sup"
                and child.text in footnotes
            ):
                parts.append(mixed(child))
            parts.append(child.tail or "")
        return "".join(parts)

    def clean(node: ET.Element) -> str:
        return " ".join(mixed(node).split())

    paragraphs = []
    lines = []

    def visit(node: ET.Element, markers: list[str], headings: list[str]) -> None:
        prefix = ""
        if node is not root:
            num = clean(node.find("num"))
            if not re.fullmatch(r"\([A-Za-z0-9]+\)", num):
                raise ValueError(f"{path}: unsupported marker {num}")
            markers = [*markers, num[1:-1]]
            prefix = num
            heading = node.find("heading")
            if heading is not None:
                headings = [*headings, clean(heading)]
                prefix += " " + headings[-1]
        for child in node:
            if child.tag in {"num", "heading", "sourceCredit", "notes"}:
                continue
            if child.tag in LEVELS:
                if prefix:
                    lines.append(prefix)
                    prefix = ""
                visit(child, markers, headings)
            elif child.tag in {"chapeau", "content", "continuation"}:
                body = clean(child)
                if not body:
                    raise ValueError(f"{parent} {markers}: empty {child.tag}")
                text = f"{prefix} {body}".strip()
                lines.append(text)
                paragraphs.append(
                    paragraph(
                        parent,
                        len(paragraphs) + 1,
                        markers,
                        text,
                        headings[:-1]
                        if prefix and node.find("heading") is not None
                        else headings,
                        continuation=child.tag == "continuation",
                    )
                )
                prefix = ""
            else:
                raise ValueError(f"{path}: unexpected {child.tag} under {node.tag}")

    visit(root, [], [])
    return LegalSection(
        parent,
        "statute",
        15,
        number,
        f"15 USC § {number}",
        clean(root.find("heading")),
        ["United States Code", "Title 15 — Commerce and Trade"],
        f"https://uscode.house.gov/us/usc/t15/s{number}/",
        "\n\n".join(lines),
        paragraphs,
    )
