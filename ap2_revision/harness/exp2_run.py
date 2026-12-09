"""Experiment 2 orchestrator: one exp2_worker per arm, fresh temp DB per arm, the sample's three trigger servers on
their default ports. Trace replay of results/phase2, no LLM, $0. Results go to results/exp2/ (never overwritten).
Usage (from cdv-wallet/): C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/exp2_run.py
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase1a_run import AP2, ROLES, run_env, wait_port  # noqa: E402

ARMS = ["B0_AP2", "B1_386", "B1o_386", "B2_latest", "B3_revoke", "B3_noreply", "P_reconfirm", "P_noreply"]
PHASE2 = HERE.parent / "results" / "phase2"
SERVERS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8083}


def one(arm, out_root: Path):
    run_dir = out_root / "runs" / arm
    env = run_env(run_dir)
    procs = []
    try:
        for role, port in SERVERS.items():
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in SERVERS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "exp2_worker.py"), "--arm", arm, "--phase2", str(PHASE2),
                            "--out", str(run_dir)], env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=7200)
        (run_dir / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (run_dir / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        return {"arm": arm, "rc": r.returncode, "stdout_tail": r.stdout[-300:], "stderr_tail": r.stderr[-800:] if r.returncode else ""}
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
    ap.add_argument("--arms", nargs="*", default=ARMS)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "exp2")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "runs_index.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    idx = []
    for arm in a.arms:
        r = one(arm, out)
        idx.append(r)
        print(json.dumps(r), flush=True)
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "arms": a.arms,
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "runs": idx}
    (out / "runs_index.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
