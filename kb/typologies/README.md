# Typology library (V2_PLAN §3) — reviewed and approved 2026-12-02

Written in our own words from public guidance (no copied text). Not derived from this dataset's labels.
Each file: YAML front-matter + body (definition, red flags, what weakens it, what to check next).

## Front-matter schema
```yaml
id: T02
name: Fan-out (dispersal)
aliases: [scatter, distribution]
evidence_requirements:      # ALL must hold on the cited facts, or the typology may not be claimed
  - fact: F2                # fact id from the evidence assembler
    value: n_receivers      # a key in that fact's `values`
    op: ">="                # one of >=, >, <=, <, ==
    threshold: 8
requires_evidence: []       # evidence types the 1-hop facts F1-F7 cannot provide (e.g. two_hop_flow);
                            # until a tool supplies them, the typology cannot be claimed
sources:
  - title: ...
    url: ...
```

## Fact values available (v1.1 + v2 step 1)
- F1: n_in, in_usd, n_out, out_usd (today, self-transfers excluded)
- F2: n_senders, n_sender_banks, n_receivers, n_receiver_banks (today)
- F3: in_2d_usd, out_2d_usd, out_pct_of_in (only when out <= 2x in) or out_times_in, flag_no_pass_through
- F4: format_<Format>, n_currency_change, n_high_risk_format (+ self-transfer counts when present)
- F5: prior_alert_days, history_window_days
- F6: score, rank_in_day, alerts_in_day
- F7 (mode v2): group_share_pct, misalignment_pct, devN_z

## Thresholds
"Many" counterparties = 8, the same as the R3/R4 rule thresholds (set on calibration alert volumes,
no labels). These are review points: change them here, not in code.

## Two-hop evidence (V2_PLAN §4, step 3)
`two_hop_flow` returns F9: n_receivers_2d, n_forwarding, n_forwarding_50 (receivers whose onward payments
in the window are >= 50% of what this account sent them), n_second_hop, onward_usd, onward_pct_of_sent,
n_converging, n_return (window [day-1, day], same as F3). T04-T08 can be claimed only when the agent ran
two_hop_flow.

**Definition review (2026-12-02; definition fixes, not label tuning):**
- T07 stack: `n_forwarding_50 >= 3` and `n_second_hop >= 2` (was: any 2 forwarding receivers). A middle
  layer passes the money on; receivers that forward a little are ordinary payers.
- T04 scatter-gather: `n_forwarding_50 >= 2` and `n_converging >= 1` (was: receivers >= 2 and converging >= 1).
  The intermediaries must pass the money on, not merely share a payee.
- T08 random chain: `n_receivers <= 3` and `n_forwarding_50 >= 1` (was: any forwarding). Each hop moves the
  money on.
- T06 bipartite: now also `requires_evidence: receivers_other_senders`, so it is not claimable. Bipartite
  means the output accounts are paid by several input accounts; F9 shows where this account's receivers
  send money, not who else pays them, so the old rule matched almost any active account.
- T05 cycle: unchanged; money returning to the account (or one of its senders) is the defining evidence.
Approximation in n_forwarding_50: a receiver's onward total counts all its outgoing payments in the window
(possibly money from other sources), and the order of payments inside the window is not checked.

## Formerly not assertable from 1-hop facts
T04 scatter-gather, T05 cycle, T06 bipartite, T07 stack, T08 random layering chain.
T09 structuring needs a just-below-threshold transaction count, which no fact provides yet.
