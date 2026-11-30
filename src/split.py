"""Temporal split: train on earlier days, test on later days. Never random (that leaks future patterns)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import polars as pl

SPLITS = ("train", "val", "test")


def _d(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def split_bounds(cfg: dict[str, Any]) -> dict[str, tuple[dt.date, dt.date]]:
    b = {k: (_d(cfg["split"][k][0]), _d(cfg["split"][k][1])) for k in SPLITS}
    # Splits must be ordered and non-overlapping: train < val < test.
    assert b["train"][1] < b["val"][0] and b["val"][1] < b["test"][0], f"overlapping/misordered split: {b}"
    return b


def split_expr(cfg: dict[str, Any], day_col: str = "day") -> pl.Expr:
    """Polars expression mapping a date column to 'train'/'val'/'test' (null outside all ranges)."""
    b = split_bounds(cfg)
    d = pl.col(day_col)
    expr = pl.when(d.is_between(*b["train"])).then(pl.lit("train"))
    expr = expr.when(d.is_between(*b["val"])).then(pl.lit("val"))
    return expr.when(d.is_between(*b["test"])).then(pl.lit("test")).otherwise(None).alias("split")
