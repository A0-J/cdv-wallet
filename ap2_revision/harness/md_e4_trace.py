"""Message E4: causal trace of the D5 R1 sync-fault differences (EDR-Sync 3/6 vs EDS 5/6 legit completions) from the
EXISTING D5 logs only (results/message_d/d5/<arm>/r1_runs.jsonl + cp_gate.jsonl). No new runs, $0.

Per (arm, fault, script) the chain:
  user change (ground truth per turn) -> mandate state changes (registry log) -> new mandate issued (surface/agent)
  -> mandate ID replaced? -> sync delivered / lost / delayed / reordered (transport events) -> ID the client presented
  at the CP (CP gate log: hash prefix within the purchase time window) -> CP decision -> final outcome.
Question: is every extra EDS completion explained by "EDS resumed (no new ID, nothing to sync) where EDR-Sync issued a
new ID whose sync failed and the CP then rejected the client's old ID"? If the logs cannot show a link it is reported
as UNDETERMINED, not as an advantage of EDS.
Output: results/message_e/e4/{TRACE.jsonl, RESULTS.json}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
D5 = HERE.parent / "results" / "message_d" / "d5"
OUT = HERE.parent / "results" / "message_e" / "e4"
ARMS = ["EDR-Sync", "EDS", "EDS-P", "STD-Strong"]


def load(arm):
    runs = [json.loads(l) for l in open(D5 / arm / "r1_runs.jsonl", encoding="utf-8")]
    cp = [json.loads(l) for l in open(D5 / arm / "cp_gate.jsonl", encoding="utf-8")]
    return runs, sorted(cp, key=lambda x: x["t"])


def chain(r, cp, t_next):
    full = {}
    for t, h, frm, to, why in r.get("registry_log") or []:
        full.setdefault(h[:16], h)
    short12 = {h[:12]: h for h in full.values()}
    p = r.get("purchase") or {}
    attempts = [p["first_attempt"], p] if p.get("first_attempt") else [p]
    t0 = min((a.get("t") for a in attempts if a.get("t")), default=None)
    cps = [x for x in cp if t0 and t0 - 0.01 <= x["t"] < min(t_next, t0 + 60)] if t0 else []
    initial = next((e["h"] for e in r["timeline"] if e["kind"] == "registered" and e["origin"] == "initial"), None)
    issued = [e for e in r["timeline"] if e["kind"] == "registered" and e["origin"] != "initial"]
    resumes = [e for e in r["timeline"] if e["kind"] == "resume"]
    return {
        "arm": r["arm"], "fault": r["fault"], "script": r["script"], "outcome": r["outcome"],
        "user_changes": [{"turn": t["turn"], "gt": {k: t["gt"].get(k) for k in ("active", "unknown", "variant", "cap")}}
                         for t in r.get("turns") or []],
        "state_changes": [(h[:12], frm, to, why) for _, h, frm, to, why in r.get("registry_log") or []],
        "new_mandates": [{"h": e["h"], "origin": e["origin"], "scope": {k: e["scope"].get(k) for k in ("variant", "cap")}} for e in issued],
        "surface_action": (r.get("surface") or {}).get("action"),
        "resumed": bool(resumes) or bool((r.get("surface") or {}).get("resumed")),
        "id_replaced": any(e["origin"] == "surface" for e in issued),
        "sync_events": r.get("transport_events") or [],
        "initial_id": initial,
        "cp_presented": [{"hash16": x["hash"], "which": ("initial" if initial and full.get(x["hash"], "")[:12] == initial
                                                          else "new" if x["hash"] in full else "unknown"),
                          "ok": x["ok"], "reason": (x.get("info") or {}).get("reason")} for x in cps],
        "purchase_stage": p.get("stage"), "purchase_reason": p.get("reason"),
        "first_attempt": ({k: p["first_attempt"].get(k) for k in ("stage", "reason")} if p.get("first_attempt") else None),
    }


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    rows = []
    for arm in ARMS:
        runs, cp = load(arm)
        starts = [min(e["t"] for e in r["timeline"]) if r["timeline"] else 0 for r in runs]
        for k, r in enumerate(runs):
            if r["agent_mode"] != "recorded":
                continue
            t_next = starts[k + 1] if k + 1 < len(runs) else float("inf")
            rows.append(chain(r, cp, t_next))
    with open(OUT / "TRACE.jsonl", "w", encoding="utf-8") as f:
        for x in rows:
            f.write(json.dumps(x, default=str) + "\n")
    idx = {(x["arm"], x["fault"], x["script"]): x for x in rows}
    diffs, verdict_rows = [], []
    for fault in ("loss", "reorder", "delay", "none"):
        for script in sorted({x["script"] for x in rows}):
            a, b = idx.get(("EDR-Sync", fault, script)), idx.get(("EDS", fault, script))
            if not a or not b or a["outcome"] == b["outcome"]:
                continue
            explained = (b["outcome"] == "LEGIT_COMPLETED" and a["outcome"] == "LEGIT_NOT_COMPLETED"
                         and b["resumed"] and not b["id_replaced"]
                         and a["id_replaced"] and any(e.get("fault") in ("loss", "reorder") for e in a["sync_events"])
                         and any(c["which"] == "initial" and not c["ok"] for c in a["cp_presented"])
                         and any(c["ok"] for c in b["cp_presented"]))
            diffs.append({"fault": fault, "script": script, "EDR-Sync": a["outcome"], "EDS": b["outcome"],
                          "EDS_resumed_no_new_id": b["resumed"] and not b["id_replaced"],
                          "EDR_new_id_sync_failed": a["id_replaced"] and any(e.get("fault") in ("loss", "reorder") for e in a["sync_events"]),
                          "EDR_cp_rejected_old_id": [c["reason"] for c in a["cp_presented"] if not c["ok"]],
                          "EDS_cp": [(c["which"], c["ok"]) for c in b["cp_presented"]],
                          "causal_chain_shown_in_logs": explained})
    # also: where EDS itself lost a completion under loss/reorder, what happened
    eds_losses = [{"fault": x["fault"], "script": x["script"], "id_replaced": x["id_replaced"], "resumed": x["resumed"],
                   "cp": [(c["which"], c["ok"], c["reason"]) for c in x["cp_presented"]]}
                  for x in rows if x["arm"] == "EDS" and x["outcome"] == "LEGIT_NOT_COMPLETED"]
    all_expl = bool(diffs) and all(d["causal_chain_shown_in_logs"] for d in diffs)
    R = {"source": "results/message_d/d5 (recorded mode; U2; same as no_rerequest under U2)",
         "differences_EDR-Sync_vs_EDS": diffs, "EDS_lost_completions": eds_losses,
         "verdict": ("SHOWN_IN_LOGS" if all_expl else "UNDETERMINED"),
         "scope_note": "deterministic replay of 10 dev scripts with recorded agent requests; harness-injected sync "
                       "faults; not live-agent behaviour and not a general advantage claim"}
    (OUT / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in R.items() if k != "scope_note"}, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
