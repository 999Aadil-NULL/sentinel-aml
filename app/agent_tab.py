"""'Agent investigation' tab (V2_PLAN §5). Runs the LangGraph investigation until the human-review
interrupt, shows a live timeline, typology cards, the narrative with [F#]/[T#] chips and the validator
status, and resumes the paused graph from the decision buttons. The v1 tab is untouched.

Heavy resources (embedding + reranker models) load only when an investigation is started and are cached;
the Gemini client and graph are per browser session and share that session's quota guard (after a 429,
no further LLM calls are made in the session).

Replay: the demo alerts have recorded investigations (results/agent_demo_recordings.json, written by
`python -m src.agents.replay`). When the LLM is unavailable (no key, API down, or the quota guard tripped)
the recorded run is shown with a "recorded run" badge; the presenter can also choose it with the toggle.
A replay makes no LLM or tool calls; the narrative is re-checked by the code validator.
"""

from __future__ import annotations

from typing import Any

import polars as pl
import streamlit as st

from app.data import audit_events
from src.agents.replay import load_recordings
from src.audit import AuditLog
from src.db import connect_ro, default_db_path
from src.evidence import Evidence, Fact, build_evidence
from src.llm import QuotaGuard
from src.ui_support import (
    facts_markdown,
    llm_calls_rows,
    red_flag_markdown,
    render_citations_v2,
    requirement_html,
    requirement_rows,
    tool_calls_rows,
    typology_queries,
)

STATUS = {
    "passed": ("green", "Passed validation"),
    "repaired": ("orange", "Repaired: passed after one retry"),
    "blocked": ("red", "Blocked: failed validation twice, showing facts only"),
    "unavailable": ("gray", "LLM unavailable, showing facts only"),
}
DECISIONS = {"Escalate": "escalate", "Close": "close", "Need more info": "need_info"}
DECISION_ICONS = {"escalate": ":material/priority_high:", "close": ":material/task_alt:", "need_info": ":material/help:"}


@st.cache_data(show_spinner=False)
def peer_fact(alert_id: str) -> dict[str, Any] | None:
    con = connect_ro(default_db_path())
    try:
        f = [x for x in build_evidence(con, alert_id, include_peer=True).facts if x.id == "F7"]
    finally:
        con.close()
    return f[0].model_dump() if f else None


@st.cache_resource(show_spinner="Loading typology models (first run only)…")
def get_index():
    from src.typology.index import TypologyIndex, default_models
    from src.typology.kb import load_kb

    e, r = default_models()
    return TypologyIndex(load_kb(), e, r)


@st.cache_resource(show_spinner=False)
def get_kb() -> dict[str, Any]:
    from src.typology.kb import load_kb

    return {t.id: t for t in load_kb()}


@st.cache_data(show_spinner=False)
def recordings() -> dict[str, dict[str, Any]]:
    return load_recordings()


def session_guard() -> QuotaGuard:
    """One quota guard per browser session, shared by both tabs' Gemini clients."""
    return st.session_state.setdefault("llm_guard", QuotaGuard())


def llm_down_reason() -> str | None:
    g = session_guard()
    if g.tripped:
        return f"quota guard tripped after a 429 ({g.reason}); no further LLM calls in this session"
    return st.session_state.get("llm_unavailable")


def get_app(model: str):
    """Graph + Gemini client for this browser session (the client carries the session's quota guard)."""
    k = f"agent_app::{model}"
    if k not in st.session_state:
        from src.agents.graph import Deps, build_graph, make_checkpointer
        from src.llm import GeminiLLM

        llm = GeminiLLM(model=model, guard=session_guard())
        deps = Deps(db_path=default_db_path(), llm=llm, index=get_index(), audit=AuditLog())
        st.session_state[k] = (build_graph(deps, make_checkpointer()), deps)
    return st.session_state[k]


def _node_line(node: str, up: dict[str, Any]) -> str:
    if node == "load_alert":
        return "**load_alert** · alert row → F6"
    if node == "triage_agent":
        p = up.get("plan") or {}
        return (f"**triage_agent** · plan ({p.get('source', '?')}): "
                f"{', '.join(c['tool'] for c in p.get('tool_calls', []))}"
                + (f" · hypotheses {', '.join(p['hypotheses'])}" if p.get("hypotheses") else ""))  # fmt: skip
    if node in ("evidence_agent", "typology_agent", "degrade"):
        tools = [f"`{t['tool']}`→{','.join(t.get('fact_ids') or []) or t.get('error', '') or t.get('skipped', '')}"
                 for t in up.get("tool_log", [])]  # fmt: skip
        extra = ""
        if node == "typology_agent" and up.get("typology_choice"):
            extra = f" · choice **{up['typology_choice'].get('typology_id')}**"
        if up.get("degraded"):
            extra += f" · :orange-badge[degraded] {up.get('degrade_reason', '')}"
        return f"**{node}** · " + (" ".join(tools) or "no tool calls") + extra
    if node == "writer_agent":
        return "**writer_agent** · drafted narrative (prompt v3)" + (
            f" · :orange-badge[degraded] {up['degrade_reason']}" if up.get("degraded") else "")
    if node == "validator":
        v = up.get("validation") or {}
        return f"**validator** (code) · {up.get('status')} · {len(v.get('errors', []))} error(s)"
    if node == "__interrupt__":
        return "⏸ **human_review** · paused: waiting for the investigator"
    return f"**{node}**"


TOOL_COLUMNS = {
    "node": st.column_config.TextColumn("node", width="small"),
    "tool": st.column_config.TextColumn("tool", width="medium"),
    "params": st.column_config.TextColumn("params", width="large", help="Compact JSON, cut to 40 characters"),
    "rows": st.column_config.NumberColumn("rows", width="small"),
    "facts": st.column_config.TextColumn("facts", width="small"),
    "latency_s": st.column_config.NumberColumn("latency (s)", width="small", format="%.3f"),
    "note": st.column_config.TextColumn("note", width="medium"),
}
LLM_COLUMNS = {
    "node": st.column_config.TextColumn("node", width="small"),
    "model": st.column_config.TextColumn("model", width="medium"),
    "latency_s": st.column_config.NumberColumn("latency (s)", width="small", format="%.2f"),
    "input_tokens": st.column_config.NumberColumn("input tokens", width="small", format="localized"),
    "output_tokens": st.column_config.NumberColumn("output tokens", width="small", format="localized"),
}


def _timeline(state: dict[str, Any]) -> None:
    tl = state.get("tool_log", [])
    if tl:
        st.markdown("**Tool calls** (allowlisted, read-only, scoped to this alert)")
        rows = tool_calls_rows(tl)  # params cut to 40 characters; note column only if some row has one
        st.dataframe(pl.DataFrame(rows), hide_index=True, use_container_width=True,
                     column_config={k: v for k, v in TOOL_COLUMNS.items() if k in rows[0]})  # fmt: skip
        queries = typology_queries(tl)
        if queries:
            with st.expander("Typology search query"):
                for q in queries:
                    st.code(q, language=None, wrap_lines=True)
    ll = state.get("llm_log", [])
    if ll:
        st.markdown("**LLM calls**")
        st.dataframe(pl.DataFrame(llm_calls_rows(ll)), hide_index=True, use_container_width=True,
                     column_config=LLM_COLUMNS)  # fmt: skip
    st.caption(f"Budgets: LLM calls {state.get('llm_calls', 0)}/6 · tool calls {state.get('tool_calls', 0)}/8 · 60 s")


def _typology_cards(state: dict[str, Any], kb: dict[str, Any] | None) -> None:
    hits = state.get("typology_hits") or []
    if not hits:
        return
    facts = [Fact(**f) for f in {f["id"]: f for f in state.get("facts", [])}.values()]
    avail = {"two_hop_flow"} if any(f.id == "F9" for f in facts) else set()
    chosen = ((state.get("draft") or {}).get("narrative") or {}).get("typology_id") or \
        (state.get("typology_choice") or {}).get("typology_id")
    st.markdown("**Typology candidates** (retrieved from the library; evidence requirements checked by code)")
    cols = st.columns(len(hits))
    for c, h in zip(cols, hits, strict=False):
        with c.container(border=True):
            badges = [":green-badge[may be claimed]" if h.get("may_claim") else ":gray-badge[not claimable]"]
            if h["id"] == chosen:
                badges.append(":violet-badge[chosen]")
            st.markdown(f"**{h['id']} {h['name']}**  \n" + " ".join(badges))
            if h.get("section"):
                st.caption(f"Matched on: {h['section']}")
            t = (kb or {}).get(h["id"])
            if t is not None:
                for r in requirement_rows(t, facts, avail):
                    st.markdown(requirement_html(r), unsafe_allow_html=True)
            else:
                for p in h.get("problems", []):
                    st.markdown(f"❌ {p}")


def _narrative(state: dict[str, Any], model: str, extra: list[str] | None = None) -> None:
    status = state.get("status")
    color, label = STATUS.get(status, ("gray", str(status)))
    badges = [*(extra or []), f":{color}-badge[{label}]", f":violet-badge[model: {model}]"]
    if state.get("degraded"):
        badges.append(":orange-badge[degraded to the fixed path]")
    draft = state.get("draft") or {}
    if draft.get("typology_downgraded"):
        badges.append(":orange-badge[typology downgraded to unclear]")
    st.markdown(" ".join(badges))
    n = draft.get("narrative")
    if not n:
        st.warning("No narrative shown. Use the evidence facts below.")
    else:
        st.markdown(f"**Typology:** `{n['typology_id']}`")
        st.markdown(render_citations_v2(n["summary"]))
        st.markdown("**Red flags**")
        for rf in n["red_flags"]:
            st.markdown(f"- {red_flag_markdown(rf)}")
        m1, m2 = st.columns(2)
        with m1:
            st.markdown("**Missing information**")
            for t in n["missing_information"]:
                st.markdown(f"- {t}")
        with m2:
            st.markdown("**Suggested next steps**")
            for t in n["next_steps"]:
                st.markdown(f"- {t}")
    errs = (state.get("validation") or {}).get("errors") or []
    if errs:
        with st.expander(f"Validator findings ({len(errs)})"):
            for e in errs:
                st.markdown(f"- {e}")


def revalidate(state: dict[str, Any], kb: dict[str, Any]) -> list[str] | None:
    """Re-run the code validator on a recorded narrative against the recorded facts (no LLM)."""
    from src.agents.graph import available_evidence, evidence_of
    from src.typology.narrative import validate_v3

    n = (state.get("draft") or {}).get("narrative")
    if not n:
        return None
    ev: Evidence = evidence_of(state)
    return validate_v3(n, ev, kb, [h["id"] for h in state.get("typology_hits", [])], available_evidence(state))


def render_replay(rec: dict[str, Any], alert_id: str, why: str, audit: AuditLog | None = None) -> None:
    state, kb, audit = rec["state"], get_kb(), audit or AuditLog()
    st.markdown(f":orange-badge[▶ recorded run] :gray-badge[recorded {rec['recorded_at']}] "
                f":violet-badge[model: {rec['model']}]")  # fmt: skip
    st.caption(f"{why} Replayed from `results/agent_demo_recordings.json` (run `{rec['run_id']}`, recorded "
               "once with the live graph). No LLM or tool calls are made now.")  # fmt: skip
    with st.status("Recorded investigation: paused for your review", state="complete", expanded=False):
        for s_ in rec["steps"]:
            st.write(_node_line(s_["node"], s_["update"]))
    with st.expander("Timeline: tool and LLM calls (recorded)", expanded=True):
        _timeline(state)
    _typology_cards(state, kb)
    st.markdown("### Agent narrative")
    errs = revalidate(state, kb)
    recheck = [] if errs is None else [":green-badge[re-checked now by the code validator: 0 errors]"
                                        if not errs else f":red-badge[re-check: {len(errs)} error(s)]"]  # fmt: skip
    _narrative(state, rec["model"], [":orange-badge[recorded run]", *recheck])
    if errs:
        with st.expander("Re-check findings"):
            for e in errs:
                st.markdown(f"- {e}")
    facts = [Fact(**f) for f in {f["id"]: f for f in state.get("facts", [])}.values()]
    with st.expander(f"Evidence facts ({len(facts)})"):
        st.markdown(facts_markdown(sorted(facts, key=lambda f: int(f.id[1:]))))

    st.markdown("### Investigator decision")
    dk = f"replay_decision::{alert_id}::{rec['run_id']}"
    if st.session_state.get(dk):
        d = st.session_state[dk]
        st.success(f"Recorded: {d['decision']} · “{d['note']}” (logged to the audit trail, marked recorded run)")
    else:
        with st.form(f"replay_decision_{alert_id}", clear_on_submit=True):
            note = st.text_area("Note (required)", placeholder="Why? What did you check?")
            cols = st.columns(3)
            choice = None
            for c, (label, val) in zip(cols, DECISIONS.items(), strict=True):
                if c.form_submit_button(label, use_container_width=True, icon=DECISION_ICONS[val]):
                    choice = val
        if choice:
            if not note.strip():
                st.error("Please add a note: every decision needs a reason for the audit trail.")
            else:
                d = {"decision": choice, "note": note.strip()}
                audit.append(alert_id, "investigator", "decision",
                                  d | {"run_id": rec["run_id"], "recorded_run": True,
                                       "graph_status": state.get("status")},
                                  (state.get("alert_row") or {}).get("scorecard_version"))  # fmt: skip
                st.session_state[dk] = d
                st.rerun()
    with st.expander("Audit trail for this investigation"):
        evs = list(rec.get("audit", []))
        evs += [{"ts": str(e["ts"])[:19], "actor": e["actor"], "event": e["event"], "payload_json": e["payload_json"]}
                for e in audit_events(alert_id, audit)
                if '"recorded_run": true' in e["payload_json"] and f'"run_id": "{rec["run_id"]}"' in e["payload_json"]]  # fmt: skip
        if evs:
            st.dataframe(pl.DataFrame([{"ts": e["ts"], "actor": e["actor"], "event": e["event"],
                                        "payload": e["payload_json"][:200]} for e in evs]),
                         hide_index=True, use_container_width=True)  # fmt: skip
        else:
            st.caption("No events.")


def render_agent_tab(alert_id: str, cfg: dict[str, Any], model: str) -> None:
    mode = cfg.get("mode", "v1")
    p = peer_fact(alert_id) if mode == "v2" else None
    head = [f":blue-badge[mode {mode}]"]
    if p and "misalignment_pct" in p["values"]:
        group = p["text"].split(" (")[0].replace("Peer group ", "").replace("'", "")
        head.append(f":gray-badge[peer group {group}]")
        head.append(f":gray-badge[misalignment percentile {p['values']['misalignment_pct']}]")
    elif p:
        head.append(":gray-badge[peer: insufficient history]")
    st.markdown(" ".join(head))
    if mode != "v2":
        st.info(icon=":material/info:", body="The agent investigation is a v2 feature. Set `mode: v2` in config.yaml and rerun the app. "
                "The v1 tab is unaffected.")  # fmt: skip
        return
    st.caption("Agents plan and gather evidence through allowlisted read-only tools; the code validator is the "
               "final gate; the graph pauses for you before anything is decided.")  # fmt: skip

    rec = recordings().get(alert_id)
    down = llm_down_reason()
    if down:
        st.warning(f"LLM unavailable: {down}."
                   + (" Showing the recorded run." if rec else " No recorded run for this alert."))  # fmt: skip
    if rec:
        if down:
            return render_replay(rec, alert_id, "The LLM is unavailable, so this is the recorded run.")
        if st.toggle("Replay recorded run (no LLM calls)", key=f"replay_{alert_id}"):
            return render_replay(rec, alert_id, "Replay selected.")

    key = f"agent_thread::{alert_id}"
    if st.button("Run investigation", type="primary", key=f"run_{alert_id}", disabled=bool(down)):
        from src.agents.graph import snapshot, stream_investigation

        try:
            app, _ = get_app(model)
        except RuntimeError as e:  # e.g. no API key
            st.session_state["llm_unavailable"] = f"cannot start the Gemini client ({e})"
            st.rerun()
        with st.status("Investigating…", expanded=True) as box:
            for node, up in stream_investigation(app, alert_id):
                if node == "__thread__":
                    st.session_state[key] = up
                    continue
                box.write(_node_line(node, up if isinstance(up, dict) else {}))
            box.update(label="Investigation paused for your review", state="complete", expanded=False)
        state, _, _ = snapshot(app, st.session_state[key])
        if session_guard().tripped or state.get("status") == "unavailable":  # 429, or the API is down
            if not session_guard().tripped:
                st.session_state["llm_unavailable"] = f"the API call failed ({state.get('degrade_reason')})"
            if rec:
                st.rerun()  # switch to the recorded run

    thread_id = st.session_state.get(key)
    if not thread_id:
        st.info("Click **Run investigation** to start. The graph will pause for your decision.")
        return
    from src.agents.graph import snapshot

    app, deps = get_app(model)
    state, pending, nxt = snapshot(app, thread_id)
    st.caption(f"thread `{thread_id}`")
    with st.expander("Timeline: tool and LLM calls", expanded=True):
        _timeline(state)
    _typology_cards(state, deps.index.kb)
    st.markdown("### Agent narrative")
    _narrative(state, deps.llm.name)
    facts = [Fact(**f) for f in {f["id"]: f for f in state.get("facts", [])}.values()]
    with st.expander(f"Evidence facts ({len(facts)})"):
        st.markdown(facts_markdown(sorted(facts, key=lambda f: int(f.id[1:]))))

    st.markdown("### Investigator decision")
    if state.get("decision"):
        d = state["decision"]
        st.success(f"Recorded: {d['decision']} · “{d['note']}” (resumed graph, logged to the audit trail)")
    elif pending:
        with st.form(f"agent_decision_{thread_id}", clear_on_submit=True):
            note = st.text_area("Note (required)", placeholder="Why? What did you check?")
            cols = st.columns(3)
            choice = None
            for c, (label, val) in zip(cols, DECISIONS.items(), strict=True):
                if c.form_submit_button(label, use_container_width=True, icon=DECISION_ICONS[val]):
                    choice = val
        if choice:
            if not note.strip():
                st.error("Please add a note: every decision needs a reason for the audit trail.")
            else:
                from src.agents.graph import resume_investigation

                resume_investigation(app, thread_id, choice, note.strip())
                st.rerun()
    with st.expander("Audit trail for this investigation"):
        run_id = thread_id.split(":")[-1]
        evs = [e for e in audit_events(alert_id) if f'"run_id": "{run_id}"' in e["payload_json"]]
        if evs:
            st.dataframe(pl.DataFrame([{"ts": str(e["ts"])[:19], "actor": e["actor"], "event": e["event"],
                                        "payload": e["payload_json"][:200]} for e in evs]),
                         hide_index=True, use_container_width=True)  # fmt: skip
        else:
            st.caption("No events yet.")
