"""Evidence assembler: fixed, parameterised, read-only queries -> numbered facts F1-F6 + money-flow edges.

Each fact = {id, text, values: {name: number}, query_name, params}. Every number printed in a fact's
text is also in its `values` (the validator relies on this). No free-form SQL: only QUERIES below.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import duckdb
from pydantic import BaseModel

from src.common import plural

# The ONLY SQL the evidence tools may run. All inputs are bound parameters.
QUERIES: dict[str, str] = {
    "alert_row": """
        SELECT * FROM (
            SELECT alert_id, account_id, day, score, rules_fired, reasons, scorecard_version, max_usd,
                   rank() OVER (ORDER BY score DESC, max_usd DESC) AS rank_in_day,
                   count(*) OVER () AS alerts_in_day
            FROM alerts WHERE day = ?
        ) WHERE alert_id = ?""",
    "account_legs": """
        SELECT 'out' AS direction, dst AS counterparty, to_bank AS cp_bank, day, amount_usd,
               payment_format, payment_currency <> receiving_currency AS ccy_change
        FROM trans WHERE src = ? AND dst <> src AND day BETWEEN ? AND ?
        UNION ALL
        SELECT 'in', src, from_bank, day, amount_usd, payment_format, payment_currency <> receiving_currency
        FROM trans WHERE dst = ? AND src <> dst AND day BETWEEN ? AND ?""",
    "self_transfers": """
        SELECT count(*) AS n, count(*) FILTER (WHERE payment_currency <> receiving_currency) AS n_ccy,
               count(*) FILTER (WHERE payment_format = 'Bitcoin') AS n_hr
        FROM trans WHERE src = ? AND dst = src AND day = ?""",
    "peer_profile": """
        SELECT peer_group, peer_name, group_share_pct, misalignment_pct,
               dev1_feature, dev1_z, dev2_feature, dev2_z, dev3_feature, dev3_z
        FROM peers WHERE alert_id = ?""",
    "prior_alerts": """
        SELECT day, rules_fired FROM alerts
        WHERE account_id = ? AND day BETWEEN ? AND ? ORDER BY day""",
}
HIGH_RISK_FORMATS = ("Bitcoin",)
HISTORY_DAYS = 3
MAX_EDGES = 30


class Fact(BaseModel):
    id: str
    text: str
    values: dict[str, float]
    query_name: str
    params: list[Any]


class Evidence(BaseModel):
    alert: dict[str, Any]
    facts: list[Fact]
    edges: list[dict[str, Any]]


def _q(con: duckdb.DuckDBPyConnection, name: str, params: list[Any]) -> list[dict[str, Any]]:
    cur = con.execute(QUERIES[name], params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _usd(x: float) -> str:
    return f"{x:,.0f}"


def peer_fact(con: duckdb.DuckDBPyConnection, alert_id: str) -> Fact:
    """F7 (v2): the alert's GMM peer group and how unusual today is for that group. Label-free."""
    from src.peers import LABELS  # local import: v1 paths never load the peer model code

    cfg_peer = {"window_days": 7, "min_active_days": 2}
    try:
        rows = _q(con, "peer_profile", [alert_id])
    except duckdb.CatalogException:  # evidence DB built without the peers table
        rows = []
    r = rows[0] if rows else None
    if r is None or r["peer_group"] is None or r["peer_group"] < 0 or r["misalignment_pct"] is None:
        return Fact(
            id="F7", query_name="peer_profile", params=[alert_id], values=dict(cfg_peer),
            text=(f"Peer profile: insufficient history (fewer than {cfg_peer['min_active_days']} active days "
                  f"in the {cfg_peer['window_days']}-day window), so there is no peer comparison."),
        )  # fmt: skip
    pct = round(float(r["misalignment_pct"]), 1)
    devs, v7 = [], {"group_share_pct": float(r["group_share_pct"]), "misalignment_pct": pct}
    for j in (1, 2, 3):
        z = round(float(r[f"dev{j}_z"]), 1)
        devs.append(f"{LABELS.get(r[f'dev{j}_feature'], r[f'dev{j}_feature'])} z={z:+.1f}")
        v7 |= {f"dev{j}_z": z, f"dev{j}_abs_z": abs(z)}  # the validator reads "z=-3.2" as 3.2
    return Fact(
        id="F7", query_name="peer_profile", params=[alert_id], values=v7,
        text=(f"Peer group P{r['peer_group']} '{r['peer_name']}' ({r['group_share_pct']}% of accounts). "
              f"Today's activity is at misalignment percentile {pct} for this group "
              f"(vs calibration-day accounts in the same group). Largest deviations: {', '.join(devs)}."),
    )  # fmt: skip


def build_evidence(con: duckdb.DuckDBPyConnection, alert_id: str, include_peer: bool = False) -> Evidence:
    """F1-F6 (v1). include_peer=True (config mode v2) adds F7, the peer-group fact."""
    day_s, account = alert_id.split("|", 1)
    day = dt.date.fromisoformat(day_s)
    rows = _q(con, "alert_row", [day, alert_id])
    if not rows:
        raise KeyError(f"unknown alert {alert_id}")
    a = rows[0]
    prev = day - dt.timedelta(days=1)
    lp = [account, prev, day, account, prev, day]
    legs = _q(con, "account_legs", lp)
    today = [x for x in legs if x["day"] == day]
    inn = [x for x in today if x["direction"] == "in"]
    out = [x for x in today if x["direction"] == "out"]
    facts: list[Fact] = []

    # F1 summary (today)
    v1 = {
        "n_in": len(inn), "in_usd": round(sum(x["amount_usd"] for x in inn)),
        "n_out": len(out), "out_usd": round(sum(x["amount_usd"] for x in out)),
    }  # fmt: skip
    facts.append(Fact(
        id="F1", query_name="account_legs", params=[str(p) for p in lp], values=v1,
        text=(f"On {day}, account {account} received {plural(v1['n_in'], 'transfer')} totalling "
              f"{_usd(v1['in_usd'])} USD and sent {plural(v1['n_out'], 'transfer')} totalling "
              f"{_usd(v1['out_usd'])} USD (self-transfers excluded)."),
    ))  # fmt: skip

    # F2 counterparties (today)
    v2 = {
        "n_senders": len({x["counterparty"] for x in inn}),
        "n_sender_banks": len({x["cp_bank"] for x in inn}),
        "n_receivers": len({x["counterparty"] for x in out}),
        "n_receiver_banks": len({x["cp_bank"] for x in out}),
    }  # fmt: skip
    facts.append(Fact(
        id="F2", query_name="account_legs", params=[str(p) for p in lp], values=v2,
        text=(f"Inflows came from {plural(v2['n_senders'], 'distinct account')} "
              f"at {plural(v2['n_sender_banks'], 'bank')}; "
              f"outflows went to {plural(v2['n_receivers'], 'distinct account')} "
              f"at {plural(v2['n_receiver_banks'], 'bank')}."),
    ))  # fmt: skip

    # F3 pass-through (yesterday + today). flag_no_pass_through (a flag, not a number the narrative may
    # quote) = 1 when the text says funds did not pass through: the validator then rejects that typology.
    in48 = round(sum(x["amount_usd"] for x in legs if x["direction"] == "in"))
    out48 = round(sum(x["amount_usd"] for x in legs if x["direction"] == "out"))
    if in48 > 0 and out48 <= 2 * in48:
        pct = round(100 * out48 / in48)
        v3 = {"in_2d_usd": in48, "out_2d_usd": out48, "out_pct_of_in": pct, "flag_no_pass_through": 0}
        t3 = (f"Over {prev} and {day}, inflows were {_usd(in48)} USD and outflows {_usd(out48)} USD; "
              f"outflows equal {pct}% of inflows.")  # fmt: skip
    elif in48 > 0:
        times = round(out48 / in48, 1)
        v3 = {"in_2d_usd": in48, "out_2d_usd": out48, "out_times_in": times, "flag_no_pass_through": 1}
        t3 = (f"Over {prev} and {day}, inflows were {_usd(in48)} USD and outflows {_usd(out48)} USD; "
              f"outflows were {times:,} times inflows, so funds did not simply pass through.")  # fmt: skip
    else:
        v3 = {"in_2d_usd": 0, "out_2d_usd": out48, "flag_no_pass_through": 1}  # nothing came in to pass on
        t3 = f"Over {prev} and {day}, there were no inflows; outflows were {_usd(out48)} USD."
    facts.append(Fact(id="F3", query_name="account_legs", params=[str(p) for p in lp], values=v3, text=t3))

    # F4 formats / currency (today)
    fmt_counts: dict[str, int] = {}
    for x in today:
        fmt_counts[x["payment_format"]] = fmt_counts.get(x["payment_format"], 0) + 1
    n_ccy = sum(1 for x in today if x["ccy_change"])
    n_hr = sum(1 for x in today if x["payment_format"] in HIGH_RISK_FORMATS)
    fmts = ", ".join(f"{k} {v:,}" for k, v in sorted(fmt_counts.items(), key=lambda kv: -kv[1])) or "none"
    v4 = {f"format_{k.replace(' ', '_')}": v for k, v in fmt_counts.items()} | {
        "n_currency_change": n_ccy, "n_high_risk_format": n_hr,
    }  # fmt: skip
    t4 = (f"Transactions by payment format: {fmts}. "
          f"{plural(n_ccy, 'transaction')} involved a currency change; "
          f"{n_hr:,} used a high-risk format ({', '.join(HIGH_RISK_FORMATS)}).")  # fmt: skip
    # Self-transfers are excluded above but counted by the scorecard's cross-currency signal: show them
    # so the facts and the score reasons agree.
    st_ = _q(con, "self_transfers", [account, day])[0]
    if st_["n"]:
        v4 |= {"n_self_transfers": st_["n"], "n_self_currency_change": st_["n_ccy"],
               "n_self_high_risk_format": st_["n_hr"]}  # fmt: skip
        t4 += (f" Separately, {plural(st_['n'], 'self-transfer')} (own account to own account): "
               f"{st_['n_ccy']:,} changed currency, {st_['n_hr']:,} used a high-risk format.")  # fmt: skip
    facts.append(Fact(id="F4", query_name="account_legs", params=[str(p) for p in lp], values=v4, text=t4))

    # F5 history
    hp = [account, day - dt.timedelta(days=HISTORY_DAYS), prev]
    hist = _q(con, "prior_alerts", hp)
    k = len({h["day"] for h in hist})
    detail = "; ".join(f"{h['day']}: {', '.join(h['rules_fired'])}" for h in hist)
    facts.append(Fact(
        id="F5", query_name="prior_alerts", params=[str(p) for p in hp],
        values={"prior_alert_days": k, "history_window_days": HISTORY_DAYS},
        text=(f"Alerted on {k} of the previous {plural(HISTORY_DAYS, 'day')}"
              + (f" ({detail})." if hist else ".")),
    ))  # fmt: skip

    # F6 score
    v6 = {"score": float(a["score"]), "score_scale": 100, "rank_in_day": a["rank_in_day"],
          "alerts_in_day": a["alerts_in_day"]}  # fmt: skip
    facts.append(Fact(
        id="F6", query_name="alert_row", params=[str(day), alert_id], values=v6,
        text=(f"Risk score {a['score']}/100 (scorecard {a['scorecard_version']}), "
              f"rank {a['rank_in_day']:,} of {a['alerts_in_day']:,} alerts that day. "
              f"Rules fired: {', '.join(a['rules_fired'])}."),
    ))  # fmt: skip

    # money-flow edges: aggregate yesterday+today legs per counterparty, keep the largest
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for x in legs:
        key = (x["direction"], x["counterparty"])
        e = agg.setdefault(key, {"usd": 0.0, "n": 0})
        e["usd"] += x["amount_usd"]
        e["n"] += 1
    edges = [
        {
            "src": cp if d == "in" else account,
            "dst": account if d == "in" else cp,
            "usd": round(e["usd"]),
            "n": e["n"],
        }
        for (d, cp), e in sorted(agg.items(), key=lambda kv: -kv[1]["usd"])[:MAX_EDGES]
    ]
    alert = {
        k: a[k]
        for k in ("alert_id", "account_id", "day", "score", "rules_fired", "reasons", "scorecard_version")
    }
    alert["day"] = str(alert["day"])
    if include_peer:
        facts.append(peer_fact(con, alert_id))
    return Evidence(alert=alert, facts=facts, edges=edges)
