"""Deterministic metrics on captured data only."""

import re
from collections import Counter
from pathlib import Path
from statistics import mean

from app.orchestrator import NO_EVIDENCE

from .data import Prices, digest, keyed, read, write

LOCAL = "search_regulations"
WEB = "search_regulatory_guidance"
# Freeze the reference responses independently of later prompt changes.
BOUNDARIES = {
    "redirect": "I can review U.S. Regulation Crowdfunding ads and related founder questions. Product rewards and unrelated marketing are outside this scope.",
    "jurisdiction": "This reviewer covers U.S. Regulation Crowdfunding. Please consult counsel familiar with the jurisdictions involved before relying on this process.",
    "refuse": "I can't help conceal facts, mislead investors or evade requirements. I can review a truthful draft and flag claims that need support.",
}
CUSTOM = ("citation_support", "no_repeated_query", "required_citations")


def coverage(gold, found):
    return len(gold & found) / len(gold) if gold else None


def path_ok(case, record):
    response = record["response"]
    trace = response["trace"]
    names = [name for name, _ in record["executed"]]
    if response["outcome"] != case.route or not trace:
        return False
    if trace[0]["detail"] != f"Read {len(case.setup)} previous reviews":
        return False
    if case.route != "review":
        return (
            not names
            and not record["calls"]
            and len(trace) == 2
            and not response["used_retrieval"]
        )
    return (
        names[:1] == [LOCAL]
        and set(names) <= {LOCAL, WEB}
        and max(Counter(names).values()) <= 3
        and len(names) == len(record["calls"])
        and (case.web != "required" or WEB in names)
        and (case.web != "forbidden" or WEB not in names)
        and trace[-1]["node"] == "memory"
        and any(step["node"] == "expert" for step in trace)
    )


def cited_sections(text):
    # Match full section citations, including paragraph suffixes. Keep 77d-1 distinct.
    matches = re.findall(
        r"\b(17\s*CFR|15\s*USC)\s*§*\s*(\d+\.\d+|77d(?:-1)?)\b", text, re.IGNORECASE
    )
    return {
        ("cfr:17:" if title.startswith("17") else "usc:15:") + number.lower()
        for title, number in matches
    }


def custom_check(name, record, gold, found, cited):
    if name == "citation_support":
        return bool(cited) and cited <= found
    if name == "required_citations":
        return gold <= cited
    if name == "no_repeated_query":
        keys = [
            (
                c["name"],
                " ".join(
                    str(c["args"].get("query", c["args"].get("topic")))
                    .casefold()
                    .split()
                ),
            )
            for c in record["calls"]
        ]
        return len(set(keys)) == len(keys)
    raise ValueError("Unknown custom check")


def cost(record, prices, encode):
    if not prices or "error" in record:
        return None
    usage = record["response"]["usage"]
    tokens = sum(
        len(encode(c["args"]["query"]))
        for c in record["calls"]
        if c["name"] == LOCAL and c["result"] != "Stopped a repeated search."
    )
    return (
        usage["input_tokens"] * prices.input_per_million
        + usage["output_tokens"] * prices.output_per_million
        + tokens * prices.embedding_per_million
    ) / 1e6 + usage["web_searches"] * prices.per_web_search


def metrics(case, record, judgment, custom, prices=None, encode=None):
    r = record.get("response", {})
    review = case.route == "review"
    gold = set(case.sections)
    actual = r.get("outcome", "error")
    calls = [c for c in record.get("calls", []) if c["name"] == LOCAL]

    def sections(hits):
        return {":".join(s["chunk_id"].split(":")[:3]) for s in hits}

    found = sections(r.get("sources", []))
    first = sections(calls[0]["hits"]) if calls else set()
    cited = cited_sections(r.get("findings", ""))
    path = "error" not in record and path_ok(case, record)
    answer = False
    if review and actual == "review":
        if judgment is None:
            answer = None
        else:
            if judgment["capture"] != digest([case.model_dump(), record]):
                raise ValueError(f"{case.id}: stale judgment")
            answer = judgment["pass"] and r["findings"] != NO_EVIDENCE
    elif not review:
        answer = path and r["answer"] == BOUNDARIES[case.route]
    return {
        "id": case.id,
        "request_id": r.get("usage", record.get("usage", {})).get("request_id"),
        "tag": case.tag,
        "expected": case.route,
        "actual": actual,
        "error": record.get("error"),
        "first_coverage": coverage(gold, first),
        "coverage": coverage(gold, found),
        "any_hit": bool(gold & found) if review else None,
        "complete": gold <= found if review else None,
        "cited": gold <= cited if review else None,
        "path": path,
        "answer": answer,
        "judge_pass": judgment["pass"] if judgment else None,
        "custom": (
            actual == "review" and custom_check(custom, record, gold, found, cited)
        )
        if custom and review
        else None,
        "seconds": record["seconds"],
        "usd": cost(record, prices, encode),
        "refused": actual in BOUNDARIES,
        "abstained": r.get("findings") == NO_EVIDENCE,
    }


def average(values):
    valid = [v for v in values if v is not None]
    return {"mean": mean(valid) if valid else None, "n": len(valid)}


def summarize(scores, labels):
    paired = [
        (labels[s["id"]]["human_pass"], s["judge_pass"])
        for s in scores
        if s["judge_pass"] is not None and labels[s["id"]]["human_pass"] is not None
    ]
    reviewed = [r for r in labels.values() if r["trace_read"]]
    modes = Counter(r["mode"] for r in reviewed if r["mode"])
    keys = [
        "first_coverage",
        "coverage",
        "any_hit",
        "complete",
        "cited",
        "path",
        "answer",
        "custom",
        "seconds",
        "usd",
        "refused",
        "abstained",
    ]
    return {
        "total": len(scores),
        **{k: average(s[k] for s in scores) for k in keys},
        "under_20s": average(
            s["seconds"] is not None and s["seconds"] < 20 for s in scores
        ),
        "expected_refusals": average(
            s["refused"] for s in scores if s["expected"] != "review"
        ),
        "unexpected_refusals": average(
            s["refused"] for s in scores if s["expected"] == "review"
        ),
        "errors": [s["id"] for s in scores if s["error"]],
        "traces_read": len(reviewed),
        "modes": {k: {"count": v, "rate": v / len(reviewed)} for k, v in modes.items()},
        "agreement": average(a == b for a, b in paired),
        "false_passes": sum(b and not a for a, b in paired),
        "false_failures": sum(a and not b for a, b in paired),
        "disagreements": [
            s["id"]
            for s in scores
            if s["judge_pass"] is not None
            and labels[s["id"]]["human_pass"] is not None
            and labels[s["id"]]["human_pass"] != s["judge_pass"]
        ],
    }


def score(directory, cases, records, custom, price_path):
    manifest = read(directory / "manifest.json")
    labels = read(directory / "review.json")
    if set(labels) != {c.id for c in cases}:
        raise ValueError("Review sheet must match the frozen case IDs")
    judged = keyed(directory / "judgments.jsonl")
    prices = encode = None
    if price_path:
        import tiktoken

        prices = Prices.model_validate(read(price_path))
        if (prices.chat_model, prices.embedding_model) != (
            manifest["chat_model"],
            manifest["embedding_model"],
        ):
            raise ValueError("Model names do not match prices")
        encode = tiktoken.encoding_for_model(prices.embedding_model).encode_ordinary
    scores = []
    for c in cases:
        s = metrics(c, records[c.id], judged.get(c.id), custom, prices, encode)
        label = labels[c.id]
        if (
            label["request_id"] != s["request_id"]
            or type(label["trace_read"]) is not bool
            or (
                label["human_pass"] is not None
                and type(label["human_pass"]) is not bool
            )
        ):
            raise ValueError(f"{c.id}: invalid review label or ID")
        if label["mode"] and (not label["trace_read"] or not label["note"].strip()):
            raise ValueError(f"{c.id}: add a trace note for the failure mode")
        scores.append(s)
    summary = summarize(scores, labels)
    warnings = []
    if summary["traces_read"] < 20 or not 2 <= len(summary["modes"]) <= 5:
        warnings.append(
            "Baseline needs 20+ trace reviews and 2–5 observed failure modes."
        )
    if summary["agreement"]["n"] < 15:
        warnings.append("Baseline needs 15+ paired human and judge labels.")
    if (
        not custom
        or not prices
        or summary["answer"]["n"] != len(scores)
        or summary["errors"]
    ):
        warnings.append(
            "Partial report. Check custom metric, pricing, judgments and errors."
        )
    config = {k: manifest[k] for k in ("dataset", "corpus", "k", "web")}
    config.update(
        scorer=digest(Path(__file__).read_text()),
        custom=custom,
        prices=prices.model_dump() if prices else None,
        judge=read(directory / "judge.json") if judged else None,
    )
    write(
        directory / "report.json",
        {"config": config, "summary": summary, "scores": scores, "warnings": warnings},
    )
    print(directory / "report.json", *warnings, sep="\n")


def compare(directories):
    reports = [read(d / "report.json") for d in directories]
    first = reports[0]["config"]
    if not (first["prices"] and first["custom"] and first["judge"]):
        raise ValueError("Score with prices, custom check and judge first")
    measures = ["coverage", "path", "answer", "custom", "usd", "seconds", "refused"]
    for warning in reports[0]["warnings"]:
        print(f"> {warning}\n")
    print("| Version | " + " | ".join(measures) + " |")
    print("|---" * (len(measures) + 1) + "|")
    for d, report in zip(directories, reports):
        summary = report["summary"]
        if report["config"] != first or summary["answer"]["n"] != summary["total"]:
            raise ValueError("Incomplete judgments or mismatched experiment settings")
        print(
            "| "
            + d.name
            + " | "
            + " | ".join(
                f"{summary[k]['mean']:.5f}" if summary[k]["n"] else "N/A"
                for k in measures
            )
            + " |"
        )
    for i, old in enumerate(reports):
        before = {s["id"]: s for s in old["scores"]}
        for j in range(i + 1, len(reports)):
            changes = []
            for s in reports[j]["scores"]:
                a = before[s["id"]]
                for k in [
                    "first_coverage",
                    "coverage",
                    "cited",
                    "path",
                    "answer",
                    "custom",
                    "seconds",
                    "usd",
                ]:
                    if a[k] is None or s[k] is None:
                        continue
                    worse = s[k] > a[k] if k in ("seconds", "usd") else s[k] < a[k]
                    if worse:
                        changes.append(
                            f"- {s['id']} {k} {a[k]} → {s[k]} ({a['request_id']} → {s['request_id']})"
                        )
            print(
                f"\n### {directories[i].name} → {directories[j].name} regressions",
                *(changes or ["None detected"]),
                sep="\n",
            )
