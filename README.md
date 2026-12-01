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

## Run it

```bash
uv sync
uv run python -m src.ingest           # data/raw/HI-Small_*.csv → parquet (data not committed)
uv run python -m src.alerts           # rules + scorecard → alerts, results/alerts_summary.json
uv run python -m src.evaluate         # results/ranking_eval.json, results/recall_curve.png
uv run python -m src.db               # read-only evidence DB for the copilot
uv run python -m eval.narrative_eval  # needs GEMINI_API_KEY in .env (see .env.example)
uv run streamlit run app/streamlit_app.py
uv run pytest -q                      # 56 tests, no network
```

The app opens on the demo day with three demo alerts one click away. Their narratives are cached, so the demo works without the LLM.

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
- **v2:** a trained model on windowed and graph features, with a date-based split, evaluated **against the v1 scorecard** on the same report days and with the same recall-constrained metric.

**Docs:** `docs/ARCHITECTURE.md` · `docs/PLAN.md` · `docs/EVAL_AND_INTERVIEW.md` · `docs/PROGRESS.md` · `CLAUDE.md` (rules for the coding assistant)
