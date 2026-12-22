"""Extract complete Regulation Crowdfunding XML subtrees from local title files."""

import re
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory

DATA_DIR = Path(__file__).resolve().parent
RAW_DIR = DATA_DIR / "raw"
SELECTED_DIR = DATA_DIR / "selected"
USLM = "http://xml.house.gov/schemas/uslm/1.0"
EXPECTED_SECTIONS = [
    "227.100",
    "227.201",
    "227.202",
    "227.203",
    "227.204",
    "227.205",
    "227.206",
    "227.300",
    "227.301",
    "227.302",
    "227.303",
    "227.304",
    "227.305",
    "227.400",
    "227.401",
    "227.402",
    "227.403",
    "227.404",
    "227.501",
    "227.502",
    "227.503",
    "227.504",
]


def parse_xml(path: Path) -> ET.Element:
    try:
        return ET.parse(path).getroot()
    except ET.ParseError as error:
        raise ValueError(f"Invalid XML in {path}: {error}") from error


def unique(matches: list[ET.Element], label: str) -> ET.Element:
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {label}, found {len(matches)}")
    return matches[0]


def section_list(numbers: object, label: str) -> list[str]:
    if (
        not isinstance(numbers, list)
        or not numbers
        or not all(
            isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*", n)
            for n in numbers
        )
    ):
        raise ValueError(
            f"{label}: expected a nonempty list of section numbers as strings"
        )
    if len(set(numbers)) != len(numbers):
        raise ValueError(f"{label}: duplicate section number")
    return numbers


def read_selection(path: Path) -> tuple[list[str], dict[str, list[str] | None]]:
    """A part mapped to None selects the entire part."""
    with path.open("rb") as file:
        selection = tomllib.load(file)
    usc = selection.get("usc")
    cfr = selection.get("cfr")
    if (
        set(selection) != {"usc", "cfr"}
        or not isinstance(usc, dict)
        or not isinstance(cfr, dict)
    ):
        raise ValueError("Expected [usc] and [cfr] tables in selection.toml")
    if set(usc) != {"title", "sections"} or usc["title"] != 15:
        raise ValueError("Expected USC title 15 and sections for the local usc15.xml")
    if (
        set(cfr) != {"title", "parts"}
        or cfr["title"] != 17
        or not isinstance(cfr["parts"], dict)
        or not cfr["parts"]
    ):
        raise ValueError(
            "Expected CFR title 17 and parts for the local ECFR-title17.xml"
        )

    parts = {}
    for number, rule in cfr["parts"].items():
        label = f"17 CFR Part {number}"
        if not number.isdecimal() or not isinstance(rule, dict):
            raise ValueError(f"Invalid CFR part selection: {number}")
        if set(rule) == {"include_all"} and rule["include_all"] is True:
            parts[number] = None
        elif set(rule) == {"sections"}:
            sections = section_list(rule["sections"], label)
            if not all(s.startswith(f"{number}.") for s in sections):
                raise ValueError(f"{label}: section number belongs to a different part")
            parts[number] = sections
        else:
            raise ValueError(f"{label}: choose either include_all = true or sections")
    return section_list(usc["sections"], "15 USC"), parts


def extract_statutes(numbers: list[str]) -> dict[str, ET.Element]:
    print("Reading data/raw/usc15.xml")
    root = parse_xml(RAW_DIR / "usc15.xml")
    outputs = {}
    for number in numbers:
        label = f"15 USC § {number}"
        matches = [
            node
            for node in root.iter(f"{{{USLM}}}section")
            if node.get("identifier", "").replace("–", "-") == f"/us/usc/t15/s{number}"
        ]
        section = unique(matches, label)
        heading = section.findtext(f"{{{USLM}}}heading", "").strip()
        contents = section.iter(f"{{{USLM}}}content")
        if not heading or not any(
            "".join(node.itertext()).strip() for node in contents
        ):
            raise ValueError(f"{label} lacks a heading or substantive content")
        outputs[f"15-usc-{number}.xml"] = section
        print(f"Found {label} — {heading}")
    return outputs


def extract_section(part: ET.Element, number: str) -> ET.Element:
    label = f"17 CFR § {number}"
    matches = [
        node
        for node in part.iter()
        if node.get("TYPE") == "SECTION"
        and node.get("N", "").lstrip("§ ").strip() == number
    ]
    section = unique(matches, label)
    if not section.findtext("HEAD", "").strip() or not any(
        "".join(p.itertext()).strip() for p in section.iter("P")
    ):
        raise ValueError(f"{label} lacks a heading or substantive content")
    print(f"Found {label} with {len(section.findall('.//P'))} paragraph elements")
    return section


def extract_regulations(parts: dict[str, list[str] | None]) -> dict[str, ET.Element]:
    print("Reading data/raw/ECFR-title17.xml")
    root = parse_xml(RAW_DIR / "ECFR-title17.xml")
    outputs = {}
    for number, selected in parts.items():
        label = f"17 CFR Part {number}"
        part = unique(root.findall(f".//*[@TYPE='PART'][@N='{number}']"), label)
        if selected is None:
            if number == "227":
                validate_part_227(part)
            elif (
                part.find(".//*[@TYPE='SECTION']") is None or part.find(".//P") is None
            ):
                raise ValueError(f"{label} lacks regulatory sections or paragraphs")
            outputs[f"17-cfr-part-{number}.xml"] = part
        else:
            for section in selected:
                outputs[f"17-cfr-{section}.xml"] = extract_section(part, section)
    return outputs


def validate_part_227(part: ET.Element) -> None:
    subparts = [node.get("N", "") for node in part.findall(".//*[@TYPE='SUBPART']")]
    sections = [
        node.get("N", "").lstrip("§ ").strip()
        for node in part.findall(".//*[@TYPE='SECTION']")
    ]
    paragraphs = len(part.findall(".//P"))
    print(
        f"Found 17 CFR Part 227 with {len(subparts)} subparts, "
        f"{len(sections)} regulatory sections and {paragraphs} paragraph elements"
    )

    missing = set("ABCDE").difference(subparts)
    if missing:
        raise ValueError(f"Part 227 is missing subparts {sorted(missing)}")
    if not sections or not paragraphs:
        raise ValueError("Part 227 lacks regulatory sections or paragraphs")

    # Snapshot differences do not justify dropping or rearranging source content.
    if subparts != list("ABCDE"):
        print(
            f"Warning: expected source subparts A–E, found {subparts}", file=sys.stderr
        )
    if sections != EXPECTED_SECTIONS:
        print(
            f"Warning: source section list differs from the expected 22. "
            f"Missing: {sorted(set(EXPECTED_SECTIONS) - set(sections))}. "
            f"Actual order: {sections}",
            file=sys.stderr,
        )
    if paragraphs != 371:
        print(
            f"Warning: expected 371 source paragraphs, found {paragraphs}",
            file=sys.stderr,
        )


def verify(source: ET.Element, output: ET.Element, path: str) -> None:
    """Compare ordered subtrees, excluding only the document root's outer tail."""
    if (
        source.tag != output.tag
        or source.attrib != output.attrib
        or source.text != output.text
        or len(source) != len(output)
    ):
        raise ValueError(f"XML structure or content changed at {path}")
    for index, (original, copy) in enumerate(zip(source, output)):
        child_path = f"{path}/{original.tag}[{index}]"
        if original.tail != copy.tail:
            raise ValueError(f"XML tail text changed at {child_path}")
        verify(original, copy, child_path)


def write_outputs(outputs: dict[str, ET.Element]) -> None:
    """Validate all staged documents before atomically replacing each file."""
    with TemporaryDirectory(dir=SELECTED_DIR) as staging:
        for name, element in outputs.items():
            path = Path(staging) / name
            element.tail = (
                None  # Whitespace after the selected root belongs to its parent.
            )
            ET.ElementTree(element).write(path, encoding="utf-8", xml_declaration=True)
            verify(element, parse_xml(path), name)
            if (SELECTED_DIR / name).is_dir():
                raise ValueError(f"Output path is a directory: {SELECTED_DIR / name}")

        for name in outputs:
            destination = SELECTED_DIR / name
            (Path(staging) / name).replace(destination)
            print(
                f"Generated data/selected/{name} ({destination.stat().st_size:,} bytes)"
            )


def main() -> None:
    try:
        SELECTED_DIR.mkdir(exist_ok=True)
        ET.register_namespace("", USLM)
        statutes, parts = read_selection(DATA_DIR / "selection.toml")
        outputs = extract_statutes(statutes)
        outputs.update(extract_regulations(parts))
        write_outputs(outputs)
        print(f"Successfully validated all {len(outputs)} output files.")
    except (OSError, ValueError) as error:
        sys.exit(f"Extraction failed: {error}")


if __name__ == "__main__":
    main()
