"""Read-only data access for the UI pages: the alert queue, evidence and the audit trail.

Ground-truth labels are never loaded: everything comes from the label-free evidence DB and the audit log.
"""

from __future__ import annotations

import time
from typing import Any

import duckdb
import polars as pl
import streamlit as st

from src.audit import AuditLog
from src.common import load_config
from src.db import connect_ro, default_db_path
from src.evidence import Evidence, build_evidence
from src.ui_support import (
    DEMO_LABELS,
    ORDERS,
    alert_days,
    cache_key,
    day_queue,
    facts_hash,
    load_cache,
    save_cache,
    seed_cache_from_demo,
)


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


# ---------- config and demo alerts ----------
CFG = load_config()
DEMO = CFG.get("demo", {})
DEMO_DAY = DEMO.get("day")
DEMO_BY_ID = {aid: DEMO_LABELS.get(role, role) for role, aid in DEMO.get("alerts", {}).items()}
DEMO_SHORT = {aid: label.split(" · ")[0] for aid, label in DEMO_BY_ID.items()}  # "Demo 1"
DEMO_BY_SHORT = {v: k for k, v in DEMO_SHORT.items()}
MODE = CFG.get("mode", "v1")


@st.cache_data(show_spinner=False)
def get_days() -> list[str]:
    con = connect_ro(default_db_path())
    try:
        return alert_days(con)
    finally:
        con.close()


@st.cache_data(show_spinner=False)
def get_queue(day: str, order: str) -> pl.DataFrame:
    con = connect_ro(default_db_path())
    try:
        return day_queue(con, day, order)
    finally:
        con.close()


@st.cache_data(show_spinner=False)
def get_queue_both(day: str, order: str) -> pl.DataFrame:
    """The day's queue in `order`, with both ranks (rank_risk, rank_amount) for the order comparison."""
    other = next(o for o in ORDERS if o != order)
    q = get_queue(day, order)
    q2 = get_queue(day, other).select("alert_id", pl.col("rank").alias("rank_other"))
    q = q.join(q2, on="alert_id", how="left", maintain_order="left")
    risk, amount = ("rank", "rank_other") if order == "Scorecard" else ("rank_other", "rank")
    return q.with_columns(pl.col(risk).alias("rank_risk"), pl.col(amount).alias("rank_amount"))


@st.cache_data(show_spinner=False)
def get_evidence(alert_id: str) -> dict:
    con = connect_ro(default_db_path())
    try:
        return build_evidence(con, alert_id).model_dump()
    finally:
        con.close()


def evidence(alert_id: str) -> Evidence:
    return Evidence(**get_evidence(alert_id))


def last_decision(alert_id: str) -> str | None:
    import json

    d = [e for e in audit_events(alert_id) if e["event"] == "decision"]
    return json.loads(d[-1]["payload_json"]).get("decision") if d else None


# ---------- v1 narrative (cached, or drafted on click) ----------
def v1_narrative(ev: Evidence, model: str, *, draft: bool = False, regen: bool = False) -> tuple[dict | None, bool]:
    """The v1 narrative for an alert: cached (incl. the committed demo narratives) or drafted now. The LLM is called
    only when asked (draft with no cached result, or regenerate). Returns (result or None, cached?)."""
    from app.agent_tab import session_guard
    from src.narrative import draft_narrative, prompt_hash

    a = ev.alert
    ph = prompt_hash()
    key = cache_key(a["alert_id"], ph, facts_hash(ev.facts))  # stale facts -> no cached narrative
    cache = seed_cache_from_demo(load_cache())
    res, cached = cache.get(key), True
    if (draft and res is None) or regen:
        from src.llm import GeminiLLM

        with st.spinner(f"Drafting with {model}…"):
            try:
                llm = GeminiLLM(model=model, guard=session_guard())  # 429 -> no more calls this session
            except RuntimeError as e:
                llm = None
                res = {"status": "unavailable", "narrative": None, "errors": [str(e)], "first_try_errors": [],
                       "model": model, "attempts": 0, "latency_s": 0, "input_tokens": 0, "output_tokens": 0}  # fmt: skip
            if llm is not None:
                res = draft_narrative(ev, llm)
        cached = False
        event = "narrative_blocked" if res["status"] in ("blocked", "unavailable") else "narrative_drafted"
        AuditLog().append(a["alert_id"], "system", event,
                          {k: res.get(k) for k in ("status", "narrative", "errors", "model")},
                          a["scorecard_version"], ph)  # fmt: skip
        if res["status"] != "unavailable":
            cache[key] = res
            save_cache(cache)
    return res, cached
