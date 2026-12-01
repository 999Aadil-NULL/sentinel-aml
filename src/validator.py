"""Narrative validator (code, not an LLM). ARCHITECTURE §8.

Checks:
 1. every red flag cites >= 1 fact id, and every cited id (in fact_ids or inline [F#]) exists;
 2. every number in the text matches a value in the facts it cites (within 1% or after rounding);
    summary numbers are checked against the facts the summary cites; red flags against their own
    fact_ids; missing_information / next_steps against all facts;
 3. no banned phrases (conclusions of guilt, filing recommendations);
 4. summary <= 120 words.
"""

from __future__ import annotations

import re
from typing import Any

from src.evidence import Fact

BANNED = [
    r"\b(?:is|are|was) guilty\b", r"\bfile (?:a |an )?SAR\b", r"\bsubmit (?:a |an )?SAR\b",
    r"\brecommend(?:s|ed)? filing\b", r"\bdefinitely (?:is )?launder", r"\bconfirmed (?:money )?laundering\b",
    r"\bis laundering money\b", r"\bfraudster\b",
]  # fmt: skip
MAX_SUMMARY_WORDS = 120

_CITE_GROUP = re.compile(r"\[\s*(F\d+(?:\s*[,;]\s*F\d+)*)\s*\]")  # [F1] or [F1, F2]


def cited_ids(text: str) -> list[str]:
    """All fact ids cited in text, accepting both [F1] and grouped [F1, F2] forms."""
    return [i for g in _CITE_GROUP.findall(text) for i in re.split(r"\s*[,;]\s*", g)]


_STRIP = [
    _CITE_GROUP,  # citations, incl. grouped [F1, F2]
    re.compile(r"\bF\d+\b"),  # bare fact ids
    re.compile(r"\b\d{4}-\d{2}-\d{2}\b"),  # dates
    re.compile(r"\bR\d_[A-Z_]+\b"),  # rule ids
    re.compile(r"\b\d+_[0-9A-Za-z]+\b"),  # account ids (bank_account)
    re.compile(r"\bv\d+(?:\.\d+)*\b"),  # versions
]
_NUM = re.compile(r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(\s*%)?")


def extract_numbers(text: str) -> list[float]:
    for pat in _STRIP:
        text = pat.sub(" ", text)
    out = []
    for m in _NUM.finditer(text):
        s = m.group(1).rstrip(",").replace(",", "")
        try:
            out.append(float(s))
        except ValueError:
            continue
    return out


def number_supported(n: float, values: list[float]) -> bool:
    for v in values:
        if abs(n - v) <= 0.01 * abs(v) or round(v) == n or round(v, 1) == n:
            return True
    return False


def validate(narr: dict[str, Any], facts: list[Fact]) -> list[str]:
    """Return a list of human-readable errors (empty = passed)."""
    errors: list[str] = []
    by_id = {f.id: f for f in facts}
    all_vals = [float(v) for f in facts for v in f.values.values()]

    def vals(ids: list[str]) -> list[float]:
        return [float(v) for i in ids if i in by_id for v in by_id[i].values.values()]

    def check_cites(where: str, ids: list[str]) -> None:
        for i in ids:
            if i not in by_id:
                errors.append(f"{where}: cites unknown fact {i}")

    def check_numbers(where: str, text: str, allowed: list[float]) -> None:
        for n in extract_numbers(text):
            if not number_supported(n, allowed):
                errors.append(f"{where}: number {n:g} does not match any value in the cited facts")

    summary = narr.get("summary", "")
    s_ids = cited_ids(summary)
    check_cites("summary", s_ids)
    if not s_ids and extract_numbers(summary):
        errors.append("summary: no fact cited")
    check_numbers("summary", summary, vals(s_ids))
    if len(summary.split()) > MAX_SUMMARY_WORDS:
        errors.append(f"summary: {len(summary.split())} words (max {MAX_SUMMARY_WORDS})")

    for k, rf in enumerate(narr.get("red_flags", []), start=1):
        ids = list(dict.fromkeys(list(rf.get("fact_ids", [])) + cited_ids(rf.get("text", ""))))
        if not ids:
            errors.append(f"red_flag {k}: no fact cited")
        check_cites(f"red_flag {k}", ids)
        check_numbers(f"red_flag {k}", rf.get("text", ""), vals(ids))

    for field in ("missing_information", "next_steps"):
        for k, t in enumerate(narr.get(field, []), start=1):
            check_cites(f"{field} {k}", cited_ids(t))
            check_numbers(f"{field} {k}", t, all_vals)

    blob = " ".join(
        [summary]
        + [rf.get("text", "") for rf in narr.get("red_flags", [])]
        + list(narr.get("missing_information", []))
        + list(narr.get("next_steps", []))
    )
    for pat in BANNED:
        m = re.search(pat, blob, flags=re.IGNORECASE)
        if m:
            errors.append(f"banned phrase: '{m.group(0)}'")
    return errors
