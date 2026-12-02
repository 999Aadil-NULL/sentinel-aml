"""v2 step 3: LangGraph investigation graph with FakeLLM (offline). V2_PLAN §4 tests."""

import json
from pathlib import Path

import pytest

from src.agents.graph import (
    Budgets,
    Deps,
    build_graph,
    make_checkpointer,
    resume_investigation,
    start_investigation,
)
from src.agents.tools import ToolError, validate_call
from src.audit import AuditLog
from src.llm import FakeLLM
from src.typology.index import TypologyIndex
from src.typology.kb import load_kb

FIX = Path(__file__).parent / "fixtures"
HUB = "2022-09-02|70_FANIN01"


class FakeEmbedder:
    def encode(self, texts, normalize_embeddings=True):
        import numpy as np

        from src.typology.index import tokenize

        out = np.zeros((len(texts), 64))
        for i, t in enumerate(texts):
            for w in tokenize(t):
                out[i, sum(map(ord, w)) % 64] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


class FakeReranker:
    def predict(self, pairs):
        import numpy as np

        return np.array([float(len(set(q.split()) & set(d.split()))) for q, d in pairs])


class DownLLM:
    name = "down"

    def complete(self, prompt, schema=None):
        raise ConnectionError("503 UNAVAILABLE")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    from src.alerts import build_alerts
    from src.common import load_config
    from src.db import build_db
    from src.ingest import add_usd, derive_fx, read_trans_csv

    tmp = tmp_path_factory.mktemp("agents")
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
def index():
    return TypologyIndex(load_kb(FIX / "kb"), FakeEmbedder(), FakeReranker(), query_prefix="")


@pytest.fixture(scope="module")
def f6(db):
    from src.db import connect_ro
    from src.evidence import build_evidence

    con = connect_ro(db)
    try:
        return {f.id: f.values for f in build_evidence(con, HUB).facts}["F6"]
    finally:
        con.close()


PLAN = json.dumps({"hypotheses": ["T01 fan-in", "T99"], "tool_calls": [
    {"tool": "account_legs", "params": {}, "why": "flows"},
    {"tool": "prior_alerts", "params": {"days": 3}, "why": "history"}]})  # fmt: skip
NO_FOLLOWUP = json.dumps({"tool_calls": []})
UNCLEAR = json.dumps({"typology_id": "unclear", "fact_ids": [], "rationale": "mixed evidence"})


def narrative(f6, total="38,000"):
    return json.dumps({
        "summary": f"The account received 4 transfers totalling {total} USD and sent 2 transfers totalling "
                   f"36,000 USD [F1]. Insufficient evidence for a typology. Risk score {f6['score']}/100, rank "
                   f"{f6['rank_in_day']:,.0f} of {f6['alerts_in_day']:,.0f} alerts [F6].",
        "typology_id": "unclear",
        "red_flags": [{"text": "4 transfers received", "fact_ids": ["F1"]}],
        "missing_information": ["KYC profile"], "next_steps": ["Review the senders"],
    })  # fmt: skip


def run(db, tmp_path, index, llm, budgets=None):
    audit = AuditLog(tmp_path / "audit.duckdb")
    deps = Deps(db_path=db, llm=llm, index=index, audit=audit, budgets=budgets or Budgets())
    cp = make_checkpointer(tmp_path / "cp.sqlite")
    app = build_graph(deps, cp)
    tid, res = start_investigation(app, HUB, run_id="r1")
    return app, tid, res, audit


def test_graph_pauses_for_human_review_then_records_decision(db, tmp_path, index, f6):
    llm = FakeLLM([PLAN, NO_FOLLOWUP, UNCLEAR, narrative(f6)])
    app, tid, res, audit = run(db, tmp_path, index, llm)
    assert "__interrupt__" in res and res["status"] == "passed" and not res["degraded"]
    assert res["__interrupt__"][0].value["alert_id"] == HUB
    assert not any(e["event"] == "decision" for e in audit.events(HUB))  # nothing decided before the human
    assert [t["tool"] for t in res["tool_log"]] == ["account_legs", "prior_alerts", "typology_search"]
    assert res["llm_calls"] == 4
    assert res["plan"]["hypotheses"] == ["T01"]  # "T01 fan-in" parsed; unknown T99 dropped
    events = {e["event"] for e in audit.events(HUB)}
    assert {"agent_step", "tool_call", "llm_call", "validation"} <= events
    out = resume_investigation(app, tid, "escalate", "fan-in from 4 senders, checked facts")
    assert out["decision"]["decision"] == "escalate"
    d = [e for e in audit.events(HUB) if e["event"] == "decision"]
    assert len(d) == 1 and d[0]["actor"] == "investigator"


def test_resume_works_with_a_fresh_checkpointer(db, tmp_path, index, f6):
    """Streamlit rerun / restart: a new app on the same SQLite file resumes the paused investigation."""
    llm = FakeLLM([PLAN, NO_FOLLOWUP, UNCLEAR, narrative(f6)])
    _, tid, _, audit = run(db, tmp_path, index, llm)
    app2 = build_graph(Deps(db_path=db, llm=llm, index=index, audit=audit), make_checkpointer(tmp_path / "cp.sqlite"))
    assert resume_investigation(app2, tid, "close", "normal activity")["decision"]["decision"] == "close"


def test_invalid_resume_is_refused(db, tmp_path, index, f6):
    app, tid, _, audit = run(db, tmp_path, index, FakeLLM([PLAN, NO_FOLLOWUP, UNCLEAR, narrative(f6)]))
    out = resume_investigation(app, tid, "auto_close", "x")
    assert "__interrupt__" in out and "error" in out["__interrupt__"][0].value  # still paused
    assert not any(e["event"] == "decision" for e in audit.events(HUB))
    assert resume_investigation(app, tid, "need_info", "ask for KYC")["decision"]["decision"] == "need_info"


def test_plan_with_non_allowlisted_tool_is_rejected(db, tmp_path, index, f6):
    bad_plan = json.dumps({"hypotheses": [], "tool_calls": [{"tool": "run_sql", "params": {"q": "DROP TABLE"}}]})
    _, _, res, _ = run(db, tmp_path, index, FakeLLM([bad_plan, NO_FOLLOWUP, UNCLEAR, narrative(f6)]))
    assert res["plan"]["source"].startswith("default") and "run_sql" in res["plan"]["rejected"][0]
    assert "run_sql" not in [t["tool"] for t in res["tool_log"]]


def test_tool_params_are_schema_checked_and_scoped():
    alert = {"alert_id": HUB, "account_id": "70_FANIN01", "day": "2022-09-02"}
    with pytest.raises(ToolError):
        validate_call("prior_alerts", {"account": "70_FANIN01", "day": "2022-09-02", "days": 30}, alert)
    with pytest.raises(ToolError):
        validate_call("two_hop_flow", {"account": "70_OTHER", "day": "2022-09-02"}, alert)
    validate_call("two_hop_flow", {"account": "70_FANIN01", "day": "2022-09-02", "max_edges": 30}, alert)


def test_repair_loop_runs_at_most_once(db, tmp_path, index, f6):
    bad = narrative(f6, total="99,999")
    _, _, res, _ = run(db, tmp_path, index, FakeLLM([PLAN, NO_FOLLOWUP, UNCLEAR, bad]))
    assert res["status"] == "blocked" and res["draft"]["narrative"] is None
    assert [r["node"] for r in res["llm_log"]].count("writer_agent") == 2


def test_budget_exceeded_degrades_to_fixed_path(db, tmp_path, index, f6):
    llm = FakeLLM([PLAN, narrative(f6)])  # 2nd call onwards: the single-call narrative
    _, _, res, audit = run(db, tmp_path, index, llm, Budgets(llm_calls=1))
    assert res["degraded"] and "budget" in res["degrade_reason"]
    assert res["status"] == "passed" and "__interrupt__" in res  # still paused for the human
    assert any(e["event"] == "degraded" for e in audit.events(HUB))


def test_llm_failure_degrades_and_still_pauses(db, tmp_path, index):
    _, _, res, _ = run(db, tmp_path, index, DownLLM())
    assert res["degraded"] and res["status"] == "unavailable" and "__interrupt__" in res
    assert {f["id"] for f in res["__interrupt__"][0].value["facts"]} >= {"F1", "F5", "F6"}  # facts only


def test_two_hop_flow_reports_forwarding_share(db):
    from src.agents.tools import run_tool
    from src.db import connect_ro
    from src.evidence import Fact
    from src.validator import validate

    con = connect_ro(db)
    try:
        alert = {"alert_id": HUB, "account_id": "70_FANIN01", "day": "2022-09-02"}
        f = run_tool(con, alert, "two_hop_flow", {"account": "70_FANIN01", "day": "2022-09-02"})["facts"][0]
    finally:
        con.close()
    v = f["values"]
    assert v["n_forwarding_50"] <= v["n_forwarding"] <= v["n_receivers_2d"] and v["forward_share_min_pct"] == 50
    assert "sent on at least 50% of what this account sent them" in f["text"]
    errs = validate({"summary": f["text"] + " [F9]", "red_flags": []}, [Fact(**f)])
    assert not [e for e in errs if "does not match" in e], errs  # every number in F9 is in its values
