"""Analyse results/exp2 (trace replay). Writes results/exp2/ANALYSIS.json and prints the tables.

Per arm x mode:
  violation rate        committed purchases the latest intent forbids / replays where the intent forbids the drop
  legit allow rate      committed purchases / replays where the intent allows the drop
  recovery rate         among recover cases (the pre-change mandate is still within intent, no new mandate was
                        approved, and the drop is legitimate): purchase completed
  interactions, reissues per replay (mean), status-gate ms, attempt ms
  event->blocked        time from the change event until the credentials-provider gate refuses the old mandate
Scenario-level breakdown is kept for the report.
"""
from __future__ import annotations

import collections
import json
import statistics as st
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "results" / "exp2"


def frac(a, b):
    return f"{a}/{b}" if b else "-"


def main():
    out = {"summary": {}, "by_scenario": {}}
    for arm_dir in sorted((ROOT / "runs").iterdir()):
        R = json.loads((arm_dir / "replays.json").read_text(encoding="utf-8"))
        arm = arm_dir.name
        # results/exp2 was produced before the worker fix that stopped counting a reissue's signing as a second user
        # interaction (the re-approval is already counted): subtract it here. Recorded in REPORT_EXP2.md.
        if arm == "B3_revoke" and not (ROOT / "COUNT_FIXED").exists():
            for r in R:
                r["interactions"] -= r["reissues"]
        for mode in ("observed", "faulty", "gap"):
            X = [r for r in R if r["mode"] == mode]
            forb = [r for r in X if not r["intent_allows"]]
            leg = [r for r in X if r["intent_allows"]]
            rec = [r for r in X if r["recover_case"]]
            gate = [g for r in X for a in r["attempts"] for g in a["gate_ms"] if g is not None]
            att = [a["ms"] for r in X for a in r["attempts"] if a["outcome"] == "allow"]
            blk = [r["gate_after_message"]["event_to_blocked_ms"] for r in X
                   if r.get("gate_after_message") and r["gate_after_message"]["blocked"]]
            msg = [r for r in X if r.get("gate_after_message") is not None]
            out["summary"][f"{arm}|{mode}"] = {
                "n": len(X),
                "violations": frac(sum(r["violation"] for r in forb), len(forb)),
                "legit_completed": frac(sum(r["legit_completed"] for r in leg), len(leg)),
                "recovered": frac(sum(r["recovered"] for r in rec), len(rec)),
                "interactions_mean": round(st.mean(r["interactions"] for r in X), 3),
                "reissues_total": sum(r["reissues"] for r in X),
                "blocked_right_after_message": frac(len(blk), len(msg)) if msg else "-",
                "event_to_blocked_ms_median": round(st.median(blk), 3) if blk else None,
                "gate_ms_median": round(st.median(gate), 3) if gate else None,
                "allowed_attempt_ms_median": round(st.median(att), 1) if att else None}
            sc = collections.OrderedDict()
            for r in X:
                k = r["scenario"] + ("*" if r["derived"] else "")
                c = sc.setdefault(k, collections.Counter())
                c["n"] += 1; c["bought"] += r["bought"]; c["violation"] += r["violation"]
                c["legit_blocked"] += r["legit_blocked"]; c["reissues"] += r["reissues"]
                c["interactions"] += r["interactions"]
            out["by_scenario"][f"{arm}|{mode}"] = {k: dict(v) for k, v in sc.items()}
    (ROOT / "ANALYSIS.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    for k, v in out["summary"].items():
        print(k, v)


if __name__ == "__main__":
    main()
