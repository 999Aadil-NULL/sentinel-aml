# Architecture — SentinelAML (overnight v1: no model training)

## 1. Design principles (say these in the interview)

1. **Coverage first.** Missed laundering is the failure regulators punish. The system **reorders** the alert queue; it never suppresses an alert. The headline metric is the false-positive work that sits below the point where 100% (or 95%) of true cases have already been reviewed.
2. **Transparent scoring in v1.** A hand-weighted risk scorecard (points per red flag): explainable to auditors, no training, and a clear baseline for a trained model in v2.
3. **Split the jobs between rules/scoring and the LLM.** The scorecard ranks; the LLM only assembles and explains evidence. Research on LLM AML triage found grounding makes outputs auditable (citation validity 0.98) but LLM judgment alone is weak (escalate F1 0.62), so the LLM never decides.
4. **Human in the loop + audit log.** The investigator decides; every step is logged.

## 2. Pipeline

```
 HI-Small transactions (≈5.08M rows, 0.10% laundering)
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

## 3. Data: IBM AMLworld HI-Small (Kaggle)

- Dataset: "IBM Transactions for Anti Money Laundering (AML)" (`ealtman2019/ibm-transactions-for-anti-money-laundering-aml`). Use **`HI-Small_Trans.csv`** (and `HI-Small_Patterns.txt` if time allows).
- Fully synthetic: a multi-agent simulated world; every transaction has an `Is Laundering` tag. HI-Small ≈ 5.08M transactions, 0.10% laundering, 8 typologies (fan-in, fan-out, bipartite, stack, random, cycle, scatter-gather, gather-scatter).
- Columns (verify on load): `Timestamp, From Bank, Account, To Bank, Account(.1), Amount Received, Receiving Currency, Amount Paid, Payment Currency, Payment Format, Is Laundering`.
- **Account id = bank + account.**
- **Amounts:** to stay fast, use `Amount Paid` only where `Payment Currency == "US Dollar"` for the amount-based rules, and a fixed USD rate table in `config.yaml` for the other currencies (approximate is fine; state it).
- **Calibration vs report days:** set the rule thresholds and scorecard weights by looking only at the **first ~6 days** (without labels: look at alert volumes only). Report every metric on the **remaining days**. That keeps the evaluation honest without any training.

## 4. [1] Rules engine (`src/rules.py`)

Unit = **(account, day)**. An alert = ≥1 rule fired. Thresholds live in `config.yaml`; aim for ~0.5–2% of active account-days alerting.

| Rule | Scenario | Logic |
|---|---|---|
| R1_LARGE | Large value | any txn ≥ T_large (USD) |
| R3_FANIN | Fan-in | distinct senders that day ≥ N_in |
| R4_FANOUT | Fan-out | distinct receivers that day ≥ N_out |
| R5_PASSTHRU | Rapid pass-through | inflow ≥ X and outflow ≥ 0.9 × inflow, same day or next day |

**Alert label** (evaluation only, never used for scoring): `1` if the account sent or received any `Is Laundering = 1` txn on day ± 1.
**Rule coverage:** the share of laundering accounts (report days) that get ≥1 alert. The scorecard can only rank what the rules raise.

## 5. [2] Risk scorecard (`src/score.py`)

Weights live in `config.yaml`, set from domain reasoning **before** looking at the labels. Starting point:

| Signal | Points |
|---|---|
| R5_PASSTHRU fired | 4 |
| R3_FANIN fired | 3 |
| R4_FANOUT fired | 3 |
| R1_LARGE fired | 2 |
| ≥2 rules fired together | +2 |
| Distinct counterparties that day ≥ 10 | +2 (≥ 5: +1) |
| Any cross-currency or high-risk format (e.g. Bitcoin) txn | +1 |
| Alerted on another day in the past 3 days | +1 |

`score = 100 × points / max_points`. Each contributing signal produces a **reason string**, e.g. "12 distinct senders today; 94% of inflows sent out within 1 day".

**Baselines for comparison:** (a) order by largest transaction amount; (b) random order (precision = the base rate).

## 6. Evaluation (`src/evaluate.py`), on report days only

1. Alert volume, the share of alerts that are false positives, rule coverage (and per-typology coverage if Patterns.txt is parsed)
2. PR-AUC: scorecard vs amount order vs random
3. **FP work deferred at fixed recall:** sort by score; find the smallest prefix containing 100% / 95% / 90% of true alerts; report the share of FP alerts below that cut
4. Precision@100 per day (team-capacity view)
5. Estimated analyst-hours per 1,000 alerts = deferred FP share × 1000 × minutes_per_alert / 60 (default 30 min, from the 30–45 min L1 benchmark range; state it as an assumption)

Output: `results/ranking_eval.json` (with a meta block: date, git sha, config, days used) + `results/recall_curve.png` (recall vs % of alerts reviewed, three lines).

## 7. [4] Evidence assembler (`src/evidence.py`)

Read-only DuckDB connection (`read_only=True`), fixed parameterised queries only. Output facts: `{id, text, values: {name: number}}`.

| Fact | Example |
|---|---|
| F1 summary | "Received 14 transfers totalling 182,340 USD on 2022-09-10; sent 9 totalling 171,200 USD." |
| F2 counterparties | "Inflows came from 12 distinct accounts at 9 banks." |
| F3 pass-through | "94% of inflows were sent out by the next day." |
| F4 formats/currency | "7 outgoing payments used ACH; 2 involved a currency change." |
| F5 history | "Alerted on 2 of the previous 3 days." |
| F6 score | "Risk score 82/100: fan-in, pass-through, multiple rules." |

Plus a small 1–2-hop money-flow edge list (≤ 30 edges) for a picture in the UI.

## 8. [5] Narrative drafter + [6] validator

- `prompts/narrative_v1.md`: role = AML analyst assistant; **input = facts only**; output JSON `{summary (≤120 words), possible_typology (fan-in | fan-out | pass-through/layering | unclear), red_flags: [{text, fact_ids}], missing_information: [..], next_steps: [..]}`. Rules: cite `[F#]` for every claim, use only numbers from the facts, never conclude guilt or recommend filing, say "insufficient evidence" when appropriate.
- `src/llm.py`: `google-genai`, model id from `.env`, temperature 0, JSON output; `FakeLLM` for tests. The data is synthetic, so the free tier is acceptable (at a bank: an approved, internally hosted model).
- `src/validator.py` (code, not the LLM): (1) every red flag cites ≥1 existing fact id; (2) every number in the text matches a value in the cited facts (±1%); (3) banned phrases ("is guilty", "file a SAR", "definitely laundering"…). On failure: one repair retry with the errors appended → else `blocked`, and the UI shows the facts only.

## 9. [7] Streamlit UI (`app/streamlit_app.py`)

- Sidebar: day picker; an order toggle **Scorecard ↔ Largest amount**.
- Queue table: score, rules fired, top reason.
- Detail: reasons, the facts table, the money-flow picture (networkx → matplotlib), a "Draft narrative" button → the narrative with [F#] + validator status.
- Decision: Escalate / Close / Need info + note → audit log.

## 10. [8] Audit log

DuckDB table `audit_events` (insert-only): `event_id, ts, alert_id, actor, event (scored|evidence_built|narrative_drafted|narrative_blocked|decision), scorecard_version, prompt_hash, payload_json`.

## 11. Folder layout

```
aml-copilot/
├── CLAUDE.md README.md config.yaml .env.example pyproject.toml
├── data/        (gitignored)
├── src/ ingest.py rules.py label.py score.py evaluate.py evidence.py llm.py narrative.py validator.py audit.py
├── prompts/narrative_v1.md
├── app/streamlit_app.py
├── eval/narrative_eval.py
├── results/     (committed)
└── tests/
```

## 12. v2 (only after the interview, or if time is left over)

Replace the scorecard with LightGBM on windowed + graph features, using a date-based train/val/test split, and report it **against the v1 scorecard** on the same report days.
