"""Check remote trace completeness without replaying any application request."""

from datetime import UTC, datetime
from time import sleep

from langsmith import run_trees

from .data import Case, read, write
from .reports import case_report


def check_turn(client, project_id, turn):
    usage = turn.get("response", turn)["usage"]
    key = usage["request_id"]
    result = {"request_id": key, "target": turn["target"], "status": "missing"}
    expected = {
        s["id"]: s["kind"]
        for s in turn["spans"]
        if s["kind"] in ("llm", "tool")
        or s["name"]
        in (
            "LangGraph",
            "intake",
            "expert",
            "tools",
            "clarifier",
            "assemble",
            "remember",
        )
    }
    try:
        remote = {
            str(r.id): r
            for r in client.list_runs(project_id=project_id, trace_id=key)
            if str(r.trace_id) == key
        }
        if key not in remote:
            return result
        root = remote[key]
        problems = []
        if root.name != "Reg CF review" or root.parent_run_id or not root.end_time:
            problems.append("invalid or unfinished root")
        if (root.inputs or {}).get("question") != turn["question"]:
            problems.append("missing or different request")
        if "error" in turn:
            if not root.error:
                problems.append("missing root error")
        elif (root.outputs or {}).get("usage", {}).get("request_id") != key or (
            root.outputs or {}
        ).get("answer") != turn["response"]["answer"]:
            problems.append("missing or different response")
        if not any(kind == "llm" for kind in expected.values()):
            problems.append("no local model calls")
        for id_, kind in expected.items():
            span = remote.get(id_)
            if (
                not span
                or span.run_type != kind
                or not span.end_time
                or str(span.parent_run_id) not in remote
            ):
                problems.append(f"missing or incomplete {kind} {id_}")
            elif kind in ("llm", "tool") and (
                not span.inputs or not (span.outputs or span.error)
            ):
                problems.append(f"missing input or output {id_}")
        result.update(
            status="incomplete" if problems else "verified",
            issues=problems,
            expected_children=len(expected),
            remote_children=len(remote) - 1,
        )
        try:
            result["url"] = client.get_run_url(run=root, project_id=project_id)
        except Exception as exc:  # noqa: BLE001 - links are optional
            result["url_error"] = type(exc).__name__
    except Exception as exc:  # noqa: BLE001 - never persist transport details
        result.update(status="unavailable", error=type(exc).__name__)
    return result


def verify(directory):
    project = read(directory / "manifest.json")["project"]
    cases = [Case.model_validate(row) for row in read(directory / "cases.json")]
    try:
        client = run_trees.get_cached_client()
        client.flush()
        project_id = client.read_project(project_name=project).id
    except Exception as exc:  # noqa: BLE001 - keep local review available
        project_id = None
        reason = type(exc).__name__
    checks = []
    for case in cases:
        path = directory / "traces" / f"{case.id}.json"
        if not path.exists():
            checks.append({"id": case.id, "status": "missing_local"})
            continue
        turns = read(path)["turns"]
        for turn in turns:
            if project_id is None:
                result = {
                    "status": "unavailable",
                    "error": reason,
                    "target": turn["target"],
                    "request_id": turn.get("response", turn)["usage"]["request_id"],
                }
            else:
                result = check_turn(client, project_id, turn)
                if result["status"] in ("missing", "incomplete"):
                    sleep(1)
                    result = check_turn(client, project_id, turn)
            checks.append({"id": case.id, **result})
        if not any(t["target"] for t in turns):
            checks.append({"id": case.id, "status": "target_not_run"})
        case_report(
            directory, case, {r["request_id"]: r for r in checks if "request_id" in r}
        )
    passed = sum(r["status"] == "verified" for r in checks)
    write(
        directory / "trace_verification.json",
        {
            "project": project,
            "checked_at": datetime.now(UTC).isoformat(),
            "verified": passed,
            "total": len(checks),
            "checks": checks,
        },
    )
    print(
        f"LangSmith verified {passed}/{len(checks)}. See {directory / 'trace_verification.json'}"
    )
    return passed == len(checks)
