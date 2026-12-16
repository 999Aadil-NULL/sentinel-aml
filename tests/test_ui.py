"""UI helpers + a headless smoke run of the Streamlit app (skipped if the real data isn't built)."""

import json
from pathlib import Path

import pytest

from src.ui_support import (
    cache_key,
    facts_hash,
    facts_markdown,
    flow_figure,
    load_cache,
    render_citations,
    save_cache,
    seed_cache_from_demo,
)

ROOT = Path(__file__).resolve().parents[1]


def test_render_citations_single_and_grouped():
    out = render_citations("Sent 5 transfers [F1] to 2 banks [F2, F3]. Cost $5.")
    assert ":blue-background[F1]" in out
    assert ":blue-background[F2] :blue-background[F3]" in out
    assert "\\$5" in out  # dollar signs escaped (Streamlit would render LaTeX)


def test_cache_roundtrip_and_demo_seed(tmp_path):
    p = tmp_path / "c.json"
    assert load_cache(p) == {}
    save_cache({"a::h": {"status": "passed"}}, p)
    assert load_cache(p)["a::h"]["status"] == "passed"
    demo = tmp_path / "demo.json"
    res = {"alert_id": "2022-09-09|1_X", "prompt_hash": "h1", "status": "passed", "model": "m"}
    facts = [{"id": "F6", "text": "Risk score 66.7/100, rank 20 of 3,771"}]
    ev = {"facts": facts}
    demo.write_text(json.dumps({"high_score_true": {"result": res, "evidence": ev},
                                "low_score_false": {"result": res | {"status": "unavailable"}, "evidence": ev}}))  # fmt: skip
    c = seed_cache_from_demo({}, demo)
    assert list(c) == [cache_key("2022-09-09|1_X", "h1", facts_hash(facts))]  # unavailable results not cached


def test_cache_key_changes_when_facts_change():
    """Regression: a scorecard change moved Demo 1's score/rank (F6); the old cached narrative cited the
    old numbers. The cache key includes the facts, so a stale narrative is never shown."""
    old = [{"id": "F6", "text": "Risk score 66.7/100, rank 20 of 3,771"}]
    new = [{"id": "F6", "text": "Risk score 61.1/100, rank 54 of 3,771"}]
    assert cache_key("a", "h", facts_hash(old)) != cache_key("a", "h", facts_hash(new))


def test_flow_figure_builds():
    edges = [{"src": "1_AAAA1111", "dst": "70_HUB", "usd": 1000, "n": 2},
             {"src": "70_HUB", "dst": "12_BBBB2222", "usd": 900, "n": 1}]  # fmt: skip
    fig = flow_figure(edges, "70_HUB")
    assert fig.axes and "70_HUB" in fig.axes[0].get_title()
    labels = {t.get_text() for t in fig.axes[0].texts}
    assert {"1_AAAA1111", "70_HUB", "12_BBBB2222"} <= labels  # full ids, same format as the facts


def test_facts_markdown_wraps_full_text():
    from src.evidence import Fact

    long = "On 2022-09-09, account 1_8001275E0 received 3 transfers totalling 1,154,210 USD " * 3
    md = facts_markdown([Fact(id="F1", text=long + "a|b", values={}, query_name="account_legs", params=[])])
    assert md.startswith("| id | fact | query |") and long.strip() in md  # nothing truncated
    assert "a\\|b" in md  # pipes escaped so the table doesn't break


def test_plural():
    from src.common import plural

    assert plural(1, "transaction") == "1 transaction"
    assert plural(2, "transaction") == "2 transactions"
    assert plural(1250, "transfer") == "1,250 transfers"
    assert plural(1, "distinct counterparty", "distinct counterparties") == "1 distinct counterparty"


def _pick_demo(at, label: str):
    """Click a demo pill in the top bar (round-2 navigation: it opens that alert on the Alert page). Like a real
    click, clicking the already-selected pill deselects it, which still opens that demo."""
    pills = next(p for p in at.pills if label in p.options)
    return pills.set_value(None if pills.value == label else label).run()


@pytest.mark.skipif(not (ROOT / "data/evidence.duckdb").exists(), reason="evidence DB not built")
def test_app_smoke_opens_on_demo_day():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    from src.common import load_config

    demo_day = load_config()["demo"]["day"]
    assert at.selectbox(key="w_day").value == demo_day  # Settings popover: opens on the demo day
    assert any("Demo 1" in p.options for p in at.pills)
    # picking a demo alert opens it; the original v1 view (Detailed views) shows its cached narrative
    _pick_demo(at, "Demo 1")
    assert not at.exception, at.exception
    md = " ".join(m.value for m in at.markdown)
    assert "cached" in md and "model:" in md and "Passed validation" in md
    assert ":blue-background[F" in md  # citations rendered
    assert "How risky" in md and "Why it was flagged" in md  # the explanation-first screen


@pytest.mark.skipif(not (ROOT / "data/evidence.duckdb").exists(), reason="evidence DB not built")
def test_app_day_picker_switches_and_demo_button_returns_to_demo_day():
    from streamlit.testing.v1 import AppTest

    from src.common import load_config

    demo_day = load_config()["demo"]["day"]
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert at.selectbox(key="w_day").value == demo_day  # default is the demo day, not the first day (2022-09-01)
    at.selectbox(key="w_day").select("2022-09-01").run()
    assert not at.exception, at.exception
    md = " ".join(m.value for m in at.markdown)
    assert at.session_state["day"] == "2022-09-01" and "1 Sep 2022" in md  # the queue switched day
    assert at.session_state["alert_id"] is None  # the old day's alert is no longer selected
    # a fresh session on that day (AppTest reruns only the page script, so the top bar is rebuilt this way)
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60)
    at.session_state["day"] = "2022-09-01"
    at.run()
    assert at.selectbox(key="w_day").value == "2022-09-01"
    _pick_demo(at, "Demo 1")  # a demo pill returns to the demo day and opens the alert
    assert not at.exception, at.exception
    assert at.session_state["day"] == demo_day
    assert "How risky" in " ".join(m.value for m in at.markdown)


# ---------- v2: agent tab helpers ----------
def test_render_citations_v2_marks_facts_and_typologies():
    from src.ui_support import render_citations_v2

    out = render_citations_v2("Fan-out to 865 accounts [F2], consistent with fan-out [T02] [T01, T12].")
    assert ":blue-background[F2]" in out and ":violet-background[T02]" in out
    assert ":violet-background[T01] :violet-background[T12]" in out


def test_requirement_rows_show_value_and_status():
    from src.evidence import Fact
    from src.typology.kb import load_kb
    from src.ui_support import requirement_rows

    t02 = {t.id: t for t in load_kb()}["T02"]
    facts = [Fact(id="F2", text="", values={"n_receivers": 2}, query_name="q", params=[])]
    rows = requirement_rows(t02, facts)
    assert rows[0] == {"requirement": "F2.n_receivers >= 8", "value": "2", "ok": False}
    assert rows[1]["value"] == "not in facts" and rows[1]["ok"] is False
    t05 = {t.id: t for t in load_kb()}["T05"]
    assert requirement_rows(t05, facts)[0] == {"requirement": "needs two_hop_flow evidence", "value": "missing", "ok": False}


@pytest.mark.skipif(not (ROOT / "data/evidence.duckdb").exists(), reason="evidence DB not built")
def test_app_has_v1_and_agent_tabs_and_opens_on_demo_1():
    from streamlit.testing.v1 import AppTest

    from src.common import load_config

    cfg = load_config()
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    at.switch_page("pages/alert.py").run()  # the Alert page opens on Demo 1
    assert not at.exception, at.exception
    labels = [t.label for t in at.tabs]  # depth-first: nested tabs (Evidence facts, ...) are listed too
    # the v2 agent / v1 drafter narratives side by side, then the original tabs under Detailed views
    assert labels[:2] == ["Follow-up agent narrative (v2)", "Narrative drafter (v1)"]
    assert "Investigator (v1)" in labels and "Agent investigation (v2)" in labels
    assert any(cfg["demo"]["alerts"]["high_score_true"] in s.value for s in at.subheader)
    if cfg.get("mode", "v1") == "v1":  # v1 default: the agent tab only explains how to enable it
        assert any("mode: v2" in i.value for i in at.info)


# ---------- v2 agent tab UI fixes ----------
def test_red_flag_citations_render_once():
    from src.ui_support import red_flag_markdown

    out = red_flag_markdown({"text": "Outflows of 3,002,279 USD [F1].", "fact_ids": ["F1"]})
    assert out.count("F1") == 1 and out == "Outflows of 3,002,279 USD :blue-background[F1]."
    # grouped inline cite + an uncited id + a typology cite: each chip exactly once
    out = red_flag_markdown({"text": "Fan-out [F1, F2], like [T02].", "fact_ids": ["F1", "F2", "F3", "F3"]})
    assert [out.count(f"[{i}]") for i in ("F1", "F2", "F3", "T02")] == [1, 1, 1, 1]
    assert out.endswith(" :blue-background[F3]")
    # no inline cite: the fact_ids are the only chips
    assert red_flag_markdown({"text": "Frequent prior alerts.", "fact_ids": ["F5"]}).count("F5") == 1


def test_recorded_red_flags_show_each_citation_once():
    import re

    from src.agents.replay import load_recordings
    from src.ui_support import red_flag_markdown

    recs = load_recordings()
    if not recs:
        pytest.skip("no recordings")
    for r in recs.values():
        for rf in r["state"]["draft"]["narrative"]["red_flags"]:
            chips = re.findall(r"-background\[([FT]\d+)\]", red_flag_markdown(rf))
            assert len(chips) == len(set(chips)), (rf, chips)


def test_numbers_formatted_like_facts_no_exponent():
    from src.evidence import Fact
    from src.typology.kb import load_kb
    from src.ui_support import fmt_num, requirement_rows

    assert [fmt_num(x) for x in (2308420.0, 1e6, 8, 0.5, 12.345)] == ["2,308,420", "1,000,000", "8", "0.5", "12.35"]
    t02 = {t.id: t for t in load_kb()}["T02"]
    facts = [Fact(id="F2", text="", values={"n_receivers": 2308420}, query_name="q", params=[])]
    v = requirement_rows(t02, facts)[0]["value"]
    assert v == "2,308,420" and "e+" not in v


def test_md_table_keeps_long_cells_whole():
    from src.ui_support import md_table

    long = '{"days": 7, "top": 10, "query": "' + "fan-out to many receivers " * 10 + '"}'
    out = md_table([{"params": long, "note": "tool budget reached | x", "facts": "F1, F2, F3, F4"}])
    lines = out.split("\n")
    assert lines[0] == "| params | note | facts |" and len(lines) == 3
    assert long in lines[2] and "tool budget reached \| x" in lines[2] and "F1, F2, F3, F4" in lines[2]


# ---------- v2 tool-call table layout + typology-card chips ----------
def _tool_log():
    q = "few senders 2; fan-out many distinct receivers 8 at 7 banks; outflows " + "x " * 200
    return [
        {"node": "evidence_agent", "tool": "account_legs", "params": {"account": "A", "day": "2022-09-09"},
         "rows": 4, "fact_ids": ["F1", "F2", "F3", "F4"], "latency_s": 0.051},
        {"node": "typology_agent", "tool": "typology_search", "params": {"query": q}, "rows": 3,
         "fact_ids": [], "latency_s": 7.358},
        {"node": "evidence_agent", "tool": "two_hop_flow", "skipped": "tool budget reached"},
    ], q  # fmt: skip


def test_tool_rows_shorten_params_to_40_and_keep_full_query_for_expander():
    from src.ui_support import shorten, tool_calls_rows, typology_queries

    tl, q = _tool_log()
    rows = tool_calls_rows(tl)
    assert list(rows[0]) == ["node", "tool", "params", "rows", "facts", "latency_s", "note"]
    assert rows[0]["params"] == "{}"  # scope params (account/day) left out
    p = rows[1]["params"]
    assert len(p) == 40 and p.endswith("…") and p.startswith('{"query":"few senders 2;')  # compact JSON
    assert typology_queries(tl) == [q]  # the full query goes to the expander
    assert rows[0]["facts"] == "F1, F2, F3, F4" and rows[2]["note"] == "tool budget reached"
    assert shorten("short") == "short"


def test_tool_rows_drop_note_column_when_every_note_is_empty():
    from src.ui_support import llm_calls_rows, tool_calls_rows

    tl, _ = _tool_log()
    rows = tool_calls_rows(tl[:2])
    assert all("note" not in r for r in rows) and list(rows[0])[-1] == "latency_s"
    ll = [{"node": "triage_agent", "model": "m", "latency_s": 1.2, "input_tokens": 1500, "output_tokens": 90,
           "prompt_hash": "abc"}]  # fmt: skip
    assert llm_calls_rows(ll) == [{"node": "triage_agent", "model": "m", "latency_s": 1.2, "input_tokens": 1500,
                                   "output_tokens": 90}]  # fmt: skip


def test_requirement_chip_does_not_break_mid_word():
    from src.ui_support import requirement_html

    out = requirement_html({"requirement": "F3.in_2d_usd >= 1,000,000", "value": "2,308,421", "ok": True})
    assert out.startswith("✅ <code") and "F3.in_2d_usd &gt;= 1,000,000</code> · 2,308,421" in out
    assert "display:inline-block" in out and "word-break:keep-all" in out and "overflow-wrap:normal" in out


def test_router_reloads_stale_app_modules():
    """A server started before an update keeps old helper modules (seen as 'cannot import name BANDS' and a
    duplicate decision_bar key). The router reloads them: simulate an old app.labels without BANDS."""
    from streamlit.testing.v1 import AppTest

    import app.labels as labels

    bands = labels.BANDS
    del labels.BANDS
    labels.__dict__.pop("_sa_mtime", None)  # loaded before the router's stamp existed
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    assert labels.BANDS == bands
