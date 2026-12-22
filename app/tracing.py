import logging
import os
from datetime import timedelta

from langsmith.run_trees import RunTree

from .config import AGENT_MODEL, MODEL

logger = logging.getLogger(__name__)


def tracing_enabled():
    return (
        bool(os.getenv("LANGSMITH_API_KEY"))
        and os.getenv("LANGSMITH_TRACING", "").lower() == "true"
    )


def export_trace(turn, usage, error=None):
    if not tracing_enabled():
        return
    try:
        run = RunTree(
            id=usage.request_id,
            name="Reg CF review",
            project_name=os.getenv("LANGSMITH_PROJECT") or "reg-cf",
            start_time=turn.started,
            inputs={
                "model": AGENT_MODEL,
                "embedding_model": MODEL,
                "k": turn.request.k,
            },
        )
        start = turn.started
        for step in turn.trace:
            end = turn.started + timedelta(milliseconds=step.elapsed_ms)
            child = run.create_child(
                step.node,
                run_type="tool" if step.node.startswith("search_") else "chain",
                start_time=start,
                inputs={},
            )
            child.end(outputs={"activity": step.detail}, end_time=end)
            start = end
        run.end(
            outputs={
                "outcome": turn.response.outcome if turn.response else "error",
                "usage": usage.model_dump(mode="json"),
                "chunks": list(turn.sources),
                "publishers": [s.publisher for s in turn.web_sources.values()],
            },
            error=error,
        )
        run.post(exclude_child_runs=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Trace export failed (%s)", type(exc).__name__)
