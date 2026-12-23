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

Copy [prices.example.json](prices.example.json) to `evals/runs/prices.json` and enter dated USD rates for the captured models per million input, output and embedding tokens, plus the cost per basic web search. For example, if unsupported citations were observed, run

```sh
uv run --locked --group eval python -m evals score baseline --custom citation_support --prices evals/runs/prices.json
```

### Reading `report.json`

Each mean includes its denominator `n`. Boolean means are fractions.

- **Retrieval** measures required section coverage on the first local search and across the full turn. Expected boundaries are excluded. Missed reviews score zero. For §1.4, inspect relevant dense hits against the 0.5 similarity target separately.
- **Path** checks routing, history count, local-first search, tool budgets, web policy, expert completion and memory activity. Assess query relevance and memory selection manually.
- **Answer** uses the judge threshold with a no-evidence veto. Wrong routes and application errors fail. Boundaries require the expected path and exact baseline reply.
- **Validation** compares raw judge decisions with paired human labels. Report agreement, false passes, false failures and disagreement IDs. Inspect disagreements before relying on the judge.
- **Operations** include latency, estimated USD, refusal rates, abstentions and errors. Cost estimates use chat usage, tokenized embedding queries and web attempts. The tokenizer may download vocabulary on first use. Account separately for discounts, retries, missing usage, setup, synthesis, judging, indexing and hosting.

## 4. Compare versions (§6) and document protections (§7)

Repeat capture, judging and scoring for each implemented change with a fresh version name and the same dataset, judge, prices and custom check.

```sh
uv run --locked --group eval python -m evals compare baseline retrieval combined > evals/runs/comparison.md
```

Inspect regressions by case ID and link the supporting traces. Document at least two tested protections, such as boundary routing in S13–S15 and injection handling in Y11. Summarize results, limitations and next steps in [TASKS_DOCUMENTATION.md](../TASKS_DOCUMENTATION.md). Publish only reviewed, redacted evidence.
