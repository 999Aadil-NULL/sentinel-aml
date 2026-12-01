"""Narrative drafter: facts -> LLM JSON draft -> code validator -> one repair retry -> else blocked."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from src.common import ROOT
from src.evidence import Evidence
from src.llm import LLM
from src.validator import validate

PROMPT_PATH = ROOT / "prompts/narrative_v2.md"  # v1 kept for history
PROMPT_VERSION = "narrative_v2"


class RedFlag(BaseModel):
    text: str
    fact_ids: list[str]


class Narrative(BaseModel):
    summary: str
    possible_typology: Literal["fan-in", "fan-out", "pass-through/layering", "unclear"]
    red_flags: list[RedFlag]
    missing_information: list[str]
    next_steps: list[str]


def prompt_template() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8")


def prompt_hash() -> str:
    return hashlib.sha256(prompt_template().encode()).hexdigest()[:12]


def render_prompt(ev: Evidence) -> str:
    # only identifiers go in the alert block; every number the LLM may use is in the facts
    alert = {k: ev.alert[k] for k in ("alert_id", "account_id", "day", "rules_fired")}
    facts = [{"id": f.id, "text": f.text} for f in ev.facts]
    return (
        prompt_template()
        .replace("{{ALERT}}", json.dumps(alert))
        .replace("{{FACTS}}", json.dumps(facts, indent=1))
    )


def _parse(text: str) -> tuple[dict[str, Any] | None, list[str]]:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{") :]
    try:
        return Narrative.model_validate_json(t).model_dump(), []
    except ValidationError as e:
        return None, [f"output is not valid narrative JSON: {e.errors()[0]['msg']} at {e.errors()[0]['loc']}"]


def draft_narrative(ev: Evidence, llm: LLM) -> dict[str, Any]:
    """Return {status: passed|repaired|blocked, narrative, errors, attempts, tokens, latency, ...}."""
    prompt = render_prompt(ev)
    attempts: list[dict[str, Any]] = []
    t0 = time.perf_counter()
    for attempt in (1, 2):
        try:
            resp = llm.complete(prompt, schema=Narrative)
        except Exception as e:  # service down / quota: degrade to facts-only, never crash the UI
            return {
                "alert_id": ev.alert["alert_id"], "status": "unavailable", "narrative": None,
                "errors": [f"LLM unavailable: {type(e).__name__}: {str(e)[:200]}"], "first_try_errors": [],
                "attempts": attempt - 1, "attempt_log": attempts, "model": llm.name,
                "prompt_version": PROMPT_VERSION, "prompt_hash": prompt_hash(),
                "input_tokens": sum(a["input_tokens"] for a in attempts),
                "output_tokens": sum(a["output_tokens"] for a in attempts),
                "latency_s": time.perf_counter() - t0,
            }  # fmt: skip
        narr, errors = _parse(resp.text)
        if narr is not None:
            errors = validate(narr, ev.facts)
        attempts.append({"attempt": attempt, "errors": errors, "raw": resp.text,
                         "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens})  # fmt: skip
        if not errors:
            status = "passed" if attempt == 1 else "repaired"
            break
        prompt = (
            render_prompt(ev)
            + "\n\n## Your previous output failed validation\n"
            + "\n".join(f"- {e}" for e in errors)
            + "\nPrevious output:\n"
            + resp.text
            + "\n\nReturn corrected JSON that fixes every error above. Fix a wrong number by copying the "
            + "right one from the facts; never fix an error by removing figures or making the text vaguer."
        )
    else:
        status, narr = "blocked", None
    return {
        "alert_id": ev.alert["alert_id"],
        "status": status,
        "narrative": narr,
        "errors": attempts[-1]["errors"],
        "first_try_errors": attempts[0]["errors"],
        "attempts": len(attempts),
        "attempt_log": attempts,
        "model": llm.name,
        "prompt_version": PROMPT_VERSION,
        "prompt_hash": prompt_hash(),
        "input_tokens": sum(a["input_tokens"] for a in attempts),
        "output_tokens": sum(a["output_tokens"] for a in attempts),
        "latency_s": time.perf_counter() - t0,
    }
