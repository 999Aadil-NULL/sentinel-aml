"""Building blocks of the Alert page: the explanation-first screen (UI plan rounds 1 and 2).

Rendering only: plain-language wording lives in app/labels.py (pure, unit-tested), styles in app/theme.py, data in
app/data.py. Nothing here calls the LLM on page load: the AI runs only from a button.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

import streamlit as st

from app.agent_tab import get_kb, peer_fact, recordings, revalidate
from app.data import audit_events
from app.labels import (
    STATUS_TEXT,
    chip,
    citations_html,
    cited,
    day_label,
    evidence_sentence,
    pattern_status,
    peer_group,
    peer_wording,
    rank_lines,
    reason_cards,
    requirement_sentence,
    risk_band,
)
from src.audit import AuditLog
from src.evidence import Fact
from src.ui_support import facts_markdown, flow_figure


def _md(s: str) -> None:
    st.markdown(s, unsafe_allow_html=True)


def _esc(s: Any) -> str:
    return html.escape(str(s)).replace("$", "&#36;")  # no LaTeX from dollar amounts


def _pill(text: str, cls: str = "") -> str:
    return f'<span class="sa-pill {cls}">{_esc(text)}</span>'


def vtag(version: str, what: str) -> str:
    """'v1 · scorecard' / 'v2 · peer model': which part of the system a block on the screen comes from."""
    return f'<span class="sa-v sa-{version}">{version} · {_esc(what)}</span>'


# ---------- header ----------
def header(ev: Any, demo_label: str | None, decision: str | None) -> None:
    """'Alert · account 1_8001275E0 · 9 Sep 2022 [Needs your review] [Demo 1]', id caption below, the human-decides
    pill on the right."""
    a = ev.alert
    chips = _pill(f"Decided: {decision}", "sa-pill-ok") if decision else _pill("Needs your review", "sa-pill-review")
    if demo_label:
        chips += _pill(demo_label.split(" · ")[0], "sa-pill-navy")
    _md(f'<div class="sa-top"><div class="sa-title">Alert · account {_esc(a["account_id"])} · {day_label(a["day"])}'
        f' &nbsp;{chips}</div><div class="sa-you">AI suggests, <b>you decide</b></div></div>'
        f'<div class="sa-code">{_esc(a["alert_id"])} · scorecard {_esc(a["scorecard_version"])}</div>')  # fmt: skip


# ---------- risk + why ----------
def risk_card(score: float, rank_risk: int, rank_amount: int, n: int) -> None:
    key, band = risk_band(score)
    by_risk, by_amount, note = rank_lines(rank_risk, rank_amount, n)
    _md(f'<div class="sa-label">How risky{vtag("v1", "scorecard")}</div>')
    with st.container(border=True, key="card_risk"):
        _md(f'<span class="sa-score">{score:g}<small> / 100</small></span><br>'
            f'<span class="sa-band sa-band-{key}">{band}</span>'
            f'<div class="sa-body sa-sub"><b>{by_risk}</b><br>{by_amount}</div>'
            + (f'<div class="sa-insight">{_esc(note)}</div>' if note else ""))  # fmt: skip


def reason_cards_row(ev: Any) -> None:
    """One content-height card per fired rule; leftover reasons on the 'Also:' line under the cards."""
    a = ev.alert
    cards, also = reason_cards(a["rules_fired"], a["reasons"], ev.facts)
    _md(f'<div class="sa-label">Why it was flagged{vtag("v1", "scorecard rules")}</div>')
    cols = st.columns(max(len(cards), 1))
    for i, (c, card) in enumerate(zip(cols, cards, strict=False)):
        with c.container(border=True, key=f"card_reason_{i}"):
            foot = " ".join(chip(f) for f in card["fact_ids"])
            if card["rule"]:
                foot += f' <span class="sa-code">{card["rule"]}</span>'
            _md(f'<div class="sa-h">{_esc(card["title"])}</div><div class="sa-body">{_esc(card["body"])}</div>'
                f'<div style="margin-top:8px">{foot}</div>')  # fmt: skip
    if also:
        _md('<div class="sa-muted"><b>Also:</b> ' + " · ".join(_esc(x) for x in also) + "</div>")


# ---------- second opinions ----------
def _opinion(key: str, label: str, status: str, headline: str, sentence: str = "", details: str = "",
             footer: str = "") -> None:  # fmt: skip
    """Same structure for all three cards: label, [status chip] headline, sentence, details, footer."""
    with st.container(border=True, key=key):
        _md(f'<div class="sa-label">{_esc(label)}</div>'
            f'<div class="sa-h">{status} {_esc(headline)}</div>'
            + (f'<div class="sa-body">{sentence}</div>' if sentence else "")
            + (f'<div style="margin-top:8px">{details}</div>' if details else "")
            + (f'<div class="sa-small" style="margin-top:12px">{footer}</div>' if footer else ""))  # fmt: skip


def peer_card(alert_id: str) -> None:
    """Peer comparison from fact F7 (unsupervised peer groups, no LLM). Honest wording; percentile always shown."""
    try:
        p = peer_fact(alert_id)
    except Exception:  # noqa: BLE001  (an evidence DB built without the peers table)
        p = None
    if p is None:
        _opinion("eq_peer", "Peer comparison", _pill("n/a"), "Not available",
                 "The evidence database has no peer groups.")  # fmt: skip
        return
    pct = p["values"].get("misalignment_pct")
    code, name = peer_group(p["text"])
    status = _pill(f"{pct:g}th percentile", "sa-pill-risk" if pct >= 90 else "") if pct is not None else _pill("n/a")
    _opinion("eq_peer", "Peer comparison", status, peer_wording(pct),
             f"More unusual than {pct:g}% of similar accounts." if pct is not None else "",
             f'<div class="sa-muted">Peer group: “{_esc(name)}”</div>' if name else "",
             f'{chip("F7")} &nbsp;peer group {code or ""} · unsupervised peer model')  # fmt: skip


def _requirements(t: Any, facts: list[Fact], avail: set[str]) -> str:
    """Each evidence requirement of a typology as a readable sentence; the raw expression is the tooltip."""
    from src.typology.check import OPS

    vals = {f.id: f.values for f in facts}
    lines = []
    for e in t.requires_evidence:
        ok = e in avail
        lines.append((ok, evidence_sentence(e), f"needs {e} evidence"))
    for r in t.evidence_requirements:
        v = vals.get(r.fact, {}).get(r.value)
        ok = v is not None and OPS[r.op](float(v), r.threshold)
        raw = f"{r.fact}.{r.value} {r.op} {r.threshold:g} · value {v if v is not None else 'not in facts'}"
        lines.append((ok, requirement_sentence(r.value, r.op, r.threshold, v), raw))
    return "".join(
        f'<div class="sa-body" title="{_esc(raw)}"><span class="{"sa-ok" if ok else "sa-small"}">'
        f'{"✓" if ok else "✗"}</span> {_esc(text)}</div>'
        for ok, text, raw in lines
    )


def pattern_card(rec: dict[str, Any]) -> None:
    """The typology the recorded run claimed, its evidence requirements checked by code (not the LLM)."""
    state, kb = rec["state"], get_kb()
    hits = state.get("typology_hits") or []
    chosen = ((state.get("draft") or {}).get("narrative") or {}).get("typology_id") or \
        (state.get("typology_choice") or {}).get("typology_id")  # fmt: skip
    facts = [Fact(**f) for f in {f["id"]: f for f in state.get("facts", [])}.values()]
    avail = {"two_hop_flow"} if any(f.id == "F9" for f in facts) else set()
    top = next((h for h in hits if h["id"] == chosen), hits[0] if hits else None)
    if top is None:
        _opinion("eq_pattern", "Pattern check", _pill("none"), "No pattern retrieved")
        return
    cls, word = pattern_status(top, chosen)
    supported = cls == "sa-ok"
    status = _pill("✓ Supported", "sa-pill-ok") if supported else _pill(word.replace(" ❌", "").capitalize())
    t = kb.get(top["id"])
    details = _requirements(t, facts, avail) if t is not None else ""
    others = [h for h in hits if h is not top]
    possible = [h["name"] for h in others if h.get("may_claim")]
    missing = [h["name"] for h in others if not h.get("may_claim")]
    if possible:
        details += f'<div class="sa-muted" style="margin-top:8px">Also possible, not chosen: {_esc(", ".join(possible))}</div>'
    if missing:
        details += f'<div class="sa-muted" style="margin-top:4px">Not claimed (evidence missing): {_esc(", ".join(missing))}</div>'
    _opinion("eq_pattern", "Pattern check", status, top["name"],
             "Its evidence requirements hold in the facts." if supported else "", details,
             f'{chip(top["id"])} &nbsp;typology library · hover a line for the rule')  # fmt: skip


@st.cache_data(show_spinner=False)
def recheck(alert_id: str) -> list[str] | None:
    """Code validator re-run on the recorded narrative (no LLM); cached per alert, the recording is static."""
    return revalidate(recordings()[alert_id]["state"], get_kb())


def agent_card(rec: dict[str, Any]) -> None:
    """The follow-up agent's recorded run: validator status, re-checked now by code, and its tool/LLM counts."""
    state = rec["state"]
    st_ = state.get("status")
    errs = recheck(rec["alert_id"])
    if st_ == "passed" and not errs:
        status, headline = _pill("✓ Verified", "sa-pill-ok"), "Draft checked by code"
    elif st_ == "repaired" and not errs:
        status, headline = _pill("Repaired", "sa-pill-warn"), "Fixed after one retry, now checked"
    else:
        status, headline = _pill("Blocked"), "Showing facts only"
    sentence = ("No narrative to re-check." if errs is None else
                f"{len(errs)} problem(s) found on re-check." if errs else
                "0 unsupported numbers or citations, re-checked now.")  # fmt: skip
    n_tools, n_llm = len(state.get("tool_log", [])), len(state.get("llm_log", []))
    _opinion("eq_agent", "Follow-up agent", status, headline, sentence,
             f'<div class="sa-muted">{n_tools} evidence lookups · {n_llm} AI calls</div>',
             f"Recorded run · {day_label(rec['recorded_at'][:10])} · {_esc(rec['model'])}")  # fmt: skip


def agent_fallback_card(alert_id: str, mode: str) -> None:
    """No recorded run for this alert: offer the live agent, never start it on page load."""
    with st.container(border=True, key="eq_agent"):
        _md(f'<div class="sa-label">Follow-up agent</div><div class="sa-h">{_pill("Not run")} For this alert</div>')
        if mode != "v2":
            _md('<div class="sa-muted">The agent is a v2 feature: set <code>mode: v2</code> in config.yaml '
                "and restart.</div>")  # fmt: skip
            return
        _md('<div class="sa-body">Gathers more evidence and checks pattern claims. Uses the AI only when '
            "you click.</div>")  # fmt: skip
        if st.button("Run investigation", key=f"open_agent_{alert_id}", icon=":material/arrow_forward:"):
            st.session_state["open_agent"] = alert_id  # opens the original agent tab under Detailed views
            st.rerun()


def second_opinions(alert_id: str, mode: str) -> dict[str, Any] | None:
    """Peer card always; pattern + agent cards from the recorded run, or the fallback card. Returns the recording."""
    rec = recordings().get(alert_id)
    _md(f'<div class="sa-label">Second opinions{vtag("v2", "peer model · pattern check · follow-up agent")}</div>')
    with st.container(key="eqrow_ops"):
        if rec:
            c1, c2, c3 = st.columns(3)
            with c1:
                peer_card(alert_id)
            with c2:
                pattern_card(rec)
            with c3:
                agent_card(rec)
        else:
            c1, c2 = st.columns(2)
            with c1:
                peer_card(alert_id)
            with c2:
                agent_fallback_card(alert_id, mode)
    return rec


# ---------- narrative ----------
_PILL = {"green": "sa-pill-ok", "orange": "sa-pill-warn", "red": "", "gray": ""}


def _ul(items: list[str]) -> str:
    return '<ul class="sa-ul">' + "".join(f"<li>{x}</li>" for x in items) + "</ul>"


def narrative_block(n: dict[str, Any] | None, *, status: str, model: str, source: str, typology: str | None,
                    errors: list[str], on_draft: Callable[[], None] | None = None, tag: str = "",
                    key: str = "card_narrative") -> None:  # fmt: skip
    """The draft narrative: status chips under the title, a readable measure, fact/typology chips inline."""
    color, text = STATUS_TEXT.get(status, ("gray", "No draft yet"))
    with st.container(border=True, key=key):
        _md(f'<div class="sa-label">Draft narrative{tag}</div><div>'
            + _pill(("✓ " if color == "green" else "") + text, _PILL[color])
            + _pill(f"model: {model}") + _pill(source) + "</div>")  # fmt: skip
        if not n:
            _md('<div class="sa-body">No draft yet. The evidence below is always available.</div>')
            if on_draft is not None and st.button("Draft narrative", key=f"{key}_draft", type="primary"):
                on_draft()
                st.rerun()
        else:
            body = ""
            if typology:
                body += f'<div class="sa-body"><b>Pattern named:</b> {typology}</div>'
            body += f'<div class="sa-body" style="margin-top:8px">{citations_html(n["summary"])}</div>'
            flags = []
            for rf in n.get("red_flags", []):
                extra = [i for i in dict.fromkeys(rf.get("fact_ids") or []) if i not in cited(rf["text"])]
                flags.append(citations_html(rf["text"]) + "".join(" " + chip(i) for i in extra))
            body += '<div class="sa-h sa-sub">Red flags</div>' + _ul(flags)
            body += ('<div class="sa-h sa-sub">Missing information</div>'
                     + _ul([citations_html(t) for t in n.get("missing_information", [])])
                     + '<div class="sa-h sa-sub">Suggested next steps</div>'
                     + _ul([citations_html(t) for t in n.get("next_steps", [])]))  # fmt: skip
            _md(f'<div class="sa-measure">{body}</div>')
        if errors:
            with st.expander(f"Validator findings ({len(errors)})", key=f"{key}_findings"):
                st.markdown("\n".join(f"- {e}" for e in errors))


# ---------- evidence + audit ----------
def evidence_drawer(ev: Any, alert_id: str) -> None:
    c1, c2 = st.columns([2.2, 1], gap="medium")
    with c1, st.expander(f"Evidence ({len(ev.facts)} facts) and money flow", icon=":material/info:"):
        f1, f2 = st.columns([1.3, 1])
        with f1:
            st.caption("Fixed, read-only queries. The narrative may only cite these.")
            st.markdown(facts_markdown(ev.facts))
        with f2:
            if ev.edges:
                st.pyplot(flow_figure(ev.edges, ev.alert["account_id"]), use_container_width=True)
                st.caption(f"{len(ev.edges)} largest counterparty flows, yesterday + today. Blue in, orange out.")
            else:
                st.info("No counterparty flows (self-transfers only).")
    with c2, st.expander("Audit trail"):
        evs = audit_events(alert_id)
        if evs:
            st.markdown("\n".join(f"- `{str(e['ts'])[:16]}` **{e['actor']}** · {e['event']}" for e in evs[-12:]))
        else:
            st.caption("No events yet.")


# ---------- decision ----------
DECISIONS = {"Escalate": "escalate", "Close": "close", "Need more info": "need_info"}


def decision_bar(alert_id: str, scorecard_version: str) -> None:
    """Same behaviour as the v1 decision form: a note is required and every decision goes to the audit log."""
    flash = st.session_state.pop(f"unified_flash::{alert_id}", None)
    with st.container(key="decision_bar"):
        with st.form(f"unified_decision_{alert_id}", clear_on_submit=True, border=False):
            c0, c1, *cb = st.columns([1.1, 3.2, 1, 1, 1.2], vertical_alignment="center")
            c0.markdown('<div class="sa-h" style="margin:0">You decide</div>'
                        '<div class="sa-small">Every decision is logged.</div>', unsafe_allow_html=True)  # fmt: skip
            note = c1.text_input("Note (required)", placeholder="Note (required): why? what did you check?",
                                 label_visibility="collapsed")  # fmt: skip
            choice = None
            for c, (label, val) in zip(cb, DECISIONS.items(), strict=True):
                if c.form_submit_button(label, use_container_width=True,
                                        type="primary" if val == "escalate" else "secondary"):  # fmt: skip
                    choice = val
        if flash:
            st.success(flash)
        if choice:
            if not note.strip():
                st.error("Please add a note: every decision needs a reason for the audit trail.")
            else:
                AuditLog().append(alert_id, "investigator", "decision", {"decision": choice, "note": note.strip()},
                                  scorecard_version)  # fmt: skip
                st.session_state[f"unified_flash::{alert_id}"] = f"Recorded: {choice}. Logged to the audit trail."
                st.rerun()


def _agent_narrative(rec: dict[str, Any], alert_id: str) -> None:
    """v2: the follow-up agent's recorded draft, re-checked by the validator on every load."""
    state = rec["state"]
    nar = state["draft"]["narrative"]
    t = get_kb().get(nar.get("typology_id"))
    typ = f"{_esc(t.name)} {chip(t.id)}" if t else _esc(nar.get("typology_id"))
    errs = recheck(alert_id) or []
    narrative_block(nar, status=state.get("status", "passed") if not errs else "blocked", model=rec["model"],
                    source="recorded run", typology=typ, errors=errs, tag=vtag("v2", "follow-up agent"))  # fmt: skip


def _v1_narrative(ev: Any, model: str, v1_narrative: Callable[..., tuple[dict | None, bool]], key: str) -> None:
    """v1: the narrative drafter's cached result, or a Draft button (the LLM runs only on click)."""
    res, cached = v1_narrative(ev, model)
    nar = (res or {}).get("narrative")
    typ = _esc(nar["possible_typology"]) + ' <span class="sa-muted">(hypothesis)</span>' if nar else None
    narrative_block(nar, status=(res or {}).get("status", "none") if res else "none",
                    model=(res or {}).get("model", model), source="cached" if cached else "drafted now",
                    typology=typ, errors=(res or {}).get("first_try_errors") or (res or {}).get("errors") or [],
                    on_draft=None if res else (lambda: v1_narrative(ev, model, draft=True)),
                    tag=vtag("v1", "narrative drafter"), key=key)  # fmt: skip


# ---------- the explanation-first screen ----------
def render_unified(ev: Any, *, rank_risk: int, rank_amount: int, n: int, demo_label: str | None,
                   decision: str | None, mode: str, model: str,
                   v1_narrative: Callable[..., tuple[dict | None, bool]]) -> None:  # fmt: skip
    """Header, risk + why, second opinions, narrative, evidence. The page adds the decision bar last."""
    a = ev.alert
    header(ev, demo_label, decision)
    c_risk, c_why = st.columns([1, 2.6], gap="medium")
    with c_risk:
        risk_card(float(a["score"]), rank_risk, rank_amount, n)
    with c_why:
        reason_cards_row(ev)
    rec = second_opinions(a["alert_id"], mode)

    if rec and (rec["state"].get("draft") or {}).get("narrative"):  # demo alerts: the agent's run and the v1 draft
        t2, t1 = st.tabs(["Follow-up agent narrative (v2)", "Narrative drafter (v1)"])
        with t2:
            _agent_narrative(rec, a["alert_id"])
        with t1:
            _v1_narrative(ev, model, v1_narrative, key="card_narrative_v1")
    else:
        _v1_narrative(ev, model, v1_narrative, key="card_narrative")
    evidence_drawer(ev, a["alert_id"])
