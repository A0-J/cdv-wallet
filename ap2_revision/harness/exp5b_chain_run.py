"""Experiment 5b orchestrator (no LLM, $0): same trigger servers and port layout as r3v2_run.py.
Configurations: {R3a+S direct fetch + settlement gate, R3c TTL cache 0.5/1.0/2.0 s} x {revoke (EDR), suspend (EDS)}.
Output: results/exp5b_chain/ (refuses to overwrite).
Usage (from cdv-wallet/): C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/exp5b_chain_run.py --reps 3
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
CONFIGS = [(arm, ttl, ev) for arm, ttl in (("R3a+S", 1.0), ("R3c", 0.5), ("R3c", 1.0), ("R3c", 2.0))
           for ev in ("revoke", "suspend")]


def one(arm, ttl, ev, reps, out_root: Path):
    name = f"{arm}_ttl{ttl}_{ev}" if arm == "R3c" else f"{arm}_{ev}"
    run_dir = out_root / "runs" / name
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
        r = subprocess.run([sys.executable, str(HERE / "exp5b_chain_worker.py"), "--arm", arm, "--event", ev,
                            "--ttl", str(ttl), "--reps", str(reps), "--out", str(run_dir)], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=7200)
        (run_dir / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (run_dir / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        return {"config": name, "arm": arm, "ttl": ttl, "event": ev, "rc": r.returncode,
                "stderr_tail": r.stderr[-800:] if r.returncode else ""}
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
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "exp5b_chain")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "runs_index.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    idx = []
    for arm, ttl, ev in CONFIGS:
        r = one(arm, ttl, ev, a.reps, out)
        idx.append(r)
        print(json.dumps(r), flush=True)
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "reps": a.reps,
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "runs": idx}
    (out / "runs_index.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
