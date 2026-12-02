"""Allowlisted, read-only evidence tools for the investigation agents (V2_PLAN §4).

Agents choose WHICH tool to call and with which parameters; parameters are schema-validated (pydantic)
and every tool is scoped to the alert's own account and day. SQL is fixed and parameterised; the DuckDB
connection is read-only. Each tool returns numbered facts with fixed ids so the validator and the
typology requirements can refer to them:
  account_legs -> F1-F4 · prior_alerts -> F5 · (alert row -> F6, always) · peer_profile -> F7 ·
  counterparty_history -> F8 · two_hop_flow -> F9 · typology_search -> candidate typologies (no facts)
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import duckdb
from pydantic import BaseModel, Field, ValidationError

from src.common import plural
from src.evidence import Fact, build_evidence, peer_fact

TOOL_QUERIES = {
    "prior_alerts": """
        SELECT day, rules_fired FROM alerts
        WHERE account_id = ? AND day BETWEEN ? AND ? ORDER BY day""",
    "cp_today": """
        SELECT cp, sum(usd) AS usd FROM (
            SELECT dst AS cp, amount_usd AS usd FROM trans WHERE src = ? AND dst <> src AND day = ?
            UNION ALL
            SELECT src, amount_usd FROM trans WHERE dst = ? AND src <> dst AND day = ?)
        GROUP BY cp ORDER BY usd DESC, cp LIMIT ?""",
    "cp_prior_days": """
        SELECT cp, count(DISTINCT day) AS n_days FROM (
            SELECT dst AS cp, day FROM trans WHERE src = ? AND dst <> src AND day BETWEEN ? AND ?
            UNION ALL
            SELECT src, day FROM trans WHERE dst = ? AND src <> dst AND day BETWEEN ? AND ?)
        WHERE list_contains(?, cp) GROUP BY cp""",
    "cp_alerts": """
        SELECT account_id, count(*) AS n FROM alerts
        WHERE list_contains(?, account_id) AND day BETWEEN ? AND ? GROUP BY account_id""",
    "first_hop": """
        SELECT direction, cp, sum(usd) AS usd FROM (
            SELECT 'out' AS direction, dst AS cp, amount_usd AS usd FROM trans
            WHERE src = ? AND dst <> src AND day BETWEEN ? AND ?
            UNION ALL
            SELECT 'in', src, amount_usd FROM trans WHERE dst = ? AND src <> dst AND day BETWEEN ? AND ?)
        GROUP BY direction, cp""",
    "second_hop": """
        SELECT src, dst, sum(amount_usd) AS usd, count(*) AS n FROM trans
        WHERE list_contains(?, src) AND dst <> src AND day BETWEEN ? AND ?
        GROUP BY src, dst ORDER BY usd DESC, src, dst""",
}


# ---------- parameter schemas ----------
class AccountDay(BaseModel):
    account: str
    day: dt.date


class PriorAlertsParams(AccountDay):
    days: int = Field(3, ge=1, le=7)


class CounterpartyParams(AccountDay):
    days: int = Field(7, ge=1, le=7)
    top: int = Field(10, ge=1, le=10)


class TwoHopParams(AccountDay):
    max_edges: int = Field(30, ge=1, le=30)


class TypologySearchParams(BaseModel):
    query: str = Field(min_length=3, max_length=500)


SCHEMAS: dict[str, type[BaseModel]] = {
    "account_legs": AccountDay,
    "prior_alerts": PriorAlertsParams,
    "counterparty_history": CounterpartyParams,
    "peer_profile": AccountDay,
    "two_hop_flow": TwoHopParams,
    "typology_search": TypologySearchParams,
}
FACT_TOOLS = ["account_legs", "prior_alerts", "counterparty_history", "peer_profile", "two_hop_flow"]


class ToolError(ValueError):
    pass


def validate_call(tool: str, params: dict[str, Any], alert: dict[str, Any]) -> BaseModel:
    """Allowlist + schema + scope check. Raises ToolError (the agent's plan is then rejected)."""
    if tool not in SCHEMAS:
        raise ToolError(f"tool '{tool}' is not in the allowlist {sorted(SCHEMAS)}")
    try:
        p = SCHEMAS[tool](**params)
    except ValidationError as e:
        raise ToolError(
            f"{tool}: invalid parameters: {e.errors()[0]['msg']} at {e.errors()[0]['loc']}"
        ) from e
    if isinstance(p, AccountDay) and (p.account != alert["account_id"] or str(p.day) != str(alert["day"])):
        raise ToolError(
            f"{tool}: tools are scoped to the alert's account {alert['account_id']} and day {alert['day']}"
        )
    return p


def _rows(con: duckdb.DuckDBPyConnection, name: str, params: list[Any]) -> list[dict[str, Any]]:
    cur = con.execute(TOOL_QUERIES[name], params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


# ---------- tools ----------
def account_legs(con, alert_id: str, p: AccountDay) -> list[Fact]:
    return [f for f in build_evidence(con, alert_id).facts if f.id in ("F1", "F2", "F3", "F4")]


def alert_row(con, alert_id: str) -> list[Fact]:
    return [f for f in build_evidence(con, alert_id).facts if f.id == "F6"]


def prior_alerts(con, alert_id: str, p: PriorAlertsParams) -> list[Fact]:
    params = [p.account, p.day - dt.timedelta(days=p.days), p.day - dt.timedelta(days=1)]
    hist = _rows(con, "prior_alerts", params)
    k = len({h["day"] for h in hist})
    detail = "; ".join(f"{h['day']}: {', '.join(h['rules_fired'])}" for h in hist)
    return [
        Fact(
            id="F5",
            query_name="prior_alerts",
            params=[str(x) for x in params],
            values={"prior_alert_days": k, "history_window_days": p.days},
            text=f"Alerted on {k} of the previous {plural(p.days, 'day')}"
            + (f" ({detail})." if hist else "."),
        )
    ]


def peer_profile(con, alert_id: str, p: AccountDay) -> list[Fact]:
    return [peer_fact(con, alert_id)]


def counterparty_history(con, alert_id: str, p: CounterpartyParams) -> list[Fact]:
    """Are today's largest counterparties repeat counterparties, and were they alerted themselves?"""
    top = _rows(con, "cp_today", [p.account, p.day, p.account, p.day, p.top])
    cps = [r["cp"] for r in top]
    start, prev = p.day - dt.timedelta(days=p.days), p.day - dt.timedelta(days=1)
    repeat = _rows(con, "cp_prior_days", [p.account, start, prev, p.account, start, prev, cps]) if cps else []
    alerted = _rows(con, "cp_alerts", [cps, start, p.day]) if cps else []
    v = {
        "n_top_counterparties": len(cps),
        "n_repeat_counterparties": len(repeat),
        "n_alerted_counterparties": len(alerted),
        "history_window_days": p.days,
    }
    names = ", ".join(sorted(r["account_id"] for r in alerted)[:5])
    return [
        Fact(
            id="F8",
            query_name="counterparty_history",
            params=[p.account, str(p.day), p.days, p.top],
            values=v,
            text=(
                f"Of the {plural(len(cps), 'largest counterparty', 'largest counterparties')} today, "
                f"{len(repeat):,} also transacted with this account in the previous "
                f"{plural(p.days, 'day')}, and "
                f"{len(alerted):,} were themselves alerted between {start} and {p.day}"
                + (f" ({names})." if names else ".")
            ),
        )
    ]


def two_hop_flow(con, alert_id: str, p: TwoHopParams) -> tuple[list[Fact], list[dict[str, Any]]]:
    """Onward flow from this account's receivers over [day-1, day] (same window as F3; no later data)."""
    prev = p.day - dt.timedelta(days=1)
    first = _rows(con, "first_hop", [p.account, prev, p.day, p.account, prev, p.day])
    receivers = {r["cp"]: r["usd"] for r in first if r["direction"] == "out"}
    senders = {r["cp"] for r in first if r["direction"] == "in"}
    hop2 = _rows(con, "second_hop", [list(receivers), prev, p.day]) if receivers else []
    hop2 = [h for h in hop2 if h["dst"] != h["src"]]
    forwarding = {h["src"] for h in hop2}
    second = {h["dst"] for h in hop2 if h["dst"] not in receivers}
    from_count: dict[str, set[str]] = {}
    for h in hop2:
        from_count.setdefault(h["dst"], set()).add(h["src"])
    converging = [d for d, s in from_count.items() if len(s) >= 2 and d != p.account]
    returns = {h["dst"] for h in hop2 if h["dst"] == p.account or h["dst"] in senders}
    sent = sum(receivers.values())
    onward = sum(h["usd"] for h in hop2)
    pct = round(100 * onward / sent) if sent else 0
    # receivers that passed on at least half of what this account sent them (same 2-day window).
    # Approximation: a receiver's onward total counts ALL its outgoing payments in the window, which may
    # include money from other sources, and payment order within the window is not checked.
    out_by_recv: dict[str, float] = {}
    for h in hop2:
        out_by_recv[h["src"]] = out_by_recv.get(h["src"], 0.0) + h["usd"]
    forwarding_50 = [r for r, got in receivers.items() if got > 0 and out_by_recv.get(r, 0.0) >= 0.5 * got]
    v = {
        "n_receivers_2d": len(receivers),
        "n_forwarding": len(forwarding),
        "n_forwarding_50": len(forwarding_50),
        "forward_share_min_pct": 50,
        "n_second_hop": len(second),
        "onward_usd": round(onward),
        "n_converging": len(converging),
        "n_return": len(returns),
        "converging_min_senders": 2,
    }  # the "2 or more" in the text is a value too (validator)
    if receivers and onward <= 2 * sent:
        v["onward_pct_of_sent"] = pct
        share = f" ({pct}% of what this account sent them)"
    else:
        share = ""
    text = (
        f"Over {prev} and {p.day}, {len(forwarding):,} of the account's {plural(len(receivers), 'receiver')} "
        f"sent money on to {plural(len(second), 'further account')}, {round(onward):,} USD in total{share}; "
        f"{len(forwarding_50):,} of them sent on at least 50% of what this account sent them. "
        f"{plural(len(converging), 'onward account')} received from 2 or more of these receivers; "
        f"{plural(len(returns), 'onward payment destination')} led back to this account "
        "or one of its senders."
    )
    edges = [
        {"src": h["src"], "dst": h["dst"], "usd": round(h["usd"]), "n": h["n"]} for h in hop2[: p.max_edges]
    ]
    fact = Fact(
        id="F9", query_name="two_hop_flow", params=[p.account, str(prev), str(p.day)], values=v, text=text
    )
    return [fact], edges


def run_tool(
    con, alert: dict[str, Any], tool: str, params: dict[str, Any], index: Any = None
) -> dict[str, Any]:
    """Validate and execute one call. Returns {tool, params, facts, candidates, edges, rows}."""
    p = validate_call(tool, params, alert)
    out: dict[str, Any] = {
        "tool": tool,
        "params": p.model_dump(mode="json"),
        "facts": [],
        "candidates": [],
        "edges": [],
    }
    if tool == "typology_search":
        out["candidates"] = index.search(p.query, "hybrid_rerank", 3) if index is not None else []
    elif tool == "two_hop_flow":
        out["facts"], out["edges"] = two_hop_flow(con, alert["alert_id"], p)
    else:
        fn = {
            "account_legs": account_legs,
            "prior_alerts": prior_alerts,
            "peer_profile": peer_profile,
            "counterparty_history": counterparty_history,
        }[tool]
        out["facts"] = fn(con, alert["alert_id"], p)
    out["facts"] = [f.model_dump() for f in out["facts"]]
    out["rows"] = len(out["facts"]) or len(out["candidates"])
    return out
