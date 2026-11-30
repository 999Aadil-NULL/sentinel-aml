"""Generate alerts for all days, label them, and write results/alerts_summary.json.

Usage:
  python -m src.alerts --tune   # print alert rate + per-rule firing on TRAIN days only (for tuning)
  python -m src.alerts          # full run -> data/alerts.parquet + results/alerts_summary.json
"""

from __future__ import annotations

import argparse

import polars as pl

from src.common import ROOT, load_config, meta, write_json
from src.label import label_alerts, pattern_coverage, rule_coverage
from src.rules import RULE_IDS, account_day_stats, apply_rules, generate_alerts
from src.split import split_bounds, split_expr


def tune_report(trans: pl.DataFrame, cfg: dict) -> None:
    lo, hi = split_bounds(cfg)["train"]
    tr = trans.filter(pl.col("day").is_between(lo, hi))
    first_day = trans["day"].min()
    s = apply_rules(account_day_stats(tr, cfg["rules"]), cfg["rules"], first_day).collect()
    n = s.height
    print(f"TRAIN active account-days: {n:,}")
    print(f"alert rate (>=1 rule): {(s['n_rules'] > 0).mean():.3%}   target 0.5%-2%")
    for r in RULE_IDS:
        print(f"  {r:<12} fires on {s[r].mean():.3%}")


def summarise(labelled: pl.DataFrame, active: pl.DataFrame, trans: pl.DataFrame, patterns, cfg) -> dict:
    sx = split_expr(cfg)
    act = active.with_columns(sx).group_by("split").agg(pl.len().alias("active"))
    by_split = (
        labelled.group_by("split")
        .agg(
            pl.len().alias("alerts"),
            pl.col("day").n_unique().alias("days"),
            pl.col("label").sum().alias("true_alerts"),
        )
        .join(act, on="split", how="left")
        .with_columns(
            (pl.col("alerts") / pl.col("days")).alias("alerts_per_day"),
            (1 - pl.col("true_alerts") / pl.col("alerts")).alias("false_positive_share"),
            (pl.col("alerts") / pl.col("active")).alias("alert_rate_of_active_account_days"),
        )
        .sort("split")
    )
    per_rule: dict[str, dict] = {}
    for s in ("train", "val", "test"):
        sub = labelled.filter(pl.col("split") == s)
        per_rule[s] = {
            r: {
                "alerts": int(sub[r].sum()),
                "precision": float(sub.filter(pl.col(r))["label"].mean()) if sub[r].sum() else None,
            }
            for r in RULE_IDS
        }
    per_day = labelled.group_by("day").agg(pl.len().alias("alerts"), pl.col("label").sum().alias("true"))
    out = {
        "by_split": {r.pop("split"): r for r in by_split.drop_nulls("split").to_dicts()},
        "alerts_per_day": {str(r["day"]): {"alerts": r["alerts"], "true": r["true"]}
                           for r in per_day.sort("day").to_dicts()},
        "rule_coverage": rule_coverage(labelled, trans, sx),
        "per_rule": per_rule,
    }  # fmt: skip
    if patterns is not None:
        out["pattern_coverage"] = pattern_coverage(labelled, patterns, sx)
    return out


def run(tune: bool = False) -> None:
    cfg = load_config()
    p = {k: ROOT / v for k, v in cfg["paths"].items()}
    trans = pl.read_parquet(p["trans"])
    if tune:
        tune_report(trans, cfg)
        return
    alerts, _ = generate_alerts(trans, cfg["rules"])
    first_day = trans["day"].min()
    active = (
        apply_rules(account_day_stats(trans, cfg["rules"]), cfg["rules"], first_day).select("day").collect()
    )
    labelled = label_alerts(alerts, trans).with_columns(split_expr(cfg))
    labelled.write_parquet(ROOT / "data/alerts.parquet")
    patterns = pl.read_parquet(p["patterns"]) if p["patterns"].exists() else None
    summary = summarise(labelled, active, trans, patterns, cfg)
    write_json("results/alerts_summary.json", {"meta": meta(cfg), **summary})

    print(f"{'split':<6}{'alerts':>9}{'per day':>9}{'FP share':>10}{'rate':>8}{'coverage':>10}")
    for s, v in summary["by_split"].items():
        cov = summary["rule_coverage"].get(s, {}).get("coverage")
        print(f"{s:<6}{v['alerts']:>9,}{v['alerts_per_day']:>9.0f}{v['false_positive_share']:>10.1%}"
              f"{v['alert_rate_of_active_account_days']:>8.2%}{(cov or 0):>10.1%}")  # fmt: skip


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tune", action="store_true")
    run(ap.parse_args().tune)
