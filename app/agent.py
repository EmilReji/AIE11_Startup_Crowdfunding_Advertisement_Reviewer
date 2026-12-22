"""Shared review workflow for the browser and CLI."""

import argparse
import os
from contextlib import closing, contextmanager
from uuid import uuid4

import httpx
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from .config import AGENT_MODEL
from .embeddings import create_embeddings
from .legal_expert import research, retrieve
from .memory import SessionSaver
from .orchestrator import assemble, clarify, remember, route_request
from .retrieval import create_search_tool
from .schemas import AskRequest, AskResponse, Usage
from .state import ReviewState, Turn
from .tracing import export_trace
from .vector_store import CorpusStatus, connect_qdrant
from .web_search import create_web_tool


def build_agent(model, search, web=None):
    tools = [search, web] if web else [search]
    graph = StateGraph(ReviewState)
    graph.add_node("intake", lambda state: route_request(model, state))
    graph.add_node("expert", lambda state: research(model, tools, state["turn"]))
    graph.add_node("tools", lambda state: retrieve(tools, state["turn"]))
    graph.add_node("clarifier", lambda state: clarify(model, state["turn"]))
    graph.add_node("assemble", lambda state: assemble(model, state["turn"]))
    graph.add_node("remember", remember)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake",
        lambda state: "expert" if state["turn"].intake.decision == "review" else END,
        ["expert", END],
    )
    graph.add_conditional_edges(
        "expert",
        lambda state: "clarifier" if state["turn"].findings else "tools",
        ["tools", "clarifier"],
    )
    graph.add_edge("tools", "expert")
    graph.add_edge("clarifier", "assemble")
    graph.add_edge("assemble", "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=SessionSaver())


@contextmanager
def open_agent(status: CorpusStatus | None = None):
    embedder = create_embeddings()
    with closing(connect_qdrant()) as client, httpx.Client() as http:
        key = os.getenv("TAVILY_API_KEY")
        search = create_search_tool(client, embedder, status=status)
        yield build_agent(
            ChatOpenAI(model=AGENT_MODEL, timeout=25, max_retries=0, max_tokens=1600),
            search,
            create_web_tool(key, http) if key else None,
        )


def answer_question(request: AskRequest, graph, thread_id=None) -> AskResponse:
    turn = Turn(request)
    tokens = UsageMetadataCallbackHandler()
    usage = Usage()
    error = None
    try:
        with tracing_context(enabled=False):
            graph.invoke(
                {"turn": turn},
                config={
                    "configurable": {"thread_id": thread_id or str(uuid4())},
                    "callbacks": [tokens],
                },
                durability="exit",
            )
        if turn.response.outcome == "review":
            turn.record("memory", "Saved this review for follow-ups")
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        usage.latency_ms = turn.elapsed_ms()
        for counts in tokens.usage_metadata.values():
            usage.input_tokens += counts["input_tokens"]
            usage.output_tokens += counts["output_tokens"]
        usage.local_searches = sum(
            name == "search_regulations" for name, _ in turn.searches
        )
        usage.web_searches = len(turn.searches) - usage.local_searches
        export_trace(turn, usage, error)
    turn.response.trace = turn.trace
    turn.response.usage = usage
    return turn.response


def ask(question: str) -> str:
    request = AskRequest(question=question)
    with open_agent() as graph:
        response = answer_question(request, graph)
    if not response.sources and not response.web_sources:
        return response.answer
    sections = {s.section: s.url for s in response.sources}
    sections.update({s.title: s.url for s in response.web_sources})
    links = "\n".join(f"{citation}  {url}" for citation, url in sections.items())
    return f"{response.answer}\n\nRetrieved sources\n{links}"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ask a question about Regulation Crowdfunding"
    )
    parser.add_argument("question", help="Enclose the question in quotes")
    args = parser.parse_args()
    try:
        answer = ask(args.question)
    except (ValueError, FileNotFoundError) as exc:
        parser.exit(1, f"{exc}\n")
    except Exception as exc:  # noqa: BLE001 - avoid printing provider credential details
        parser.exit(
            1,
            f"{type(exc).__name__}. Check Qdrant connectivity, API access and AGENT_MODEL.\n",
        )
    print(answer)


if __name__ == "__main__":
    main()
