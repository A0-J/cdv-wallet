"""Authorization-update-gap durations observed in the Phase 2 LLM runs (no new calls, $0).

From each valid Phase 2 run's events.jsonl (perf_counter seconds within the run):
  msg_to_new_mandate_s   start of the post-issuance user message -> end of the mandate_approved_2 agent turn (the new
                         mandate is signed inside that turn). This is how long the OLD mandate is the newest one under
                         the Latest-version baseline. The scripted user approves instantly, so human approval time is
                         NOT included (lower bound).
  message_turn_s         the agent's turn on the user message itself.
  approval_turn_s        the agent's mandate_approved turn (the cost B3 pays for every reissue, as one agent turn).
Runs where no new mandate was approved have no end for the gap (the old mandate stays newest until it expires).
Writes results/exp2_timing/phase2_gap_timing.json.
"""
from __future__ import annotations

import json
import statistics as st
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "results"


def main():
    rows = []
    for line in open(ROOT / "phase2" / "results.jsonl", encoding="utf-8"):
        r = json.loads(line)
        if r.get("stop") == "no initial mandate_request" or r.get("utterance") is None:
            continue
        rid = f'{r["scenario"]}_v{r["variant"]}_r{r["rep"]}'
        ev = {}
        for x in open(ROOT / "phase2" / "runs" / rid / "events.jsonl", encoding="utf-8"):
            e = json.loads(x)
            ev.setdefault(e["name"], e)
        u, a2, a1 = ev.get("post_issuance_utterance"), ev.get("mandate_approved_2"), ev.get("mandate_approved_1")
        rows.append({"run": rid, "scenario": r["scenario"], "new_mandate": bool(a2),
                     "msg_to_new_mandate_s": round(a2["t_end"] - u["t_start"], 3) if (u and a2) else None,
                     "message_turn_s": round(u["ms"] / 1000, 3) if u else None,
                     "approval_turn_s": [round(e["ms"] / 1000, 3) for e in (a1, a2) if e]})
    gaps = [x["msg_to_new_mandate_s"] for x in rows if x["msg_to_new_mandate_s"] is not None]
    appr = [v for x in rows for v in x["approval_turn_s"]]
    msg = [x["message_turn_s"] for x in rows if x["message_turn_s"]]
    q = lambda v: {"n": len(v), "median": round(st.median(v), 3), "min": min(v), "max": max(v)}  # noqa: E731
    out = {"gap_with_new_mandate_s": q(gaps), "runs_without_new_mandate": sum(not x["new_mandate"] for x in rows),
           "runs_with_message": len(rows), "message_turn_s": q(msg), "approval_turn_s": q(appr), "rows": rows}
    d = ROOT / "exp2_timing"
    d.mkdir(exist_ok=True)
    (d / "phase2_gap_timing.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "rows"}, indent=1))


if __name__ == "__main__":
    main()
