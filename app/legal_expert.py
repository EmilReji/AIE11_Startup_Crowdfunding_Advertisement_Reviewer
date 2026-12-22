from langchain_core.messages import ToolMessage

from .orchestrator import NO_EVIDENCE, prompt

RESEARCH = """Research the founder's request. Search the indexed corpus first with a focused
regulatory query, omitting company names, identifiers and private figures. Refine only for a
missing provision. Use live search when requested, for updates or supplementary SEC/FINRA
guidance. Check dates and authorship. A hosted filing or third-party statement is not
agency guidance. Distinguish excerpts from rules. Cite web guidance by exact supplied URL.
Each tool has three attempts. Stop when sufficient or when a missing founder fact is essential.
Check the actual wording of the draft against the evidence. State supported findings concisely.
Cite each legal claim inline using the exact supplied section or paragraph citation.
Use full citations like 17 CFR § 227.204(b) or 15 USC § 77d-1.
Read surrounding conditions, definitions and exceptions. Identify gaps, conflicts and
missing facts. Do not invent sources. Use only evidence from this turn. No follow-up questions."""

SEARCH_LIMIT = 3


def available(tools, turn):
    if not turn.searches:
        return tools[:1]
    names = [name for name, _ in turn.searches]
    return [
        tool
        for tool in tools
        if tool.name not in turn.disabled_tools
        and names.count(tool.name) < SEARCH_LIMIT
    ]


def research(model, tools, turn):
    if not turn.messages:
        turn.messages = prompt(RESEARCH, turn.context())
    permitted = available(tools, turn)
    chat = model
    if permitted:
        options = {} if turn.searches else {"tool_choice": tools[0].name}
        chat = model.bind_tools(permitted, parallel_tool_calls=False, **options)
    reply = chat.invoke(turn.messages)
    if reply.invalid_tool_calls or len(reply.tool_calls) > 1:
        raise ValueError("Expected one valid search")
    turn.messages.append(reply)
    if not reply.tool_calls:
        if not turn.searches:
            raise ValueError("Model skipped the required search")
        turn.findings = reply.text.strip()
        if not (turn.sources or turn.web_sources) or not turn.findings:
            turn.findings = NO_EVIDENCE
        if len(tools) == 1:
            turn.limitations.append(
                "Live guidance is unavailable. Only the indexed snapshot was searched."
            )
        turn.record("expert", "Completed evidence review")
    return {"turn": turn}


def retrieve(tools, turn):
    call = turn.messages[-1].tool_calls[0]
    tool = next((t for t in available(tools, turn) if t.name == call["name"]), None)
    if tool is None:
        raise ValueError("Unauthorized search")
    local = tool is tools[0]
    query = call["args"]["query" if local else "topic"].strip()
    if not query or len(query) > 500:
        raise ValueError("Invalid query")
    key = (tool.name, " ".join(query.casefold().split()))
    config = {
        "configurable": {
            "k": turn.request.k,
            "seen_sections": list({s.section for s in turn.sources.values()}),
        }
    }
    target = turn.sources if local else turn.web_sources
    before = len(target)
    limitation = None
    if key in turn.searches:
        limitation = "Stopped a repeated search."
    else:
        turn.searches.append(key)
        try:
            message = tool.invoke(call, config=config)
            if not local:
                fresh = [s for s in message.artifact if s.url not in target]
                if fresh:
                    message.content = "\n".join(s.model_dump_json() for s in fresh)
            for source in message.artifact:
                target.setdefault(source.chunk_id if local else source.url, source)
            if before and len(target) == before:
                limitation = "Further research returned no new sources."
        except Exception:  # noqa: BLE001 - provider errors may contain sensitive data
            label = "Indexed" if local else "Live"
            limitation = f"{label} search failed. Evidence may be incomplete."
    if limitation:
        turn.disabled_tools.add(tool.name)
        turn.limitations.append(limitation)
        message = ToolMessage(content=limitation, tool_call_id=call["id"])
    turn.messages.append(message)
    count = len(target) - before
    unit = "paragraphs" if local else "guidance excerpts"
    turn.record(tool.name, limitation or f"Retrieved {count} new {unit}")
    return {"turn": turn}
