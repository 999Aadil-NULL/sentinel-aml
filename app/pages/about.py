"""How it works: one screen on the v1 pipeline, the v2 second opinions and the key results (UI plan round 2, §1).

Static text; every number is copied from the README's "Key results (report days)" table, nothing is computed here.
"""

from __future__ import annotations

import streamlit as st

from app import state

state.follow("about")


def md(s: str) -> None:
    st.markdown(s, unsafe_allow_html=True)


md('<div class="sa-title">How it works</div><div class="sa-muted">The bank\'s rules raise the alerts. SentinelAML '
   "ranks them, explains them and checks its own claims. A person decides; nothing is closed or filed "
   "automatically, and every step is written to an insert-only audit log.</div>")  # fmt: skip

STEPS = [
    ("1", "Rules raise alerts", "Four transaction-monitoring rules run per account and day."),
    ("2", "Scorecard ranks them", "A transparent score from 0 to 100, with the reasons behind it."),
    ("3", "Evidence is gathered", "Fixed, read-only queries produce numbered facts (F1, F2, …)."),
    ("4", "AI drafts a narrative", "Gemini writes a case summary that may cite only those facts."),
    ("5", "Code checks the draft", "Every number and citation is verified; a failed draft shows facts only."),
    ("6", "You decide", "Escalate, close or ask for more, with a required note. All of it is logged."),
]
md('<div class="sa-label sa-sub">The pipeline (v1)</div>')
cols = st.columns(len(STEPS))
for c, (n, title, body) in zip(cols, STEPS, strict=True):
    with c.container(border=True, key=f"card_step_{n}"):
        md(f'<div class="sa-small">Step {n}</div><div class="sa-h">{title}</div><div class="sa-muted">{body}</div>')

OPINIONS = [
    ("Peer comparison", "Accounts are grouped with similar accounts, without using any labels; the screen says how "
     "unusual today's activity is for its group."),
    ("Pattern check", "Known laundering patterns are looked up in a typology library, and code checks whether the "
     "facts actually support each one before it may be named."),
    ("Follow-up agent", "An agent gathers extra evidence through read-only tools, drafts again and passes the same "
     "code check, then pauses for the investigator."),
]  # fmt: skip
md('<div class="sa-label sa-sub">Second opinions (v2, behind a config switch)</div>')
cols = st.columns(3)
for i, (c, (title, body)) in enumerate(zip(cols, OPINIONS, strict=True)):
    with c.container(border=True, key=f"card_op_{i}"):
        md(f'<div class="sa-h">{title}</div><div class="sa-muted">{body}</div>')

RESULTS = [
    ("96.7%", "of the 9,322 alerts the rules raised on the four report days were false positives "
     "(about 2,330 alerts a day)."),
    ("4.6×", "better ranking than sorting by amount: the scorecard's precision-recall score is 0.128 against "
     "0.028 (random order: 0.035). Adding the peer signal lifts it to 0.192."),
    ("18%", "of the top 100 alerts each day are true laundering with the scorecard, against 3.75% when sorted by "
     "amount."),
    ("20 / 20", "AI narratives passed the code check first time; no wrong number reached the investigator."),
    ("90%", "of pattern lookups put the right typology first (all 30 within the top 3)."),
    ("3.5×", "more AI calls for the follow-up agent: cleaner first drafts (20/20 vs 17/20), but not shown to be "
     "more accurate."),
]  # fmt: skip
md('<div class="sa-label sa-sub">Key results (held-out report days, synthetic IBM AMLworld data)</div>')
for k, row in enumerate((RESULTS[:3], RESULTS[3:])):
    cols = st.columns(3)
    for j, (c, (big, text)) in enumerate(zip(cols, row, strict=True)):
        with c.container(border=True, key=f"card_res_{k}_{j}"):
            md(f'<div class="sa-title">{big}</div><div class="sa-muted">{text}</div>')

md('<div class="sa-muted sa-sub"><b>The honest limit:</b> the rules themselves raise only 7.4% of laundering '
   "accounts, so ranking and explaining alerts cannot find what the rules never flag. Full tables are in "
   "docs/RESULTS.md.</div>")  # fmt: skip
