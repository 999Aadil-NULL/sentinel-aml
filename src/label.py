"""Alert labels and rule coverage.

label = 1 if the alerted account sent or received any Is Laundering = 1 txn within day +/- 1.
Rule coverage = share of laundering accounts (per period) with >= 1 positive alert in that period.
Per-pattern coverage = share of laundering attempts where >= 1 involved account has an alert
within +/- 1 day of one of the attempt's transactions.
"""

from __future__ import annotations

import polars as pl


def laundering_account_days(trans: pl.DataFrame | pl.LazyFrame) -> pl.DataFrame:
    t = trans.lazy().filter(pl.col("is_laundering") == 1)
    return (
        pl.concat(
            [
                t.select(pl.col("src").alias("account_id"), "day"),
                t.select(pl.col("dst").alias("account_id"), "day"),
            ]
        )
        .unique()
        .collect()
    )


def _within_one_day(acct_days: pl.DataFrame) -> pl.DataFrame:
    """Expand (account_id, day) to the days d-1, d, d+1 (unique)."""
    return pl.concat(
        [acct_days.with_columns(pl.col("day") + pl.duration(days=k)) for k in (-1, 0, 1)]
    ).unique()


def label_alerts(alerts: pl.DataFrame, trans: pl.DataFrame | pl.LazyFrame) -> pl.DataFrame:
    near = _within_one_day(laundering_account_days(trans).select("account_id", "day")).with_columns(
        pl.lit(1, dtype=pl.Int8).alias("label")
    )
    return alerts.join(near, on=["account_id", "day"], how="left").with_columns(pl.col("label").fill_null(0))


def rule_coverage(labelled: pl.DataFrame, trans: pl.DataFrame | pl.LazyFrame, period_col: pl.Expr) -> dict:
    """Coverage of laundering accounts per period. `labelled` must carry a 'period' column."""
    lad = laundering_account_days(trans).with_columns(period_col)
    out: dict[str, dict] = {}
    for s in lad["period"].drop_nulls().unique().sort().to_list():
        accts = set(lad.filter(pl.col("period") == s)["account_id"])
        hit = set(labelled.filter((pl.col("period") == s) & (pl.col("label") == 1))["account_id"])
        out[s] = {
            "laundering_accounts": len(accts),
            "covered": len(accts & hit),
            "coverage": len(accts & hit) / len(accts) if accts else None,
        }
    return out


def pattern_coverage(alerts: pl.DataFrame, patterns: pl.DataFrame, period_col: pl.Expr) -> dict:
    """Per pattern type and period: attempts, and those with an involved account alerted within +/- 1 day."""
    involved = pl.concat(
        [
            patterns.select("pattern_id", "pattern_type", pl.col("src").alias("account_id"), "day"),
            patterns.select("pattern_id", "pattern_type", pl.col("dst").alias("account_id"), "day"),
        ]
    ).unique()
    first_day = patterns.group_by("pattern_id").agg(pl.col("day").min()).with_columns(period_col)
    near = pl.concat(
        [involved.with_columns(pl.col("day") + pl.duration(days=k)) for k in (-1, 0, 1)]
    ).unique()
    hit_ids = near.join(alerts.select("account_id", "day").unique(), on=["account_id", "day"], how="inner")[
        "pattern_id"
    ].unique()
    per = (
        patterns.select("pattern_id", "pattern_type")
        .unique()
        .join(first_day.select("pattern_id", "period"), on="pattern_id")
        .with_columns(pl.col("pattern_id").is_in(hit_ids.implode()).alias("detected"))
    )
    agg = (
        per.group_by(["period", "pattern_type"])
        .agg(pl.len().alias("attempts"), pl.col("detected").sum().alias("detected"))
        .with_columns((pl.col("detected") / pl.col("attempts")).alias("coverage"))
        .sort(["period", "pattern_type"])
    )
    out: dict[str, dict] = {}
    for r in agg.to_dicts():
        out.setdefault(str(r["period"]), {})[r["pattern_type"]] = {
            k: r[k] for k in ("attempts", "detected", "coverage")
        }
    return out
