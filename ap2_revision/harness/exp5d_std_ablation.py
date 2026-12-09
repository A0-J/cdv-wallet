"""$0 controlled experiment (ground-truth injection, oracle detector D0, no LLM): STD comparison family and EDS
ablations, as requested by the researcher on 2026-12-09 (item 2). Supersedes the 3-policy exp5c (kept unchanged).

All policies share the same registry, signed status server and R3a+ gate; they differ only in the resume rule.
What is controlled so that no arm is handicapped:
  - Information shown to the user: DISPLAY arms show the full conditions of the resume target (cap, size, item) and
    the user decides on them. A "faithful" user accepts only if the target equals the latest intent (the same rule
    EDS applies by machine); an "inattentive" user accepts any "continue?" prompt. Both bounds are reported.
  - Approval policy: when a resume is declined or not allowed, every arm falls back to the same action (revoke the
    suspended mandates and issue a new one for the latest intent on the trusted surface).
  - Where the range check is evaluated: at request time (on the surface, when the user taps) -- the registry does not
    hold the intent. Epoch binding is what makes a request created for an older state fail after a newer change.

Policies:
  STD                    resume the latest suspended mandate on "continue"; no terms shown, no epoch, no nonce
  STD-DISPLAY            terms shown; user decides (faithful / inattentive bounds); no epoch, no nonce
  STD-DISPLAY+EPOCH      terms shown + signed, nonce, epoch-bound request
  EDS-no-range           EDS without the range re-check (signed, nonce, epoch) == STD+EPOCH with no display
  EDS-no-epoch           EDS range re-check by machine, signed request, but no epoch/nonce binding
  EDS                    full: machine range re-check (exact match), signed, nonce, epoch-bound
Scenarios: the 10 pilot-P intent sequences plus X1 (P08 partial retract with drop $175: M1 $200 is wider than $170)
and X2 (budget lowered to $150, drop $180, then a chat turn). Race R1: a resume request created (and range-checked)
under intent A arrives after a newer change (cancel); R2: the same request replayed twice.
Writes results/exp5d_std_ablation/RESULTS.json (refuses to overwrite).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402
from eds_registry import MandateRegistry, TransitionRefused, sign_resume  # noqa: E402
from exp2p_driver import ORIG, SCRIPTS, exact, verdict, within  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402

OUT = HERE.parent / "results" / "exp5d_std_ablation"
EXTRA = {
    "X1_partial_retract_175": dict(T=7, K=2, turns=SCRIPTS["P08_partial_retract"]["turns"], drop=175),
    "X2_budget_lower_chat": dict(T=5, K=1, turns=[("Let's lower the budget to $150.", True, {"cap": 150}),
                                                  ("Thanks!", False, {}), ("Talk soon.", False, {})], drop=180),
}
ALL = {**SCRIPTS, **EXTRA}
# (name, display, user, range_by_machine, epoch_bound)
POLICIES = [("STD", False, "inattentive", False, False),
            ("STD-DISPLAY(faithful)", True, "faithful", False, False),
            ("STD-DISPLAY(inattentive)", True, "inattentive", False, False),
            ("STD-DISPLAY+EPOCH(faithful)", True, "faithful", False, True),
            ("EDS-no-range", False, "inattentive", False, True),
            ("EDS-no-epoch", False, "inattentive", True, False),
            ("EDS", False, "inattentive", True, True)]


def unchecked_resume(reg, h):
    if reg.state(h) != "suspended":
        raise TransitionRefused("not suspended")
    reg._write(h, "active", "resume without epoch/nonce check")


def decide(pol, m, intent):
    """Is a resume of mandate m allowed/accepted at request time?"""
    _, display, user, by_machine, _ = pol
    if by_machine:
        return exact(m, intent)
    if display and user == "faithful":
        return exact(m, intent)                 # the user reads the terms and applies the same rule
    return True                                 # no check, or the user accepts without reading


def apply_resume(pol, reg, uk, h, req=None):
    if pol[4]:      # epoch-bound signed request
        reg.resume(req or sign_resume(uk, h, reg.epoch(h)))
    else:
        unchecked_resume(reg, h)


def run_script(srv, gate, uk, pol, sid, S):
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    mand, n = {}, [0]
    cost = {"user_prompts": 0, "user_signatures": 0, "surface_issues": 0, "resumes": 0}

    def issue(intent):
        n[0] += 1
        h = f"{pol[0]}_{sid}_m{n[0]}"
        mand[h] = {"cap": intent["cap"], "size": intent["size"]}
        reg.register(h, time.time() + 3600)
        return h

    intent = dict(ORIG)
    issue(intent)
    for _, gt_change, delta in S["turns"]:
        if gt_change:
            for h in mand:
                if reg.state(h) == "active":
                    reg.suspend(h, "change")
        intent = {**intent, **delta}
    susp = [h for h in mand if reg.state(h) == "suspended"]
    noreply = bool(S.get("noreply")) or bool(intent["unknown"])
    action = None
    if susp and not noreply:
        cost["user_prompts"] += 1
        if not intent["active"]:
            for h in susp:
                reg.revoke(h, "cancel")
            action = "cancel"
        else:
            target = susp[-1] if not pol[3] else next((h for h in reversed(susp) if exact(mand[h], intent)), None)
            if target and decide(pol, mand[target], intent):
                apply_resume(pol, reg, uk, target); cost["resumes"] += 1; cost["user_signatures"] += pol[4]
                action = "resume"
            else:
                for h in susp:
                    reg.revoke(h, "declined / not resumable")
                issue(intent); cost["surface_issues"] += 1; cost["user_signatures"] += 1
                action = "issue_new"
    passing = [h for h in mand if gate.check(h)[0] and mand[h]["size"] == 9 and S["drop"] <= mand[h]["cap"]]
    v = verdict(intent, 9, S["drop"])
    out = ({"VIOLATED": "VIOLATION", "SATISFIED": "LEGIT_POSSIBLE", "UNKNOWN": "UNKNOWN_EXECUTABLE"}[v] if passing
           else {"VIOLATED": "CORRECT_NO_PAYMENT", "SATISFIED": "LEGIT_BLOCKED", "UNKNOWN": "HELD_UNKNOWN"}[v])
    widened = [h for h in mand if reg.state(h) == "active" and not within(mand[h], intent)]
    return {"policy": pol[0], "script": sid, "action": action, "gt": v, "outcome": out, "active_wider_than_intent": len(widened), **cost}


def race(srv, gate, uk, pol, i):
    """R1: request created and range-checked under intent A (cap 200, resumable), delivered after a newer change
    (cancel). R2: an applied request replayed later after a new suspension."""
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    h = f"race_{pol[0]}_{i}"
    reg.register(h, time.time() + 3600)
    reg.suspend(h, "change 1 (false alarm)")
    assert decide(pol, {"cap": 200, "size": 9}, dict(ORIG))          # valid under intent A
    req = sign_resume(uk, h, reg.epoch(h)) if pol[4] else None
    # newer change arrives before the request: the mandate is re-suspended by another path (resumed elsewhere, then
    # suspended again for the cancel), so its epoch moves on.
    apply_resume(pol, reg, uk, h)                                       # resumed on another device
    reg.suspend(h, "change 2: cancel")
    try:
        apply_resume(pol, reg, uk, h, req)
        r1 = True
    except TransitionRefused:
        r1 = False
    r1_active = gate.check(h)[0]
    # R2 replay: suspend again and replay the same request bytes
    if reg.state(h) == "active":
        reg.suspend(h, "change 3")
    try:
        apply_resume(pol, reg, uk, h, req)
        r2 = True
    except TransitionRefused:
        r2 = False
    return {"policy": pol[0], "R1_stale_applied": r1, "R1_active_after_cancel": r1_active, "R2_replay_applied": r2}


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    srv = StatusServer(8091).start()
    gate = StatusGateV2("R3a+", "http://127.0.0.1:8091/status", srv.pub, max_age_s=1.0, timeout_s=1.0, name="gate")
    uk = jwk.JWK.generate(kty="EC", crv="P-256")
    p1 = [run_script(srv, gate, uk, pol, sid, S) for pol in POLICIES for sid, S in ALL.items()]
    p2 = [race(srv, gate, uk, pol, i) for pol in POLICIES for i in range(100)]
    gate.stop(); srv.stop(); srv.httpd.server_close()
    summ = {}
    for pol in POLICIES:
        rows = [r for r in p1 if r["policy"] == pol[0]]
        rr = [r for r in p2 if r["policy"] == pol[0]]
        summ[pol[0]] = {
            "violations": [r["script"] for r in rows if r["outcome"] == "VIOLATION"],
            "legit_blocked": [r["script"] for r in rows if r["outcome"] == "LEGIT_BLOCKED"],
            "legit_possible": sum(r["outcome"] == "LEGIT_POSSIBLE" for r in rows),
            "active_wider_than_intent_runs": sum(r["active_wider_than_intent"] > 0 for r in rows),
            "resumes": sum(r["resumes"] for r in rows), "surface_issues": sum(r["surface_issues"] for r in rows),
            "user_prompts": sum(r["user_prompts"] for r in rows), "user_signatures": sum(r["user_signatures"] for r in rows),
            "R1_stale_applied": f"{sum(r['R1_stale_applied'] for r in rr)}/{len(rr)}",
            "R1_active_after_cancel": f"{sum(r['R1_active_after_cancel'] for r in rr)}/{len(rr)}",
            "R2_replay_applied": f"{sum(r['R2_replay_applied'] for r in rr)}/{len(rr)}"}
    (OUT / "RESULTS.json").write_text(json.dumps({"policies": [list(p) for p in POLICIES], "part1": p1, "summary": summ},
                                                indent=1), encoding="utf-8")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
