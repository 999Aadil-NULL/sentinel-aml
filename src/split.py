"""Calibration days vs report days (by date, never random).

Calibration days: rule thresholds and scorecard weights are set from alert volumes only (no labels).
Report days: every metric is reported here. Labels are used for evaluation only.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import polars as pl

PERIODS = ("calibration", "report")


def period_bounds(cfg: dict[str, Any]) -> dict[str, tuple[dt.date, dt.date]]:
    b = {k: tuple(dt.date.fromisoformat(x) for x in cfg["periods"][k]) for k in PERIODS}
    assert b["calibration"][0] <= b["calibration"][1] < b["report"][0] <= b["report"][1], (
        f"calibration days must all come before report days: {b}"
    )
    return b  # type: ignore[return-value]


def period_expr(cfg: dict[str, Any], day_col: str = "day") -> pl.Expr:
    """Map a date column to 'calibration' / 'report' (null outside both, e.g. dropped sparse days)."""
    b = period_bounds(cfg)
    d = pl.col(day_col)
    return (
        pl.when(d.is_between(*b["calibration"]))
        .then(pl.lit("calibration"))
        .when(d.is_between(*b["report"]))
        .then(pl.lit("report"))
        .otherwise(None)
        .alias("period")
    )
