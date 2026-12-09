"""Message E3: launcher for LiveRun without importing AP2 code in the parent.

AP2's mandate_tools (and phase1a_worker) fix TEMP_DB_DIR and other paths from the environment at import time, so every
run executes `live_run.py` in a FRESH child process whose environment is run_env(run_dir) (fresh temp-db, logs, keys).
The parent only starts the child, waits, re-checks residual processes / ports after the child exited, and reads the
child's run_result.json.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUTH_PORT, PROXY_PORT, AGENT_PORT = 8490, 8083, 8080
TRIGGER_PORTS = [8081, 8082, 8093]
ALL_PORTS = [AGENT_PORT, *TRIGGER_PORTS, PROXY_PORT, AUTH_PORT]
PROC_MARKERS = ("trigger_server.py", "launch_agent_v2.py", "run_server.py", "md_e1_proxy_proc.py", "live_run.py",
                "\\roles\\merchant_agent_mcp", "\\roles\\credentials_provider_mcp")


def port_open(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def port_bindable(port):
    """True if a listener could bind the port now (catches an occupant whose accept backlog is full)."""
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def port_busy(port):
    return port_open(port) or not port_bindable(port)


def wait_ports_free(ports, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        busy = [p for p in ports if port_busy(p)]
        if not busy:
            return []
        time.sleep(0.5)
    return [p for p in ports if port_busy(p)]


def residual_processes(exclude=()):
    """Python processes of this experiment still alive (matched by command line) via CIM (no psutil in the venv)."""
    ps = ("Get-CimInstance Win32_Process -Filter \"Name like 'python%'\" | "
          "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60)
    try:
        rows = json.loads(r.stdout or "[]")
    except json.JSONDecodeError:
        return [{"error": "cim_parse", "raw": (r.stdout or "")[:200]}]
    rows = rows if isinstance(rows, list) else [rows]
    skip = {os.getpid(), os.getppid(), *exclude}   # getppid: the Windows venv launcher of this same process
    return [x for x in rows if x.get("ProcessId") not in skip and any(m in (x.get("CommandLine") or "") for m in PROC_MARKERS)]


def run_dir_of(out_root: Path, arm, sid, U, fault):
    return out_root / "runs" / f"{arm}__{sid}__{U}__{fault}"


def run_live_subprocess(arm, sid, U, out_root: Path, fault="none", agent="deterministic", inject_error=None,
                        ledger=None, budget_usd=None, model_id="gpt-6-luna", port_wait=60, timeout=1800):
    sys.path.insert(0, str(HERE))
    from phase1a_run import run_env  # noqa: PLC0415  (no AP2 import; only builds the environment)
    rd = run_dir_of(out_root, arm, sid, U, fault)
    env = run_env(rd)
    if agent == "llm" and os.environ.get("OPENAI_API_KEY"):
        env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]       # run_env removes model keys; llm mode only
    if agent == "llm" and os.environ.get("EXP_LIVE_APPROVED"):
        env["EXP_LIVE_APPROVED"] = os.environ["EXP_LIVE_APPROVED"]
    args = [sys.executable, str(HERE / "live_run.py"), "--arm", arm, "--sid", sid, "--U", U, "--out-root", str(out_root),
            "--fault", fault, "--agent", agent, "--model-id", model_id, "--port-wait", str(port_wait)]
    if inject_error:
        args += ["--inject-error", inject_error]
    if ledger:
        args += ["--ledger", str(ledger), "--budget-usd", str(budget_usd)]
    t0 = time.time()
    try:
        p = subprocess.run(args, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        rc, so, se = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        rc, so, se = "timeout", str(e.stdout or ""), str(e.stderr or "")
    rd.mkdir(parents=True, exist_ok=True)
    (rd / "child_stdout.txt").write_text(so or "", encoding="utf-8")
    (rd / "child_stderr.txt").write_text(se or "", encoding="utf-8")
    rf = rd / "run_result.json"
    R = json.loads(rf.read_text(encoding="utf-8")) if rf.exists() else {"arm": arm, "script": sid, "U": U, "fault": fault,
                                                                          "error": f"no run_result (rc={rc})", "checks": {}}
    R["child_rc"], R["wall_s"] = rc, round(time.time() - t0, 1)
    busy = wait_ports_free(ALL_PORTS, timeout=60)
    R.setdefault("checks", {})["parent_ports_free_after"] = not busy
    R["checks"]["parent_residual_processes"] = residual_processes()
    return R
