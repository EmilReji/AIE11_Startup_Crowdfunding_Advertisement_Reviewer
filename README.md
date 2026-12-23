# Startup Crowdfunding Advertisement Reviewer

Review a synthetic or redacted US Regulation Crowdfunding draft, read the cited findings, and answer follow-up questions in the same browser. The founder makes the publishing decision. The indexed text is a snapshot and this prototype cannot certify compliance.

## Other Documentation

See TASKS_DOCUMENTATION.md for the project write-up and supporting evidence.

See INSTRUCTIONS.md for the original instructions used for TASKS_DOCUMENTATION.md.

## Run locally

Use uv and Python 3.12–3.14. Choose embedded Qdrant, a local Docker container, or a managed Qdrant server.

1. Run `sh scripts/setup.sh`. Copy `.env.example` to `.env` if you do not already have one. Set `OPENAI_API_KEY` and, for live guidance, `TAVILY_API_KEY`. Keep keys on the server. Model calls, embedding and live search can incur charges.
2. Choose one Qdrant destination in `.env`. For local Docker use `docker compose up -d qdrant`. For embedded storage unset `QDRANT_URL` and `QDRANT_API_KEY` and set `QDRANT_PATH=data/qdrant_storage`. Only one process can open an embedded store at a time. For a managed server, set its HTTPS URL and API key instead.
3. Reuse an index matching the [current corpus](data/README.md) of 25 sections and 507 paragraphs, including § 230.241. For a new or outdated index, verify the destination and collection name, then run `uv run python -m app.ingestion`. This embeds all 507 paragraphs.
4. Run `uv run python -m app`. Check [health](http://127.0.0.1:8000/health) for `agent_ready: true` and open the [reviewer](http://127.0.0.1:8000/). At startup, the app checks Qdrant against the local sections. Health reports `corpus_ready`, `expected_points` and `indexed_points` from that check. Restart after reindexing. Credential flags do not test provider connectivity.

Try “Review our proposed video notice for a US Reg CF offering. Check SEC guidance on video.” Follow up with the filing stage and proposed copy. The CLI runs one independent turn with `uv run python -m app.agent "Can my offering notice be a video?"`.

## How reviews work

FastAPI serves the browser and accepts `POST /ask` with a question and optional paragraph count `k` (default 3). The orchestrator routes requests and selects relevant facts. The expert searches Qdrant first, expands unique sections, and can consult SEC and FINRA material via Tavily. Each tool has up to three attempts per turn. A failure, repeated query or follow-up that adds no new sources stops only that tool for the turn. The clarifier explains the findings separately, then the orchestrator adds questions and limitations. The response includes sources, activity, chat token usage and elapsed time.

OpenAI receives the review context and embedding queries. Tavily receives only predefined public topics. Four recent reviews supply context within one process. Browser tabs share an HTTP-only session cookie. Use **New conversation** (`DELETE /session`) to clear server memory. Sessions also expire after 30 minutes of inactivity or on restart. Reloading clears the display but can preserve server context. Use redacted examples even when tracing is disabled.

### Task 6 options

Set these independently in the shell or root `.env` and restart. Unknown values stop startup.

- `RETRIEVAL_MODE=dense` (default) uses Qdrant alone. `hybrid` also searches citations, headings and text with [BM25](app/hybrid_retrieval.py) to help find exact identifiers missed by dense search. Each local call combines up to ten paragraphs per list using reciprocal rank fusion, then expands only the top `k` matches. The local index builds once per search tool from the same corpus. No reindexing is needed.
- `ROUTING_PROMPT_VERSION=baseline` (default) uses the original intake instructions. `expanded` asks the [orchestrator](app/orchestrator.py) to review relevant questions without draft copy and preserve missing facts, including unknown jurisdiction.

The keyword list promotes the highest-scoring paragraph from each explicitly named section, preserving BM25 order among promoted hits. Supported shorthand includes `Rule 204` and `Rule 241`. The remaining paragraphs keep their BM25 order.

Try both locally with `RETRIEVAL_MODE=hybrid ROUTING_PROMPT_VERSION=expanded uv run python -m app`. In hybrid responses, `score` is dense similarity or null for keyword-only hits. `dense_rank` and `bm25_rank` are one-based when present, with `bm25_rank` measured after promotion. Each list contributes `1 / (60 + rank)` to `rrf_score`. The similarity target applies only to observed dense scores.

### LangSmith tracing

Set `LANGSMITH_TRACING=true` and provide `LANGSMITH_API_KEY` to enable tracing. Check `trace_mode` at `/health` and match a review to its LangSmith run using `usage.request_id`.

- `sanitized` (default) exports activity summaries, source identifiers, publishers, timing and usage. Step inputs are intentionally empty.
- `full` captures prompts, conversation history, model calls, tool inputs, retrieved text and answers. Use synthetic data in a private environment. Clearing the app session does not delete exported traces.

Sanitized traces use `LANGSMITH_PROJECT` (default `reg-cf`). Full traces use `LANGSMITH_FULL_PROJECT` (default `reg-cf-evaluation`). If the names match, the app falls back to sanitized tracing. Full traces replace exception details with a generic failure message. Reviews can still complete if trace export fails.

To run a local evaluation with the API key in `.env`, start the app with the private project selected.

```sh
LANGSMITH_TRACING=true LANGSMITH_TRACE_MODE=full LANGSMITH_FULL_PROJECT=reg-cf-evaluation uv run python -m app
```

Set `LANGSMITH_TRACING=false` to turn tracing off. Unrecognized mode values fall back to `sanitized` when tracing is enabled.

## Evaluations

Follow the [DeepEval runbook](evals/README.md) for dataset review, private trace capture, human labels, G-Eval and version comparisons. Live stages require explicit opt-in and can incur charges.

## Local checks

```sh
uv run python -m pytest -q
uv run ruff check app tests
uv run ruff format --check app tests
```

See [INSTRUCTIONS.md](INSTRUCTIONS.md) for the original certification requirements.

## Public demo

Follow the [Render Free deployment guide](DEPLOYMENT.md) for Qdrant Cloud setup, the [Blueprint](render.yaml), request limits and release checks. Hosted reviews start paused.
