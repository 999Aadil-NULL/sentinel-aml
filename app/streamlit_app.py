"""SentinelAML investigator UI (ARCHITECTURE §9).

Run:  uv run streamlit run app/streamlit_app.py

The scorecard ranks; the investigator decides. Nothing here closes or files anything automatically.
Ground-truth labels are never loaded: the queue comes from the label-free, read-only evidence DB.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import polars as pl  # noqa: E402
import streamlit as st  # noqa: E402

from app.agent_tab import render_agent_tab, session_guard  # noqa: E402
from src.audit import AuditLog  # noqa: E402
from src.common import load_config  # noqa: E402
from src.db import connect_ro, default_db_path  # noqa: E402
from src.evidence import Evidence, build_evidence  # noqa: E402
from src.narrative import draft_narrative, prompt_hash  # noqa: E402
from src.ui_support import (  # noqa: E402
    DEMO_LABELS,
    ORDERS,
    alert_days,
    cache_key,
    day_queue,
    facts_hash,
    facts_markdown,
    flow_figure,
    load_cache,
    render_citations,
    save_cache,
    seed_cache_from_demo,
)

st.set_page_config(page_title="SentinelAML: alert triage", layout="wide")
CFG = load_config()
DEMO = CFG.get("demo", {})
DEMO_DAY = DEMO.get("day")
DEMO_BY_ID = {aid: DEMO_LABELS.get(role, role) for role, aid in DEMO.get("alerts", {}).items()}
STATUS_STYLE = {
    "passed": ("green", "Passed validation"),
    "repaired": ("orange", "Repaired: passed after one retry"),
    "blocked": ("red", "Blocked: failed validation twice, showing facts only"),
    "unavailable": ("gray", "LLM unavailable, showing facts only"),
}


# ---------- data (read-only) ----------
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
def get_evidence(alert_id: str) -> dict:
    con = connect_ro(default_db_path())
    try:
        return build_evidence(con, alert_id).model_dump()
    finally:
        con.close()


def audit() -> AuditLog:
    return AuditLog()


# ---------- session state ----------
days = get_days()
DEFAULT_DAY = DEMO_DAY if DEMO_DAY in days else days[-1]
if st.session_state.get("day") not in days:  # first run, or a stale/invalid value: open on the demo day
    st.session_state.day = DEFAULT_DAY
if "alert_id" not in st.session_state:  # open on Demo 1 (V2_PLAN §5)
    st.session_state.alert_id = DEMO.get("alerts", {}).get("high_score_true")


def go_demo(aid: str) -> None:
    st.session_state.day = aid.split("|", 1)[0]
    st.session_state.alert_id = aid


# ---------- sidebar ----------
with st.sidebar:
    st.title("SentinelAML")
    st.caption("The scorecard **ranks**; the investigator **decides**. Nothing is auto-closed or auto-filed.")
    # Explicit index, no widget key: the picker always shows st.session_state.day (default: demo day).
    # (A keyed widget can lose its session value and fall back to the first option, 2022-09-01.)
    picked = st.selectbox("Day", days, index=days.index(st.session_state.day))
    if picked != st.session_state.day:
        st.session_state.day, st.session_state.alert_id = picked, None
        st.rerun()
    order = st.radio("Queue order", list(ORDERS), index=0, horizontal=True,
                     help="Toggle to compare the scorecard with sorting by the largest transaction.")  # fmt: skip
    if DEMO_BY_ID:
        st.subheader("Demo alerts")
        st.caption(f"Demo day {DEMO_DAY}")
        for aid, label in DEMO_BY_ID.items():
            st.button(label, key=f"demo_{aid}", on_click=go_demo, args=(aid,), use_container_width=True)
    st.subheader("Narrative model")
    from dotenv import dotenv_values

    env_model = dotenv_values(ROOT / ".env").get("GEMINI_MODEL") or "gemini-3.8-flash"
    models = list(dict.fromkeys([env_model, "gemini-3.5-flash-lite"]))
    model = st.selectbox(
        "Gemini model", models, help="From .env; flash-lite is a fallback when the model is busy."
    )

# ---------- queue ----------
day = st.session_state.day
q = get_queue(day, order)
other_order = next(o for o in ORDERS if o != order)
q_other = get_queue(day, other_order)
q = q.with_columns(pl.col("alert_id").replace_strict(DEMO_BY_ID, default="").alias("demo"))

left, right = st.columns([1.05, 1.6], gap="large")
with left:
    st.subheader(f"Queue · {day} · {q.height:,} alerts")
    st.caption(f"Ordered by **{order.lower()}**. Click a row to open the alert.")
    show = q.select(
        "rank", "demo", pl.col("score").alias("score"), "rules", pl.col("top_reason").alias("top reason"),
        (pl.col("max_usd") / 1e6).round(2).alias("max txn (M USD)"), "alert_id",
    )  # fmt: skip
    ev_sel = st.dataframe(
        show, hide_index=True, height=640, on_select="rerun", selection_mode="single-row", key=f"q_{day}_{order}",
        column_config={
            "score": st.column_config.ProgressColumn("score", min_value=0, max_value=100, format="%.1f"),
            "rank": st.column_config.NumberColumn("#", width="small"),
            "demo": st.column_config.TextColumn("demo", width="small"),
        },
    )  # fmt: skip
    rows = ev_sel.selection.rows if ev_sel and ev_sel.selection else []
    if rows:
        st.session_state.alert_id = show["alert_id"][rows[0]]

alert_id = st.session_state.alert_id
if not alert_id or not alert_id.startswith(day):
    alert_id = q["alert_id"][0]
    st.session_state.alert_id = alert_id

# ---------- detail ----------
with right:
    tab_v1, tab_agent = st.tabs(["Investigator (v1)", "Agent investigation (v2)"])
    with tab_v1:
        ev = Evidence(**get_evidence(alert_id))
        a = ev.alert
        rank = q.filter(pl.col("alert_id") == alert_id)["rank"][0]
        rank_other = q_other.filter(pl.col("alert_id") == alert_id)["rank"][0]
        title = f"Alert {alert_id}"
        if alert_id in DEMO_BY_ID:
            title += f"  ·  {DEMO_BY_ID[alert_id]}"
        st.subheader(title)
        short = {"Scorecard": "scorecard", "Largest amount": "amount"}
        # "of N" lives in the label so the big value stays short and is never truncated
        c1, c2, c3 = st.columns(3)
        c1.metric("Risk score", f"{a['score']}/100", help=f"Scorecard {a['scorecard_version']}")
        c2.metric(f"Rank by {short[order]} · of {q.height:,}", f"{rank:,}",
                  help=f"Position in today's queue ordered by {order.lower()}")  # fmt: skip
        c3.metric(f"Rank by {short[other_order]} · of {q.height:,}", f"{rank_other:,}",
                  help=f"Position if the queue were ordered by {other_order.lower()}")  # fmt: skip
        st.markdown("**Rules fired:** " + ", ".join(f"`{r}`" for r in a["rules_fired"]))

        st.markdown("**Why it scored this way**")
        for r in a["reasons"]:
            st.markdown(f"- {r}")

        tab_facts, tab_flow = st.tabs(["Evidence facts", "Money flow"])
        with tab_facts:
            st.caption("Produced by fixed, parameterised, read-only queries. The narrative may only cite these.")
            st.markdown(facts_markdown(ev.facts))  # a markdown table wraps long fact text (no truncation)
        with tab_flow:
            if ev.edges:
                st.pyplot(flow_figure(ev.edges, a["account_id"]), use_container_width=True)
                st.caption(
                    f"{len(ev.edges)} largest counterparty flows (max 30), aggregated over yesterday + today."
                )
            else:
                st.info("No counterparty flows (self-transfers only).")

        # ---------- narrative ----------
        st.markdown("### Draft narrative")
        st.caption("Gemini drafts from the facts only; a code validator checks every number and citation.")
        ph = prompt_hash()
        key = cache_key(alert_id, ph, facts_hash(ev.facts))  # stale facts -> no cached narrative
        cache = seed_cache_from_demo(load_cache())
        b1, b2 = st.columns([1, 1])
        draft_clicked = b1.button("Draft narrative", type="primary", use_container_width=True)
        regen_clicked = b2.button("Regenerate (ignore cache)", use_container_width=True)

        res, cached = cache.get(key), True
        if (draft_clicked and res is None) or regen_clicked:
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
            audit().append(alert_id, "system", event,
                           {k: res.get(k) for k in ("status", "narrative", "errors", "model")},
                           a["scorecard_version"], ph)  # fmt: skip
            if res["status"] != "unavailable":
                cache[key] = res
                save_cache(cache)

        if res is None:
            st.info("No draft yet. Click **Draft narrative**. Facts above are always available.")
        else:
            color, label = STATUS_STYLE.get(res["status"], ("gray", res["status"]))
            meta = [f":{color}-badge[{label}]", f":violet-badge[model: {res.get('model', '?')}]"]
            if cached:
                meta.append(":gray-badge[cached]")
            if not cached and res.get("latency_s"):
                meta.append(
                    f":gray-badge[{res['latency_s']:.1f}s · {res.get('input_tokens', 0)}/{res.get('output_tokens', 0)} tokens]"
                )
            st.markdown(" ".join(meta))
            n = res.get("narrative")
            if n:
                st.markdown(f"**Possible typology (hypothesis):** `{n['possible_typology']}`")
                st.markdown(render_citations(n["summary"]))
                st.markdown("**Red flags**")
                for rf in n["red_flags"]:
                    cites = " ".join(f":blue-background[{i}]" for i in rf["fact_ids"])
                    st.markdown(f"- {render_citations(rf['text'])} {cites}")
                m1, m2 = st.columns(2)
                with m1:
                    st.markdown("**Missing information**")
                    for t in n["missing_information"]:
                        st.markdown(f"- {render_citations(t)}")
                with m2:
                    st.markdown("**Suggested next steps**")
                    for t in n["next_steps"]:
                        st.markdown(f"- {render_citations(t)}")
            else:
                st.warning("No narrative shown. Use the evidence facts above.")
            errs = res.get("first_try_errors") or res.get("errors")
            if errs:
                with st.expander(f"Validator findings ({len(errs)})"):
                    for e in errs:
                        st.markdown(f"- {e}")

        # ---------- decision ----------
        st.markdown("### Investigator decision")
        with st.form(f"decision_{alert_id}", clear_on_submit=True):
            note = st.text_area("Note (required)", placeholder="Why? What did you check?")
            d1, d2, d3 = st.columns(3)
            choice = None
            if d1.form_submit_button("Escalate", use_container_width=True):
                choice = "escalate"
            if d2.form_submit_button("Close", use_container_width=True):
                choice = "close"
            if d3.form_submit_button("Need more info", use_container_width=True):
                choice = "need_info"
        if choice:
            if not note.strip():
                st.error("Please add a note: every decision needs a reason for the audit trail.")
            else:
                audit().append(alert_id, "investigator", "decision", {"decision": choice, "note": note.strip()},
                               a["scorecard_version"])  # fmt: skip
                st.success(f"Recorded: {choice}. Logged to the audit trail.")

        with st.expander("Audit trail for this alert"):
            evs = audit().events(alert_id)
            if evs:
                st.dataframe(
                    pl.DataFrame([{"ts": str(e["ts"])[:19], "actor": e["actor"], "event": e["event"],
                                   "payload": e["payload_json"][:160]} for e in evs]),
                    hide_index=True, use_container_width=True,
                )  # fmt: skip
            else:
                st.caption("No events yet.")
    with tab_agent:
        render_agent_tab(alert_id, CFG, model)
