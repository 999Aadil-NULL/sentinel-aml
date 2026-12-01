"""Narrative eval: draft + validate narratives for a fixed sample of report-day alerts.

  python -m eval.narrative_eval            # Gemini (model from .env)
  python -m eval.narrative_eval --fake     # FakeLLM, no network (pipeline check only)
  python -m eval.narrative_eval --revalidate  # re-score the saved raw outputs with the current validator

Sample: N report-day alerts, half labelled true and half false, spread evenly over the score range
within each group (deterministic). Labels are used ONLY to pick the sample and to break results down;
they never reach the evidence, the prompt or the validator.

Writes results/narrative_eval.json: first-try pass rate, pass rate after the repair, numeric-error rate,
missing/unknown-citation rate, banned-phrase rate, blocked rate, latency and tokens.
"""

from __future__ import annotations

import argparse
import statistics
import time
from typing import Any

import polars as pl

from src.common import ROOT, load_config, meta, write_json
from src.db import connect_ro, default_db_path
from src.evidence import build_evidence
from src.narrative import draft_narrative

DONE = ("passed", "repaired", "blocked")


def pick_sample(alerts: pl.DataFrame, n: int) -> pl.DataFrame:
    """n/2 true + n/2 false report-day alerts, evenly spaced over each group's score order."""
    rep = alerts.filter(pl.col("period") == "report").sort(["score", "max_usd", "alert_id"])
    parts = []
    for lab, k in ((1, n // 2), (0, n - n // 2)):
        g = rep.filter(pl.col("label") == lab)
        idx = sorted({round(i * (g.height - 1) / max(k - 1, 1)) for i in range(k)})
        parts.append(g[idx])
    return pl.concat(parts).select("alert_id", "label", "score")


def classify(errors: list[str]) -> dict[str, bool]:
    return {
        "numeric": any("does not match" in e for e in errors),
        "citation": any("no fact cited" in e or "unknown fact" in e for e in errors),
        "banned": any("banned phrase" in e for e in errors),
        "format": any("not valid narrative JSON" in e or "words (max" in e for e in errors),
        "key_figures": any("missing key figure" in e for e in errors),  # prompt v2: vague summary
        "typology": any("contradicts F3" in e for e in errors),  # prompt v2: typology vs facts
    }


def _rate(num: int, den: int) -> float | None:
    return round(num / den, 4) if den else None


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Rates are over narratives the LLM actually answered (status passed/repaired/blocked)."""
    done = [r for r in rows if r["status"] in DONE]
    n = len(done)
    first = [classify(r["first_try_errors"]) for r in done]
    st = {s: sum(r["status"] == s for r in done) for s in DONE}
    shown = [r for r in done if r["status"] != "blocked"]
    lat = [r["latency_s"] for r in done]
    out = {
        "n_sampled": len(rows),
        "n_answered": n,
        "n_unavailable": len(rows) - n,
        "status_counts": st,
        "first_try_pass_rate": _rate(st["passed"], n),
        "pass_rate_after_repair": _rate(st["passed"] + st["repaired"], n),
        "blocked_rate": _rate(st["blocked"], n),
        "first_try_numeric_error_rate": _rate(sum(f["numeric"] for f in first), n),
        "first_try_citation_error_rate": _rate(sum(f["citation"] for f in first), n),
        "first_try_banned_phrase_rate": _rate(sum(f["banned"] for f in first), n),
        "first_try_format_error_rate": _rate(sum(f["format"] for f in first), n),
        "first_try_key_figure_error_rate": _rate(sum(f["key_figures"] for f in first), n),
        "first_try_typology_error_rate": _rate(sum(f["typology"] for f in first), n),
        # by construction a shown narrative has passed the validator, so this should be 0
        "shown_numeric_error_rate": _rate(sum(classify(r["errors"])["numeric"] for r in shown), len(shown)),
        "shown_citation_error_rate": _rate(sum(classify(r["errors"])["citation"] for r in shown), len(shown)),
        "latency_s": {"mean": round(statistics.mean(lat), 2), "median": round(statistics.median(lat), 2),
                      "max": round(max(lat), 2)} if lat else None,
        "tokens_mean": {
            "input": round(statistics.mean(r["input_tokens"] for r in done)) if done else None,
            "output": round(statistics.mean(r["output_tokens"] for r in done)) if done else None,
        },
        "attempts_mean": round(statistics.mean(r["attempts"] for r in done), 2) if done else None,
    }
    out["by_label"] = {
        name: {
            "n": len(g),
            "first_try_pass_rate": _rate(sum(r["status"] == "passed" for r in g), len(g)),
            "blocked_rate": _rate(sum(r["status"] == "blocked" for r in g), len(g)),
            "typology": {t: sum((r.get("typology") == t) for r in g) for t in {r.get("typology") for r in g}},
        }
        for name, g in (("true", [r for r in done if r["label"] == 1]),
                        ("false", [r for r in done if r["label"] == 0]))  # fmt: skip
    }
    return out


def run(n: int, fake: bool, pause_s: float) -> dict[str, Any]:
    cfg = load_config()
    alerts = pl.read_parquet(ROOT / cfg["paths"]["alerts"])
    sample = pick_sample(alerts, n)
    if fake:
        from src.llm import FakeLLM

        llm = FakeLLM(['{"summary": "insufficient evidence", "possible_typology": "unclear", '
                       '"red_flags": [], "missing_information": [], "next_steps": []}'])  # fmt: skip
    else:
        from src.llm import GeminiLLM

        llm = GeminiLLM()
    rows = []
    con = connect_ro(default_db_path())
    try:
        for i, s in enumerate(sample.iter_rows(named=True), 1):
            ev = build_evidence(con, s["alert_id"])  # label-free evidence
            res = draft_narrative(ev, llm)
            rows.append({
                "alert_id": s["alert_id"], "label": s["label"], "score": s["score"],
                "status": res["status"], "attempts": res["attempts"],
                "typology": (res["narrative"] or {}).get("possible_typology"),
                "first_try_errors": res["first_try_errors"], "errors": res["errors"],
                "latency_s": round(res["latency_s"], 2),
                "input_tokens": res["input_tokens"], "output_tokens": res["output_tokens"],
                "raw_attempts": [a["raw"] for a in res["attempt_log"]],  # auditable failures
            })  # fmt: skip
            print(f"[{i:2}/{len(sample)}] {s['alert_id']:<28} score={s['score']:5.1f} -> {res['status']:<11}"
                  f" {res['latency_s']:.1f}s  first-try errors={len(res['first_try_errors'])}")  # fmt: skip
            if not fake and i < len(sample):
                time.sleep(pause_s)  # stay under free-tier requests/minute
    finally:
        con.close()
    out = {"meta": meta(cfg), "model": llm.name, "prompt_hash": res["prompt_hash"],
           "sample_rule": f"{n // 2} true + {n - n // 2} false report-day alerts, evenly spaced by score",
           **summarise(rows), "alerts": rows}  # fmt: skip
    if not fake:
        write_json("results/narrative_eval.json", out)
    return out


def revalidate(path: str = "results/narrative_eval.json") -> dict[str, Any]:
    """Re-run the (code) validator on the saved raw LLM outputs. No LLM calls; statuses are re-derived."""
    import json

    from src.narrative import _parse
    from src.validator import validate

    p = ROOT / path
    d = json.loads(p.read_text(encoding="utf-8"))
    con = connect_ro(default_db_path())
    try:
        for r in d["alerts"]:
            if r["status"] not in DONE:
                continue
            facts = build_evidence(con, r["alert_id"]).facts
            errs = []
            for raw in r["raw_attempts"]:
                n, e = _parse(raw)
                errs.append(e or validate(n, facts))
            r["first_try_errors"], r["errors"] = errs[0], errs[-1]
            ok = [i for i, e in enumerate(errs) if not e]
            r["status"] = "blocked" if not ok else ("passed" if ok[0] == 0 else "repaired")
    finally:
        con.close()
    rows = d.pop("alerts")
    for k in list(summarise(rows)):
        d.pop(k, None)
    d |= {"revalidated_with_current_validator": True, **summarise(rows), "alerts": rows}
    write_json(path, d)
    return d


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--pause", type=float, default=4.0)
    ap.add_argument("--revalidate", action="store_true")
    a = ap.parse_args()
    o = revalidate() if a.revalidate else run(a.n, a.fake, a.pause)
    keys = ["n_answered", "n_unavailable", "status_counts", "first_try_pass_rate", "pass_rate_after_repair",
            "blocked_rate", "first_try_numeric_error_rate", "first_try_citation_error_rate",
            "first_try_key_figure_error_rate", "first_try_typology_error_rate",
            "shown_numeric_error_rate", "latency_s", "tokens_mean"]  # fmt: skip
    for k in keys:
        print(f"{k}: {o[k]}")
