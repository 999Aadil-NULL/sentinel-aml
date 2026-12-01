"""v2 step 2 evaluations (V2_PLAN §3).

python -m eval.typology_eval --retrieval        # 30 hand-written queries: hit@1/hit@3 per method (no LLM)
python -m eval.typology_eval --accuracy [--n 40] [--fake]
    narrative typology vs the TRUE pattern (HI-Small_Patterns) for report-day true alerts linked to a
    pattern. Labels and patterns are read here ONLY for evaluation; they never reach retrieval or the LLM.
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from typing import Any

import polars as pl
import yaml

from src.common import ROOT, load_config, meta, write_json
from src.typology.index import METHODS, TypologyIndex, default_models
from src.typology.kb import load_kb

PATTERN_TO_T = {
    "FAN-IN": "T01",
    "FAN-OUT": "T02",
    "GATHER-SCATTER": "T03",
    "SCATTER-GATHER": "T04",
    "CYCLE": "T05",
    "BIPARTITE": "T06",
    "STACK": "T07",
    "RANDOM": "T08",
}
HUB_MIN_TXNS = 3  # account is a "hub" of a pattern if it is in >= 3 of the pattern's transactions


def retrieval_eval(index: TypologyIndex, queries: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {"n_queries": len(queries), "methods": {}, "queries": []}
    per_q = [{"q": q["q"], "expected": q["expected"]} for q in queries]
    for m in METHODS:
        h1 = h3 = 0
        for q, rec in zip(queries, per_q, strict=True):
            top = [h["id"] for h in index.search(q["q"], m, 3)]
            rec[m] = top
            h1 += top[0] in q["expected"]
            h3 += bool(set(top) & set(q["expected"]))
        out["methods"][m] = {
            "hit@1": round(h1 / len(queries), 4),
            "hit@3": round(h3 / len(queries), 4),
            "hits@1": h1,
            "hits@3": h3,
        }
    out["queries"] = per_q
    return out


def linked_true_alerts(cfg: dict[str, Any]) -> pl.DataFrame:
    """Report-day true alerts whose account is in a pattern txn on day-1..day+1 (same as the label rule)."""
    a = pl.read_parquet(ROOT / cfg["paths"]["alerts"]).filter(
        (pl.col("period") == "report") & (pl.col("label") == 1)
    )
    p = pl.read_parquet(ROOT / cfg["paths"]["patterns"])
    inv = pl.concat(
        [
            p.select("pattern_id", "pattern_type", pl.col("src").alias("account_id"), "day"),
            p.select("pattern_id", "pattern_type", pl.col("dst").alias("account_id"), "day"),
        ]
    )
    role = inv.group_by("pattern_id", "account_id").agg(pl.len().alias("n_txn_in_pattern"))
    near = pl.concat([inv.with_columns(pl.col("day") + pl.duration(days=k)) for k in (-1, 0, 1)]).unique()
    link = near.join(a.select("alert_id", "account_id", "day"), on=["account_id", "day"]).join(
        role, on=["pattern_id", "account_id"]
    )
    return (
        link.group_by("alert_id")
        .agg(
            pl.col("pattern_type").unique().sort().alias("patterns"),
            pl.col("pattern_type")
            .filter(pl.col("n_txn_in_pattern") >= HUB_MIN_TXNS)
            .unique()
            .sort()
            .alias("hub_patterns"),
        )
        .join(a.select("alert_id", "score"), on="alert_id")
        .sort("alert_id")
    )


def accuracy_eval(n: int, fake: bool, pause_s: float) -> dict[str, Any]:
    from src.db import connect_ro, default_db_path
    from src.evidence import build_evidence
    from src.typology.check import supported
    from src.typology.narrative import draft_narrative_v3

    cfg = load_config()
    kb = load_kb()
    e, r = default_models()
    index = TypologyIndex(kb, e, r)
    linked = linked_true_alerts(cfg)
    sample = linked.head(n)  # deterministic: sorted by alert_id
    if fake:
        from src.llm import FakeLLM

        llm = FakeLLM(
            [
                '{"summary": "insufficient evidence", "typology_id": "unclear", "red_flags": [], '
                '"missing_information": [], "next_steps": []}'
            ]
        )
    else:
        from src.llm import GeminiLLM

        llm = GeminiLLM()
    rows = []
    con = connect_ro(default_db_path())
    try:
        for i, s in enumerate(sample.iter_rows(named=True), 1):
            ev = build_evidence(con, s["alert_id"], include_peer=True)
            res = draft_narrative_v3(ev, llm, index)
            truth = {PATTERN_TO_T[p] for p in s["patterns"]}
            hub_truth = {PATTERN_TO_T[p] for p in s["hub_patterns"]}
            tid = (res["narrative"] or {}).get("typology_id") if res["narrative"] else None
            rows.append(
                {
                    "alert_id": s["alert_id"],
                    "score": s["score"],
                    "true_patterns": s["patterns"],
                    "hub_patterns": s["hub_patterns"],
                    "status": res["status"],
                    "typology_id": tid,
                    "downgraded": res["typology_downgraded"],
                    "candidates": [c["id"] for c in res["candidates"]],
                    "claimable_candidates": [c["id"] for c in res["candidates"] if c["may_claim"]],
                    "supported_by_requirements": supported(kb, ev.facts),
                    "correct": tid in truth,
                    "hub_correct": (tid in hub_truth) if hub_truth else None,
                    "first_try_errors": res["first_try_errors"],
                    "latency_s": round(res["latency_s"], 2),
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "raw_attempts": [a["raw"] for a in res["attempt_log"]],
                }
            )
            print(
                f"[{i:2}/{sample.height}] {s['alert_id']:<28} true={','.join(s['patterns']):<28} "
                f"-> {res['status']:<9} {tid}  cands={[c['id'] for c in res['candidates']]}"
            )
            if not fake and i < sample.height:
                time.sleep(pause_s)
    finally:
        con.close()
    done = [x for x in rows if x["status"] in ("passed", "repaired", "blocked")]
    shown = [x for x in done if x["typology_id"] is not None]
    hub = [x for x in shown if x["hub_patterns"]]
    def claimable_truth(x: dict[str, Any]) -> bool:
        return bool(set(x["supported_by_requirements"]) & {PATTERN_TO_T[p] for p in x["true_patterns"]})

    rate = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    return {
        "meta": meta(cfg),
        "model": llm.name,
        "labels_and_patterns_used_for": "evaluation only",
        "pattern_to_typology": PATTERN_TO_T,
        "hub_min_txns": HUB_MIN_TXNS,
        "linked_true_alerts_report_days": linked.height,
        "sampled": sample.height,
        "true_pattern_counts": dict(Counter(p for x in rows for p in x["true_patterns"])),
        "status_counts": dict(Counter(x["status"] for x in rows)),
        "accuracy": rate(sum(x["correct"] for x in shown), len(shown)),
        "unclear_rate": rate(sum(x["typology_id"] == "unclear" for x in shown), len(shown)),
        "wrong_typology_rate": rate(
            sum((not x["correct"]) and x["typology_id"] != "unclear" for x in shown), len(shown)
        ),
        "hub_accuracy": rate(sum(bool(x["hub_correct"]) for x in hub), len(hub)),
        "hub_n": len(hub),
        "downgraded_to_unclear": sum(x["downgraded"] for x in rows),
        "true_typology_claimable_by_requirements": rate(sum(claimable_truth(x) for x in rows), len(rows)),
        "true_typology_in_candidates": rate(
            sum(bool(set(x["candidates"]) & {PATTERN_TO_T[p] for p in x["true_patterns"]}) for x in rows),
            len(rows),
        ),
        "typology_counts": dict(Counter(x["typology_id"] for x in shown)),
        "alerts": rows,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--retrieval", action="store_true")
    ap.add_argument("--accuracy", action="store_true")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--pause", type=float, default=3.0)
    a = ap.parse_args()
    if a.retrieval:
        kb = load_kb()
        e, r = default_models()
        res = retrieval_eval(
            TypologyIndex(kb, e, r),
            yaml.safe_load((ROOT / "eval/typology_queries.yaml").read_text(encoding="utf-8")),
        )
        write_json("results/typology_retrieval_eval.json", {"meta": meta(load_config()), **res})
        for m, v in res["methods"].items():
            print(
                f"{m:<14} hit@1 {v['hit@1']:.3f} ({v['hits@1']}/{res['n_queries']})  "
                f"hit@3 {v['hit@3']:.3f} ({v['hits@3']}/{res['n_queries']})"
            )
    if a.accuracy:
        res = accuracy_eval(a.n, a.fake, a.pause)
        if not a.fake:
            write_json("results/typology_accuracy_eval.json", res)
        for k in (
            "linked_true_alerts_report_days",
            "sampled",
            "true_pattern_counts",
            "status_counts",
            "accuracy",
            "unclear_rate",
            "wrong_typology_rate",
            "hub_accuracy",
            "hub_n",
            "downgraded_to_unclear",
            "true_typology_claimable_by_requirements",
            "true_typology_in_candidates",
            "typology_counts",
        ):
            print(f"{k}: {res[k]}")
