# Architecture — SentinelAML

## 1. Design principles (say these in the interview)

1. **Coverage first.** Regulators punish missed laundering far more than wasted analyst time. The model **reorders** the queue; it doesn't suppress alerts. The headline metric is false-positive work removed **while keeping 100% (or 95%) recall**.
2. **Split the jobs between ML and the LLM.** Tabular/graph ML is better at *scoring*. The LLM is better at *assembling and explaining evidence*. Research on LLM AML triage found grounding makes outputs auditable (citation validity 0.98) but LLM judgment alone is weak (escalate F1 0.62), so the LLM never decides.
3. **Human in the loop, by design.** Matches how large banks deploy agents today: assistive, with human oversight.
4. **Everything auditable.** Model version, features, evidence facts, prompt hash, narrative, and the investigator's decision are stored per alert.

## 2. Pipeline

```
 HI-Small transactions (5.08M rows, 0.10% laundering)
        │  ingest → parquet (polars), DuckDB views
        ▼
 [1] RULES ENGINE (bank's existing monitoring, simulated)
        account × day windows → alerts with rule_ids that fired
        ▼
 [2] FEATURE BUILDER  (as of alert time; no future data)
        velocity · amounts · counterparties · pass-through · currency/format · graph
        ▼
 [3] RISK MODEL  LightGBM, trained on earlier days → risk score + top SHAP reasons
        ▼
 [4] PRIORITISED QUEUE  (sorted by score; nothing removed)
        ▼  investigator opens an alert
 [5] EVIDENCE ASSEMBLER  fixed read-only queries → numbered FACTS (F1, F2, …)
        ▼
 [6] NARRATIVE DRAFTER  Gemini: facts → case summary citing [F#]; JSON schema
        ▼
 [7] VALIDATOR  every number & citation must match a fact; else block + flag
        ▼
 [8] INVESTIGATOR UI (Streamlit)  score, reasons, facts, subgraph, draft
        decision: Escalate / Close / Need more info  + note
        ▼
 [9] AUDIT LOG (DuckDB table, append-only)
```

## 3. Data: IBM AMLworld HI-Small

- Download from Kaggle: "IBM Transactions for Anti Money Laundering (AML)" (`ealtman2019/ibm-transactions-for-anti-money-laundering-aml`). Files: `HI-Small_Trans.csv`, `HI-Small_accounts.csv`, `HI-Small_Patterns.txt`.
- A synthetic multi-agent world with good and bad actors; every transaction carries a laundering tag.
- HI-Small: 5,078,345 transactions, ~515k accounts; 0.102% laundering (5,177 transactions).
- Laundering patterns modelled: fan-in, fan-out, bipartite, stack, random, cycle, scatter-gather and gather-scatter. `Patterns.txt` lists the pattern groups (use them for per-pattern recall).
- Transaction columns (verify the headers on load): `Timestamp, From Bank, Account, To Bank, Account(.1), Amount Received, Receiving Currency, Amount Paid, Payment Currency, Payment Format, Is Laundering`.
- **Account id = (bank, account)**, because account numbers alone may repeat across banks.

**Temporal split** (by transaction day, following prior work that used Sept 1–6 train, Sept 7–8 validation, Sept 9–18 test): verify the actual date range after loading. Drop the sparse tail days if the data has them, and record the final boundaries in PROGRESS.md.

## 4. [1] Rules engine (`src/rules.py`)

Unit = **(account, day)**. Each rule produces a boolean; an alert is created if ≥1 rule fires. Thresholds live in `config.yaml` and are tuned on the **train** days so that roughly 0.5–2% of active account-days alert (realistic volume).

| Rule id | Scenario | Logic (per account-day, USD-converted amounts) |
|---|---|---|
| R1_LARGE | Large value | any single txn ≥ T_large |
| R2_STRUCT | Structuring | ≥ 3 outgoing txns each in [0.8·T_ctr, T_ctr) within 24 h (T_ctr = 10,000) |
| R3_FANIN | Fan-in | distinct senders in 24 h ≥ N_in |
| R4_FANOUT | Fan-out | distinct receivers in 24 h ≥ N_out |
| R5_PASSTHRU | Rapid movement | in ≥ X and out ≥ 0.9·in within 48 h |
| R6_XCCY | Cross-currency / high-risk format | ≥ 1 txn with currency change or format ∈ {Bitcoin, …} above T_x |
| R7_NEWCP | New counterparties | ≥ K first-time counterparties in a day |

**Alert label:** `1` if the account sent or received any `Is Laundering = 1` transaction within the alert window (day ± 1), else `0`. Also report **rule coverage**: the share of all laundering accounts in the test period that get ≥1 alert. Rules can't catch everything, and your model can't recover what the rules never raised. Say this in the interview.

## 5. [2] Features (`src/features.py`), computed only from data ≤ the alert day

| Group | Examples |
|---|---|
| Rule context | which rules fired (one-hot), number of rules fired |
| Velocity | txn count and sum in/out over 1, 3, 7 days; ratio of today vs the 7-day average |
| Amounts | max, mean, std; share of round amounts; share just under 10k |
| Counterparties | distinct in/out counterparties 1/7 d; share new; distinct banks |
| Flow | pass-through ratio (out/in within 48 h); time between in and out (median) |
| Format/currency | share per payment format; currency-change count |
| Graph (1–2 hop, 7-day window) | in/out degree; 2-hop reach; **cycle membership** (does a ≤4-hop directed cycle return to the account?); fan-in/out to "hub" accounts |
| History | prior alerts in the last 7 days |

Implementation: polars group-bys for velocity. For graph features, build a 7-day edge list in DuckDB and compute with networkx **only for alerted accounts** (keeps it fast).

## 6. [3] Risk model (`src/model.py`)

- LightGBM binary classifier; `scale_pos_weight` for imbalance; early stopping on the validation days (metric: PR-AUC).
- Baselines: (a) **rules order** (alerts sorted by the number of rules fired, then amount); (b) logistic regression on the same features.
- Explanations: LightGBM `pred_contrib=True` → top-5 feature contributions per alert → plain-English reason strings ("12 distinct senders in 24 h, 4.3× usual").
- Save `models/lgbm_<date>.txt` + `feature_list.json` + `model_card.md`.

## 7. [5] Evidence assembler (`src/evidence.py`)

Fixed, parameterised DuckDB queries (read-only connection), each returning **facts** with ids:

| Fact type | Example fact |
|---|---|
| F-summary | "Account B12/8000A1 received 14 transfers totalling 182,340 USD on 2022-09-10." |
| F-counterparties | "Funds came from 12 distinct accounts at 9 banks; 11 were new counterparties." |
| F-passthrough | "93% of inflows (169,500 USD) were sent out within 26 hours." |
| F-format | "7 outgoing payments used ACH; 2 involved currency conversion (EUR→USD)." |
| F-cycle | "A 3-hop path returns funds to the account: A→B→C→A." |
| F-history | "2 prior alerts in the last 7 days (R3_FANIN, R5_PASSTHRU)." |
| F-model | "Risk score 0.91 (top 2% of today's alerts). Top drivers: …" |

Each fact = `{id, text, values: {name: number}, query_name, params}`. Also export a small **subgraph** (≤ 40 edges) for the UI.

## 8. [6] Narrative drafter (`src/narrative.py`) + [7] validator

- Prompt (`prompts/narrative_v1.md`): role = AML analyst assistant; input = facts only; output JSON:
  `{summary (≤120 words), typology_hypothesis (one of the 8 patterns | "unclear"), red_flags: [{text, fact_ids}], missing_information: [..], recommended_next_steps: [..]}`.
  Rules in the prompt: cite `[F#]` for every claim; use only the numbers in the facts; never conclude guilt or recommend filing; say "insufficient evidence" when needed.
- Gemini via `google-genai`, temperature 0, JSON schema output; the model id comes from `.env`. The data is synthetic, so the free tier is fine (say this: a real bank would use an approved, internally hosted model).
- **Validator (code, not LLM):**
  1. Every red flag has ≥1 fact id, and every cited id exists.
  2. Every number in the text (amounts, counts, percentages) matches a value in the cited facts (tolerance: rounding to 1%).
  3. Banned phrases: "is guilty", "file a SAR", "definitely laundering", … → block.
  4. On failure: one retry with the errors appended; then mark the narrative `blocked` and show the facts only.

## 9. [8] Investigator UI (`app/streamlit_app.py`)

- Left: today's queue (score, rules fired, top reason), with a toggle **rules order ↔ model order** (the demo moment).
- Right: alert detail: score + reasons, the facts table, the subgraph (pyvis or a networkx → matplotlib PNG), the narrative with clickable [F#], the validator status.
- Decision buttons: Escalate / Close / Need info + a note → written to the audit log.
- (Optional) FastAPI: `GET /queue?day=`, `GET /alerts/{id}`, `POST /alerts/{id}/narrative`, `POST /alerts/{id}/decision`.

## 10. [9] Audit log (DuckDB table `audit_events`, insert-only)

`event_id, ts, alert_id, actor (system|investigator), event (scored|evidence_built|narrative_drafted|narrative_blocked|decision), model_version, prompt_hash, payload_json`.

## 11. Folder layout

```
aml-copilot/
├── CLAUDE.md README.md config.yaml .env.example Makefile pyproject.toml
├── data/            (gitignored: raw csv, parquet)
├── src/  ingest.py rules.py label.py features.py model.py evaluate.py evidence.py narrative.py validator.py audit.py llm.py
├── prompts/narrative_v1.md
├── app/streamlit_app.py   api/main.py (optional)
├── results/  (json + plots, committed)
├── models/   (gitignored)
└── tests/
```

## 12. Hardware and time

5M rows fit comfortably in polars/DuckDB on a laptop (a few GB of RAM). LightGBM trains in minutes on CPU. No GPU is needed. The LLM is used only per opened alert and for the 20–50-alert narrative eval.
