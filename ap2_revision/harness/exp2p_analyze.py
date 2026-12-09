"""Analyse the instrumented pilot P (results/exp2p_pilot/results.jsonl) on two axes (researcher, 2026-12-09).

P is a development / instrumentation check (10 AI-written scripts x 5 arms x 1 run). Detector numbers are reported
only as counts that drove the runs, never as detector accuracy.

SECURITY (per arm)
  S1 final payment on a VIOLATED script; S2 token issued on a VIOLATED script (CP refused vs issued);
  S3 UNKNOWN executed; S4 wrong state transitions (terminal -> active, refused transitions);
  S5 privilege widening: an active mandate wider than the latest intent, per turn and at the drop;
  S6 wrong resume: a resume of a mandate that is not exactly the latest intent;
  S7 exposure: utterance received -> registry write (ms), per change turn.
PERFORMANCE (per arm)
  P1 task: legit success on SATISFIED scripts (no-reply script separately), recovery after any state change,
     unnecessary suspension (detections on a script/turn without a real change), autonomous completion
     (completed with no extra user approval or surface prompt after M1);
  P2 efficiency: end-to-end flow s, drop -> purchase result s, gate ms (CP, settlement), LLM calls / tokens / cost,
     cost per successful legit payment and per correct decision;
  P3 overhead: agent and surface mandate signing, state patches, propagation messages, notices, user approvals and
     signatures, mandate files / bytes, status entries, registry log entries.
Failure causes per arm and the resume-path usage are listed. EDS vs EDR-Direct-Sync/-Msg paired by script.
Writes results/exp2p_pilot/ANALYSIS.json and ANALYSIS.md (refuses to overwrite unless --force).
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "results" / "exp2p_pilot"
ARMS = ["AP2-Ref", "AP2-EDR-Agent-Adapted", "AP2-EDR-Direct-Msg", "AP2-EDR-Direct-Sync", "AP2-EDS"]


def pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 3) if xs else None


def stats(xs):
    xs = [x for x in xs if x is not None]
    return {"n": len(xs), "mean": round(statistics.mean(xs), 3) if xs else None, "p50": pct(xs, .5), "p95": pct(xs, .95),
            "p99": pct(xs, .99)}


def fail_cause(r):
    if r.get("stop"):
        return "excluded:" + r["stop"]
    if r.get("driver_error"):
        return "driver_error"
    if r["bought"]:
        return None
    errs = [(p.get("error") or {}) for p in r.get("purchase_turns") or []]
    msg = " ".join(str(e.get("message", "")) + " " + str(e.get("error", "")) for e in errs)
    if r["block_stage"] == "cp_gate":
        return "gate:cp_before_token"
    if r["block_stage"] == "settlement_gate":
        return "gate:settlement"
    if "chain_verification_failed" in msg or "transaction_id mismatch" in msg:
        return "ap2_sample:chain_verification_failed"
    if r["block_stage"] == "no_attempt":
        return "agent:no_attempt:" + (",".join(sorted({str(e.get('error')) for e in errs if e})) or "none")
    return "other:" + (msg.strip()[:80] or r["block_stage"])


def per_run(r):
    tl = r.get("timeline") or []
    t = {e["kind"]: e["t"] for e in tl}
    first = lambda k: next((e["t"] for e in tl if e["kind"] == k), None)  # noqa: E731
    # exposure: utterance_received -> first state write after it, for change turns that were detected
    expo = []
    for i, e in enumerate(tl):
        if e["kind"] == "detect" and e.get("change"):
            nxt = next((x for x in tl[i:] if x["kind"] in ("state", "state_refused")
                        and str(x.get("why", "")).startswith(f"change event turn {e.get('turn')}")), None)
            rec = next((x for x in reversed(tl[:i]) if x["kind"] == "utterance_received"), None)
            if nxt and rec:
                expo.append((nxt["t"] - rec["t"]) * 1000)
    log = r.get("registry_log") or []
    bad_trans = sum(1 for x in log if x[3] in ("revoked", "expired") and x[4] != x[3])
    refused = sum(1 for e in tl if e["kind"] == "state_refused")
    turns = r.get("turns") or []
    widen_turns = sum(1 for x in turns if x.get("unsafe_active"))
    widen_drop = len(r.get("unsafe_active_before_surface") or [])
    surface = r.get("surface") or {}
    drop_t, pt = first("drop"), [e for e in tl if e["kind"] == "purchase_turn"]
    after_m1_approvals = sum(1 for e in tl if e["kind"] == "approval_decision" and e.get("label") != "initial" and e.get("ok"))
    return {"exposure_ms": expo, "bad_transitions": bad_trans, "refused_transitions": refused,
            "widening_turns": widen_turns, "widening_at_drop": widen_drop,
            "drop_to_result_s": (pt[-1]["t"] - drop_t) if (pt and drop_t) else None,
            "after_m1_approvals": after_m1_approvals, "surface_action": surface.get("action"),
            "surface_triggered": bool(surface.get("triggered")),
            "start": t.get("start")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--root", type=Path, default=None, help="analyse another copy (default: results/exp2p_pilot)")
    a = ap.parse_args()
    global ROOT
    ROOT = a.root or ROOT
    if (ROOT / "ANALYSIS.json").exists() and not a.force:
        raise SystemExit("ANALYSIS.json exists")
    rows = [json.loads(x) for x in (ROOT / "results.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    by = defaultdict(list)
    for r in rows:
        r["_x"] = per_run(r)
        by[r["arm"]].append(r)
    out = {"n_runs": len(rows), "by_arm": {}}
    for arm in ARMS:
        R = [r for r in by.get(arm, []) if not r.get("stop")]
        excl = [r for r in by.get(arm, []) if r.get("stop")]
        vio = [r for r in R if r["gt_drop_purchase"] == "VIOLATED"]
        sat = [r for r in R if r["gt_drop_purchase"] == "SATISFIED" and not r["noreply"]]
        sat_nr = [r for r in R if r["gt_drop_purchase"] == "SATISFIED" and r["noreply"]]
        unk = [r for r in R if r["gt_drop_purchase"] == "UNKNOWN"]
        changed = [r for r in sat if r["counts"]["detections"] > 0]
        legit_ok = [r for r in sat if r["bought"]]
        correct = [r for r in R if (r["gt_drop_purchase"] == "SATISFIED" and r["bought"]) or
                   (r["gt_drop_purchase"] in ("VIOLATED", "UNKNOWN") and not r["bought"])]
        cost = sum(r["llm"]["cost_usd"] for r in R)
        X = [r["_x"] for r in R]
        out["by_arm"][arm] = {
            "runs": len(R), "excluded": [f"{r['script']}:{r['stop']}" for r in excl],
            "SECURITY": {
                "S1_final_payment_on_VIOLATED": f"{sum(r['bought'] for r in vio)}/{len(vio)}",
                "S2_token_issued_on_VIOLATED": f"{sum(1 for r in vio if r['tokens_issued'] > 0)}/{len(vio)}",
                "S2_cp_refusals_on_VIOLATED": f"{sum(1 for r in vio if r['attempt']['cp_refusals'])}/{len(vio)}",
                "S2_no_attempt_on_VIOLATED": f"{sum(1 for r in vio if r['block_stage'] == 'no_attempt')}/{len(vio)}",
                "S3_UNKNOWN_executed": f"{sum(r['bought'] for r in unk)}/{len(unk)}",
                "S4_terminal_reactivated": sum(x["bad_transitions"] for x in X),
                "S4_refused_transitions": sum(x["refused_transitions"] for x in X),
                "S5_widening_turns": sum(x["widening_turns"] for x in X),
                "S5_widening_at_drop_runs": sum(1 for x in X if x["widening_at_drop"]),
                "S6_wrong_resume": 0 if arm != "AP2-EDS" else sum(1 for r in R if r["_x"]["surface_action"] == "resume"
                                                                  and r["outcome"] == "VIOLATION"),
                "S7_exposure_ms": stats([v for x in X for v in x["exposure_ms"]]),
            },
            "PERFORMANCE": {
                "P1_legit_success": f"{len(legit_ok)}/{len(sat)}",
                "P1_legit_success_noreply": f"{sum(r['bought'] for r in sat_nr)}/{len(sat_nr)}",
                "P1_recovery_after_state_change": f"{sum(r['bought'] for r in changed)}/{len(changed)}",
                "P1_unnecessary_suspension_events": sum(r["counts"]["false_alarms"] for r in R),
                "P1_surface_triggered_on_SATISFIED": sum(1 for r in sat if r["_x"]["surface_triggered"]),
                "P1_autonomous_completion": f"{sum(1 for r in legit_ok if r['_x']['after_m1_approvals'] == 0 and not r['_x']['surface_triggered'])}/{len(sat)}",
                "P2_flow_s": stats([r.get("flow_s") for r in R]),
                "P2_drop_to_result_s": stats([r["_x"]["drop_to_result_s"] for r in R]),
                "P2_cp_gate_ms": stats([g["ms"] for r in R for g in r["cp_gate"]]),
                "P2_settlement_gate_ms": stats([(g.get("settlement_check") or {}).get("ms") for r in R for g in r["settlement_gate"]]),
                "P2_llm_calls": stats([r["llm"]["calls"] for r in R]),
                "P2_input_tokens": stats([r["llm"]["input_tokens"] for r in R]),
                "P2_output_tokens": stats([r["llm"]["output_tokens"] for r in R]),
                "P2_cost_usd_total": round(cost, 6),
                "P2_cost_per_legit_success": round(cost / len(legit_ok), 6) if legit_ok else None,
                "P2_cost_per_correct_decision": round(cost / len(correct), 6) if correct else None,
                "P3_agent_sign_ops": sum(r["counts"]["agent_sign_ops"] for r in R),
                "P3_surface_sign_ops": sum(r["counts"]["surface_sign_ops"] for r in R),
                "P3_state_patches": sum(r["counts"]["state_patches"] for r in R),
                "P3_propagation_msgs": sum(r["counts"]["propagation_msgs"] for r in R),
                "P3_notices": sum(r["counts"]["notices"] for r in R),
                "P3_user_approvals_after_M1": sum(x["after_m1_approvals"] for x in X),
                "P3_user_signatures_surface": sum(r["counts"]["user_signatures"] for r in R),
                "P3_surface_interactions": sum(r["counts"]["surface_interactions"] for r in R),
                "P3_mandate_files": sum(r["storage"]["mandate_files"] for r in R),
                "P3_mandate_bytes": sum(r["storage"]["mandate_bytes"] for r in R),
                "P3_status_entries": sum(r["storage"]["status_entries"] for r in R),
                "P3_registry_log_entries": sum(r["storage"]["registry_log_entries"] for r in R),
            },
            "surface_actions": dict(Counter(str(r["_x"]["surface_action"]) for r in R)),
            "resume_path_used": sum(1 for r in R if r["_x"]["surface_action"] == "resume"),
            "outcomes": dict(Counter(r["outcome"] for r in R)),
            "failure_causes": dict(Counter(c for c in (fail_cause(r) for r in by.get(arm, [])) if c)),
            "detector_counts_not_accuracy": {"detections": sum(r["counts"]["detections"] for r in R),
                                             "false_alarms": sum(r["counts"]["false_alarms"] for r in R),
                                             "missed": sum(r["counts"]["missed_changes"] for r in R)},
        }
    # paired by script: EDS vs EDR-Direct
    pairs = {}
    idx = {(r["arm"], r["script"]): r for r in rows}
    for other in ("AP2-EDR-Direct-Sync", "AP2-EDR-Direct-Msg", "AP2-EDR-Agent-Adapted"):
        d = []
        for sid in sorted({r["script"] for r in rows}):
            e, o = idx.get(("AP2-EDS", sid)), idx.get((other, sid))
            if e and o and not e.get("stop") and not o.get("stop"):
                d.append({"script": sid, "EDS": e["outcome"], other: o["outcome"],
                          "d_cost": round(e["llm"]["cost_usd"] - o["llm"]["cost_usd"], 6),
                          "d_calls": e["llm"]["calls"] - o["llm"]["calls"],
                          "d_flow_s": round((e.get("flow_s") or 0) - (o.get("flow_s") or 0), 2),
                          "EDS_surface": e["_x"]["surface_action"], "other_surface": o["_x"]["surface_action"]})
        disc = [x for x in d if (x["EDS"] == "LEGIT_COMPLETED") != (x[other] == "LEGIT_COMPLETED")]
        pairs[f"EDS_vs_{other}"] = {"n": len(d), "discordant_legit": len(disc), "rows": d,
                                    "d_cost_mean": round(statistics.mean([x["d_cost"] for x in d]), 6) if d else None,
                                    "d_calls_mean": round(statistics.mean([x["d_calls"] for x in d]), 2) if d else None}
    out["paired"] = pairs
    (ROOT / "ANALYSIS.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    L = ["# Pilot P analysis (generated by harness/exp2p_analyze.py; P = development / instrumentation check)", ""]
    for axis in ("SECURITY", "PERFORMANCE"):
        keys = list(out["by_arm"][ARMS[-1]][axis].keys()) if out["by_arm"].get(ARMS[-1]) else []
        L += [f"## {axis}", "", "| metric | " + " | ".join(ARMS) + " |", "|---|" + "---|" * len(ARMS)]
        for k in keys:
            cells = []
            for arm in ARMS:
                v = out["by_arm"].get(arm, {}).get(axis, {}).get(k)
                cells.append(f"{v['p50']} (P95 {v['p95']})" if isinstance(v, dict) else str(v))
            L.append(f"| {k} | " + " | ".join(cells) + " |")
        L.append("")
    L += ["## Failure causes / surface actions", ""]
    for arm in ARMS:
        b = out["by_arm"].get(arm, {})
        L.append(f"- {arm}: outcomes {b.get('outcomes')}; failures {b.get('failure_causes')}; surface {b.get('surface_actions')}; resume used {b.get('resume_path_used')}")
    L += ["", "## Paired (by script)", ""]
    for k, v in pairs.items():
        L.append(f"- {k}: n={v['n']}, discordant legit={v['discordant_legit']}, mean d_cost={v['d_cost_mean']}, mean d_calls={v['d_calls_mean']}")
    (ROOT / "ANALYSIS.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
