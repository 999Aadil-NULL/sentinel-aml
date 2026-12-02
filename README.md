# SentinelAML: an AI copilot for AML alert triage

Bank transaction-monitoring rules raise thousands of alerts a day, and industry benchmarks put 85–90% of them as false positives. SentinelAML keeps the bank's rules and helps the investigator work through what they raise:

- **v1.1:** a transparent scorecard **ranks** the alerts. Gemini drafts a case narrative from read-only evidence facts, and a code validator checks every number and citation.
- **v2** (behind a config switch): an unsupervised GMM peer model adds a peer-deviation signal, and a typology library is retrieved and checked against the evidence. A LangGraph agent graph gathers follow-up evidence and pauses for the investigator.

Nothing is auto-closed or auto-filed: the human decides, and every step goes to an insert-only audit log. The data is IBM AMLworld HI-Small, which is synthetic. Thresholds and weights were set on calibration days (Sep 1–6) from alert volumes only. Every metric is reported on held-out report days (Sep 7–10); labels are used only for evaluation.

### Key results (report days)

| | Result | Source |
|---|---|---|
| Alerts from the rules | 9,322 (2,330 per day), 96.7% false positives | `results/alerts_summary.json` |
| PR-AUC: random / amount order / **v1.1 scorecard** / **v2 scorecard + peer** | 0.0345 / 0.0276 / 0.1278 / **0.1915** | `results/ranking_eval.json`, `results/ranking_eval_v2.json` |
| Precision in the top 100 alerts per day: amount / v1.1 / v2 | 0.0375 / 0.18 / 0.1875 | same |
| False positives deferred at 95% recall: v1.1 / v2 | 3.8% / 7.8% | same |
| False positives deferred at 90% recall: v1.1 / v2 | 33.1% / 28.9% | same |
| v1.1 narratives (20 alerts): passed first time / repaired / blocked | 20 / 0 / 0; 0% numeric errors shown to the investigator | `results/narrative_eval.json` |
| Typology retrieval, 30 queries, hybrid + rerank: hit@1 / hit@3 | 0.900 / 1.000 | `results/typology_retrieval_eval.json` |
| True typology claimable from the evidence (144 linked true alerts): one-hop / two-hop facts | 4% / 43% | `results/typology_claimability_eval.json` |
| Agent graph vs single call (20 alerts, run 3): passed first time | 20 / 20 vs 17 / 20, at 3.5× the LLM calls; typology accuracy 0 of 4 for both | `results/agent_eval_run3.json` |

**In short:**
- The scorecard ranks much better than amount order. Peer points raise PR-AUC by a further 50%.
- The agent graph produces cleaner first drafts, but it is not shown to be more accurate, and it costs about 3× as much.
- The rules themselves limit everything: they raise only 7.4% of laundering accounts.

Full tables and how to read them are in **[docs/RESULTS.md](docs/RESULTS.md)**.

## Quick start

```bash
uv sync                                   # Python 3.11; versions pinned in pyproject.toml + uv.lock
cp .env.example .env                      # add GEMINI_API_KEY (only needed for live LLM runs)
```

**Data.** Download IBM's *Transactions for Anti Money Laundering (AML)* dataset from [Kaggle](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml). Put `HI-Small_Trans.csv`, `HI-Small_Patterns.txt` and `HI-Small_accounts.csv` in `data/raw/`. Data files are never committed.

```bash
# v1.1 pipeline
uv run python -m src.ingest              # CSV → parquet
uv run python -m src.alerts              # rules + scorecard → alerts, results/alerts_summary.json
uv run python -m src.evaluate            # results/ranking_eval.json
uv run python -m src.peers               # v2 GMM peer groups (no labels) → results/peers_summary.json
uv run python -m src.db                  # read-only evidence DB (with the peers table)
uv run streamlit run app/streamlit_app.py

# evaluations
uv run python -m src.evaluate_v2                    # results/ranking_eval_v2.json
uv run python -m eval.typology_eval --retrieval     # results/typology_retrieval_eval.json
uv run python -m eval.typology_claimability_eval    # results/typology_claimability_eval.json (no LLM)
uv run python -m eval.narrative_eval                # Gemini
uv run python -m eval.agent_eval                    # Gemini; stops on the first 429
uv run python -m src.agents.replay                  # Gemini; records the 3 demo investigations

uv run pytest -q                         # offline (FakeLLM, fake retrieval models), under a minute
uv run ruff check .
```

**Switching between v1 and v2.** The first line of `config.yaml` is `mode: v1` (the default) or `mode: v2`. Change it and restart Streamlit. `v1` shows the v1.1 investigator, and the agent tab only explains how to enable v2. `v2` adds peer badges and the **Agent investigation (v2)** tab. The v1 tab is the same in both modes.

**Without an API key or quota.** The v1 demo narratives are cached. The v2 agent tab replays recorded investigations of the 3 demo alerts with a **recorded run** badge (see [Status](#status-of-the-recordings-and-agent-eval-run-3)).

## Architecture

**v1.1**

```mermaid
flowchart LR
  T[HI-Small transactions] --> R[Rules R1 R3 R4 R5<br/>account × day]
  R --> S[Scorecard<br/>score 0–100 + reasons]
  S --> Q[Ranked queue<br/>nothing removed]
  Q --> E[Evidence assembler<br/>read-only DuckDB → facts F1–F6]
  E --> N[Gemini narrative<br/>cites F#]
  N --> V{Code validator<br/>numbers + citations}
  V -- fail once --> N
  V -- pass --> H[Investigator decides<br/>note required]
  V -- fail twice --> F[Facts only] --> H
  H --> A[(Insert-only audit log)]
```

**v2** (`mode: v2`)

```mermaid
flowchart LR
  P[GMM peer model<br/>calibration days, no labels] --> F7[F7 peer deviation]
  Q[Alert from the queue] --> TR[triage_agent<br/>plan: tools + hypotheses]
  TR --> EV[evidence_agent<br/>allowlisted read-only tools<br/>F1–F9]
  F7 --> EV
  EV --> TY[typology_agent<br/>BM25 + dense + rerank<br/>code requirement checks]
  TY --> WR[writer_agent<br/>cites F# and T#]
  WR --> VA{Code validator}
  VA -- fail once --> WR
  VA --> HR[[human_review<br/>interrupt: waits for the investigator]]
  TR & EV & TY & WR -. over budget / LLM error .-> DG[Fixed path<br/>fixed tools + one call] --> HR
  HR --> AU[(Audit log: every step,<br/>tool call, LLM call, decision)]
```

There's more detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/V2_PLAN.md](docs/V2_PLAN.md).

## Results: v1.1

From `results/ranking_eval.json` and `results/alerts_summary.json` (report days):

| Metric | Random | Amount order | Scorecard |
|---|---|---|---|
| PR-AUC (prevalence 0.0325) | 0.0345 | 0.0276 | **0.1278** |
| Precision in the top 100 per day | – | 0.0375 | **0.18** |
| False positives deferred at 100% / 95% / 90% recall | 0.1% / 5.0% / 10.2% | 0.2% / 3.6% / 5.9% | 0.03% / 3.8% / **33.1%** |

- **Ranking:** the scorecard has 3.7× the PR-AUC of random. Amount order is worse than random, because laundering in this data doesn't sit in the largest transactions.
- **Where it helps:** the scorecard defers real work only at 90% recall. At 95% and 100% recall, true alerts appear even at the lowest scores, and a coarse points scorecard can't separate them.
- **Coverage:** the rules raise only 7.4% of laundering accounts (198 of 2,693).
- **Narratives** (`results/narrative_eval.json`, prompt v2, 20 alerts): 20 of 20 passed first time. That's 0% first-attempt numeric, citation, key-figure and typology errors, with a median latency of 1.5 s. Across every run, including prompt v1, no unsupported number reached the investigator.

## Results: v2

**Peer groups** (`results/ranking_eval_v2.json`, `results/peers_summary.json`)
- The GMM was fitted on 303,787 calibration accounts. BIC chose K = 16, the top of the grid.
- **Scorecard + peer:** PR-AUC 0.1915 (v1.1: 0.1278). False positives deferred at 95% recall: 7.8% (3.8%); at 90%: 28.9% (33.1%).
- **Hubs:** hub accounts are not pushed down; their median rank is 9 vs 11.5.

**Typology retrieval and claimability**
- **Retrieval** (`results/typology_retrieval_eval.json`): hit@1 / hit@3 of 0.900 / 1.000 for hybrid + rerank, vs 0.867 / 1.000 for BM25.
- **Narrative accuracy vs the true pattern** (`results/typology_accuracy_eval.json`): 4.2% on 144 linked true alerts, equal to its ceiling. One-hop facts rarely support the true multi-account scheme.
- **Claimability without an LLM** (`results/typology_claimability_eval.json`): two-hop evidence (F9) raises the ceiling from 4% to 43%, but top-3 is only 11%. Stack is claimable for 79% of stack alerts but retrieved for 6%, so retrieval is now the bottleneck. The per-pattern table is in [docs/RESULTS.md](docs/RESULTS.md).

**Agent graph vs single call** (`results/agent_eval_run3.json`; 20 report-day alerts; `gemini-3.5-flash-lite`; revised T04–T08 requirements)

| | Single call (F1–F7) | Agent graph (F1–F9) |
|---|---|---|
| Passed first time / repaired / blocked / degraded | 17 / 3 / 0 / 0 | **20 / 0 / 0 / 0** |
| First-attempt typology evidence-check failures | 3 | 0 |
| Typology accuracy on the 4 linked true alerts | 0 of 4 | 0 of 4 |
| LLM calls / tool calls per alert | 1.15 / 0 | 4.00 / 5.95 |
| Input / output tokens per alert | 1,932 / 433 | 4,919 / 1,070 |
| Latency, median / max | 6.7 s / 15.0 s | 19.2 s / 25.0 s |

The agent's drafts pass validation more often, and it shows a traceable plan with two-hop evidence. It is not shown to be more accurate, and it costs about 3.5× the LLM calls and 2.9× the latency. Runs 1 and 2 (`results/agent_eval_run1.json`, `results/agent_eval_run2.json`) are kept and described in [docs/RESULTS.md](docs/RESULTS.md).

### Status of the recordings and agent eval run 3

- **Demo recordings: saved, all 3** (`results/agent_demo_recordings.json`). Each investigation passed validation first time, with 4 LLM calls and 6 tool calls.
- **Agent eval run 3: complete** (`results/agent_eval_run3.json`). It ran all 20 alerts, with no 429s and no degraded runs. An earlier attempt that ran out of quota is kept as `results/agent_eval_run3_quota_exhausted.json`; it shows graceful degradation only.

## Screenshots

**v1.1 investigator**

1. **Overview:** opens on the demo day with the three demo alerts in the sidebar. ![Overview](docs/screenshots/01_overview.png)
2. **Queue in scorecard order:** score, rules and top reason; Demo 2, a high-scoring false positive, is #14. ![Queue](docs/screenshots/02_queue.png)
3. **Alert detail:** Demo 1 is ranked #28 by scorecard vs #2,228 by amount, with the reasons behind the score. ![Alert detail](docs/screenshots/03_alert_detail.png)
4. **Evidence facts:** F1–F6 from fixed, parameterised, read-only queries. ![Evidence facts](docs/screenshots/04_evidence_facts.png)
5. **Money flow:** counterparties over yesterday and today (blue = in, orange = out). ![Money flow](docs/screenshots/05_money_flow.png)
6. **Narrative:** a cached Gemini draft that passed validation, with an [F#] chip on every claim. ![Narrative](docs/screenshots/06_narrative.png)

**v2 agent investigation**

1. **Header:** peer-group and misalignment badges, the replay toggle and Run investigation; the graph pauses for review. ![Agent header](docs/screenshots/v2_01_agent_header.png)
2. **Tool calls:** allowlisted read-only tools, the facts each returned, and latency. ![Tool calls](docs/screenshots/v2_02_tool_calls.png)
3. **Typology search query:** the full query, built from the facts. ![Search query](docs/screenshots/v2_03_search_query.png)
4. **LLM calls:** four calls per investigation, within the 6-call / 8-tool / 60 s budget. ![LLM calls](docs/screenshots/v2_04_llm_calls.png)
5. **Typology cards:** retrieved candidates, with each evidence requirement checked in code. ![Typology cards](docs/screenshots/v2_05_typology_cards.png)
6. **Agent narrative:** passed validation, with [F#] fact and [T#] typology citations. ![Agent narrative](docs/screenshots/v2_06_narrative.png)
7. **Decision and audit trail:** a note is required, and every agent step, tool call and LLM call is logged. ![Decision and audit](docs/screenshots/v2_07_decision_audit.png)

## Design decisions and guardrails

- **Calibration vs report days:** thresholds, weights and peer points were set on Sep 1–6 without labels, and every metric is reported on Sep 7–10.
- **The scorecard ranks; humans decide:** no code path closes or files an alert.
- **The LLM never decides:** it drafts from numbered facts. The code validator checks that every number matches a cited fact, that key figures are present and that the typology is consistent with the facts. It repairs once, then blocks.
- **Read-only evidence:** DuckDB is opened read-only with fixed, parameterised queries; there's no free-form SQL.
- **Agents:**
  - They call only allowlisted tools, with schema-checked parameters scoped to the alert's own account and day.
  - Budgets are 6 LLM calls, 8 tool calls and 60 s; going over falls back to a fixed path, which is logged.
  - The graph pauses at `interrupt()` until the investigator resumes it with a decision and a note.
- **Typology claims need evidence:** each typology has machine-checkable requirements, and the validator downgrades an unsupported claim to "unclear".
- **Quota guard:** the first HTTP 429 stops all further LLM calls for the session, with no retry. Evals never overwrite results with a partial run.
- **Audit:** every agent step, tool call, LLM call, validation and decision goes to an insert-only log, with the scorecard version and prompt hash.
- **Tests:** offline, using FakeLLM, a tiny GMM and a 3-document typology library.

## Limitations

- **Synthetic data:** AMLworld HI-Small is simulated, so real typologies and false-positive drivers will differ.
- **Coarse scorecard and limited rules:** the scorecard weights are hand-set, and the rules cover 7.4% of laundering accounts.
- **Coarse labels:** an alert counts as true if the account touched any laundering transaction within ±1 day.
- **Short window, small samples:** there are only 4 report days, and the narrative and agent evals cover 20 alerts. Only 4 of those link to a true pattern, so accuracy comparisons are indicative only.
- **Typology accuracy is limited by evidence and retrieval:** two-hop facts cover one extra hop in a 2-day window, and the reranker often ranks unclaimable typologies first.
- **Free-tier LLM:** output varies between runs, so every run is reported. The GMM's K is at the edge of its grid.

## How this would run at a bank

- **An internally hosted, approved LLM:** no transaction data leaves the bank.
- **Model risk review:** the scorecard, peer model, validator, prompts and agent budgets go through review, with versioning. The scorecard version and prompt hash are already logged on every event.
- **Shadow mode first:** run beside the current queue for several months, comparing analyst outcomes with the ranking.
- **QA sampling:** humans keep reviewing a random sample of the alerts the scorecard ranks last.

## Next steps

- **Choose typologies by retrieval score among the claimable ones.** This is deliberately not applied to the reported numbers, because the idea came from reading the labelled claimability results. It needs a fixed rule tested on data that wasn't used to design it, such as AMLworld LI-Small. See [docs/RESULTS.md](docs/RESULTS.md#v2-next-steps).
- **A trained model** on windowed and graph features, with a date-based split, evaluated against the v1.1 scorecard with the same recall-constrained metric.
- **Longer evidence chains** for stack and bipartite schemes, and a larger agent-eval sample.

**Docs:**
- [docs/RESULTS.md](docs/RESULTS.md): full results
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- [docs/V2_PLAN.md](docs/V2_PLAN.md)
- [docs/PLAN.md](docs/PLAN.md)
- [docs/EVAL_AND_INTERVIEW.md](docs/EVAL_AND_INTERVIEW.md)
- [docs/PROGRESS.md](docs/PROGRESS.md)
- [kb/typologies/README.md](kb/typologies/README.md): the typology library

**License:** MIT.
