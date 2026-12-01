"""UI helpers + a headless smoke run of the Streamlit app (skipped if the real data isn't built)."""

import json
from pathlib import Path

import pytest

from src.ui_support import (
    cache_key,
    flow_figure,
    load_cache,
    render_citations,
    save_cache,
    seed_cache_from_demo,
    short_id,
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
    demo.write_text(json.dumps({"high_score_true": {"result": res},
                                "low_score_false": {"result": res | {"status": "unavailable"}}}))  # fmt: skip
    c = seed_cache_from_demo({}, demo)
    assert list(c) == [cache_key("2022-09-09|1_X", "h1")]  # unavailable results are not cached


def test_flow_figure_builds():
    edges = [{"src": "1_AAAA1111", "dst": "70_HUB", "usd": 1000, "n": 2},
             {"src": "70_HUB", "dst": "12_BBBB2222", "usd": 900, "n": 1}]  # fmt: skip
    fig = flow_figure(edges, "70_HUB")
    assert fig.axes and "70_HUB" in fig.axes[0].get_title()
    assert short_id("1_8001275E0") == "1_75E0"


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
