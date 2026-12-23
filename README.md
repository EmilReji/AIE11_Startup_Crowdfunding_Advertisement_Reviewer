# Startup Crowdfunding Advertisement Reviewer

Founders can paste a draft ad or ask a question about U.S. Regulation Crowdfunding. The reviewer explains its findings, shows the passages it retrieved and asks about missing details. Use fictional or redacted examples. The source library is a snapshot, and the reviewer cannot establish current law or certify compliance. Verify the sources with qualified counsel before publishing.

## Other Documentation

- [Project write-up and supporting evidence](TASKS_DOCUMENTATION.md)
- [Original certification requirements](INSTRUCTIONS.md)
- [Regulatory corpus and ingestion](data/README.md)
- [Evaluation guide](evals/README.md)
- [Deployment guide](DEPLOYMENT.md)

## Run locally

Install uv and use Python 3.12–3.14. Run commands from the repository root.

```sh
sh scripts/setup.sh
test -f .env || cp .env.example .env
```

Set `OPENAI_API_KEY` in `.env` for embeddings and reviews. Add `TAVILY_API_KEY` to enable searches of SEC and FINRA websites. Keep credentials on the server. Embeddings, reviews and web searches can incur charges. Shell variables take precedence over `.env`.

### Choose one Qdrant destination

| Storage | Configuration |
| --- | --- |
| Docker | Keep the example `QDRANT_URL=http://127.0.0.1:6333` and run `docker compose up -d qdrant`. |
| Embedded | Remove `QDRANT_URL` and `QDRANT_API_KEY` and set `QDRANT_PATH=data/qdrant_storage`. Only one process can use this directory at a time. |
| Managed server | Set `QDRANT_URL` to the HTTPS endpoint and supply `QDRANT_API_KEY`. Leave `QDRANT_PATH` unset. |

### Index and start

The repository includes the prepared corpus. For a new index, confirm the destination and `QDRANT_COLLECTION` before running the following command. It embeds all 507 paragraphs and writes them to Qdrant. Skip this step if the collection already matches the corpus and embedding model.

```sh
uv run python -m app.ingestion
```

Start the server with `uv run python -m app`. Open [health](http://127.0.0.1:8000/health) and check that `agent_ready`, `corpus_ready` and `reviews_enabled` are all true. The startup check compares the index with the prepared corpus. It does not test model or web search credentials. See [index troubleshooting](data/README.md#index-in-qdrant) for mismatches.

Open the [reviewer](http://127.0.0.1:8000/) and try “Can I use video for my offering notice? Check SEC guidance.” Follow up with the filing stage and draft copy. The **Source library** lists the indexed sections. **Review activity** shows the steps taken for each answer.

For a single independent review, run `uv run python -m app.agent "Can my offering notice be a video?"`. Stop the server first if it uses the same embedded store.

## How reviews work

FastAPI serves the browser. The browser and CLI share a [LangGraph workflow](app/agent.py).

1. The orchestrator selects relevant conversation history and routes the request. It can redirect unrelated questions, flag jurisdiction issues or refuse requests to deceive investors. These routes skip research.
2. For a review, the expert must search the indexed corpus first. It receives matching paragraphs and their full parent sections. It can refine the query or consult SEC and FINRA material through Tavily. Each tool allows up to three searches. A failed or repeated search disables that tool for the turn.
3. The clarifier explains the findings in plain language. The orchestrator adds follow-up questions, limitations and a disclaimer. If no sources are available, the app reports that it could not establish a supported finding.

The [API](http://127.0.0.1:8000/docs) accepts `POST /ask` with a `question` of up to 4,000 characters and an optional paragraph count `k` (default 3, range 1–10). When review limits are active, the maximum is 3. Responses include retrieved sources, activity, elapsed time and chat token usage.

### Retrieval and routing

Set these options independently in `.env` and restart the app. Invalid values prevent startup.

| Setting | Default | Alternative |
| --- | --- | --- |
| `RETRIEVAL_MODE` | `dense` uses Qdrant similarity search. | `hybrid` combines dense results with BM25 keyword matches over citations, headings and paragraph text. |
| `ROUTING_PROMPT_VERSION` | `baseline` uses the original intake prompt. | `expanded` explicitly covers related founder questions without draft copy and distinguishes missing jurisdiction from a foreign issuer. |

[Hybrid retrieval](app/hybrid_retrieval.py) builds its keyword index at startup from the same corpus. It promotes the best keyword match for each explicitly named section and combines up to ten candidates per list using reciprocal rank fusion. Each available rank contributes `1 / (60 + rank)`. The top `k` paragraphs supply the evidence. A keyword-only hit has a fusion score and no dense similarity score. Switching modes requires no reindexing.

## Privacy and session history

OpenAI receives the review context and embedding queries. Tavily receives a predefined public topic. The server keeps up to four recent reviews in memory per browser session. Tabs share an HTTP-only cookie, so a page reload can clear the display while retaining context. **New conversation** (`DELETE /session`) clears the session across tabs. Sessions expire after 30 minutes of inactivity or a server restart.

### LangSmith tracing

Tracing requires `LANGSMITH_TRACING=true` and `LANGSMITH_API_KEY`. Check `trace_mode` at `/health`. The response field `usage.request_id` identifies the corresponding trace.

- `LANGSMITH_TRACE_MODE=sanitized` is the default when enabled. It exports activity summaries, source identifiers, publishers, timing and usage to `LANGSMITH_PROJECT` (default `reg-cf`).
- `LANGSMITH_TRACE_MODE=full` records prompts, history, tool calls, retrieved content and answers in `LANGSMITH_FULL_PROJECT` (default `reg-cf-evaluation`). Use synthetic inputs in a private project. Matching project names cause a fallback to sanitized tracing.

Clearing a session does not delete exported traces. Set `LANGSMITH_TRACING=false` to disable tracing.

## Tests and evaluations

```sh
uv run --locked --group eval python -m pytest -q
uv run --locked ruff check app tests evals
uv run --locked ruff format --check app tests evals
```

The [evaluation guide](evals/README.md) covers the 30 reviewed cases, trace capture, human review, judging and version comparisons. The harness runs the graph directly and does not require a running web server.

## Deployment

The [Render Blueprint](render.yaml) uses `/ready` for startup checks. Hosted reviews default to paused. Set `REVIEWS_ENABLED=true` to accept reviews. A successful readiness check can coexist with paused reviews. See the [deployment guide](DEPLOYMENT.md) for setup and request limits.
