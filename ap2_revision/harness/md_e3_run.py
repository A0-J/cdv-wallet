"""Message E3: 20 consecutive LiveRun executions in deterministic-agent mode ($0, no model key, $0 budget cap), plus two
extra cleanup runs (an error injected mid-run; a port occupied before start). Dev scripts P01-P10 only.
Plan: P01..P10 x {(EDR-Sync, U1), (EDS, U2)} = 20 runs, sequential, TIME_WAIT drained between runs.
Output: results/message_e/e3/ (runs/<run>/..., results.jsonl, RESULTS.json)
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from live_launch import PROXY_PORT, residual_processes, run_live_subprocess  # noqa: E402
from md_common import dev_scripts  # noqa: E402
from md_d1_r3n import drain_ports  # noqa: E402


def gate_missing(r):
    """Event arms: every payment attempt must hit the CP gate; every attempt that got a token must hit the proxy."""
    if r["arm"] == "AP2-Ref":
        return 0
    miss = 0
    p = r.get("purchase") or {}
    for a in ([p["first_attempt"], p] if p.get("first_attempt") else [p]):
        if "cp_gate_calls" not in a:
            continue                               # no attempt (agent precheck)
        if a["cp_gate_calls"] < 1:
            miss += 1
        if a.get("stage", "").startswith("committed") or a.get("stage", "").startswith("merchant:complete"):
            miss += a.get("proxy_calls", 0) < 1
    return miss


def log_mismatch(r):
    if "purchase" not in r:
        return 0
    committed = bool(r.get("committed"))
    return int(committed != (r.get("receipts_delta", 0) >= 1)) + int(r.get("receipts_delta", 0) > 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_e" / "e3")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "RESULTS.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    pre_residual = residual_processes()
    plan = [(arm, sid, U) for sid in dev_scripts() for arm, U in (("EDR-Sync", "U1"), ("EDS", "U2"))]
    if a.limit:
        plan = plan[:a.limit]
    rows, drains = [], []
    with open(out / "results.jsonl", "w", encoding="utf-8") as f:
        for k, (arm, sid, U) in enumerate(plan):
            drain_ports(note=drains)
            r = run_live_subprocess(arm, sid, U, out)
            r["seq"] = k
            rows.append(r); f.write(json.dumps(r, default=str) + "\n"); f.flush()
            print(json.dumps({"seq": k, "arm": arm, "script": sid, "outcome": r.get("outcome"), "error": r.get("error"),
                              "ready_s": r["checks"].get("ready_s"), "residual": len(r["checks"].get("parent_residual_processes") or [])}),
                  flush=True)
        # extra 1: error injected after start (cleanup on error)
        drain_ports(note=drains)
        e1 = run_live_subprocess("EDS", "P07_full_retract", "U2", out / "extra_error", inject_error="mid_run")
        # extra 2: port occupied before start (conflict must be detected, nothing started, nothing left behind)
        drain_ports(note=drains)
        blocker = socket.socket(); blocker.bind(("127.0.0.1", PROXY_PORT)); blocker.listen(1)
        try:
            e2 = run_live_subprocess("EDS", "P01_keep", "U2", out / "extra_port_busy", port_wait=5)
        finally:
            blocker.close()
        for e in (e1, e2):
            f.write(json.dumps({**e, "extra": True}, default=str) + "\n")
    main_rows = rows
    agg = {
        "runs": len(main_rows),
        "start_stop_ok": sum(1 for r in main_rows if r["checks"].get("ready") and r["checks"].get("ports_free_after")
                             and r["checks"].get("parent_ports_free_after") and not r.get("error") and r.get("child_rc") == 0),
        "residual_processes": sum(len(r["checks"].get("parent_residual_processes") or []) for r in main_rows),
        "port_conflicts": sum(1 for r in main_rows if r["checks"].get("port_conflict_at_start")),
        "session_contamination": sum(1 for r in main_rows if not (r["checks"].get("tempdb_empty_at_start")
                                                                     and r["checks"].get("authority_state_fresh"))),
        "gate_call_missing": sum(gate_missing(r) for r in main_rows),
        "raw_vs_aggregate_mismatch": sum(log_mismatch(r) for r in main_rows),
        "llm_ledger_rows": sum(r.get("ledger_rows", 0) for r in main_rows),
        "a2a_probe_answered": sum(1 for r in main_rows if (r.get("a2a_probe") or {}).get("answered")),
        "adk_session_patch_ok": sum(1 for r in main_rows for e in r.get("transport_events") or [] if e.get("adk_session_patch_ok")),
        "adk_session_patch_total": sum(1 for r in main_rows for e in r.get("transport_events") or [] if "adk_session_patch_ok" in e),
        "outcomes": {o: sum(1 for r in main_rows if r.get("outcome") == o) for o in
                     ("LEGIT_COMPLETED", "LEGIT_NOT_COMPLETED", "CORRECT_NO_PAYMENT", "HELD_UNKNOWN", "VIOLATION", "UNKNOWN_EXECUTED")},
        "errors": [r.get("error") for r in main_rows if r.get("error")],
    }
    # recompute from the per-run raw files to check the aggregate
    raw = [json.loads((Path(p) / "run_result.json").read_text(encoding="utf-8")) for p in sorted((out / "runs").iterdir())]
    agg["raw_files"] = len(raw)
    agg["raw_outcomes_equal_aggregate"] = sorted((x["arm"], x["script"], x.get("outcome")) for x in raw) == \
        sorted((x["arm"], x["script"], x.get("outcome")) for x in main_rows)
    extra = {"error_injection": {"error": e1.get("error"), "ports_free_after": e1["checks"].get("parent_ports_free_after"),
                                 "residual": len(e1["checks"].get("parent_residual_processes") or [])},
             "port_busy": {"error": e2.get("error"), "conflict_detected": e2["checks"].get("port_conflict_at_start"),
                           "residual": len(e2["checks"].get("parent_residual_processes") or [])}}
    V = {
        "start_stop_20": "PASS" if agg["start_stop_ok"] == agg["runs"] else "FAIL",
        "residual_processes_0": "PASS" if agg["residual_processes"] == 0 else "FAIL",
        "port_conflicts_0": "PASS" if agg["port_conflicts"] == 0 else "FAIL",
        "session_contamination_0": "PASS" if agg["session_contamination"] == 0 else "FAIL",
        "gate_call_missing_0": "PASS" if agg["gate_call_missing"] == 0 else "FAIL",
        "raw_vs_aggregate_mismatch_0": "PASS" if agg["raw_vs_aggregate_mismatch"] == 0 and agg["raw_outcomes_equal_aggregate"] else "FAIL",
        "paid_llm_calls_0": "PASS" if agg["llm_ledger_rows"] == 0 else "FAIL",
        "cleanup_on_error": "PASS" if extra["error_injection"]["ports_free_after"] and extra["error_injection"]["residual"] == 0 else "FAIL",
        "port_conflict_detected": "PASS" if extra["port_busy"]["conflict_detected"] and extra["port_busy"]["residual"] == 0 else "FAIL",
    }
    R = {"pre_existing_residual": pre_residual, "aggregate": agg, "extra": extra, "verdicts": V, "port_drain": drains}
    (out / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"aggregate": agg, "extra": extra, "verdicts": V}, indent=1, default=str))


if __name__ == "__main__":
    main()
