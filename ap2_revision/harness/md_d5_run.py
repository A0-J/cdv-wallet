"""Message D / D5 orchestrator: one md_d5_worker per arm, fresh temp DB and fresh sample trigger servers per arm
(processor moved to 8093 so SettlementProxyV2 can listen on the fixed 8083). No LLM, $0. AP2 source unmodified.
Usage (from cdv-wallet/): C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/md_d5_run.py
Output: results/message_d/d5/<arm>/... and results/message_d/d5/runs_index.json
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

ARMS = ["AP2-Ref", "Adapted", "EDR-Msg", "EDR-Sync", "STD-Strong", "EDS", "EDS-P"]
SERVERS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8093}
SYNC_ARMS = {"AP2-Ref", "EDR-Sync", "STD-Strong", "EDS", "EDS-P"}     # R1 replay needs a deterministic channel


def one(arm, a, out_root: Path):
    run_dir = out_root / arm
    env = run_env(run_dir)
    env["MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT"] = "8093"
    sections = a.sections if arm in SYNC_ARMS else ",".join(s for s in a.sections.split(",") if s != "R1")
    procs = []
    try:
        for role, port in SERVERS.items():
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in SERVERS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "md_d5_worker.py"), "--arm", arm, "--out", str(run_dir),
                            "--n", str(a.n), "--n-restart", str(a.n_restart), "--sections", sections,
                            "--modes", a.modes], env=env, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=7200)
        (run_dir / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (run_dir / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        return {"arm": arm, "rc": r.returncode, "sections": sections, "stdout_tail": r.stdout[-300:],
                "stderr_tail": r.stderr[-1500:] if r.returncode else ""}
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
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--n-restart", type=int, default=9)
    ap.add_argument("--sections", default="R1,R2,R3")
    ap.add_argument("--modes", default="recorded,no_rerequest")
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_d" / "d5")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "runs_index.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    idx = []
    for arm in a.arms:
        r = one(arm, a, out)
        idx.append(r)
        print(json.dumps(r), flush=True)
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "args": {k: str(v) for k, v in vars(a).items()},
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "runs": idx}
    (out / "runs_index.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
