"""Building blocks of the unified alert screen (UI plan: SentinelAML_UI_Path.md).

Rendering only: the plain-language text rules live in app/labels.py (pure, unit-tested), the data comes from
the existing read-only helpers. Nothing here calls the LLM on page load.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from typing import Any

import streamlit as st

from app.agent_tab import get_kb, peer_fact, recordings, revalidate
from app.data import audit_events
from app.labels import (
    AGENT_STATUS,
    STATUS_TEXT,
    chip,
    citations_html,
    cited,
    day_label,
    pattern_status,
    peer_group,
    peer_wording,
    rank_lines,
    reason_cards,
    risk_band,
)
from src.audit import AuditLog
from src.evidence import Fact
from src.ui_support import facts_markdown, flow_figure, requirement_rows

NAVY = "#0F2F5D"

_CSS = f"""<style>
.block-container {{padding-top: 2.2rem; padding-bottom: 3rem;}}
[data-testid="stVerticalBlockBorderWrapper"] {{border-radius: 12px;}}
[data-testid="stLayoutWrapper"]:has(> .st-key-queue_panel) {{position: sticky; top: 3.5rem; z-index: 2;}}
.stMarkdown table {{width: 100%; font-size: 0.92rem;}}
.stMarkdown li {{margin-bottom: 0.15rem;}}
.stMarkdown li p {{margin-bottom: 0;}}
.st-key-alert_header h3 {{font-family: "Source Code Pro", monospace; font-size: 1.35rem; padding-bottom: 0.2rem;}}
[data-testid="stMetricValue"] {{font-size: 1.9rem;}}

/* unified screen */
.sa-score {{font-size: 64px; font-weight: 700; line-height: 1; color: {NAVY};}}
.sa-score small {{font-size: 24px; font-weight: 500; color: #6B6B6B;}}
.sa-chip {{background: #E8EEF7; color: {NAVY}; border-radius: 6px; padding: 0 6px; font-size: 0.85em;
          font-family: "Source Code Pro", monospace; white-space: nowrap;}}
.sa-chip-t {{background: #EFE8F7; color: #4A2A7A;}}
.sa-code {{color: #8A8A8A; font-size: 0.8em; font-family: "Source Code Pro", monospace;}}
.sa-muted {{color: #6B6B6B; font-size: 1rem;}}
.sa-h {{color: {NAVY}; font-weight: 700; font-size: 1.15rem; margin: 0 0 0.25rem 0; line-height: 1.3;}}
.sa-label {{color: #6B6B6B; font-size: 0.78rem; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
           margin: 0 0 0.35rem 0;}}
.sa-body {{font-size: 1rem; line-height: 1.45;}}
.sa-band {{display: inline-block; font-weight: 700; font-size: 1.05rem; padding: 2px 10px; border-radius: 999px;
          margin-top: 0.5rem;}}
.sa-band-veryhigh {{background: #C0392B; color: #fff;}}
.sa-band-high {{background: #F6D5D1; color: #8E2A20;}}
.sa-band-medium {{background: #F3E6D0; color: #7A5212;}}
.sa-band-low {{background: #E9E6E0; color: #4A4A4A;}}
.sa-pill {{display: inline-block; font-size: 0.85rem; font-weight: 600; padding: 2px 10px; border-radius: 999px;
          margin-left: 6px; vertical-align: middle;}}
.sa-pill-review {{background: #FBE3C8; color: #7A4A0A;}}
.sa-pill-done {{background: #D9EFDF; color: #1D5E33;}}
.sa-pill-demo {{background: #E8EEF7; color: {NAVY};}}
.sa-pill-risk {{background: #F6D5D1; color: #8E2A20;}}
.sa-ok {{color: #1E7B3C; font-weight: 600;}}
.sa-warn {{color: #A8650B; font-weight: 600;}}
.sa-bad {{color: #B03020; font-weight: 600;}}
.sa-title {{font-size: 1.7rem; font-weight: 700; color: {NAVY}; line-height: 1.25;}}
.sa-title .sa-brand {{color: #C0392B;}}
.sa-req {{font-size: 1rem; margin: 0.1rem 0;}}
.sa-sub {{margin-top: 0.7rem;}}
.sa-top {{display: flex; justify-content: space-between; align-items: center; gap: 1rem;}}
.sa-you {{font-size: 1.05rem; color: {NAVY}; background: #F3EEE6; border: 1px solid #E2D9CB; border-radius: 999px;
         padding: 4px 14px; white-space: nowrap;}}
/* cards in one row share a height */
[class*="st-key-eqrow"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] {{height: 100%;}}
[class*="st-key-eqrow"] [data-testid="stLayoutWrapper"]:has(> [class*="st-key-eq_"]),
[class*="st-key-eqrow"] [data-testid="stLayoutWrapper"]:has(> [data-testid="stHorizontalBlock"]) {{flex: 1 1 auto;}}
[class*="st-key-eqrow"] [data-testid="stLayoutWrapper"] > [data-testid="stHorizontalBlock"] {{flex: 1 1 auto;}}
[class*="st-key-eq_"] {{height: 100%;}}
.st-key-eq_risk .stMarkdown {{padding-bottom: 0.5rem;}}
</style>"""

_PRESENT_CSS = """<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], header[data-testid="stHeader"] {display: none;}
.block-container {padding-top: 1.2rem; padding-bottom: 1rem; max-width: 100%; padding-left: 2.5rem; padding-right: 2.5rem;}
</style>"""


def inject_css(present: bool = False) -> None:
    """Card radius, the big score number, fact chips and text styles; presentation mode hides the chrome."""
    st.html(_CSS + (_PRESENT_CSS if present else ""))


# ---------- row 1: header ----------
def header(ev: Any, demo_label: str | None, decision: str | None) -> None:
    """'SentinelAML · Alert for account … · 9 Sep 2022  [Needs your review] [Demo 1]'; full alert id as a caption."""
    a = ev.alert
    pills = (f'<span class="sa-pill sa-pill-done">Decided: {html.escape(decision)}</span>' if decision
             else '<span class="sa-pill sa-pill-review">Needs your review</span>')  # fmt: skip
    if demo_label:
        pills += f'<span class="sa-pill sa-pill-demo">{html.escape(demo_label.split(" · ")[0])}</span>'
    st.markdown(
        '<div class="sa-top"><div class="sa-title"><span class="sa-brand">SentinelAML</span> · Alert for account '
        f'{html.escape(a["account_id"])} · {day_label(a["day"])} {pills}</div>'
        '<div class="sa-you">AI suggests, <b>you decide</b></div></div>'
        f'<div class="sa-code">alert id {html.escape(a["alert_id"])} · scorecard {html.escape(a["scorecard_version"])}'
        "</div>",
        unsafe_allow_html=True,
    )


# ---------- row 2: risk + why ----------
def risk_card(score: float, rank_risk: int, rank_amount: int, n: int) -> None:
    key, band = risk_band(score)
    by_risk, by_amount, note = rank_lines(rank_risk, rank_amount, n)
    st.markdown('<div class="sa-label">How risky</div>', unsafe_allow_html=True)
    with st.container(border=True, key="eq_risk"):
        st.markdown(
            f'<div class="sa-score">{score:g}<small> / 100</small></div>'
            f'<span class="sa-band sa-band-{key}">{band}</span>'
            f'<div class="sa-body" style="margin-top:0.9rem"><b>{by_risk}</b><br>{by_amount}</div>'
            + (f'<div class="sa-muted" style="margin-top:0.3rem">{html.escape(note)}</div>' if note else ""),
            unsafe_allow_html=True,
        )  # fmt: skip


def reason_cards_row(ev: Any) -> None:
    a = ev.alert
    cards, also = reason_cards(a["rules_fired"], a["reasons"], ev.facts)
    st.markdown('<div class="sa-label">Why it was flagged</div>', unsafe_allow_html=True)
    cols = st.columns(max(len(cards), 1))
    for i, (c, card) in enumerate(zip(cols, cards, strict=False)):
        with c.container(border=True, key=f"eq_reason_{i}"):
            foot = " ".join(chip(i) for i in card["fact_ids"])
            if card["rule"]:
                foot += f' <span class="sa-code">{card["rule"]}</span>'
            st.markdown(
                f'<div class="sa-h">{html.escape(card["title"])}</div>'
                f'<div class="sa-body">{html.escape(card["body"]).replace("$", "&#36;")}</div>'
                f'<div style="margin-top:0.6rem">{foot}</div>',
                unsafe_allow_html=True,
            )
    if also:
        st.markdown(
            '<div class="sa-muted" style="margin-top:0.2rem"><b>Also:</b> '
            + " · ".join(html.escape(x).replace("$", "&#36;") for x in also) + "</div>",
            unsafe_allow_html=True,
        )  # fmt: skip


# ---------- the unified screen ----------
def render_unified(ev: Any, *, rank_risk: int, rank_amount: int, n: int, demo_label: str | None,
                   decision: str | None, mode: str, model: str,
                   v1_narrative: Callable[..., tuple[dict | None, bool]]) -> None:  # fmt: skip
    """One explanation-first screen: header, risk + why, second opinions, narrative, evidence, decision."""
    a = ev.alert
    header(ev, demo_label, decision)
    with st.container(key="eqrow_top"):
        c_risk, c_why = st.columns([1, 2.6], gap="medium")
        with c_risk:
            risk_card(float(a["score"]), rank_risk, rank_amount, n)
        with c_why:
            reason_cards_row(ev)
    rec = second_opinions(a["alert_id"], mode)

    if rec and (rec["state"].get("draft") or {}).get("narrative"):  # the agent's recorded, re-checked draft
        state = rec["state"]
        nar = state["draft"]["narrative"]
        t = get_kb().get(nar.get("typology_id"))
        typ = (f'{html.escape(t.name)} {chip(t.id)}' if t else html.escape(str(nar.get("typology_id"))))
        errs = recheck(a["alert_id"]) or []
        narrative_block(nar, status=state.get("status", "passed") if not errs else "blocked", model=rec["model"],
                        source="recorded run", typology=typ, errors=errs)  # fmt: skip
    else:  # v1 drafter: cached result, or a button (the LLM runs only on click)
        res, cached = v1_narrative(ev, model)
        nar = (res or {}).get("narrative")
        typ = html.escape(nar["possible_typology"]) + ' <span class="sa-muted">(hypothesis)</span>' if nar else None
        narrative_block(nar, status=(res or {}).get("status", "unavailable") if res else "none",
                        model=(res or {}).get("model", model), source="cached" if cached else "drafted now",
                        typology=typ, errors=(res or {}).get("first_try_errors") or (res or {}).get("errors") or [],
                        on_draft=None if res else (lambda: v1_narrative(ev, model, draft=True)))  # fmt: skip
    evidence_drawer(ev, a["alert_id"])
    decision_bar(a["alert_id"], a["scorecard_version"])


# ---------- row 3: second opinions (v2) ----------
def _card(title: str, body_html: str, key: str | None = None) -> None:
    with st.container(border=True, key=key):
        st.markdown(f'<div class="sa-label">{html.escape(title)}</div>{body_html}', unsafe_allow_html=True)


def peer_card(alert_id: str) -> None:
    """Peer comparison from fact F7 (unsupervised peer groups, no LLM). Honest wording, percentile always shown."""
    try:
        p = peer_fact(alert_id)
    except Exception:  # noqa: BLE001  (an evidence DB built without the peers table)
        p = None
    if p is None:
        _card("Peer comparison", '<div class="sa-h">Not available</div>'
              '<div class="sa-muted">The evidence database has no peer groups (run python -m src.peers).</div>')  # fmt: skip
        return
    pct = p["values"].get("misalignment_pct")
    code, name = peer_group(p["text"])
    body = f'<div class="sa-h">{peer_wording(pct)}</div>'
    if pct is not None:
        body += f'<div class="sa-body">More unusual than {pct:g}% of similar accounts</div>'
    if name:
        body += f'<div class="sa-muted" style="margin-top:0.3rem">Peer group: “{html.escape(name)}”</div>'
    body += (f'<div style="margin-top:0.5rem">{chip("F7")} <span class="sa-code">{code or ""} · '
             "misalignment percentile · GMM peer model</span></div>")  # fmt: skip
    _card("Peer comparison", body, key="eq_peer")


def pattern_card(rec: dict[str, Any]) -> None:
    """Typologies retrieved for the recorded run; the claimed one with its evidence checks (code, not the LLM)."""
    state, kb = rec["state"], get_kb()
    hits = state.get("typology_hits") or []
    chosen = ((state.get("draft") or {}).get("narrative") or {}).get("typology_id") or \
        (state.get("typology_choice") or {}).get("typology_id")  # fmt: skip
    facts = [Fact(**f) for f in {f["id"]: f for f in state.get("facts", [])}.values()]
    avail = {"two_hop_flow"} if any(f.id == "F9" for f in facts) else set()
    top = next((h for h in hits if h["id"] == chosen), hits[0] if hits else None)
    if top is None:
        _card("Pattern check", '<div class="sa-h">No pattern retrieved</div>')
        return
    cls, word = pattern_status(top, chosen)
    body = f'<div class="sa-h">{html.escape(top["name"])}: <span class="{cls}">{word}</span></div>'
    t = kb.get(top["id"])
    if t is not None:
        for r in requirement_rows(t, facts, avail):
            fid = r["requirement"].split(".")[0] if r["requirement"].startswith("F") else None
            mark = "✅" if r["ok"] else "❌"
            label = chip(fid) if fid else '<span class="sa-muted">two-hop flow</span>'
            body += (f'<div class="sa-req">{mark} needs {label} <span class="sa-code">'
                     f'{html.escape(r["requirement"])} · is {html.escape(str(r["value"]))}</span></div>')  # fmt: skip
    for h in hits:
        if h is top:
            continue
        c, w = pattern_status(h, chosen)
        body += f'<div class="sa-req">{html.escape(h["name"])}: <span class="{c}">{w}</span></div>'
    body += f'<div style="margin-top:0.4rem">{chip(top["id"])} <span class="sa-code">typology library</span></div>'
    _card("Pattern check", body, key="eq_pattern")


@st.cache_data(show_spinner=False)
def recheck(alert_id: str) -> list[str] | None:
    """Code validator re-run on the recorded narrative (no LLM); cached per alert, the recording is static."""
    return revalidate(recordings()[alert_id]["state"], get_kb())


def agent_card(rec: dict[str, Any]) -> None:
    """The follow-up agent's recorded run: validator status, re-checked now by code, and its tool/LLM counts."""
    state = rec["state"]
    cls, word = AGENT_STATUS.get(state.get("status"), ("sa-muted", str(state.get("status"))))
    errs = recheck(rec["alert_id"])
    if errs is None:
        check = '<div class="sa-muted">No narrative to re-check</div>'
    elif errs:
        check = f'<div class="sa-bad">Re-check now: {len(errs)} problem(s) found</div>'
    else:
        check = '<div class="sa-body">0 unsupported numbers or citations (re-checked now)</div>'
    n_tools, n_llm = len(state.get("tool_log", [])), len(state.get("llm_log", []))
    body = (f'<div class="sa-h"><span class="{cls}">{word}</span></div>{check}'
            f'<div class="sa-body" style="margin-top:0.3rem">{n_tools} evidence lookups · {n_llm} AI calls</div>'
            f'<div style="margin-top:0.5rem"><span class="sa-code">recorded run · {html.escape(rec["recorded_at"])} · '
            f'{html.escape(rec["model"])}</span></div>')  # fmt: skip
    _card("Follow-up agent", body, key="eq_agent")


def agent_fallback_card(alert_id: str, mode: str) -> None:
    """No recorded run for this alert: offer the live agent, never start it on page load."""
    with st.container(border=True, key="eq_agent"):
        st.markdown('<div class="sa-label">Follow-up agent</div><div class="sa-h">Not run for this alert</div>',
                    unsafe_allow_html=True)  # fmt: skip
        if mode != "v2":
            st.markdown('<div class="sa-muted">The agent is a v2 feature: set <code>mode: v2</code> in config.yaml '
                        "and restart.</div>", unsafe_allow_html=True)  # fmt: skip
            return
        st.markdown('<div class="sa-body">Gathers more evidence and checks pattern claims. Uses the AI only when '
                    "you click.</div>", unsafe_allow_html=True)  # fmt: skip
        if st.button("Run investigation", key=f"open_agent_{alert_id}", icon=":material/travel_explore:"):
            st.session_state["open_agent"] = alert_id  # opens the original agent tab below
            st.rerun()


def second_opinions(alert_id: str, mode: str) -> dict[str, Any] | None:
    """Peer card always; pattern + agent cards from the recorded run, or the fallback card. Returns the recording."""
    rec = recordings().get(alert_id)
    st.markdown('<div class="sa-label" style="margin-top:0.6rem">Second opinions (v2)</div>', unsafe_allow_html=True)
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


# ---------- row 4: narrative ----------
_PILL = {"green": "sa-pill-done", "orange": "sa-pill-review", "red": "sa-pill-risk", "gray": "sa-pill-demo"}


def _ul(items: list[str]) -> str:
    return "<ul style='margin:0.2rem 0 0.4rem 1.1rem;padding:0'>" + "".join(
        f"<li class='sa-body'>{x}</li>" for x in items) + "</ul>"  # fmt: skip


def narrative_block(n: dict[str, Any] | None, *, status: str, model: str, source: str, typology: str | None,
                    errors: list[str], on_draft: Callable[[], None] | None = None) -> None:  # fmt: skip
    """The draft narrative with fact/typology chips and the validator status (STATUS_TEXT)."""
    color, text = STATUS_TEXT.get(status, ("gray", status))
    with st.container(border=True, key="narrative_block"):
        st.markdown(
            '<div class="sa-label" style="display:inline">Draft narrative</div>'
            f'<span class="sa-pill {_PILL[color]}">{"✅ " if color == "green" else ""}{html.escape(text)}</span>'
            f'<span class="sa-pill sa-pill-demo">model: {html.escape(model)}</span>'
            f'<span class="sa-pill sa-pill-demo">{html.escape(source)}</span>',
            unsafe_allow_html=True,
        )
        if not n:
            st.markdown('<div class="sa-body" style="margin-top:0.5rem">No draft yet. The evidence below is always '
                        "available.</div>", unsafe_allow_html=True)  # fmt: skip
            if on_draft is not None and st.button("Draft narrative", key="unified_draft", type="primary",
                                                  icon=":material/edit_note:"):  # fmt: skip
                on_draft()
                st.rerun()
        else:
            if typology:
                st.markdown(f'<div class="sa-body" style="margin-top:0.5rem"><b>Pattern named:</b> {typology}</div>',
                            unsafe_allow_html=True)  # fmt: skip
            st.markdown(f'<div class="sa-body" style="margin-top:0.4rem">{citations_html(n["summary"])}</div>',
                        unsafe_allow_html=True)  # fmt: skip
            flags = []
            for rf in n.get("red_flags", []):
                extra = [i for i in dict.fromkeys(rf.get("fact_ids") or []) if i not in cited(rf["text"])]
                flags.append(citations_html(rf["text"]) + "".join(" " + chip(i) for i in extra))
            c1, c2 = st.columns([1.25, 1], gap="large")
            with c1:
                st.markdown('<div class="sa-h sa-sub">Red flags</div>' + _ul(flags), unsafe_allow_html=True)
            with c2:
                st.markdown(
                    '<div class="sa-h sa-sub">Missing information</div>'
                    + _ul([citations_html(t) for t in n.get("missing_information", [])])
                    + '<div class="sa-h sa-sub">Suggested next steps</div>'
                    + _ul([citations_html(t) for t in n.get("next_steps", [])]),
                    unsafe_allow_html=True,
                )  # fmt: skip
        if errors:
            with st.expander(f"Validator findings ({len(errors)})"):
                st.markdown("\n".join(f"- {e}" for e in errors))


# ---------- row 5: evidence + audit ----------
def evidence_drawer(ev: Any, alert_id: str) -> None:
    c1, c2 = st.columns([2.2, 1], gap="medium")
    with c1, st.expander(f"Evidence ({len(ev.facts)} facts) and money flow", icon=":material/fact_check:"):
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
    with c2, st.expander("Audit trail", icon=":material/history:"):
        evs = audit_events(alert_id)
        if evs:
            st.markdown("\n".join(f"- `{str(e['ts'])[:16]}` **{e['actor']}** · {e['event']}" for e in evs[-12:]))
        else:
            st.caption("No events yet.")


# ---------- row 6: decision ----------
DECISIONS = {"Escalate": ("escalate", ":material/priority_high:"), "Close": ("close", ":material/task_alt:"),
             "Need more info": ("need_info", ":material/help:")}  # fmt: skip


def decision_bar(alert_id: str, scorecard_version: str) -> None:
    """Same behaviour as the v1 decision form: a note is required and every decision goes to the audit log."""
    flash = st.session_state.pop(f"unified_flash::{alert_id}", None)
    with st.container(border=True, key="decision_bar"):
        with st.form(f"unified_decision_{alert_id}", clear_on_submit=True, border=False):
            c0, c1, *cb = st.columns([1.5, 3, 1, 1, 1.2], vertical_alignment="bottom")
            c0.markdown('<div class="sa-h">AI suggests, you decide.</div>'
                        '<div class="sa-muted">Every decision is logged.</div>', unsafe_allow_html=True)  # fmt: skip
            note = c1.text_input("Note (required)", placeholder="Why? What did you check?")
            choice = None
            for c, (label, (val, icon)) in zip(cb, DECISIONS.items(), strict=True):
                if c.form_submit_button(label, use_container_width=True, icon=icon,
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
