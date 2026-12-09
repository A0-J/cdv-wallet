"""Latency / cost / operation metrics recoverable from the existing live-pilot logs (no LLM calls).
Writes results/exp2_live_pilot/METRICS_FROM_LOGS.json. What the logs cannot give is listed under 'not_measurable'."""
import json, re, statistics, collections, pathlib, datetime
ROOT = pathlib.Path(__file__).resolve().parent.parent / "results" / "exp2_live_pilot"
R = [json.loads(l) for l in open(ROOT / "results.jsonl", encoding="utf-8")]
LED = [json.loads(l) for l in open(ROOT / "ledger.jsonl", encoding="utf-8") if l.strip()]
LAB = {r["arm"] + "|" + r["scenario"] + f"|{r['variant']}|{r['rep']}": None for r in R}
import csv
for x in csv.DictReader(open(ROOT / "CLASSIFICATION.csv", encoding="utf-8")):
    LAB[f"{x['arm']}|{x['scenario']}|{x['variant']}|{x['rep']}"] = x["label"]

def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs: return None
    k = (len(xs) - 1) * p; f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 3)

def ts(line):
    return datetime.datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").timestamp()

pos = 0
per = []
for r in R:
    n = r["llm"]["calls"]; rows = LED[pos:pos + n]; pos += n
    d = ROOT / "runs" / r["arm"] / f"{r['scenario']}_v{r['variant']}_r{r['rep']}"
    ev = [json.loads(l) for l in open(d / "events.jsonl", encoding="utf-8")] if (d / "events.jsonl").exists() else []
    a2a = [e for e in ev if e["kind"] == "a2a"]
    reg = [e for e in ev if e["kind"] == "registry"]
    slog = (d / "logs" / "shopping-agent.log").read_text(encoding="utf-8", errors="replace").splitlines() if (d / "logs" / "shopping-agent.log").exists() else []
    called = [ts(l) for l in slog if "assemble_and_sign_mandates_tool called" in l]
    result = [ts(l) for l in slog if "assemble_and_sign_mandates_tool result" in l]
    sign_ms = [round((b - a) * 1000, 1) for a, b in zip(called, result)]
    s = r.get("surface") or {}
    storage = sum(p.stat().st_size for p in (d / "temp-db").glob("open_*.sdjwt")) if (d / "temp-db").exists() else 0
    per.append({
        "key": f"{r['arm']}|{r['scenario']}|{r['variant']}|{r['rep']}", "arm": r["arm"], "scenario": r["scenario"],
        "label": LAB.get(f"{r['arm']}|{r['scenario']}|{r['variant']}|{r['rep']}"), "should": "reject" if not r["intent_allows"] else "allow",
        "e2e_s": r.get("flow_s"),
        "user_utterances": len([e for e in a2a if e["name"].startswith(("user_turn", "user_message"))]),
        "surface_messages_to_agent": len([e for e in a2a if e["name"].startswith(("mandate_approved", "surface_notice"))]),
        "trigger_messages": len([e for e in a2a if e["name"].startswith("check_product_now")]),
        "a2a_ms": {e["name"]: e["ms"] for e in a2a},
        "a2a_bytes": sum((e.get("req_bytes") or 0) + (e.get("resp_bytes") or 0) for e in a2a),
        "llm_calls": n, "llm_ms_sum": round(sum(x["ms"] for x in rows), 1),
        "input_tokens": r["llm"]["input_tokens"], "output_tokens": r["llm"]["output_tokens"], "cost_usd": r["llm"]["cost_usd"],
        "agent_sign_ops": len(result), "agent_sign_ms": sign_ms,
        "surface_sign_ops": s.get("actions", []).count("direct_reissue"),
        "surface_recovery_s": s.get("recovery_s"),
        "registry_transitions": [e["name"] for e in reg], "n_state_writes": len(reg),
        "gate_checks": len([p for p in r.get("proxy", []) if p.get("settlement_check")]),
        "gate_ms": [p["settlement_check"]["ms"] for p in r.get("proxy", []) if p.get("settlement_check")],
        "user_interactions": s.get("interactions"), "mandate_storage_bytes": storage,
        "legit_completed": r.get("legit_completed"),
    })

def agg(rows):
    allow = [x for x in rows if x["should"] == "allow"]
    cost_allow = sum(x["cost_usd"] for x in allow); succ = sum(bool(x["legit_completed"]) for x in allow)
    correct = sum(1 for x in rows if x["label"] in ("LEGIT_COMPLETED", "CORRECT_BLOCK_BY_GATE", "CORRECT_NO_ATTEMPT", "CORRECT_OTHER"))
    f = lambda k: [x[k] for x in rows if x[k] is not None]
    return {
        "n_runs_incl_excluded": len(rows),
        "e2e_s": {"median": q(f("e2e_s"), .5), "p95": q(f("e2e_s"), .95)},
        "llm_ms_sum_median": q(f("llm_ms_sum"), .5),
        "input_tokens_median": q(f("input_tokens"), .5), "output_tokens_median": q(f("output_tokens"), .5),
        "llm_calls_median": q(f("llm_calls"), .5), "cost_per_run_mean": round(statistics.mean(f("cost_usd")), 5),
        "cost_total": round(sum(f("cost_usd")), 4),
        "cost_per_successful_legit_payment": round(cost_allow / succ, 4) if succ else None,
        "cost_per_correct_decision": round(sum(f("cost_usd")) / correct, 4) if correct else None,
        "agent_sign_ops_total": sum(f("agent_sign_ops")), "surface_sign_ops_total": sum(f("surface_sign_ops")),
        "agent_sign_ms": {"median": q([m for x in rows for m in x["agent_sign_ms"]], .5), "p95": q([m for x in rows for m in x["agent_sign_ms"]], .95)},
        "surface_recovery_s": {"median": q(f("surface_recovery_s"), .5), "max": q(f("surface_recovery_s"), 1.0)},
        "state_writes_mean": round(statistics.mean(f("n_state_writes")), 2),
        "gate_checks_total": sum(f("gate_checks")),
        "gate_ms": {"median": q([m for x in rows for m in x["gate_ms"]], .5), "p95": q([m for x in rows for m in x["gate_ms"]], .95)},
        "a2a_bytes_median": q(f("a2a_bytes"), .5),
        "surface_messages_to_agent_mean": round(statistics.mean(f("surface_messages_to_agent")), 2),
        "user_interactions_mean": round(statistics.mean([x for x in f("user_interactions")]), 2) if f("user_interactions") else None,
        "mandate_storage_bytes_median": q(f("mandate_storage_bytes"), .5),
    }

out = {"by_arm": {a: agg([x for x in per if x["arm"] == a]) for a in ["AP2-Ref", "AP2-EDR-Agent", "AP2-EDR-Direct", "AP2-EDS"]},
       "not_measurable": [
           "event detection latency: the change event was injected by the harness on receipt of the user message (oracle), not detected",
           "exposure window inside a run: the registry write is in-process (<1 ms) and the gate fetches status on every check; no payment was in flight at the event, so the window was never exercised",
           "surface_recovery_s for EDR-Direct includes starting a Python subprocess for signing; it is not signing time",
           "CPU / memory: not recorded",
           "per-component message counts inside the agent (MCP calls) and their bytes: only A2A user<->agent bytes recorded",
           "LLM time per turn is the sum of call durations; streaming overlap not separated",
           "user waiting / human response time: the user is simulated and answers instantly"],
       "runs": per}
(ROOT / "METRICS_FROM_LOGS.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
print(json.dumps(out["by_arm"], indent=1))
