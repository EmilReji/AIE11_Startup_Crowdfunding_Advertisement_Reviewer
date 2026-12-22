import json
from xml.etree import ElementTree as ET

from app.config import SELECTED, TOKEN_LIMIT
from app.ingestion.chunking import chunk_sections
from app.ingestion.ecfr import markers_for
from app.ingestion.pipeline import normalize, prepare


def test_snapshot_and_uslm():
    sections = normalize()
    expected = "100 201 202 203 204 205 206 300 301 302 303 304 305 400 401 402 403 404 501 502 503 504"
    assert [s.id for s in sections] == ["usc:15:77d", "usc:15:77d-1"] + [
        f"cfr:17:227.{n}" for n in expected.split()
    ] + ["cfr:17:230.241"]
    for s in sections:
        assert s.heading and s.citation and s.text and s.paragraphs
        assert s.source_url.startswith(
            ("https://uscode.house.gov/", "https://www.ecfr.gov/")
        )
        assert s.section_number in s.source_url
    exempt, requirements = sections[:2]
    assert exempt.heading == "Exempted transactions"
    assert "section 78o(a)(1) of this title, solely because" in exempt.text
    assert (
        exempt.text.count("With respect to transactions referred to in clause (B)") == 1
    )
    assert "section 77d–1(b)" in exempt.text
    assert "section 77d(6) of this title shall—" in requirements.text
    assert "section 78c(a)(80) of this title" in requirements.text
    assert "section 77l(b) of this title and section 77m" in requirements.text
    for section in sections[:2]:
        assert "Editorial Notes" not in section.text
        assert "So in original" not in section.text
        assert "See References in Text" not in section.text
        assert "May 27, 1933" not in section.text
    children = {c.id: c for c in chunk_sections(sections)}
    assert "$2,000" in children["usc:15:77d:a:6:B:i"].text
    assert (
        "Requirements on intermediaries" in children["usc:15:77d-1:a:1"].embedding_text
    )
    assert "Requirements for issuers" in children["usc:15:77d-1:b:1"].embedding_text


def test_cfr_paragraphs_match_xml_in_order():
    root = ET.parse(SELECTED / "17-cfr-part-227.xml")
    sections = normalize()[2:-1]
    source = [" ".join("".join(p.itertext()).split()) for p in root.iter("P")]
    assert len(source) == 371
    assert [p.text for s in sections for p in s.paragraphs] == source
    ad = next(s for s in sections if s.section_number == "227.204")
    assert ad.heading == "Advertising"
    assert [p.label for p in ad.paragraphs] == [
        "(a)(1)",
        "(a)(2)",
        "(b)",
        "(b)(1)",
        "(b)(2)",
        "(b)(3)",
        "(c)",
        "(d)",
        "(e)",
    ]
    assert "Instruction to paragraph (a)." in ad.paragraphs[1].text
    assert "Instruction to § 227.204." in ad.paragraphs[-1].text
    children = {c.id: c for c in chunk_sections(sections)}
    nested = children["cfr:17:227.404:block:020"]
    assert nested.text.startswith("With respect to any books")
    assert nested.citation == "17 CFR § 227.404"
    assert children["cfr:17:227.201:block:036"].paragraph_label is None
    assert children["cfr:17:227.100:a:2:i"].text.startswith("(i) The greater")
    assert "no offer to buy" in children["cfr:17:227.206:b:2"].text
    assert markers_for(ET.fromstring("<P>(2) Unknown</P>"), []) == []


def test_standalone_section():
    root = ET.parse(SELECTED / "17-cfr-230.241.xml")
    section = normalize()[-1]
    assert section.heading == "Solicitations of interest"
    assert section.source_url.endswith("/part-230/section-230.241")
    assert [p.text for p in section.paragraphs] == [
        " ".join("".join(p.itertext()).split()) for p in root.iter("P")
    ]
    chunks = chunk_sections([section])
    assert [c.paragraph_label for c in chunks] == [
        "(a)",
        "(b)",
        "(b)(1)",
        "(b)(2)",
        "(b)(3)",
        "(b)(4)",
        "(c)",
    ]
    assert chunks[3].citation == "17 CFR § 230.241(b)(2)"
    assert chunks[3].id == "cfr:17:230.241:b:2"


def test_offline_files_and_coverage(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    chunks = prepare(tmp_path)
    assert chunks == chunk_sections(normalize())
    parents = json.loads((tmp_path / "sections.json").read_text())
    rows = [
        json.loads(line)
        for line in (tmp_path / "chunks.jsonl").read_text().splitlines()
    ]
    assert len(parents) == 25
    assert len(rows) == len({c.id for c in chunks}) == 507
    assert [r["id"] for r in rows] == [
        p["id"] for s in parents.values() for p in s["paragraphs"]
    ]
    for row in rows:
        parent = parents[row["parent_id"]]
        assert parent["paragraphs"][row["order"] - 1]["text"] == row["text"]
        assert row["text"].strip() and row["text"] in parent["text"]
        content = row["embedding_text"]
        assert row["citation"] in content and row["heading"] in content
        assert content.endswith("\n\n" + row["text"])
        assert row["source_url"] not in content and row["id"] not in content
        assert len(content.encode()) <= TOKEN_LIMIT
