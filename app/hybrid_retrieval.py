"""Paragraph-level keyword search and reciprocal rank fusion."""

import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from .models import LegalChunk

CANDIDATE_DEPTH = 10
RRF_K = 60
TOKENIZER_VERSION = 2

# Only expand shorthand for rules in the selected corpus.
_RULES = {
    str(number): f"227.{number}"
    for number in (
        100,
        *range(201, 207),
        *range(300, 306),
        *range(400, 405),
        *range(501, 505),
    )
}
_RULES["241"] = "230.241"
_RULE = re.compile(r"\brule\s+(\d{3})(?!\w|\.\d)")
_OTHER_REGULATION = re.compile(r"\breg(?:ulation)?\.?\s+(?!cf\b|crowdfunding\b)[a-z]\b")

_TOKEN = re.compile(
    r"form\s+c\s*/\s*a\b|(?:\d+\.\d+|\d+[a-z]+(?:-\d+)?)(?:\([a-z0-9]+\))*|[a-z0-9]+"
)


def tokenize(text: str) -> list[str]:
    text = text.lower().replace("‑", "-").replace("–", "-")
    if not _OTHER_REGULATION.search(text):
        text = _RULE.sub(lambda m: _RULES.get(m[1], m[0]), text)
    tokens = []
    for token in _TOKEN.findall(text):
        if "/" in token:
            token = "form c/a"
        # Index the section and each enclosing paragraph for a nested citation.
        while "(" in token:
            tokens.append(token)
            token = token.rsplit("(", 1)[0]
        tokens.append(token)
    return tokens


class KeywordIndex:
    def __init__(self, chunks: list[LegalChunk]):
        self._ids = tuple(chunk.id for chunk in chunks)
        self._sections = {chunk.id: chunk.section_number for chunk in chunks}
        self._index = BM25Okapi(
            [tokenize(f"{c.citation} {c.heading} {c.text}") for c in chunks]
        )

    def search(
        self, query: str, limit: int, *, boost_citations: bool = True
    ) -> list[str]:
        tokens = list(dict.fromkeys(tokenize(query)))
        scores = self._index.get_scores(tokens)
        matches = [
            (-score, key)
            for key, score in zip(self._ids, scores, strict=True)
            if score > 0
        ]
        ranked = [key for _, key in sorted(matches)]
        if not boost_citations:
            return ranked[:limit]
        # Promote only the strongest match per named section, in BM25 order.
        # A mention in another section's body is not a canonical match.
        preferred = {}
        for key in ranked:
            section = self._sections[key]
            if section in tokens:
                preferred.setdefault(section, key)
        return list(dict.fromkeys([*preferred.values(), *ranked]))[:limit]


@dataclass(frozen=True)
class RankedHit:
    chunk_id: str
    dense_rank: int | None = None
    bm25_rank: int | None = None
    rrf_score: float | None = None


def fuse(dense: list[str], keywords: list[str], limit: int) -> list[RankedHit]:
    """Break equal RRF scores by best individual rank, then stable paragraph ID."""

    def ranks(ids):
        return {key: i for i, key in enumerate(dict.fromkeys(ids), 1)}

    dense_ranks, keyword_ranks = ranks(dense), ranks(keywords)
    candidates = []
    for key in dense_ranks.keys() | keyword_ranks.keys():
        d, b = dense_ranks.get(key), keyword_ranks.get(key)
        positions = [rank for rank in (d, b) if rank is not None]
        score = sum(1 / (RRF_K + rank) for rank in positions)
        candidates.append((-score, min(positions), key, RankedHit(key, d, b, score)))
    return [hit for *_, hit in sorted(candidates)[:limit]]
