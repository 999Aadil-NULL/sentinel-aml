"""v2 single-call narrative with typology citations [T#] (V2_PLAN §3, stop point 2).

facts -> fact-built query -> typology retrieval (top 3) -> code checks each candidate's evidence
requirements -> LLM (prompt v3) -> validator (all v1 checks + typology checks) -> one repair ->
if only the typology still fails, downgrade it to "unclear" (and say so) -> else blocked.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from pydantic import BaseModel, ValidationError, field_validator

from src.common import ROOT
from src.evidence import Evidence
from src.llm import LLM
from src.narrative import RedFlag
from src.typology.check import check_requirements
from src.typology.kb import Typology
from src.typology.query import build_query
from src.validator import cited_ids, validate

PROMPT_PATH = ROOT / "prompts/narrative_v3.md"
PROMPT_VERSION = "narrative_v3"
_T_CITE = re.compile(r"\[\s*(T\d{2}(?:\s*[,;]\s*T\d{2})*)\s*\]")
PASS_THROUGH_TYPOLOGIES = {"T03", "T10"}  # kept: the v1 pass-through/F3 flag check also applies to these


class NarrativeV3(BaseModel):
    summary: str
    typology_id: str
    red_flags: list[RedFlag]
    missing_information: list[str]
    next_steps: list[str]

    @field_validator("typology_id")
    @classmethod
    def _tid(cls, v: str) -> str:
        if not re.fullmatch(r"T\d{2}|unclear", v):
            raise ValueError("typology_id must be a typology id like T02, or 'unclear'")
        return v


def prompt_hash() -> str:
    return hashlib.sha256(PROMPT_PATH.read_text(encoding="utf-8").encode()).hexdigest()[:12]


def t_cited(text: str) -> list[str]:
    return [i for g in _T_CITE.findall(text) for i in re.split(r"\s*[,;]\s*", g)]


def candidates(
    ev: Evidence, index: Any, k: int = 3, available: set[str] = frozenset()
) -> list[dict[str, Any]]:
    """Retrieve top-k typologies for the facts and attach the code's requirement check to each."""
    hits = index.search(build_query(ev.facts), "hybrid_rerank", k)
    for h in hits:
        t: Typology = index.kb[h["id"]]
        h["problems"] = check_requirements(t, ev.facts, available)
        h["may_claim"] = not h["problems"]
        h["definition"] = t.sections.get("Definition", "")
        h["requirements"] = [f"{r.fact}.{r.value} {r.op} {r.threshold:g}" for r in t.evidence_requirements]
    return hits


def render_prompt(ev: Evidence, cands: list[dict[str, Any]]) -> str:
    alert = {k: ev.alert[k] for k in ("alert_id", "account_id", "day", "rules_fired")}
    facts = [{"id": f.id, "text": f.text} for f in ev.facts]
    lines = []
    for c in cands:
        req = "; ".join(c["requirements"]) or "none"
        why = "" if c["may_claim"] else f" ({'; '.join(c['problems'])})"
        lines.append(
            f"[{c['id']}] {c['name']}: {c['definition']}\n  evidence requirements: {req}\n"
            f"  may be claimed: {'yes' if c['may_claim'] else 'no'}{why}"
        )
    return (
        PROMPT_PATH.read_text(encoding="utf-8")
        .replace("{{ALERT}}", json.dumps(alert))
        .replace("{{FACTS}}", json.dumps(facts, indent=1))
        .replace("{{TYPOLOGIES}}", "\n".join(lines) or "(none retrieved)")
    )


def validate_v3(
    narr: dict[str, Any],
    ev: Evidence,
    kb: dict[str, Typology],
    retrieved: list[str],
    available: set[str] = frozenset(),
) -> list[str]:
    """All v1 checks + typology checks (code, never the LLM)."""
    tid = narr.get("typology_id", "unclear")
    v1_view = dict(
        narr, possible_typology="pass-through/layering" if tid in PASS_THROUGH_TYPOLOGIES else "unclear"
    )
    # [T#] tokens are not numbers or fact citations: strip them before the v1 numeric checks
    strip = lambda s: _T_CITE.sub(" ", s)  # noqa: E731
    v1_view["summary"] = strip(narr.get("summary", ""))
    v1_view["red_flags"] = [dict(rf, text=strip(rf.get("text", ""))) for rf in narr.get("red_flags", [])]
    errors = validate(v1_view, ev.facts)
    texts = [narr.get("summary", "")] + [rf.get("text", "") for rf in narr.get("red_flags", [])]
    for t_id in {i for s in texts for i in t_cited(s)} | ({tid} - {"unclear"}):
        if t_id not in kb:
            errors.append(f"typology: {t_id} does not exist")
        elif t_id not in retrieved:
            errors.append(f"typology: {t_id} was not among the retrieved candidates {retrieved}")
    if tid != "unclear" and tid in kb:
        errors += [f"typology: {p}" for p in check_requirements(kb[tid], ev.facts, available)]
        if tid not in t_cited(narr.get("summary", "")):
            errors.append(f"typology: the summary must name the typology with its citation [{tid}]")
        cited = {i for s in texts for i in cited_ids(s)} | {
            i for rf in narr.get("red_flags", []) for i in rf.get("fact_ids", [])
        }
        for r in kb[tid].evidence_requirements:
            if r.fact not in cited:
                errors.append(f"typology: {tid} relies on {r.fact}, which the narrative does not cite")
    elif tid == "unclear":
        extra = {i for s in texts for i in t_cited(s)}
        if extra:
            errors.append(f"typology: 'unclear' but the text cites {sorted(extra)}")
    return errors


def _parse(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{") :]
    try:
        return NarrativeV3.model_validate_json(t).model_dump(), []
    except ValidationError as e:
        return None, [f"output is not valid narrative JSON: {e.errors()[0]['msg']} at {e.errors()[0]['loc']}"]


def downgrade(narr: dict[str, Any]) -> dict[str, Any]:
    """Typology -> 'unclear': remove [T#] citations and the typology claim, keep everything else."""
    n = json.loads(json.dumps(narr))
    n["typology_id"] = "unclear"
    clean = lambda s: re.sub(r"\s+([.,;])", r"\1", _T_CITE.sub("", s)).strip()  # noqa: E731
    n["summary"] = clean(n["summary"])
    n["red_flags"] = [dict(rf, text=clean(rf["text"])) for rf in n["red_flags"]]
    return n


def draft_narrative_v3(
    ev: Evidence, llm: LLM, index: Any, available: set[str] = frozenset()
) -> dict[str, Any]:
    t0 = time.perf_counter()
    cands = candidates(ev, index, available=available)
    retrieved = [c["id"] for c in cands]
    base = {
        "alert_id": ev.alert["alert_id"],
        "model": llm.name,
        "prompt_version": PROMPT_VERSION,
        "prompt_hash": prompt_hash(),
        "query": build_query(ev.facts),
        "candidates": [{k: c[k] for k in ("id", "name", "score", "may_claim", "problems")} for c in cands],
    }
    prompt, attempts = render_prompt(ev, cands), []
    narr, status, downgraded = None, "blocked", False
    for attempt in (1, 2):
        try:
            resp = llm.complete(prompt, schema=NarrativeV3)
        except Exception as e:  # service down: facts only, never crash
            return base | {
                "status": "unavailable",
                "narrative": None,
                "errors": [f"LLM unavailable: {e}"[:220]],
                "first_try_errors": [],
                "attempts": attempt - 1,
                "attempt_log": attempts,
                "typology_downgraded": False,
                "latency_s": time.perf_counter() - t0,
                "input_tokens": sum(a["input_tokens"] for a in attempts),
                "output_tokens": sum(a["output_tokens"] for a in attempts),
            }
        n, errors = _parse(resp.text)
        if n is not None:
            errors = validate_v3(n, ev, index.kb, retrieved, available)
        attempts.append(
            {
                "attempt": attempt,
                "errors": errors,
                "raw": resp.text,
                "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens,
            }
        )
        if not errors:
            narr, status = n, "passed" if attempt == 1 else "repaired"
            break
        if attempt == 2 and n is not None and all(e.startswith("typology:") for e in errors):
            d = downgrade(n)  # only the typology is wrong: keep the narrative, typology -> unclear
            if not validate_v3(d, ev, index.kb, retrieved, available):
                narr, status, downgraded = d, "repaired", True
            break
        prompt = (
            render_prompt(ev, cands)
            + "\n\n## Your previous output failed validation\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\nPrevious output:\n"
            + resp.text
            + "\n\nReturn corrected JSON that fixes every error above. Fix a wrong number by copying the "
            "right one from the facts; never fix an error by removing figures or making the text vaguer."
        )
    return base | {
        "status": status,
        "narrative": narr,
        "typology_downgraded": downgraded,
        "errors": [] if narr else attempts[-1]["errors"],
        "first_try_errors": attempts[0]["errors"],
        "attempts": len(attempts),
        "attempt_log": attempts,
        "latency_s": time.perf_counter() - t0,
        "input_tokens": sum(a["input_tokens"] for a in attempts),
        "output_tokens": sum(a["output_tokens"] for a in attempts),
    }
