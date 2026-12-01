"""Build the retrieval query from the evidence facts (not free text): V2_PLAN §3 query construction.

Counts become words the typology library uses ("many distinct receivers"), and the raw numbers are kept,
e.g. "fan-out many distinct receivers 865 at 49 banks; outflows 331,048.5 times inflows, funds did not pass
through; Bitcoin high-risk format 1,744; peer deviation distinct receivers z=+13.9".
"""

from __future__ import annotations

from typing import Any

MANY = 8  # same as the typology library / R3-R4 thresholds


def build_query(facts: list[Any]) -> str:
    v = {f.id: f.values for f in facts}
    t = {f.id: f.text for f in facts}
    parts = []
    f1, f2, f3, f4 = v.get("F1", {}), v.get("F2", {}), v.get("F3", {}), v.get("F4", {})
    s, r = f2.get("n_senders", 0), f2.get("n_receivers", 0)
    if s >= MANY:
        parts.append(f"fan-in many distinct senders {s:,.0f} at {f2.get('n_sender_banks', 0):,.0f} banks")
    elif s:
        parts.append(f"few senders {s:,.0f}")
    if r >= MANY:
        parts.append(
            f"fan-out many distinct receivers {r:,.0f} at {f2.get('n_receiver_banks', 0):,.0f} banks"
        )
    elif r:
        parts.append(f"few receivers {r:,.0f}")
    if s >= MANY and r and r <= 3:
        parts.append("many sources in, few large payments out")
    if f3:
        if f3.get("flag_no_pass_through"):
            if f3.get("in_2d_usd", 0) == 0:
                parts.append("no inflows, outgoing payments only")
            else:
                parts.append(
                    f"outflows {f3.get('out_times_in', 0):,} times inflows, funds did not pass through"
                )
        else:
            parts.append(
                f"outflows {f3.get('out_pct_of_in', 0):.0f}% of inflows within two days, money in "
                "and out quickly, pass-through"
            )
    if f1.get("n_out", 0) and f1.get("n_in", 0) == 0:
        parts.append("only outgoing transfers")
    hr = f4.get("n_high_risk_format", 0)
    if hr:
        parts.append(f"Bitcoin high-risk payment format {hr:,.0f} transactions, virtual assets")
    if f4.get("n_currency_change", 0):
        parts.append(f"currency change {f4['n_currency_change']:,.0f}")
    # two-hop evidence (F9, agent tool two_hop_flow) and counterparty history (F8): added in v2 step 5,
    # after the agent eval showed retrieval never offered multi-hop typologies because F9 was not in the query
    f8, f9 = v.get("F8", {}), v.get("F9", {})
    fwd, hop2 = f9.get("n_forwarding", 0), f9.get("n_second_hop", 0)
    if fwd:
        parts.append(
            f"receivers forward the money onward: {fwd:,.0f} receivers sent on to {hop2:,.0f} further "
            "accounts, a further layer of accounts, layering"
        )
        if r and r <= 3:
            parts.append("chain of hops through accounts")
    if f9.get("n_converging", 0):
        parts.append(
            f"onward payments converge on {f9['n_converging']:,.0f} common accounts, split and recombined"
        )
    if f9.get("n_return", 0):
        parts.append("money comes back to the originating account, round trip")
    if f8.get("n_alerted_counterparties", 0):
        parts.append(f"{f8['n_alerted_counterparties']:,.0f} counterparties were themselves alerted")
    if "F7" in t and "Largest deviations:" in t["F7"]:
        parts.append("peer deviation " + t["F7"].split("Largest deviations:")[1].strip().rstrip("."))
    return "; ".join(parts) or "unclear activity"
