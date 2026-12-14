"""Building blocks of the unified alert screen (UI plan: SentinelAML_UI_Path.md).

Rendering only: the plain-language text rules live in app/labels.py (pure, unit-tested), the data comes from
the existing read-only helpers. Nothing here calls the LLM on page load.
"""

from __future__ import annotations

import html
from typing import Any

import streamlit as st

from app.labels import chip, day_label, rank_lines, reason_cards, risk_band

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
.sa-muted {{color: #6B6B6B; font-size: 0.9em;}}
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
.sa-ok {{color: #1E7B3C; font-weight: 600;}}
.sa-warn {{color: #A8650B; font-weight: 600;}}
.sa-bad {{color: #B03020; font-weight: 600;}}
.sa-title {{font-size: 1.7rem; font-weight: 700; color: {NAVY}; line-height: 1.25;}}
.sa-title .sa-brand {{color: #C0392B;}}
.sa-req {{font-size: 0.95rem; margin: 0.1rem 0;}}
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
        f'<div class="sa-title"><span class="sa-brand">SentinelAML</span> · Alert for account '
        f'{html.escape(a["account_id"])} · {day_label(a["day"])} {pills}</div>'
        f'<div class="sa-code">alert id {html.escape(a["alert_id"])} · scorecard {html.escape(a["scorecard_version"])}'
        "</div>",
        unsafe_allow_html=True,
    )


# ---------- row 2: risk + why ----------
def risk_card(score: float, rank_risk: int, rank_amount: int, n: int) -> None:
    key, band = risk_band(score)
    by_risk, by_amount, note = rank_lines(rank_risk, rank_amount, n)
    with st.container(border=True, key="risk_card"):
        st.markdown(
            f'<div class="sa-label">Risk</div><div class="sa-score">{score:g}<small> / 100</small></div>'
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
    for c, card in zip(cols, cards, strict=False):
        with c.container(border=True):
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
                   decision: str | None) -> None:  # fmt: skip
    header(ev, demo_label, decision)
    c_risk, c_why = st.columns([1, 2.6], gap="medium")
    with c_risk:
        risk_card(float(ev.alert["score"]), rank_risk, rank_amount, n)
    with c_why:
        reason_cards_row(ev)
