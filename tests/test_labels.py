"""Plain-language labels of the unified alert screen (app/labels.py): pure, no Streamlit, no DB."""

from __future__ import annotations

from app.labels import (
    RULE_LABELS,
    RULE_REASON_PATTERNS,
    STATUS_TEXT,
    citations_html,
    day_label,
    peer_group,
    peer_wording,
    plain_reason,
    rank_lines,
    reason_cards,
    risk_band,
    rule_for_reason,
    short_usd,
)
from src.evidence import Fact

ALL_RULES = ["R1_LARGE", "R2_STRUCT", "R3_FANIN", "R4_FANOUT", "R5_PASSTHRU", "R6_XCCY", "R7_NEWCP"]


def _f(i: str, values: dict, text: str = "", q: str = "account_legs") -> Fact:
    return Fact(id=i, text=text, values=values, query_name=q, params=[])


def test_risk_band_thresholds():
    assert risk_band(70)[1] == "Very high priority" and risk_band(72.2)[0] == "veryhigh"
    assert risk_band(69.9)[1] == "High priority" and risk_band(55)[1] == "High priority"
    assert risk_band(54.9)[1] == "Medium priority" and risk_band(40)[1] == "Medium priority"
    assert risk_band(39.9)[1] == "Low priority" and risk_band(0)[0] == "low"


def test_all_seven_rules_have_labels_and_reason_patterns():
    assert set(RULE_LABELS) == set(ALL_RULES) == set(RULE_REASON_PATTERNS)
    assert all("_" not in v for v in RULE_LABELS.values())  # plain words, not codes
    assert set(STATUS_TEXT) == {"passed", "repaired", "blocked", "unavailable"}


def test_reason_strings_from_the_scorecard_match_their_rules():
    assert rule_for_reason("Pass-through: 133% of 2,308,421 USD inflow sent out within 2 days") == "R5_PASSTHRU"
    assert rule_for_reason("Fan-in: 17 distinct senders today") == "R3_FANIN"
    assert rule_for_reason("Fan-out: 8 distinct receivers today") == "R4_FANOUT"
    assert rule_for_reason("Large value: largest transaction 31,342,787 USD") == "R1_LARGE"
    assert rule_for_reason("2 cross-currency or high-risk-format transactions") == "R6_XCCY"
    assert rule_for_reason("2 rules fired together") is None
    assert rule_for_reason("10 distinct counterparties today") is None


def test_peer_wording_thresholds():
    assert peer_wording(99.9) == "Unusual for its peer group" and peer_wording(90) == "Unusual for its peer group"
    assert peer_wording(89.9) == "Somewhat unusual for its peer group" and peer_wording(70).startswith("Somewhat")
    assert peer_wording(69.9) == "Typical for its peer group" and peer_wording(34.9) == "Typical for its peer group"
    assert peer_wording(None) == "Not enough history to compare"
    assert peer_group("Peer group P1 'mid-volume balanced' (11.0% of accounts).") == ("P1", "mid-volume balanced")


def test_rank_lines_flag_when_amount_order_buries_the_alert():
    a, b, note = rank_lines(28, 2228, 3771)
    assert a == "#28 of 3,771 by risk" and b == "#2,228 if sorted by amount" and "bury" in note
    assert rank_lines(14, 30, 3771)[2] is None
    assert "near the top" in rank_lines(3770, 5, 3771)[2]


def test_reason_cards_demo1_one_card_per_rule_with_real_fact_ids():
    facts = [
        _f("F2", {"n_senders": 2, "n_receivers": 8}),
        _f("F3", {"in_2d_usd": 1, "out_2d_usd": 1, "out_pct_of_in": 133}),
        _f("F6", {"score": 61.1}, "Rules fired: R4_FANOUT, R5_PASSTHRU.", "alert_row"),
    ]
    reasons = ["Pass-through: 133% of 2,308,421 USD inflow sent out within 2 days",
               "Fan-out: 8 distinct receivers today", "2 rules fired together", "10 distinct counterparties today"]  # fmt: skip
    cards, also = reason_cards(["R4_FANOUT", "R5_PASSTHRU"], reasons, facts)
    assert [c["rule"] for c in cards] == ["R5_PASSTHRU", "R4_FANOUT"]  # highest points first
    assert cards[0]["title"] == "Money in, then straight out" and cards[0]["fact_ids"] == ["F3"]
    assert cards[0]["body"] == "133% of $2.31M inflow sent out within 2 days"
    assert cards[1]["fact_ids"] == ["F2"] and cards[1]["body"] == "8 distinct receivers today"
    assert also == ["2 rules fired together", "10 distinct counterparties today"]


def test_reason_cards_large_value_cites_the_alert_row_not_prior_alerts():
    facts = [_f("F5", {}, "2022-09-06: R1_LARGE", "prior_alerts"),
             _f("F6", {}, "Rules fired: R1_LARGE.", "alert_row")]  # fmt: skip
    cards, _ = reason_cards(["R1_LARGE"], ["Large value: largest transaction 20,165,315 USD"], facts)
    assert cards[0]["fact_ids"] == ["F6"] and cards[0]["body"] == "Largest transaction $20.17M"


def test_reason_cards_cap_and_fallbacks():
    reasons = ["Fan-in: 17 distinct senders today", "Fan-out: 423 distinct receivers today",
               "Large value: largest transaction 31,342,787 USD", "3 rules fired together"]  # fmt: skip
    cards, also = reason_cards(["R1_LARGE", "R3_FANIN", "R4_FANOUT", "R7_NEWCP"], reasons, [])
    assert len(cards) == 3 and also[0] == "3 rules fired together"
    assert any("Many brand-new counterparties" in a for a in also)  # 4th card spills onto the Also line
    cards, _ = reason_cards(["R2_STRUCT"], [], [])  # a fired rule with no reason text still gets a card
    assert cards[0]["title"] == RULE_LABELS["R2_STRUCT"]
    cards, _ = reason_cards([], ["Fan-in: 3 distinct senders today"], [])  # rule reason, rule not fired
    assert cards[0]["title"] == "Other signal"


def test_text_helpers():
    assert short_usd("10,446 USD and 143,000,005 USD") == "$10.4K and $143.00M"
    assert plain_reason("Fan-out: 8 distinct receivers today") == "8 distinct receivers today"
    out = citations_html("Outflows <b> [F1, F3] like [T10].")
    assert "&lt;b&gt;" in out and out.count('class="sa-chip"') == 2 and "sa-chip-t" in out
    assert day_label("2022-09-09") == "9 Sep 2022"
