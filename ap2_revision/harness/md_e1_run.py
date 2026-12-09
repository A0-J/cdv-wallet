"""Message E1 orchestrator: fresh temp DB + the sample's trigger servers (processor on 8093), then md_e1_worker.
Usage (from cdv-wallet/): C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/md_e1_run.py
Output: results/message_e/e1/ (trials.jsonl, proxy_phases.jsonl, authority_state.json, cp_gate.jsonl, logs/)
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

SERVERS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8093}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--conds", default="C1,C2,C3,C4,C5,C6")
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_e" / "e1")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "run_meta.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    env = run_env(out)
    env["MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT"] = "8093"
    procs = []
    try:
        for role in SERVERS:
            lf = open(out / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in SERVERS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "md_e1_worker.py"), "--out", str(out), "--n", str(a.n),
                            "--conds", a.conds], env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=14400)
        (out / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (out / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        rc = r.returncode
    finally:
        for p, lf in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
            lf.close()
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "n": a.n, "conds": a.conds, "rc": rc,
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip()}
    (out / "run_meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(json.dumps(meta))


if __name__ == "__main__":
    main()
