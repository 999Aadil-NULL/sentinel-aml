"""Scorecard on a known example; recall-constrained metric on a hand-computed toy; fixture end-to-end smoke."""

import datetime as dt

import numpy as np
import polars as pl
import pytest

from src.evaluate import evaluate, recall_cut
from src.score import max_points, score_alerts

CFG = {
    "rules": {"enabled": ["R1_LARGE", "R3_FANIN", "R4_FANOUT", "R5_PASSTHRU"]},
    "scorecard": {
        "version": "test", "rule_points": {"R5_PASSTHRU": 4, "R3_FANIN": 3, "R4_FANOUT": 3, "R1_LARGE": 2},
        "multi_rule_min": 2, "multi_rule_points": 2, "counterparties_high": 10, "counterparties_high_points": 2,
        "counterparties_mid": 5, "counterparties_mid_points": 1, "xccy_or_high_risk_points": 1,
        "recent_alert_days": 3, "recent_alert_points": 1,
    },
}  # fmt: skip


def alert(acct, day, **kw):
    base = dict(account_id=acct, day=dt.date(2022, 9, day), R1_LARGE=False, R3_FANIN=False, R4_FANOUT=False,
                R5_PASSTHRU=False, n_rules=0, n_senders=0, n_receivers=0, n_counterparties=0,
                n_xccy_or_high_risk=0, max_usd=100.0, in_48h=0.0, out_48h=0.0)  # fmt: skip
    return base | kw


def test_max_points():
    assert max_points(CFG["scorecard"], CFG["rules"]["enabled"]) == 4 + 3 + 3 + 2 + 2 + 2 + 1 + 1  # 18


def test_scorecard_known_example():
    rows = [
        # day 1: A alerted on R1 only, few counterparties -> 2 pts
        alert("A", 1, R1_LARGE=True, n_rules=1, n_counterparties=1, max_usd=150_000.0),
        # day 3: A fan-in + pass-through, 12 counterparties, 1 bitcoin txn, alerted 2 days ago
        alert(
            "A",
            3,
            R3_FANIN=True,
            R5_PASSTHRU=True,
            n_rules=2,
            n_senders=11,
            n_counterparties=12,
            n_xccy_or_high_risk=1,
            in_48h=10_000.0,
            out_48h=9_400.0,
        ),  # fmt: skip
        # day 3: B fan-out with 6 counterparties -> 3 + 1
        alert("B", 3, R4_FANOUT=True, n_rules=1, n_receivers=6, n_counterparties=6),
    ]
    out = score_alerts(pl.DataFrame(rows), CFG).sort(["account_id", "day"])
    pts = out["points"].to_list()
    # A day3: R5 4 + R3 3 + multi 2 + cp>=10 2 + xccy 1 + recent 1 = 13
    assert pts == [2, 13, 4]
    assert out["score"].to_list() == pytest.approx([round(100 * p / 18, 1) for p in pts])
    a3 = out.row(1, named=True)
    assert a3["recent_alert"] is True
    assert a3["top_reason"] == "Pass-through: 94% of 10,000 USD inflow sent out within 2 days"
    assert "11 distinct senders" in " ".join(a3["reasons"])
    assert out.row(0, named=True)["recent_alert"] is False  # only looks backwards


def test_scorecard_ignores_labels():
    rows = [alert("A", 1, R1_LARGE=True, n_rules=1)]
    a = score_alerts(pl.DataFrame(rows).with_columns(pl.lit(1).alias("label")), CFG)
    b = score_alerts(pl.DataFrame(rows).with_columns(pl.lit(0).alias("label")), CFG)
    assert a["score"].to_list() == b["score"].to_list()


def test_recall_cut_toy():
    # ranked labels: T F T F F T F F F F  -> 3 positives, 7 negatives
    y = np.array([1, 0, 1, 0, 0, 1, 0, 0, 0, 0])
    c100 = recall_cut(y, 1.0)  # need all 3 -> prefix of 6 (contains 3 FP); FP below = 4
    assert c100["k"] == 6 and c100["fp_deferred"] == 4
    assert c100["fp_deferred_share"] == pytest.approx(4 / 7)
    assert c100["alerts_deferred_share"] == pytest.approx(4 / 10)
    c66 = recall_cut(y, 0.66)  # ceil(0.66*3)=2 -> prefix of 3 -> FP below = 6
    assert c66["k"] == 3 and c66["fp_deferred"] == 6
    c95 = recall_cut(y, 0.95)  # ceil(2.85)=3 -> same as 100%
    assert c95["k"] == 6
    worst = recall_cut(np.array([0, 0, 1]), 1.0)  # positive last -> nothing deferred
    assert worst["fp_deferred"] == 0 and worst["fp_deferred_share"] == 0.0


def test_evaluate_uses_report_days_only():
    rows = []
    for i in range(20):
        rows.append(dict(alert_id=f"c{i}", day=dt.date(2022, 9, 1), period="calibration", label=1,
                         score=0.0, max_usd=1.0))  # fmt: skip
    for i in range(10):
        rows.append(dict(alert_id=f"r{i}", day=dt.date(2022, 9, 5), period="report", label=int(i < 2),
                         score=float(10 - i), max_usd=float(i)))  # fmt: skip
    cfg = {"eval": {"minutes_per_alert": 30, "recall_levels": [1.0], "capacity_per_day": 2, "random_seed": 1}}
    res = evaluate(pl.DataFrame(rows), cfg)
    assert res["alerts"] == 10 and res["true_alerts"] == 2
    assert res["pr_auc"]["scorecard"] == pytest.approx(1.0)  # positives ranked first
    assert res["recall_cut"]["scorecard"]["1.00"]["fp_deferred"] == 8
    assert res["recall_cut"]["amount"]["1.00"]["fp_deferred"] == 0  # amount order puts positives last
    # hours = 8/10 deferred * 1000 * 30/60
    assert res["recall_cut"]["scorecard"]["1.00"]["analyst_hours_saved_per_1000_alerts"] == pytest.approx(
        400.0
    )
    assert res["precision_at_k_per_day"]["scorecard"]["mean"] == 1.0
    assert res["precision_at_k_per_day"]["amount"]["mean"] == 0.0


def test_pipeline_smoke_on_fixture():
    """ingest -> rules -> scorecard -> labels -> evaluation runs end to end on the 50-row fixture."""
    from pathlib import Path

    from src.alerts import build_alerts, calibrate
    from src.common import load_config
    from src.ingest import add_usd, derive_fx, read_trans_csv

    t = read_trans_csv(Path(__file__).parent / "fixtures" / "trans_50.csv")
    t = add_usd(t, derive_fx(t)["units_per_usd"])
    cfg = load_config()
    cfg["periods"] = {"calibration": ["2022-09-01", "2022-09-01"], "report": ["2022-09-02", "2022-09-03"]}
    # fixture-scale thresholds: independent of the calibrated production values in config.yaml
    cfg["rules"] |= {"fanin_min": 4, "fanout_min": 2, "passthru_min_in_usd": 5_000, "large_usd": 100_000}
    alerts, active = build_alerts(t, cfg)
    hub = alerts.filter((pl.col("account_id") == "70_FANIN01") & (pl.col("day") == dt.date(2022, 9, 2))).row(
        0, named=True
    )
    assert {"R3_FANIN", "R4_FANOUT", "R5_PASSTHRU"} <= set(hub["rules_fired"])
    assert hub["label"] == 1 and hub["period"] == "report" and hub["score"] > 50
    res = evaluate(alerts, cfg)
    assert res["true_alerts"] >= 1 and 0 <= res["pr_auc"]["scorecard"] <= 1
    calibrate(t, cfg)  # prints volumes; must not fail
