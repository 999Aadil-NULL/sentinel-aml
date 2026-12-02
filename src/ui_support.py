"""Helpers for the investigator UI: queue queries (read-only, label-free), narrative cache,
citation rendering and the money-flow picture. Kept out of the Streamlit file so they are testable.
"""

from __future__ import annotations

import hashlib
import html
import json
import math
import re
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from src.common import ROOT

# Fixed, parameterised UI queries against the read-only evidence DB (which holds no labels).
UI_QUERIES = {
    "days": "SELECT DISTINCT day FROM alerts ORDER BY day",
    "queue": """
        SELECT alert_id, account_id, score, rules_fired, top_reason, reasons, max_usd
        FROM alerts WHERE day = ?""",
}
ORDERS = {
    "Scorecard": (["score", "max_usd", "alert_id"], [True, True, False]),
    "Largest amount": (["max_usd", "alert_id"], [True, False]),
}
CACHE_PATH = ROOT / "data/narrative_cache.json"
DEMO_RESULTS = ROOT / "results/demo_narratives.json"
DEMO_LABELS = {  # neutral names: the UI never reveals ground truth
    "high_score_true": "Demo 1 · high score",
    "high_score_false": "Demo 2 · high score",
    "low_score_false": "Demo 3 · low score",
}


def alert_days(con: duckdb.DuckDBPyConnection) -> list[str]:
    return [str(r[0]) for r in con.execute(UI_QUERIES["days"]).fetchall()]


def day_queue(con: duckdb.DuckDBPyConnection, day: str, order: str) -> pl.DataFrame:
    cur = con.execute(UI_QUERIES["queue"], [day])
    cols = [d[0] for d in cur.description]
    df = pl.DataFrame(cur.fetchall(), schema=cols, orient="row")
    cols, desc = ORDERS[order]
    df = df.sort(cols, descending=desc).with_row_index("rank", offset=1)
    return df.with_columns(pl.col("rules_fired").list.join(", ").alias("rules"))


# ---------- narrative cache ----------
def load_cache(path: Path = CACHE_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save_cache(cache: dict[str, Any], path: Path = CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, default=str), encoding="utf-8")


def facts_hash(facts: list[Any]) -> str:
    """Hash of the fact ids + texts a narrative was drafted from (Fact objects or their dicts)."""
    items = [(f["id"], f["text"]) if isinstance(f, dict) else (f.id, f.text) for f in facts]
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()[:12]


def cache_key(alert_id: str, prompt_hash: str, facts_h: str) -> str:
    """A cached narrative is reused only for the same alert, prompt AND facts: if the facts change
    (e.g. a scorecard change moves the score/rank in F6), the old narrative is not shown."""
    return f"{alert_id}::{prompt_hash}::{facts_h}"


def seed_cache_from_demo(cache: dict[str, Any], path: Path = DEMO_RESULTS) -> dict[str, Any]:
    """Pre-load the committed demo narratives so the demo works even if the LLM is down."""
    if not path.exists():
        return cache
    demo = json.loads(path.read_text(encoding="utf-8"))
    for role in DEMO_LABELS:
        entry = demo.get(role) or {}
        res, facts = entry.get("result"), (entry.get("evidence") or {}).get("facts")
        if res and facts and res.get("status") in ("passed", "repaired", "blocked"):
            cache.setdefault(cache_key(res["alert_id"], res["prompt_hash"], facts_hash(facts)), res)
    return cache


# ---------- citations ----------
_GROUP = re.compile(r"\[\s*(F\d+(?:\s*[,;]\s*F\d+)*)\s*\]")


def render_citations(text: str) -> str:
    """[F1] / [F1, F2] -> Streamlit badges, so every claim's source is visible."""

    def rep(m: re.Match) -> str:
        ids = re.split(r"\s*[,;]\s*", m.group(1))
        return " ".join(f":blue-background[{i}]" for i in ids)

    return _GROUP.sub(rep, text.replace("$", "\\$"))


_T_GROUP = re.compile(r"\[\s*(T\d{2}(?:\s*[,;]\s*T\d{2})*)\s*\]")


def render_citations_v2(text: str) -> str:
    """[F#] fact citations (blue) and [T#] typology citations (violet) as badges."""

    def rep(m: re.Match) -> str:
        return " ".join(f":violet-background[{i}]" for i in re.split(r"\s*[,;]\s*", m.group(1)))

    return _T_GROUP.sub(rep, render_citations(text))


def cited_ids(text: str) -> set[str]:
    """Fact ids cited inline in a text ([F1], [F1, F2])."""
    return {i for m in _GROUP.finditer(text) for i in re.split(r"\s*[,;]\s*", m.group(1))}


def red_flag_markdown(rf: dict[str, Any]) -> str:
    """A red flag with each citation shown once: inline [F#]/[T#] chips, plus chips only for the
    fact_ids the text does not already cite (previously every id was appended again: "[F1]. F1")."""
    inline = cited_ids(rf["text"])
    extra = [i for i in dict.fromkeys(rf.get("fact_ids") or []) if i not in inline]
    chips = " ".join(f":blue-background[{i}]" for i in extra)
    return render_citations_v2(rf["text"]) + (f" {chips}" if chips else "")


def fmt_num(v: Any) -> str:
    """Numbers as in the facts: thousands separators, no exponent (2308420 -> '2,308,420')."""
    x = float(v)
    if x.is_integer():
        return f"{x:,.0f}"
    return f"{x:,.2f}".rstrip("0").rstrip(".")


def md_table(rows: list[dict[str, Any]]) -> str:
    """Rows as a markdown table: long cells wrap instead of being truncated (unlike st.dataframe)."""
    if not rows:
        return ""

    def cell(x: Any) -> str:
        return "" if x is None else str(x).replace("|", "\\|").replace("$", "\\$").replace("\n", " ")

    cols = list(rows[0])
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(cell(r.get(c)) for c in cols) + " |" for r in rows]
    return "\n".join(out)


def shorten(s: str, n: int = 60) -> str:
    """At most n characters; longer text is cut and ends with '…'."""
    s = str(s)
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def tool_params_text(t: dict[str, Any]) -> str:
    """A tool call's parameters without the scope (account/day, always the alert's own)."""
    return json.dumps({k: v for k, v in (t.get("params") or {}).items() if k not in ("account", "day")})


def typology_queries(tool_log: list[dict[str, Any]]) -> list[str]:
    """Full query text of every typology_search call (shown in an expander below the table)."""
    calls = [t for t in tool_log if t.get("tool") == "typology_search"]
    return [str((t.get("params") or {}).get("query", "")) for t in calls]


# compact fixed widths; params and note share the rest of the row (table-layout: fixed -> no overflow)
TOOL_COLS: list[tuple[str, str | None]] = [
    ("node", "9.5rem"), ("tool", "10.5rem"), ("params", None), ("rows", "3.5rem"),
    ("facts", "7rem"), ("latency (s)", "5.5rem"), ("note", None),
]  # fmt: skip


def tool_calls_html(tool_log: list[dict[str, Any]], params_max: int = 60) -> str:
    """The tool-call table as HTML: fixed column widths, fits the tab width, every cell wraps."""
    rows = [
        {
            "node": t.get("node"),
            "tool": f"<code>{html.escape(str(t.get('tool')))}</code>",
            "params": html.escape(shorten(tool_params_text(t), params_max)),
            "rows": t.get("rows"),
            "facts": ", ".join(t.get("fact_ids") or []),
            "latency (s)": t.get("latency_s"),
            "note": html.escape(str(t.get("error") or t.get("skipped") or "")),
        }
        for t in tool_log
    ]
    td = (
        "padding:4px 6px;border-bottom:1px solid rgba(128,128,128,.3);vertical-align:top;"
        "overflow-wrap:anywhere"
    )
    cols = "".join(f'<col style="width:{w}">' if w else "<col>" for _, w in TOOL_COLS)
    head = "".join(f'<th style="{td};text-align:left">{c}</th>' for c, _ in TOOL_COLS)

    def tr(r: dict[str, Any]) -> str:
        cells = "".join(f'<td style="{td}">{"" if r[c] is None else r[c]}</td>' for c, _ in TOOL_COLS)
        return f"<tr>{cells}</tr>"

    body = "".join(tr(r) for r in rows)
    return (
        '<table style="width:100%;table-layout:fixed;border-collapse:collapse;font-size:0.85rem">'
        f"<colgroup>{cols}</colgroup><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    )


def requirement_html(r: dict[str, Any]) -> str:
    """One typology-card requirement line. The chip moves to the next line as a whole and breaks only at
    spaces, never inside a name such as F3.in_2d_usd."""
    chip = (
        '<code style="display:inline-block;white-space:normal;word-break:keep-all;overflow-wrap:normal">'
        f"{html.escape(r['requirement'])}</code>"
    )
    return f"{'✅' if r['ok'] else '❌'} {chip} · {html.escape(str(r['value']))}"


def requirement_rows(t: Any, facts: list[Any], available: set[str] = frozenset()) -> list[dict[str, Any]]:
    """Each evidence requirement of a typology with its value in the facts and whether it holds."""
    from src.typology.check import OPS

    vals = {f.id: f.values for f in facts}
    rows = [
        {"requirement": f"needs {e} evidence", "value": "available" if e in available else "missing",
         "ok": e in available}
        for e in t.requires_evidence
    ]  # fmt: skip
    for r in t.evidence_requirements:
        v = vals.get(r.fact, {}).get(r.value)
        rows.append({
            "requirement": f"{r.fact}.{r.value} {r.op} {fmt_num(r.threshold)}",
            "value": "not in facts" if v is None else fmt_num(v),
            "ok": v is not None and OPS[r.op](float(v), r.threshold),
        })  # fmt: skip
    return rows


def facts_markdown(facts: list[Any]) -> str:
    """Evidence facts as a markdown table: long fact text wraps instead of being cut off."""

    def cell(s: str) -> str:
        return str(s).replace("|", "\\|").replace("$", "\\$").replace("\n", " ")

    rows = [f"| **{f.id}** | {cell(f.text)} | `{f.query_name}` |" for f in facts]
    return "\n".join(["| id | fact | query |", "|---|---|---|", *rows])


# ---------- money-flow picture ----------

def flow_figure(edges: list[dict[str, Any]], center: str):
    """networkx -> matplotlib picture of the alerted account's 1-hop money flows (<= 30 edges)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import networkx as nx

    g = nx.DiGraph()
    g.add_node(center)
    for e in edges:
        g.add_edge(e["src"], e["dst"], usd=e["usd"], n=e["n"])
    senders = [n for n in g.nodes if n != center and g.has_edge(n, center)]
    receivers = [n for n in g.nodes if n != center and n not in senders]
    pos = {center: (0.0, 0.0)}
    for xs, nodes in ((-1.0, senders), (1.0, receivers)):
        for i, n in enumerate(nodes):
            pos[n] = (xs, (i - (len(nodes) - 1) / 2) / max(len(nodes), 1) * 2)
    fig, ax = plt.subplots(figsize=(9, max(3.0, 0.28 * max(len(senders), len(receivers), 1) + 2)))
    usd = [g.edges[e]["usd"] for e in g.edges] or [1]
    lo, hi = math.log10(max(min(usd), 1)), math.log10(max(max(usd), 1))
    widths = [
        0.8 + 3.2 * ((math.log10(max(g.edges[e]["usd"], 1)) - lo) / (hi - lo) if hi > lo else 0.5)
        for e in g.edges
    ]
    colors = ["#2b7bba" if e[1] == center else "#d9822b" for e in g.edges]
    nx.draw_networkx_edges(g, pos, ax=ax, width=widths, edge_color=colors, arrowsize=10, alpha=0.8,
                           connectionstyle="arc3,rad=0.05")  # fmt: skip
    nx.draw_networkx_nodes(g, pos, ax=ax, nodelist=[center], node_color="#c0392b", node_size=500)
    nx.draw_networkx_nodes(g, pos, ax=ax, nodelist=senders + receivers, node_color="#95a5a6", node_size=120)
    # full account ids, as in the facts; placed beside the nodes so they don't sit on the arrows
    sides = ((senders, -0.06, 0, "right"), (receivers, 0.06, 0, "left"), ([center], 0, 0.13, "center"))
    for nodes, dx, dy, ha in sides:
        shifted = {n: (pos[n][0] + dx, pos[n][1] + dy) for n in nodes}
        nx.draw_networkx_labels(g, shifted, ax=ax, labels={n: n for n in nodes}, font_size=8,
                                horizontalalignment=ha)  # fmt: skip
    title = f"Money flow, {center} (yesterday + today; blue = in, orange = out; width ~ log USD)"
    ax.set_title(title, fontsize=9)
    ax.margins(x=0.3, y=0.1)  # room for full account-id labels at the edges
    ax.axis("off")
    fig.tight_layout()
    return fig
