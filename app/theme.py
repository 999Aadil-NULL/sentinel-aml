"""Design system for the SentinelAML UI (round 2, plan §4): tokens and the only CSS in the app.

Colour has meaning: red = risk and the primary action, green = verified, amber = repaired/degraded,
everything else neutral. One sans family at weights 400/600; sizes 13/15/17/22/28/64 px; 8 px grid.
"""

from __future__ import annotations

import streamlit as st

CREAM, WHITE, LINE = "#FBF9F4", "#FFFFFF", "#E8E2D6"
TEXT, MUTED = "#1E1E1E", "#6B6B6B"
RED, NAVY, GREEN, AMBER = "#C0392B", "#0F2F5D", "#2E7D32", "#B26A00"
MONO = '"Source Code Pro", ui-monospace, monospace'

_CSS = f"""<style>
/* ---- page frame: no Streamlit header or sidebar (navigation is our own top bar) ---- */
header[data-testid="stHeader"], [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {{display: none;}}
.block-container {{padding: 24px 40px 0 40px; max-width: 1680px;}}
h1, h2, h3, h4, b, strong {{font-weight: 600 !important;}}
[data-testid="stVerticalBlock"] {{gap: 16px;}}

/* ---- top bar ---- */
.st-key-topbar {{border-bottom: 1px solid {LINE}; padding-bottom: 8px; margin-bottom: 8px;}}
.sa-word {{color: {RED}; font-weight: 600; font-size: 22px; white-space: nowrap; line-height: 40px;}}
.st-key-topbar [data-testid="stPageLink"] a {{font-size: 15px;}}

/* ---- cards: white, hairline border, 20 px padding, 12 px radius, no shadow ---- */
[class*="st-key-card_"], [class*="st-key-eq_"], [class*="st-key-row_"], [class*="st-key-rowsel_"] {{
    background: {WHITE}; border-color: {LINE} !important; border-radius: 12px; padding: 20px;}}
[class*="st-key-row_"], [class*="st-key-rowsel_"] {{padding: 10px 16px; gap: 0;}}
[class*="st-key-rowsel_"] {{border-left: 3px solid {RED} !important;}}

/* cards in one row share a height (second opinions) */
[class*="st-key-eqrow"] [data-testid="stColumn"] > [data-testid="stVerticalBlock"] {{height: 100%;}}
[class*="st-key-eqrow"] [data-testid="stLayoutWrapper"]:has(> [class*="st-key-eq_"]) {{flex: 1 1 auto;}}
[class*="st-key-eq_"] {{height: 100%;}}

/* ---- text ---- */
.sa-label {{color: {MUTED}; font-size: 13px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
           margin: 0 0 8px 0;}}
.sa-h {{color: {NAVY}; font-weight: 600; font-size: 17px; line-height: 1.35; margin: 0 0 4px 0;}}
.sa-h2 {{color: {NAVY}; font-weight: 600; font-size: 22px; line-height: 1.3;}}
.sa-title {{color: {NAVY}; font-weight: 600; font-size: 28px; line-height: 1.25;}}
.sa-body {{font-size: 17px; line-height: 1.5; color: {TEXT};}}
.sa-muted {{color: {MUTED}; font-size: 15px; line-height: 1.45;}}
.sa-small {{color: {MUTED}; font-size: 13px;}}
.sa-insight {{color: {MUTED}; font-size: 15px; font-style: italic; margin-top: 4px;}}
.sa-code {{color: {MUTED}; font-size: 13px; font-family: {MONO};}}
.sa-sub {{margin-top: 16px;}}
.sa-measure {{max-width: 900px;}}
.sa-ul {{margin: 4px 0 8px 20px; padding: 0;}}
.sa-ul li {{font-size: 17px; line-height: 1.5; margin-bottom: 4px;}}

/* ---- risk score: one span, never wraps ---- */
.sa-score {{white-space: nowrap; font-size: 64px; font-weight: 600; line-height: 1; color: {NAVY};}}
.sa-score small {{font-size: 22px; font-weight: 400; color: {MUTED};}}

/* ---- chips and pills ---- */
.sa-chip {{background: #E8EEF7; color: {NAVY}; border-radius: 6px; padding: 0 6px; font-size: 13px;
          font-family: {MONO}; white-space: nowrap;}}
.sa-chip-t {{background: #EFE8F7; color: #4A2A7A;}}
.sa-pill {{display: inline-block; font-size: 13px; font-weight: 600; padding: 2px 10px; border-radius: 999px;
          margin-right: 6px; vertical-align: middle; white-space: nowrap; background: #F1ECE3; color: {TEXT};}}
.sa-pill-review {{background: #FBEBD6; color: {AMBER};}}
.sa-pill-ok {{background: #E3F1E4; color: {GREEN};}}
.sa-pill-warn {{background: #FBEBD6; color: {AMBER};}}
.sa-pill-risk {{background: #F7DEDA; color: {RED};}}
.sa-pill-navy {{background: #E8EEF7; color: {NAVY};}}
/* v1 / v2 tags on the section labels: which part of the system each block comes from */
.sa-v {{display: inline-block; margin-left: 8px; padding: 1px 8px; border-radius: 999px; font-size: 11px;
       font-weight: 600; letter-spacing: 0.02em; text-transform: none; vertical-align: 1px; white-space: nowrap;}}
.sa-v1 {{border: 1px solid {NAVY}; color: {NAVY}; background: {WHITE};}}
.sa-v2 {{border: 1px solid {NAVY}; color: {WHITE}; background: {NAVY};}}
.sa-band {{display: inline-block; font-weight: 600; font-size: 15px; padding: 2px 12px; border-radius: 999px;
          margin-top: 12px; white-space: nowrap;}}
.sa-band-veryhigh {{background: {RED}; color: #fff;}}
.sa-band-high {{background: #F7DEDA; color: {RED};}}
.sa-band-medium {{background: #F1ECE3; color: {TEXT};}}
.sa-band-low {{background: #F1ECE3; color: {MUTED};}}
.sa-ok {{color: {GREEN}; font-weight: 600;}}
.sa-warn {{color: {AMBER}; font-weight: 600;}}

/* ---- header of the Alert page ---- */
.sa-top {{display: flex; justify-content: space-between; align-items: center; gap: 16px;}}
.sa-you {{font-size: 15px; color: {NAVY}; background: {WHITE}; border: 1px solid {LINE}; border-radius: 999px;
         padding: 4px 14px; white-space: nowrap;}}

/* ---- queue rows ---- */
.sa-rank {{color: {MUTED}; font-size: 15px; white-space: nowrap;}}
.sa-scorepill {{display: inline-flex; align-items: center; gap: 6px; border: 1px solid {LINE}; border-radius: 999px;
               padding: 2px 10px; font-weight: 600; font-size: 15px; white-space: nowrap;}}
.sa-dot {{width: 8px; height: 8px; border-radius: 50%; display: inline-block; background: #C9C2B6;}}
.sa-dot-red {{background: {RED};}}
.sa-dot-amber {{background: {AMBER};}}
.sa-rowtitle {{font-weight: 600; font-size: 15px; color: {TEXT}; line-height: 1.35;}}
.sa-amount {{font-size: 15px; white-space: nowrap;}}
.sa-stat {{color: {MUTED}; font-size: 15px; text-align: right; white-space: nowrap;}}

/* ---- decision bar: sticky at the bottom of the Alert page ---- */
[data-testid="stLayoutWrapper"]:has(> .st-key-decision_bar) {{position: sticky; bottom: 0; z-index: 5;}}
.st-key-decision_bar {{background: {CREAM}; border-top: 1px solid {LINE}; padding: 12px 0 12px 0;}}

/* ---- tables inside the evidence drawer ---- */
.stMarkdown table {{width: 100%; font-size: 15px;}}
.stMarkdown li p {{margin-bottom: 0;}}
</style>"""

_PRESENT_CSS = f"""<style>
/* ---- present mode: slide-sized, no chrome; one Exit button pinned bottom-right ---- */
.block-container {{padding: 20px 40px 0 40px; max-width: 100%;}}
.st-key-exit_present {{position: fixed; right: 20px; bottom: 20px; z-index: 1000; width: auto !important;
                      opacity: 0.85; transition: opacity 0.15s;}}
.st-key-exit_present:hover {{opacity: 1;}}
.st-key-exit_present button {{background: {WHITE}; border: 1px solid {NAVY}; color: {NAVY};
                             box-shadow: 0 2px 8px rgba(15, 47, 93, 0.15);}}
[data-testid="stLayoutWrapper"]:has(> .st-key-decision_bar) {{position: static;}}
</style>"""


def inject_css(present: bool = False) -> None:
    st.html(_CSS + (_PRESENT_CSS if present else ""))
