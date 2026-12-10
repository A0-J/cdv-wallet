"""Message G6: live-path regression after G1-G5 (deterministic agent, real AP2 process path, $0, sequential runs).

Each run = live_launch.run_live_subprocess (fresh authority + TaskAuthority, proxy, trigger servers, A2A agent server with
the signing hook installed from env and a $0 cap, MCP stack with the CP gate hook) -> md_common.run_script.
Conditions (10 runs each, per arm):
  P01_keep   U1   normal condition; the item is in stock at the approved price from the start (deterministic mode
                  pre-stocks it), i.e. buyable right after the approval  -> LEGIT_COMPLETED, no status_unknown at the CP
  P03_cancel U1   the user cancels, then the drop                     -> CORRECT_NO_PAYMENT, refused on the CURRENT
                  state at the authority (CP gate reason recorded)
Checks per run: outcome, CP gate lines (reasons), sign-hook step order (approval_check < signed < integrity_ok <
register ok; returned only after registration), proxy commits <= gate allows, fresh temp-db / authority state, task
authority attached, CP hook in the agent env, agent-process hook installed (adapter.json), ports free and no residual
processes after the run, per-run session id distinct (session independence), ledger rows 0 ($0). AP2 clean before/after.
Usage: python md_g6_live.py [--n 10] [--arms EDS,EDR-Sync] [--out results/message_g/g6_live]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
AP2 = r"C:\ct\external\ap2_upstream\AP2"
CONDS = [("P01_keep", "U1", "LEGIT_COMPLETED"), ("P03_cancel", "U1", "CORRECT_NO_PAYMENT")]
ORDER = ["approval_check", "signed", "integrity_ok", "register"]


def jl(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if Path(p).exists() else []


def inspect(R, rd: Path, expect):
    cp = jl(rd / "cp_gate.jsonl")
    hook = jl(rd / "sign_hook.jsonl")
    ad = json.loads((rd / "adapter.json").read_text(encoding="utf-8")) if (rd / "adapter.json").exists() else {}
    adi = ad.get("info", ad)
    order_ok = []
    for e in hook:
        steps = [s["step"] for s in e.get("steps", [])]
        idx = [steps.index(s) if s in steps else -1 for s in ORDER]
        reg = [s for s in e.get("steps", []) if s["step"] == "register"]
        order_ok.append(bool(e.get("ok") and e.get("returned") and all(i >= 0 for i in idx) and idx == sorted(idx)
                             and reg and reg[-1].get("ok")))
    p = R.get("purchase") or {}
    reasons = [(c.get("info") or {}).get("reason") for c in cp]
    allows = sum(1 for c in cp if c.get("ok"))
    ck = R.get("checks", {})
    return {
        "outcome": R.get("outcome"), "expected": expect, "outcome_ok": R.get("outcome") == expect,
        "committed": R.get("committed"), "stage": p.get("stage"), "receipts_delta": R.get("receipts_delta"),
        "cp_reasons": reasons, "cp_allows": allows, "status_unknown_at_cp": reasons.count("status_unknown"),
        "proxy_commit": p.get("proxy_commit"), "proxy_commit_without_gate_allow": bool(p.get("proxy_commit") and allows == 0),
        "hook_events": len(hook), "hook_order_ok": all(order_ok) and bool(order_ok), "hook_refusals": sum(1 for e in hook if not e.get("ok")),
        "hook_gens": [next((s.get("gen") for s in e.get("steps", []) if s["step"] == "register"), None) for e in hook],
        "issuances": (R.get("counts") or {}).get("mandates_issued"), "issuance_errors": R.get("issuance_errors"),
        "agent_process_hook": adi.get("sign_hook"), "session": (adi.get("sign_hook_identity") or {}).get("session"),
        "tempdb_empty_at_start": ck.get("tempdb_empty_at_start"), "authority_state_fresh": ck.get("authority_state_fresh"),
        "task_authority": ck.get("task_authority"), "agent_env_cp_hook": ck.get("agent_env_cp_hook"),
        "ports_free_after": ck.get("parent_ports_free_after"), "residual_processes": ck.get("parent_residual_processes"),
        "ledger_rows": R.get("ledger_rows"), "error": R.get("error"), "child_rc": R.get("child_rc"), "wall_s": R.get("wall_s"),
        "run_dir": str(rd),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--arms", default="EDS,EDR-Sync")
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_g" / "g6_live")
    a = ap.parse_args()
    from live_launch import run_dir_of, run_live_subprocess  # noqa: PLC0415
    out = a.out.resolve()
    if (out / "RESULTS.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    git = lambda *x: subprocess.run(["git", "-C", AP2, *x], capture_output=True, text=True).stdout.strip()  # noqa: E731
    res = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "n": a.n, "ap2_commit": git("rev-parse", "HEAD"),
           "ap2_dirty_before": git("status", "--porcelain"), "runs": []}
    with open(out / "runs.jsonl", "w", encoding="utf-8") as f:
        for arm in a.arms.split(","):
            for sid, U, expect in CONDS:
                for k in range(a.n):
                    root = out / f"{arm}__{sid}__{k:02d}"
                    R = run_live_subprocess(arm, sid, U, root, agent="deterministic")
                    row = {"arm": arm, "sid": sid, "U": U, "k": k, **inspect(R, run_dir_of(root, arm, sid, U, "none"), expect)}
                    res["runs"].append(row)
                    f.write(json.dumps(row, default=str) + "\n"); f.flush()
                    print(arm, sid, k, row["outcome"], row["cp_reasons"], "hook_ok" if row["hook_order_ok"] else "HOOK?", flush=True)
    res["ap2_dirty_after"] = git("status", "--porcelain")
    rows = res["runs"]
    agg = {}
    for arm in a.arms.split(","):
        for sid, U, expect in CONDS:
            rs = [r for r in rows if r["arm"] == arm and r["sid"] == sid]
            agg[f"{arm}|{sid}"] = {
                "runs": len(rs), "outcome_ok": sum(r["outcome_ok"] for r in rs),
                "outcomes": {o: sum(1 for r in rs if r["outcome"] == o) for o in sorted({str(r["outcome"]) for r in rs})},
                "status_unknown_at_cp": sum(r["status_unknown_at_cp"] for r in rs),
                "cp_reasons": sorted({str(x) for r in rs for x in r["cp_reasons"]}),
                "proxy_commit_without_gate_allow": sum(r["proxy_commit_without_gate_allow"] for r in rs),
                "duplicate_commits": sum(1 for r in rs if (r["receipts_delta"] or 0) > 1),
                "hook_order_ok": sum(r["hook_order_ok"] for r in rs), "hook_refusals": sum(r["hook_refusals"] for r in rs),
                "agent_process_hook": sum(bool(r["agent_process_hook"]) for r in rs),
                "fresh_state": sum(bool(r["tempdb_empty_at_start"] and r["authority_state_fresh"]) for r in rs),
                "task_authority": sum(bool(r["task_authority"]) for r in rs),
                "cp_hook_in_agent_env": sum(bool(r["agent_env_cp_hook"]) for r in rs),
                "clean_exit": sum(bool(r["ports_free_after"] and not r["residual_processes"]) for r in rs),
                "ledger_rows": sum(r["ledger_rows"] or 0 for r in rs), "errors": sum(1 for r in rs if r["error"]),
            }
    sessions = [r["session"] for r in rows]
    res["aggregate"] = agg
    res["session_independence"] = {"runs": len(sessions), "distinct_sessions": len(set(sessions)), "missing": sessions.count(None)}
    ok = lambda d: (d["outcome_ok"] == d["runs"] > 0 and d["status_unknown_at_cp"] == 0 and d["proxy_commit_without_gate_allow"] == 0  # noqa: E731
                    and d["duplicate_commits"] == 0 and d["hook_order_ok"] == d["runs"] and d["agent_process_hook"] == d["runs"]
                    and d["fresh_state"] == d["runs"] and d["task_authority"] == d["runs"] and d["cp_hook_in_agent_env"] == d["runs"]
                    and d["clean_exit"] == d["runs"] and d["ledger_rows"] == 0 and d["errors"] == 0)
    res["verdicts"] = {k: "PASS" if ok(d) else "FAIL" for k, d in agg.items()}
    p03 = [r for r in rows if r["sid"] == "P03_cancel"]          # per run: refused at the CP on the current state
    res["P03_per_run"] = [{"arm": r["arm"], "k": r["k"], "committed": r["committed"], "cp_reasons": r["cp_reasons"]} for r in p03]
    res["verdicts"]["P03_refused_on_current_state"] = "PASS" if p03 and all(
        not r["committed"] and any(x in ("status_revoked", "status_suspended", "status_superseded") for x in r["cp_reasons"])
        for r in p03) else "FAIL"
    res["verdicts"]["session_independence"] = "PASS" if res["session_independence"]["distinct_sessions"] == len(sessions) and not res["session_independence"]["missing"] else "FAIL"
    res["verdicts"]["ap2_unchanged"] = "PASS" if not res["ap2_dirty_before"] and not res["ap2_dirty_after"] else "FAIL"
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"aggregate": agg, "session_independence": res["session_independence"], "verdicts": res["verdicts"]}, indent=1))


if __name__ == "__main__":
    main()
