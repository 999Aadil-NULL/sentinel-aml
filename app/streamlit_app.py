"""SentinelAML investigator UI (ARCHITECTURE §9).

Run:  uv run streamlit run app/streamlit_app.py

The scorecard ranks; the investigator decides. Nothing here closes or files anything automatically.
Ground-truth labels are never loaded: the queue comes from the label-free, read-only evidence DB.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import polars as pl  # noqa: E402
import streamlit as st  # noqa: E402

from app.agent_tab import render_agent_tab, session_guard  # noqa: E402
from app.components import inject_css, render_unified  # noqa: E402
from app.data import audit_events  # noqa: E402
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

st.set_page_config(page_title="SentinelAML: alert triage", page_icon=":material/shield:", layout="wide")
PRESENT = st.query_params.get("present") == "1"  # ?present=1: slide mode, no sidebar or queue (UI plan §6)
inject_css(present=PRESENT)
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


def v1_narrative(ev: Evidence, model: str, *, draft: bool = False, regen: bool = False) -> tuple[dict | None, bool]:
    """The v1 narrative for an alert: cached (incl. the committed demo narratives) or drafted now. The LLM is called
    only when asked (draft with no cached result, or regenerate). Returns (result or None, cached?)."""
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
        audit().append(a["alert_id"], "system", event,
                       {k: res.get(k) for k in ("status", "narrative", "errors", "model")},
                       a["scorecard_version"], ph)  # fmt: skip
        if res["status"] != "unavailable":
            cache[key] = res
            save_cache(cache)
    return res, cached


# ---------- session state ----------
days = get_days()
DEFAULT_DAY = DEMO_DAY if DEMO_DAY in days else days[-1]
if st.session_state.get("day") not in days:  # first run, or a stale/invalid value: open on the demo day
    st.session_state.day = DEFAULT_DAY
if "alert_id" not in st.session_state:  # open on Demo 1 (V2_PLAN §5)
    st.session_state.alert_id = DEMO.get("alerts", {}).get("high_score_true")
if PRESENT and DEMO_BY_ID:
    _demo_ids = list(DEMO_BY_ID)
    _n = int(st.query_params.get("demo", "1")) if str(st.query_params.get("demo", "1")).isdigit() else 1
    st.session_state.alert_id = _demo_ids[min(max(_n, 1), len(_demo_ids)) - 1]
    st.session_state.day = st.session_state.alert_id.split("|", 1)[0]


def go_demo(aid: str) -> None:
    st.session_state.day = aid.split("|", 1)[0]
    st.session_state.alert_id = aid


# ---------- sidebar ----------
with st.sidebar:
    st.title(":material/shield: SentinelAML")
    st.caption("The scorecard **ranks**; the investigator **decides**. Nothing is auto-closed or auto-filed.")
    st.divider()
    # Explicit index, no widget key: the picker always shows st.session_state.day (default: demo day).
    # (A keyed widget can lose its session value and fall back to the first option, 2022-09-01.)
    picked = st.selectbox("Day", days, index=days.index(st.session_state.day))
    if picked != st.session_state.day:
        st.session_state.day, st.session_state.alert_id = picked, None
        st.rerun()
    order = st.radio("Queue order", list(ORDERS), index=0, horizontal=True,
                     help="Toggle to compare the scorecard with sorting by the largest transaction.")  # fmt: skip
    demo_box = st.container()  # filled once the open alert is known (a queue click can change it)
    st.divider()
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
DEMO_SHORT = {aid: label.split(" · ")[0].replace("Demo ", "D") for aid, label in DEMO_BY_ID.items()}
q = q.with_columns(pl.col("alert_id").replace_strict(DEMO_SHORT, default="").alias("demo"))

if PRESENT:
    right = st.container()
else:
    left, right = st.columns([3, 7], gap="large")
    with left, st.container(key="queue_panel"):
        st.subheader(f"Queue · {day} · {q.height:,} alerts")
        n_high = q.filter(pl.col("score") >= 50).height
        st.caption(f"Ordered by **{order.lower()}** · {n_high:,} scored 50 or more. Click a row to open the alert.")
        show = q.select(
            "rank", "demo", "score",
            pl.col("rules_fired").list.eval(pl.element().str.split("_").list.first()).alias("rules_fired"),  # R4_FANOUT -> R4
            pl.col("top_reason").alias("top reason"),
            (pl.col("max_usd") / 1e6).alias("max txn"), "account_id", "alert_id",
        )  # fmt: skip
        ev_sel = st.dataframe(
            show, hide_index=True, height=680, on_select="rerun", selection_mode="single-row", key=f"q_{day}_{order}",
            column_order=["rank", "demo", "score", "rules_fired", "top reason", "max txn", "account_id"],
            column_config={
                "rank": st.column_config.NumberColumn("#", width=48),
                "demo": st.column_config.TextColumn("demo", width=52, help="D1–D3: the demo alerts in the sidebar"),
                "score": st.column_config.ProgressColumn("score", min_value=0, max_value=100, format="%.1f",
                                                         width=110),
                "rules_fired": st.column_config.ListColumn("rules", width=110,
                                                           help="R1 large · R3 fan-in · R4 fan-out · R5 pass-through"),
                "top reason": st.column_config.TextColumn("top reason", width="large"),
                "max txn": st.column_config.NumberColumn("max txn", format="%.2f M", width=80,
                                                         help="Largest single transaction, millions of USD"),
                "account_id": st.column_config.TextColumn("account", width="medium"),
            },
        )  # fmt: skip
        rows = ev_sel.selection.rows if ev_sel and ev_sel.selection else []
        if rows:
            st.session_state.alert_id = show["alert_id"][rows[0]]

alert_id = st.session_state.alert_id
if not alert_id or not alert_id.startswith(day):
    alert_id = q["alert_id"][0]
    st.session_state.alert_id = alert_id

if DEMO_BY_ID:
    with demo_box:
        st.divider()
        st.subheader("Demo alerts")
        st.caption(f"Demo day {DEMO_DAY}")
        for aid, label in DEMO_BY_ID.items():
            current = aid == alert_id
            st.button(label, key=f"demo_{aid}", on_click=go_demo, args=(aid,), use_container_width=True,
                      icon=":material/visibility:" if current else ":material/play_arrow:",
                      type="primary" if current else "secondary")  # fmt: skip

# ---------- detail ----------
with right:
    ev = Evidence(**get_evidence(alert_id))
    ranks = {o: get_queue(day, o).filter(pl.col("alert_id") == alert_id)["rank"][0] for o in ORDERS}
    decisions = [e for e in audit_events(alert_id) if e["event"] == "decision"]
    last_decision = json.loads(decisions[-1]["payload_json"]).get("decision") if decisions else None
    render_unified(ev, rank_risk=ranks["Scorecard"], rank_amount=ranks["Largest amount"], n=q.height,
                   demo_label=DEMO_BY_ID.get(alert_id), decision=last_decision, mode=CFG.get("mode", "v1"),
                   model=model, v1_narrative=v1_narrative)  # fmt: skip

    # the original v1 / v2 tabs, unchanged, so the live demo can still go deep (UI plan §6)
    open_agent = st.session_state.get("open_agent") == alert_id
    with st.expander("Detailed views (original v1 / v2 tabs)", expanded=open_agent, icon=":material/tab:"):
        tab_v1, tab_agent = st.tabs(["Investigator (v1)", "Agent investigation (v2)"],
                                    default="Agent investigation (v2)" if open_agent else None)  # fmt: skip
        with tab_v1:
            ev = Evidence(**get_evidence(alert_id))
            a = ev.alert
            rank = q.filter(pl.col("alert_id") == alert_id)["rank"][0]
            rank_other = q_other.filter(pl.col("alert_id") == alert_id)["rank"][0]
            max_usd = q.filter(pl.col("alert_id") == alert_id)["max_usd"][0]
            with st.container(key="alert_header"):
                st.subheader(f"Alert {alert_id}")
                tags = [f":blue-badge[:material/account_balance: account {a['account_id']}]",
                        f":gray-badge[:material/calendar_today: {day}]",
                        f":gray-badge[scorecard {a['scorecard_version']}]"]  # fmt: skip
                if alert_id in DEMO_BY_ID:
                    tags.insert(0, f":violet-badge[:material/star: {DEMO_BY_ID[alert_id]}]")
                st.markdown(" ".join(tags))
            short = {"Scorecard": "scorecard", "Largest amount": "amount"}
            # "of N" lives in the label so the big value stays short and is never truncated
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Risk score", f"{a['score']}/100", help=f"Scorecard {a['scorecard_version']}", border=True)
            of_n = {"delta": f"of {q.height:,}", "delta_color": "off", "delta_arrow": "off", "border": True}
            c2.metric(f"Rank · {short[order]}", f"{rank:,}", **of_n,
                      help=f"Position in today's queue ordered by {order.lower()}")  # fmt: skip
            c3.metric(f"Rank · {short[other_order]}", f"{rank_other:,}", **of_n,
                      help=f"Position if the queue were ordered by {other_order.lower()}")  # fmt: skip
            c4.metric("Largest txn (USD)", f"{max_usd / 1e6:,.2f}M", border=True,
                      help=f"{max_usd:,.0f} USD, the largest single transaction in this alert")  # fmt: skip

            with st.container(border=True):
                st.markdown("**Rules fired** &nbsp; " + " ".join(f":red-badge[{r}]" for r in a["rules_fired"]))
                st.markdown("**Why it scored this way**")
                st.markdown("\n".join(f"- {r}" for r in a["reasons"]))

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
            with st.container(border=True, key="narrative_card"):
                st.markdown("### Draft narrative")
                st.caption("Gemini drafts from the facts only; a code validator checks every number and citation.")
                b1, b2 = st.columns([1, 1])
                draft_clicked = b1.button("Draft narrative", type="primary", use_container_width=True,
                                          icon=":material/edit_note:")  # fmt: skip
                regen_clicked = b2.button("Regenerate (ignore cache)", use_container_width=True,
                                          icon=":material/refresh:")  # fmt: skip
                res, cached = v1_narrative(ev, model, draft=draft_clicked, regen=regen_clicked)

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
                        st.markdown("**:material/flag: Red flags**")
                        st.markdown("\n".join(
                            f"- {render_citations(rf['text'])} " + " ".join(f":blue-background[{i}]" for i in rf["fact_ids"])
                            for rf in n["red_flags"]))  # fmt: skip
                        m1, m2 = st.columns(2)
                        with m1:
                            st.markdown("**:material/help_outline: Missing information**")
                            st.markdown("\n".join(f"- {render_citations(t)}" for t in n["missing_information"]))
                        with m2:
                            st.markdown("**:material/checklist: Suggested next steps**")
                            st.markdown("\n".join(f"- {render_citations(t)}" for t in n["next_steps"]))
                    else:
                        st.warning("No narrative shown. Use the evidence facts above.")
                    errs = res.get("first_try_errors") or res.get("errors")
                    if errs:
                        with st.expander(f"Validator findings ({len(errs)})"):
                            for e in errs:
                                st.markdown(f"- {e}")

            # ---------- decision ----------
            with st.container(border=True, key="decision_card"):
                st.markdown("### Investigator decision")
                with st.form(f"decision_{alert_id}", clear_on_submit=True):
                    note = st.text_area("Note (required)", placeholder="Why? What did you check?")
                    d1, d2, d3 = st.columns(3)
                    choice = None
                    if d1.form_submit_button("Escalate", use_container_width=True, icon=":material/priority_high:"):
                        choice = "escalate"
                    if d2.form_submit_button("Close", use_container_width=True, icon=":material/task_alt:"):
                        choice = "close"
                    if d3.form_submit_button("Need more info", use_container_width=True, icon=":material/help:"):
                        choice = "need_info"
                if choice:
                    if not note.strip():
                        st.error("Please add a note: every decision needs a reason for the audit trail.")
                    else:
                        audit().append(alert_id, "investigator", "decision", {"decision": choice, "note": note.strip()},
                                       a["scorecard_version"])  # fmt: skip
                        st.success(f"Recorded: {choice}. Logged to the audit trail.")

            with st.expander("Audit trail for this alert"):
                evs = audit_events(alert_id)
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
