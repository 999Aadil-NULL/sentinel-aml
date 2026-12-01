"""Simulated bank monitoring rules R1-R7 on (account, day). Thresholds come from config.yaml.

Each transaction yields an outgoing leg for `src` and an incoming leg for `dst`. Self-transfers
(src == dst) are kept for amounts but ignored for counterparty and pass-through logic.
"Within 24 h" is approximated by the calendar day; "within 48 h" by the day and the day before.
"""

from __future__ import annotations

from typing import Any

import polars as pl

RULE_IDS = ["R1_LARGE", "R2_STRUCT", "R3_FANIN", "R4_FANOUT", "R5_PASSTHRU", "R6_XCCY", "R7_NEWCP"]


def legs(trans: pl.DataFrame | pl.LazyFrame) -> pl.LazyFrame:
    t = trans.lazy().with_columns((pl.col("src") == pl.col("dst")).alias("is_self"))
    common = ["txn_id", "ts", "day", "amount_usd", "payment_format", "is_self", "is_laundering"]
    xccy = (pl.col("payment_currency") != pl.col("receiving_currency")).alias("is_xccy")
    out = t.select(
        pl.col("src").alias("account_id"), pl.col("dst").alias("counterparty"), *common, xccy,
        pl.lit("out").alias("direction"),
    )  # fmt: skip
    inn = t.select(
        pl.col("dst").alias("account_id"), pl.col("src").alias("counterparty"), *common, xccy,
        pl.lit("in").alias("direction"),
    )  # fmt: skip
    # a self-transfer would otherwise count twice; keep only its outgoing leg
    return pl.concat([out, inn.filter(~pl.col("is_self"))])


def account_day_stats(trans: pl.DataFrame | pl.LazyFrame, r: dict[str, Any]) -> pl.LazyFrame:
    lg = legs(trans)
    is_out, is_in = pl.col("direction") == "out", pl.col("direction") == "in"
    ext = ~pl.col("is_self")
    ctr = float(r["ctr_usd"])
    risky = pl.col("is_xccy") | pl.col("payment_format").is_in(r["high_risk_formats"])

    daily = lg.group_by(["account_id", "day"]).agg(
        pl.len().alias("n_txn"),
        pl.col("amount_usd").max().alias("max_usd"),
        pl.col("amount_usd").filter(is_in & ext).sum().alias("in_usd"),
        pl.col("amount_usd").filter(is_out & ext).sum().alias("out_usd"),
        (is_out & pl.col("amount_usd").is_between(0.8 * ctr, ctr, closed="left")).sum().alias("n_struct"),
        pl.col("counterparty").filter(is_in & ext).n_unique().alias("n_senders"),
        pl.col("counterparty").filter(is_out & ext).n_unique().alias("n_receivers"),
        pl.col("counterparty").filter(ext).n_unique().alias("n_counterparties"),
        # self-transfers excluded, as in the evidence facts (F4): an own-account currency switch is not
        # a counterparty risk signal, and the score reason must agree with what the investigator sees
        (risky & ext).sum().alias("n_xccy_or_high_risk"),
        (risky & (pl.col("amount_usd") >= r["xccy_min_usd"])).sum().alias("n_xccy_risky"),
    )

    # first-time counterparties: (account, counterparty) pairs whose first contact is this day
    first = (
        lg.filter(ext)
        .group_by(["account_id", "counterparty"])
        .agg(pl.col("day").min().alias("day"))
        .group_by(["account_id", "day"])
        .agg(pl.len().alias("n_new_cp"))
    )
    daily = daily.join(first, on=["account_id", "day"], how="left").with_columns(
        pl.col("n_new_cp").fill_null(0)
    )

    # 48 h window = today + yesterday (join yesterday's in/out onto today)
    prev = daily.select(
        "account_id",
        (pl.col("day") + pl.duration(days=1)).alias("day"),
        pl.col("in_usd").alias("in_prev"),
        pl.col("out_usd").alias("out_prev"),
    )
    return (
        daily.join(prev, on=["account_id", "day"], how="left")
        .with_columns(pl.col("in_prev").fill_null(0.0), pl.col("out_prev").fill_null(0.0))
        .with_columns(
            (pl.col("in_usd") + pl.col("in_prev")).alias("in_48h"),
            (pl.col("out_usd") + pl.col("out_prev")).alias("out_48h"),
        )
    )


def apply_rules(stats: pl.LazyFrame, r: dict[str, Any], first_day=None) -> pl.LazyFrame:
    """Add one boolean column per rule (disabled rules are always False).

    `first_day`: dataset start; R7 is off on it (no counterparty history yet).
    """
    r7 = pl.col("n_new_cp") >= r["newcp_min"]
    if first_day is not None:
        r7 = r7 & (pl.col("day") > first_day)
    exprs = {
        "R1_LARGE": pl.col("max_usd") >= r["large_usd"],
        "R2_STRUCT": pl.col("n_struct") >= r["struct_min_count"],
        "R3_FANIN": pl.col("n_senders") >= r["fanin_min"],
        "R4_FANOUT": pl.col("n_receivers") >= r["fanout_min"],
        "R5_PASSTHRU": (pl.col("in_48h") >= r["passthru_min_in_usd"])
        & (pl.col("out_48h") >= r["passthru_ratio"] * pl.col("in_48h"))
        & (pl.col("out_usd") > 0),
        "R6_XCCY": pl.col("n_xccy_risky") > 0,
        "R7_NEWCP": r7,
    }
    enabled = set(r.get("enabled", RULE_IDS))
    unknown = enabled - set(RULE_IDS)
    assert not unknown, f"unknown rules in config: {unknown}"
    return stats.with_columns(
        [(e if k in enabled else pl.lit(False)).fill_null(False).alias(k) for k, e in exprs.items()]
    ).with_columns(pl.sum_horizontal([pl.col(c).cast(pl.Int8) for c in RULE_IDS]).alias("n_rules"))


def generate_alerts(trans: pl.DataFrame | pl.LazyFrame, r: dict[str, Any]) -> tuple[pl.DataFrame, int]:
    """Return (alerts, number of active account-days). One alert per account-day with >=1 rule fired."""
    first_day = trans.lazy().select(pl.col("day").min()).collect().item()
    scored = apply_rules(account_day_stats(trans, r), r, first_day).collect()
    alerts = (
        scored.filter(pl.col("n_rules") > 0)
        .with_columns(
            (pl.col("day").cast(pl.Utf8) + "|" + pl.col("account_id")).alias("alert_id"),
            pl.concat_list([pl.when(pl.col(c)).then(pl.lit(c)) for c in RULE_IDS])
            .list.drop_nulls()
            .alias("rules_fired"),
        )
        .sort(["day", "account_id"])
    )
    return alerts, scored.height
