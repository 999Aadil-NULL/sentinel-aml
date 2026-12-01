"""Audit log: an insert-only DuckDB table (ARCHITECTURE §10).

The class exposes append and read only: there is no update or delete path anywhere in the code.
It lives in its own DuckDB file, separate from the read-only evidence database.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Any

import duckdb

from src.common import ROOT

EVENTS = {
    "scored", "evidence_built", "narrative_drafted", "narrative_blocked", "decision",
    # v2 investigation graph: every node, tool call, LLM call, validation and degradation is logged
    "agent_step", "tool_call", "llm_call", "validation", "degraded",
}  # fmt: skip
ACTORS = {"system", "investigator"}
DECISIONS = {"escalate", "close", "need_info"}

DDL = """
CREATE TABLE IF NOT EXISTS audit_events (
    event_id VARCHAR PRIMARY KEY,
    ts TIMESTAMP NOT NULL,
    alert_id VARCHAR NOT NULL,
    actor VARCHAR NOT NULL,
    event VARCHAR NOT NULL,
    scorecard_version VARCHAR,
    prompt_hash VARCHAR,
    payload_json VARCHAR
)"""


class AuditLog:
    def __init__(self, path: Path | str = ROOT / "data/audit.duckdb"):
        self.path = str(path)
        with duckdb.connect(self.path) as con:
            con.execute(DDL)

    def append(
        self,
        alert_id: str,
        actor: str,
        event: str,
        payload: dict[str, Any] | None = None,
        scorecard_version: str | None = None,
        prompt_hash: str | None = None,
    ) -> str:
        if actor not in ACTORS:
            raise ValueError(f"actor must be one of {ACTORS}")
        if event not in EVENTS:
            raise ValueError(f"event must be one of {EVENTS}")
        if event == "decision" and (payload or {}).get("decision") not in DECISIONS:
            raise ValueError(f"decision must be one of {DECISIONS}")
        eid = str(uuid.uuid4())
        with duckdb.connect(self.path) as con:
            con.execute(
                "INSERT INTO audit_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [eid, dt.datetime.now(), alert_id, actor, event, scorecard_version, prompt_hash,
                 json.dumps(payload or {}, default=str)],
            )  # fmt: skip
        return eid

    def events(self, alert_id: str | None = None) -> list[dict[str, Any]]:
        with duckdb.connect(self.path, read_only=True) as con:
            q = "SELECT * FROM audit_events"
            cur = (
                con.execute(q + " WHERE alert_id = ? ORDER BY ts", [alert_id])
                if alert_id
                else con.execute(q + " ORDER BY ts")
            )
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
