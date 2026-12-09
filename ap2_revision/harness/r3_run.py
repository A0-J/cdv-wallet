"""R3 orchestrator: policies x scenarios x reps, each in a fresh temp DB with the sample's trigger servers.
No LLM, $0. Usage (from cdv-wallet/):
  C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/r3_run.py --reps 3 [--policies ..] [--scenarios ..]
"""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase1a_run import AP2, PORTS, ROLES, pct, run_env, wait_port  # noqa: E402

POLICIES = ["R0", "R3a", "R3b", "R3c"]
SCENARIOS = ["S1_normal", "S2_revoke", "S3_revoke_after_refresh", "S4_network_delay", "S5_status_outage",
             "S6_stale_replay", "S7_concurrent"]


def one(policy, scenario, rep, out_root: Path) -> dict:
    run_dir = out_root / "runs" / f"{policy}_{scenario}_r{rep}"
    env = run_env(run_dir)
    procs = []
    try:
        for role in PORTS:
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in PORTS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "r3_worker.py"), "--policy", policy, "--scenario", scenario,
                            "--rep", str(rep), "--out", str(run_dir)], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600)
        (run_dir / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (run_dir / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        sp = run_dir / "summary.json"
        if r.returncode != 0 or not sp.exists():
            return {"run_id": run_dir.name, "policy": policy, "scenario": scenario, "rep": rep,
                    "harness_error": r.returncode, "stderr_tail": r.stderr[-1500:]}
        return json.loads(sp.read_text(encoding="utf-8"))
    finally:
        for p, lf in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
            lf.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--policies", nargs="*", default=POLICIES)
    ap.add_argument("--scenarios", nargs="*", default=SCENARIOS)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "r3_revocation")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "results.jsonl").exists():
        raise SystemExit(f"refusing to overwrite {out}/results.jsonl")
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for sc in a.scenarios:
        for po in a.policies:
            for rep in range(1, a.reps + 1):
                s = one(po, sc, rep, out)
                rows.append(s)
                print(json.dumps({k: s.get(k) for k in ("run_id", "legit_allowed", "legit_attempts", "post_rev_allowed",
                                                        "post_rev_attempts", "payment_first_reject_ms",
                                                        "gate_probe_first_reject_ms", "outage_normal_blocked",
                                                        "outage_attempts", "harness_error")}), flush=True)
    (out / "results.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")
    agg = {}
    for sc in a.scenarios:
        for po in a.policies:
            rs = [r for r in rows if r.get("scenario") == sc and r.get("policy") == po and "harness_error" not in r]
            if not rs:
                continue
            g = lambda k: [r[k] for r in rs if r.get(k) is not None]  # noqa: E731
            sm = lambda k: sum(r.get(k) or 0 for r in rs)  # noqa: E731
            chk = [x for r in rs for x in r["status_check_ms"]]
            pay = [x for r in rs for x in r["allowed_payment_ms"]]
            agg[f"{sc}|{po}"] = {
                "runs": len(rs),
                "legit_allowed/attempts": f'{sm("legit_allowed")}/{sm("legit_attempts")}',
                "post_rev_allowed/attempts": f'{sm("post_rev_allowed")}/{sm("post_rev_attempts")}',
                "payment_first_reject_ms": g("payment_first_reject_ms"),
                "payment_last_violation_allowed_ms": g("payment_last_violation_allowed_ms"),
                "payment_reallowed_after_reject": [r.get("payment_reallowed_after_reject") for r in rs],
                "gate_probe_first_reject_ms": g("gate_probe_first_reject_ms"),
                "gate_probe_reallowed_after_reject": [r.get("gate_probe_reallowed_after_reject") for r in rs],
                "outage_normal_blocked/attempts": f'{sm("outage_normal_blocked")}/{sm("outage_attempts")}' if sc == "S5_status_outage" else None,
                "status_check_ms": {"median": round(statistics.median(chk), 3) if chk else None, "p95": pct(chk, 0.95)},
                "allowed_payment_ms": {"median": round(statistics.median(pay), 1) if pay else None, "p95": pct(pay, 0.95)},
                "gate_net_requests": [sum(r["gate_net_requests"].values()) for r in rs],
                "gate_net_bytes": [sum(r["gate_net_bytes"].values()) for r in rs],
                "by_relation": [r.get("by_relation") for r in rs] if sc == "S7_concurrent" else None,
            }
    meta = {"created": datetime.now().isoformat(timespec="seconds"),
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "llm_calls": 0, "cost_usd": 0.0, "aggregate": agg}
    (out / "meta.json").write_text(json.dumps(meta, indent=1, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
