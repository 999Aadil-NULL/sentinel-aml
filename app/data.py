"""Read-only data access for the UI pages: the alert queue, evidence and the audit trail.

Ground-truth labels are never loaded: everything comes from the label-free evidence DB and the audit log.
"""

from __future__ import annotations

import time
from typing import Any

import duckdb

from src.audit import AuditLog


def audit_events(alert_id: str, log: AuditLog | None = None) -> list[dict[str, Any]]:
    """Audit events of one alert, oldest first.

    Reads through a read-write connection on purpose: DuckDB refuses to open one file in the same process with a
    different configuration than a connection that is still open, so a read-only reader (AuditLog.events) collides
    with a concurrent writer (AuditLog(), append) from another browser session ("Can't open a connection to same
    database file with a different configuration"). Same configuration -> the connections share one instance.
    A short retry covers another process (e.g. a second Streamlit server) holding the file lock for a moment.
    """
    log = log or AuditLog()
    for attempt in range(5):
        try:
            with duckdb.connect(log.path) as con:
                cur = con.execute("SELECT * FROM audit_events WHERE alert_id = ? ORDER BY ts", [alert_id])
                cols = [d[0] for d in cur.description]
                return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
        except (duckdb.IOException, duckdb.ConnectionException):
            if attempt == 4:
                raise
            time.sleep(0.1 * (attempt + 1))
    return []
