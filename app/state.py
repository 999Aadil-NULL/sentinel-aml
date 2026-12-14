"""Selected alert, day, queue order, model and present mode: session state mirrored to the URL.

The URL is read first on every run (so a shared link or the browser Back button wins), then session state is
written back to it. Widgets change state only through the setters below (as on_change callbacks), which update
both places, so a stale URL can never undo a click.

URL:  /alert?alert=<alert_id>&day=2022-09-09&order=risk&present=1
"""

from __future__ import annotations

from typing import Any

import streamlit as st

from app.data import DEMO, DEMO_DAY, get_days

ORDER_URL = {"Scorecard": "risk", "Largest amount": "amount"}
ORDER_FROM_URL = {v: k for k, v in ORDER_URL.items()}
ss = st.session_state


def init() -> None:
    """Defaults on first run, then adopt anything the URL says, then mirror state back to the URL."""
    days = get_days()
    if ss.get("day") not in days:
        ss.day = DEMO_DAY if DEMO_DAY in days else days[-1]
    ss.setdefault("alert_id", DEMO.get("alerts", {}).get("high_score_true"))
    ss.setdefault("order", "Scorecard")
    ss.setdefault("present", False)
    qp = st.query_params
    if qp.get("alert") and "|" in qp["alert"]:
        ss.alert_id = qp["alert"]
        ss.day = qp["alert"].split("|", 1)[0]
    elif qp.get("day") in days:
        ss.day = qp["day"]
    if qp.get("order") in ORDER_FROM_URL:
        ss.order = ORDER_FROM_URL[qp["order"]]
    if "present" in qp:
        ss.present = qp["present"] == "1"
    if not ss.alert_id or not str(ss.alert_id).startswith(ss.day):
        ss.alert_id = None  # the queue page picks the day's top alert
    write_url()


def params() -> dict[str, str]:
    p = {"day": ss.day, "order": ORDER_URL[ss.order]}
    if ss.get("alert_id"):
        p["alert"] = ss.alert_id
    if ss.get("present"):
        p["present"] = "1"
    return p


def write_url() -> None:
    want = params()
    for k in [k for k in st.query_params if k not in want]:
        del st.query_params[k]
    for k, v in want.items():
        if st.query_params.get(k) != v:
            st.query_params[k] = v


# ---------- setters (also usable as on_change callbacks) ----------
def set_alert(alert_id: str) -> None:
    ss.alert_id = alert_id
    ss.day = alert_id.split("|", 1)[0]
    write_url()


def set_day(day: str | None = None) -> None:
    day = day if day is not None else ss.get("w_day")
    if day and day != ss.day:
        ss.day, ss.alert_id = day, None
        ss.q_page = 1
    write_url()


def set_order(order: str | None = None) -> None:
    order = order if order is not None else ss.get("w_order")
    if order:  # a segmented control can be cleared: keep the old order then
        ss.order = order
        ss.q_page = 1
    write_url()


def set_present(on: bool | None = None) -> None:
    ss.present = bool(ss.get("w_present")) if on is None else on
    write_url()


def go_alert(alert_id: str) -> Any:
    """Open an alert on the Alert page (a real page change, so the browser Back button returns)."""
    set_alert(alert_id)
    st.switch_page("pages/alert.py", query_params=params())


def request_alert(alert_id: str) -> None:
    """From a callback: select the alert now, switch to the Alert page on this run (see follow)."""
    set_alert(alert_id)
    ss["_goto_alert"] = True


def follow(page: str) -> None:
    """Carry out a pending request_alert: called by the router and at the top of each page."""
    if ss.pop("_goto_alert", False) and page != "alert":
        st.switch_page("pages/alert.py", query_params=params())


def on_demo_pill(key: str, current: str | None) -> None:
    """Demo pill callback. Clicking the already-selected pill deselects it (value None): open that demo anyway."""
    from app.data import DEMO_BY_SHORT

    target = DEMO_BY_SHORT.get(ss.get(key)) or current
    if target:
        request_alert(target)
