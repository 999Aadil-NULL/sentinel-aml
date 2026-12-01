"""Typology knowledge base (kb/typologies/*.md): YAML front-matter + markdown sections (V2_PLAN §3)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from src.common import ROOT

KB_DIR = ROOT / "kb/typologies"


class Requirement(BaseModel):
    fact: str
    value: str
    op: str
    threshold: float


class Typology(BaseModel):
    id: str
    name: str
    aliases: list[str] = []
    evidence_requirements: list[Requirement] = []
    requires_evidence: list[str] = []
    sources: list[dict[str, Any]] = []
    sections: dict[str, str] = {}  # "Definition" -> text, ...

    @property
    def short_name(self) -> str:
        return self.name.split(" (")[0]


class Chunk(BaseModel):
    typology_id: str
    section: str
    text: str


def parse(text: str) -> Typology:
    _, fm, body = text.split("---", 2)
    meta = yaml.safe_load(fm)
    sections, cur = {}, None
    for line in body.splitlines():
        m = re.match(r"^## (.+)$", line)
        if m:
            cur = m.group(1).strip()
            sections[cur] = ""
        elif cur and line.strip():
            sections[cur] += line.strip().lstrip("- ") + "\n"
    return Typology(
        **{k: v for k, v in meta.items() if k != "status"},
        sections={k: v.strip() for k, v in sections.items()},
    )


def load_kb(kb_dir: Path = KB_DIR) -> list[Typology]:
    return [parse(p.read_text(encoding="utf-8")) for p in sorted(Path(kb_dir).glob("T*.md"))]


def chunks(kb: list[Typology]) -> list[Chunk]:
    """One chunk per section; each chunk is prefixed with the typology name and aliases for retrieval."""
    out = []
    for t in kb:
        head = f"{t.name}. Also called: {', '.join(t.aliases)}."
        for sec, txt in t.sections.items():
            out.append(Chunk(typology_id=t.id, section=sec, text=f"{head} {sec}: {txt}"))
    return out
