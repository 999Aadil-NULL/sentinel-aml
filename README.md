# SentinelAML: an AI copilot for AML alert triage

**Problem.** Bank transaction-monitoring rules raise thousands of alerts a day. Industry benchmarks put 85–90% of them as false positives, and each one takes 30–45 minutes of first-level analyst time. Investigators spend most of their day closing alerts on normal activity.

**What SentinelAML does.** It keeps the bank's rules and adds two things:
- A transparent risk scorecard that **ranks** alerts. This is v1; a trained model would be v2.
- An LLM that **gathers evidence and drafts the case narrative with citations**.

A human investigator makes every decision, and every step is logged for audit. Nothing is suppressed or auto-closed: the queue is only re-ordered.

## Results

How these numbers were produced:
- Thresholds and weights were set on **calibration days (Sep 1–6)** using alert volumes only, with no labels.
- Every metric below is measured on the **report days (Sep 7–10)**, which are held out.
- Each number is copied from the JSON file named in the right-hand column.
- The scorecard weights were not changed after seeing these results.

| Metric | Value | Source |
|---|---|---|
| Alerts raised by the rules (report days) | 9,322 (2,330 per day); 96.7% are false positives | `results/alerts_summary.json` |
| False-positive alerts moved below the last true alert, at **100% recall** of true alerts | 0.03%: 3 alerts (amount order 0.2%, random 0.1%) | `results/ranking_eval.json` |
| … at **95% recall** | 3.8% (amount 3.6%, random 5.0%) | `results/ranking_eval.json` |
| … at **90% recall** | 33.1% (amount 5.9%, random 10.2%) | `results/ranking_eval.json` |
| Precision in the top 100 alerts per day: amount order vs scorecard | 0.0375 vs 0.18 | `results/ranking_eval.json` |
| PR-AUC: random / amount order / scorecard (prevalence 0.0325) | 0.0345 / 0.0276 / 0.1278 | `results/ranking_eval.json` |
| Rule coverage: laundering accounts that got at least one alert | 7.4% (198 of 2,693) | `results/alerts_summary.json` |
| Estimated analyst-hours saved per 1,000 alerts at 100% / 95% / 90% recall (assumes 30 min per review) | 0.2 / 18.5 / 160.2 | `results/ranking_eval.json` |
| Narratives, **prompt v2** (20 alerts, v1.1 facts, `gemini-3.5-flash-lite`): passed first time / repaired / blocked / unavailable | 20 / 0 / 0 / 0 | `results/narrative_eval.json` |
| Prompt v2, first-attempt errors: numeric / missing citation / missing key figure / typology contradicts facts | 0% / 0% / 0% / 0% | `results/narrative_eval.json` |
| Prompt v2 latency (median / max) and tokens (mean, input / output) | 1.5 s / 5.4 s; 1,144 / 443 | `results/narrative_eval.json` |
| Narratives, prompt v1 (20 alerts, v1.0 facts): passed first time / repaired / blocked / unavailable | 17 / 2 / 0 / 1 | `results/narrative_eval_prompt_v1.json` |
| Prompt v1, first-attempt errors: numeric / missing citation | 5.3% / 5.3% (1 of 19 each, the same draft) | `results/narrative_eval_prompt_v1.json` |
| Prompt v1, earlier run: passed / repaired / blocked; first-attempt numeric errors | 18 / 1 / 1; 10% | `results/narrative_eval_run1.json` |
| Numeric-error rate in drafts **shown to the investigator** (all three runs) | 0% | the three files above |

**Scorecard v1.1 (2026-12-02).** The cross-currency/high-risk signal no longer counts self-transfers (own account to own account). This makes it match the evidence facts the investigator sees. It was a definitional fix made before seeing its effect, and it cost results at 95% recall (10.8% → 3.8%; v1.0 figures are in git history). Weights and thresholds are unchanged. The prompt-v1 narrative runs were drafted on v1.0 facts.

**Prompt v2 and validator checks 5–6 (2026-12-02).** A prompt-v1 draft for alert `2022-09-09|70_100428A51` passed validation while being vague: "received inflows and sent outflows", "a specific rank". It got there by *removing* numbers during its repair. Its typology, "pass-through/layering", also contradicted F3 ("funds did not simply pass through"). The validator now also requires the summary to state F1's inflow and outflow totals and F6's score and rank. It also rejects "pass-through/layering" when F3 says funds did not pass through. The repair instruction forbids fixing errors by deleting figures. Both checks have regression tests that use this alert's drafts. In the prompt-v2 run, 15 of 20 alerts had "did not pass through" in F3, and none used that typology. **The two narrative evals are not like for like.** The sample is spaced by score, and v1.1 changed the scores, so only 3 of the 20 alerts are the same. Treat 20/20 on 20 alerts as indicative, not as a rate.

**How to read the results:**
- **The scorecard beats both baselines on overall ranking.** Its PR-AUC is 3.7× random. In each day's top 100 alerts it finds 4.8× as many true alerts as sorting by amount. Sorting by amount is *worse than random* here, because laundering in this data doesn't sit in the largest transactions.
- **The scorecard only helps at 90% recall.** At 90% recall it defers 5.6× as much false-positive work as sorting by amount (33.1% vs 5.9%). At 95% recall it's no better than the baselines (3.8% vs amount 3.6% and random 5.0%). At 100% recall it defers almost nothing, because true alerts appear even at the lowest scores; for example, an R1-only alert scores 11.1. A coarse points scorecard can't separate those, which is the case for a trained model (v2).
- **The rules limit everything.** They raise only 7.4% of laundering accounts, and the scorecard can only rank what the rules raise.
- **The validator does its job, and it had a gap.**
  - **Prompt-v1 first-attempt failures:** one draft cited no facts, and another ran over the 120-word limit. Both passed after one repair. In an earlier run one draft was blocked, and the investigator saw facts only.
  - **The gap:** a draft could pass by being vague. The key-figure check (above) closes it. A passed narrative now always carries the alert's totals, score and rank.
  - **No unsupported number reached the investigator in any run.**
  - **LLM unavailable:** one prompt-v1 call failed with a server disconnect and was recorded as `unavailable`. That run's 34.7 s maximum latency was retry back-off on a busy API.
- **What the validator doesn't check.** Typology is checked against the facts only for pass-through. For example, "fan-out" for an account with 2 receivers isn't caught. The investigator still reads the facts.

## Pipeline

```
 HI-Small transactions (5,078,345 rows, 0.10% laundering)
        │  ingest → parquet (polars); DuckDB for queries
        ▼
 [1] RULES ENGINE  account × day → alerts (R1 large, R3 fan-in, R4 fan-out, R5 pass-through)
        ▼
 [2] RISK SCORECARD  points per rule + simple signals → score 0–100 + reason strings
        ▼
 [3] PRIORITISED QUEUE  (sorted by score; nothing removed)
        ▼  investigator opens an alert
 [4] EVIDENCE ASSEMBLER  fixed read-only queries → numbered FACTS (F1, F2, …)
        ▼
 [5] NARRATIVE DRAFTER  Gemini: facts → case summary citing [F#]; JSON output
        ▼
 [6] VALIDATOR  (code) every number & citation must match a fact; else repair once, then block
        ▼
 [7] STREAMLIT UI  queue (scorecard vs amount order toggle) · detail · decision buttons
        ▼
 [8] AUDIT LOG  (DuckDB table, insert-only)
```

**Guardrails, enforced in code and tested:**
- **Labels stay out of scoring.** They're used only for evaluation and never reach the scorecard, the evidence database or the prompt.
- **Evidence queries are fixed and read-only.** DuckDB is opened read-only, the queries are parameterised, and the LLM can't write SQL.
- **The LLM never decides.** It drafts text from the facts. Every number it writes must match a fact it cites, otherwise the draft is repaired once and then blocked.
- **Decisions belong to the investigator.** Each one needs a note and goes to an insert-only audit log.

## Screenshots

1. **Overview.** The app opens on the demo day (2022-09-09), with the three demo alerts one click away in the sidebar.

   ![Overview](docs/screenshots/01_overview.png)

2. **Queue in scorecard order.** It shows the score, the rules fired and the top reason. Demo 2, a high-scoring false positive, sits at #14.

   ![Queue](docs/screenshots/02_queue.png)

3. **Demo 1 detail.** The risk score, the alert's rank under both orders (#28 by scorecard vs #2,228 by largest amount), and the reasons behind the score.

   ![Demo 1 detail](docs/screenshots/03_alert_detail.png)

4. **Demo 1 evidence facts.** Facts F1–F6 come from fixed, parameterised, read-only queries, and the narrative may only cite these.

   ![Demo 1 facts](docs/screenshots/04_evidence_facts.png)

5. **Demo 1 money flow.** The alerted account's counterparties over yesterday and today (blue = in, orange = out, width ~ log USD).

   ![Demo 1 money flow](docs/screenshots/05_money_flow.png)

6. **Demo 1 narrative, from a live Gemini run** that passed validation. It shows the model, latency and tokens, with an [F#] citation on every claim.

   ![Demo 1 narrative](docs/screenshots/06_narrative.png)

7. **Investigator decision and audit trail.** Escalate, Close or Need more info; a note is required, and the decision goes to the insert-only audit log.

   ![Decision and audit trail](docs/screenshots/07_decision.png)

## v2: peer groups, typology library, investigation agents

v2 adds three components on top of v1.1, all behind `mode: v2` in `config.yaml`. The default is `v1`, which keeps the v1.1 pipeline, results and tests unchanged.

**How to switch to v2:**
1. In `config.yaml`, change the first line from `mode: v1` to `mode: v2`.
2. If you haven't built the peer groups yet, run `uv run python -m src.peers`, then `uv run python -m src.db`, which adds the peers table to the evidence DB.
3. Restart Streamlit: `uv run streamlit run app/streamlit_app.py`. Open the **Agent investigation (v2)** tab and click **Run investigation**. This needs `GEMINI_API_KEY` in `.env`, and the first run downloads two small retrieval models.

To go back, set `mode: v1`. The v1 tab works the same in both modes.
- **Separate evaluation:** each component is measured as its own method on the same report days. The v1.1 result files are not overwritten.
- **No labels:** the v2 components don't use labels. Labels are used only to score them.
- **No model training:** v2 adds an unsupervised peer model, retrieval, and LLM agents.

```
alert (from the v1.1 queue)
   │
   ▼
[A] PEER MODEL (GMM, fitted on calibration days, no labels) → fact F7: peer group, misalignment percentile
   │
   ▼
┌──────────── LangGraph investigation (checkpointed per alert, SQLite) ────────────────────────────┐
│ triage_agent ─► evidence_agent ─────────► typology_agent ─────► writer_agent ─► validator (code)  │
│  (plan: which   (allowlisted read-only    (typology library:    (narrative     │ fail ×1 ─► writer│
│   tools, which   tools → F1–F9, one       retrieval + code      [F#] + [T#])   │ fail ×2 ─► blocked│
│   hypotheses)    follow-up round)         requirement checks)                  ▼                  │
│ any agent over budget / LLM error ─► fixed path (fixed tools → one narrative call) ─► human_review │
│                                                                    interrupt() ⏸ until you decide │
└───────────────────────────────────────────────────────────────────────────────────────────────────┘
   │ resumed with Command(resume={decision, note})
   ▼
audit log: every node, tool call, LLM call, validation and decision
```

**Guardrails:**
- **Tools:** agents can only call allowlisted, read-only tools. Each tool's parameters are checked against a schema, and every tool is limited to the alert's own account and day.
- **Budgets:** 6 LLM calls, 8 tool calls and 60 s per alert. Going over switches to the fixed path and is logged.
- **Final gate:** the code validator, not an agent, approves the output.
- **Human decision:** the graph pauses before anything is decided.

### A. GMM peer groups

**Fit** (`results/peers_summary.json`, `results/ranking_eval_v2.json`):
- Fitted on 303,787 calibration accounts with at least 2 active days (sample of 100,000, seed 42).
- **BIC chose K = 16, the largest value in the grid, and was still falling.**
- Peer points (+3/+2/+1 at the 99th/95th/90th percentile) were committed before any evaluation.
- 8,761 of the 9,322 report-day alerts have enough history to be scored.

| Ordering (report days) | PR-AUC | False positives deferred at 100% / 95% / 90% recall | Precision in top 100/day | Median rank of hub alerts |
|---|---|---|---|---|
| random | 0.0345 | 0.1% / 5.0% / 10.2% | 0.025 | 1,171 |
| amount | 0.0276 | 0.2% / 3.6% / 5.9% | 0.0375 | 358.5 |
| v1.1 scorecard | 0.1278 | 0.0% / 3.8% / 33.1% | 0.18 | 11.5 |
| peer only | 0.1707 | 0.0% / 2.1% / 3.8% | 0.18 | 13 |
| **scorecard + peer** | **0.1915** | 0.0% / **7.8%** / 28.9% | **0.1875** | 9 |

**Reading:**
- **What improves:** adding peer points raises PR-AUC by 50% and doubles the false positives deferred at 95% recall (3.8% → 7.8%).
- **What it costs:** less is deferred at 90% recall (33.1% → 28.9%).
- **Hubs don't move down.** The planned hub check (share of hubs in the top 100) can't tell the orderings apart: only 15 hub accounts (≥ 100 counterparties) exist on report days, and every ordering puts all of them in the top 100. Their median rank shows peer scoring doesn't push them down, because they are unusual even for their own peer group.

### B. Typology library and retrieval

- **The library:** 12 typologies in `kb/typologies/`, written in my own words from FFIEC, FATF and FinCEN guidance and the AMLworld paper, and reviewed. Each has machine-checkable `evidence_requirements`.
- **Retrieval:** BM25 + `bge-small` dense search → RRF (k = 60) → `bge-reranker-base`. The query is built from the facts.
- **Validator:** a cited `[T#]` typology must exist, must have been retrieved for this alert, must meet its evidence requirements, and those facts must be cited. If only the typology fails after the repair, it becomes "unclear".

| Retrieval, 30 hand-written queries (`results/typology_retrieval_eval.json`) | hit@1 | hit@3 |
|---|---|---|
| BM25 | 0.867 | 1.000 |
| dense | 0.667 | 0.900 |
| hybrid (RRF) | 0.800 | 0.933 |
| **hybrid + rerank** | **0.900** | **1.000** |

The queries were written after the library and share its vocabulary, which flatters BM25 in particular.

**Typology vs the dataset's true pattern** (`results/typology_accuracy_eval.json`): all 144 true report-day alerts linked to a pattern, single call, facts F1–F7.
- 123 narratives passed and 21 were repaired.
- **Accuracy is 4.2%, which equals its ceiling.** The true typology meets its evidence requirements in only 4.2% of cases.
- 35.4% are "unclear". 60.4% name a different typology that the facts do support, mostly fan-out.
- Most linked patterns are multi-account schemes (stack 62, gather-scatter 27, bipartite 20). One-hop facts describe what the account itself did, not the scheme. That is why the agents gather two-hop evidence (F9).

**Claimability without an LLM: all 144 linked alerts** (`results/typology_claimability_eval.json`). This uses no narrative LLM calls. For every pattern-linked true alert, it runs the fact tools, retrieval (hybrid + rerank, top 3) and the code requirement checks.
- **One-hop:** facts F1–F7, which is what the single call sees.
- **Two-hop:** F1–F9, which is what the agent's default plan gathers.
- **ceiling:** the true typology is claimable at all, among all 12.
- **top-1 / top-3:** the true typology is the first, or any, of the claimable retrieved candidates.
- **unclear:** no retrieved candidate is claimable.
- An alert linked to several patterns counts as correct if any of them matches.

| True pattern (typology) | n | One-hop F1–F7: ceiling / top-1 / top-3 / unclear | Two-hop F1–F9: ceiling / top-1 / top-3 / unclear |
|---|---|---|---|
| **All** | 144 | 4% / 4% / 4% / 35% | 43% / 7% / 11% / 22% |
| Hub accounts | 21 | 29% / 29% / 29% / 29% | 33% / 33% / 33% / 14% |
| BIPARTITE (T06) | 20 | 10% / 10% / 10% / 45% | 10% / 10% / 10% / 25% |
| CYCLE (T05) | 8 | 0% / 0% / 0% / 0% | 50% / 12% / 25% / 0% |
| FAN-IN (T01) | 6 | 17% / 17% / 17% / 17% | 33% / 33% / 33% / 17% |
| FAN-OUT (T02) | 7 | 71% / 71% / 71% / 0% | 86% / 86% / 86% / 0% |
| GATHER-SCATTER (T03) | 27 | 11% / 11% / 11% / 48% | 15% / 15% / 15% / 30% |
| RANDOM (T08) | 16 | 0% / 0% / 0% / 25% | 50% / 19% / 44% / 12% |
| SCATTER-GATHER (T04) | 12 | 0% / 0% / 0% / 42% | 8% / 8% / 8% / 8% |
| STACK (T07) | 62 | 0% / 0% / 0% / 31% | 79% / 3% / 6% / 24% |

**Reading:**
- **Two-hop evidence raises the ceiling from 4% to 43%.** Stack goes from 0% to 79%, and cycle and random chain from 0% to 50%.
- **Retrieval is now the bottleneck.** The true typology is claimable much more often than it reaches the top 3 (top-3 11%). Stack is the clearest case: claimable for 79% of stack alerts but retrieved for 6%.
- **The two approaches agree:** the one-hop top-1 (4%) matches the LLM narrative's accuracy on the same 144 alerts (4.2%).
- **Bipartite stays at 10%:** T06 is not claimable (see the definition fix below). Its 10% comes from alerts also linked to another pattern.
- **A possible fix is listed under [v2 next steps](#v2-next-steps).** It is not applied to these numbers.

### C. Agent graph vs single call (run 3: `results/agent_eval_run3.json`; earlier runs kept)

Same 20 report-day alerts as the narrative eval, using `gemini-3.5-flash-lite`. Run 3 uses the revised T04–T08 requirements (definition fix below). The agent ran until the human-review pause and was not resumed, so no decision was recorded. The quota guard was on and did not trip: no 429s, and no degraded runs.

| | Single call (facts F1–F7) | Agent graph (F1–F9) |
|---|---|---|
| Passed first time / repaired / blocked / degraded | 17 / 3 / 0 / 0 | **20 / 0 / 0 / 0** |
| First-attempt typology evidence-check failures | 3 | 0 |
| Multi-hop typologies named (T04–T08) | 0 (not retrievable without F9) | 2 (random chain ×2) |
| Typology accuracy vs true pattern (4 linked true alerts) / "unclear" | 0 of 4 / 1 of 4 | 0 of 4 / 0 of 4 |
| LLM calls / tool calls per alert (mean) | 1.15 / 0 | 4.00 / 5.95 |
| Tokens per alert (mean, input / output) | 1,932 / 433 | 4,919 / 1,070 |
| Latency per alert (median / max) | 6.7 s / 15.0 s | 19.2 s / 25.0 s |

Run 3's latencies are higher than run 2's for both methods. That points to the service being slower on the day, so compare latency within a run, not across runs. Run 3 also has no retry waits, because a 429 is no longer retried.

**Run 3 on the 4 linked true alerts.** Neither method names the true typology. The scatter-gather alert is "unclear" for the single call and random chain (T08) for the agent. The bipartite alert and both stack alerts are fan-out (T02) for both methods. The claimability eval above suggests why: bipartite is not claimable, and stack is claimable but rarely retrieved.

**Run 2** (`results/agent_eval_run2.json`, earlier T04–T08 requirements):
- Passed first time / repaired: single call 15 / 5, agent 19 / 1.
- Multi-hop typologies named by the agent: 3 (random chain ×2, stack ×1).
- Accuracy on the 4 linked alerts: 0 of 4 for both methods.
- LLM calls per alert: 1.25 vs 4.05. Input tokens: 2,137 vs 4,834. Median latency: 2.3 s vs 7.5 s.

`results/agent_eval_run3_quota_exhausted.json` is an earlier run 3 attempt that ran out of quota. It shows graceful degradation, not a comparison.

**Run 1:** in run 1, the agent's typology matched the single call's on **all 20 alerts**. The agent gathered two-hop evidence (F9), but the retrieval query was built only from F1–F7, so multi-hop typologies were never retrieved. With F9 included, 14 of the 20 alerts meet a multi-hop typology's requirements. I fixed the query builder, which was a design gap found in the code, not tuned on labels, and ran again (run 2). Run 1 had 16 / 4 first-pass / repaired for the single call and 18 / 2 for the agent.

**Verdict:**
- **The agent isn't shown to be more accurate.** Only 4 alerts in this sample link to a true pattern, and both methods get 0 in all three runs.
- **What it adds:** more first-attempt passes, a traceable plan with tool calls, follow-up evidence (two-hop flows, counterparty history), and multi-hop typology claims that are checked against that evidence.
- **What it costs (run 3):** about 3.5× the LLM calls, 2.5× the input tokens, and 2.9× the median latency.

### v2 limitations

- **Retrieval often puts the wrong typology first.** The reranker tends to rank funnel account (T11) first even when its requirements fail. The validator stops it from being claimed, but it takes a candidate slot.
- **Definition fix to T04–T08** (2026-12-02; a definition fix, not label tuning). The F9 requirements added in step 3 were too loose. For example, T07 "stack" accepted any 2 receivers that sent anything onward. F9 now also reports `n_forwarding_50`: receivers whose onward payments in the 2-day window are at least 50% of what this account sent them. The changes:
  - **T07 stack:** at least 3 such receivers, and at least 2 onward accounts.
  - **T04 scatter-gather:** at least 2 such receivers, plus at least 1 converging onward account.
  - **T08 random chain:** at most 3 receivers, and at least 1 such receiver.
  - **T06 bipartite:** now unclaimable. It needs evidence about who else pays this account's receivers, which no tool provides; the old rule matched almost any active account.
  - **T05 cycle:** reviewed and unchanged.

  The changes were made from the typology definitions in the library, before the claimability eval above was run. `n_forwarding_50` is an approximation: a receiver's onward total includes all its outgoing payments in the window, and the order of payments isn't checked. Details are in `kb/typologies/README.md`.
- **Typology accuracy is limited by the evidence.** Two-hop flows cover one extra hop in a two-day window; stack and bipartite schemes can span more.
- **The samples are small and the LLM varies between runs,** so every run is reported. The peer model's K is at the edge of its grid.

### Recorded runs and the quota guard

- **Quota guard.** The first HTTP 429 from Gemini stops all further LLM calls for that session (one browser session in the app, one script run otherwise). A 429 is not retried; only 500/503 are. The agent graph then falls back to the facts-only path without calling the API. If `eval.agent_eval` hits a 429, it stops and writes `results/agent_eval_aborted_quota.json`, never `results/agent_eval.json`.
- **Recorded runs.** `python -m src.agents.replay` records the full investigation (timeline, tool calls, typology cards, narrative, validation, audit events) for the 3 demo alerts into `results/agent_demo_recordings.json`. Only complete runs are saved: paused for review, not degraded, and a narrative that passed or was repaired. When the LLM is unavailable (no key, API error, or quota guard tripped), the agent tab replays the recorded run with a **recorded run** badge. You can also pick it with the "Replay recorded run" toggle. A replay makes no LLM or tool calls. The code validator re-checks the recorded narrative against the recorded facts, and the investigator's decision is still required and is logged with `recorded_run: true`.

### v2 next steps

- **Choose typologies by retrieval score among the claimable ones (not implemented).** Today the system takes retrieval's top 3 and keeps those whose evidence requirements pass. The alternative is to run the requirement checks on all 12 typologies first, then rank only the claimable ones by retrieval score. This would stop typologies that can't be claimed, such as funnel account (T11), from using up candidate slots. On the claimability eval, top-1 and top-3 accuracy would be capped by the two-hop ceiling (43%), not by retrieval.

  **Why it wasn't applied after the fact:** the idea came from reading the labelled claimability results above. Changing the selection rule and then reporting it on the same 144 alerts would make those alerts both the tuning set and the test set. The improvement would look larger than it is, against the rule that labels are for evaluation only. To test it fairly:
  1. Fix the rule in advance.
  2. Measure it on alerts that weren't used to design it, for example another AMLworld dataset such as LI-Small.
  3. Report the trade-off as well as accuracy: fewer "unclear" answers can also mean more confident wrong claims.

## Run it

```bash
uv sync
uv run python -m src.ingest           # data/raw/HI-Small_*.csv → parquet (data not committed)
uv run python -m src.alerts           # rules + scorecard → alerts, results/alerts_summary.json
uv run python -m src.evaluate         # results/ranking_eval.json, results/recall_curve.png
uv run python -m src.db               # read-only evidence DB for the copilot
uv run python -m eval.narrative_eval  # needs GEMINI_API_KEY in .env (see .env.example)
uv run streamlit run app/streamlit_app.py
uv run pytest -q                      # offline: FakeLLM and fake retrieval models

# v2 (set mode: v2 in config.yaml for the app's agent tab)
uv run python -m src.peers                       # GMM peer groups → data/peers_alerts.parquet, results/peers_summary.json
uv run python -m src.db                          # rebuild the evidence DB with the peers table
uv run python -m src.evaluate_v2                 # results/ranking_eval_v2.json
uv run python -m eval.typology_eval --retrieval  # results/typology_retrieval_eval.json
uv run python -m eval.typology_eval --accuracy --n 144   # results/typology_accuracy_eval.json (Gemini)
uv run python -m eval.typology_claimability_eval # results/typology_claimability_eval.json (no LLM)
uv run python -m src.agents.replay              # record the 3 demo investigations → results/agent_demo_recordings.json (Gemini)
uv run python -m eval.agent_eval                 # results/agent_eval.json (Gemini)
```

The app opens on Demo 1 on the demo day, with three demo alerts one click away. v1 narratives are cached, so the v1 demo works without the LLM. The agent tab needs the LLM and downloads two small retrieval models on first use.

## Limitations

- **The data is synthetic.** IBM AMLworld HI-Small is a simulated world, so no customer data is involved. Real typologies and false-positive drivers will differ.
- **The weights are hand-set.** The scorecard weights come from domain reasoning, not fitting. They're explainable, but coarse, which is why the 100% and 95% recall results are weak.
- **The rules limit coverage.** They raise only 7.4% of laundering accounts on the report days; most laundering touches a few modest transactions that no rule raises. The thresholds were calibrated on alert volume, not tuned on labels.
- **FX rates are approximate.** They're derived from the data's own cross-currency transactions; `results/fx_rates.json` has the rates.
- **The labels are coarse.** An alert counts as true if the account touched any laundering transaction within ±1 day, so some large hubs count as "true" because of one transaction.
- **The evaluation window is short.** There are only 4 report days, and the narrative eval covers 20 alerts, so the rates are indicative only.
- **The LLM is a free-tier API.** `gemini-3.5-flash-lite` is used because the larger models were overloaded. Output varies between runs, which is why every narrative run is reported.

## How this would run at a bank

- **Model hosting:** an internally hosted, approved LLM; no transaction data leaves the bank.
- **Model risk validation:** the scorecard, validator and prompt go through model risk review, with versioning. The scorecard version and prompt hash are already logged on every event.
- **Shadow mode first:** run beside the current queue, change nothing, and compare analyst outcomes against the ranking for several months.
- **Sampled QA of low-score alerts:** humans keep reviewing a random sample of the alerts the scorecard puts last, to catch the true cases a coarse score misses.
- **Next model:** a trained model on windowed and graph features, with a date-based split, evaluated **against the v1 scorecard** on the same report days and with the same recall-constrained metric.
- **Agents in production:** the v2 agent graph would run in shadow mode, with its budgets, allowlist and audit trail reviewed by model risk, before any investigator relies on it.

**Docs:** `docs/ARCHITECTURE.md` · `docs/PLAN.md` · `docs/EVAL_AND_INTERVIEW.md` · `docs/PROGRESS.md` · `CLAUDE.md` (rules for the coding assistant)
