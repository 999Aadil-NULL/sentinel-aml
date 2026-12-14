"""The original v1 / v2 alert views (before the unified screen), kept unchanged so no capability is lost:
v1 metrics, evidence tabs, narrative drafting/regenerate, the v1 decision form and audit trail, and the
agent investigation tab (live run, replay). Rendered inside the Alert page's "Detailed views" expander.
"""

from __future__ import annotations

import polars as pl
import streamlit as st

from app.agent_tab import render_agent_tab
from app.data import CFG, DEMO_BY_ID, audit_events, evidence, get_queue, v1_narrative
from src.audit import AuditLog
from src.ui_support import ORDERS, facts_markdown, flow_figure, render_citations

STATUS_STYLE = {
    "passed": ("green", "Passed validation"),
    "repaired": ("orange", "Repaired: passed after one retry"),
    "blocked": ("red", "Blocked: failed validation twice, showing facts only"),
    "unavailable": ("gray", "LLM unavailable, showing facts only"),
}


def audit() -> AuditLog:
    return AuditLog()


def render_detail_views(alert_id: str, order: str, model: str) -> None:
    day = alert_id.split("|", 1)[0]
    other_order = next(o for o in ORDERS if o != order)
    q, q_other = get_queue(day, order), get_queue(day, other_order)
    open_agent = st.session_state.get("open_agent") == alert_id  # set by the 'Run investigation' card
    with st.expander("Detailed views (original v1 / v2 tabs)", expanded=open_agent, icon=":material/tab:"):
        tab_v1, tab_agent = st.tabs(["Investigator (v1)", "Agent investigation (v2)"],
                                    default="Agent investigation (v2)" if open_agent else None)  # fmt: skip
        with tab_v1:
            ev = evidence(alert_id)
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
