import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from typing import Annotated, Literal, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.channels import UntrackedValue
from pydantic import BaseModel

from .schemas import AskRequest, AskResponse, Source, TraceStep, WebSource


class Intake(BaseModel):
    decision: Literal["review", "redirect", "jurisdiction", "refuse"]
    facts: str
    draft: str


class FollowUp(BaseModel):
    questions: list[str]
    limitations: list[str]


@dataclass
class Turn:
    request: AskRequest
    started: datetime = field(default_factory=lambda: datetime.now(UTC))
    start_time: float = field(default_factory=monotonic)
    intake: Intake | None = None
    messages: list[BaseMessage] = field(default_factory=list)
    disabled_tools: set[str] = field(default_factory=set)
    searches: list[tuple[str, str]] = field(default_factory=list)
    sources: dict[str, Source] = field(default_factory=dict)
    web_sources: dict[str, WebSource] = field(default_factory=dict)
    trace: list[TraceStep] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    findings: str = ""
    explanation: str = ""
    response: AskResponse | None = None

    def elapsed_ms(self):
        return round((monotonic() - self.start_time) * 1000)

    def record(self, node, detail):
        self.trace.append(
            TraceStep(node=node, detail=detail, elapsed_ms=self.elapsed_ms())
        )

    def context(self):
        return json.dumps(
            {
                "request": self.request.question,
                "draft": self.intake.draft,
                "facts": self.intake.facts,
            },
            ensure_ascii=False,
        )


class ReviewState(TypedDict, total=False):
    history: list[dict]
    turn: Annotated[Turn, UntrackedValue(Turn)]
