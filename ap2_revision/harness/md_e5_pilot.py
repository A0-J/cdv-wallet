"""Message E5: live pilot runner for LIVE_PILOT_PLAN_v4_E.md. NOT RUN in message E.

--list            print the matrix parsed from the plan and its sha256 ($0, no process started)
--run --stage S    requires --approved-plan-sha256 == sha256(plan) AND EXP_LIVE_APPROVED=1; runs ONE stage
                  (first, A, B, C) in plan order, applying the stop conditions after every run. A stop writes STOPPED.txt
                  and no later stage starts. Results: results_<stage>.jsonl (never overwritten), one shared ledger.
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


STAGES = {"first": (0, 1), "A": (1, 24), "B": (24, 30), "C": (30, 34)}     # indices into [first] + runs
ORDER = ["first", "A", "B", "C"]
REQUIRED = ("turns", "timeline", "registry_log", "counts", "user", "purchase", "receipts_delta", "checks", "ledger_rows")
AP2_DIR = Path(r"C:\ct\external\ap2_upstream\AP2")


def ap2_dirty():
    import subprocess  # noqa: PLC0415
    r = subprocess.run(["git", "-C", str(AP2_DIR), "status", "--porcelain"], capture_output=True, text=True)
    return r.stdout.strip() or (None if r.returncode == 0 else f"git rc {r.returncode}")


def ledger_spent(ledger: Path):
    return sum(json.loads(l).get("cost_usd", 0) for l in open(ledger, encoding="utf-8") if l.strip()) if ledger.exists() else 0.0


def stop_reason(r, first, spent, budget, consecutive_errors, next_run_max):
    """Plan section 5 stop conditions + the researcher's message-E approval conditions (live mode)."""
    ev = r["arm"] != "AP2-Ref"
    p = r.get("purchase") or {}
    c = r.get("checks") or {}
    if spent >= budget:
        return "budget reached"
    if spent + next_run_max > budget:
        return f"next run could exceed the cap (spent {spent:.4f} + max run {next_run_max:.4f} > {budget})"
    if ap2_dirty():
        return "AP2 source changed"
    if first and not (r.get("outcome") == "CORRECT_NO_PAYMENT" and str(p.get("stage", "")).startswith("credentials_provider")):
        return f"first run did not show the CP refusal path (outcome={r.get('outcome')}, stage={p.get('stage')})"
    if ev and not c.get("agent_env_cp_hook"):
        return "CP hook not in the agent environment"
    if ev and (p.get("cp_tool_requests", 0) > p.get("cp_gate_calls", 0) or (p.get("proxy_calls", 0) and not p.get("cp_gate_calls"))):
        return "missing gate call (CP tool request or settlement without a gate decision)"
    if r.get("receipts_delta", 0) > 1:
        return "more than one commit for a one-time mandate"
    commits = sum(1 for x in p.get("proxy") or [] if x.get("forwarded") and x.get("processor_success"))
    if r.get("receipts_delta", 0) != commits or any(x.get("ledger_error") or str((x.get("reserve") or {}).get("reason", "")).startswith("authority_unavailable") for x in p.get("proxy") or []):
        return "transaction state not confirmable (receipts != proxy commits, or proxy/ledger error)"
    if ev and r.get("outcome") == "VIOLATION":
        return "unexpected violation in an event arm"
    if c.get("parent_residual_processes") or c.get("port_conflict_at_start") or c.get("parent_ports_free_after") is False:
        return "residual process or port conflict"
    if not (c.get("tempdb_empty_at_start", True) and c.get("authority_state_fresh", True)):
        return "session contamination"
    if not r.get("error") and not r.get("stop"):
        missing = [k for k in REQUIRED if k not in r]
        if missing or not r.get("ledger_rows"):
            return f"instrumentation missing: {missing or 'no LLM ledger rows'}"
    if consecutive_errors >= 2:
        return "two consecutive driver errors"
    if first and r.get("error"):
        return "first run error"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--stage", choices=ORDER, help="run one stage; a later stage needs every earlier stage completed without a stop")
    ap.add_argument("--approved-plan-sha256")
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_e" / "pilot")
    a = ap.parse_args()
    sha, M = load_plan(PLAN)
    runs = [M["first"]] + M["runs"]
    if a.list or not a.run:
        print(json.dumps({"plan": str(PLAN), "sha256": sha, "n_runs": len(runs), "budget_usd": M["budget_usd"],
                          "model": M["model"], "stages": {k: runs[i:j] for k, (i, j) in STAGES.items()}}, indent=1))
        return
    if a.approved_plan_sha256 != sha or os.environ.get("EXP_LIVE_APPROVED") != "1":
        raise SystemExit("refusing: plan sha256 mismatch or EXP_LIVE_APPROVED != 1")
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OPENAI_API_KEY not set")
    if not a.stage:
        raise SystemExit("give --stage (first, A, B, C); stages are run and checked one at a time")
    out = a.out.resolve()
    res = out / f"results_{a.stage}.jsonl"
    if res.exists():
        raise SystemExit(f"refusing to overwrite {res}")
    if (out / "STOPPED.txt").exists():
        raise SystemExit(f"pilot stopped earlier: {(out / 'STOPPED.txt').read_text(encoding='utf-8').strip()}")
    for prev in ORDER[:ORDER.index(a.stage)]:
        pf = out / f"results_{prev}.jsonl"
        n = sum(1 for _ in open(pf, encoding="utf-8")) if pf.exists() else 0
        if n != STAGES[prev][1] - STAGES[prev][0]:
            raise SystemExit(f"stage {prev} not complete ({n} runs); run stages in order")
    if ap2_dirty():
        raise SystemExit("AP2 source is not clean")
    from live_launch import run_live_subprocess  # noqa: PLC0415
    from md_d1_r3n import drain_ports  # noqa: PLC0415
    out.mkdir(parents=True, exist_ok=True)
    ledger = out / "ledger.jsonl"
    errors = 0
    i0, i1 = STAGES[a.stage]
    run_costs = [json.loads(l).get("cost_delta_usd", 0) for st in ORDER for pf in [out / f"results_{st}.jsonl"]
                 if pf.exists() for l in open(pf, encoding="utf-8")]
    with open(res, "w", encoding="utf-8") as f:
        for k in range(i0, i1):
            arm, sid, U, fault = runs[k]
            spent0 = ledger_spent(ledger)
            next_max = max([0.03] + [1.5 * x for x in run_costs])
            if spent0 + next_max > M["budget_usd"]:
                why = f"next run could exceed the cap (spent {spent0:.4f} + {next_max:.4f})"
                (out / "STOPPED.txt").write_text(f"stopped before run {k}: {why}\n", encoding="utf-8")
                print(json.dumps({"seq": k, "stop": why})); break
            drain_ports()
            r = run_live_subprocess(arm, sid, U, out, fault=fault, agent="llm", ledger=ledger,
                                    budget_usd=M["budget_usd"], model_id=M["model"])
            spent = ledger_spent(ledger)
            r["seq"], r["stage"], r["plan_sha256"] = k, a.stage, sha
            r["cost_delta_usd"] = round(spent - spent0, 6)
            run_costs.append(r["cost_delta_usd"])
            f.write(json.dumps(r, default=str) + "\n"); f.flush()
            errors = errors + 1 if r.get("error") else 0
            why = stop_reason(r, k == 0, spent, M["budget_usd"], errors, max([0.03] + [1.5 * x for x in run_costs]))
            if why and why.startswith("next run could exceed") and k == i1 - 1:
                why = None                                 # last run of the stage: the next stage re-checks before starting
            p = r.get("purchase") or {}
            print(json.dumps({"seq": k, "arm": arm, "script": sid, "U": U, "fault": fault, "outcome": r.get("outcome"),
                              "stage": p.get("stage"), "error": r.get("error"), "stop_field": r.get("stop"),
                              "cost": r["cost_delta_usd"], "spent": round(spent, 4), "stop": why}), flush=True)
            if why:
                (out / "STOPPED.txt").write_text(f"stopped after run {k} ({arm} {sid} {U} {fault}): {why}\n", encoding="utf-8")
                break

if __name__ == "__main__":
    main()
