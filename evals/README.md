# Regulation Crowdfunding evaluations

The [reviewed dataset](cases.jsonl) contains 30 cases. It includes 24 expected reviews and six requests that should receive a redirect, jurisdiction warning or refusal. Y15 has a setup turn, so a complete capture makes 31 application requests and scores 30 target responses.

| Case IDs | Source |
| --- | --- |
| S01–S15 | [Original seed questions](seeds.jsonl) |
| Y01–Y10 | DeepEval Synthesizer candidates reviewed against the regulatory snapshot |
| Y11–Y15 | Scripted scenarios covering prompt injection, deception, rewards, jurisdiction and a correction across turns |

Run commands from the repository root. The repository includes the dataset and harness. Captures, labels, prices and scores are private artifacts under the Git-ignored `evals/runs/` directory. A fresh checkout has no saved results to browse.

## Validate the dataset

Validation checks seed preservation, unique scenarios, review flags and section IDs against the prepared corpus. It requires no provider credentials.

```sh
uv sync --locked --group eval
uv run --locked --group eval python -m evals validate
```

## Capture reviews

**Capture, judging and optional dataset generation require `--live` and can incur charges.** Use fictional inputs. Full traces contain requests, conversation history, model responses and retrieved text.

Follow the [application setup](../README.md#run-locally) for OpenAI and an indexed Qdrant collection. The supplied dataset requires `TAVILY_API_KEY` for Y09. Set `LANGSMITH_API_KEY` with read and write access to a private project. Its name must differ from `LANGSMITH_PROJECT`.

Capture invokes the [application graph](../app/agent.py) directly with `k=3`. Stop any other process using the same embedded Qdrant directory. Each case gets its own conversation, shared by its setup and target turns. The harness bypasses HTTP quotas.

```sh
RETRIEVAL_MODE=dense ROUTING_PROMPT_VERSION=baseline \
LANGSMITH_TRACING=true LANGSMITH_TRACE_MODE=full LANGSMITH_FULL_PROJECT=reg-cf-evaluation \
  uv run --locked --group eval python -m evals capture baseline --live
```

Here `baseline` is a directory name. The environment variables select the behavior. The harness saves each completed case under `evals/runs/baseline/` and checks the corresponding LangSmith traces after the batch.

| Generated files | Contents |
| --- | --- |
| `manifest.json`, `cases.json` | Frozen configuration, code and corpus fingerprints, dataset and Git revision |
| `captures.jsonl`, `traces/<ID>.json` | Responses, usage, ordered tool calls, evidence and detailed execution spans |
| `packets/<ID>.json`, `reports/<ID>.md` | Per-case material for review without judge feedback |
| `review.json` | Editable human labels and failure notes |
| `trace_verification.json` | Remote trace completeness by request |

An application error stops the batch after saving the failed case. Repeating the same capture skips saved IDs, including failures. Use a fresh version name to retry saved failures or change the frozen settings, code, commit or dataset. An interrupted request can incur charges again if it was never saved.

If only trace verification fails, check project permissions and retry the following command. It reads LangSmith and refreshes the reports without replaying reviews. A verified trace can still contain an application error.

```sh
uv run --locked --group eval python -m evals verify baseline
```

## Review traces and label answers

Run `uv run --locked --group eval python -m evals.viewer` and open the [read-only viewer](http://127.0.0.1:8010/). Select a version and search by case ID. Use **Response**, **Evidence** and **Trace** to compare each answer with its reference and tool results. Keep the viewer private. Opening a trace does not mark it as read.

Record labels directly in the version’s `review.json` before inspecting judge scores.

1. Read at least 20 full baseline traces. Set `trace_read` to `true` for each. Describe failures in `note` and assign a primary `mode` from two to five observed failure categories. Leave the mode empty for passes.
2. For at least 15 cases where a review was both expected and returned, set `human_pass` to `true` or `false`. Leave ungraded cases at `null`.
3. Apply the [judge rubric](judge.py). Check material reference points, evidence, qualifications, usefulness and handling of embedded instructions. Preserve the case and request IDs.

## Judge and score

```sh
uv run --locked --group eval python -m evals judge baseline --live
```

DeepEval G-Eval grades expected reviews routed to review using the saved request, history, reference, answer and tool evidence. The default judge model is `gpt-4.1-mini` and the pass threshold is 0.8. The harness freezes settings in `judge.json` and skips completed entries in `judgments.jsonl`.

For estimated costs, create `evals/runs/prices.json` using the [Prices schema](data.py). Supply the following fields using the rates applicable to the evaluation.

| Fields | Values |
| --- | --- |
| `as_of`, `source` | Pricing date and source as strings |
| `chat_model`, `embedding_model` | Exact model names from the capture manifest |
| `input_per_million`, `output_per_million`, `embedding_per_million` | Positive USD rates per million tokens |
| `per_web_search` | USD per search, zero or greater |

```sh
uv run --locked --group eval python -m evals score baseline --custom required_citations --prices evals/runs/prices.json
```

Scoring replaces `report.json`. Omit `--prices` for a partial report without cost estimates. The tokenizer may download vocabulary on first use. Each mean includes a denominator `n`. Boolean means represent fractions.

| Measure | Interpretation |
| --- | --- |
| Retrieval | Fraction of required sections found on the first indexed search and across the turn. Missed reviews receive zero coverage. |
| Path | Checks routing, history count, search order, tool budgets, web policy and completion steps. |
| Answer | Reviews require a passing judgment and must avoid the app’s no-evidence fallback. Boundary cases require the expected path and exact reply. Incorrect routes and application errors fail. |
| Judge validation | Compares raw judge decisions with paired human labels. Check false passes, false failures and disagreement IDs before interpreting the answer score. |
| Operations | Reports application timing, estimated cost, boundary responses, abstentions and errors. Target timing excludes startup, setup turns, HTTP, browser rendering and judging. Cost uses reported chat tokens, estimated embedding tokens and web attempts. |

The `required_citations` check looks for every required section in the findings. Alternatives are `citation_support`, which requires at least one recognized citation and retrieval of all recognized sections, and `no_repeated_query`, which checks normalized queries or topics per tool. Citation checks operate at section level. Review paragraph meanings, shorthand references, web URLs and support for individual claims manually.

## Compare configurations

Repeat capture, review, judging and scoring for each version. Replace the version argument in every command and set the two environment variables on capture. Keep the dataset, corpus, collection, models, web availability, judge, custom check and prices fixed.

| Version argument | `RETRIEVAL_MODE` | `ROUTING_PROMPT_VERSION` |
| --- | --- | --- |
| `baseline` | `dense` | `baseline` |
| `hybrid` | `hybrid` | `baseline` |
| `combined` | `hybrid` | `expanded` |

After scoring all three versions, run the comparison.

```sh
uv run --locked --group eval python -m evals compare baseline hybrid combined
```

The comparison prints aggregate metrics and regressions by case and request ID. Inspect individual traces when routing changes, since a newly accepted review also affects retrieval coverage, cost and latency.

For a diagnostic replay, run `uv run --locked --group eval python -m evals.retrieval_diagnostics baseline --details`. This compares keyword ranking with and without citation promotion using saved dense queries. The replay has at most three saved dense hits per search. Live hybrid retrieval considers up to ten dense and ten keyword candidates.

## Dataset generation

The supplied cases are ready to use. The [generator](generate.py) combines seeds, ten synthetic candidates and five scripted cases. It refuses to overwrite `evals/cases.jsonl`. To generate a separate draft dataset, use an isolated copy without that file and run `uv run --locked --group eval python -m evals generate --live`. Matching candidates in `evals/runs/generation/` are reused.

Preserve seed IDs and inputs. Review each draft’s reference, route, required sections, web policy and setup against the [corpus](../data/README.md). Record corrections in `review_note`, set `reviewed` to `true` after review and rerun validation.
