"""v2 step 2: typology library, retrieval (offline fakes), requirement checks, validator, drafter.

Uses a 3-document fixture (T01 fan-in, T02 fan-out, T10 pass-through), a hashing fake embedder and a
word-overlap fake reranker: no network, no model downloads.
"""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from src.evidence import Evidence, Fact
from src.llm import FakeLLM
from src.typology.check import check_requirements, supported
from src.typology.index import TypologyIndex, rrf, tokenize
from src.typology.kb import chunks, load_kb
from src.typology.narrative import downgrade, draft_narrative_v3, t_cited, validate_v3
from src.typology.query import build_query

KB = load_kb(Path(__file__).parent / "fixtures/kb")


class FakeEmbedder:
    def encode(self, texts, normalize_embeddings=True):
        out = np.zeros((len(texts), 256))
        for i, t in enumerate(texts):
            for w in tokenize(t):
                out[i, sum(map(ord, w)) % 256] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


class FakeReranker:
    def predict(self, pairs):
        return np.array([len(set(tokenize(q)) & set(tokenize(d))) / (1 + len(tokenize(d)) ** 0.5) for q, d in pairs])


@pytest.fixture(scope="module")
def index():
    return TypologyIndex(KB, FakeEmbedder(), FakeReranker(), query_prefix="")


def F(i, **values):
    return Fact(id=i, text=f"{i} " + ", ".join(f"{k} {v}" for k, v in values.items()), values=values,
                query_name="q", params=[])  # fmt: skip


def evidence(n_receivers=865, n_out=1730, n_senders=14):
    facts = [
        Fact(id="F1", text=f"received 14 transfers totalling 3,109 USD and sent {n_out:,} transfers totalling "
                           "970,697,653 USD", values={"n_in": 14, "in_usd": 3109, "n_out": n_out, "out_usd": 970697653},
             query_name="q", params=[]),
        Fact(id="F2", text=f"Inflows came from {n_senders} distinct accounts at 14 banks; outflows went to "
                           f"{n_receivers} distinct accounts at 49 banks.",
             values={"n_senders": n_senders, "n_sender_banks": 14, "n_receivers": n_receivers, "n_receiver_banks": 49},
             query_name="q", params=[]),
        Fact(id="F3", text="inflows were 3,109 USD and outflows 1,029,229,896 USD; outflows were 331,048.5 times "
                           "inflows, so funds did not simply pass through.",
             values={"in_2d_usd": 3109, "out_2d_usd": 1029229896, "out_times_in": 331048.5, "flag_no_pass_through": 1},
             query_name="q", params=[]),
        Fact(id="F6", text="Risk score 77.8/100, rank 1 of 3,771 alerts that day.",
             values={"score": 77.8, "score_scale": 100, "rank_in_day": 1, "alerts_in_day": 3771}, query_name="q", params=[]),
    ]  # fmt: skip
    return Evidence(alert={"alert_id": "2022-09-09|70_X", "account_id": "70_X", "day": "2022-09-09",
                           "rules_fired": ["R4_FANOUT"]}, facts=facts, edges=[])  # fmt: skip


def narr(tid="T02", receivers="865", extra=""):
    cite = f" consistent with fan-out [{tid}]" if tid != "unclear" else " insufficient evidence for a typology"
    return {
        "summary": f"The account received 14 transfers totalling 3,109 USD and sent 1,730 transfers totalling "
                   f"970,697,653 USD [F1] to {receivers} distinct accounts [F2]; activity is{cite}. Risk score "
                   f"77.8/100, rank 1 of 3,771 alerts that day [F6].{extra}",
        "typology_id": tid,
        "red_flags": [{"text": f"{receivers} distinct receivers", "fact_ids": ["F2"]}],
        "missing_information": ["KYC profile"], "next_steps": ["Review the receivers"],
    }  # fmt: skip


# ---------- kb ----------
def test_kb_parses_front_matter_and_sections():
    assert [t.id for t in KB] == ["T01", "T02", "T10"]
    t02 = KB[1]
    assert t02.evidence_requirements[0].fact == "F2" and t02.evidence_requirements[0].threshold == 8
    assert {"Definition", "Red flags", "What would weaken the hypothesis", "What to check next"} <= set(t02.sections)
    assert all(s["url"].startswith("https://") for s in t02.sources)
    assert len(chunks(KB)) == 12  # 4 sections x 3 docs


def test_real_kb_has_12_approved_typologies_with_sources():
    kb = load_kb()
    assert len(kb) == 12 and len({t.id for t in kb}) == 12
    assert all(t.sources and t.sections.get("Definition") for t in kb)


# ---------- retrieval ----------
def test_rrf_rewards_agreement():
    s = rrf([[0, 1, 2], [1, 0, 2]])
    assert s[0] == s[1] > s[2]


@pytest.mark.parametrize("method", ["bm25", "dense", "hybrid", "hybrid_rerank"])
def test_search_finds_fan_out(index, method):
    hits = index.search("fan-out many distinct receivers 865 at 49 banks, one account pays many accounts", method, 3)
    assert hits[0]["id"] == "T02" and len(hits) == 3 and len({h["id"] for h in hits}) == 3


def test_query_is_built_from_facts():
    q = build_query(evidence().facts)
    assert "fan-out many distinct receivers 865 at 49 banks" in q and "fan-in many distinct senders 14" in q
    assert "did not pass through" in q
    assert "few receivers 2" in build_query(evidence(n_receivers=2).facts)


# ---------- requirement checks (code) ----------
def test_requirements_hold_and_fail():
    t02 = {t.id: t for t in KB}["T02"]
    assert check_requirements(t02, evidence().facts) == []
    probs = check_requirements(t02, evidence(n_receivers=2).facts)  # the Demo 3 gap: "fan-out" with 2 receivers
    assert len(probs) == 1 and "F2.n_receivers >= 8, but it is 2" in probs[0]
    assert supported(KB, evidence().facts) == ["T01", "T02"]  # T10 fails: F3 says no pass-through
    t10 = {t.id: t for t in KB}["T10"]
    assert any("flag_no_pass_through" in p for p in check_requirements(t10, evidence().facts))


def test_requires_evidence_blocks_until_available():
    t02 = {t.id: t for t in KB}["T02"].model_copy(update={"requires_evidence": ["two_hop_flow"]})
    assert any("two_hop_flow" in p for p in check_requirements(t02, evidence().facts))
    assert check_requirements(t02, evidence().facts, {"two_hop_flow"}) == []


# ---------- validator v3 ----------
KBD = {t.id: t for t in KB}
RETRIEVED = ["T02", "T01", "T10"]


def test_v3_valid_claim_passes():
    assert validate_v3(narr(), evidence(), KBD, RETRIEVED) == []


def test_v3_rejects_claim_whose_requirements_fail():
    errs = validate_v3(narr(receivers="2"), evidence(n_receivers=2), KBD, RETRIEVED)
    assert any("n_receivers >= 8, but it is 2" in e for e in errs)


def test_v3_rejects_unretrieved_or_unknown_typology():
    assert any("not among the retrieved" in e for e in validate_v3(narr(), evidence(), KBD, ["T01", "T10"]))
    assert any("T99 does not exist" in e for e in validate_v3(narr(extra=" See [T99]."), evidence(), KBD, RETRIEVED))


def test_v3_claim_must_be_cited_in_summary_with_its_facts():
    n = narr()
    n["summary"] = n["summary"].replace(" [T02]", "")
    assert any("must name the typology" in e for e in validate_v3(n, evidence(), KBD, RETRIEVED))
    n = narr()
    n["summary"] = n["summary"].replace(" [F2]", "")
    n["red_flags"] = [{"text": "many receivers", "fact_ids": ["F1"]}]
    assert any("relies on F2" in e for e in validate_v3(n, evidence(), KBD, RETRIEVED))


def test_v3_unclear_must_not_cite_typologies():
    assert validate_v3(narr("unclear"), evidence(), KBD, RETRIEVED) == []
    assert any("'unclear' but the text cites" in e for e in validate_v3(narr("unclear", extra=" [T02]"), evidence(), KBD, RETRIEVED))


def test_v3_keeps_v1_checks():
    n = narr()
    n["summary"] = n["summary"].replace("970,697,653", "970,000,000,000")
    assert any("does not match" in e for e in validate_v3(n, evidence(), KBD, RETRIEVED))


def test_downgrade_removes_typology_claim():
    d = downgrade(narr())
    assert d["typology_id"] == "unclear" and not t_cited(d["summary"]) and "[F1]" in d["summary"]


# ---------- drafter with FakeLLM ----------
def test_draft_v3_passes(index):
    out = draft_narrative_v3(evidence(), FakeLLM([json.dumps(narr())]), index)
    assert out["status"] == "passed" and out["narrative"]["typology_id"] == "T02"
    assert "T02" in [c["id"] for c in out["candidates"]]  # order depends on the (fake) reranker


def test_draft_v3_downgrades_unsupported_typology_to_unclear(index):
    """Both attempts claim fan-out with 2 receivers: the narrative is kept, the typology becomes 'unclear'."""
    bad = json.dumps(narr(receivers="2"))
    out = draft_narrative_v3(evidence(n_receivers=2), FakeLLM([bad]), index)
    assert out["status"] == "repaired" and out["typology_downgraded"] is True
    assert out["narrative"]["typology_id"] == "unclear" and not re.search(r"\[T\d", out["narrative"]["summary"])


def test_draft_v3_blocks_on_wrong_numbers(index):
    n = narr()
    n["summary"] = n["summary"].replace("3,109", "9,999")
    out = draft_narrative_v3(evidence(), FakeLLM([json.dumps(n)]), index)
    assert out["status"] == "blocked" and out["narrative"] is None


def test_query_includes_two_hop_evidence():
    """Regression (v2 step 5): F9 must reach the retrieval query, or multi-hop typologies are never offered."""
    f9 = Fact(id="F9", text="", values={"n_receivers_2d": 865, "n_forwarding": 392, "n_second_hop": 627,
                                        "n_converging": 27, "n_return": 1}, query_name="q", params=[])  # fmt: skip
    q = build_query(evidence().facts + [f9])
    assert "392 receivers sent on to 627 further accounts" in q and "split and recombined" in q
    assert "round trip" in q and "layer" not in build_query(evidence().facts)


def test_revised_multi_hop_requirements():
    """Definition review (2026-12-02): stack needs >= 3 receivers forwarding >= 50%; bipartite needs evidence
    no tool provides (receivers' other senders), so it is never claimable."""
    kb = {t.id: t for t in load_kb()}
    def facts(fwd50, fwd=10, hop2=20, conv=0, ret=0, receivers=10):
        return evidence(n_receivers=receivers).facts + [Fact(id="F9", text="", query_name="q", params=[], values={
            "n_forwarding": fwd, "n_forwarding_50": fwd50, "n_second_hop": hop2, "n_converging": conv, "n_return": ret})]
    two = {"two_hop_flow"}
    assert check_requirements(kb["T07"], facts(fwd50=3), two) == []
    assert any("n_forwarding_50 >= 3, but it is 2" in p for p in check_requirements(kb["T07"], facts(fwd50=2), two))
    assert any("n_forwarding_50 >= 2" in p for p in check_requirements(kb["T04"], facts(fwd50=1, conv=5), two))
    assert check_requirements(kb["T04"], facts(fwd50=2, conv=1), two) == []
    assert any("receivers_other_senders" in p for p in check_requirements(kb["T06"], facts(fwd50=9), two))
    assert check_requirements(kb["T08"], facts(fwd50=1, receivers=2), two) == []
    assert check_requirements(kb["T05"], facts(fwd50=0, ret=1), two) == []  # cycle: reviewed, unchanged


def test_claimability_aggregate():
    from eval.typology_claimability_eval import aggregate

    rows = [{"two_hop": {"claimable": ["T07", "T02"], "top1": "T02", "top3": ["T02"], "ceiling": True,
                         "top1_correct": False, "top3_hit": False}},
            {"two_hop": {"claimable": [], "top1": "unclear", "top3": [], "ceiling": False,
                         "top1_correct": False, "top3_hit": False}}]  # fmt: skip
    a = aggregate(rows, "two_hop")
    assert a["n"] == 2 and a["ceiling"] == 0.5 and a["top1"] == 0.0 and a["unclear"] == 0.5
    assert a["claimable_counts"] == {"T07": 1, "T02": 1}
