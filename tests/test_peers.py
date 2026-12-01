"""v2 step 1: GMM peer groups (V2_PLAN §2). Tiny fixtures, no data files needed except where skipped."""

import datetime as dt

import numpy as np
import polars as pl

from src.peers import (
    FEATURES,
    account_profiles,
    daily_stats,
    fit,
    name_groups,
    peer_points,
    percentile,
    score,
    window_vectors,
)

D = dt.date(2022, 9, 1)


def tx(src, dst, usd, day, fmt="ACH", pc="US Dollar", rc="US Dollar"):
    return {"src": src, "dst": dst, "amount_usd": float(usd), "payment_format": fmt, "payment_currency": pc,
            "receiving_currency": rc, "day": D + dt.timedelta(days=day - 1), "txn_id": 0,
            "ts": dt.datetime(2022, 9, day), "is_laundering": 0}  # fmt: skip


def frame(rows):
    return pl.DataFrame(rows).with_columns(pl.col("is_laundering").cast(pl.Int8))


BASE = [tx("A", "B", 100, 1), tx("C", "A", 50, 1), tx("A", "B", 200, 2), tx("A", "A", 70, 2, pc="Euro")]


def vec(rows, account="A", day=2, window=7):
    daily = daily_stats(frame(rows), ratio_cap=10)
    t = pl.DataFrame({"account_id": [account], "day": [D + dt.timedelta(days=day - 1)]})
    return window_vectors(daily, t, window, D).row(0, named=True)


def test_window_vector_uses_no_future_data():
    before = vec(BASE)
    future = vec(BASE + [tx("A", "Z", 9_999_999, 3, fmt="Bitcoin"), tx("Q", "A", 5, 3)])
    assert before == future
    assert before["active_days"] == 2 and before["active_frac"] == 1.0  # data starts day 1: window = 2 days


def test_window_vector_values_and_self_transfers():
    v = vec(BASE)
    assert v["n_out"] == np.log1p(1.0)  # mean daily external outgoing count over 2 active days: (1 + 1) / 2
    assert v["xccy_share"] == 0.0  # the only currency change is a self-transfer: excluded
    assert abs(v["share_ACH"] - 1.0) < 1e-9


def test_insufficient_history_gets_no_peer_points():
    one_day = vec([tx("A", "B", 100, 1)], day=1)
    assert one_day["active_days"] == 1  # < min_active_days (2) -> insufficient_history in src.peers
    assert peer_points(None, {"p99": 3, "p95": 2, "p90": 1}) == 0
    assert peer_points(float("nan"), {"p99": 3, "p95": 2, "p90": 1}) == 0


def test_peer_points_thresholds():
    pts = {"p99": 3, "p95": 2, "p90": 1}
    assert [peer_points(p, pts) for p in (89.9, 90.0, 95.0, 98.9, 99.0, 100.0)] == [0, 1, 2, 2, 3, 3]


def test_percentile():
    ref = np.sort(np.array([1.0, 2.0, 3.0, 4.0]))
    assert list(percentile(ref, np.array([0.5, 2.5, 4.0, 9.0]))) == [0.0, 50.0, 100.0, 100.0]
    assert np.isnan(percentile(np.array([]), np.array([1.0]))[0])


def _blobs(seed=0):
    rng = np.random.default_rng(seed)
    a = rng.normal(0, 1, (300, len(FEATURES)))
    b = rng.normal(6, 1, (300, len(FEATURES)))
    return np.vstack([a, b])


def test_fit_is_deterministic_and_bic_picks_two_blobs():
    X = _blobs()
    g1, bic1 = fit(X, [1, 2, 4], seed=42)
    g2, bic2 = fit(X, [1, 2, 4], seed=42)
    assert bic1 == bic2 and np.allclose(g1.means_, g2.means_)
    assert g1.n_components == 2


def test_score_assigns_and_flags_outliers():
    from sklearn.preprocessing import FunctionTransformer

    X = _blobs()
    g, _ = fit(X, [2], seed=42)
    ident = FunctionTransformer().fit(X)
    s = score(g, ident, np.vstack([np.zeros(len(FEATURES)), np.full(len(FEATURES), 20.0)]))
    assert s["misalignment"][1] > s["misalignment"][0]  # far from every component -> more misaligned
    assert s["resp1"][0] > 0.99


def test_group_names_are_unique():
    raw = pl.DataFrame([{f: 0.0 for f in FEATURES} | {"share_ACH": 1.0}] * 3)
    scaled = np.array([[1.0] + [0.0] * (len(FEATURES) - 1), [0.0, 2.0] + [0.0] * (len(FEATURES) - 2),
                       [0.0, 0.0, -3.0] + [0.0] * (len(FEATURES) - 3)])  # fmt: skip
    names = name_groups(raw, scaled)
    assert len(set(names)) == 3


def test_account_profiles_calibration_only():
    rows = BASE + [tx("A", "B", 1_000_000, 8)]  # day 8 is outside a Sep 1-6 calibration window
    p = account_profiles(daily_stats(frame(rows), 10), D, D + dt.timedelta(days=5))
    a = p.filter(pl.col("account_id") == "A").row(0, named=True)
    assert a["active_days"] == 2 and abs(a["active_frac"] - 2 / 6) < 1e-9
    assert a["usd_out"] == np.log1p(150.0)  # (100 + 200) / 2; day 8 excluded


def test_v2_scores_add_peer_points_without_touching_v1_score():
    from src.common import load_config
    from src.evaluate_v2 import add_v2_scores

    cfg = load_config()
    alerts = pl.DataFrame({"alert_id": ["a", "b", "c"], "points": [4, 4, 4], "score": [22.2, 22.2, 22.2]})
    peers = pl.DataFrame({"alert_id": ["a", "b"], "peer_points": [3, 0], "misalignment_pct": [99.5, 10.0]})
    out = add_v2_scores(alerts, peers, cfg).sort("alert_id")
    assert out["score"].to_list() == [22.2, 22.2, 22.2]  # v1.1 score unchanged
    assert out["score_v2"][0] > out["score_v2"][1] == out["score_v2"][2]  # c: no peer row -> 0 points
    assert out["peer_key"].to_list() == [99.5, 10.0, -1.0]  # insufficient history ranks last
