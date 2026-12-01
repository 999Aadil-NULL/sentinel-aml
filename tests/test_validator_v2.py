"""Regression tests for alert 2022-09-09|70_100428A51 (Bitcoin hub, rank 1).

A prompt-v1 draft for this alert passed validation (after a repair that deleted the numbers) while being
vague ("received inflows and sent outflows", "a specific rank") and using typology
"pass-through/layering", although F3 says funds did not simply pass through.
Facts are copied from the evidence DB (scorecard v1.1) so the tests need no data files.
"""

import copy
import json
from pathlib import Path

from src.evidence import Fact
from src.validator import validate

FIX = json.loads((Path(__file__).parent / "fixtures/narratives_70_100428A51.json").read_text(encoding="utf-8"))


def F(i, text, **values):
    return Fact(id=i, text=text, values=values, query_name="q", params=[])


FACTS = [
    F("F1", "On 2022-09-09, account 70_100428A51 received 14 transfers totalling 3,109 USD and sent 1,730 "
            "transfers totalling 970,697,653 USD (self-transfers excluded).",
      n_in=14, in_usd=3109, n_out=1730, out_usd=970697653),
    F("F2", "Inflows came from 14 distinct accounts at 14 banks; outflows went to 865 distinct accounts at 49 banks.",
      n_senders=14, n_sender_banks=14, n_receivers=865, n_receiver_banks=49),
    F("F3", "Over 2022-09-08 and 2022-09-09, inflows were 3,109 USD and outflows 1,029,229,896 USD; outflows "
            "were 331,048.5 times inflows, so funds did not simply pass through.",
      in_2d_usd=3109, out_2d_usd=1029229896, out_times_in=331048.5, flag_no_pass_through=1),
    F("F4", "Transactions by payment format: Bitcoin 1,744. 0 transactions involved a currency change; 1,744 used "
            "a high-risk format (Bitcoin).", format_Bitcoin=1744, n_currency_change=0, n_high_risk_format=1744),
    F("F5", "Alerted on 3 of the previous 3 days (2022-09-06: R4_FANOUT; 2022-09-07: R4_FANOUT; "
            "2022-09-08: R4_FANOUT).", prior_alert_days=3, history_window_days=3),
    F("F6", "Risk score 77.8/100 (scorecard v1.1), rank 1 of 3,771 alerts that day. Rules fired: R1_LARGE, "
            "R3_FANIN, R4_FANOUT.", score=77.8, score_scale=100, rank_in_day=1, alerts_in_day=3771),
]  # fmt: skip


def test_vague_draft_fails_on_missing_key_figures():
    errs = validate(FIX["vague"], FACTS)
    missing = [e for e in errs if "missing key figure" in e]
    assert len(missing) == 4, errs  # F1 in/out totals, F6 score and rank all absent
    for key in ("F1 in_usd = 3,109", "F1 out_usd = 970,697,653", "F6 score = 77.8", "F6 rank_in_day = 1"):
        assert any(key in e for e in missing), (key, missing)


def test_vague_draft_fails_on_pass_through_typology():
    assert FIX["vague"]["possible_typology"] == "pass-through/layering"
    assert any("contradicts F3" in e for e in validate(FIX["vague"], FACTS))


def test_specific_draft_passes():
    """The eval's draft for the same alert states every key figure and uses 'unclear': it passes."""
    assert FIX["good"]["possible_typology"] == "unclear"
    assert validate(FIX["good"], FACTS) == []


def test_specific_draft_with_pass_through_typology_fails_only_on_typology():
    n = copy.deepcopy(FIX["good"]) | {"possible_typology": "pass-through/layering"}
    errs = validate(n, FACTS)
    assert len(errs) == 1 and "contradicts F3" in errs[0]
    assert validate(n | {"possible_typology": "fan-out"}, FACTS) == []


def test_pass_through_allowed_when_f3_shows_percentage():
    facts = [f if f.id != "F3" else F("F3", "outflows equal 95% of inflows.", out_pct_of_in=95,
                                         flag_no_pass_through=0) for f in FACTS]  # fmt: skip
    n = copy.deepcopy(FIX["good"]) | {"possible_typology": "pass-through/layering"}
    n["summary"] = n["summary"].split(" Over 2022-09-08")[0] + " Outflows equal 95% of inflows [F3]. " + \
        "The risk score was 77.8/100, ranking 1 of 3,771 alerts [F6]."
    n["red_flags"] = [rf for rf in n["red_flags"] if "F3" not in rf["fact_ids"]]  # they quote the old F3
    assert validate(n, facts) == []


def test_flags_are_not_quotable_numbers():
    """flag_no_pass_through = 1 must not make an unsupported '1' pass when citing F3."""
    n = copy.deepcopy(FIX["good"])
    n["red_flags"] = [{"text": "1 sign of layering", "fact_ids": ["F3"]}]
    assert any("red_flag 1: number 1 " in e for e in validate(n, FACTS))


def test_zero_figure_may_be_stated_in_words():
    facts = [F("F1", "received 0 transfers totalling 0 USD and sent 5 transfers totalling 40,781,524 USD",
               n_in=0, in_usd=0, n_out=5, out_usd=40781524)]  # fmt: skip
    ok = {"summary": "The account had no inflows and sent 5 transfers totalling 40,781,524 USD [F1].", "red_flags": []}
    assert validate(ok, facts) == []
    bad = {"summary": "The account sent 5 transfers totalling 40,781,524 USD [F1].", "red_flags": []}
    assert any("F1 in_usd" in e for e in validate(bad, facts))
