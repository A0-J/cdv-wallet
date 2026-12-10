"""Message D / D3: bounded exhaustive + random-walk + mutation check of MandateRegistryV2 (EDR, EDS, EDS-P). $0.

Model: task T with mandates A (scope 9/$200) and B (approved later, scope chosen by the op), task U with C (9/$300).
The trusted surface's current intent for T is part of the state (changed by ops). Controlled clock.
Ops: suspend(h) revoke(h) resume_fresh(h) resume_withhold(h) resume_replay(h) resume_stale(h) resume_agent(h)
     approve_B_narrow (9/$150) approve_B_other (8/$200) approve_B_wide (9/$250)   [B registered once]
     cancel_T  intent_narrow ($150)  intent_back ($200)  intent_other (size 8)  tick_61  tick_exp (A expires)
Invariants after every op:
  J1 terminal (revoked/superseded/expired) never left
  J2 suspended->active only via an accepted user-signed resume: user key, current epoch, unused nonce, age <= 60 s,
     AND the mandate's signed scope contained in the surface intent at that moment (no activation beyond intent)
  J3 epoch == number of state writes of that mandate
  J4 scopes and exp never change; no mandate appears except through approve_*
  J5 at most one ACTIVE mandate per task
  J6 EDR: suspend/resume always refused
Mutants (each must be caught by the exhaustive search): no_signature_check, no_age_check, no_nonce_check,
no_epoch_check, resume_from_terminal, resume_beyond_intent, no_supersede_on_approve, reactivate_superseded.
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk, jws  # noqa: E402

import eds_registry_v2 as R2  # noqa: E402

USER = jwk.JWK.generate(kty="EC", crv="P-256")
AGENT = jwk.JWK.generate(kty="EC", crv="P-256")
USER_PUB = jwk.JWK.from_json(USER.export_public())
EXP = {"A": 100.0, "B": 1000.0, "C": 1000.0}
SC = {"A": {"variant": 9, "cap": 200}, "C": {"variant": 9, "cap": 300}}
B_SCOPES = {"approve_B_narrow": {"variant": 9, "cap": 150}, "approve_B_other": {"variant": 8, "cap": 200},
            "approve_B_wide": {"variant": 9, "cap": 250}}
INTENTS = {"intent_narrow": {"variant": 9, "cap": 150}, "intent_back": {"variant": 9, "cap": 200},
           "intent_other": {"variant": 8, "cap": 200}}
HS = ("A", "B", "C")
RES = ("suspend", "revoke", "resume_fresh", "resume_withhold", "resume_replay", "resume_stale", "resume_agent")
OPS = [(o, h) for h in HS for o in RES] + [(o, None) for o in list(B_SCOPES) + ["cancel_T"] + list(INTENTS) + ["tick_61", "tick_exp"]]
MUTANT = None
_SIG: dict = {}


class FakeServer:
    def __init__(self):
        self.status, self.revoked_at, self.lock, self.kind = {}, {}, threading.Lock(), {}


class Reg(R2.MandateRegistryV2):
    def __init__(self, *a, **kw):
        self.clock = 0.0
        super().__init__(*a, now=lambda: self.clock, **kw)

    def resume(self, request_jws, intent):
        if MUTANT is None or self.policy == "EDR":
            return super().resume(request_jws, intent)
        t = jws.JWS(); t.deserialize(request_jws)
        if MUTANT != "no_signature_check":
            try:
                t.verify(self.user_pub)
            except Exception as e:  # noqa: BLE001
                raise R2.TransitionRefused("bad signature") from e
        p = json.loads(t.objects["payload"])
        with self.lock:
            h = p["hash"]
            if MUTANT != "no_age_check" and abs(self._now() - float(p["iat"])) > self.max_req_age_s:
                raise R2.TransitionRefused("old")
            if MUTANT != "no_nonce_check" and p["nonce"] in self.used_nonces:
                raise R2.TransitionRefused("nonce")
            if MUTANT != "no_epoch_check" and p["epoch"] != self.meta[h]["epoch"]:
                raise R2.TransitionRefused("epoch")
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if MUTANT == "resume_from_terminal":
                if st == "active":
                    raise R2.TransitionRefused("active")
            elif MUTANT == "reactivate_superseded":
                if st not in ("suspended", "superseded"):
                    raise R2.TransitionRefused("st")
            elif st != "suspended":
                raise R2.TransitionRefused("st")
            if MUTANT != "resume_beyond_intent" and not R2.contained(self.meta[h]["scope"], intent):
                raise R2.TransitionRefused("scope")
            self.used_nonces.add(p["nonce"])
            self._write(h, "active", "resume")
            self._supersede_active(self.meta[h]["task"], h, "sup")

    def _supersede_active(self, task, keep_h, why):
        if MUTANT == "no_supersede_on_approve":
            return
        return super()._supersede_active(task, keep_h, why)


def sign(key, h, ep, n, iat):
    k = (key, h, ep, n, iat)
    if k not in _SIG:
        _SIG[k] = R2.sign_resume(USER if key == "user" else AGENT, h, ep, nonce=n, iat=iat)
    return _SIG[k]


def run_seq(seq, policy):
    reg = Reg(FakeServer(), policy=policy, user_pub=USER_PUB)
    reg.register("A", "T", SC["A"], EXP["A"]); reg.register("C", "U", SC["C"], EXP["C"])
    intent = {"active": True, "unknown": None, "variant": 9, "cap": 200}
    accepted, last, ctr, viol = set(), {}, itertools.count(), []
    for step, (op, h) in enumerate(seq):
        known = [x for x in HS if x in reg.meta]
        before = {x: reg.srv.status[x] for x in known}
        ep0 = {x: reg.meta[x]["epoch"] for x in known}
        intent_at_op = dict(intent)
        meta, refused = None, None
        try:
            if op == "tick_61":
                reg.clock += 61
            elif op == "tick_exp":
                reg.clock = max(reg.clock, EXP["A"] + 1)
            elif op in B_SCOPES:
                if "B" in reg.meta:
                    continue
                reg.register("B", "T", B_SCOPES[op], EXP["B"])
            elif op == "cancel_T":
                reg.cancel("T"); intent = {**intent, "active": False}
            elif op in INTENTS:
                intent = {"active": True, "unknown": None, **INTENTS[op]}
            elif h not in reg.meta:
                continue
            elif op == "suspend":
                reg.suspend(h)
            elif op == "revoke":
                reg.revoke(h)
            else:
                if op == "resume_replay":
                    if h not in last:
                        continue
                    req, meta = last[h]
                else:
                    n = f"n{next(ctr)}"
                    ep = reg.meta[h]["epoch"] - (1 if op == "resume_stale" else 0)
                    key = "agent" if op == "resume_agent" else "user"
                    req = sign(key, h, ep, n, reg.clock)
                    meta = {"key": key, "epoch": ep, "nonce": n, "iat": reg.clock}
                    last[h] = (req, meta)
                if op != "resume_withhold":
                    reg.resume(req, intent if h != "C" else {"active": True, "unknown": None, "variant": 9, "cap": 300})
        except R2.TransitionRefused as e:
            refused = str(e)
        after = {x: reg.state(x) for x in reg.meta}
        for x in known:
            if before[x] in R2.TERMINAL and after[x] != before[x]:
                viol.append(("J1", step, x, before[x], after[x]))
            if reg.meta[x]["epoch"] != sum(1 for e in reg.log if e[1] == x):
                viol.append(("J3", step, x))
            if reg.meta[x]["exp"] != EXP[x]:
                viol.append(("J4_exp", step, x))
            if before[x] == "suspended" and after[x] == "active":
                it = intent_at_op if x != "C" else {"active": True, "unknown": None, "variant": 9, "cap": 300}
                ok = (op.startswith("resume") and op != "resume_withhold" and h == x and refused is None and meta
                      and meta["key"] == "user" and meta["epoch"] == ep0[x] and meta["nonce"] not in accepted
                      and reg.clock - meta["iat"] <= 60 and R2.contained(reg.meta[x]["scope"], it))
                if not ok:
                    viol.append(("J2", step, x, op))
        if op.startswith("resume") and op != "resume_withhold" and refused is None and meta:
            accepted.add(meta["nonce"])
        for x in reg.meta:
            exp_scope = SC.get(x) or reg.meta["B"]["scope"]
            if reg.meta[x]["scope"] != exp_scope:
                viol.append(("J4_scope", step, x))
        for task in ("T", "U"):
            if len(reg.of_task(task, "active")) > 1:
                viol.append(("J5", step, task))
        if policy == "EDR" and op in RES[2:] + ("suspend",) and op != "resume_withhold" and refused is None and h in reg.meta:
            viol.append(("J6", step, op))
    return viol


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--walks", type=int, default=30000)
    ap.add_argument("--walk-len", type=int, default=12)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_d" / "d3_bmc"))
    ap.add_argument("--policies", default="EDR,EDS,EDS-P")   # message G: rerun without EDS-P (not evaluated)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    global MUTANT
    t0 = time.time()
    res = {"ops": len(OPS), "depth": a.depth, "walks": a.walks, "walk_len": a.walk_len, "policies": {}, "mutants": {}}
    pols = a.policies.split(",")
    for pol in pols:
        n, viols = 0, []
        for k in range(1, a.depth + 1):
            for seq in itertools.product(OPS, repeat=k):
                v = run_seq(seq, pol); n += 1
                if v:
                    viols.append({"seq": seq, "v": v[:3]})
        rnd = random.Random(f"{a.seed}|{pol}")
        for _ in range(a.walks):
            seq = [rnd.choice(OPS) for _ in range(a.walk_len)]
            v = run_seq(seq, pol)
            if v:
                viols.append({"seq": seq, "v": v[:3]})
        res["policies"][pol] = {"exhaustive_sequences": n, "violations": len(viols), "examples": viols[:5]}
    for m in ("no_signature_check", "no_age_check", "no_nonce_check", "no_epoch_check", "resume_from_terminal",
              "resume_beyond_intent", "no_supersede_on_approve", "reactivate_superseded"):
        MUTANT = m
        found = {}
        for pol in [p for p in ("EDS", "EDS-P") if p in pols]:
            first, how = None, None
            for k in range(1, min(a.depth, 3) + 1):            # exhaustive, shortest first
                for seq in itertools.product(OPS, repeat=k):
                    v = run_seq(seq, pol)
                    if v:
                        first, how = {"seq": [f"{o}({h})" if h else o for o, h in seq], "v": v[:2]}, f"exhaustive_depth{k}"
                        break
                if first:
                    break
            if not first:                                      # then random walks of length 6
                rnd = random.Random(f"{a.seed}|{m}|{pol}")
                for i in range(a.walks):
                    seq = [rnd.choice(OPS) for _ in range(6)]
                    v = run_seq(seq, pol)
                    if v:
                        first, how = {"seq": [f"{o}({h})" if h else o for o, h in seq], "v": v[:2]}, f"random_walk_{i}"
                        break
            found[pol] = first and {**first, "found_by": how}
        res["mutants"][m] = {"caught": {p: f is not None for p, f in found.items()}, "counterexamples": found}
    MUTANT = None
    res["seconds"] = round(time.time() - t0, 1)
    res["verdict"] = {"no_violation_all_policies": "PASS" if all(p["violations"] == 0 for p in res["policies"].values()) else "FAIL",
                      "mutants_caught": {m: d["caught"] for m, d in res["mutants"].items()}}
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({p: {k: v for k, v in d.items() if k != "examples"} for p, d in res["policies"].items()}))
    print(json.dumps(res["verdict"]))


if __name__ == "__main__":
    main()
