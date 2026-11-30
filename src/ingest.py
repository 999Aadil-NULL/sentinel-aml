"""Ingest IBM AMLworld HI-Small: CSV -> parquet (transactions, accounts, patterns) + stats.

Choices (recorded in results/ingest_stats.json and results/fx_rates.json):
- Account id = "<bank>_<account>", bank ids stripped of leading zeros (consistent across files).
- amount_usd = Amount Paid / rate(Payment Currency), rate = units of currency per 1 USD, derived from
  the data: median(amount_X / amount_USD) over cross-currency txns with USD on one side; currencies
  never paired with USD are resolved transitively via already-known currencies. No hard-coded table.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import polars as pl

from src.common import ROOT, load_config, meta, write_json

TRANS_COLS = [
    "ts", "from_bank", "from_acct", "to_bank", "to_acct", "amount_received",
    "receiving_currency", "amount_paid", "payment_currency", "payment_format", "is_laundering",
]  # fmt: skip
TS_FMT = "%Y/%m/%d %H:%M"
PATTERN_BEGIN = re.compile(r"BEGIN LAUNDERING ATTEMPT\s*-\s*([A-Z\-]+?)\s*(?::\s*(.*))?$")


def _norm_bank(col: str) -> pl.Expr:
    s = pl.col(col).str.strip_chars().str.strip_chars_start("0")
    return pl.when(s == "").then(pl.lit("0")).otherwise(s)


def _parse_trans_frame(df: pl.DataFrame) -> pl.DataFrame:
    """Normalise a raw 11-column frame (all strings) into the canonical transaction schema."""
    return df.with_columns(
        pl.col("ts").str.strip_chars().str.strptime(pl.Datetime("us"), TS_FMT),
        _norm_bank("from_bank").alias("from_bank"),
        _norm_bank("to_bank").alias("to_bank"),
        pl.col("from_acct").str.strip_chars(),
        pl.col("to_acct").str.strip_chars(),
        pl.col("amount_received").str.strip_chars().cast(pl.Float64),
        pl.col("amount_paid").str.strip_chars().cast(pl.Float64),
        pl.col("receiving_currency").str.strip_chars(),
        pl.col("payment_currency").str.strip_chars(),
        pl.col("payment_format").str.strip_chars(),
        pl.col("is_laundering").str.strip_chars().cast(pl.Int8),
    ).with_columns(
        (pl.col("from_bank") + "_" + pl.col("from_acct")).alias("src"),
        (pl.col("to_bank") + "_" + pl.col("to_acct")).alias("dst"),
        pl.col("ts").dt.date().alias("day"),
    )


def read_trans_csv(path: str | Path) -> pl.DataFrame:
    with open(path, encoding="utf-8") as f:
        header = f.readline().strip().split(",")
    if len(header) != len(TRANS_COLS):
        raise ValueError(f"Expected {len(TRANS_COLS)} columns, got {len(header)}: {header}")
    # infer_schema=False keeps bank ids / account ids as strings (leading zeros preserved)
    df = pl.read_csv(path, has_header=True, new_columns=TRANS_COLS, infer_schema=False)
    return _parse_trans_frame(df).with_row_index("txn_id")


def derive_fx(df: pl.DataFrame, min_pairs: int = 5) -> dict[str, Any]:
    """Units-per-USD rate for each currency, from cross-currency transactions in the data."""
    cross = df.filter(
        (pl.col("payment_currency") != pl.col("receiving_currency"))
        & (pl.col("amount_paid") > 0)
        & (pl.col("amount_received") > 0)
    )
    # ratio = units of receiving currency per unit of payment currency
    pairs = cross.group_by(["payment_currency", "receiving_currency"]).agg(
        (pl.col("amount_received") / pl.col("amount_paid")).median().alias("ratio"),
        pl.len().alias("n"),
    )
    rows = sorted(pairs.filter(pl.col("n") >= min_pairs).to_dicts(), key=lambda r: -r["n"])
    rates: dict[str, float] = {"US Dollar": 1.0}
    source: dict[str, str] = {"US Dollar": "base"}
    changed = True
    while changed:  # direct USD pairs are found first; others propagate from known currencies
        changed = False
        for r in rows:
            px, rx, ratio, n = r["payment_currency"], r["receiving_currency"], r["ratio"], r["n"]
            if px in rates and rx not in rates:
                rates[rx], source[rx] = rates[px] * ratio, f"{px}->{rx} median, n={n}"
                changed = True
            elif rx in rates and px not in rates:
                rates[px], source[px] = rates[rx] / ratio, f"{px}->{rx} median, n={n}"
                changed = True
    all_ccy = set(df["payment_currency"].unique()) | set(df["receiving_currency"].unique())
    return {"units_per_usd": rates, "source": source, "missing": sorted(all_ccy - set(rates))}


def add_usd(df: pl.DataFrame, units_per_usd: dict[str, float]) -> pl.DataFrame:
    rate = pl.col("payment_currency").replace_strict(units_per_usd, default=None, return_dtype=pl.Float64)
    return df.with_columns((pl.col("amount_paid") / rate).alias("amount_usd"))


def build_accounts(df: pl.DataFrame, accounts_csv: Path | None = None) -> pl.DataFrame:
    out = df.select(
        pl.col("src").alias("account_id"), pl.col("from_bank").alias("bank"),
        pl.col("from_acct").alias("account"), "ts", pl.lit(1).alias("is_out"),
    )  # fmt: skip
    inn = df.select(
        pl.col("dst").alias("account_id"), pl.col("to_bank").alias("bank"),
        pl.col("to_acct").alias("account"), "ts", pl.lit(0).alias("is_out"),
    )  # fmt: skip
    acc = (
        pl.concat([out, inn])
        .group_by(["account_id", "bank", "account"])
        .agg(
            pl.col("ts").min().alias("first_seen"),
            pl.col("ts").max().alias("last_seen"),
            pl.col("is_out").sum().alias("n_out"),
            (1 - pl.col("is_out")).sum().alias("n_in"),
        )
    )
    if accounts_csv is not None and Path(accounts_csv).exists():
        m = pl.read_csv(accounts_csv, infer_schema=False)
        m.columns = [c.strip().lower().replace(" ", "_") for c in m.columns]
        if {"bank_id", "account_number"} <= set(m.columns):
            m = m.with_columns(_norm_bank("bank_id").alias("bank_id")).with_columns(
                (pl.col("bank_id") + "_" + pl.col("account_number").str.strip_chars()).alias("account_id")
            )
            keep = [c for c in ("account_id", "bank_name", "entity_id", "entity_name") if c in m.columns]
            acc = acc.join(m.select(keep).unique("account_id"), on="account_id", how="left")
    return acc.sort("account_id")


def parse_patterns(path: str | Path) -> pl.DataFrame:
    """Parse Patterns.txt into one row per (laundering attempt, transaction)."""
    recs: list[list[str]] = []
    pid, ptype, pdetail = -1, None, ""
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line:
                continue
            m = PATTERN_BEGIN.match(line)
            if m:
                pid += 1
                ptype, pdetail = m.group(1).strip("-"), (m.group(2) or "").strip()
                continue
            if line.startswith("END LAUNDERING ATTEMPT"):
                ptype = None
                continue
            if ptype is not None:
                parts = line.split(",")
                if len(parts) == len(TRANS_COLS):
                    recs.append([str(pid), ptype, pdetail, *parts])
    cols = ["pattern_id", "pattern_type", "pattern_detail", *TRANS_COLS]
    raw_df = pl.DataFrame(recs, schema=cols, orient="row")
    return _parse_trans_frame(raw_df).with_columns(pl.col("pattern_id").cast(pl.Int32))


def link_patterns(patterns: pl.DataFrame, trans: pl.DataFrame) -> pl.DataFrame:
    keys = ["ts", "src", "dst", "amount_paid", "payment_currency", "amount_received", "receiving_currency"]
    t = trans.select([*keys, "txn_id"]).unique(subset=keys, keep="first")
    return patterns.join(t, on=keys, how="left").select(
        "pattern_id", "pattern_type", "pattern_detail", "txn_id", "ts", "day", "src", "dst",
        "amount_paid", "payment_currency", "payment_format", "is_laundering",
    )  # fmt: skip


def compute_stats(df: pl.DataFrame, patterns: pl.DataFrame | None) -> dict[str, Any]:
    per_day = (
        df.group_by("day")
        .agg(pl.len().alias("rows"), pl.col("is_laundering").cast(pl.Int64).sum().alias("laundering"))
        .sort("day")
    )
    n = df.height
    n_l = int(df["is_laundering"].cast(pl.Int64).sum())
    stats: dict[str, Any] = {
        "rows": n,
        "date_min": str(df["ts"].min()),
        "date_max": str(df["ts"].max()),
        "n_accounts": int(pl.concat([df["src"], df["dst"]]).n_unique()),
        "laundering_count": n_l,
        "laundering_rate": n_l / n if n else 0.0,
        "rows_per_day": {
            str(r["day"]): {"rows": r["rows"], "laundering": r["laundering"]} for r in per_day.to_dicts()
        },
        "payment_formats": dict(df["payment_format"].value_counts(sort=True).iter_rows()),
        "payment_currencies": dict(df["payment_currency"].value_counts(sort=True).iter_rows()),
        "amount_usd_null": int(df["amount_usd"].null_count()),
    }
    if patterns is not None and patterns.height:
        stats["patterns"] = {
            "attempts": int(patterns["pattern_id"].n_unique()),
            "txns": patterns.height,
            "txns_linked": int(patterns["txn_id"].is_not_null().sum()),
            "attempts_by_type": dict(
                patterns.unique("pattern_id")["pattern_type"].value_counts(sort=True).iter_rows()
            ),
        }
    return stats


def print_stats(s: dict[str, Any]) -> None:
    print(f"rows={s['rows']:,}  accounts={s['n_accounts']:,}  range={s['date_min']} -> {s['date_max']}")
    print(f"laundering={s['laundering_count']:,}  rate={s['laundering_rate']:.4%}")
    print("\nday               rows  laundering")
    for d, v in s["rows_per_day"].items():
        print(f"{d}  {v['rows']:>10,}  {v['laundering']:>10,}")
    print("\npayment formats:", s["payment_formats"])
    print("currencies:", s["payment_currencies"])
    print("amount_usd nulls:", s["amount_usd_null"])
    if "patterns" in s:
        print("patterns:", s["patterns"])


def run(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    p = {k: ROOT / v for k, v in cfg["paths"].items()}
    ds = cfg["dataset"]
    p |= {
        "raw_trans": ROOT / f"data/raw/{ds}_Trans.csv",
        "raw_patterns": ROOT / f"data/raw/{ds}_Patterns.txt",
        "raw_accounts": ROOT / f"data/raw/{ds}_accounts.csv",
    }
    if not p["raw_trans"].exists():
        raise SystemExit(f"Missing {p['raw_trans']}. Download {ds} from Kaggle into data/raw/.")
    df = read_trans_csv(p["raw_trans"])
    fixed = cfg["fx"].get("units_per_usd") or {}
    if fixed:
        ccy = set(df["payment_currency"].unique()) | set(df["receiving_currency"].unique())
        fx = {
            "units_per_usd": fixed,
            "source": "fixed table in config.yaml",
            "missing": sorted(ccy - set(fixed)),
        }
    else:
        fx = derive_fx(df, cfg["fx"]["min_pairs"])
    if fx["missing"]:
        print(f"WARNING: no USD rate for {fx['missing']}; amount_usd will be null for those rows")
    df = add_usd(df, fx["units_per_usd"])

    patterns = None
    if p["raw_patterns"].exists():
        patterns = link_patterns(parse_patterns(p["raw_patterns"]), df)
        patterns.write_parquet(p["patterns"])

    p["trans"].parent.mkdir(parents=True, exist_ok=True)
    df.write_parquet(p["trans"])
    build_accounts(df, p["raw_accounts"]).write_parquet(p["accounts"])

    stats = compute_stats(df, patterns)
    write_json(p["fx"], {"meta": meta(cfg), **fx})
    write_json(p["ingest_stats"], {"meta": meta(cfg), **stats})
    print_stats(stats)
    return stats


if __name__ == "__main__":
    run()
