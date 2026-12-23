"""Private review reports, with untrusted text displayed as literal blocks."""

from textwrap import fill, indent

from .data import read


def block(value):
    lines = str(value or "(none)").splitlines()
    return indent(
        "\n".join(fill(line, width=92, replace_whitespace=False) for line in lines),
        "    ",
        lambda _: True,
    )


def passage_label(hit):
    labels = [hit["citation"]]
    if hit.get("score") is not None:
        labels.append(f"{hit['score']:.4f}")
    if hit.get("rrf_score") is not None:
        labels.append(f"RRF {hit['rrf_score']:.6f}")
        for field, name in (("dense_rank", "dense"), ("bm25_rank", "BM25")):
            if hit.get(field) is not None:
                labels.append(f"{name} #{hit[field]}")
    return " · ".join(labels)


def case_report(directory, case, links):
    data = read(directory / "traces" / f"{case.id}.json")
    parts = [
        f"# {case.id} · Blind review",
        f"[Local trace](../traces/{case.id}.json) · [Label sheet](../review.json)",
        "## Expected behavior",
        block(f"{case.route} · web {case.web} · {', '.join(case.sections)}"),
        block(case.expected_output),
    ]
    for i, turn in enumerate(data["turns"], 1):
        response = turn.get("response", {})
        usage = response.get("usage", turn.get("usage", {}))
        key = usage["request_id"]
        remote = links.get(key, {})
        url = remote.get("url")
        label = "Scored request" if turn["target"] else f"Setup {i}"
        parts += [
            f"## {label}",
            f"Request `{key}` · LangSmith {remote.get('status', 'unchecked')}",
            block(turn["question"]),
            "### Intake",
            block(turn.get("intake")),
            "### Answer",
            block(response.get("answer") or turn.get("error")),
            block(
                f"Outcome {response.get('outcome', 'error')} · {turn['seconds']:.2f} s · "
                f"{usage['input_tokens']} input / {usage['output_tokens']} output tokens"
            ),
            "### Activity (elapsed milliseconds)",
            block(
                "\n".join(
                    f"{s['elapsed_ms']:>6}  {s['node']}  {s['detail']}"
                    for s in response.get("trace", turn.get("trace", []))
                )
            ),
        ]
        if url and url.startswith("https://") and not any(c in url for c in "<>\r\n"):
            parts.append(f"[Open private LangSmith trace](<{url}>)")
        parts.append("### Model and tool durations")
        parts.append(
            block(
                "\n".join(
                    f"{s.get('seconds', 0):.3f} s  {s.get('stage') or s['name']}  {s.get('error', '')}"
                    for s in turn["spans"]
                    if s["kind"] in ("llm", "tool")
                )
            )
        )
        for index, call in enumerate(turn.get("calls", []), 1):
            parts.extend(
                [f"### Search {index}", block(f"{call['name']} {call['args']}")]
            )
            for hit in call.get("hits", []):
                if "chunk_id" in hit:
                    parts.append(block(f"{passage_label(hit)}\n{hit['preview']}"))
                else:
                    parts.append(
                        block(f"{hit['publisher']} · {hit['url']}\n{hit['excerpt']}")
                    )
            if not call.get("hits"):
                parts.append(block(call.get("result")))
    folder = directory / "reports"
    folder.mkdir(exist_ok=True)
    (folder / f"{case.id}.md").write_text("\n\n".join(parts) + "\n")
