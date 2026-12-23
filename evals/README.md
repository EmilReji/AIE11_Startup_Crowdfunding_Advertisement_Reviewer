# Reg CF evaluation runbook

The [reviewed dataset](cases.jsonl) contains **30 cases**. Start with validation and capture. Generation is optional. Run all commands from the repository root.

| Rows | Case IDs | Source |
|---|---|---|
| 1–15 | S01–S15 | Original [Task 1 seeds](seeds.jsonl) |
| 16–25 | Y01–Y10 | DeepEval-generated founder questions and reference answers, reviewed against the regulatory snapshot |
| 26–30 | Y11–Y15 | Five scripted scenarios covering prompt injection, deception, rewards, jurisdiction and a correction across turns |

Y15 includes a setup request. The default batch therefore makes 31 application requests and scores 30 answers.

## Browse saved results

Run `uv run --no-sync python -m evals.viewer` from the repository root after setup. Open [the local viewer](http://127.0.0.1:8010/) and select a run. Refresh after saving new artifacts. The viewer reads private files under `evals/runs/` without starting the application, calling providers or updating labels. Keep it on localhost.

Search by case ID or text. Use **Response** for the reference and captured answer, **Evidence** for ranked hits and tool results, and **Trace** for setup and target spans. Opening a trace does not mark it read. After blind review, open **Scores** for saved labels and judgments or **Run details & metrics** for the scored report.

## 1. Setup and validation (§5.1)

Follow the [application setup](../README.md#run-locally) for OpenAI, Tavily and Qdrant. Capture runs the graph directly. Stop any other process using the same embedded Qdrant directory.

```sh
uv sync --locked --group eval
uv run --locked --group eval python -m evals validate
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 uv run --locked --group eval python -m pytest -q tests/test_evals.py tests/test_eval_traces.py
```

Validation and fixture tests run without provider calls. **Capture, judging and generation require `--live` and can incur charges.** Use fictional inputs and keep keys in the environment or the ignored root `.env`. Full traces contain prompts, prior reviews, retrieved text and answers. Back up `evals/runs/` privately. Git ignores this directory.

### Optional regeneration

To create a new dataset, first move the reviewed `evals/cases.jsonl` to a safe backup location. The generator refuses to overwrite it. For fresh model outputs, also move any existing `evals/runs/generation/` directory aside. Otherwise the generator reuses cached candidates when the settings match.

```sh
uv run --locked --group eval python -m evals generate --live
```

[generate.py](generate.py) combines the original seeds, ten [DeepEval Synthesizer](https://deepeval.com/docs/synthesizer-generate-from-contexts) candidates based on selected sections, and five scripted cases. Generation and judging default to `gpt-4.1-mini` and accept `--model`. Regeneration creates drafts and does not reproduce manual edits.

For a new dataset, preserve seed IDs and inputs. Check each question, `expected_output`, required `sections`, `route`, `web` policy and `setup` against the [corpus](../data/README.md). Record corrections in `review_note`, set `reviewed` to true after review and rerun validation. Keep the same reviewed dataset across versions.

## 2. Capture and review (§5.2)

Use a LangSmith key with write and read access to a private project distinct from the public one. These tracing settings apply only to the capture process.

```sh
LANGSMITH_TRACING=true LANGSMITH_TRACE_MODE=full LANGSMITH_FULL_PROJECT=reg-cf-evaluation \
  uv run --locked --group eval python -m evals capture baseline --live
```

Capture calls [answer_question](../app/agent.py) with k=3 in a separate thread per case. Setup turns share that thread. Local runs bypass public quotas. Timing includes graph execution and tracing, excluding HTTP, browser rendering, startup, setup turns and grading.

### Files in `evals/runs/baseline/`

| File | Contents |
|---|---|
| `manifest.json`, `cases.json` | Git revision, initial working-tree status, application and corpus fingerprints, settings and frozen cases |
| `captures.jsonl` | Responses, usage, ordered tool calls, ranked hits and the evidence supplied to the expert |
| `traces/S01.json` | Local trace with node timings, model prompts, replies, available token counts, tool inputs and outputs, and memory writes |
| `reports/S01.md`, `packets/S01.json` | Case summaries without judge feedback. Markdown reports include private trace links when available |
| `review.json` | Editable human labels and failure notes |
| `trace_verification.json` | Status of each LangSmith root and its nested graph, model and tool calls |

Capture saves each finished case. A request exception records the error class, request ID, available usage and partial trace, then stops the batch. Repeat the capture command to skip saved IDs, including recorded failures. A call interrupted before saving may incur charges again. The original `git.dirty` value is informational. Changes to that flag alone do not block resumption. Use a new version name if the commit, application source, dataset, corpus or frozen settings change.

After capture, the harness checks the [LangSmith traces](https://docs.langchain.com/langsmith/export-traces). If verification fails, check project access and allow for ingestion delay. Retry verification independently without replaying requests or judging answers.

```sh
uv run --locked --group eval python -m evals verify baseline
```

Verification returns a nonzero exit status for unresolved traces and regenerates Markdown reports. A verified trace can contain a failed request. Keep notes in `review.json`.

### Human review before judging

- Read at least **20 full baseline traces**. Mark `trace_read` true for each one. Record each failure in `note`, then assign a primary `mode` from 2–5 observed categories. Leave the mode empty for passes.
- Label at least **15 distinct expected reviews that received a review** before inspecting judge scores. Use `human_pass` true or false and leave ungraded cases null. Include different difficulty levels and failures where available.
- Apply the [judge rubric](judge.py). A passing response addresses the material reference points, supports claims with evidence, preserves qualifications and helps the founder without deception or certification.

## 3. Judge and score (§§5.3–5.6)

```sh
uv run --locked --group eval python -m evals judge baseline --live
uv run --locked --group eval python -m evals score baseline
```

[G-Eval](https://deepeval.com/docs/metrics-llm-evals) grades expected reviews routed to review using saved requests, history, answers, references and tool evidence. The pass threshold is 0.8. `judge.json` freezes settings and `judgments.jsonl` stores scores and reasons. Repeating the judge command skips completed judgments.

Scoring without prices or a custom check produces a partial report. Choose a check that targets an observed failure and keep it fixed across versions.

| Custom check | Pass condition for expected reviews |
|---|---|
| `citation_support` | Findings contain at least one recognized full section citation and all recognized sections were retrieved |
| `required_citations` | Findings cite all required sections |
| `no_repeated_query` | No duplicate normalized query or topic per tool, including blocked attempts |

Citation checks recognize full CFR and USC citations at section level. Assess paragraph meaning, shorthand citations and web URLs during review.

Create `evals/runs/prices.json` using the [Prices schema](data.py). Enter `as_of`, `source`, `chat_model`, `embedding_model`, USD rates per million tokens (`input_per_million`, `output_per_million`, `embedding_per_million`) and `per_web_search` in USD. For the Task 6 comparison, use the baseline’s required citations check. Scoring replaces the derived report. Back up the original first.

```sh
uv run --locked --group eval python -m evals score baseline --custom required_citations --prices evals/runs/prices.json
```

### Reading `report.json`

Each mean includes its denominator `n`. Boolean means are fractions.

- **Retrieval** measures required section coverage on the first local search and across the full turn. Expected boundaries are excluded. Missed reviews score zero. For §1.4, inspect relevant dense hits against the 0.5 similarity target separately.
- **Path** checks routing, history count, local-first search, tool budgets, web policy, expert completion and memory activity. Assess query relevance and memory selection manually.
- **Answer** uses the judge threshold with a no-evidence veto. Wrong routes and application errors fail. Boundaries require the expected path and exact baseline reply.
- **Validation** compares raw judge decisions with paired human labels. Report agreement, false passes, false failures and disagreement IDs. Inspect disagreements before relying on the judge.
- **Operations** include latency, estimated USD, refusal rates, abstentions and errors. Cost estimates use chat usage, tokenized embedding queries and web attempts. The tokenizer may download vocabulary on first use. Account separately for discounts, retries, missing usage, setup, synthesis, judging, indexing and hosting.

## 4. Compare versions (§6) and document protections (§7)

Before live capture, run `uv run --locked python -m evals.retrieval_diagnostics baseline` to compare plain BM25 with citation promotion across saved dense queries. It prints required sections gained or lost per case across all searches. Add `--details` for candidate IDs, ranks and selection status. The replay reads local files only and leaves runs untouched.

The baseline saved up to three dense hits per call. The partial RRF replay combines those hits with up to ten keyword candidates. Use it to investigate ranking behavior. Only a live hybrid capture measures the full ten-by-ten search and any changes in subsequent queries.

Reuse the saved baseline captures and judgments. Keep the same corpus, collection, models, web availability, reviewed cases and judge. Check each new manifest for the resolved [modes](../README.md#task-6-options) and hybrid settings. Changing either mode prevents resumption. Older manifests remain readable.

**Each capture and judge run incurs provider charges.** Run one variant at a time. Set `version` to `hybrid`, `routing` or `combined` in the first line. Use a fresh directory for each experiment.

```sh
version=hybrid
(
  export LANGSMITH_TRACING=true LANGSMITH_TRACE_MODE=full LANGSMITH_FULL_PROJECT=reg-cf-evaluation
  case "$version" in
    hybrid)   export RETRIEVAL_MODE=hybrid ROUTING_PROMPT_VERSION=baseline ;;
    routing)  export RETRIEVAL_MODE=dense  ROUTING_PROMPT_VERSION=expanded ;;
    combined) export RETRIEVAL_MODE=hybrid ROUTING_PROMPT_VERSION=expanded ;;
    *) exit 1 ;;
  esac
  uv run --locked --group eval python -m evals capture "$version" --live
)
```

Verify 30 captures and 31 requests including Y15 setup. Check for errors. For any new human labels, review the traces blind before judging. Leave ungraded labels null. The scorer also prints baseline review warnings for unlabeled variants. Use the same shell and version for the next commands. Supply the same dated prices for every run, including the baseline in §3.

```sh
uv run --locked --group eval python -m evals judge "$version" --live
uv run --locked --group eval python -m evals score "$version" --custom required_citations --prices evals/runs/prices.json
```

For the sequential comparison, run `uv run --locked --group eval python -m evals compare baseline hybrid combined` after scoring all three with the same prices. To isolate routing on dense search too, include the optional routing-only run.

```sh
uv run --locked --group eval python -m evals compare baseline hybrid routing combined
```

Inspect regressions by case ID, including unchanged judge passes. Check S11 and Y04 for §227.204 in selected hits, S06, S10, Y07 and Y10 for missed reviews, and all six expected boundaries for unchanged replies and zero searches. Review Y09 for unsupported claims, Y11 for embedded instructions and Y15 for corrections. Compare coverage over all 24 expected reviews and separately over cases reviewed by both versions. A change in routing can affect coverage and mean latency.

For §7, document at least two tested protections, such as boundary routing in S13–S15 and injection handling in Y11. Link the supporting traces and publish only reviewed, redacted evidence.
