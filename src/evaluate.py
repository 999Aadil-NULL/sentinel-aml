"""Ranking evaluation on REPORT days only (ARCHITECTURE §6).

Orders compared: scorecard, largest amount, random. Writes results/ranking_eval.json + recall_curve.png.
Ties in the scorecard are broken by largest amount (label-free), then alert_id, so the order is deterministic.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl
from sklearn.metrics import average_precision_score

from src.common import ROOT, load_config, meta, write_json


def recall_cut(labels_in_rank_order: np.ndarray, recall: float) -> dict[str, Any]:
    """Smallest prefix containing >= `recall` of the true alerts; FP work deferred below that cut.

    Returns k (alerts reviewed), fp_deferred (FP alerts below the cut), fp_deferred_share (of all FP)
    and alerts_deferred_share (deferred FP as a share of ALL alerts).
    """
    y = np.asarray(labels_in_rank_order, dtype=int)
    n, pos = len(y), int(y.sum())
    fp_total = n - pos
    if pos == 0:
        return {"k": 0, "fp_deferred": fp_total, "fp_deferred_share": None, "alerts_deferred_share": None}
    need = int(np.ceil(recall * pos - 1e-9))
    k = int(np.searchsorted(np.cumsum(y), need) + 1)  # first index where cumsum reaches `need`
    fp_deferred = int((y[k:] == 0).sum())
    return {
        "k": k,
        "reviewed_share": k / n,
        "fp_deferred": fp_deferred,
        "fp_deferred_share": fp_deferred / fp_total if fp_total else None,
        "alerts_deferred_share": fp_deferred / n,
    }


def precision_at_k_per_day(df: pl.DataFrame, order_cols: list[str], k: int) -> dict[str, Any]:
    per_day = {}
    for (day,), g in df.group_by(["day"], maintain_order=True):
        top = g.sort(order_cols, descending=[True] * (len(order_cols) - 1) + [False]).head(k)
        per_day[str(day)] = float(top["label"].mean())
    vals = list(per_day.values())
    return {"mean": float(np.mean(vals)) if vals else None, "per_day": dict(sorted(per_day.items()))}


def orders(df: pl.DataFrame, seed: int) -> dict[str, pl.DataFrame]:
    rng = np.random.default_rng(seed)
    d = df.with_columns(pl.Series("rand", rng.random(df.height)))
    return {
        "scorecard": d.sort(["score", "max_usd", "alert_id"], descending=[True, True, False]),
        "amount": d.sort(["max_usd", "alert_id"], descending=[True, False]),
        "random": d.sort("rand"),
    }


def evaluate(alerts: pl.DataFrame, cfg: dict[str, Any]) -> dict[str, Any]:
    ev = cfg["eval"]
    rep = alerts.filter(pl.col("period") == "report")
    y = rep["label"].to_numpy().astype(int)
    rng = np.random.default_rng(ev["random_seed"])
    prev = float(y.mean()) if len(y) else 0.0
    out: dict[str, Any] = {
        "report_days": sorted({str(d) for d in rep["day"].unique()}),
        "alerts": rep.height,
        "true_alerts": int(y.sum()),
        "prevalence": prev,
        "pr_auc": {
            "scorecard": float(average_precision_score(y, rep["score"].to_numpy())),
            "amount": float(average_precision_score(y, rep["max_usd"].to_numpy())),
            "random": float(average_precision_score(y, rng.random(len(y)))),
            "random_expected": prev,
        },
        "recall_cut": {},
        "precision_at_k_per_day": {},
        "assumptions": {
            "minutes_per_alert": ev["minutes_per_alert"],
            "tie_break": "score, then max_usd, then alert_id",
        },
    }
    ords = orders(rep, ev["random_seed"])
    for name, o in ords.items():
        lab = o["label"].to_numpy()
        cuts = {}
        for r in ev["recall_levels"]:
            c = recall_cut(lab, r)
            if c["alerts_deferred_share"] is not None:
                c["analyst_hours_saved_per_1000_alerts"] = (
                    c["alerts_deferred_share"] * 1000 * ev["minutes_per_alert"] / 60
                )
            cuts[f"{r:.2f}"] = c
        out["recall_cut"][name] = cuts
    k = ev["capacity_per_day"]
    out["precision_at_k_per_day"] = {
        "k": k,
        "scorecard": precision_at_k_per_day(rep, ["score", "max_usd", "alert_id"], k),
        "amount": precision_at_k_per_day(rep, ["max_usd", "alert_id"], k),
    }
    out["_curves"] = {n: o["label"].to_numpy() for n, o in ords.items()}
    return out


def plot_recall_curve(curves: dict[str, np.ndarray], path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.5, 4.5))
    for name, y in curves.items():
        if y.sum() == 0:
            continue
        x = np.arange(1, len(y) + 1) / len(y)
        ax.plot(x * 100, np.cumsum(y) / y.sum() * 100, label=name)
    ax.set_xlabel("% of alerts reviewed (in queue order)")
    ax.set_ylabel("% of true alerts found (recall)")
    ax.set_title("Recall vs review effort (report days)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def run() -> None:
    cfg = load_config()
    alerts = pl.read_parquet(ROOT / cfg["paths"]["alerts"])
    res = evaluate(alerts, cfg)
    curves = res.pop("_curves")
    plot_recall_curve(curves, ROOT / "results/recall_curve.png")
    write_json("results/ranking_eval.json", {"meta": meta(cfg), **res})

    print(f"report alerts={res['alerts']:,}  true={res['true_alerts']:,}  prevalence={res['prevalence']:.3%}")
    print(f"{'order':<10}{'PR-AUC':>8}{'FPdef@100%':>12}{'FPdef@95%':>11}{'hrs/1k@100%':>13}")
    for n in ("random", "amount", "scorecard"):
        c = res["recall_cut"][n]
        h = c["1.00"].get("analyst_hours_saved_per_1000_alerts", 0)
        print(
            f"{n:<10}{res['pr_auc'][n]:>8.4f}{c['1.00']['fp_deferred_share']:>12.1%}{c['0.95']['fp_deferred_share']:>11.1%}{h:>13.1f}"
        )
    p = res["precision_at_k_per_day"]
    print(
        f"precision@{p['k']}/day: amount {p['amount']['mean']:.3f} vs scorecard {p['scorecard']['mean']:.3f}"
    )


if __name__ == "__main__":
    run()
