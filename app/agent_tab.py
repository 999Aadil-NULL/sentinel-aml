"""'Agent investigation' tab (V2_PLAN §5). Runs the LangGraph investigation until the human-review
interrupt, shows a live timeline, typology cards, the narrative with [F#]/[T#] chips and the validator
status, and resumes the paused graph from the decision buttons. The v1 tab is untouched.

Heavy resources (embedding + reranker models, Gemini client, compiled graph) load only when an
investigation is started, and are cached for the session.
"""

from __future__ import annotations

import json
from typing import Any

import polars as pl
import streamlit as st

from src.audit import AuditLog
from src.db import connect_ro, default_db_path
from src.evidence import Fact, build_evidence
from src.ui_support import facts_markdown, render_citations_v2, requirement_rows

STATUS = {
    "passed": ("green", "Passed validation"),
    "repaired": ("orange", "Repaired: passed after one retry"),
    "blocked": ("red", "Blocked: failed validation twice, showing facts only"),
    "unavailable": ("gray", "LLM unavailable, showing facts only"),
}
DECISIONS = {"Escalate": "escalate", "Close": "close", "Need more info": "need_info"}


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
def get_app(model: str):
    from src.agents.graph import Deps, build_graph, make_checkpointer
    from src.llm import GeminiLLM

    deps = Deps(db_path=default_db_path(), llm=GeminiLLM(model=model), index=get_index(), audit=AuditLog())
    return build_graph(deps, make_checkpointer()), deps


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


def _timeline(state: dict[str, Any]) -> None:
    tl = state.get("tool_log", [])
    if tl:
        st.markdown("**Tool calls** (allowlisted, read-only, scoped to this alert)")
        st.dataframe(pl.DataFrame([{
            "node": t.get("node"), "tool": t.get("tool"),
            "params": json.dumps({k: v for k, v in (t.get("params") or {}).items() if k not in ("account", "day")}),
            "rows": t.get("rows"), "facts": ",".join(t.get("fact_ids") or []),
            "latency s": t.get("latency_s"), "note": t.get("error") or t.get("skipped") or "",
        } for t in tl]), hide_index=True, use_container_width=True)  # fmt: skip
    ll = state.get("llm_log", [])
    if ll:
        st.markdown("**LLM calls**")
        st.dataframe(pl.DataFrame([{k: r.get(k) for k in ("node", "model", "latency_s", "input_tokens", "output_tokens")}
                                   for r in ll]), hide_index=True, use_container_width=True)  # fmt: skip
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
                    st.markdown(f"{'✅' if r['ok'] else '❌'} `{r['requirement']}` · {r['value']}")
            else:
                for p in h.get("problems", []):
                    st.markdown(f"❌ {p}")


def _narrative(state: dict[str, Any], model: str) -> None:
    status = state.get("status")
    color, label = STATUS.get(status, ("gray", str(status)))
    badges = [f":{color}-badge[{label}]", f":violet-badge[model: {model}]"]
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
            cites = " ".join(f":blue-background[{i}]" for i in rf["fact_ids"])
            st.markdown(f"- {render_citations_v2(rf['text'])} {cites}")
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
        st.info("The agent investigation is a v2 feature. Set `mode: v2` in config.yaml and rerun the app. "
                "The v1 tab is unaffected.")  # fmt: skip
        return
    st.caption("Agents plan and gather evidence through allowlisted read-only tools; the code validator is the "
               "final gate; the graph pauses for you before anything is decided.")  # fmt: skip

    key = f"agent_thread::{alert_id}"
    if st.button("Run investigation", type="primary", key=f"run_{alert_id}"):
        from src.agents.graph import stream_investigation

        try:
            app, _ = get_app(model)
        except RuntimeError as e:
            st.error(f"Cannot start the agents: {e}")
            return
        with st.status("Investigating…", expanded=True) as box:
            for node, up in stream_investigation(app, alert_id):
                if node == "__thread__":
                    st.session_state[key] = up
                    continue
                box.write(_node_line(node, up if isinstance(up, dict) else {}))
            box.update(label="Investigation paused for your review", state="complete", expanded=False)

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
                if c.form_submit_button(label, use_container_width=True):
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
        evs = [e for e in AuditLog().events(alert_id) if f'"run_id": "{run_id}"' in e["payload_json"]]
        if evs:
            st.dataframe(pl.DataFrame([{"ts": str(e["ts"])[:19], "actor": e["actor"], "event": e["event"],
                                        "payload": e["payload_json"][:200]} for e in evs]),
                         hide_index=True, use_container_width=True)  # fmt: skip
        else:
            st.caption("No events yet.")
