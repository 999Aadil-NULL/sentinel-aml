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


@pytest.mark.skipif(not (ROOT / "data/evidence.duckdb").exists(), reason="evidence DB not built")
def test_app_smoke_opens_on_demo_day():
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    from src.common import load_config

    demo_day = load_config()["demo"]["day"]
    assert at.selectbox[0].value == demo_day
    assert any("Demo 1" in b.label for b in at.button)
    # clicking a demo alert opens it and shows its cached narrative + model + status
    next(b for b in at.button if "Demo 1" in b.label).click().run()
    assert not at.exception, at.exception
    md = " ".join(m.value for m in at.markdown)
    assert "cached" in md and "model:" in md and "Passed validation" in md
    assert ":blue-background[F" in md  # citations rendered


@pytest.mark.skipif(not (ROOT / "data/evidence.duckdb").exists(), reason="evidence DB not built")
def test_app_day_picker_switches_and_demo_button_returns_to_demo_day():
    from streamlit.testing.v1 import AppTest

    from src.common import load_config

    demo_day = load_config()["demo"]["day"]
    at = AppTest.from_file(str(ROOT / "app/streamlit_app.py"), default_timeout=60).run()
    assert at.selectbox[0].value == demo_day  # default is the demo day, not the first day (2022-09-01)
    at.selectbox[0].select("2022-09-01").run()
    assert not at.exception, at.exception
    assert at.selectbox[0].value == "2022-09-01" and "2022-09-01" in at.subheader[0].value
    next(b for b in at.button if "Demo 1" in b.label).click().run()
    assert at.selectbox[0].value == demo_day and demo_day in at.subheader[0].value
