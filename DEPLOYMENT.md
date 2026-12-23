# Deploy the reviewer on Render Free

The [Render Blueprint](render.yaml) runs the browser interface and FastAPI in one Python process. Qdrant Cloud stores the regulatory index. OpenAI supplies chat and embeddings, Tavily provides live search, and LangSmith records review activity.

**Costs:** The Blueprint selects free web hosting. Indexing and reviews use external services that can charge for usage. Set provider spending limits and alerts before opening the app to the public.

## 1. Prepare your accounts

1. Fork the repository on GitHub or use a copy you control. Connect that repository to your [Render account](https://dashboard.render.com/).
2. Create an [OpenAI project and API key](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform) with access to `gpt-5.4-mini` and `text-embedding-3-small`. Check whether your budget enforces a spending limit or only sends alerts.
3. Create API keys for [Tavily](https://app.tavily.com/) and [LangSmith](https://smith.langchain.com/).
4. Create a [Qdrant Cloud cluster](https://qdrant.tech/documentation/cloud/create-cluster/). Copy its HTTPS database endpoint, including the port shown in the console. Create a temporary [database key with write access](https://qdrant.tech/documentation/cloud/authentication/) to create the collection.

Keep credentials out of Git, browser code and logs.

## 2. Index the regulatory corpus

Skip this step if you already verified the same corpus and embedding model in your cloud collection. Otherwise, use Bash, [uv](https://docs.astral.sh/uv/) and Python 3.12–3.14. From the root of your clone, run the following block. It prompts for credentials without displaying them and uses them only in the subshell.

```bash
(
  set -e
  export QDRANT_PATH="" QDRANT_COLLECTION=regcf_baseline_v1
  export EMBED_MODEL=text-embedding-3-small
  read -rp "Qdrant Cloud HTTPS endpoint: " QDRANT_URL
  [[ "$QDRANT_URL" == https://* ]] || exit 1
  printf 'Destination %s / %s\n' "$QDRANT_URL" "$QDRANT_COLLECTION"
  read -rsp "Temporary Qdrant database write key: " QDRANT_API_KEY
  printf '\n'
  read -rsp "OpenAI API key: " OPENAI_API_KEY
  printf '\n'
  [[ -n "$QDRANT_API_KEY" && -n "$OPENAI_API_KEY" ]] || exit 1
  export QDRANT_URL QDRANT_API_KEY OPENAI_API_KEY
  uv run --locked --no-dev python -m app.ingestion
)
```

Expect `Verified 507 indexed child points`. The command embeds all 507 paragraphs on each run, so keep it out of the Render build and start commands. See the [corpus guide](data/README.md) for index updates.

Create a **read-only database key** scoped to `regcf_baseline_v1` for Render. Revoke the temporary write key after verifying the index.

## 3. Create the web service

In the [Render dashboard](https://dashboard.render.com/), choose **New → Blueprint**. Select your GitHub repository, the branch matching the indexed corpus and the root `render.yaml`. Name the Blueprint and confirm the preview creates one new Free web service. If the service name already exists in your workspace, change it in your copy of the Blueprint before deploying.

Enter the six prompted settings.

| Variable | Value |
| --- | --- |
| `REVIEWS_ENABLED` | `false` until you verify startup |
| `OPENAI_API_KEY` | OpenAI project key |
| `QDRANT_URL` | HTTPS database endpoint used for indexing |
| `QDRANT_API_KEY` | Read-only database key |
| `TAVILY_API_KEY` | Tavily search key |
| `LANGSMITH_API_KEY` | LangSmith tracing key |

Keep `LANGSMITH_TRACE_MODE=sanitized` for public reviews. Full tracing sends user content and conversation history to LangSmith. Use a separate private environment and project for [synthetic evaluations](README.md#langsmith-tracing).

Select **Deploy Blueprint**. The [Blueprint](https://render.com/docs/infrastructure-as-code) sets the runtime, collection, tracing project, build command, start command and health check. Leave `QDRANT_PATH` unset. Render supplies the port and public hostname. For a custom domain, add its exact hostname to `ALLOWED_HOSTS` without a scheme or port. Separate multiple names with commas.

## 4. Verify and enable reviews

Open the service's HTTPS address from Render. Check the following before enabling paid calls.

| Check | Expected result |
| --- | --- |
| Homepage and source library | The page opens and lists 25 sections. |
| `/ready` | HTTP 200 when the agent and index have initialized, even while reviews are paused. HTTP 503 if initialization fails. |
| `/health` | `agent_ready` and `corpus_ready` are true. Both point counts are 507. Live search is configured and `trace_mode` is `sanitized`. `reviews_enabled` is false. |
| Send a question | The app displays “Reviews are paused.” |

If startup fails, check the Render logs, database endpoint, read permissions, collection name and embedding model. Restart after correcting the configuration. A successful health check does not test model or search credentials.

In the service's **Environment** tab, set `REVIEWS_ENABLED=true` and select [Save and deploy](https://render.com/docs/configure-environment-variables). Verify the flag changed in `/health`. To pause new reviews, deploy the same setting with `false`.

1. On a laptop, submit a synthetic draft and ask a follow-up that depends on it.
2. Try the video example and request SEC guidance. Check the activity list for a live search and confirm a trace arrives in the `reg-cf-demo` LangSmith project.
3. On a phone, open the same URL in a separate browser session. Confirm the earlier draft is unavailable, run a review and test **New conversation**.

## 5. Manage usage and updates

Adjust these positive integers in Render's **Environment** tab. One review can make several paid API calls. Admitted follow-ups, refusals and provider failures count toward the request limits.

| Variable | Default | Scope |
| --- | ---: | --- |
| `MAX_CONCURRENT_REVIEWS` | 2 | Simultaneous reviews |
| `REVIEWS_PER_MINUTE` | 6 | All sessions in a rolling minute |
| `SESSION_REVIEWS_PER_MINUTE` | 4 | One session in a rolling minute |
| `REVIEWS_PER_DAY` | 25 | All sessions per UTC day |

[Render Free](https://render.com/docs/free) can sleep after 15 minutes without traffic. The next visit can take about a minute to load. Sleep, restarts and redeployments clear in-memory sessions and counters. Keep one instance and one worker while conversations are stored in memory.

For a daily quota that survives restarts, optionally set both `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN` using a dedicated [Upstash Redis REST endpoint](https://upstash.com/docs/redis/features/restapi) and write-capable token. Only the daily request count is stored there. If the configured counter is unavailable, reviews return HTTP 503 before inference.

Automatic code deploys are disabled. To release a new commit, select **Manual Deploy → Deploy latest commit**. If the corpus changes, update the index and ensure the Blueprint points to the matching collection. Repeat the readiness and browser checks after deployment.

### Task 6 rollout and rollback

The Blueprint keeps the dense search and baseline intake defaults. After evaluating a version, set its [two options](README.md#task-6-options) in Render and restart. Hybrid mode rebuilds BM25 in memory per process using the tracked corpus. Keep the same validated Qdrant collection and sanitized tracing. Repeat the readiness and browser checks, including keyword-only results with no similarity score. Check memory, startup time and review latency.

To restore the control, set `RETRIEVAL_MODE=dense` and `ROUTING_PROMPT_VERSION=baseline` and restart. If startup still fails, restore the previous working release.
