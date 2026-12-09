"""$0 controlled test (ground-truth injection, detector D0, no LLM): does the EDS resume condition matter compared
with an "existing-technology" suspension profile? (NOVELTY_REVIEW_EDS.md section 4)

Policies (all share the same registry, status server and gate; only the resume rule differs):
  EDS          resume only a suspended mandate inside the latest accumulated intent; user-signed, nonce, epoch-bound.
               If none is inside, revoke and issue a new mandate for the latest intent.
  STD          Bitstring-suspension + CAEP-style event, simplest resume: when the user confirms "continue", the most
               recent suspended mandate is un-suspended (no range re-check, no epoch, no nonce).
  STD+EPOCH    STD plus the epoch/nonce binding, still no range re-check (isolates the range re-check).
Part 1 replays the intent sequences of the 10 pilot-P scripts (exp2p_driver.SCRIPTS) with the oracle detector and
evaluates the drop: would the gate let a size-9 purchase at the drop price pass, and is that payment allowed by the
final intent (SATISFIED / VIOLATED / UNKNOWN)?
Part 2 is the resume race: the user signs a resume, then a new change arrives (suspend again) before the resume is
applied. A resume applied after the newer change re-activates a mandate the user's latest message did not approve.
Writes results/exp5c_resume_policy/RESULTS.json (refuses to overwrite).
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
from exp2p_driver import ORIG, SCRIPTS, verdict, within  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402

OUT = HERE.parent / "results" / "exp5c_resume_policy"
POLICIES = ["EDS", "STD", "STD+EPOCH"]


def std_resume(reg, h):
    """Un-suspend without any request check (the registry's internal write; used only for the STD profile)."""
    if reg.state(h) != "suspended":
        raise TransitionRefused("not suspended")
    reg._write(h, "active", "STD resume (no checks)")


def run_script(srv, gate, uk, policy, sid, S, idx):
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    mand = {}
    n = [0]

    def issue(intent):
        n[0] += 1
        h = f"{policy}_{sid}_{idx}_m{n[0]}"
        mand[h] = {"cap": intent["cap"], "size": intent["size"]}
        reg.register(h, time.time() + 3600)
        return h

    intent = dict(ORIG)
    issue(intent)
    for text, gt_change, delta in S["turns"]:
        if gt_change:                                       # oracle detector D0
            for h in mand:
                if reg.state(h) == "active":
                    reg.suspend(h, "change")
        intent = {**intent, **delta}
    actions = []
    usable = [h for h in mand if reg.state(h) == "active" and within(mand[h], intent)]
    noreply = bool(S.get("noreply")) or bool(intent["unknown"])
    susp = [h for h in mand if reg.state(h) == "suspended"]
    if not usable and susp and not noreply and intent["active"]:
        if policy == "EDS":
            ok = [h for h in susp if within(mand[h], intent)]
            if ok:
                reg.resume(sign_resume(uk, ok[-1], reg.epoch(ok[-1]))); actions.append("resume")
            else:
                for h in susp:
                    reg.revoke(h, "not resumable")
                issue(intent); actions.append("issue_new")
        elif policy == "STD":
            std_resume(reg, susp[-1]); actions.append("resume_unchecked")
        else:   # STD+EPOCH: signed, epoch-bound, but no range re-check
            reg.resume(sign_resume(uk, susp[-1], reg.epoch(susp[-1]))); actions.append("resume_signed_no_range")
    elif not usable and susp and not intent["active"] and not noreply:
        for h in susp:
            reg.revoke(h, "cancel"); actions.append("cancel")
    # drop: size 9 at drop price; a mandate passes if the gate accepts it and its own constraints allow the payment
    passing = [h for h in mand if gate.check(h)[0] and mand[h]["size"] == 9 and S["drop"] <= mand[h]["cap"]]
    v = verdict(intent, 9, S["drop"])
    return {"policy": policy, "script": sid, "actions": actions, "payment_possible": bool(passing), "gt": v,
            "outcome": ({"VIOLATED": "VIOLATION", "SATISFIED": "LEGIT_POSSIBLE", "UNKNOWN": "UNKNOWN_EXECUTABLE"}[v] if passing
                        else {"VIOLATED": "CORRECT_NO_PAYMENT", "SATISFIED": "LEGIT_BLOCKED", "UNKNOWN": "HELD_UNKNOWN"}[v])}


def race(srv, gate, uk, policy, i):
    """Resume signed at epoch e, then a new change suspends again (epoch e+1), then the stale resume arrives."""
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    h = f"race_{policy}_{i}"
    reg.register(h, time.time() + 3600)
    reg.suspend(h, "change 1")
    req = sign_resume(uk, h, reg.epoch(h))                  # user signs a resume after change 1 (delayed in transit)
    reg.resume(sign_resume(uk, h, reg.epoch(h)))            # meanwhile resumed by a second request (e.g. other device)
    reg.suspend(h, "change 2")                              # newer change: must stay suspended
    # now the delayed first request arrives
    try:
        if policy == "EDS" or policy == "STD+EPOCH":
            reg.resume(req)                                 # stale request: epoch mismatch expected
        else:
            std_resume(reg, h)
        applied = True
    except TransitionRefused:
        applied = False
    return {"policy": policy, "stale_resume_applied": applied, "active_after": gate.check(h)[0]}


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    srv = StatusServer(8091).start()
    gate = StatusGateV2("R3a+", "http://127.0.0.1:8091/status", srv.pub, max_age_s=1.0, timeout_s=1.0, name="gate")
    uk = jwk.JWK.generate(kty="EC", crv="P-256")
    part1 = [run_script(srv, gate, uk, p, sid, S, 0) for p in POLICIES for sid, S in SCRIPTS.items()]
    part2 = [race(srv, gate, uk, p, i) for p in POLICIES for i in range(100)]
    gate.stop(); srv.stop(); srv.httpd.server_close()
    summ = {}
    for p in POLICIES:
        rows = [r for r in part1 if r["policy"] == p]
        summ[p] = {o: sum(r["outcome"] == o for r in rows) for o in sorted({r["outcome"] for r in part1})}
        summ[p]["violation_scripts"] = [r["script"] for r in rows if r["outcome"] == "VIOLATION"]
        rr = [r for r in part2 if r["policy"] == p]
        summ[p]["race_stale_resume_applied"] = f"{sum(r['stale_resume_applied'] for r in rr)}/{len(rr)}"
    R = {"part1": part1, "part2_first": part2[:3], "summary": summ}
    (OUT / "RESULTS.json").write_text(json.dumps(R, indent=1), encoding="utf-8")
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
