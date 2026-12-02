"""v2 step 5: agent graph vs single call on the SAME 20-alert report-day sample (V2_PLAN §6).

  python -m eval.agent_eval [--fake]

Sample: the 20 alerts of results/narrative_eval.json (10 true + 10 false, spread by score).
Single call = facts F1-F7 -> typology retrieval -> one narrative call (prompt v3) -> validator (+1 repair).
Agent = the LangGraph investigation (triage, evidence + tools F8/F9, typology, writer, validator), run until
the human-review interrupt; it is NOT resumed, so no decision is recorded. Agent audit events and
checkpoints go to separate eval files (data/audit_eval.duckdb, data/checkpoints_eval.sqlite).
Labels/patterns are read only to score typology accuracy (evaluation only).

Quota guard: one QuotaGuard for the whole run. On the first HTTP 429 the run stops (no retries, no further
LLM calls); the partial result is written to results/agent_eval_aborted_quota.json and results/agent_eval.json
is NOT written. --pause waits between alerts (outside every timed region) to stay under per-minute limits.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import Counter
from typing import Any

from eval.typology_eval import PATTERN_TO_T, linked_true_alerts
from src.common import ROOT, load_config, meta, write_json

DONE = ("passed", "repaired", "blocked")


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    done = [r for r in rows if r["status"] in DONE]
    linked = [r for r in done if r["true_patterns"] and r["typology_id"] is not None]
    rate = lambda a, b: round(a / b, 4) if b else None  # noqa: E731
    lat = [r["latency_s"] for r in rows]
    return {
        "n": len(rows),
        "status_counts": dict(Counter(r["status"] for r in rows)),
        "first_try_pass": sum(r["first_try_ok"] for r in rows),
        "degraded": sum(bool(r.get("degraded")) for r in rows),
        "typology_downgraded": sum(bool(r.get("typology_downgraded")) for r in rows),
        "first_try_typology_errors": sum(
            any(e.startswith("typology:") for e in r["first_try_errors"]) for r in rows
        ),
        "typology_counts": dict(Counter(r["typology_id"] for r in done)),
        "linked_true_alerts": len(linked),
        "typology_accuracy_linked": rate(sum(r["correct"] for r in linked), len(linked)),
        "unclear_rate_linked": rate(sum(r["typology_id"] == "unclear" for r in linked), len(linked)),
        "llm_calls_mean": round(statistics.mean(r["llm_calls"] for r in rows), 2),
        "tool_calls_mean": round(statistics.mean(r["tool_calls"] for r in rows), 2),
        "tokens_mean": {
            "input": round(statistics.mean(r["input_tokens"] for r in rows)),
            "output": round(statistics.mean(r["output_tokens"] for r in rows)),
        },
        "latency_s": {"median": round(statistics.median(lat), 2), "max": round(max(lat), 2)},
    }


def run(fake: bool, pause_s: float = 0.0) -> dict[str, Any]:
    from src.agents.graph import Deps, build_graph, make_checkpointer, start_investigation
    from src.audit import AuditLog
    from src.db import connect_ro, default_db_path
    from src.evidence import build_evidence
    from src.typology.index import TypologyIndex, default_models
    from src.typology.kb import load_kb
    from src.typology.narrative import draft_narrative_v3

    cfg = load_config()
    sample = json.loads((ROOT / "results/narrative_eval.json").read_text(encoding="utf-8"))["alerts"]
    ids = [a["alert_id"] for a in sample]
    truth = {r["alert_id"]: r["patterns"] for r in linked_true_alerts(cfg).iter_rows(named=True)}
    label = {a["alert_id"]: a["label"] for a in sample}
    e, r = default_models()
    index = TypologyIndex(load_kb(), e, r)
    if fake:
        from src.llm import FakeLLM

        llm = FakeLLM(['{"tool_calls": []}'])
    else:
        from src.llm import GeminiLLM, QuotaGuard

        llm = GeminiLLM(guard=QuotaGuard())
    audit = AuditLog(ROOT / "data/audit_eval.duckdb")
    app = build_graph(
        Deps(db_path=default_db_path(), llm=llm, index=index, audit=audit),
        make_checkpointer(ROOT / "data/checkpoints_eval.sqlite"),
    )

    def score_typology(aid: str, tid: str | None) -> dict[str, Any]:
        pats = truth.get(aid, [])
        return {"true_patterns": pats, "correct": bool(tid) and tid in {PATTERN_TO_T[p] for p in pats}}

    single, agent = [], []
    con = connect_ro(default_db_path())
    try:
        for i, aid in enumerate(ids, 1):
            if i > 1 and pause_s:
                time.sleep(pause_s)  # rate pacing between alerts; not inside any timed region
            ev = build_evidence(con, aid, include_peer=True)
            res = draft_narrative_v3(ev, llm, index)
            tid = (res["narrative"] or {}).get("typology_id")
            single.append(
                {
                    "alert_id": aid,
                    "label": label[aid],
                    "status": res["status"],
                    "typology_id": tid,
                    "typology_downgraded": res["typology_downgraded"],
                    "first_try_errors": res["first_try_errors"],
                    "first_try_ok": res["status"] == "passed",
                    "llm_calls": res["attempts"],
                    "tool_calls": 0,
                    "input_tokens": res["input_tokens"],
                    "output_tokens": res["output_tokens"],
                    "latency_s": round(res["latency_s"], 2),
                    "candidates": [c["id"] for c in res["candidates"]],
                    **score_typology(aid, tid),
                }
            )
            t0 = time.perf_counter()
            _, st = start_investigation(app, aid, run_id=f"eval{i:02d}")
            lat = time.perf_counter() - t0
            draft = st.get("draft") or {}
            tid_a = (draft.get("narrative") or {}).get("typology_id")
            # first validation event of this run (the state only keeps the latest validation)
            vals = [json.loads(x["payload_json"]) for x in audit.events(aid) if x["event"] == "validation"]
            vals = [v for v in vals if v.get("run_id") == f"eval{i:02d}"]
            first_errs = vals[0].get("errors", []) if vals else []
            ll = st.get("llm_log", [])
            agent.append(
                {
                    "alert_id": aid,
                    "label": label[aid],
                    "status": st.get("status"),
                    "typology_id": tid_a,
                    "typology_downgraded": bool(draft.get("typology_downgraded")),
                    "degraded": bool(st.get("degraded")),
                    "degrade_reason": st.get("degrade_reason"),
                    "first_try_ok": st.get("status") == "passed" and not st.get("degraded"),
                    "first_try_errors": first_errs,
                    "llm_calls": st.get("llm_calls", 0),
                    "tool_calls": st.get("tool_calls", 0),
                    "input_tokens": sum(x.get("input_tokens", 0) for x in ll),
                    "output_tokens": sum(x.get("output_tokens", 0) for x in ll),
                    "latency_s": round(lat, 2),
                    "candidates": [h["id"] for h in st.get("typology_hits", [])],
                    "facts": sorted({f["id"] for f in st.get("facts", [])}, key=lambda x: int(x[1:])),
                    "plan_source": (st.get("plan") or {}).get("source"),
                    **score_typology(aid, tid_a),
                }
            )
            print(
                f"[{i:2}/20] {aid:<28} single={res['status']:<8} {tid!s:<8} | agent={st.get('status')!s:<8} "
                f"{tid_a!s:<8} llm={st.get('llm_calls')} tools={st.get('tool_calls')} {lat:.1f}s"
                + (" DEGRADED" if st.get("degraded") else "")
            )
            if getattr(llm, "guard", None) is not None and llm.guard.tripped:
                print(f"quota guard tripped after alert {i}: {llm.guard.reason}. Stopping.")
                break
    finally:
        con.close()
    guard = getattr(llm, "guard", None)
    return {
        "meta": meta(cfg),
        "model": llm.name,
        "aborted": f"quota guard tripped: {guard.reason}" if guard is not None and guard.tripped else None,
        "n_alerts_run": len(agent),
        "sample": "results/narrative_eval.json alerts (20, report days)",
        "agent_not_resumed": True,
        "labels_and_patterns_used_for": "typology accuracy only",
        "single_call": summarise(single),
        "agent": summarise(agent),
        "alerts": {"single_call": single, "agent": agent},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--pause", type=float, default=20.0, help="seconds between alerts (live runs)")
    a = ap.parse_args()
    out = run(a.fake, 0.0 if a.fake else a.pause)
    if out["aborted"]:
        write_json("results/agent_eval_aborted_quota.json", out)
        print(f"ABORTED ({out['aborted']}): wrote results/agent_eval_aborted_quota.json, not agent_eval.json")
    elif not a.fake:
        write_json("results/agent_eval.json", out)
    for k in ("single_call", "agent"):
        print(k, json.dumps(out[k]))
