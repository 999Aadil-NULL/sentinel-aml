"""Generate + score + label alerts; write data/alerts.parquet and results/alerts_summary.json.

Usage:
  python -m src.alerts --calibrate   # alert VOLUMES on calibration days only (labels never read)
  python -m src.alerts               # full run
"""

from __future__ import annotations

import argparse

import polars as pl

from src.common import ROOT, load_config, meta, write_json
from src.label import label_alerts, pattern_coverage, rule_coverage
from src.rules import RULE_IDS, account_day_stats, apply_rules
from src.score import score_alerts
from src.split import period_bounds, period_expr


def _scored_account_days(trans: pl.DataFrame, cfg: dict) -> pl.DataFrame:
    first_day = trans["day"].min()
    return apply_rules(account_day_stats(trans, cfg["rules"]), cfg["rules"], first_day).collect()


def calibrate(trans: pl.DataFrame, cfg: dict) -> None:
    """Label-free: shows how many account-days alert under the current thresholds."""
    lo, hi = period_bounds(cfg)["calibration"]
    # labels are blanked so nothing downstream can read them; the 48 h window uses the prior day
    blind = trans.with_columns(pl.lit(0, pl.Int8).alias("is_laundering"))
    s = _scored_account_days(blind, cfg).filter(pl.col("day").is_between(lo, hi))
    per_day = (
        s.group_by("day")
        .agg(pl.len().alias("active"), (pl.col("n_rules") > 0).sum().alias("alerts"))
        .with_columns((pl.col("alerts") / pl.col("active")).alias("rate"))
        .sort("day")
    )
    print("CALIBRATION days (alert volumes only, no labels)")
    print(f"{'day':<12}{'active':>10}{'alerts':>9}{'rate':>8}")
    for r in per_day.to_dicts():
        print(f"{r['day']!s:<12}{r['active']:>10,}{r['alerts']:>9,}{r['rate']:>8.2%}")
    print(f"overall alert rate: {(s['n_rules'] > 0).mean():.3%}   target 0.5%-2%")
    for r in cfg["rules"]["enabled"]:
        print(f"  {r:<12} fires on {s[r].mean():.3%} of active account-days ({int(s[r].sum()):,})")
    # label-free signal quantiles to guide threshold choice
    qs = [0.9, 0.99, 0.995, 0.999]
    pass_share = (pl.col("out_48h") / pl.col("in_48h")).alias("pass_share")
    sig = s.with_columns(pass_share)
    print("signal quantiles over active account-days: " + " ".join(f"q{q}" for q in qs))
    for c in ["max_usd", "n_senders", "n_receivers", "in_48h"]:
        vals = [sig[c].quantile(q) for q in qs]
        print(f"  {c:<12} " + "  ".join(f"{v:,.0f}" for v in vals))


def summarise(alerts: pl.DataFrame, active: pl.DataFrame, trans: pl.DataFrame, patterns, cfg) -> dict:
    act = active.with_columns(period_expr(cfg)).group_by("period").agg(pl.len().alias("active_account_days"))
    by_period = (
        alerts.group_by("period")
        .agg(
            pl.len().alias("alerts"),
            pl.col("day").n_unique().alias("days"),
            pl.col("label").cast(pl.Int64).sum().alias("true_alerts"),
        )
        .join(act, on="period", how="left")
        .with_columns(
            (pl.col("alerts") / pl.col("days")).alias("alerts_per_day"),
            (1 - pl.col("true_alerts") / pl.col("alerts")).alias("false_positive_share"),
            (pl.col("alerts") / pl.col("active_account_days")).alias("alert_rate"),
        )
        .drop_nulls("period")
    )
    rep = alerts.filter(pl.col("period") == "report")
    per_rule = {
        r: {
            "alerts": int(rep[r].sum()),
            "precision": float(rep.filter(pl.col(r))["label"].mean()) if rep[r].sum() else None,
        }
        for r in cfg["rules"]["enabled"]
    }
    per_day = alerts.group_by("day").agg(
        pl.len().alias("alerts"), pl.col("label").cast(pl.Int64).sum().alias("true")
    )
    cov = rule_coverage(alerts, trans, period_expr(cfg))
    out = {
        "by_period": {r.pop("period"): r for r in by_period.to_dicts()},
        "alerts_per_day": {
            str(r["day"]): {"alerts": r["alerts"], "true": r["true"]} for r in per_day.sort("day").to_dicts()
        },
        "rule_coverage_report": cov.get("report"),
        "per_rule_report": per_rule,
    }
    if patterns is not None:
        pc = pattern_coverage(alerts, patterns, period_expr(cfg))
        out["pattern_coverage_report"] = pc.get("report")
    return out


def build_alerts(trans: pl.DataFrame, cfg: dict) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Return (alerts scored + labelled + period, all active account-days)."""
    s = _scored_account_days(trans, cfg)
    alerts = (
        s.filter(pl.col("n_rules") > 0)
        .with_columns(
            (pl.col("day").cast(pl.Utf8) + "|" + pl.col("account_id")).alias("alert_id"),
            pl.concat_list([pl.when(pl.col(c)).then(pl.lit(c)) for c in RULE_IDS])
            .list.drop_nulls()
            .alias("rules_fired"),
        )
        .sort(["day", "account_id"])
    )
    alerts = score_alerts(alerts, cfg)  # label-free
    alerts = label_alerts(alerts, trans).with_columns(period_expr(cfg))  # labels for evaluation only
    return alerts, s


def run(calibrate_only: bool = False) -> None:
    cfg = load_config()
    p = {k: ROOT / v for k, v in cfg["paths"].items()}
    trans = pl.read_parquet(p["trans"])
    if calibrate_only:
        calibrate(trans, cfg)
        return
    alerts, s = build_alerts(trans, cfg)
    alerts.write_parquet(p["alerts"])
    patterns = pl.read_parquet(p["patterns"]) if p["patterns"].exists() else None
    summary = summarise(alerts, s.select("day"), trans, patterns, cfg)
    write_json("results/alerts_summary.json", {"meta": meta(cfg), **summary})

    print(f"{'period':<12}{'alerts':>9}{'per day':>9}{'FP share':>10}{'rate':>8}")
    for k, v in summary["by_period"].items():
        print(
            f"{k:<12}{v['alerts']:>9,}{v['alerts_per_day']:>9.0f}{v['false_positive_share']:>10.1%}{v['alert_rate']:>8.2%}"
        )
    print("rule coverage (report):", summary["rule_coverage_report"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    run(ap.parse_args().calibrate)
