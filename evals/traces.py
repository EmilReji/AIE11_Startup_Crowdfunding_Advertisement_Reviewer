"""Capture application-level spans locally, independently of LangSmith delivery."""

import json
import subprocess
from datetime import UTC, datetime
from time import perf_counter

from langchain_core.callbacks import BaseCallbackHandler

from app.config import ROOT


def revision():
    def git(*args):
        return subprocess.check_output(
            ["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL, text=True
        ).strip()

    try:
        return {
            "commit": git("rev-parse", "--verify", "HEAD"),
            "dirty": bool(git("status", "--porcelain")),
        }
    except (OSError, subprocess.CalledProcessError):
        return {"commit": None, "dirty": None}


def message(msg):
    # Exclude transport headers, provider exceptions and arbitrary metadata.
    return msg.model_dump(
        mode="json",
        include={
            "type",
            "content",
            "tool_calls",
            "tool_call_id",
            "name",
            "usage_metadata",
        },
    )


class LocalTrace(BaseCallbackHandler):
    """Record graph hierarchy, chat messages and tool I/O without SDK client state."""

    run_inline = True

    def __init__(self, request_id):
        self.root = str(request_id)
        self.spans = {}
        self.started = {}

    def start(self, kind, run_id, parent_run_id, name, **data):
        self.started[run_id] = perf_counter()
        self.spans[run_id] = {
            "id": str(run_id),
            "parent": str(parent_run_id or self.root),
            "kind": kind,
            "name": name,
            "started": datetime.now(UTC).isoformat(),
            **data,
        }

    def finish(self, run_id, **data):
        if run_id in self.spans:
            self.spans[run_id].update(
                seconds=perf_counter() - self.started[run_id], **data
            )

    def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, name=None, **kwargs
    ):
        # Graph state contains mutable Turns. Save the stage, not its live objects.
        self.start(
            "chain", run_id, parent_run_id, name or (serialized or {}).get("name")
        )

    def on_chain_end(self, outputs, *, run_id, **kwargs):
        if self.spans.get(run_id, {}).get("name") == "remember" and isinstance(
            outputs, dict
        ):
            self.finish(run_id, history=outputs.get("history", []))
        else:
            self.finish(run_id)

    def on_chat_model_start(
        self, serialized, messages, *, run_id, parent_run_id=None, **kwargs
    ):
        params = kwargs.get("invocation_params") or {}
        self.start(
            "llm",
            run_id,
            parent_run_id,
            kwargs.get("name") or "chat",
            model=params.get("model") or params.get("model_name"),
            stage=(kwargs.get("metadata") or {}).get("langgraph_node"),
            prompts=[[message(m) for m in batch] for batch in messages],
        )

    def on_llm_end(self, response, *, run_id, **kwargs):
        replies = [message(g.message) for batch in response.generations for g in batch]
        self.finish(
            run_id,
            replies=replies,
            tokens=[m["usage_metadata"] for m in replies if m.get("usage_metadata")],
        )

    def on_tool_start(
        self, serialized, input_str, *, run_id, parent_run_id=None, **kwargs
    ):
        self.start(
            "tool",
            run_id,
            parent_run_id,
            (serialized or {}).get("name"),
            input=input_str,
        )

    def on_tool_end(self, output, *, run_id, **kwargs):
        self.finish(
            run_id, output=output.content if hasattr(output, "content") else str(output)
        )

    def on_chain_error(self, error, *, run_id, **kwargs):
        self.finish(run_id, error=type(error).__name__)

    on_tool_error = on_chain_error
    on_llm_error = on_chain_error


def save_trace(directory, case_id, turns):
    path = directory / "traces" / f"{case_id}.json"
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"id": case_id, "turns": turns}, indent=2, ensure_ascii=False) + "\n"
    )
    tmp.replace(path)
