"""Shared helpers: config loading and the `meta` block every results JSON carries."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: str | Path = ROOT / "config.yaml") -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
        return out.stdout.strip()
    except Exception:
        return "uncommitted"


def meta(cfg: dict[str, Any]) -> dict[str, Any]:
    blob = json.dumps(cfg, sort_keys=True, default=str).encode()
    return {
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "config_sha256": hashlib.sha256(blob).hexdigest()[:12],
        "config": cfg,
    }


def write_json(path: str | Path, obj: dict[str, Any]) -> None:
    p = Path(path) if Path(path).is_absolute() else ROOT / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")


def plural(n: float, one: str, many: str | None = None) -> str:
    """'1 transaction', '2 transactions', '1,250 transfers' (count formatted with thousands separators)."""
    word = one if n == 1 else (many or one + "s")
    return f"{n:,.0f} {word}"
