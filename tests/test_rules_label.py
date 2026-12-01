"""Rule logic on tiny hand-made fixtures (one positive, one negative per rule), labelling, period boundary."""

import datetime as dt

import polars as pl
import pytest

from src.label import label_alerts, pattern_coverage, rule_coverage
from src.rules import generate_alerts
from src.split import period_bounds, period_expr

R = {
    "large_usd": 100_000, "ctr_usd": 10_000, "struct_min_count": 3, "fanin_min": 3, "fanout_min": 3,
    "passthru_min_in_usd": 5_000, "passthru_ratio": 0.9, "xccy_min_usd": 10_000,
    "high_risk_formats": ["Bitcoin"], "newcp_min": 3,
}  # fmt: skip
D0 = dt.datetime(2022, 9, 1)


def tx(src, dst, usd, day=1, hour=10, fmt="ACH", pc="US Dollar", rc="US Dollar", lab=0):
    return dict(ts=D0.replace(day=day, hour=hour), src=src, dst=dst, amount_usd=float(usd), amount_paid=float(usd),
                amount_received=float(usd), payment_currency=pc, receiving_currency=rc, payment_format=fmt,
                is_laundering=lab)  # fmt: skip


def frame(rows):
    df = pl.DataFrame(rows).with_row_index("txn_id")
    return df.with_columns(pl.col("ts").dt.date().alias("day"), pl.col("is_laundering").cast(pl.Int8))


def fired(rows, account, day=1):
    alerts, _ = generate_alerts(frame(rows), R)
    a = alerts.filter((pl.col("account_id") == account) & (pl.col("day") == dt.date(2022, 9, day)))
    return set(a["rules_fired"].to_list()[0]) if a.height else set()


# background row on day 1 so day 2+ is not the dataset's first day (R7 warm-up)
BG = [tx("bg1", "bg2", 1, day=1)]


def test_r1_large():
    assert "R1_LARGE" in fired([tx("A", "B", 100_000)], "A")
    assert "R1_LARGE" not in fired([tx("A", "B", 99_999)], "A")


def test_r2_structuring():
    pos = [tx("A", f"B{i}", 9_500) for i in range(3)]
    neg = [tx("A", f"B{i}", 9_500) for i in range(2)] + [tx("A", "B9", 10_000)]  # 10k is outside the band
    assert "R2_STRUCT" in fired(pos, "A")
    assert "R2_STRUCT" not in fired(neg, "A")


def test_r3_fanin_ignores_duplicates_and_self():
    assert "R3_FANIN" in fired([tx(f"S{i}", "A", 10) for i in range(3)], "A")
    neg = [tx("S0", "A", 10), tx("S0", "A", 10), tx("S1", "A", 10), tx("A", "A", 10)]
    assert "R3_FANIN" not in fired(neg, "A")


def test_r4_fanout():
    assert "R4_FANOUT" in fired([tx("A", f"R{i}", 10) for i in range(3)], "A")
    assert "R4_FANOUT" not in fired([tx("A", f"R{i}", 10) for i in range(2)], "A")


def test_r5_passthrough_48h():
    pos = [tx("S", "A", 10_000, day=1), tx("A", "R", 9_500, day=2)]  # in yesterday, 95% out today
    neg = [tx("S", "A", 10_000, day=1), tx("A", "R", 5_000, day=2)]  # only 50% out
    assert "R5_PASSTHRU" in fired(pos, "A", day=2)
    assert "R5_PASSTHRU" not in fired(neg, "A", day=2)
    old = [tx("S", "A", 10_000, day=1), tx("A", "R", 9_500, day=3)]  # outside 48 h
    assert "R5_PASSTHRU" not in fired(old, "A", day=3)


def test_r6_xccy_or_high_risk_format():
    assert "R6_XCCY" in fired([tx("A", "B", 20_000, pc="US Dollar", rc="Euro")], "A")
    assert "R6_XCCY" in fired([tx("A", "B", 20_000, fmt="Bitcoin")], "A")
    assert "R6_XCCY" not in fired([tx("A", "B", 5_000, fmt="Bitcoin")], "A")  # below amount
    assert "R6_XCCY" not in fired([tx("A", "B", 20_000)], "A")


def test_r7_new_counterparties_with_warmup():
    pos = BG + [tx("A", f"N{i}", 10, day=2) for i in range(3)]
    assert "R7_NEWCP" in fired(pos, "A", day=2)
    seen = (
        BG + [tx("A", f"N{i}", 10, day=1) for i in range(3)] + [tx("A", f"N{i}", 10, day=2) for i in range(3)]
    )
    assert "R7_NEWCP" not in fired(seen, "A", day=2)
    first_day = [tx("A", f"N{i}", 10, day=1) for i in range(3)]  # no history on the first day
    assert "R7_NEWCP" not in fired(first_day, "A", day=1)


def test_label_within_one_day():
    rows = [
        tx("A", "B", 100_000, day=2),  # alert A on day 2
        tx("X", "A", 5, day=3, lab=1),  # A touches laundering on day 3 -> label 1
        tx("C", "D", 100_000, day=2),  # alert C on day 2
        tx("C", "Y", 5, day=4, lab=1),  # C laundering on day 4 -> outside +/- 1 -> label 0
    ]
    t = frame(rows)
    alerts, _ = generate_alerts(t, R)
    lab = dict(
        label_alerts(alerts, t)
        .filter(pl.col("day") == dt.date(2022, 9, 2))
        .select("account_id", "label")
        .iter_rows()
    )
    # B (receiver of the large txn) is alerted too but never touched laundering -> 0
    assert lab["A"] == 1 and lab["C"] == 0 and lab["B"] == 0


CFG = {"periods": {"calibration": ["2022-09-01", "2022-09-03"], "report": ["2022-09-04", "2022-09-10"]}}


def test_period_boundary():
    days = pl.DataFrame({"day": [dt.date(2022, 9, d) for d in (1, 3, 4, 10, 11)]})
    got = days.with_columns(period_expr(CFG))["period"].to_list()
    assert got == ["calibration", "calibration", "report", "report", None]
    with pytest.raises(AssertionError):  # overlapping periods are rejected
        period_bounds(
            {"periods": {"calibration": ["2022-09-01", "2022-09-04"], "report": ["2022-09-04", "2022-09-06"]}}
        )


def test_coverage():
    rows = [tx("A", "B", 100_000, day=4), tx("A", "Z", 5, day=4, lab=1), tx("Q", "W", 5, day=5, lab=1)]
    t = frame(rows)
    alerts, _ = generate_alerts(t, R)
    lab = label_alerts(alerts, t).with_columns(period_expr(CFG))
    cov = rule_coverage(lab, t, period_expr(CFG))["report"]
    # laundering accounts in the report period: A, Z, Q, W -> only A alerted
    assert cov == {"laundering_accounts": 4, "covered": 1, "coverage": 0.25}
    pats = t.filter(pl.col("is_laundering") == 1).with_columns(
        pl.Series("pattern_id", [0, 1]), pl.Series("pattern_type", ["FAN-IN", "CYCLE"])
    )
    pc = pattern_coverage(lab, pats, period_expr(CFG))["report"]
    assert pc["FAN-IN"]["detected"] == 1 and pc["CYCLE"]["detected"] == 0


def test_disabled_rule_never_fires():
    r = R | {"enabled": ["R3_FANIN"]}
    alerts, _ = generate_alerts(frame([tx("A", "B", 1_000_000)]), r)
    assert alerts.height == 0  # R1 would fire, but it is disabled


def test_xccy_signal_excludes_self_transfers():
    """Regression: 2022-09-01|20_802F6B510 showed '2 cross-currency ... transactions' in its score reasons
    while F4 (self-transfers excluded) said 0. The scorecard signal must exclude self-transfers too."""
    from src.rules import account_day_stats

    rows = [
        tx("A", "A", 500, pc="US Dollar", rc="Australian Dollar"),  # self, cross-currency
        tx("A", "A", 500, fmt="Bitcoin"),  # self, high-risk format
        tx("A", "B", 500),  # external, plain
    ]
    st = account_day_stats(frame(rows), R).collect().filter(pl.col("account_id") == "A")
    assert st["n_xccy_or_high_risk"].to_list() == [0]
    rows.append(tx("C", "A", 500, pc="Euro", rc="US Dollar"))  # external, cross-currency
    st = account_day_stats(frame(rows), R).collect().filter(pl.col("account_id") == "A")
    assert st["n_xccy_or_high_risk"].to_list() == [1]
