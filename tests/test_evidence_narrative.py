"""Evidence (read-only), validator, narrative repair/block flow with FakeLLM, audit log."""

import json
from pathlib import Path

import duckdb
import pytest

from src.audit import AuditLog
from src.db import build_db, connect_ro
from src.evidence import QUERIES, Fact, build_evidence
from src.llm import FakeLLM
from src.narrative import draft_narrative, render_prompt
from src.validator import extract_numbers, validate

FIX = Path(__file__).parent / "fixtures"
HUB = "2022-09-02|70_FANIN01"


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    from src.alerts import build_alerts
    from src.common import load_config
    from src.ingest import add_usd, derive_fx, read_trans_csv

    tmp = tmp_path_factory.mktemp("ev")
    t = read_trans_csv(FIX / "trans_50.csv")
    t = add_usd(t, derive_fx(t)["units_per_usd"])
    cfg = load_config()
    cfg["periods"] = {"calibration": ["2022-09-01", "2022-09-01"], "report": ["2022-09-02", "2022-09-03"]}
    cfg["rules"] |= {"fanin_min": 4, "fanout_min": 2, "passthru_min_in_usd": 5_000, "large_usd": 100_000}
    alerts, _ = build_alerts(t, cfg)
    t.write_parquet(tmp / "trans.parquet")
    alerts.write_parquet(tmp / "alerts.parquet")
    return build_db(tmp / "ev.duckdb", tmp / "trans.parquet", tmp / "alerts.parquet")


@pytest.fixture(scope="module")
def ev(db):
    con = connect_ro(db)
    try:
        return build_evidence(con, HUB)
    finally:
        con.close()


# ---------- read-only enforcement ----------
@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO alerts (alert_id) VALUES ('x')",
        "CREATE TABLE t (a INT)",
        "DELETE FROM trans",
        "DROP TABLE alerts",
    ],
)
def test_read_only_connection_rejects_writes(db, sql):
    con = connect_ro(db)
    try:
        with pytest.raises(duckdb.Error):
            con.execute(sql)
    finally:
        con.close()


def test_evidence_db_has_no_labels(db):
    con = connect_ro(db)
    try:
        cols = {r[0] for r in con.execute("SELECT column_name FROM information_schema.columns").fetchall()}
    finally:
        con.close()
    assert "is_laundering" not in cols and "label" not in cols


def test_queries_are_parameterised():
    for name, sql in QUERIES.items():
        assert "?" in sql, name
        assert "{" not in sql and "%s" not in sql, name  # no string formatting


# ---------- evidence ----------
def test_evidence_facts_values(ev):
    f = {x.id: x for x in ev.facts}
    assert [x.id for x in ev.facts] == ["F1", "F2", "F3", "F4", "F5", "F6"]
    assert f["F1"].values == {"n_in": 4, "in_usd": 38000, "n_out": 2, "out_usd": 36000}
    assert f["F2"].values == {"n_senders": 4, "n_sender_banks": 1, "n_receivers": 2, "n_receiver_banks": 1}
    assert f["F3"].values["out_pct_of_in"] == 95
    assert f["F5"].values["prior_alert_days"] == 0
    assert "38,000 USD" in f["F1"].text
    assert 0 < len(ev.edges) <= 30
    assert all(e["dst"] == "70_FANIN01" or e["src"] == "70_FANIN01" for e in ev.edges)


def test_every_number_in_fact_text_is_in_its_values(ev):
    """The validator relies on this: a fact never prints a number it doesn't carry."""
    for f in ev.facts:
        errs = validate({"summary": f.text + f" [{f.id}]", "red_flags": []}, ev.facts)
        assert not [e for e in errs if "does not match" in e], (f.id, errs)  # key-figure checks aside


def test_prompt_contains_no_reason_numbers_or_labels(ev):
    p = render_prompt(ev)
    assert "label" not in p.lower() and "is_laundering" not in p
    assert "F6" in p and "{{" not in p


# ---------- validator ----------
FACTS = [
    Fact(
        id="F1",
        text="received 14 transfers totalling 182,340 USD",
        values={"n_in": 14, "in_usd": 182340},
        query_name="q",
        params=[],
    ),  # fmt: skip
    Fact(
        id="F3", text="outflows equal 94% of inflows", values={"out_pct_of_in": 94}, query_name="q", params=[]
    ),
]


def good():
    return {
        "summary": "The account received 14 transfers totalling 182,340 USD [F1]; outflows equal 94% of inflows [F3].",
        "possible_typology": "pass-through/layering",
        "red_flags": [{"text": "94% of inflows sent on", "fact_ids": ["F3"]}],
        "missing_information": ["Customer profile and expected activity"],
        "next_steps": ["Review the counterparties in [F1]"],
    }


def test_validator_passes_good_narrative():
    assert validate(good(), FACTS) == []


def test_validator_catches_wrong_number():
    n = good()
    n["summary"] = n["summary"].replace("182,340", "192,340")
    errs = validate(n, FACTS)
    assert any("192340" in e for e in errs)


def test_validator_tolerates_rounding_within_1pct():
    n = good()
    n["summary"] = n["summary"].replace("182,340 USD", "182,000 USD")
    assert validate(n, FACTS) == []


def test_validator_catches_number_from_uncited_fact():
    n = good()
    n["red_flags"] = [{"text": "14 transfers in one day", "fact_ids": ["F3"]}]  # 14 lives in F1, not F3
    assert any("red_flag 1" in e and "14" in e for e in validate(n, FACTS))


def test_validator_catches_missing_and_unknown_citation():
    n = good()
    n["red_flags"] = [{"text": "many senders", "fact_ids": []}]
    assert any("no fact cited" in e for e in validate(n, FACTS))
    n["red_flags"] = [{"text": "many senders", "fact_ids": ["F9"]}]
    assert any("unknown fact F9" in e for e in validate(n, FACTS))


def test_validator_catches_banned_phrase():
    n = good()
    n["next_steps"] = ["File a SAR immediately"]
    assert any("banned phrase" in e for e in validate(n, FACTS))
    n = good()
    n["summary"] += " The customer is guilty."
    assert any("banned phrase" in e for e in validate(n, FACTS))


def test_extract_numbers_ignores_ids_dates_rules():
    t = "Account 10_8000EBD30 on 2022-09-07 fired R3_FANIN and R5_PASSTHRU [F2]; 1,250.5 USD and 12%."
    assert extract_numbers(t) == [1250.5, 12.0]


# ---------- narrative flow with FakeLLM ----------
def _narr_for(ev, summary_num="38,000"):
    f6 = {f.id: f for f in ev.facts}["F6"].values  # key figures (F1 totals, F6 score/rank) must be stated
    return json.dumps({
        "summary": f"Account received 4 transfers totalling {summary_num} USD and sent 2 transfers totalling "
                   f"36,000 USD [F1]; 95% of inflows were sent on [F3]. Risk score {f6['score']}/100, "
                   f"rank {f6['rank_in_day']:,.0f} of {f6['alerts_in_day']:,.0f} alerts [F6].",
        "possible_typology": "pass-through/layering",
        "red_flags": [{"text": "4 distinct senders in one day", "fact_ids": ["F2"]}],
        "missing_information": ["KYC profile"],
        "next_steps": ["Review sender accounts"],
    })  # fmt: skip


def test_narrative_passes_first_try(ev):
    out = draft_narrative(ev, FakeLLM([_narr_for(ev)]))
    assert out["status"] == "passed" and out["attempts"] == 1 and out["errors"] == []


def test_narrative_repaired_after_wrong_number(ev):
    llm = FakeLLM([_narr_for(ev, "48,000"), _narr_for(ev)])
    out = draft_narrative(ev, llm)
    assert out["status"] == "repaired" and out["attempts"] == 2
    assert out["first_try_errors"] and "48000" in out["first_try_errors"][0]
    assert "failed validation" in llm.prompts[1] and "48000" in llm.prompts[1]


def test_narrative_blocked_after_two_failures(ev):
    out = draft_narrative(ev, FakeLLM([_narr_for(ev, "48,000")]))
    assert out["status"] == "blocked" and out["narrative"] is None and out["attempts"] == 2


def test_narrative_bad_json_is_repaired_or_blocked(ev):
    out = draft_narrative(ev, FakeLLM(["not json", _narr_for(ev)]))
    assert out["status"] == "repaired"
    bad_typology = json.loads(_narr_for(ev)) | {"possible_typology": "guilty"}
    assert draft_narrative(ev, FakeLLM([json.dumps(bad_typology)]))["status"] == "blocked"


# ---------- audit ----------
def test_audit_log_insert_only(tmp_path):
    log = AuditLog(tmp_path / "audit.duckdb")
    log.append(HUB, "system", "narrative_drafted", {"status": "passed"}, "v1.0", "abc")
    log.append(HUB, "investigator", "decision", {"decision": "escalate", "note": "fan-in"})
    ev = log.events(HUB)
    assert [e["event"] for e in ev] == ["narrative_drafted", "decision"]
    with pytest.raises(ValueError):
        log.append(HUB, "investigator", "decision", {"decision": "auto_close"})
    with pytest.raises(ValueError):
        log.append(HUB, "llm", "decision", {"decision": "close"})  # the LLM is not an actor
    assert not any(hasattr(log, m) for m in ("update", "delete", "remove"))


def test_narrative_llm_unavailable_degrades_to_facts_only(ev):
    class DownLLM:
        name = "down"

        def complete(self, prompt, schema=None):
            raise ConnectionError("503 UNAVAILABLE")

    out = draft_narrative(ev, DownLLM())
    assert out["status"] == "unavailable" and out["narrative"] is None and "503" in out["errors"][0]


def test_validator_accepts_grouped_citations():
    """Regression: Gemini writes [F1, F3]; numbers from either cited fact must be accepted."""
    n = good()
    n["summary"] = "Received 14 transfers totalling 182,340 USD and sent 94% on [F1, F3]."
    assert validate(n, FACTS) == []
    n["summary"] = "Received 14 transfers [F1, F9]."
    assert any("unknown fact F9" in e for e in validate(n, FACTS))


def test_validator_flags_uncited_summary_with_numbers():
    n = good()
    n["summary"] = "The account received 14 transfers totalling 182,340 USD."
    assert "summary: no fact cited" in validate(n, FACTS)
    n["summary"] = "Insufficient evidence to describe a pattern."  # no numbers: the citation rule doesn't fire
    errs = validate(n, FACTS)
    assert "summary: no fact cited" not in errs
    assert any("missing key figure F1 in_usd" in e for e in errs)  # but prompt v2 requires the key figures


# ---------- v2: F7 peer fact ----------
def test_peer_fact_f7(tmp_path, db):
    import polars as pl

    from src.db import build_db

    con = connect_ro(db)
    try:
        assert len(build_evidence(con, HUB).facts) == 6  # v1 mode: no F7
        f7 = build_evidence(con, HUB, include_peer=True).facts[-1]  # DB without a peers table
        assert f7.id == "F7" and "insufficient history" in f7.text
    finally:
        con.close()
    pl.DataFrame({
        "alert_id": [HUB], "peer_group": [3], "peer_name": ["mid-volume fan-out hubs"],
        "group_share_pct": [2.1], "misalignment_pct": [99.4], "dev1_feature": ["receivers"], "dev1_z": [4.13],
        "dev2_feature": ["xccy_share"], "dev2_z": [-3.2], "dev3_feature": ["usd_out"], "dev3_z": [1.04],
    }).write_parquet(tmp_path / "peers.parquet")  # fmt: skip
    db2 = build_db(tmp_path / "ev2.duckdb", db.parent / "trans.parquet", db.parent / "alerts.parquet",
                   tmp_path / "peers.parquet")  # fmt: skip
    con = connect_ro(db2)
    try:
        ev = build_evidence(con, HUB, include_peer=True)
    finally:
        con.close()
    f7 = ev.facts[-1]
    assert "P3 'mid-volume fan-out hubs' (2.1% of accounts)" in f7.text
    assert "percentile 99.4" in f7.text and "distinct receivers z=+4.1" in f7.text and "z=-3.2" in f7.text
    assert f7.values["dev2_z"] == -3.2 and f7.values["dev2_abs_z"] == 3.2
    errs = validate({"summary": f7.text + " [F7]", "red_flags": []}, ev.facts)
    assert not [e for e in errs if "does not match" in e], errs  # every number in F7 is in its values
