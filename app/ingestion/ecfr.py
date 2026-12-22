import re
from pathlib import Path
from xml.etree import ElementTree as ET

from app.models import LegalSection, paragraph

ROMAN = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]


def markers_for(element: ET.Element, previous: list[str]) -> list[str]:
    # Some first children follow an italic caption within the same P.
    match = re.match(r"^((?:\([A-Za-z0-9]+\))+)", clean(element))
    if not match:
        return []
    markers = re.findall(r"\((\w+)\)", match[1])
    if (
        len(element)
        and element[0].tag == "I"
        and (element.text or "").strip() == match[1]
    ):
        caption = re.match(r"^(?: \(§ [^)]+\)\.)?[ —]\((1|i)\) ", element[0].tail or "")
        if caption:
            markers.append(caption[1])
    first = markers[0]
    if first.isdigit():
        depth = 1
    elif (
        first in ROMAN
        and len(previous) >= 2
        and not (first == "i" and previous[0] == "h")
    ):
        depth = 2
    elif re.fullmatch("[A-Z]", first):
        depth = 3
    elif re.fullmatch("[a-z]|aa", first):
        depth = 0
    else:
        return []
    if depth > len(previous):
        return []
    path = previous[:depth] + markers
    patterns = ["[a-z]|aa", "[1-9][0-9]*", "|".join(ROMAN), "[A-Z]"]
    if len(path) > 4 or any(not re.fullmatch(p, m) for p, m in zip(patterns, path)):
        return []
    return path


def clean(node: ET.Element) -> str:
    return " ".join("".join(node.itertext()).split())


def parse_section(section: ET.Element, hierarchy: list[str], path: str) -> LegalSection:
    number = section.attrib["N"].lstrip("§ ").strip()
    parent = f"cfr:17:{number}"
    heading = re.sub(
        r"^§\s*" + re.escape(number) + r"\s+", "", clean(section.find("HEAD"))
    ).removesuffix(".")
    paragraphs = []
    previous = []
    seen = set()
    for order, element in enumerate(section.iter("P"), 1):
        text = clean(element)
        markers = markers_for(element, previous)
        if tuple(markers) in seen:
            markers = []
        if markers:
            seen.add(tuple(markers))
        # Instructions may interrupt a numbered list. Their own examples
        # and enumerations must not acquire the preceding legal label.
        if not text.startswith("Instruction") or text.endswith(":"):
            previous = markers
        paragraphs.append(paragraph(parent, order, markers, text, []))
    return LegalSection(
        parent,
        "regulation",
        17,
        number,
        f"17 CFR § {number}",
        heading,
        hierarchy,
        f"https://www.ecfr.gov/current/title-17/chapter-II/{path}/section-{number}",
        "\n\n".join(p.text for p in paragraphs),
        paragraphs,
    )


def parse_ecfr(path: Path) -> list[LegalSection]:
    root = ET.parse(path).getroot()
    hierarchy = ["Title 17", "Chapter II"]
    if root.get("TYPE") == "SECTION" and root.get("N") == "§ 230.241":
        return [parse_section(root, [*hierarchy, "Part 230"], "part-230")]
    if root.get("TYPE") != "PART" or root.get("N") != "227":
        raise ValueError(f"{path}: expected Part 227 or § 230.241")
    hierarchy.append(clean(root.find("HEAD")))
    sections = []
    for sub in root.findall(".//*[@TYPE='SUBPART']"):
        for section in sub.findall(".//*[@TYPE='SECTION']"):
            sections.append(
                parse_section(
                    section,
                    [*hierarchy, clean(sub.find("HEAD"))],
                    f"part-227/subpart-{sub.attrib['N']}",
                )
            )
    if sum(len(s.paragraphs) for s in sections) != len(list(root.iter("P"))):
        raise ValueError(f"{path}: unmatched Part 227 paragraphs")
    return sections
