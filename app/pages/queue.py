"""Queue page: today's ranked alerts as row cards, with filters and pagination (UI plan round 2, §2)."""

from __future__ import annotations

import html

import polars as pl
import streamlit as st

from app import state
from app.data import DEMO_SHORT, get_queue_both
from app.labels import (
    BANDS,
    RULE_SHORT,
    day_label,
    fmt_usd,
    page_numbers,
    paginate,
    queue_row_text,
    score_dot,
)

PER_PAGE = 20
ss = st.session_state
state.follow("queue")  # a demo pill was just picked
day, order = ss.day, ss.order
q = get_queue_both(day, order)
by_risk = order == "Scorecard"

# ---------- header ----------
h1, h2 = st.columns([2, 3], vertical_alignment="bottom")
h1.markdown(f'<div class="sa-title">Today\'s alerts</div><div class="sa-muted">{day_label(day)}</div>',
            unsafe_allow_html=True)  # fmt: skip
n_high = q.filter(pl.col("score") >= 50).height
h2.markdown(f'<div class="sa-stat">{q.height:,} alerts · {n_high:,} scored ≥ 50 · ordered by '
            f'{"risk" if by_risk else "amount"}</div>', unsafe_allow_html=True)  # fmt: skip

# ---------- filters ----------
f1, f2, f3 = st.columns([1.7, 3.3, 1.3], vertical_alignment="center")
bands = f1.pills("Score band", BANDS, selection_mode="multi", key="f_bands", label_visibility="collapsed")
rule_opts = sorted({r for rs in q["rules_fired"].to_list() for r in rs})
rules = f2.pills("Rules", rule_opts, selection_mode="multi", key="f_rules", label_visibility="collapsed",
                 format_func=lambda r: RULE_SHORT.get(r, "Other rule"))  # fmt: skip
search = f3.text_input("Account", placeholder="Search account id", key="f_search", label_visibility="collapsed")

band_expr = (pl.when(pl.col("score") >= 70).then(pl.lit("Very high"))
             .when(pl.col("score") >= 55).then(pl.lit("High"))
             .when(pl.col("score") >= 40).then(pl.lit("Medium")).otherwise(pl.lit("Low")))  # fmt: skip
view = q.with_columns(band_expr.alias("band"))
if bands:
    view = view.filter(pl.col("band").is_in(bands))
if rules:
    view = view.filter(pl.col("rules_fired").list.eval(pl.element().is_in(rules)).list.any())
if search.strip():
    view = view.filter(pl.col("account_id").str.contains(search.strip(), literal=True))

# a new filter or order starts on page 1
sig = (day, order, tuple(bands or ()), tuple(rules or ()), search.strip())
if ss.get("q_sig") != sig:
    ss.q_sig, ss.q_page = sig, 1
start, end, page, n_pages = paginate(view.height, ss.get("q_page", 1), PER_PAGE)
ss.q_page = page

if view.height == 0:
    st.info("No alerts match these filters.")
    st.stop()
if view.height != q.height:
    st.markdown(f'<div class="sa-muted">{view.height:,} of {q.height:,} alerts match</div>', unsafe_allow_html=True)


# ---------- rows ----------
def row(i: int, r: dict) -> None:
    sel = r["alert_id"] == ss.get("alert_id")
    with st.container(border=True, key=f"{'rowsel' if sel else 'row'}_{i}"):
        c = st.columns([0.5, 1.2, 4, 1.6, 1.2], vertical_alignment="center")
        c[0].markdown(f'<div class="sa-rank">#{r["rank"]:,}</div>', unsafe_allow_html=True)
        c[1].markdown(f'<span class="sa-scorepill"><span class="sa-dot sa-dot-{score_dot(r["score"])}"></span>'
                      f'{r["score"]:g}</span>', unsafe_allow_html=True)  # fmt: skip
        title, sub = queue_row_text(r["rules_fired"], r["top_reason"])
        demo = DEMO_SHORT.get(r["alert_id"])
        tag = f' <span class="sa-pill sa-pill-navy">{demo}</span>' if demo else ""
        cmp_ = f'#{r["rank_amount"]:,} by amount' if by_risk else f'#{r["rank_risk"]:,} by risk'
        meta = " · ".join(x for x in (sub, cmp_, f'account {r["account_id"]}') if x)
        c[2].markdown(f'<div class="sa-rowtitle">{html.escape(title)}{tag}</div>'
                      f'<div class="sa-small">{html.escape(meta)}</div>', unsafe_allow_html=True)  # fmt: skip
        c[3].markdown(f'<div class="sa-amount">{fmt_usd(r["max_usd"])}</div>'
                      '<div class="sa-small">largest transfer</div>', unsafe_allow_html=True)  # fmt: skip
        if c[4].button("Open", key=f"open_{i}", type="tertiary", icon=":material/arrow_forward:",
                       icon_position="right"):  # fmt: skip
            state.go_alert(r["alert_id"])


for i, r in enumerate(view.slice(start, end - start).to_dicts(), start=start):
    row(i, r)


# ---------- pagination ----------
def go_page(p: int) -> None:
    ss.q_page = p


if n_pages > 1:
    nums = page_numbers(page, n_pages)
    cols = st.columns([1] + [0.45] * (len(nums) + 2) + [1], vertical_alignment="center")
    cols[1].button("", key="pg_prev", icon=":material/chevron_left:", type="tertiary", disabled=page == 1,
                   on_click=go_page, args=(page - 1,), help="Previous page")  # fmt: skip
    for c, p in zip(cols[2:], nums, strict=False):
        if p is None:
            c.markdown('<div class="sa-muted" style="text-align:center">…</div>', unsafe_allow_html=True)
        else:
            c.button(str(p), key=f"pg_{p}", type="secondary" if p == page else "tertiary", disabled=p == page,
                     on_click=go_page, args=(p,))  # fmt: skip
    cols[len(nums) + 2].button("", key="pg_next", icon=":material/chevron_right:", type="tertiary",
                               disabled=page == n_pages, on_click=go_page, args=(page + 1,),
                               help="Next page")  # fmt: skip
    st.markdown(f'<div class="sa-small" style="text-align:center">Showing {start + 1:,}–{end:,} of '
                f'{view.height:,}</div>', unsafe_allow_html=True)  # fmt: skip
