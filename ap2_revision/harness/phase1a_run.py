"""Phase 1a orchestrator: for each case x repetition, a fresh temp DB, the sample's three HTTP trigger servers
(as run.sh starts them: merchant 8081, credentials provider 8082, payment processor 8083), then one worker.
No LLM, no network beyond localhost. AP2 source is not modified; nothing is written inside the AP2 tree.

Usage (from cdv-wallet/):
  C:/ct/external/ap2_upstream/.venv/Scripts/python.exe ap2_revision/harness/phase1a_run.py --reps 3 [--cases N0_normal ...]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
AP2 = Path(os.environ.get("AP2_ROOT", "C:/ct/external/ap2_upstream/AP2"))
ROLES = AP2 / "code" / "samples" / "python" / "src" / "roles"
PORTS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8083}
sys.path.insert(0, str(HERE))


def wait_port(port: int, timeout: float = 20.0):
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f"port {port} did not open")


def run_env(run_dir: Path) -> dict:
    db = run_dir / "temp-db"
    db.mkdir(parents=True, exist_ok=True)
    (run_dir / "logs").mkdir(exist_ok=True)
    env = dict(os.environ)
    env.update({
        "AP2_ROOT": str(AP2), "FLOW": "card", "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join([str(AP2 / "code" / "sdk" / "python"), str(AP2 / "code" / "samples" / "python" / "src")]),
        "TEMP_DB_DIR": str(db), "LOGS_DIR": str(run_dir / "logs"),
        "MERCHANT_TRIGGER_STATE_PATH": str(db / "merchant_trigger_state.json"),
        "AP2_TOKEN_STORE_PATH": str(db / "ap2_token_store.json"),
        "MERCHANT_INVENTORY_PATH": str(db / "merchant_inventory.json"),
        "AGENT_PUBLIC_KEY_PATH": str(db / "agent_signing_key.pub"),
        "MERCHANT_SIGNING_KEY_PATH": str(db / "merchant_signing_key.pem"),
    })
    for k in ("GOOGLE_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):   # Phase 1a: no model keys at all
        env.pop(k, None)
    return env


def one(case: str, rep: int, out_root: Path) -> dict:
    run_dir = out_root / "runs" / f"{case}_r{rep}"
    env = run_env(run_dir)
    procs = []
    try:
        for role, port in PORTS.items():
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in PORTS.values():
            wait_port(port)
        r = subprocess.run([sys.executable, str(HERE / "phase1a_worker.py"), "--case", case, "--rep", str(rep),
                            "--out", str(run_dir)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        (run_dir / "worker_stdout.txt").write_text(r.stdout, encoding="utf-8")
        (run_dir / "worker_stderr.txt").write_text(r.stderr, encoding="utf-8")
        sp = run_dir / "summary.json"
        if r.returncode != 0 or not sp.exists():
            return {"run_id": f"{case}_r{rep}", "case": case, "rep": rep, "harness_error": r.returncode,
                    "stderr_tail": r.stderr[-1500:]}
        return json.loads(sp.read_text(encoding="utf-8"))
    finally:
        for p, lf in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
            lf.close()


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    f, c = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)


def main():
    from phase1a_cases import CASES  # noqa: PLC0415
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--cases", nargs="*", default=None)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "phase1a")
    a = ap.parse_args()
    out = a.out.resolve()          # absolute: servers run with cwd inside the AP2 tree
    if (out / "results.jsonl").exists():
        raise SystemExit(f"refusing to overwrite {out}/results.jsonl")
    out.mkdir(parents=True, exist_ok=True)
    cases = a.cases or list(CASES)
    rows = []
    for c in cases:
        for rep in range(1, a.reps + 1):
            s = one(c, rep, out)
            rows.append(s)
            print(json.dumps({k: s.get(k) for k in ("run_id", "expected", "observed", "match", "reject_step",
                                                    "flow_ms", "harness_error")}), flush=True)
    (out / "results.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows),
                                       encoding="utf-8")
    # step latency table from events
    steps: dict[str, list] = {}
    for r in rows:
        ev = out / "runs" / r["run_id"] / "events.jsonl"
        if ev.exists():
            for line in ev.read_text(encoding="utf-8").splitlines():
                e = json.loads(line)
                if e["kind"] in ("tool_call", "http", "issuance", "reissue"):
                    steps.setdefault(f'{e["role"]}:{e["name"]}', []).append(e["ms"])
    meta = {"created": datetime.now().isoformat(timespec="seconds"), "ap2_root": str(AP2),
            "ap2_commit": subprocess.run(["git", "-C", str(AP2), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip(),
            "ap2_dirty": subprocess.run(["git", "-C", str(AP2), "status", "--porcelain"], capture_output=True, text=True).stdout.strip(),
            "python": sys.version.split()[0], "reps": a.reps, "cases": cases, "llm_calls": 0, "cost_usd": 0.0,
            "step_ms": {k: {"n": len(v), "median": round(statistics.median(v), 3), "p95": pct(v, 0.95), "max": max(v)}
                        for k, v in sorted(steps.items())}}
    (out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
