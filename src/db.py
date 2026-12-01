"""Evidence database: a DuckDB file of views over the parquet files, opened READ-ONLY by the evidence tools.

Labels are deliberately left out of every view (no `is_laundering`, no `label`), so nothing the
evidence assembler or the LLM sees can leak the ground truth.

Build once after `src.alerts`:  python -m src.db
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from src.common import ROOT, load_config

TRANS_COLS = (
    "txn_id, ts, day, src, dst, from_bank, to_bank, amount_paid, payment_currency, "
    "amount_received, receiving_currency, payment_format, amount_usd"
)
ALERT_COLS = (
    "alert_id, account_id, day, score, points, rules_fired, reasons, top_reason, scorecard_version, "
    "n_rules, max_usd, in_usd, out_usd, in_48h, out_48h, n_senders, n_receivers, n_counterparties"
)


def _sql_path(p: Path) -> str:
    return str(Path(p).resolve()).replace("\\", "/").replace("'", "''")


PEER_COLS = (  # v2: peer-group scores (label-free), from python -m src.peers
    "alert_id, peer_group, peer_name, group_share_pct, misalignment_pct, "
    "dev1_feature, dev1_z, dev2_feature, dev2_z, dev3_feature, dev3_z"
)


def build_db(
    db_path: Path, trans_parquet: Path, alerts_parquet: Path, peers_parquet: Path | None = None
) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    try:
        # trans is materialised (sorted) so per-account lookups are fast; labels excluded
        con.execute(
            f"CREATE TABLE trans AS SELECT {TRANS_COLS} FROM read_parquet('{_sql_path(trans_parquet)}') "
            "ORDER BY day, src"
        )
        con.execute(
            f"CREATE TABLE alerts AS SELECT {ALERT_COLS} FROM read_parquet('{_sql_path(alerts_parquet)}')"
        )
        if peers_parquet is not None and Path(peers_parquet).exists():
            con.execute(
                f"CREATE TABLE peers AS SELECT {PEER_COLS} FROM read_parquet('{_sql_path(peers_parquet)}')"
            )
    finally:
        con.close()
    return db_path


def connect_ro(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Read-only connection: any write (INSERT/CREATE/UPDATE/DELETE) raises."""
    return duckdb.connect(str(db_path), read_only=True)


def default_db_path() -> Path:
    return ROOT / "data/evidence.duckdb"


if __name__ == "__main__":
    cfg = load_config()
    p = build_db(default_db_path(), ROOT / cfg["paths"]["trans"], ROOT / cfg["paths"]["alerts"],
                 ROOT / "data/peers_alerts.parquet")  # peers table only if src.peers has been run
    print(f"built {p}")
