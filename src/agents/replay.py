"""Record full agent investigations for the demo alerts once, and replay them when the LLM is unavailable.

  python -m src.agents.replay            # record the 3 demo alerts (live Gemini; at most 6 LLM calls each)

A recording keeps everything the agent tab shows: the node-by-node timeline (stream updates), the final
graph state at the human-review pause (tool log, LLM log, facts, typology hits, narrative, validation),
the interrupt payload and the run's audit events. Only COMPLETE runs are saved (paused at human review,
not degraded, narrative passed or repaired), so a replay never shows a degraded run as the agent's work.
Existing recordings are kept for alerts that fail to record. Replays make no LLM or tool calls; the UI
labels them "recorded run" and re-checks the narrative with the code validator.
"""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path
from typing import Any

from src.common import ROOT

RECORDINGS = ROOT / "results/agent_demo_recordings.json"
PAUSE_S = 20.0


def _default(o: Any) -> Any:
    if hasattr(o, "value") and type(o).__name__ == "Interrupt":
        return {"interrupt": o.value}
    if isinstance(o, (dt.date, dt.datetime)):
        return str(o)
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    return str(o)


def jsonable(x: Any) -> Any:
    return json.loads(json.dumps(x, default=_default))


def record_investigation(app, alert_id: str, run_id: str, model: str, audit=None) -> dict[str, Any]:
    """Run the live graph until the human-review pause and capture everything the agent tab renders."""
    from src.agents.graph import snapshot, stream_investigation

    steps, thread_id = [], None
    for node, up in stream_investigation(app, alert_id, run_id=run_id):
        if node == "__thread__":
            thread_id = up
            continue
        steps.append({"node": node, "update": jsonable(up) if isinstance(up, dict) else {}})
    state, pending, nxt = snapshot(app, thread_id)
    events = []
    if audit is not None:
        events = [
            {"ts": str(e["ts"])[:19]} | {k: e[k] for k in ("actor", "event", "payload_json")}
            for e in audit.events(alert_id)
            if json.loads(e["payload_json"]).get("run_id") == run_id
        ]
    return {
        "alert_id": alert_id,
        "run_id": run_id,
        "thread_id": thread_id,
        "model": model,
        "recorded_at": dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "steps": steps,
        "state": jsonable(state),
        "interrupt": jsonable(pending[0]) if pending else None,
        "next": list(nxt),
        "audit": events,
    }


def is_complete(rec: dict[str, Any]) -> tuple[bool, str]:
    s = rec.get("state") or {}
    if rec.get("interrupt") is None or "human_review" not in rec.get("next", []):
        return False, "graph did not pause at human_review"
    if s.get("degraded"):
        return False, f"degraded: {s.get('degrade_reason')}"
    if s.get("status") not in ("passed", "repaired"):
        return False, f"narrative status {s.get('status')}"
    if not (s.get("draft") or {}).get("narrative"):
        return False, "no narrative"
    return True, "ok"


def load_recordings(path: Path = RECORDINGS) -> dict[str, dict[str, Any]]:
    if not Path(path).exists():
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8")).get("recordings", {})


def save_recordings(new: dict[str, dict[str, Any]], path: Path = RECORDINGS) -> dict[str, dict[str, Any]]:
    """Merge complete recordings into the file (keeps recordings of alerts not in `new`)."""
    recs = load_recordings(path) | new
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    body = {
        "note": "Recorded agent investigations for the demo alerts (replayed when the LLM is unavailable).",
        "recordings": recs,
    }
    Path(path).write_text(json.dumps(body, indent=1, default=_default), encoding="utf-8")
    return recs


def main() -> None:
    from src.agents.graph import Deps, build_graph, make_checkpointer
    from src.audit import AuditLog
    from src.common import load_config
    from src.db import default_db_path
    from src.llm import GeminiLLM, QuotaGuard
    from src.typology.index import TypologyIndex, default_models
    from src.typology.kb import load_kb

    cfg = load_config()
    ids = list(cfg["demo"]["alerts"].values())
    guard = QuotaGuard()
    llm = GeminiLLM(guard=guard)
    e, r = default_models()
    audit = AuditLog()
    app = build_graph(
        Deps(db_path=default_db_path(), llm=llm, index=TypologyIndex(load_kb(), e, r), audit=audit),
        make_checkpointer(ROOT / "data/checkpoints_recordings.sqlite"),
    )
    stamp = dt.datetime.now(dt.UTC).strftime("%m%d%H%M")
    good: dict[str, dict[str, Any]] = {}
    for i, aid in enumerate(ids, 1):
        if guard.tripped:
            print(f"[{i}/{len(ids)}] {aid}: skipped, quota guard tripped ({guard.reason})")
            continue
        if i > 1:
            time.sleep(PAUSE_S)  # rate pacing between investigations
        rec = record_investigation(app, aid, f"rec{stamp}{i}", llm.name, audit)
        ok, why = is_complete(rec)
        s = rec["state"]
        verdict = "RECORDED" if ok else f"NOT SAVED ({why})"
        print(f"[{i}/{len(ids)}] {aid}: {verdict} · status {s.get('status')} · "
              f"llm calls {s.get('llm_calls')} · tool calls {s.get('tool_calls')}")  # fmt: skip
        if ok:
            good[aid] = rec
    recs = save_recordings(good) if good else load_recordings()
    print(f"saved {len(good)} new recording(s); {RECORDINGS.relative_to(ROOT)} now has {len(recs)}: "
          f"{', '.join(sorted(recs)) or 'none'}")  # fmt: skip
    if guard.tripped:
        print(f"quota guard tripped: {guard.reason}. No further LLM calls were made.")


if __name__ == "__main__":
    main()
