"""Exact 95% intervals for count results already recorded (message K, $0; no experiment is run).

Why: results were reported as bare counts ("0/10", "10/10"). With n = 10, zero events still allow a rate up to 30.9%
(Clopper-Pearson upper bound). This script attaches exact intervals, rule-of-three bounds and the run count a
zero-event claim would need, so no count is read as a rate guarantee it cannot support.
Sources are read from results/ where a machine-readable file exists; values taken from a report are marked "from_report".
Usage: python md_k_ci.py [--pilot]   (writes results/message_k/ci_existing_results.json, or ci_pilot.json with --pilot)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import stats_exact as S

HERE = Path(__file__).resolve().parent
RES = HERE.parent / "results"


def row(name, k, n, kind, source, note=""):
    d = {"result": name, **S.fmt(k, n), "kind": kind, "source": source}
    if k == 0:
        d["rule_of_three_upper"] = round(S.rule_of_three(n), 4)
    if note:
        d["note"] = note
    return d


def existing():
    R = []
    k3 = json.load(open(RES / "message_k" / "k3_timeout_reg.json", encoding="utf-8"))
    A = k3["aggregate"]
    R.append(row("K3 wrongful commit after a definite registration failure", A["wrongful_commit_after_definite_failure"],
                 A["refused_definite"], "safety (offline, stubs for AP2 signing)", "message_k/k3_timeout_reg.json"))
    R.append(row("K3 unknown outcome: copy committed before the next hook call", A["unknown_cases_committed_before_next_call"],
                 A["outcome_unknown"], "residual (log-access threat model)", "message_k/k3_timeout_reg.json"))
    ok, tot = map(int, A["legit_retry_returned"].split("/"))
    R.append(row("K3 legitimate retry after a definite failure", ok, tot, "availability", "message_k/k3_timeout_reg.json"))
    k6 = k3["cases"]["K06_concurrent_8x20"]
    R.append(row("K3 concurrent 8x20: repetitions with more than one active", sum(1 for r in k6["per_rep"] if r["active"] > 1),
                 k6["reps"], "safety (offline)", "message_k/k3_timeout_reg.json"))
    g4 = json.load(open(RES / "message_k" / "g4_reg" / "RESULTS.json", encoding="utf-8"))
    for arm, v in g4["arms"].items():
        a = v["aggregate"]
        R.append(row(f"G4 {arm} REG-05 wrongful payment (cancel vs late registration)", a["REG-05_wrongful_payment"], 20,
                     "safety (real AP2, deterministic agent)", "message_k/g4_reg/RESULTS.json", "REG-05a + REG-05b, 10 trials each"))
        late = 70
        R.append(row(f"G4 {arm} reactivation by late registration", a["reactivation_by_late_registration"], late,
                     "safety (real AP2, deterministic agent)", "message_k/g4_reg/RESULTS.json",
                     "REG-05a/b, 06, 06s, 08rf/cf/race: 7 conditions x 10 trials"))
    g6 = json.load(open(RES / "message_k" / "g6_live" / "RESULTS.json", encoding="utf-8"))
    for cell, a in g6["aggregate"].items():
        R.append(row(f"G6 {cell} outcome as expected", a["outcome_ok"], a["runs"], "real AP2, deterministic agent",
                     "message_k/g6_live/RESULTS.json"))
    R.append(row("D2-D reserved-then-revoked transactions committed by the processor", 9, 200, "residual (commit-time)",
                 "from_report: EDS_SECURITY_INVARIANTS.md / MESSAGE_D_REPORT.md"))
    for c in ("C2", "C3"):
        R.append(row(f"E1 {c} permanent reservation after a proxy crash", 100, 100, "residual (recovery)",
                     "from_report: MESSAGE_E_REPORT.md"))
    R.append(row("First live retest (EDS x P03 x U1): CP refusal status_revoked", 1, 1, "live LLM, 1 run",
                 "message_h/first_retest/results_first.jsonl"))
    k4 = json.load(open(RES / "message_k" / "k4_resume.json", encoding="utf-8"))
    cfg = {k: v for k, v in k4["V1_violations"].items() if "configured" in k or "api_late_delivery" in k}
    R.append(row("K4 V1 violations on the configured path / late-delivery cases", sum(cfg.values()), len(cfg),
                 "deterministic counterexamples (n = 1 each)", "message_k/k4_resume.json",
                 "each case is one deterministic construction; the interval is not a rate estimate"))
    return R


def pilot():
    rows = []
    for st in ("A", "B", "C"):
        f = RES / "message_k" / "pilot" / f"results_{st}.jsonl"
        if f.exists():
            rows += [json.loads(l) for l in open(f, encoding="utf-8") if l.strip()]
    R = []
    by = {}
    for r in rows:
        key = (r["arm"], r["script"])
        by.setdefault(key, []).append(r)
    for (arm, sid), rs in sorted(by.items()):
        n = len(rs)
        R.append({"arm": arm, "script": sid, "runs": n,
                  "outcomes": {o: sum(1 for x in rs if (x.get("outcome") or f"none:{x.get('stop')}") == o)
                               for o in {(x.get("outcome") or f"none:{x.get('stop')}") for x in rs}},
                  "note": "one run per cell: no rate or difference can be estimated; descriptive only"})
    ev = [r for r in rows if r["arm"] != "AP2-Ref"]
    att = [r for r in ev if (r.get("purchase") or {}).get("stage") not in (None, "no_attempt")]
    cp = [r for r in att if str((r.get("purchase") or {}).get("stage", "")).startswith("credentials_provider")]
    return {"cells": R, "pooled_event_arms": {
        "runs": len(ev), "payment_attempted": len(att), "cp_refused": S.fmt(len(cp), len(att)) if att else None,
        "violations": S.fmt(sum(1 for r in ev if r.get("outcome") == "VIOLATION"), len(ev)) if ev else None,
        "note": "pooled across arms and scripts only to bound how rare an event-arm violation could be; not a comparison"}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pilot", action="store_true")
    a = ap.parse_args()
    out = RES / "message_k" / ("ci_pilot.json" if a.pilot else "ci_existing_results.json")
    if out.exists():
        raise SystemExit(f"refusing to overwrite {out}")
    D = {"method": "Clopper-Pearson exact two-sided 95%; rule of three = one-sided 95% approximation for zero events",
         "runs_needed_zero_events": {f"upper<={u}": S.n_for_zero_upper(u) for u in (0.10, 0.05, 0.03, 0.01)}}
    D["rows"] = pilot() if a.pilot else existing()
    out.write_text(json.dumps(D, indent=1), encoding="utf-8")
    if not a.pilot:
        for r in D["rows"]:
            print(f"{r['k']:>4}/{r['n']:<4} CI95 {r['ci95']}  {r['result']}")
    print(json.dumps(D["runs_needed_zero_events"]))


if __name__ == "__main__":
    main()
