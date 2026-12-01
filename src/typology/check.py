"""Code check of a typology's evidence_requirements against the evidence facts (never the LLM)."""

from __future__ import annotations

import operator
from typing import Any

from src.typology.kb import Typology

OPS = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt, "==": operator.eq}


def _values(facts: list[Any]) -> dict[str, dict[str, float]]:
    return (
        {f.id: f.values for f in facts}
        if facts and hasattr(facts[0], "values")
        else {f["id"]: f["values"] for f in facts}
    )


def check_requirements(
    t: Typology, facts: list[Any], available_evidence: set[str] = frozenset()
) -> list[str]:
    """Return unmet requirements as readable strings (empty = the typology may be claimed)."""
    vals = _values(facts)
    problems = [
        f"{t.id} needs {e} evidence, which the facts do not provide"
        for e in t.requires_evidence
        if e not in available_evidence
    ]
    for r in t.evidence_requirements:
        v = vals.get(r.fact, {}).get(r.value)
        if v is None:
            problems.append(
                f"{t.id} needs {r.fact}.{r.value} {r.op} {r.threshold:g}, which the facts do not state"
            )
        elif not OPS[r.op](float(v), r.threshold):
            problems.append(f"{t.id} needs {r.fact}.{r.value} {r.op} {r.threshold:g}, but it is {float(v):g}")
    return problems


def supported(kb: list[Typology], facts: list[Any], available_evidence: set[str] = frozenset()) -> list[str]:
    """Typology ids whose requirements all hold (used for evaluation and to show the LLM)."""
    return [t.id for t in kb if not check_requirements(t, facts, available_evidence)]
