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


# ---------- round 2: queue rows ----------
RULE_SHORT = {  # second line of a queue row: "+ Many receivers"
    "R1_LARGE": "Very large transfer",
    "R2_STRUCT": "Just under the limit",
    "R3_FANIN": "Many senders",
    "R4_FANOUT": "Many receivers",
    "R5_PASSTHRU": "Straight out",
    "R6_XCCY": "Currency conversion",
    "R7_NEWCP": "New counterparties",
}
BANDS = ["Very high", "High", "Medium", "Low"]


def band_name(score: float) -> str:
    """Short band name for filters: Very high / High / Medium / Low (same thresholds as risk_band)."""
    return {"veryhigh": "Very high", "high": "High", "medium": "Medium", "low": "Low"}[risk_band(score)[0]]


def score_dot(score: float) -> str:
    """Queue score-pill dot: red >= 70, amber 55-69, neutral below."""
    return "red" if score >= 70 else "amber" if score >= 55 else "neutral"


def queue_row_text(rules_fired: list[str], top_reason: str) -> tuple[str, str]:
    """(bold title, muted line) for a queue row: the top reason's rule in plain words, the other rules below.
    Never a rule code: an unknown rule shows as 'Other rule'."""
    rule = rule_for_reason(top_reason or "")
    if rule and rule in rules_fired:
        title, others = RULE_LABELS[rule], [r for r in rules_fired if r != rule]
    else:
        title, others = plain_reason(top_reason or "Rule fired"), list(rules_fired)
    return title, " · ".join(f"+ {RULE_SHORT.get(r, 'Other rule')}" for r in others)


def fmt_usd(v: float) -> str:
    """2308421 -> '$2.31M', 1_000_000 -> '$1M', 10446 -> '$10.4K', 950 -> '$950'."""
    v = float(v)

    def trim(x: float, nd: int) -> str:
        return f"{x:.{nd}f}".rstrip("0").rstrip(".")

    if v >= 1e9:
        return f"${trim(v / 1e9, 2)}B"
    if v >= 1e6:
        return f"${trim(v / 1e6, 2)}M"
    if v >= 1e3:
        return f"${trim(v / 1e3, 1)}K"
    return f"${v:,.0f}"


def paginate(n_items: int, page: int, per_page: int = 20) -> tuple[int, int, int, int]:
    """(start, end, page clamped to 1..n_pages, n_pages) for a list of n_items."""
    n_pages = max(1, -(-n_items // per_page))
    page = min(max(int(page), 1), n_pages)
    start = (page - 1) * per_page
    return start, min(start + per_page, n_items), page, n_pages


def page_numbers(current: int, n_pages: int, around: int = 1) -> list[int | None]:
    """Numbered page buttons with gaps (None): 1 … 4 5 6 … 189."""
    keep = {1, n_pages, *range(current - around, current + around + 1)}
    out: list[int | None] = []
    for p in range(1, n_pages + 1):
        if p in keep:
            out.append(p)
        elif out and out[-1] is not None:
            out.append(None)
    return out


# ---------- round 2: pattern-check requirements as sentences ----------
_OP = {">=": "≥", "<=": "≤", "==": "=", ">": ">", "<": "<"}
# value name -> sentence template; {op} {thr} {val} are filled in (USD values are formatted with fmt_usd)
REQUIREMENT_SENTENCES = {
    "in_2d_usd": "Received {op} {thr} in 2 days ({val})",
    "out_2d_usd": "Sent {op} {thr} in 2 days ({val})",
    "out_pct_of_in": "Sent out {op} {thr}% of it ({val}%)",
    "n_in": "{op} {thr} incoming transfers today ({val})",
    "n_out": "{op} {thr} outgoing transfers today ({val})",
    "n_senders": "{op} {thr} different senders ({val})",
    "n_receivers": "{op} {thr} different receivers ({val})",
    "n_sender_banks": "Senders at {op} {thr} banks ({val})",
    "n_receiver_banks": "Receivers at {op} {thr} banks ({val})",
    "n_high_risk_format": "{op} {thr} high-risk payment formats ({val})",
    "n_converging": "Split money meets again at {op} {thr} account(s) ({val})",
    "n_forwarding_50": "{op} {thr} receiver(s) passed on half or more ({val})",
    "n_return": "Money came back to the account ({val})",
    "n_second_hop": "{op} {thr} accounts one step further ({val})",
}
FLAG_SENTENCES = {"flag_no_pass_through": "Money passed straight through"}  # == 0 means the flag is off
EVIDENCE_SENTENCES = {
    "two_hop_flow": "Where the money went next (two-hop flow)",
    "receivers_other_senders": "Who else paid the receivers",
    "struct_count": "Count of transfers just under the limit",
}
_USD_VALUES = {"in_2d_usd", "out_2d_usd", "in_usd", "out_usd", "max_usd"}


def _num(x: float) -> str:
    x = float(x)
    return f"{x:,.0f}" if x.is_integer() else f"{x:,.1f}"


def requirement_sentence(value: str, op: str, threshold: float, actual: float | None) -> str:
    """'in_2d_usd', '>=', 1e6, 2308421 -> 'Received ≥ $1M in 2 days ($2.31M)'. Generic fallback for new fields."""
    if value in FLAG_SENTENCES:
        return FLAG_SENTENCES[value]
    fmt = fmt_usd if value in _USD_VALUES else _num
    val = "not in the evidence" if actual is None else fmt(actual)
    tpl = REQUIREMENT_SENTENCES.get(value)
    if tpl is None:
        return f"{value.replace('_', ' ')} {_OP.get(op, op)} {fmt(threshold)} ({val})"
    s = tpl.format(op=_OP.get(op, op), thr=fmt(threshold), val=val)
    return s[:1].upper() + s[1:]


def evidence_sentence(name: str) -> str:
    return EVIDENCE_SENTENCES.get(name, name.replace("_", " ").capitalize())
