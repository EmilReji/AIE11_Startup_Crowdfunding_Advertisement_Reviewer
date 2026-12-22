import logging
import os
from contextlib import ExitStack, contextmanager
from datetime import timedelta

from langsmith import run_trees, tracing_context
from langsmith.run_trees import RunTree

from .config import AGENT_MODEL, MODEL

logger = logging.getLogger(__name__)


def tracing_enabled():
    return (
        bool(os.getenv("LANGSMITH_API_KEY"))
        and os.getenv("LANGSMITH_TRACING", "").lower() == "true"
    )


def sanitized_project():
    return os.getenv("LANGSMITH_PROJECT", "").strip() or "reg-cf"


def full_project():
    return os.getenv("LANGSMITH_FULL_PROJECT", "").strip() or "reg-cf-evaluation"


def trace_mode():
    if not tracing_enabled():
        return "off"
    mode = os.getenv("LANGSMITH_TRACE_MODE", "sanitized").strip().lower()
    if mode == "full" and full_project().casefold() != sanitized_project().casefold():
        return "full"
    return "sanitized"


class ReviewTraceClient:
    """Filter SDK error fields before root and nested runs reach the shared client."""

    def __init__(self):
        self.client = run_trees.get_cached_client()

    @staticmethod
    def send(write, fields):
        if fields.get("error"):
            fields["error"] = "Run failed"
        if fields.get("events"):
            # Retry events may contain the original exception message.
            fields["events"] = [
                event for event in fields["events"] if event.get("name") != "retry"
            ]
        try:
            return write(**fields)
        except Exception as exc:
            if not fields.get("parent_run_id"):
                raise
            # Keep callback handlers from logging raw transport errors.
            logger.warning("Child trace export failed (%s)", type(exc).__name__)

    def create_run(self, **fields):
        return self.send(self.client.create_run, fields)

    def update_run(self, **fields):
        return self.send(self.client.update_run, fields)

    def flush(self):
        return self.client.flush()


@contextmanager
def full_trace(turn, usage, thread_id):
    with ExitStack() as stack:
        try:
            project = full_project()
            client = ReviewTraceClient()
            run = RunTree(
                name="Reg CF review",
                id=usage.request_id,
                project_name=project,
                client=client,
                start_time=turn.started,
                inputs=turn.request.model_dump(),
                extra={
                    "metadata": {
                        "thread_id": thread_id,
                        "model": AGENT_MODEL,
                        "embedding_model": MODEL,
                    }
                },
            )
            run.post()
            stack.enter_context(
                tracing_context(
                    enabled=True, project_name=project, parent=run, client=client
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Trace setup failed (%s)", type(exc).__name__)
            run = None

        if run is None:
            with tracing_context(enabled=False):
                yield
            return

        # Never retry the review or mask its exception if finalization fails.
        completed = False
        try:
            yield
            completed = True
        finally:
            try:
                if completed:
                    run.end(outputs=turn.response.model_dump(mode="json"))
                else:
                    run.end(error="Run failed")
                run.patch()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Trace finalization failed (%s)", type(exc).__name__)


@contextmanager
def trace_review(turn, usage, thread_id):
    mode = trace_mode()
    if mode == "full":
        with full_trace(turn, usage, thread_id):
            yield
        return

    error = None
    try:
        with tracing_context(enabled=False):
            yield
    except Exception as exc:
        error = type(exc).__name__
        raise
    finally:
        if mode == "sanitized":
            export_trace(turn, usage, error)


def export_trace(turn, usage, error=None):
    if trace_mode() != "sanitized":
        return
    try:
        run = RunTree(
            id=usage.request_id,
            name="Reg CF review",
            project_name=sanitized_project(),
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
