"""Plain-language labels for the unified alert screen (UI plan §1, §4). Pure functions, no Streamlit.

Plain words first, codes second: rule codes, fact ids and model terms are shown only as small grey captions.
These are UI labels only: the bands and wording thresholds below do not change scoring or validation.
"""

from __future__ import annotations

import html
import re
from datetime import date
from typing import Any

RULE_LABELS = {
    "R1_LARGE": "Very large transfer",
    "R2_STRUCT": "Amounts kept just under the reporting limit",
    "R3_FANIN": "Money from many senders",
    "R4_FANOUT": "Money sent to many receivers",
    "R5_PASSTHRU": "Money in, then straight out",
    "R6_XCCY": "Risky currency conversion",
    "R7_NEWCP": "Many brand-new counterparties",
}
STATUS_TEXT = {
    "passed": ("green", "Every number and citation checked"),
    "repaired": ("orange", "Fixed after one retry, now checked"),
    "blocked": ("red", "Draft failed checks, showing facts only"),
    "unavailable": ("gray", "AI unavailable, showing facts only"),
}
AGENT_STATUS = {  # (css class, text) for the follow-up agent card
    "passed": ("sa-ok", "Draft verified ✅"),
    "repaired": ("sa-warn", "Repaired after one retry"),
    "blocked": ("sa-bad", "Blocked, showing facts only"),
    "unavailable": ("sa-bad", "AI unavailable, showing facts only"),
}

# How the scorecard words each rule's reason (src/score.py `_reasons`). R2/R6/R7 are not in the v1 rule set and
# have no reason of their own, except the cross-currency bonus, which reads like R6.
RULE_REASON_PATTERNS = {
    "R1_LARGE": r"^Large value:",
    "R2_STRUCT": r"^Structuring:|just under",
    "R3_FANIN": r"^Fan-in:",
    "R4_FANOUT": r"^Fan-out:",
    "R5_PASSTHRU": r"^Pass-through:",
    "R6_XCCY": r"cross-currency",
    "R7_NEWCP": r"new counterpart",
}
# The fact value that backs each rule (read from the evidence, so the chip is the real fact id).
RULE_FACT_KEYS = {
    "R1_LARGE": ("max_usd",),
    "R2_STRUCT": ("n_structuring",),
    "R3_FANIN": ("n_senders",),
    "R4_FANOUT": ("n_receivers",),
    "R5_PASSTHRU": ("out_pct_of_in", "out_2d_usd"),
    "R6_XCCY": ("n_currency_change", "n_high_risk_format"),
    "R7_NEWCP": ("n_new_counterparties",),
}
MAX_REASON_CARDS = 3


# ---------- risk ----------
def risk_band(score: float) -> tuple[str, str]:
    """(css key, label). >=70 Very high, 55-69 High, 40-54 Medium, <40 Low."""
    if score >= 70:
        return "veryhigh", "Very high priority"
    if score >= 55:
        return "high", "High priority"
    if score >= 40:
        return "medium", "Medium priority"
    return "low", "Low priority"


def rank_lines(rank_risk: int, rank_amount: int, n: int) -> tuple[str, str, str | None]:
    """'#28 of 3,771 by risk', '#2,228 if sorted by amount', and a note when the two orders disagree 10x."""
    note = None
    if rank_amount > 10 * rank_risk:
        note = "→ sorting by amount would bury this alert"
    elif rank_risk > 10 * rank_amount:
        note = "→ sorting by amount would put it near the top; the scorecard ranks it low"
    return f"#{rank_risk:,} of {n:,} by risk", f"#{rank_amount:,} if sorted by amount", note


# ---------- reasons ----------
def rule_for_reason(reason: str) -> str | None:
    for rule, pat in RULE_REASON_PATTERNS.items():
        if re.search(pat, reason, flags=re.IGNORECASE):
            return rule
    return None


def short_usd(text: str) -> str:
    """'2,308,421 USD' -> '$2.31M', '10,446 USD' -> '$10.4K' (readable on a slide; full values stay in the facts)."""

    def rep(m: re.Match) -> str:
        v = float(m.group(1).replace(",", ""))
        if v >= 1e9:
            return f"${v / 1e9:.2f}B"
        if v >= 1e6:
            return f"${v / 1e6:.2f}M"
        if v >= 1e3:
            return f"${v / 1e3:.1f}K"
        return f"${v:,.0f}"

    return re.sub(r"(\d[\d,]*(?:\.\d+)?) USD", rep, text)


def plain_reason(reason: str) -> str:
    """Drop the scorecard's 'Fan-out:' style prefix, capitalise, and shorten USD amounts."""
    body = re.sub(r"^[A-Za-z -]+:\s*", "", reason)
    body = short_usd(body)
    return body[:1].upper() + body[1:]


def facts_for_rule(rule: str, facts: list[Any]) -> list[str]:
    """Ids of the facts that back a rule: a fact holding the rule's value, else the fact that names the rule."""
    keys = RULE_FACT_KEYS.get(rule, ())
    ids = [f.id for f in facts if any(k in (f.values or {}) for k in keys)]
    if not ids:  # the alert's own row (F6) lists the rules fired today; prior-alert facts may name it too
        named = [f for f in facts if rule in f.text]
        ids = [f.id for f in sorted(named, key=lambda f: getattr(f, "query_name", "") != "alert_row")]
    return ids[:1]


def reason_cards(rules_fired: list[str], reasons: list[str], facts: list[Any]) -> tuple[list[dict], list[str]]:
    """One card per fired rule (max 3, in the scorecard's highest-points-first reason order), with its reason as
    the body and its backing fact id. A rule-like reason whose rule did not fire becomes an 'Other signal' card.
    Returns (cards, leftover reasons for the 'Also:' line)."""
    cards, also, used = [], [], set()
    for r in reasons:  # reasons are already sorted by points (src/score.py)
        rule = rule_for_reason(r)
        if rule and rule in rules_fired and rule not in used:
            used.add(rule)
            cards.append({"title": RULE_LABELS[rule], "body": plain_reason(r), "rule": rule,
                          "fact_ids": facts_for_rule(rule, facts)})  # fmt: skip
        elif rule and rule not in rules_fired and rule not in ("R6_XCCY",):
            cards.append({"title": "Other signal", "body": plain_reason(r), "rule": None, "fact_ids": []})
        else:
            also.append(short_usd(r))
    for rule in rules_fired:  # a fired rule without a reason line still gets a card
        if rule not in used:
            cards.append({"title": RULE_LABELS.get(rule, rule), "body": "This rule fired today.", "rule": rule,
                          "fact_ids": facts_for_rule(rule, facts)})  # fmt: skip
    return cards[:MAX_REASON_CARDS], also + [c["title"] + ": " + c["body"] for c in cards[MAX_REASON_CARDS:]]


# ---------- peer comparison ----------
def peer_wording(pct: float | None) -> str:
    """>=90 unusual, 70-89 somewhat unusual, <70 typical. None: not enough history."""
    if pct is None:
        return "Not enough history to compare"
    if pct >= 90:
        return "Unusual for its peer group"
    if pct >= 70:
        return "Somewhat unusual for its peer group"
    return "Typical for its peer group"


def peer_group(text: str) -> tuple[str | None, str | None]:
    """F7 text "Peer group P1 'mid-volume …' (11.0% of accounts)…" -> ('P1', 'mid-volume …')."""
    code = re.search(r"Peer group (P\d+)", text)
    name = re.search(r"'([^']+)'", text)
    return (code.group(1) if code else None), (name.group(1) if name else None)


# ---------- pattern check ----------
def pattern_status(hit: dict[str, Any], chosen: str | None) -> tuple[str, str]:
    """(css class, wording) for a retrieved typology: the claimed one is 'supported'."""
    if hit.get("id") == chosen and hit.get("may_claim"):
        return "sa-ok", "supported ✅"
    if hit.get("may_claim"):
        return "sa-muted", "possible, not chosen"
    return "sa-muted", "not claimed: evidence missing ❌"


# ---------- text ----------
_CITE = re.compile(r"\[\s*((?:F\d+|T\d{2})(?:\s*[,;]\s*(?:F\d+|T\d{2}))*)\s*\]")


def chip(i: str) -> str:
    cls = "sa-chip sa-chip-t" if i.startswith("T") else "sa-chip"
    return f'<span class="{cls}">{html.escape(i)}</span>'


def citations_html(text: str) -> str:
    """Escape the text and turn [F1] / [F1, F2] / [T10] citations into chips (for st.markdown with HTML)."""

    def rep(m: re.Match) -> str:
        return " ".join(chip(i) for i in re.split(r"\s*[,;]\s*", m.group(1)))

    return _CITE.sub(rep, html.escape(text)).replace("$", "\\$")


def cited(text: str) -> set[str]:
    return {i for m in _CITE.finditer(text) for i in re.split(r"\s*[,;]\s*", m.group(1))}


def day_label(day: str) -> str:
    """'2022-09-09' -> '9 Sep 2022'."""
    d = date.fromisoformat(str(day)[:10])
    return f"{d.day} {d.strftime('%b %Y')}"
