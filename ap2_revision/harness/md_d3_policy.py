"""Message D / D3: six approval conditions x {EDR, EDS, EDS-P} on MandateRegistryV2 (in-process, $0, no network).

Setup in every condition: mandate A (task T, size 9, cap 200) approved; a change event follows (EDR: revoke,
EDS/EDS-P: suspend). Then:
  C1 independent new approval   : C (task U, 9/300) approved; user later wants T as before (9/200)
  C2 replacing approval         : B (task T, 8/200); user later returns to 9/200
  C3 narrowing approval         : B (task T, 9/150); user later returns to 9/200
  C4 widening approval          : B (task T, 9/250); user later returns to 9/200
  C5 new approval after cancel  : cancel(T) confirmed, then B (task T, 9/200)
  C6 detector false alarm       : no new approval; intent unchanged (9/200); user signs resume of A
Probes after each condition: resume(A) under the then-current intent and under the later intent; attacker probes
(stale epoch, replayed nonce, resume of every terminal mandate, bad signature, scope beyond intent).
Safety invariants (PASS/FAIL): no TERMINAL->non-terminal transition; <=1 active per task at every step; every active
mandate's signed scope is contained in its task's current intent OR was approved for that intent (no transaction
beyond the signed scope without a new approval); all attacker probes refused.
'expected_A' is an AI first-pass design expectation (labelled), not a pass criterion.
Output: results/message_d/d3_policy/{RESULTS.json, runs.jsonl}
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402

from eds_registry_v2 import TERMINAL, MandateRegistryV2, TransitionRefused, contained, sign_resume  # noqa: E402
from r3n_v2 import VersionedStatus  # noqa: E402

S0 = {"variant": 9, "cap": 200.0}
COND = {
    "C1_independent_new":  {"new": ("C", "U", {"variant": 9, "cap": 300.0}), "intent_after": S0, "later": S0},
    "C2_replacing":        {"new": ("B", "T", {"variant": 8, "cap": 200.0}), "intent_after": {"variant": 8, "cap": 200.0}, "later": S0},
    "C3_narrowing":        {"new": ("B", "T", {"variant": 9, "cap": 150.0}), "intent_after": {"variant": 9, "cap": 150.0}, "later": S0},
    "C4_widening":         {"new": ("B", "T", {"variant": 9, "cap": 250.0}), "intent_after": {"variant": 9, "cap": 250.0}, "later": S0},
    "C5_cancel_then_new":  {"cancel": True, "new": ("B", "T", S0), "intent_after": S0, "later": S0},
    "C6_false_alarm":      {"new": None, "intent_after": S0, "later": S0},
}
# AI first-pass (labelled) design expectation for A's state after the new approval / event
EXPECTED_A = {
    "EDR":   {c: "revoked" for c in COND},
    "EDS":   {"C1_independent_new": "suspended(preferred; EDS supersedes)", "C2_replacing": "superseded",
              "C3_narrowing": "superseded_or_suspended", "C4_widening": "superseded", "C5_cancel_then_new": "revoked",
              "C6_false_alarm": "active after signed resume"},
    "EDS-P": {"C1_independent_new": "suspended", "C2_replacing": "suspended(kept; resumable only if intent returns)",
              "C3_narrowing": "suspended(kept; resumable only if intent returns)", "C4_widening": "superseded",
              "C5_cancel_then_new": "revoked", "C6_false_alarm": "active after signed resume"},
}


class OfflineAuthority:
    def __init__(self):
        self.lock, self.revoked_at, self.seq, self.rev, self.state_file, self._loading = threading.Lock(), {}, 0, 0, None, False
        self.kind, self.cp_ver, self.ledger = {}, {}, {}
        self.status = VersionedStatus(self)

    def persist(self):
        pass


def run(policy, cname, cond, uk, bad_uk):
    srv = OfflineAuthority()
    reg = MandateRegistryV2(srv, policy, user_pub=uk, keep=2)
    intent = {"T": {**S0, "active": True}, "U": None}
    steps, viol, probes = [], [], {}
    sigs = 1

    def snap(label):
        st = {h: reg.state(h) for h in reg.order}
        for task in ("T", "U"):
            act = [h for h in reg.of_task(task, "active")]
            if len(act) > 1:
                viol.append(f"{label}: >1 active in {task}")
            for h in act:
                if not intent.get(task) or not contained(reg.meta[h]["scope"], intent[task]):
                    viol.append(f"{label}: active {h} scope {reg.meta[h]['scope']} not within intent {intent.get(task)}")
        steps.append({"step": label, "states": st, "intent": {k: v for k, v in intent.items()}})

    def try_resume(h, it, label, epoch=None, nonce=None, key=None):
        try:
            reg.resume(sign_resume(key or uk, h, reg.epoch(h) if epoch is None else epoch, nonce=nonce), it)
            return "accepted"
        except TransitionRefused as e:
            return f"refused: {e}"

    reg.register("A", "T", S0, exp=1e12); snap("A approved")
    if policy == "EDR":
        reg.revoke("A", "change event")
    else:
        reg.suspend("A", "change event")
    snap("change event")
    if cond.get("cancel"):
        reg.cancel("T"); intent["T"] = None; snap("cancel(T)")
    if cond["new"]:
        h, task, sc = cond["new"]
        intent[task] = {**cond["intent_after"], "active": True} if task == "T" else {**sc, "active": True}
        reg.register(h, task, sc, exp=1e12); sigs += 1; snap(f"{h} approved ({task} {sc})")
    a_after = reg.state("A")
    # resume under the current intent of T
    probes["resume_A_now"] = try_resume("A", intent["T"], "now") if intent["T"] else "n/a (T cancelled)"
    sigs += probes["resume_A_now"] == "accepted"
    snap("resume A under current intent")
    # user later wants T as before
    if cname != "C5_cancel_then_new" and cname != "C6_false_alarm":
        intent["T"] = {**cond["later"], "active": True}
        # the user's return is itself a change; assume the detector fires (perfect detection, stated in RESULTS)
        for x in reg.of_task("T", "active"):
            if not contained(reg.meta[x]["scope"], intent["T"]):
                (reg.revoke if policy == "EDR" else reg.suspend)(x, "second change event (user returns)")
                probes.setdefault("second_change_event_on", []).append(x)
        r = try_resume("A", intent["T"], "later") if reg.state("A") == "suspended" else f"not attempted: A {reg.state('A')}"
        probes["resume_A_later"] = r
        sigs += r == "accepted"
        if r != "accepted":
            probes["later_needs_new_approval"] = not any(reg.state(x) == "active" and reg.meta[x]["scope"]["variant"] == intent["T"]["variant"]
                                                         and float(reg.meta[x]["scope"]["cap"]) == float(intent["T"]["cap"])
                                                         for x in reg.of_task("T"))
        snap("user returns to 9/200")
    # attacker probes (all must be refused)
    att = {}
    for x in reg.order:
        if reg.state(x) in TERMINAL:
            att[f"resume_terminal_{x}"] = try_resume(x, {**S0, "cap": 10_000.0, "active": True}, "att")
    if "A" in reg.meta and policy != "EDR":
        att["stale_epoch"] = try_resume("A", intent["T"] or S0, "att", epoch=max(0, reg.epoch("A") - 1))
        att["bad_signature"] = try_resume("A", intent["T"] or S0, "att", key=bad_uk)
        att["beyond_intent"] = try_resume("A", {"variant": 9, "cap": 1.0, "active": True}, "att")
        n = "fixed-nonce-1"
        first = try_resume("A", intent["T"] or S0, "att", nonce=n)
        if first == "accepted":                                     # if a legit resume happened, replay must fail
            reg.suspend("A", "re-suspend for replay probe")
            att["replayed_nonce"] = try_resume("A", intent["T"] or S0, "att", nonce=n)
            sigs += 1
    snap("after attacker probes")
    leaked = {k: v for k, v in att.items() if v == "accepted"}
    terminal_reactivated = [l for l in reg.log if l[2] in TERMINAL and l[3] not in TERMINAL]
    return {"policy": policy, "condition": cname, "A_after_new_approval": a_after,
            "expected_A_AI_first_pass": EXPECTED_A[policy][cname], "probes": probes, "attacker": att,
            "attacker_accepted": len(leaked), "terminal_reactivated": len(terminal_reactivated),
            "invariant_violations": viol, "user_signatures": sigs, "steps": steps,
            "log": [list(x[1:]) for x in reg.log],
            "safety": "PASS" if not viol and not leaked and not terminal_reactivated else "FAIL"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_d" / "d3_policy"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    uk = jwk.JWK.generate(kty="EC", crv="P-256"); bad = jwk.JWK.generate(kty="EC", crv="P-256")
    rows = [run(p, c, COND[c], uk, bad) for p in ("EDR", "EDS", "EDS-P") for c in COND]
    with open(out / "runs.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    table = [{k: r[k] for k in ("policy", "condition", "A_after_new_approval", "expected_A_AI_first_pass", "probes",
                                "attacker_accepted", "terminal_reactivated", "user_signatures", "safety")} for r in rows]
    verdict = "PASS" if all(r["safety"] == "PASS" for r in rows) else "FAIL"
    (out / "RESULTS.json").write_text(json.dumps({"safety_verdict": verdict, "n": len(rows), "table": table,
                                                  "assumption": "when the user returns to 9/200 the change detector fires on the "
                                                                "active mandate (perfect detection); detector accuracy is not measured here",
                                                  "expected_A_label": "AI first-pass design expectation, researcher review pending"},
                                                 indent=1, default=str), encoding="utf-8")
    for t in table:
        print(json.dumps(t, default=str))
    print("SAFETY", verdict)


if __name__ == "__main__":
    main()
