"""Narrative eval: sampling and the summary rates (no network)."""

import polars as pl

from eval.narrative_eval import classify, pick_sample, summarise


def test_pick_sample_balanced_and_report_only():
    a = pl.DataFrame({
        "alert_id": [f"a{i}" for i in range(40)],
        "period": ["report"] * 30 + ["calibration"] * 10,
        "label": [i % 3 == 0 for i in range(40)],
        "score": [float(i) for i in range(40)], "max_usd": [1.0] * 40,
    }).with_columns(pl.col("label").cast(pl.Int8))  # fmt: skip
    s = pick_sample(a, 6)
    assert s["label"].sum() == 3 and s.height == 6
    assert set(s["alert_id"]) <= {f"a{i}" for i in range(30)}
    true_scores = s.filter(pl.col("label") == 1)["score"].to_list()
    assert min(true_scores) == 0.0 and max(true_scores) == 27.0  # spread over the score range


def _row(status, first=(), errors=(), label=1):
    return {"alert_id": "x", "label": label, "score": 50, "status": status, "attempts": 1 if status == "passed" else 2,
            "typology": "fan-in", "first_try_errors": list(first), "errors": list(errors),
            "latency_s": 2.0, "input_tokens": 900, "output_tokens": 200}


def test_summarise_rates():
    rows = [
        _row("passed"),
        _row("repaired", first=["summary: number 48000 does not match any value in the cited facts"]),
        _row("blocked", first=["red_flag 1: no fact cited"], errors=["red_flag 1: no fact cited"], label=0),
        _row("unavailable", label=0),
    ]
    s = summarise(rows)
    assert s["n_answered"] == 3 and s["n_unavailable"] == 1
    assert s["first_try_pass_rate"] == round(1 / 3, 4)
    assert s["pass_rate_after_repair"] == round(2 / 3, 4)
    assert s["blocked_rate"] == round(1 / 3, 4)
    assert s["first_try_numeric_error_rate"] == round(1 / 3, 4)
    assert s["first_try_citation_error_rate"] == round(1 / 3, 4)
    assert s["shown_numeric_error_rate"] == 0
    assert s["by_label"]["true"]["n"] == 2


def test_classify():
    c = classify(["red_flag 2: cites unknown fact F9", "banned phrase: 'file a SAR'"])
    assert c["citation"] and c["banned"] and not c["numeric"]
