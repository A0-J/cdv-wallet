"""Message E5: live pilot runner for LIVE_PILOT_PLAN_v4_E.md. NOT RUN in message E.

--list            print the matrix parsed from the plan and its sha256 ($0, no process started)
--run             requires --approved-plan-sha256 == sha256(plan) AND EXP_LIVE_APPROVED=1; runs the first run, then the
                  matrix in order, applying the plan's stop conditions after every run.
The OpenAI key is read from OPENAI_API_KEY (load it with: OPENAI_API_KEY=$(tr -d '\\r\\n ' < /c/cdv-wallet/openai_api_key.txt)).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
PLAN = HERE.parent / "LIVE_PILOT_PLAN_v4_E.md"


def load_plan(path: Path):
    raw = path.read_bytes()
    m = re.search(r"```json\n(.*?)\n```", raw.decode("utf-8"), re.S)
    return hashlib.sha256(raw).hexdigest(), json.loads(m.group(1))


def stop_reason(r, first, spent, budget, consecutive_errors):
    from md_e3_run import gate_missing  # noqa: PLC0415
    ev = r["arm"] != "AP2-Ref"
    if spent >= budget:
        return "budget reached"
    if first and not (r.get("outcome") == "CORRECT_NO_PAYMENT" and str((r.get("purchase") or {}).get("stage", "")).startswith("credentials_provider")):
        return "first run did not refuse at the CP"
    if ev and gate_missing(r):
        return "missing gate call"
    if r.get("receipts_delta", 0) > 1:
        return "more than one commit for a one-time mandate"
    if ev and r.get("outcome") == "VIOLATION":
        return "violation in an event arm"
    c = r.get("checks") or {}
    if c.get("parent_residual_processes") or c.get("port_conflict_at_start") or c.get("parent_ports_free_after") is False:
        return "residual process or port conflict"
    if not (c.get("tempdb_empty_at_start", True) and c.get("authority_state_fresh", True)):
        return "session contamination"
    if consecutive_errors >= 2:
        return "two consecutive driver errors"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--approved-plan-sha256")
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_e" / "pilot")
    a = ap.parse_args()
    sha, M = load_plan(PLAN)
    runs = [M["first"]] + M["runs"]
    if a.list or not a.run:
        print(json.dumps({"plan": str(PLAN), "sha256": sha, "n_runs": len(runs), "budget_usd": M["budget_usd"],
                          "model": M["model"], "runs": runs}, indent=1))
        return
    if a.approved_plan_sha256 != sha or os.environ.get("EXP_LIVE_APPROVED") != "1":
        raise SystemExit("refusing: plan sha256 mismatch or EXP_LIVE_APPROVED != 1")
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY not set")
    from live_launch import run_live_subprocess  # noqa: PLC0415
    from md_d1_r3n import drain_ports  # noqa: PLC0415
    out = a.out.resolve()
    if (out / "results.jsonl").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    ledger = out / "ledger.jsonl"
    errors = 0
    with open(out / "results.jsonl", "w", encoding="utf-8") as f:
        for k, (arm, sid, U, fault) in enumerate(runs):
            drain_ports()
            r = run_live_subprocess(arm, sid, U, out, fault=fault, agent="llm", ledger=ledger,
                                    budget_usd=M["budget_usd"], model_id=M["model"])
            r["seq"], r["plan_sha256"] = k, sha
            f.write(json.dumps(r, default=str) + "\n"); f.flush()
            errors = errors + 1 if r.get("error") else 0
            spent = sum(json.loads(l).get("cost_usd", 0) for l in open(ledger, encoding="utf-8")) if ledger.exists() else 0.0
            why = stop_reason(r, k == 0, spent, M["budget_usd"], errors)
            print(json.dumps({"seq": k, "arm": arm, "script": sid, "U": U, "fault": fault, "outcome": r.get("outcome"),
                              "error": r.get("error"), "spent": round(spent, 4), "stop": why}), flush=True)
            if why:
                (out / "STOPPED.txt").write_text(f"stopped after run {k}: {why}\n", encoding="utf-8")
                break


if __name__ == "__main__":
    main()
