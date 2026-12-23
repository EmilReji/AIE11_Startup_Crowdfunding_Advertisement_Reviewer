"""Public request and response fields shared by the CLI and web app."""

from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class AskRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    question: str = Field(min_length=1, max_length=4000)
    k: int = Field(default=3, ge=1, le=10, description="Paragraphs per search")


class Source(BaseModel):
    chunk_id: str
    citation: str
    section: str
    heading: str
    url: str
    score: float | None
    rrf_score: float | None = None
    dense_rank: int | None = Field(default=None, ge=1)
    bm25_rank: int | None = Field(default=None, ge=1)
    preview: str


class WebSource(BaseModel):
    publisher: str
    title: str
    url: str
    excerpt: str


class TraceStep(BaseModel):
    node: str
    detail: str
    elapsed_ms: int = 0


class Usage(BaseModel):
    request_id: UUID = Field(default_factory=uuid4)
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    local_searches: int = 0
    web_searches: int = 0


class AskResponse(BaseModel):
    answer: str
    usage: Usage = Field(default_factory=Usage)
    outcome: str = "review"
    explanation: str = ""
    findings: str = ""
    questions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    disclaimer: str = ""
    web_sources: list[WebSource] = Field(default_factory=list)
    used_retrieval: bool
    sources: list[Source]
    trace: list[TraceStep]
