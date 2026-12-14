"""Building blocks of the unified alert screen (UI plan: SentinelAML_UI_Path.md).

Rendering only: the plain-language text rules live in app/labels.py (pure, unit-tested), the data comes from
the existing read-only helpers. Nothing here calls the LLM on page load.
"""

from __future__ import annotations

import streamlit as st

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
