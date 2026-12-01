"""v2 step 1 evaluation: peer orderings vs v1.1 on the SAME report days, SAME metrics (V2_PLAN §2).

  python -m src.evaluate_v2    # needs data/peers_alerts.parquet (python -m src.peers)

Orders: random, amount, v1.1 scorecard, peer only, scorecard+peer. Writes results/ranking_eval_v2.json.
v1.1 results (results/ranking_eval.json) are not touched. Peer points use thresholds fixed in config.yaml
(committed before this evaluation was first run). Labels are read here only, for evaluation.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import polars as pl
from sklearn.metrics import average_precision_score

from src.common import ROOT, load_config, meta, write_json
from src.evaluate import recall_cut
from src.peers import PEERS_PATH
from src.score import max_points

HUB_MIN_COUNTERPARTIES = 100


def add_v2_scores(alerts: pl.DataFrame, peers: pl.DataFrame, cfg: dict[str, Any]) -> pl.DataFrame:
    """scorecard+peer = (v1.1 points + peer points) / (v1.1 max + top peer points), 0-100."""
    mx = max_points(cfg["scorecard"], cfg["rules"]["enabled"]) + cfg["peers"]["points"]["p99"]
    p = peers.select("alert_id", "peer_points", "misalignment_pct")
    return alerts.join(p, on="alert_id", how="left").with_columns(
        pl.col("peer_points").fill_null(0),
        (100 * (pl.col("points") + pl.col("peer_points").fill_null(0)) / mx).round(1).alias("score_v2"),
        pl.col("misalignment_pct").fill_null(-1.0).alias("peer_key"),  # insufficient history ranks last
    )  # fmt: skip


ORDER_KEYS = {  # (sort columns, descending flags); ties broken by max_usd then alert_id, as in v1
    "amount": (["max_usd", "alert_id"], [True, False]),
    "v1.1": (["score", "max_usd", "alert_id"], [True, True, False]),
    "peer_only": (["peer_key", "max_usd", "alert_id"], [True, True, False]),
    "scorecard+peer": (["score_v2", "max_usd", "alert_id"], [True, True, False]),
}
AP_SCORE = {"amount": "max_usd", "v1.1": "score", "peer_only": "peer_key", "scorecard+peer": "score_v2"}


def evaluate_v2(rep: pl.DataFrame, cfg: dict[str, Any]) -> dict[str, Any]:
    ev = cfg["eval"]
    y = rep["label"].to_numpy().astype(int)
    rng = np.random.default_rng(ev["random_seed"])
    rand = rng.random(rep.height)
    ords = {"random": rep.with_columns(pl.Series("rand", rand)).sort("rand")}
    ords |= {k: rep.sort(c, descending=d) for k, (c, d) in ORDER_KEYS.items()}
    pr = {k: float(average_precision_score(y, rep[c].to_numpy())) for k, c in AP_SCORE.items()}
    pr["random"] = float(average_precision_score(y, rand))
    out: dict[str, Any] = {
        "report_days": sorted({str(d) for d in rep["day"].unique()}),
        "alerts": rep.height, "true_alerts": int(y.sum()), "prevalence": float(y.mean()),
        "peer_scored_alerts": int((rep["peer_key"] >= 0).sum()),
        "pr_auc": pr, "recall_cut": {}, "precision_at_k_per_day": {"k": ev["capacity_per_day"]},
        "hub_check": {"min_counterparties": HUB_MIN_COUNTERPARTIES, "k": ev["capacity_per_day"]},
        "assumptions": {"minutes_per_alert": ev["minutes_per_alert"], "peer_points": cfg["peers"]["points"],
                        "tie_break": "order key, then max_usd, then alert_id; "
                        "insufficient-history alerts rank "
                                     "last in peer_only"},
    }  # fmt: skip
    k = ev["capacity_per_day"]
    for name, o in ords.items():
        cuts = {}
        for r in ev["recall_levels"]:
            c = recall_cut(o["label"].to_numpy(), r)
            if c["alerts_deferred_share"] is not None:
                c["analyst_hours_saved_per_1000_alerts"] = (
                    c["alerts_deferred_share"] * 1000 * ev["minutes_per_alert"] / 60
                )
            cuts[f"{r:.2f}"] = c
        out["recall_cut"][name] = cuts
        # per-day top-k from this order (o is globally sorted; a stable per-day head keeps that order)
        prec, hub = {}, {}
        for (day,), g in o.with_row_index("_r").group_by(["day"], maintain_order=True):
            top = g.sort("_r").head(k)
            prec[str(day)] = float(top["label"].mean())
            hub[str(day)] = float((top["n_counterparties"] >= HUB_MIN_COUNTERPARTIES).mean())
        out["precision_at_k_per_day"][name] = {"mean": float(np.mean(list(prec.values()))),
                                               "per_day": dict(sorted(prec.items()))}  # fmt: skip
        # every order may put all hubs in the top k (only 15 hub accounts exist), so also report where
        # they sit: median within-day rank of hub alerts (1 = top)
        ranks = (o.with_columns(pl.int_range(1, pl.len() + 1).over("day").alias("_rank"))
                 .filter(pl.col("n_counterparties") >= HUB_MIN_COUNTERPARTIES)["_rank"])  # fmt: skip
        out["hub_check"][name] = {
            "mean_share": float(np.mean(list(hub.values()))),
            "per_day": dict(sorted(hub.items())),
            "hub_alerts": len(ranks),
            "median_rank_in_day": float(ranks.median()) if len(ranks) else None,
        }
    return out


def run() -> None:
    cfg = load_config()
    alerts = pl.read_parquet(ROOT / cfg["paths"]["alerts"])
    peers = pl.read_parquet(PEERS_PATH)
    rep = add_v2_scores(alerts, peers, cfg).filter(pl.col("period") == "report")
    res = evaluate_v2(rep, cfg)
    write_json("results/ranking_eval_v2.json", {"meta": meta(cfg), **res})
    print(
        f"report alerts={res['alerts']:,} true={res['true_alerts']} peer-scored={res['peer_scored_alerts']:,}"
    )
    print(
        f"{'order':<15}{'PR-AUC':>8}{'FP@100%':>9}{'FP@95%':>8}{'FP@90%':>8}{'P@100':>7}"
        f"{'hubs@100':>9}{'hub med rank':>13}"
    )
    for o in ["random", "amount", "v1.1", "peer_only", "scorecard+peer"]:
        rc = res["recall_cut"][o]
        cuts = "".join(f"{rc[r]['fp_deferred_share']:>8.1%} " for r in ("1.00", "0.95", "0.90"))
        print(f"{o:<15}{res['pr_auc'][o]:>8.4f}" + cuts
              + f"{res['precision_at_k_per_day'][o]['mean']:>6.3f}{res['hub_check'][o]['mean_share']:>9.1%}"
              + f"{res['hub_check'][o]['median_rank_in_day']:>13.1f}")  # fmt: skip


if __name__ == "__main__":
    run()
