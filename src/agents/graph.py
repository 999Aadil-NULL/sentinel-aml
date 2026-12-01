"""LangGraph investigation graph (V2_PLAN §4).

load_alert -> triage_agent -> evidence_agent -> typology_agent -> writer_agent -> validator
   validator: pass -> human_review · fail (first time) -> writer_agent · fail again -> blocked -> human_review
   any agent over budget / LLM error -> degrade (v1-style fixed path: fixed tools -> single-call narrative
   -> validator) -> human_review
human_review: interrupt() pauses the graph; resumed with Command(resume={"decision", "note", "actor"}).

Guarantees: agents only call allowlisted, schema-validated, read-only tools scoped to the alert; the code
validator is the final gate (no agent approves its own output); nothing is decided before the human
review; every node, tool call, LLM call and validation is written to the audit log; budgets: <= 6 LLM
calls, <= 8 tool calls, 60 s wall clock per alert.
"""

from __future__ import annotations

import hashlib
import json
import operator
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from src.agents.tools import ToolError, run_tool, validate_call
from src.audit import DECISIONS, AuditLog
from src.common import ROOT
from src.db import connect_ro
from src.evidence import Evidence, Fact, build_evidence
from src.llm import LLM
from src.typology.check import check_requirements
from src.typology.narrative import _parse as parse_narrative
from src.typology.narrative import downgrade, render_prompt, validate_v3
from src.typology.query import build_query

PROMPTS = ROOT / "prompts/agents"
CHECKPOINTS = ROOT / "data/checkpoints.sqlite"
DEFAULT_PLAN = [
    {"tool": "account_legs", "params": {}, "why": "default plan"},
    {"tool": "prior_alerts", "params": {"days": 3}, "why": "default plan"},
    {"tool": "peer_profile", "params": {}, "why": "default plan"},
    {"tool": "counterparty_history", "params": {}, "why": "default plan"},
    {"tool": "two_hop_flow", "params": {}, "why": "default plan"},
]
FIXED_PATH = ["account_legs", "prior_alerts", "peer_profile"]  # degradation: the v1-style fixed tools


@dataclass
class Budgets:
    llm_calls: int = 6
    tool_calls: int = 8
    seconds: float = 60.0
    plan_calls: int = 6


@dataclass
class Deps:
    db_path: Path
    llm: LLM
    index: Any  # TypologyIndex
    audit: AuditLog
    budgets: Budgets = field(default_factory=Budgets)


class InvState(TypedDict, total=False):
    alert_id: str
    run_id: str
    alert_row: dict
    facts: Annotated[list[dict], operator.add]  # append-only
    edges: Annotated[list[dict], operator.add]
    tool_log: Annotated[list[dict], operator.add]  # append-only
    llm_log: Annotated[list[dict], operator.add]
    plan: dict
    typology_hits: list[dict]
    typology_choice: dict
    draft: dict | None
    validation: dict
    repair_count: int
    llm_calls: int
    tool_calls: int
    started: float
    degraded: bool
    degrade_reason: str
    status: str
    decision: dict


class BudgetExceeded(RuntimeError):
    pass


# ---------- helpers ----------
def current_facts(state: InvState) -> list[Fact]:
    """Latest version of each fact id, ordered F1, F2, ... (facts are append-only in the state)."""
    by_id: dict[str, dict] = {}
    for f in state.get("facts", []):
        by_id[f["id"]] = f
    return [Fact(**by_id[k]) for k in sorted(by_id, key=lambda i: int(i[1:]))]


def evidence_of(state: InvState) -> Evidence:
    return Evidence(alert=state["alert_row"], facts=current_facts(state), edges=state.get("edges", []))


def available_evidence(state: InvState) -> set[str]:
    return {"two_hop_flow"} if any(f.id == "F9" for f in current_facts(state)) else set()


def parse_json(text: str) -> dict[str, Any]:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{") :]
    return json.loads(t)


def _prompt(name: str) -> str:
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8")


def _alert_view(state: InvState) -> str:
    a = state["alert_row"]
    keys = ("alert_id", "account_id", "day", "rules_fired", "reasons", "score")
    return json.dumps({k: a[k] for k in keys if k in a}, default=str)


def _facts_view(state: InvState) -> str:
    return json.dumps([{"id": f.id, "text": f.text} for f in current_facts(state)], indent=1)


def candidates_view(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {k: h[k] for k in ("id", "name", "definition", "requirements", "may_claim", "problems")} for h in hits
    ]


def build_graph(deps: Deps, checkpointer: Any | None = None):
    b, audit = deps.budgets, deps.audit
    kb = deps.index.kb

    def log(state: InvState, event: str, payload: dict[str, Any], prompt_hash: str | None = None) -> None:
        audit.append(
            state["alert_id"],
            "system",
            event,
            {"run_id": state.get("run_id"), **payload},
            state.get("alert_row", {}).get("scorecard_version"),
            prompt_hash,
        )

    def call_llm(state: InvState, node: str, prompt: str, schema: Any = None) -> tuple[str, dict]:
        """One LLM call under the budget; returns (text, log record). Raises BudgetExceeded."""
        if state.get("llm_calls", 0) >= b.llm_calls:
            raise BudgetExceeded(f"LLM call budget ({b.llm_calls}) reached")
        if time.time() - state["started"] > b.seconds:
            raise BudgetExceeded(f"time budget ({b.seconds:g} s) reached")
        ph = hashlib.sha256(prompt.encode()).hexdigest()[:12]
        t0 = time.perf_counter()
        resp = deps.llm.complete(prompt, schema=schema)
        rec = {
            "node": node,
            "model": deps.llm.name,
            "latency_s": round(time.perf_counter() - t0, 2),
            "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens,
            "prompt_hash": ph,
        }
        log(state, "llm_call", rec, ph)
        return resp.text, rec

    def exec_tools(state: InvState, calls: list[dict[str, Any]], node: str, used: int) -> dict[str, Any]:
        """Run validated calls under the tool budget. Returns state updates (facts/edges/tool_log/count)."""
        a = state["alert_row"]
        facts, edges, tlog = [], [], []
        con = connect_ro(deps.db_path)
        try:
            for c in calls:
                if used >= b.tool_calls:
                    tlog.append({"node": node, "tool": c["tool"], "skipped": "tool budget reached"})
                    break
                params = {"account": a["account_id"], "day": str(a["day"])} | dict(c.get("params") or {})
                t0 = time.perf_counter()
                try:
                    r = run_tool(con, a, c["tool"], params, deps.index)
                except ToolError as e:
                    rec = {"node": node, "tool": c["tool"], "params": params, "error": str(e)}
                else:
                    used += 1
                    facts += r["facts"]
                    edges += r["edges"]
                    rec = {
                        "node": node,
                        "tool": c["tool"],
                        "params": r["params"],
                        "why": c.get("why", ""),
                        "rows": r["rows"],
                        "fact_ids": [f["id"] for f in r["facts"]],
                        "latency_s": round(time.perf_counter() - t0, 3),
                    }
                tlog.append(rec)
                log(state, "tool_call", rec)
        finally:
            con.close()
        return {"facts": facts, "edges": edges, "tool_log": tlog, "tool_calls": used}

    def degrade_update(state: InvState, node: str, err: Exception) -> dict[str, Any]:
        reason = f"{node}: {type(err).__name__}: {str(err)[:200]}"
        log(state, "degraded", {"node": node, "reason": reason})
        return {"degraded": True, "degrade_reason": reason}

    # ---------- nodes ----------
    def load_alert(state: InvState) -> dict[str, Any]:
        con = connect_ro(deps.db_path)
        try:
            ev = build_evidence(con, state["alert_id"])
        finally:
            con.close()
        f6 = [f.model_dump() for f in ev.facts if f.id == "F6"]
        update = {
            "alert_row": ev.alert,
            "facts": f6,
            "started": time.time(),
            "llm_calls": 0,
            "tool_calls": 0,
            "repair_count": 0,
            "degraded": False,
            "draft": None,
        }
        log(state | update, "agent_step", {"node": "load_alert", "facts": ["F6"]})
        return update

    def triage_agent(state: InvState) -> dict[str, Any]:
        try:
            text, rec = call_llm(
                state, "triage_agent", _prompt("triage").replace("{{ALERT}}", _alert_view(state))
            )
        except Exception as e:  # budget or LLM down -> degrade
            return degrade_update(state, "triage_agent", e)
        plan, problems = None, []
        try:
            raw = parse_json(text)
            calls = list(raw.get("tool_calls", []))[: b.plan_calls]
            for c in (
                calls
            ):  # every call must pass the allowlist + schema + scope check, else the plan is rejected
                params = {"account": state["alert_row"]["account_id"], "day": str(state["alert_row"]["day"])}
                validate_call(c["tool"], params | dict(c.get("params") or {}), state["alert_row"])
            if not any(c["tool"] == "account_legs" for c in calls):
                calls.insert(
                    0, {"tool": "account_legs", "params": {}, "why": "always needed (added by code)"}
                )
            plan = {
                # accept "T01" or "T01 fan-in"; keep only ids that exist in the library
                "hypotheses": [
                    m[:3] for h in raw.get("hypotheses", []) if (m := str(h).strip()) and m[:3] in kb
                ],
                "tool_calls": calls,
                "source": "triage_agent",
            }
        except (ValueError, KeyError, TypeError, ToolError) as e:  # invalid JSON/plan -> default plan
            problems.append(f"{type(e).__name__}: {str(e)[:200]}")
        if plan is None:
            plan = {
                "hypotheses": [],
                "tool_calls": DEFAULT_PLAN,
                "source": "default (triage plan rejected)",
                "rejected": problems,
            }
        log(state, "agent_step", {"node": "triage_agent", "plan": plan})
        return {"plan": plan, "llm_calls": state["llm_calls"] + 1, "llm_log": [rec]}

    def evidence_agent(state: InvState) -> dict[str, Any]:
        up = exec_tools(state, state["plan"]["tool_calls"], "evidence_agent", state["tool_calls"])
        st = state | up | {"facts": state["facts"] + up["facts"]}
        llm_calls, llm_log = state["llm_calls"], []
        remaining = b.tool_calls - up["tool_calls"] - 1  # keep one tool call for typology_search
        if remaining > 0:  # one optional follow-up round
            prompt = (
                _prompt("followup")
                .replace("{{ALERT}}", _alert_view(st))
                .replace("{{HYPOTHESES}}", json.dumps(state["plan"].get("hypotheses", [])))
                .replace("{{FACTS}}", _facts_view(st))
                .replace("{{MAX_CALLS}}", str(remaining))
            )
            try:
                text, rec = call_llm(st, "evidence_agent", prompt)
                llm_calls, llm_log = llm_calls + 1, [rec]
                calls = list(parse_json(text).get("tool_calls", []))[:remaining]
            except BudgetExceeded as e:
                return up | degrade_update(state, "evidence_agent", e)
            except Exception as e:  # LLM down -> degrade; bad JSON -> no follow-up
                if not isinstance(e, ValueError | KeyError | TypeError):
                    return up | degrade_update(state, "evidence_agent", e)
                calls = []
            if calls:
                more = exec_tools(st, calls, "evidence_agent", up["tool_calls"])
                up = {
                    "facts": up["facts"] + more["facts"],
                    "edges": up["edges"] + more["edges"],
                    "tool_log": up["tool_log"] + more["tool_log"],
                    "tool_calls": more["tool_calls"],
                }
        log(
            state,
            "agent_step",
            {
                "node": "evidence_agent",
                "facts": sorted({f["id"] for f in up["facts"]}),
                "tool_calls": up["tool_calls"],
            },
        )
        return up | {"llm_calls": llm_calls, "llm_log": llm_log}

    def typology_agent(state: InvState) -> dict[str, Any]:
        q = build_query(current_facts(state))
        up = exec_tools(
            state,
            [{"tool": "typology_search", "params": {"query": q}, "why": "fact-built query"}],
            "typology_agent",
            state["tool_calls"],
        )
        hits = deps.index.search(q, "hybrid_rerank", 3) if up["tool_calls"] > state["tool_calls"] else []
        avail = available_evidence(state)
        for h in hits:
            t = kb[h["id"]]
            h["problems"] = check_requirements(t, current_facts(state), avail)
            h["may_claim"] = not h["problems"]
            h["definition"] = t.sections.get("Definition", "")
            h["requirements"] = [
                f"{r.fact}.{r.value} {r.op} {r.threshold:g}" for r in t.evidence_requirements
            ]
        lines = [
            f"[{h['id']}] {h['name']}: {h['definition']}\n"
            f"  evidence requirements: {'; '.join(h['requirements'])}"
            f"\n  may be claimed: {'yes' if h['may_claim'] else 'no'}"
            for h in hits
        ]
        prompt = (
            _prompt("typology")
            .replace("{{FACTS}}", _facts_view(state))
            .replace("{{TYPOLOGIES}}", "\n".join(lines))
        )
        try:
            text, rec = call_llm(state, "typology_agent", prompt)
        except Exception as e:
            return up | {"typology_hits": hits} | degrade_update(state, "typology_agent", e)
        try:
            choice = parse_json(text)
            tid = str(choice.get("typology_id", "unclear"))
        except (ValueError, TypeError):
            choice, tid = {"rationale": "unparseable output"}, "unclear"
        claimable = {h["id"] for h in hits if h["may_claim"]}
        if tid != "unclear" and tid not in claimable:  # code overrides an unsupported pick
            choice = {
                "typology_id": "unclear",
                "overridden": tid,
                "rationale": f"{tid} is not a claimable candidate {sorted(claimable)}",
            }
        else:
            choice["typology_id"] = tid
        log(
            state,
            "agent_step",
            {
                "node": "typology_agent",
                "query": q,
                "candidates": [h["id"] for h in hits],
                "claimable": sorted(claimable),
                "choice": choice,
            },
        )
        return up | {
            "typology_hits": hits,
            "typology_choice": choice,
            "llm_calls": state["llm_calls"] + 1,
            "llm_log": [rec],
        }

    def writer_agent(state: InvState) -> dict[str, Any]:
        ev = evidence_of(state)
        ch = state.get("typology_choice") or {}
        prompt = render_prompt(ev, candidates_view(state.get("typology_hits", [])))
        prompt += (
            f"\n\n## Typology agent's choice (checked by code)\n{ch.get('typology_id', 'unclear')}: "
            f"{ch.get('rationale', '')} (facts: {', '.join(ch.get('fact_ids', []))})"
        )
        if state.get("repair_count", 0) and state.get("validation"):
            prompt += (
                "\n\n## Your previous output failed validation\n"
                + "\n".join(f"- {e}" for e in state["validation"]["errors"])
                + "\nPrevious output:\n"
                + state["validation"]["raw"]
                + "\n\nReturn corrected JSON that fixes every error above. Fix a wrong number by copying "
                "the right one from the facts; never fix an error by removing figures or making the text "
                "vaguer."
            )
        try:
            text, rec = call_llm(state, "writer_agent", prompt)
        except Exception as e:
            return degrade_update(state, "writer_agent", e)
        log(state, "agent_step", {"node": "writer_agent", "attempt": state.get("repair_count", 0) + 1})
        return {"draft": {"raw": text}, "llm_calls": state["llm_calls"] + 1, "llm_log": [rec]}

    def validator(state: InvState) -> dict[str, Any]:
        ev = evidence_of(state)
        retrieved = [h["id"] for h in state.get("typology_hits", [])]
        avail = available_evidence(state)
        raw = state["draft"]["raw"]
        narr, errors = parse_narrative(raw)
        if narr is not None:
            errors = validate_v3(narr, ev, kb, retrieved, avail)
        first = state.get("repair_count", 0) == 0
        out: dict[str, Any] = {"validation": {"errors": errors, "raw": raw, "attempt": 1 if first else 2}}
        if not errors:
            out |= {"status": "passed" if first else "repaired", "draft": {"raw": raw, "narrative": narr}}
        elif first:
            out |= {"repair_count": 1, "status": "repairing"}
        elif (
            narr is not None
            and all(e.startswith("typology:") for e in errors)
            and not validate_v3(downgrade(narr), ev, kb, retrieved, avail)
        ):
            out |= {
                "status": "repaired",
                "draft": {"raw": raw, "narrative": downgrade(narr), "typology_downgraded": True},
            }
        else:
            out |= {"status": "blocked", "draft": {"raw": raw, "narrative": None}}
        log(state, "validation", {"errors": errors, "status": out["status"]})
        return out

    def degrade(state: InvState) -> dict[str, Any]:
        """V1-style fixed path: fixed tools -> single-call narrative (prompt v3) -> validator."""
        from src.typology.narrative import draft_narrative_v3

        have = {t["tool"] for t in state.get("tool_log", []) if "error" not in t and "skipped" not in t}
        calls = [{"tool": t, "params": {}, "why": "degraded fixed path"} for t in FIXED_PATH if t not in have]
        up = exec_tools(state | {"tool_calls": 0}, calls, "degrade", 0)  # fixed path is not agent-budgeted
        st = state | {"facts": state.get("facts", []) + up["facts"]}
        ev = evidence_of(st)
        res = draft_narrative_v3(ev, deps.llm, deps.index, available_evidence(st))
        for a in res["attempt_log"]:
            log(
                state,
                "llm_call",
                {
                    "node": "degrade",
                    "model": res["model"],
                    "input_tokens": a["input_tokens"],
                    "output_tokens": a["output_tokens"],
                },
                res["prompt_hash"],
            )
        log(state, "validation", {"errors": res["errors"], "status": res["status"], "path": "degraded"})
        hits = [{**c, "definition": "", "requirements": []} for c in res["candidates"]]
        return {
            "facts": up["facts"],
            "edges": up["edges"],
            "tool_log": up["tool_log"],
            "status": res["status"],
            "draft": {
                "raw": (res["attempt_log"] or [{}])[-1].get("raw", ""),
                "narrative": res["narrative"],
                "typology_downgraded": res["typology_downgraded"],
            },
            "validation": {"errors": res["errors"], "attempt": res["attempts"]},
            "typology_hits": hits,
            "llm_calls": state.get("llm_calls", 0) + res["attempts"],
        }

    def human_review(state: InvState) -> dict[str, Any]:
        """Pause for the investigator. Nothing is decided (or closed/filed) until they resume the graph."""
        draft = state.get("draft") or {}
        payload = {
            "alert_id": state["alert_id"],
            "run_id": state.get("run_id"),
            "status": state.get("status"),
            "degraded": state.get("degraded", False),
            "narrative": draft.get("narrative"),
            "validation": (state.get("validation") or {}).get("errors", []),
            "facts": [f.model_dump() for f in current_facts(state)],
            "decisions": sorted(DECISIONS),
        }
        log(state, "agent_step", {"node": "human_review", "paused": True, "status": state.get("status")})
        d = interrupt(payload)
        while not (
            isinstance(d, dict)
            and d.get("decision") in DECISIONS
            and str(d.get("note", "")).strip()
            and d.get("actor") == "investigator"
        ):
            d = interrupt(
                payload
                | {
                    "error": "resume with {decision in "
                    f"{sorted(DECISIONS)}, a non-empty note, actor='investigator'}}"
                }
            )
        audit.append(
            state["alert_id"],
            "investigator",
            "decision",
            {
                "decision": d["decision"],
                "note": str(d["note"]).strip(),
                "run_id": state.get("run_id"),
                "graph_status": state.get("status"),
            },
            state["alert_row"].get("scorecard_version"),
        )
        return {
            "decision": {"decision": d["decision"], "note": str(d["note"]).strip(), "actor": "investigator"}
        }

    # ---------- edges ----------
    def ok_or_degrade(nxt: str):
        return lambda s: "degrade" if s.get("degraded") else nxt

    def after_validator(s: InvState) -> str:
        return "writer_agent" if s.get("status") == "repairing" else "human_review"

    g = StateGraph(InvState)
    for name, fn in [
        ("load_alert", load_alert),
        ("triage_agent", triage_agent),
        ("evidence_agent", evidence_agent),
        ("typology_agent", typology_agent),
        ("writer_agent", writer_agent),
        ("validator", validator),
        ("degrade", degrade),
        ("human_review", human_review),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "load_alert")
    g.add_edge("load_alert", "triage_agent")
    g.add_conditional_edges("triage_agent", ok_or_degrade("evidence_agent"), ["evidence_agent", "degrade"])
    g.add_conditional_edges("evidence_agent", ok_or_degrade("typology_agent"), ["typology_agent", "degrade"])
    g.add_conditional_edges("typology_agent", ok_or_degrade("writer_agent"), ["writer_agent", "degrade"])
    g.add_conditional_edges("writer_agent", ok_or_degrade("validator"), ["validator", "degrade"])
    g.add_conditional_edges("validator", after_validator, ["writer_agent", "human_review"])
    g.add_edge("degrade", "human_review")
    g.add_edge("human_review", END)
    return g.compile(checkpointer=checkpointer)


# ---------- run / resume ----------
def make_checkpointer(path: Path = CHECKPOINTS) -> SqliteSaver:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(str(path), check_same_thread=False))


def start_investigation(app, alert_id: str, run_id: str | None = None) -> tuple[str, dict[str, Any]]:
    """Run until the human-review interrupt. Returns (thread_id, state incl. '__interrupt__')."""
    run_id = run_id or uuid.uuid4().hex[:8]
    thread_id = f"{alert_id}:{run_id}"
    res = app.invoke(
        {"alert_id": alert_id, "run_id": run_id, "facts": [], "edges": [], "tool_log": [], "llm_log": []},
        {"configurable": {"thread_id": thread_id}},
    )
    return thread_id, res


def resume_investigation(app, thread_id: str, decision: str, note: str) -> dict[str, Any]:
    return app.invoke(
        Command(resume={"decision": decision, "note": note, "actor": "investigator"}),
        {"configurable": {"thread_id": thread_id}},
    )


def stream_investigation(app, alert_id: str, run_id: str | None = None):
    """Like start_investigation, but yields (node, update) as each node finishes (for a live UI timeline).

    The first item is ("__thread__", thread_id); the graph then pauses at human_review.
    """
    run_id = run_id or uuid.uuid4().hex[:8]
    thread_id = f"{alert_id}:{run_id}"
    yield "__thread__", thread_id
    inp = {"alert_id": alert_id, "run_id": run_id, "facts": [], "edges": [], "tool_log": [], "llm_log": []}
    for chunk in app.stream(inp, {"configurable": {"thread_id": thread_id}}, stream_mode="updates"):
        yield from chunk.items()


def snapshot(app, thread_id: str) -> tuple[dict[str, Any], list[Any], tuple]:
    """(state values, pending interrupt payloads, next nodes) for a thread: survives app reruns/restarts."""
    s = app.get_state({"configurable": {"thread_id": thread_id}})
    return s.values, [i.value for i in s.interrupts], s.next
