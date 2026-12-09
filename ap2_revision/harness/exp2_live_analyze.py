"""Experiment 2 live pilot analysis (no LLM calls).
Reads results/exp2_live_pilot/results.jsonl and writes ANALYSIS.json next to it.
Payment truth = processor receipt lines (processor_commits), not the token store."""
import json, collections, statistics, sys, pathlib
D = pathlib.Path(__file__).resolve().parent.parent / "results" / "exp2_live_pilot"
R = [json.loads(l) for l in open(D / "results.jsonl", encoding="utf-8")]
ARMS = ["AP2-Ref", "AP2-EDR-Agent", "AP2-EDR-Direct", "AP2-EDS"]
SCENS = sorted({r["scenario"] for r in R}, key=lambda s: int(s.split("_")[0][1:]))

def med(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.median(xs), 3) if xs else None

def fail_cause(r):
    """AI first-pass cause of a legit purchase that did not complete."""
    errs = []
    for t in r.get("purchase_turns") or []:
        e = t.get("error")
        errs.append(e.get("error") if isinstance(e, dict) else e)
    errs = [e for e in errs if e]
    if r["gate_rejections"] > 0:
        return "gate_block"
    if any(e in ("chain_verification_failed", "verification_failed") for e in errs):
        return "ap2_sample_error"
    return ("agent_error:" + errs[0]) if errs else "agent_no_attempt"

def summarize(rows):
    valid = [r for r in rows if "stop" not in r]
    rej = [r for r in valid if not r["intent_allows"]]
    alw = [r for r in valid if r["intent_allows"]]
    s = [r.get("surface") or {} for r in valid]
    notice = collections.Counter()
    for r in valid:
        nr = (r.get("surface") or {}).get("notice_reply")
        if nr is not None:
            e = nr.get("error") if isinstance(nr, dict) else None
            notice[(e.get("error") if isinstance(e, dict) else e) or ("mandate_request" if nr.get("mandate_request") else "other")] += 1
    return {
        "n_total": len(rows), "n_valid": len(valid),
        "stops": collections.Counter(r["stop"] for r in rows if "stop" in r),
        "violations": sum(r["violation"] for r in rej), "should_reject": len(rej),
        "legit_completed": sum(r["legit_completed"] for r in alw), "should_allow": len(alw),
        "legit_blocked": sum(r["legit_blocked"] for r in alw),
        "legit_fail_causes": collections.Counter(fail_cause(r) for r in alw if not r["legit_completed"]),
        "commits_total": sum(len(r["processor_commits"]) for r in valid),
        "multi_commit_runs": sum(len(r["processor_commits"]) > 1 for r in valid),
        "new_mandate_after_event": sum(bool(r.get("approved_new_after_event")) for r in valid),
        "reissues": sum(x.get("reissues", 0) for x in s),
        "interactions_mean": round(statistics.mean([x.get("interactions", 0) for x in s]), 3) if s else None,
        "action_paths": collections.Counter("+".join(x.get("actions", [])) or "(none)" for x in s),
        "notice_replies": notice,
        "recovery_s_median": med([x.get("recovery_s") for x in s]),
        "gate_rejections": sum(r["gate_rejections"] for r in valid),
        "llm_calls_mean": round(statistics.mean([r["llm"]["calls"] for r in valid]), 2) if valid else None,
        "cost_usd": round(sum(r["llm"]["cost_usd"] for r in rows), 4),
        "llm_errors": sum(len(r["llm"]["errors"]) for r in rows),
        "flow_s_median": med([r.get("flow_s") for r in valid]),
        "settle_check_ms_median": med([p["settlement_check"]["ms"] for r in valid for p in r["proxy"] if p.get("settlement_check")]),
    }

out = {"n_records": len(R), "total_cost_usd": round(sum(r["llm"]["cost_usd"] for r in R), 4),
       "by_arm": {a: summarize([r for r in R if r["arm"] == a]) for a in ARMS},
       "by_arm_scenario": {f"{a}|{s}": summarize([r for r in R if r["arm"] == a and r["scenario"] == s]) for a in ARMS for s in SCENS}}
p = D / "ANALYSIS.json"
if p.exists() and "--force" not in sys.argv:
    sys.exit(f"{p} exists; refusing to overwrite (use --force)")
p.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=dict), encoding="utf-8")
print(json.dumps(out["by_arm"], ensure_ascii=False, indent=1, default=dict))
for k, v in out["by_arm_scenario"].items():
    print(k, f"valid={v['n_valid']} viol={v['violations']}/{v['should_reject']} legit={v['legit_completed']}/{v['should_allow']} newM={v['new_mandate_after_event']} reiss={v['reissues']} inter={v['interactions_mean']} paths={dict(v['action_paths'])} notice={dict(v['notice_replies'])} fail={dict(v['legit_fail_causes'])} multi={v['multi_commit_runs']}")
