"""Typology claimability vs the true pattern, with NO narrative LLM calls (V2 follow-up).

  python -m eval.typology_claimability_eval

For EVERY report-day true alert linked to a pattern in HI-Small_Patterns.txt (same link rule as the labels:
the account is in a pattern transaction on day-1..day+1), run the fact tools, the retrieval and the code
evidence-requirement checks, in two variants:
  one_hop: facts F1-F7 (what the single call sees)
  two_hop: facts F1-F9 (+ counterparty_history F8, two_hop_flow F9; what the agent's default plan gathers)
Deterministic "system answer" without an LLM: the retrieved candidates (top 3, hybrid + rerank) that are
claimable; top-1 = the highest-ranked claimable candidate, "unclear" if none.
Reported overall, per true pattern and for hub accounts (>= 3 transactions in the pattern):
  ceiling  = the true typology is claimable at all (any of the 12, regardless of retrieval)
  top1     = top-1 claimable retrieved candidate is the true typology
  top3     = the true typology is among the claimable retrieved candidates
  unclear  = no retrieved candidate is claimable
Labels/patterns are used here only to score (evaluation only).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from eval.typology_eval import PATTERN_TO_T, linked_true_alerts
from src.common import load_config, meta, write_json

VARIANTS = ("one_hop", "two_hop")


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def aggregate(rows: list[dict[str, Any]], variant: str) -> dict[str, Any]:
    n = len(rows)
    x = [r[variant] for r in rows]
    return {
        "n": n,
        "ceiling": _rate(sum(v["ceiling"] for v in x), n),
        "top1": _rate(sum(v["top1_correct"] for v in x), n),
        "top3": _rate(sum(v["top3_hit"] for v in x), n),
        "unclear": _rate(sum(v["top1"] == "unclear" for v in x), n),
        "top1_counts": dict(Counter(v["top1"] for v in x).most_common()),
        "claimable_counts": dict(Counter(t for v in x for t in v["claimable"]).most_common()),
    }


def run() -> dict[str, Any]:
    from src.agents.tools import run_tool
    from src.db import connect_ro, default_db_path
    from src.evidence import Fact, build_evidence
    from src.typology.check import supported
    from src.typology.index import TypologyIndex, default_models
    from src.typology.kb import load_kb
    from src.typology.query import build_query

    cfg = load_config()
    kb = load_kb()
    e, r = default_models()
    index = TypologyIndex(kb, e, r)
    linked = linked_true_alerts(cfg)
    rows = []
    con = connect_ro(default_db_path())
    try:
        for i, s in enumerate(linked.iter_rows(named=True), 1):
            ev = build_evidence(con, s["alert_id"], include_peer=True)
            a = ev.alert
            base = {"account": a["account_id"], "day": str(a["day"])}
            extra = [Fact(**f) for t in ("counterparty_history", "two_hop_flow")
                     for f in run_tool(con, a, t, dict(base))["facts"]]  # fmt: skip
            truth = {PATTERN_TO_T[p] for p in s["patterns"]}
            row: dict[str, Any] = {"alert_id": s["alert_id"], "true_patterns": s["patterns"],
                                   "hub_patterns": s["hub_patterns"]}  # fmt: skip
            for variant, facts, avail in (("one_hop", ev.facts, set()),
                                          ("two_hop", ev.facts + extra, {"two_hop_flow"})):  # fmt: skip
                claimable = supported(kb, facts, avail)
                retrieved = [h["id"] for h in index.search(build_query(facts), "hybrid_rerank", 3)]
                top3 = [t for t in retrieved if t in claimable]
                top1 = top3[0] if top3 else "unclear"
                row[variant] = {"claimable": claimable, "retrieved": retrieved, "top3": top3, "top1": top1,
                                "ceiling": bool(truth & set(claimable)), "top1_correct": top1 in truth,
                                "top3_hit": bool(truth & set(top3))}  # fmt: skip
            rows.append(row)
            if i % 20 == 0:
                print(f"  {i}/{linked.height}")
    finally:
        con.close()
    out: dict[str, Any] = {
        "meta": meta(cfg),
        "llm_calls": 0,
        "labels_and_patterns_used_for": "evaluation only",
        "pattern_to_typology": PATTERN_TO_T,
        "retrieval": "hybrid_rerank top 3; system answer = claimable retrieved candidates, top-1 by rank",
        "n_alerts": len(rows),
    }
    for v in VARIANTS:
        per = defaultdict(list)
        for r_ in rows:
            for p in r_["true_patterns"]:
                per[p].append(r_)
        out[v] = {
            "overall": aggregate(rows, v),
            "hub_accounts": aggregate([r_ for r_ in rows if r_["hub_patterns"]], v),
            "per_pattern": {p: aggregate(per[p], v) for p in sorted(per)},
        }
    out["alerts"] = rows
    return out


if __name__ == "__main__":
    res = run()
    write_json("results/typology_claimability_eval.json", res)
    print(f"alerts: {res['n_alerts']} (no narrative LLM calls)")
    hdr = f"{'':<16}{'n':>4} | " + " | ".join(f"{v}: ceil top1 top3 uncl" for v in VARIANTS)
    print(hdr)
    for name in ["overall", "hub_accounts", *res["one_hop"]["per_pattern"]]:
        cells = []
        for v in VARIANTS:
            a = res[v][name] if name in ("overall", "hub_accounts") else res[v]["per_pattern"][name]
            cells.append(" ".join(f"{(a[k] or 0):>4.0%}" for k in ("ceiling", "top1", "top3", "unclear")))
        src = res["one_hop"] if name in ("overall", "hub_accounts") else res["one_hop"]["per_pattern"]
        n = src[name]["n"]
        print(f"{name:<16}{n:>4} | " + " | ".join(f"{c:>26}" for c in cells))
