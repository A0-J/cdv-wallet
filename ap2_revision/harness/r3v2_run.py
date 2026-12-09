"""R3 v2 orchestrator: one worker per arm, fresh temp DB per arm, the sample's trigger servers with the
payment processor moved to 8093 (its own MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT) so the settlement proxy can
listen on the fixed 8083. No LLM, $0. Results go to results/r3v2/ (results/r3_revocation is left untouched).
Usage (from cdv-wallet/): C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/r3v2_run.py --reps 3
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

ARMS = ["R0", "R3a", "R3a+", "R3a+S", "R3b", "R3c"]
SERVERS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8093}


def one(arm, reps, out_root: Path):
    run_dir = out_root / "runs" / arm
    env = run_env(run_dir)
    env["MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT"] = "8093"
    procs = []
    try:
        for role, port in SERVERS.items():
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in SERVERS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "r3v2_worker.py"), "--arm", arm, "--reps", str(reps),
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
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--arms", nargs="*", default=ARMS)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "r3v2")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "runs_index.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    idx = []
    for arm in a.arms:
        r = one(arm, a.reps, out)
        idx.append(r)
        print(json.dumps(r), flush=True)
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "reps": a.reps, "arms": a.arms,
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "runs": idx}
    (out / "runs_index.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
