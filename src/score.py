"""Transparent risk scorecard (ARCHITECTURE §5): points per red flag -> score 0-100 + reason strings.

Weights come from config.yaml (set from domain reasoning, never fitted on labels). No labels are read here.
"""

from __future__ import annotations

from typing import Any

import polars as pl

from src.common import plural


def max_points(sc: dict[str, Any], enabled: list[str]) -> int:
    return (
        sum(v for k, v in sc["rule_points"].items() if k in enabled)
        + sc["multi_rule_points"]
        + max(sc["counterparties_high_points"], sc["counterparties_mid_points"])
        + sc["xccy_or_high_risk_points"]
        + sc["recent_alert_points"]
    )


def add_recent_alert_flag(alerts: pl.DataFrame, days: int) -> pl.DataFrame:
    """recent_alert = same account also alerted on any of the previous `days` days."""
    prior = pl.concat(
        [
            alerts.select("account_id", (pl.col("day") + pl.duration(days=k)).alias("day"))
            for k in range(1, days + 1)
        ]
    ).unique()
    prior = prior.with_columns(pl.lit(True).alias("recent_alert"))
    return alerts.join(prior, on=["account_id", "day"], how="left").with_columns(
        pl.col("recent_alert").fill_null(False)
    )


def _reasons(r: dict[str, Any], sc: dict[str, Any], enabled: list[str]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    rp = sc["rule_points"]
    if r.get("R5_PASSTHRU") and "R5_PASSTHRU" in enabled:
        share = r["out_48h"] / r["in_48h"] if r["in_48h"] else 0.0
        out.append(
            (
                rp["R5_PASSTHRU"],
                f"Pass-through: {share:.0%} of {r['in_48h']:,.0f} USD inflow sent out within 2 days",
            )
        )
    if r.get("R3_FANIN") and "R3_FANIN" in enabled:
        out.append((rp["R3_FANIN"], f"Fan-in: {plural(r['n_senders'], 'distinct sender')} today"))
    if r.get("R4_FANOUT") and "R4_FANOUT" in enabled:
        out.append((rp["R4_FANOUT"], f"Fan-out: {plural(r['n_receivers'], 'distinct receiver')} today"))
    if r.get("R1_LARGE") and "R1_LARGE" in enabled:
        out.append((rp["R1_LARGE"], f"Large value: largest transaction {r['max_usd']:,.0f} USD"))
    if r["n_rules"] >= sc["multi_rule_min"]:
        out.append((sc["multi_rule_points"], f"{plural(r['n_rules'], 'rule')} fired together"))
    ncp = r["n_counterparties"]
    cp_text = f"{plural(ncp, 'distinct counterparty', 'distinct counterparties')} today"
    if ncp >= sc["counterparties_high"]:
        out.append((sc["counterparties_high_points"], cp_text))
    elif ncp >= sc["counterparties_mid"]:
        out.append((sc["counterparties_mid_points"], cp_text))
    if r["n_xccy_or_high_risk"] > 0:
        out.append(
            (
                sc["xccy_or_high_risk_points"],
                plural(r['n_xccy_or_high_risk'], 'cross-currency or high-risk-format transaction'),
            )
        )
    if r["recent_alert"]:
        out.append(
            (sc["recent_alert_points"],
             f"Also alerted in the previous {plural(sc['recent_alert_days'], 'day')}")
        )
    return sorted(out, key=lambda t: -t[0])  # stable: ties keep the order above


def score_alerts(alerts: pl.DataFrame, cfg: dict[str, Any]) -> pl.DataFrame:
    """Add points, score (0-100), reasons (list[str]) and top_reason to each alert."""
    sc, enabled = cfg["scorecard"], cfg["rules"].get("enabled")
    if enabled is None:
        enabled = list(sc["rule_points"])
    mx = max_points(sc, enabled)
    a = add_recent_alert_flag(alerts, sc["recent_alert_days"])
    pts, reasons = [], []
    for r in a.to_dicts():
        rs = _reasons(r, sc, enabled)
        pts.append(sum(p for p, _ in rs))
        reasons.append([t for _, t in rs])
    return a.with_columns(
        pl.Series("points", pts, dtype=pl.Int32),
        pl.Series("reasons", reasons, dtype=pl.List(pl.Utf8)),
        pl.lit(sc["version"]).alias("scorecard_version"),
    ).with_columns(
        (100.0 * pl.col("points") / mx).round(1).alias("score"),
        pl.col("reasons").list.first().alias("top_reason"),
    )
