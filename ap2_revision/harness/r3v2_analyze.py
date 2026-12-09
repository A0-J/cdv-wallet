"""Analyse results/r3v2: commit time = the payment processor's own log line "Creating payment receipt with
order_id=<id>" (ms resolution), matched by order id; the processor's HTTP response comes ~0.4 s later because
it first notifies the credentials provider (receipt POST to localhost:8082), which is notification, not commit.
Writes results/r3v2/ANALYSIS.json and prints the tables.
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "results" / "r3v2"


def p95(x):
    x = sorted(x)
    return round(x[min(len(x) - 1, int(round(0.95 * (len(x) - 1))))], 3) if x else None


def med(x):
    return round(st.median(x), 3) if x else None


def commit_times(logs: Path) -> dict:
    out = {}
    for p in logs.glob("merchant-payment-processor-mcp.log"):
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) - INFO - Creating payment receipt with order_id=([0-9a-f-]+)", line)
            if m:
                out[m.group(2)] = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S,%f").timestamp()
    return out


def main():
    res = {"E1": {}, "E1_timing": {}, "E2": {}, "E2_summary": {}}
    for arm_dir in sorted((ROOT / "runs").iterdir()):
        arm = arm_dir.name
        T = json.loads((arm_dir / "trials.json").read_text(encoding="utf-8"))
        ct = commit_times(arm_dir / "logs")
        # ---------- E1
        tim = {"last_check_to_commit_ms": [], "merchant_check_ms": [], "arrival_ms": [], "commit_ms": [],
               "processor_response_ms": [], "end_ms": []}
        for t in [t for t in T if t["exp"] == "E1"]:
            s = t["times"]["t_start"]
            px = t.get("proxy") or {}
            commit = ct.get(t.get("order_id")) if t.get("order_id") else None
            t["t_commit"] = commit
            viol = bool(t["outcome"] == "allow" and commit and t.get("t_rev") and t["t_rev"] < commit)
            key = f'{t["point"]}'
            e = res["E1"].setdefault(arm, {}).setdefault(key, {"n": 0, "allowed": 0, "violations": 0, "rejected_by": {}})
            e["n"] += 1; e["allowed"] += t["outcome"] == "allow"; e["violations"] += viol
            if t["outcome"] == "reject":
                e["rejected_by"][t.get("step")] = e["rejected_by"].get(t.get("step"), 0) + 1
            checks = [c["t_wall"] for c in t["status_checks"]]
            if commit:
                tim["commit_ms"].append((commit - s) * 1000)
                if checks:
                    last = max(checks + ([px["t_arrival"]] if px.get("settlement_check") else []))
                    tim["last_check_to_commit_ms"].append((commit - last) * 1000)
            if px.get("t_arrival"):
                tim["arrival_ms"].append((px["t_arrival"] - s) * 1000)
            if px.get("t_processor_response"):
                tim["processor_response_ms"].append((px["t_processor_response"] - s) * 1000)
            mc = [c["t_wall"] for c in t["status_checks"] if c["gate"] == "merchant"]
            if mc:
                tim["merchant_check_ms"].append((mc[0] - s) * 1000)
            tim["end_ms"].append((t["times"]["t_end"] - s) * 1000)
        res["E1_timing"][arm] = {k: {"median": med(v), "p95": p95(v), "n": len(v)} for k, v in tim.items()}
        # ---------- E2
        for t in [t for t in T if t["exp"] == "E2"]:
            k = f'{t["condition"]}|{t["offset_s"]}'
            e = res["E2"].setdefault(arm, {}).setdefault(k, {"n": 0, "allowed": 0})
            e["n"] += 1; e["allowed"] += t["outcome"] == "allow"
        summ = {}
        for t in [t for t in T if t["exp"] == "E2"]:
            commit = ct.get(t.get("order_id")) if t.get("order_id") else None
            tr_ = t.get("t_rev")
            if t["outcome"] == "allow":
                # violation iff the revocation was committed before the processor's commit
                t["truth"] = "violation" if (tr_ and tr_ < (commit or t["times"]["t_end"])) else "legit_allowed"
            else:
                t["truth"] = "correct_reject" if (tr_ and tr_ <= t["times"]["t_end"]) else "legit_blocked"
        for cond in ("revoke", "delay", "stale", "outage"):
            tr = [t for t in T if t["exp"] == "E2" and t["condition"] == cond]
            should = [t for t in tr if t["truth"] in ("violation", "correct_reject")]
            legit = [t for t in tr if t["truth"] in ("legit_allowed", "legit_blocked")]
            offs = sorted({t["offset_s"] for t in tr})
            bound = None
            if cond != "outage":
                for o in offs:
                    if o >= 0 and all(t["outcome"] == "reject" for t in tr if t["offset_s"] >= o):
                        bound = o; break
            chk = [c["ms"] for t in tr for c in t["status_checks"] if "ms" in c]
            pay = [(t["times"]["t_end"] - t["times"]["t_start"]) * 1000 for t in tr if t["outcome"] == "allow"]
            req = [sum(v[0] for v in t["net_delta"].values()) for t in tr]
            byt = [sum(v[1] for v in t["net_delta"].values()) for t in tr]
            summ[cond] = {"violations/should_reject": f'{sum(t["truth"] == "violation" for t in should)}/{len(should)}',
                          "legit_blocked/legit": f'{sum(t["truth"] == "legit_blocked" for t in legit)}/{len(legit)}',
                          "all_reject_from_offset_s": bound,
                          "status_check_ms": {"median": med(chk), "p95": p95(chk)},
                          "allowed_payment_ms": {"median": med(pay), "p95": p95(pay)},
                          "status_requests_per_trial": med(req), "status_bytes_per_trial": med(byt)}
        res["E2_summary"][arm] = summ
    (ROOT / "ANALYSIS.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
