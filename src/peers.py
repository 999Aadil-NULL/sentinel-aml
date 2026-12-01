"""v2 step 1: GMM peer groups (docs/V2_PLAN.md §2). No labels are read in this module.

  python -m src.peers      # fit on calibration days, score every alert -> data/peers_alerts.parquet,
                           # models/peers_gmm.joblib, results/peers_summary.json

Profile vector (one per account, calibration days only; also one per account-day over a trailing window):
  log1p mean daily txn count in / out · log1p mean daily USD in / out · log1p mean distinct senders /
  receivers · median daily outflow/inflow ratio (capped) · share of each payment format ·
  cross-currency share (self-transfers excluded) · active-day fraction.
Scaled with RobustScaler; GaussianMixture(full) on a seeded account sample; K by lowest BIC.

Alert scoring uses the alert day + the previous (window_days - 1) days only: no future data.
misalignment = -log-likelihood under the assigned component; misalignment_pct = its percentile among
calibration account-days assigned to the same component.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Any

import joblib
import numpy as np
import polars as pl
from sklearn.mixture import GaussianMixture
from sklearn.preprocessing import RobustScaler

from src.common import ROOT, load_config, meta, write_json
from src.rules import legs
from src.split import period_bounds

FORMATS = ["ACH", "Bitcoin", "Cash", "Cheque", "Credit Card", "Reinvestment", "Wire"]
FEATURES = [
    "n_in", "n_out", "usd_in", "usd_out", "senders", "receivers", "out_in_ratio",
    *[f"share_{f.replace(' ', '_')}" for f in FORMATS], "xccy_share", "active_frac",
]  # fmt: skip
LABELS = {  # readable names for F7's "largest deviations"
    "n_in": "incoming transfers", "n_out": "outgoing transfers", "usd_in": "USD received",
    "usd_out": "USD sent", "senders": "distinct senders", "receivers": "distinct receivers",
    "out_in_ratio": "outflow/inflow ratio", "xccy_share": "cross-currency share",
    "active_frac": "active-day share",
    **{f"share_{f.replace(' ', '_')}": f"{f} share" for f in FORMATS},
}  # fmt: skip
INSUFFICIENT = -1  # peer_group for accounts with too little history
MODEL_PATH = ROOT / "models/peers_gmm.joblib"
PEERS_PATH = ROOT / "data/peers_alerts.parquet"


# ---------- features ----------
def daily_stats(trans: pl.DataFrame | pl.LazyFrame, ratio_cap: float) -> pl.DataFrame:
    """One row per active (account, day). Flows/counterparties exclude self-transfers."""
    lg = legs(trans)
    ext = ~pl.col("is_self")
    is_in, is_out = pl.col("direction") == "in", pl.col("direction") == "out"
    d = lg.group_by(["account_id", "day"]).agg(
        (is_in & ext).sum().alias("n_in"),
        (is_out & ext).sum().alias("n_out"),
        pl.col("amount_usd").filter(is_in & ext).sum().alias("usd_in"),
        pl.col("amount_usd").filter(is_out & ext).sum().alias("usd_out"),
        pl.col("counterparty").filter(is_in & ext).n_unique().alias("senders"),
        pl.col("counterparty").filter(is_out & ext).n_unique().alias("receivers"),
        *[(pl.col("payment_format") == f).sum().alias(f"fmt_{f.replace(' ', '_')}") for f in FORMATS],
        (pl.col("is_xccy") & ext).sum().alias("n_xccy_ext"),
        ext.sum().alias("n_ext"),
        pl.len().alias("n_all"),
    )
    ratio = (
        pl.when(pl.col("usd_in") > 0)
        .then((pl.col("usd_out") / pl.col("usd_in")).clip(upper_bound=ratio_cap))
        .when(pl.col("usd_out") > 0)
        .then(pl.lit(float(ratio_cap)))
        .otherwise(0.0)
    )
    return d.with_columns(ratio.alias("ratio")).collect()


def _aggregate(rows: pl.LazyFrame | pl.DataFrame, keys: list[str]) -> pl.LazyFrame:
    """Daily rows -> one feature vector per key (account, or account + target day)."""
    fmt_cols = [f"fmt_{f.replace(' ', '_')}" for f in FORMATS]
    return (
        rows.lazy()
        .group_by(keys)
        .agg(
            *[
                pl.col(c).mean().log1p().alias(n)
                for c, n in [
                    ("n_in", "n_in"),
                    ("n_out", "n_out"),
                    ("usd_in", "usd_in"),
                    ("usd_out", "usd_out"),
                    ("senders", "senders"),
                    ("receivers", "receivers"),
                ]
            ],
            pl.col("ratio").median().alias("out_in_ratio"),
            *[pl.col(c).sum().alias(c) for c in fmt_cols],
            pl.col("n_all").sum().alias("n_all"),
            pl.col("n_xccy_ext").sum().alias("n_xccy_ext"),
            pl.col("n_ext").sum().alias("n_ext"),
            pl.len().alias("active_days"),
        )
        .with_columns(
            *[(pl.col(c) / pl.col("n_all")).alias(f"share_{c[4:]}") for c in fmt_cols],
            pl.when(pl.col("n_ext") > 0)
            .then(pl.col("n_xccy_ext") / pl.col("n_ext"))
            .otherwise(0.0)
            .alias("xccy_share"),
        )  # fmt: skip
    )


def account_profiles(daily: pl.DataFrame, start: dt.date, end: dt.date) -> pl.DataFrame:
    """One vector per account from its active days in [start, end] (the calibration period)."""
    n_days = (end - start).days + 1
    rows = daily.filter(pl.col("day").is_between(start, end))
    return (
        _aggregate(rows, ["account_id"])
        .with_columns((pl.col("active_days") / n_days).alias("active_frac"))
        .collect()
    )


def window_vectors(
    daily: pl.DataFrame, targets: pl.DataFrame, window: int, first_day: dt.date
) -> pl.DataFrame:
    """Vector per (account_id, day) in `targets` from that day and the previous window-1 days only.

    Built by shifting each daily row forward by k = 0..window-1 days and keeping only the target
    account-days, so a row can contribute to the same day or LATER targets, never earlier ones.
    """
    t = targets.select("account_id", "day").unique()
    parts = []
    for k in range(window):
        shifted = daily.lazy().with_columns((pl.col("day") + pl.duration(days=k)).alias("target_day"))
        parts.append(shifted.join(t.lazy().rename({"day": "target_day"}), on=["account_id", "target_day"],
                                  how="semi"))  # fmt: skip
    rows = pl.concat(parts)
    v = _aggregate(rows, ["account_id", "target_day"]).collect().rename({"target_day": "day"})
    # denominator: days in the window that exist in the data (the data starts on first_day)
    denom = pl.min_horizontal(pl.lit(window), (pl.col("day") - pl.lit(first_day)).dt.total_days() + 1)
    return v.with_columns((pl.col("active_days") / denom).alias("active_frac"))


# ---------- model ----------
def fit(X: np.ndarray, k_grid: list[int], seed: int) -> tuple[GaussianMixture, dict[int, float]]:
    """Fit one full-covariance GMM per K; return the lowest-BIC model and the BIC curve."""
    bic, models = {}, {}
    for k in k_grid:
        g = GaussianMixture(n_components=k, covariance_type="full", random_state=seed, reg_covar=1e-4,
                            n_init=1, max_iter=300)  # fmt: skip
        g.fit(X)
        bic[k], models[k] = float(g.bic(X)), g
    best = min(bic, key=bic.get)
    return models[best], bic


def component_logpdf(g: GaussianMixture, X: np.ndarray, comp: np.ndarray) -> np.ndarray:
    """log N(x | mu_c, Sigma_c) for each row under its own component c (no mixture weight)."""
    out = np.empty(len(X))
    d = X.shape[1]
    for c in np.unique(comp):
        m = comp == c
        pc = g.precisions_cholesky_[c]
        y = (X[m] - g.means_[c]) @ pc
        out[m] = -0.5 * (d * math.log(2 * math.pi) + (y**2).sum(1)) + np.log(np.diag(pc)).sum()
    return out


def percentile(ref_sorted: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Percent of reference values <= each value (0-100)."""
    if len(ref_sorted) == 0:
        return np.full(len(values), np.nan)
    return 100.0 * np.searchsorted(ref_sorted, values, side="right") / len(ref_sorted)


def name_groups(centroids_raw: pl.DataFrame, centroids_scaled: np.ndarray | None = None) -> list[str]:
    """Automatic, readable group names from centroids (raw feature space). With the scaled centroids,
    each name also gets the group's most distinctive feature, so names are unique in practice."""
    names = []
    for r in centroids_raw.iter_rows(named=True):
        tx = math.expm1(r["n_in"]) + math.expm1(r["n_out"])
        snd, rcv = math.expm1(r["senders"]), math.expm1(r["receivers"])
        vol = "low-volume" if tx < 2 else "mid-volume" if tx < 10 else "high-volume"
        if rcv >= 5 and rcv > 2 * snd:
            shape = "fan-out hubs"
        elif snd >= 5 and snd > 2 * rcv:
            shape = "fan-in collectors"
        elif r["out_in_ratio"] >= 5:
            shape = "net senders"
        elif r["out_in_ratio"] <= 0.2:
            shape = "net receivers"
        else:
            shape = "balanced"
        shares = {f: r[f"share_{f.replace(' ', '_')}"] for f in FORMATS}
        top = max(shares, key=shares.get)
        chan = f"{top}-led" if shares[top] >= 0.5 else "mixed formats"
        if r["xccy_share"] >= 0.2:
            chan += ", cross-currency"
        name = f"{vol} {shape}, {chan}"
        names.append(name)
    if centroids_scaled is None:
        return names
    # add the most distinctive feature(s) until every name is unique
    order = np.argsort(-np.abs(centroids_scaled), axis=1)
    extra = [[] for _ in names]
    for depth in range(centroids_scaled.shape[1]):
        full = [n + " · " + ", ".join(e) if e else n for n, e in zip(names, extra, strict=True)]
        if depth > 0 and len(set(full)) == len(full):
            return full
        dup = {n for n in full if full.count(n) > 1} if depth > 0 else set(full)
        for gi, n in enumerate(full):
            if n in dup:
                j = int(order[gi, depth])
                extra[gi].append(f"{'high' if centroids_scaled[gi, j] > 0 else 'low'} {LABELS[FEATURES[j]]}")
    return names


def score(g, scaler, X_raw: np.ndarray) -> dict[str, np.ndarray]:
    X = scaler.transform(X_raw)
    resp = g.predict_proba(X)
    order = np.argsort(-resp, axis=1)
    comp = order[:, 0]
    mis = -component_logpdf(g, X, comp)
    sd = np.sqrt(np.stack([np.diag(g.covariances_[c]) for c in range(g.n_components)]))
    z = (X - g.means_[comp]) / sd[comp]
    return {"comp": comp, "resp1": resp[np.arange(len(X)), comp], "comp2": order[:, 1],
            "resp2": resp[np.arange(len(X)), order[:, 1]], "misalignment": mis, "z": z}  # fmt: skip


def peer_points(pct: float | None, pts: dict[str, int]) -> int:
    if pct is None or (isinstance(pct, float) and math.isnan(pct)):
        return 0
    return pts["p99"] if pct >= 99 else pts["p95"] if pct >= 95 else pts["p90"] if pct >= 90 else 0


# ---------- pipeline ----------
def run() -> None:
    cfg = load_config()
    pc = cfg["peers"]
    c0, c1 = period_bounds(cfg)["calibration"]
    trans = pl.scan_parquet(ROOT / cfg["paths"]["trans"])
    first_day = trans.select(pl.col("day").min()).collect().item()
    daily = daily_stats(trans, pc["ratio_cap"])
    print(f"daily account-days: {daily.height:,}")

    prof = account_profiles(daily, c0, c1)
    enough = prof.filter(pl.col("active_days") >= pc["min_active_days"])
    print(
        f"calibration accounts: {prof.height:,}; "
        f"with >= {pc['min_active_days']} active days: {enough.height:,}"
    )
    # sort first: group_by output order is not deterministic, so an unsorted seeded sample would vary
    enough = enough.sort("account_id")
    sample = enough.sample(n=min(pc["sample_size"], enough.height), seed=pc["seed"])
    scaler = RobustScaler().fit(sample.select(FEATURES).to_numpy())
    g, bic = fit(scaler.transform(sample.select(FEATURES).to_numpy()), pc["k_grid"], pc["seed"])
    print("BIC:", {k: round(v) for k, v in bic.items()}, "-> K =", g.n_components)

    # group sizes/names from ALL calibration accounts with enough history
    prof_s = score(g, scaler, enough.select(FEATURES).to_numpy())
    sizes = np.bincount(prof_s["comp"], minlength=g.n_components)
    centroids = pl.DataFrame(scaler.inverse_transform(g.means_), schema=FEATURES, orient="row")
    names = name_groups(centroids, g.means_)

    # reference distribution: calibration account-days (trailing windows), per component
    cal_days = daily.filter(pl.col("day").is_between(c0, c1)).select("account_id", "day")
    ref = window_vectors(daily, cal_days, pc["window_days"], first_day)
    ref = ref.filter(pl.col("active_days") >= pc["min_active_days"])
    ref_s = score(g, scaler, ref.select(FEATURES).to_numpy())
    ref_sorted = {c: np.sort(ref_s["misalignment"][ref_s["comp"] == c]) for c in range(g.n_components)}

    # score every alert account-day (both periods), label-free
    alerts = pl.read_parquet(ROOT / cfg["paths"]["alerts"]).select("alert_id", "account_id", "day")
    wv = window_vectors(daily, alerts, pc["window_days"], first_day)
    al = alerts.join(wv, on=["account_id", "day"], how="left")
    ok = (al["active_days"].fill_null(0) >= pc["min_active_days"]).to_numpy()
    s = score(g, scaler, al.filter(pl.Series(ok)).select(FEATURES).to_numpy())
    n = al.height
    comp = np.full(n, INSUFFICIENT)
    comp[ok] = s["comp"]
    pct = np.full(n, np.nan)
    pct[ok] = [
        percentile(ref_sorted[c], np.array([m]))[0] for c, m in zip(s["comp"], s["misalignment"], strict=True)
    ]
    cols: dict[str, Any] = {"peer_group": comp, "misalignment_pct": pct}
    for name, arr, fill in (("resp1", s["resp1"], np.nan), ("peer_group2", s["comp2"], INSUFFICIENT),
                            ("resp2", s["resp2"], np.nan),
                            ("misalignment", s["misalignment"], np.nan)):  # fmt: skip
        full = np.full(n, fill, dtype=float)
        full[ok] = arr
        cols[name] = full
    top = np.argsort(-np.abs(s["z"]), axis=1)[:, :3]
    for j in range(3):
        f = np.full(n, None, dtype=object)
        zz = np.full(n, np.nan)
        f[ok] = [FEATURES[i] for i in top[:, j]]
        zz[ok] = s["z"][np.arange(len(top)), top[:, j]]
        cols[f"dev{j + 1}_feature"], cols[f"dev{j + 1}_z"] = f, zz
    share = 100 * sizes / sizes.sum()
    out = al.select("alert_id").with_columns(
        pl.Series("peer_group", cols["peer_group"]).cast(pl.Int32),
        pl.Series("peer_name", [names[c] if c >= 0 else "insufficient_history" for c in comp]),
        pl.Series("group_share_pct", [round(float(share[c]), 1) if c >= 0 else None for c in comp]),
        pl.Series("misalignment_pct", cols["misalignment_pct"]).fill_nan(None),
        pl.Series("misalignment", cols["misalignment"]).fill_nan(None),
        pl.Series("resp1", cols["resp1"]).fill_nan(None),
        pl.Series("peer_group2", cols["peer_group2"]).cast(pl.Int32),
        pl.Series("resp2", cols["resp2"]).fill_nan(None),
        *[pl.Series(f"dev{j}_feature", list(cols[f"dev{j}_feature"]), dtype=pl.String) for j in (1, 2, 3)],
        *[pl.Series(f"dev{j}_z", cols[f"dev{j}_z"]).fill_nan(None) for j in (1, 2, 3)],
    )
    out = out.with_columns(
        pl.col("misalignment_pct").map_elements(lambda p: peer_points(p, pc["points"]), return_dtype=pl.Int32)
        .fill_null(0).alias("peer_points")
    )  # fmt: skip
    PEERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    out.write_parquet(PEERS_PATH)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"gmm": g, "scaler": scaler, "features": FEATURES, "names": names,
                 "ref_sorted": ref_sorted, "sizes": sizes}, MODEL_PATH)  # fmt: skip

    groups = [
        {"group": f"P{c}", "name": names[c], "accounts": int(sizes[c]),
         "share_pct": round(float(share[c]), 2),
         "reference_account_days": int(len(ref_sorted[c])),
         "centroid": {k: round(float(v), 3) for k, v in centroids.row(c, named=True).items()}}
        for c in range(g.n_components)
    ]  # fmt: skip
    summary = {
        "meta": meta(cfg),
        "labels_used": False,
        "fit": {
            "accounts_calibration": prof.height,
            "accounts_with_history": enough.height,
            "sample": sample.height,
            "seed": pc["seed"],
            "features": FEATURES,
            "bic": {str(k): v for k, v in bic.items()},
            "k_chosen": g.n_components,
        },  # fmt: skip
        "groups": groups,
        "reference_account_days": ref.height,
        "alerts": {
            "scored": int(ok.sum()),
            "insufficient_history": int((~ok).sum()),
            "peer_points_counts": {
                str(k): v for k, v in out.group_by("peer_points").len().sort("peer_points").rows()
            },
        },  # fmt: skip
    }
    write_json("results/peers_summary.json", summary)
    print(f"K={g.n_components}; alerts scored {int(ok.sum()):,}, insufficient history {int((~ok).sum()):,}")
    for gr in groups:
        print(f"  {gr['group']:>4} {gr['share_pct']:6.2f}%  {gr['name']}")


if __name__ == "__main__":
    run()
