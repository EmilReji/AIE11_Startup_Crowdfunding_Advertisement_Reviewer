"""Reviewed case format and private, append-only intermediate artifacts."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat

ROOT = Path(__file__).resolve().parent
RUNS = ROOT / "runs"
SEEDS = ROOT / "seeds.jsonl"
CASES = ROOT / "cases.jsonl"


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    id: str = Field(pattern=r"^[SY]\d{2,}$")
    input: str = Field(min_length=1, max_length=4000)
    expected_output: str = Field(min_length=1)
    route: Literal["review", "redirect", "jurisdiction", "refuse"]
    sections: list[str]
    web: Literal["required", "optional", "forbidden"] = "optional"
    setup: list[str] = Field(default_factory=list, max_length=4)
    tag: str
    original_reference: str = ""
    review_note: str = ""
    reviewed: bool = False


class Prices(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of: str = Field(min_length=1)
    source: str = Field(min_length=1)
    chat_model: str
    embedding_model: str
    input_per_million: PositiveFloat
    output_per_million: PositiveFloat
    embedding_per_million: PositiveFloat
    per_web_search: float = Field(ge=0)


def read(path):
    return json.loads(path.read_text())


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def append(path, obj):
    with path.open("a") as f:
        print(json.dumps(obj, ensure_ascii=False), file=f)


def rows(path):
    return [json.loads(s) for s in path.read_text().splitlines() if s.strip()]


def keyed(path):
    data = rows(path) if path.exists() else []
    result = {r["id"]: r for r in data}
    if len(result) != len(data):
        raise ValueError(f"Duplicate case IDs in {path}")
    return result


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def freeze(path, obj):
    if path.exists() and read(path) != obj:
        raise ValueError(f"Configuration changed in {path}. Use a new run name.")
    if not path.exists():
        write(path, obj)


def load_cases(path, corpus):
    cases = [Case.model_validate(row) for row in keyed(path).values()]
    inputs = {(tuple(c.setup), c.input.casefold()) for c in cases}
    if len(inputs) != len(cases):
        raise ValueError("Duplicate scenarios")
    seeds = keyed(SEEDS)
    if {c.id: c.input for c in cases if c.id.startswith("S")} != {
        i: r["input"] for i, r in seeds.items()
    }:
        raise ValueError("Preserve all 15 seed IDs and inputs")
    for c in cases:
        if not c.reviewed:
            raise ValueError(f"{c.id}: review the reference, route and sources first")
        if set(c.sections) - corpus.keys() or len(set(c.sections)) != len(c.sections):
            raise ValueError(f"{c.id}: unknown or duplicate section")
        if (c.route == "review") != bool(c.sections):
            raise ValueError(f"{c.id}: only reviews require gold sections")
        if any(not q.strip() or len(q) > 4000 for q in c.setup):
            raise ValueError(f"{c.id}: invalid setup question")
    if len(cases) < 30:
        raise ValueError("Include at least 15 additional reviewed synthetic cases")
    return cases
