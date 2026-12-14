"""Alert page: the explanation-first screen, full width (UI plan round 2, §3).

Back to the queue, Prev/Next through the current queue order, the original v1/v2 views under "Detailed views",
and the decision bar (sticky at the bottom in normal mode). Present mode shows only the screen and an Exit button.
"""

from __future__ import annotations

import streamlit as st

from app import state
from app.components import decision_bar, render_unified
from app.data import DEMO_BY_ID, MODE, evidence, get_queue_both, last_decision, v1_narrative
from app.detail_views import render_detail_views

ss = st.session_state
state.follow("alert")  # clears a pending demo-pill request
q = get_queue_both(ss.day, ss.order)
if not ss.get("alert_id"):  # e.g. after a day change: open the day's top alert
    state.set_alert(q["alert_id"][0])
alert_id = ss.alert_id
ids = q["alert_id"].to_list()
pos = ids.index(alert_id)
row = q.row(pos, named=True)

if ss.present:  # drawn first, so nothing further down can take the way out away; pinned top-right by the CSS
    st.button("Exit present", key="exit_present", icon=":material/close:", type="secondary",
              on_click=state.set_present, args=(False,))  # back to the full app (top bar, Queue, Settings)
else:
    c = st.columns([1.2, 4.6, 0.9, 1.4, 0.9], vertical_alignment="center")
    c[0].page_link("pages/queue.py", label="Queue", icon=":material/chevron_left:", query_params=state.params())
    c[2].button("Prev", key="prev_alert", icon=":material/chevron_left:", type="tertiary", disabled=pos == 0,
                on_click=state.set_alert, args=(ids[max(pos - 1, 0)],))  # fmt: skip
    c[3].markdown(f'<div class="sa-muted" style="text-align:center;white-space:nowrap">{pos + 1:,} of '
                  f'{len(ids):,} by {"risk" if ss.order == "Scorecard" else "amount"}</div>',
                  unsafe_allow_html=True)  # fmt: skip
    c[4].button("Next", key="next_alert", icon=":material/chevron_right:", icon_position="right", type="tertiary",
                disabled=pos == len(ids) - 1, on_click=state.set_alert,
                args=(ids[min(pos + 1, len(ids) - 1)],))  # fmt: skip

ev = evidence(alert_id)
render_unified(ev, rank_risk=row["rank_risk"], rank_amount=row["rank_amount"], n=len(ids),
               demo_label=DEMO_BY_ID.get(alert_id), decision=last_decision(alert_id), mode=MODE,
               model=ss.model, v1_narrative=v1_narrative)  # fmt: skip
render_detail_views(alert_id, ss.order, ss.model)
decision_bar(alert_id, ev.alert["scorecard_version"])


