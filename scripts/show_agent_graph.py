"""Show the v2 LangGraph investigation graph: nodes, edges, state, and the path a recorded demo run took.

No LLM, no API key, no database: the graph is compiled with stub dependencies (nodes are never executed),
and the path comes from results/agent_demo_recordings.json.

    uv run python scripts/show_agent_graph.py                  # Demo 1 (default)
    uv run python scripts/show_agent_graph.py --demo 2         # Demo 2 / 3
    uv run --with playwright python scripts/show_agent_graph.py --png   # also a PNG (uses installed Chrome)

Writes docs/agent_graph/:
    agent_graph.mmd      Mermaid source (paste into https://mermaid.live or a Markdown file on GitHub)
    agent_graph.html     one page for presenting: graph with the run's path highlighted, state, step trace
    agent_graph.png      with --png
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import typing
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.agents.graph import Budgets, InvState, build_graph  # noqa: E402

OUT = ROOT / "docs/agent_graph"
RECORDINGS = ROOT / "results/agent_demo_recordings.json"

ROLE = {  # one line per node, for the console and the page
    "load_alert": "Reads the alert row from the evidence DB",
    "triage_agent": "LLM plans which read-only tools to call",
    "evidence_agent": "Runs the allowlisted tools; adds facts F#",
    "typology_agent": "Retrieves typologies, checks each one's requirements in code",
    "writer_agent": "LLM drafts the narrative with [F#]/[T#] citations",
    "validator": "Code checks every number and citation; may send back for one repair",
    "degrade": "Budget or error: falls back to the fixed v1-style tools",
    "human_review": "interrupt(): pauses for the investigator's decision + note",
}


def compiled_graph():
    """build_graph only wires the nodes; stubs are enough to draw it."""
    stub_index = SimpleNamespace(kb=None)
    deps = SimpleNamespace(db_path=None, llm=None, audit=None, budgets=Budgets(), index=stub_index)
    return build_graph(deps)


def state_fields() -> list[tuple[str, str, str]]:
    """(field, type, how updates merge) for InvState."""
    rows = []
    for name, tp in typing.get_type_hints(InvState, include_extras=True).items():
        merge = "replace"
        if typing.get_origin(tp) is typing.Annotated:
            tp, *meta = typing.get_args(tp)
            if any(getattr(m, "__name__", "") == "add" for m in meta):
                merge = "append (operator.add)"
        rows.append((name, getattr(tp, "__name__", None) if isinstance(tp, type) else str(tp), merge))
    return rows


def recorded_path(demo: int) -> tuple[str, str, list[dict]]:
    recs = json.loads(RECORDINGS.read_text(encoding="utf-8"))["recordings"]
    alert_id, rec = list(recs.items())[demo - 1]
    return alert_id, rec["model"], [s for s in rec["steps"] if s["node"] != "__interrupt__"]


APPEND: set[str] = set()  # append-only state fields, filled in main()


def step_summary(update: dict) -> str:
    """Keys a node wrote: '+n' for append-only lists, '(n)' for replaced lists."""
    parts = []
    for k, v in update.items():
        if isinstance(v, list):
            parts.append(f"{k} +{len(v)}" if k in APPEND else f"{k} ({len(v)})")
        elif k == "status" or k == "degraded":
            parts.append(f"{k}={v}")
        else:
            parts.append(k)
    return ", ".join(parts)


def mermaid_with_path(mmd: str, visited: list[str]) -> str:
    lines = mmd.rstrip().splitlines()
    lines.append("\tclassDef visited fill:#0F2F5D,color:#ffffff,stroke:#0F2F5D")
    if visited:
        lines.append("\tclass " + ",".join(dict.fromkeys(visited)) + " visited")
    return "\n".join(lines) + "\n"


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>SentinelAML · v2 agent graph</title>
<script type="module">
import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
mermaid.initialize({{startOnLoad: true, theme: "base", flowchart: {{curve: "basis"}},
  themeVariables: {{primaryColor: "#FFFFFF", primaryBorderColor: "#0F2F5D", primaryTextColor: "#1E1E1E",
                    lineColor: "#6B6B6B", fontFamily: "Segoe UI, sans-serif", fontSize: "16px"}}}});
</script>
<style>
body {{background:#FBF9F4; color:#1E1E1E; font:16px/1.5 "Segoe UI",sans-serif; margin:32px 48px;}}
h1 {{color:#0F2F5D; margin:0 0 4px}} .sub {{color:#6B6B6B; margin-bottom:24px}}
.row {{display:flex; gap:32px; align-items:flex-start}}
.card {{background:#fff; border:1px solid #E8E2D6; border-radius:12px; padding:20px 24px}}
.graph {{flex:1.1}} .side {{flex:1}}
h2 {{font-size:13px; letter-spacing:.08em; text-transform:uppercase; color:#6B6B6B; margin:0 0 12px}}
table {{border-collapse:collapse; width:100%; font-size:14px}}
td,th {{padding:5px 8px; border-bottom:1px solid #F0EBE1; text-align:left; vertical-align:top}}
th {{color:#6B6B6B; font-weight:600}}
code {{font-family:Consolas,monospace; font-size:13px}} .n {{color:#0F2F5D; font-weight:600}}
.legend span {{display:inline-block; padding:2px 10px; border-radius:999px; margin-right:8px; font-size:13px}}
</style></head><body>
<h1>v2 investigation graph (LangGraph)</h1>
<div class="sub">{subtitle}</div>
<div class="row">
 <div class="card graph"><h2>Nodes and edges</h2><pre class="mermaid">{mermaid}</pre>
  <div class="legend"><span style="background:#0F2F5D;color:#fff">node the run visited</span>
  <span style="border:1px solid #0F2F5D">not visited</span>
  solid edge = always · dotted edge = conditional</div>
 </div>
 <div class="side">
  <div class="card"><h2>Recorded run, step by step</h2>
  <table><tr><th>#</th><th>Node</th><th>What it updated</th></tr>
  {trace}</table></div><br>
  <div class="card"><h2>What each node does</h2><table>{roles}</table></div>
 </div>
</div><br>
<div class="card"><h2>Shared state (InvState)</h2><table><tr><th>Field</th><th>Type</th><th>Updates</th></tr>
{state}</table></div>
</body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", type=int, default=1, choices=[1, 2, 3], help="which recorded demo run to trace")
    ap.add_argument("--png", action="store_true", help="also save a PNG (run with: uv run --with playwright)")
    args = ap.parse_args()
    APPEND.update(n for n, _, m in state_fields() if m.startswith("append"))

    g = compiled_graph().get_graph()
    alert_id, model, steps = recorded_path(args.demo)
    visited = [s["node"] for s in steps] + ["human_review"]  # every recorded run is paused there

    # ---- console ----
    print("NODES")
    for n in g.nodes:
        if not n.startswith("__"):
            print(f"  {n:<15} {ROLE.get(n, '')}")
    print("\nEDGES  (-> always, ..> conditional)")
    for e in g.edges:
        print(f"  {e.source:<15} {'..>' if e.conditional else '-->'} {e.target}")
    print("\nSTATE (InvState)")
    for name, tp, merge in state_fields():
        print(f"  {name:<16} {tp:<20} {merge}")
    print(f"\nRECORDED RUN  Demo {args.demo} · {alert_id} · {model}")
    for i, s in enumerate(steps, 1):
        print(f"  {i}. {s['node']:<15} {step_summary(s.get('update') or {})}")
    print("  -> paused at human_review (interrupt), waiting for the investigator")

    # ---- files ----
    OUT.mkdir(parents=True, exist_ok=True)
    mmd = mermaid_with_path(g.draw_mermaid(), visited)
    (OUT / "agent_graph.mmd").write_text(mmd, encoding="utf-8")
    page = PAGE.format(
        subtitle=html.escape(f"Demo {args.demo} · alert {alert_id} · recorded run · {model}"),
        mermaid=html.escape(mmd),
        trace="".join(f'<tr><td>{i}</td><td class="n">{html.escape(s["node"])}</td>'
                      f"<td><code>{html.escape(step_summary(s.get('update') or {}))}</code></td></tr>"
                      for i, s in enumerate(steps, 1))
        + '<tr><td></td><td class="n">human_review</td><td>paused: waiting for the investigator</td></tr>',
        roles="".join(f'<tr><td class="n">{n}</td><td>{html.escape(r)}</td></tr>' for n, r in ROLE.items()),
        state="".join(f"<tr><td><code>{n}</code></td><td><code>{html.escape(t)}</code></td><td>{m}</td></tr>"
                      for n, t, m in state_fields()),
    )  # fmt: skip
    (OUT / "agent_graph.html").write_text(page, encoding="utf-8")
    print(f"\nWrote {OUT / 'agent_graph.mmd'}\nWrote {OUT / 'agent_graph.html'}  (open it in a browser)")

    if args.png:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch(channel="chrome", headless=True)
            pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1.5)
            pg.goto((OUT / "agent_graph.html").as_uri())
            pg.wait_for_selector(".mermaid svg", timeout=30000)
            pg.screenshot(path=str(OUT / "agent_graph.png"), full_page=True)
            b.close()
        print(f"Wrote {OUT / 'agent_graph.png'}")


if __name__ == "__main__":
    main()
