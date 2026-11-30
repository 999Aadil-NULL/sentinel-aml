"""Pick the 3 demo alerts and draft their narratives.

  python -m src.demo --pick       # choose demo alerts (report days) -> config.yaml demo block
  python -m src.demo [--fake]     # build evidence + narrative for each demo alert (Gemini, or FakeLLM)

Labels are used here ONLY to choose illustrative demo cases (one true, two false); they never reach
the evidence, the prompt or the score. The true case must have <= 50 counterparties (readability).
"""

from __future__ import annotations

import argparse
import json

import polars as pl
import yaml

from src.audit import AuditLog
from src.common import ROOT, load_config, meta, write_json
from src.db import connect_ro, default_db_path
from src.evidence import build_evidence
from src.narrative import draft_narrative


def pick(cfg: dict) -> dict:
    a = pl.read_parquet(ROOT / cfg["paths"]["alerts"]).filter(pl.col("period") == "report")
    order = ["score", "max_usd"]
    # readability rule (label-free): prefer a true case an investigator can read in a demo,
    # i.e. <= 50 counterparties that day, not a mega-hub that touched one laundering txn
    readable = pl.col("n_counterparties") <= 50
    tp = a.filter((pl.col("label") == 1) & readable).sort(order, descending=True).row(0, named=True)
    day = tp["day"]
    d = a.filter(pl.col("day") == day)
    high_fp = d.filter(pl.col("label") == 0).sort(order, descending=True).row(0, named=True)
    low_fp = d.filter(pl.col("label") == 0).sort(order, descending=[False, False]).row(0, named=True)
    return {
        "day": str(day),
        "alerts": {
            "high_score_true": tp["alert_id"],
            "high_score_false": high_fp["alert_id"],
            "low_score_false": low_fp["alert_id"],
        },
    }


def save_pick(demo: dict) -> None:
    path = ROOT / "config.yaml"
    text = path.read_text(encoding="utf-8")
    if "\ndemo:" in text:
        text = text[: text.index("\ndemo:")] + "\n"
    block = yaml.safe_dump({"demo": demo}, sort_keys=False)
    path.write_text(text.rstrip("\n") + "\n\n# Demo alerts (chosen by `python -m src.demo --pick`)\n" + block,
                    encoding="utf-8")  # fmt: skip


def run(fake: bool) -> None:
    cfg = load_config()
    if fake:
        from src.llm import FakeLLM

        llm = FakeLLM(['{"summary": "insufficient evidence", "possible_typology": "unclear", '
                       '"red_flags": [], "missing_information": [], "next_steps": []}'])  # fmt: skip
    else:
        from src.llm import GeminiLLM

        llm = GeminiLLM()
    log = AuditLog()
    con = connect_ro(default_db_path())
    out = {}
    try:
        for role, aid in cfg["demo"]["alerts"].items():
            ev = build_evidence(con, aid)
            log.append(aid, "system", "evidence_built", {"facts": [f.model_dump() for f in ev.facts]},
                       ev.alert["scorecard_version"])  # fmt: skip
            res = draft_narrative(ev, llm)
            event = "narrative_blocked" if res["status"] == "blocked" else "narrative_drafted"
            log.append(aid, "system", event, {k: res[k] for k in ("status", "narrative", "errors", "model")},
                       ev.alert["scorecard_version"], res["prompt_hash"])  # fmt: skip
            out[role] = {"evidence": ev.model_dump(), "result": res}
            print(f"\n=== {role}: {aid}  score={ev.alert['score']}  rules={ev.alert['rules_fired']}")
            for f in ev.facts:
                print(f"  [{f.id}] {f.text}")
            print(f"  -> {res['status']} (attempts={res['attempts']}, {res['latency_s']:.1f}s, "
                  f"tokens in/out={res['input_tokens']}/{res['output_tokens']})")  # fmt: skip
            if res["first_try_errors"]:
                print("  first-try errors:", res["first_try_errors"])
            if res["narrative"]:
                n = res["narrative"]
                print("  typology:", n["possible_typology"])
                print("  summary:", n["summary"])
                for rf in n["red_flags"]:
                    print(f"   - {rf['text']} {rf['fact_ids']}")
    finally:
        con.close()
    write_json("results/demo_narratives.json", {"meta": meta(cfg), "model": llm.name, **out})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pick", action="store_true")
    ap.add_argument("--fake", action="store_true")
    args = ap.parse_args()
    if args.pick:
        demo = pick(load_config())
        save_pick(demo)
        print(json.dumps(demo, indent=2))
    else:
        run(args.fake)
