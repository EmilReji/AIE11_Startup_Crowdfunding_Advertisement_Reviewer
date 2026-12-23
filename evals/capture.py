"""Record the real graph's evidence without modifying the deployed app."""

import os
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from langchain_core.messages import ToolMessage

from app import config
from app.agent import answer_question, open_agent
from app.hybrid_retrieval import CANDIDATE_DEPTH, RRF_K, TOKENIZER_VERSION
from app.schemas import AskRequest, Usage
from app.tracing import full_project, trace_mode

from .data import append, digest, freeze, keyed, read, write
from .reports import case_report
from .traces import LocalTrace, revision, save_trace


class ObservedGraph:
    """Keep the mutable Turn passed by answer_question to the real graph."""

    def __init__(self, graph, trace):
        self.trace = trace
        self.graph = graph
        self.turn = None

    def invoke(self, state, **kwargs):
        self.turn = state["turn"]
        kwargs["config"]["callbacks"].append(self.trace)
        return self.graph.invoke(state, **kwargs)


def evidence(turn):
    calls = []
    context = []
    for msg in turn.messages:
        if isinstance(msg, ToolMessage):
            if msg.artifact:
                context.append(msg.content)
            calls[-1]["result"] = msg.content
            calls[-1]["hits"] = [s.model_dump() for s in msg.artifact or []]
        else:
            calls.extend(
                {"name": c["name"], "args": c["args"]}
                for c in getattr(msg, "tool_calls", [])
            )
    return {
        "calls": calls,
        "context": context,
        "executed": turn.searches,
        "intake": turn.intake.model_dump() if turn.intake else None,
    }


def request(graph, question, thread):
    usage = Usage()
    trace = LocalTrace(usage.request_id)
    observed = ObservedGraph(graph, trace)
    start = perf_counter()
    try:
        response = answer_question(
            AskRequest(question=question, k=3), observed, thread, usage=usage
        )
    except Exception as exc:  # noqa: BLE001 - retain error class only
        result = {
            "error": type(exc).__name__,
            "seconds": perf_counter() - start,
            "usage": usage.model_dump(mode="json"),
        }
        if observed.turn:
            result["trace"] = [s.model_dump() for s in observed.turn.trace]
    else:
        result = {
            "seconds": perf_counter() - start,
            "response": response.model_dump(mode="json"),
        }
    if observed.turn:
        result.update(evidence(observed.turn))
    return result, list(trace.spans.values())


def scenario(graph, case, directory):
    thread = str(uuid4())
    setup = []
    turns = []
    for n, question in enumerate([*case.setup, case.input]):
        result, spans = request(graph, question, thread)
        target = n == len(case.setup)
        turns.append({"question": question, "target": target, "spans": spans, **result})
        save_trace(directory, case.id, turns)
        if target:
            return {"id": case.id, "setup": setup, **result}
        setup.append(result)
        if result.get("response", {}).get("outcome") != "review":
            return {
                "id": case.id,
                "setup": setup,
                "error": "SetupFailed",
                "seconds": None,
            }


def capture(directory, cases, corpus):
    if trace_mode() != "full":
        raise ValueError(
            "Use full LangSmith tracing in a separate private project for trace review"
        )
    if any(c.web == "required" for c in cases) and not os.getenv("TAVILY_API_KEY"):
        raise ValueError("A case requires live search. Configure TAVILY_API_KEY.")
    directory.mkdir(parents=True, exist_ok=True)
    frozen = [c.model_dump() for c in cases]
    freeze(directory / "cases.json", frozen)
    manifest = directory / "manifest.json"
    git = revision()
    if manifest.exists():
        # The dirty flag describes the start of the run. Unrelated edits can change it.
        git["dirty"] = read(manifest)["git"]["dirty"]
    freeze(
        manifest,
        {
            "git": git,
            "dataset": digest(frozen),
            "corpus": digest(corpus),
            "k": 3,
            "retrieval_mode": config.RETRIEVAL_MODE,
            "routing_prompt_version": config.ROUTING_PROMPT_VERSION,
            "hybrid": {
                "dense_depth": CANDIDATE_DEPTH,
                "bm25_depth": CANDIDATE_DEPTH,
                "rrf_k": RRF_K,
                "tokenizer_version": TOKENIZER_VERSION,
                "citation_boost": "best_paragraph_per_named_section",
            }
            if config.RETRIEVAL_MODE == "hybrid"
            else None,
            "chat_model": config.AGENT_MODEL,
            "embedding_model": config.MODEL,
            "web": bool(os.getenv("TAVILY_API_KEY")),
            "project": full_project(),
            "collection": config.COLLECTION,
            "app": digest(
                {
                    str(p.relative_to(config.ROOT)): p.read_text()
                    for p in sorted((config.ROOT / "app").rglob("*.py"))
                }
            ),
        },
    )
    path = directory / "captures.jsonl"
    saved = keyed(path)
    if len(saved) == len(cases):
        print("Capture already complete.")
        return
    with open_agent() as graph:
        for case in cases:
            if case.id in saved:
                continue
            result = scenario(graph, case, directory)
            result["recorded_at"] = datetime.now(UTC).isoformat()
            append(path, result)
            case_report(directory, case, {})
            print(case.id, result.get("error", "saved"), flush=True)
            if "error" in result:
                raise ValueError(
                    "Capture stopped after an error. Inspect before resuming."
                )


def worksheet(directory, cases, records):
    """Keep labels separate from the judge output for blind grading."""
    # One readable packet per case, with no judge feedback.
    packets = directory / "packets"
    packets.mkdir(exist_ok=True)
    for case in cases:
        record = records[case.id]
        write(
            packets / f"{case.id}.json",
            {
                "case": case.model_dump(),
                "answer": record.get("response", {}).get("answer"),
                "trace": record.get("response", record).get("trace"),
                "setup": record["setup"],
                "intake": record.get("intake"),
                "ordered_calls": record.get("calls"),
                "error": record.get("error"),
            },
        )
    path = directory / "review.json"
    if path.exists():
        return
    write(
        path,
        {
            c.id: {
                "request_id": records[c.id]
                .get("response", records[c.id])
                .get("usage", {})
                .get("request_id"),
                "trace_read": False,
                "mode": "",
                "note": "",
                "human_pass": None,
            }
            for c in cases
        },
    )
