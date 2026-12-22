import json
from unittest.mock import Mock

import httpx
import pytest
from langchain_core.messages import AIMessage, ToolMessage

from app.agent import answer_question, build_agent
from app.schemas import AskRequest, Source
from app.state import FollowUp, Intake
from app.web_search import Topic, create_web_tool, publisher


@pytest.mark.parametrize(
    "url",
    [
        "https://xsec.gov",
        "http://sec.gov",
        "https://sec.gov.evil.com",
        "https://sec.gov@evil.org",
        "https://evil.org\\@sec.gov",
        "https://finra.org:123",
        "https://[bad",
    ],
)
def test_unapproved_urls(url):
    assert publisher(url) is None


def test_web_privacy():
    requests = []

    def respond(request):
        requests.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "results": [
                    {"url": "https://www.sec.gov/example", "content": "a" * 3000},
                    {"url": "https://bad.org", "content": "junk"},
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        web = create_web_tool("fake", http)
        result = web.invoke({"topic": Topic.VIDEO.value})
        assert len(json.loads(result)["excerpt"]) == 1200
        with pytest.raises(ValueError):
            web.invoke({"topic": "Private company name"})
    assert len(requests) == 1
    assert requests[0]["include_domains"] == ["sec.gov", "finra.org"]


def run_review(
    pattern,
    fail=False,
    empty=False,
    repeated=False,
    findings=None,
    duplicate_query=False,
    local_fail=False,
):
    model = Mock()
    model.with_structured_output.return_value.invoke.side_effect = [
        Intake(decision="review", facts="", draft="Private company"),
        FollowUp(questions=[], limitations=[]),
    ]
    local = Mock()
    local.name = "search_regulations"

    def search(call, config):
        if local_fail:
            raise RuntimeError("Private company")
        source = Source(
            citation="rule",
            section="17 CFR § 227.204",
            chunk_id=call["id"],
            heading="Ad",
            url="",
            score=1,
            preview="rule",
        )
        return ToolMessage(
            content="Rule", artifact=[] if empty else [source], tool_call_id=call["id"]
        )

    local.invoke.side_effect = search

    def post(*args, **kwargs):
        if fail:
            raise httpx.ReadTimeout("Private company")
        return httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.tavily.com"),
            json={
                "results": [
                    {
                        "url": f"https://www.finra.org/{1 if repeated else client.post.call_count}",
                        "content": f"Guidance {client.post.call_count}",
                    }
                ]
            },
        )

    client = Mock()
    client.post.side_effect = post
    web = create_web_tool("test", client)
    actions = []
    for i, name in enumerate(pattern):
        tool, args = (
            (local, {"query": "same" if duplicate_query else str(i)})
            if name == "L"
            else (web, {"topic": list(Topic)[i].value})
        )
        actions.append(
            AIMessage(
                content="", tool_calls=[{"name": tool.name, "args": args, "id": str(i)}]
            )
        )
    answer = AIMessage(
        content=findings
        or ("See https://www.finra.org/1" if empty else "See 17 CFR § 227.204")
    )
    model.bind_tools.return_value = model
    model.invoke.side_effect = [*actions, answer, AIMessage(content="Simple")]
    graph = build_agent(model, local, web)
    return answer_question(AskRequest(question="ad"), graph)


def test_separate_tool_budgets():
    result = run_review("LLLWWW")
    assert len(result.sources) == len(result.web_sources) == 3
    assert result.explanation == "Simple"
    for pattern in ["W", "LLLL", "LWWWW"]:
        with pytest.raises(ValueError, match="Unauthorized"):
            run_review(pattern)


def test_web_only_and_timeout():
    result = run_review("LW", empty=True)
    assert not result.sources and result.web_sources and result.explanation == "Simple"
    result = run_review("LW", fail=True)
    assert result.sources and not result.web_sources
    assert "Live search failed" in result.answer
    assert "Private company" not in result.model_dump_json()


def test_repeated_url_keeps_original_excerpt():
    result = run_review("LWW", repeated=True)
    assert len(result.web_sources) == 1
    assert result.web_sources[0].excerpt == "Guidance 1"
    assert "no new sources" in result.answer


def test_expert_findings_pass_through_without_format_checks():
    findings = "See Rule 204 for the relevant conditions."
    result = run_review("L", findings=findings)
    assert result.findings == findings
    assert result.explanation == "Simple"


@pytest.mark.parametrize("empty,findings", [(True, "Unsupported claim"), (False, "  ")])
def test_no_sources_or_blank_findings_skip_explanation(empty, findings):
    result = run_review("L", empty=empty, findings=findings)
    assert not result.explanation
    assert all(step.node != "clarifier" for step in result.trace)
    assert "Unsupported claim" not in result.answer
    assert "couldn't establish a supported finding" in result.answer


def test_failed_web_search_preserves_local_tool():
    result = run_review("LWL", fail=True)
    assert len(result.sources) == 2
    assert "Live search failed" in result.answer
    searches = [s for s in result.trace if s.node.startswith("search_")]
    assert searches[-1].detail == "Retrieved 1 new paragraphs"
    with pytest.raises(ValueError, match="Unauthorized"):
        run_review("LWW", fail=True)


def test_repeated_web_result_preserves_local_tool():
    result = run_review("LWWL", repeated=True)
    assert len(result.sources) == 2 and len(result.web_sources) == 1
    assert "no new sources" in result.answer


def test_repeated_query_preserves_web_tool():
    result = run_review("LLW", duplicate_query=True)
    assert result.usage.local_searches == result.usage.web_searches == 1
    assert "Stopped a repeated search." in result.limitations
    assert result.web_sources
    with pytest.raises(ValueError, match="Unauthorized"):
        run_review("LLL", duplicate_query=True)


def test_failed_local_search_preserves_web_tool():
    result = run_review("LW", local_fail=True, empty=True)
    assert not result.sources and result.web_sources
    assert "Indexed search failed" in result.answer
    assert "Private company" not in result.model_dump_json()
