"""SentinelAML investigator UI: a thin router (UI plan round 2, §1).

Run:  uv run streamlit run app/streamlit_app.py

Pages: Queue (today's ranked alerts) · Alert (the explanation-first screen) · How it works.
The scorecard ranks; the investigator decides. Nothing here closes or files anything automatically, the LLM runs
only from a button, and ground-truth labels are never loaded (the queue comes from the label-free evidence DB).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="SentinelAML: alert triage", page_icon=":material/policy:", layout="wide")

# Helper modules in dependency order. Streamlit re-reads this script and the pages on every run, but a server that
# was started before an update can keep the old copies of these modules (ImportError or duplicate-key errors until
# a restart). Reload them once per server process, and again whenever one of their files changes.
_APP_MODULES = ["app.labels", "app.theme", "app.data", "app.state", "app.agent_tab", "app.components",
                "app.detail_views"]  # fmt: skip


def _refresh_app_modules() -> None:
    """A loaded module without a stamp predates this code (an old server); a stamp older than its file is stale."""
    import importlib

    loaded = [sys.modules[n] for n in _APP_MODULES if n in sys.modules]
    if any(getattr(m, "_sa_mtime", None) != Path(m.__file__).stat().st_mtime for m in loaded):
        for m in loaded:
            importlib.reload(m)
            m._sa_mtime = Path(m.__file__).stat().st_mtime


def _stamp_new_modules(preloaded: set[str]) -> None:
    """Modules first imported during this run are current: stamp them so they are not reloaded next run."""
    for n in set(_APP_MODULES) - preloaded:
        if (m := sys.modules.get(n)) is not None and not hasattr(m, "_sa_mtime"):
            m._sa_mtime = Path(m.__file__).stat().st_mtime


_preloaded = {n for n in _APP_MODULES if n in sys.modules}
_refresh_app_modules()

from app import state  # noqa: E402
from app.data import DEMO_BY_SHORT, DEMO_SHORT, get_days  # noqa: E402
from app.theme import inject_css  # noqa: E402
from src.ui_support import ORDERS  # noqa: E402

ss = st.session_state
want_alert_page = st.query_params.get("page") == "alert"  # ?page=alert links from round 1 still work
state.init()
inject_css(present=ss.present)

queue_page = st.Page("pages/queue.py", title="Queue", icon=":material/inbox:", url_path="queue",
                     default=not want_alert_page)  # fmt: skip
alert_page = st.Page("pages/alert.py", title="Alert", icon=":material/policy:", url_path="alert",
                     default=want_alert_page)  # fmt: skip
about_page = st.Page("pages/about.py", title="How it works", icon=":material/account_tree:", url_path="how-it-works")
pg = st.navigation([queue_page, alert_page, about_page], position="hidden")  # our own top bar below


def model_options() -> list[str]:
    from dotenv import dotenv_values

    env_model = dotenv_values(ROOT / ".env").get("GEMINI_MODEL") or "gemini-3.8-flash"
    return list(dict.fromkeys([env_model, "gemini-3.5-flash-lite"]))


def set_model() -> None:
    ss.model = ss.w_model


def top_bar() -> None:
    """Wordmark · nav links · demo pills · Present toggle · Settings popover, on one row."""
    with st.container(key="topbar"):
        c = st.columns([1.25, 0.75, 0.7, 1.15, 1.2, 2.4, 0.95, 1.0], vertical_alignment="center")
        c[0].markdown('<div class="sa-word">SentinelAML</div>', unsafe_allow_html=True)
        qp = state.params()
        c[1].page_link(queue_page, label="Queue", icon=":material/inbox:", query_params=qp)
        c[2].page_link(alert_page, label="Alert", icon=":material/policy:", query_params=qp)
        c[3].page_link(about_page, label="How it works", icon=":material/account_tree:", query_params=qp)
        cur = DEMO_SHORT.get(ss.alert_id)
        ss.w_demo = cur  # one stable widget (a per-alert key left a stale copy behind after a page switch)
        c[5].pills("Demo alerts", list(DEMO_BY_SHORT), key="w_demo", label_visibility="collapsed",
                   on_change=state.on_demo_pill, args=("w_demo", ss.alert_id if cur else None))  # fmt: skip
        ss.w_present = ss.present
        c[6].toggle("Present", key="w_present", on_change=state.set_present,
                    help="Slide mode: only the alert screen, no navigation")  # fmt: skip
        with c[7].popover("Settings", icon=":material/tune:"):
            days = get_days()
            ss.w_day = ss.day
            st.selectbox("Day", days, key="w_day", on_change=state.set_day)
            ss.w_order = ss.order
            st.segmented_control("Queue order", list(ORDERS), key="w_order", on_change=state.set_order,
                                 help="Compare the scorecard with sorting by the largest transaction.")  # fmt: skip
            models = model_options()
            ss.setdefault("model", models[0])
            ss.w_model = ss.model
            st.selectbox("Gemini model", models, key="w_model", on_change=set_model,
                         help="From .env; flash-lite is a fallback when the model is busy.")  # fmt: skip


try:  # switch_page / page reruns end the run with an exception; stamp the modules either way
    ss.setdefault("model", model_options()[0])
    if ss.present:
        if pg.title != "Alert":  # present mode shows only the Alert page
            st.switch_page(alert_page, query_params=state.params())
    else:
        state.follow({"Queue": "queue", "Alert": "alert"}.get(pg.title, "other"))
        top_bar()
    pg.run()
finally:
    _stamp_new_modules(_preloaded)
