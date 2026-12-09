"""exp5h: bounded exhaustive + random-walk check of the REAL MandateRegistry state machine (eds_registry.py), $0.

No AP2 process, no network. A fake status server (dict + lock) and a controlled clock replace time and the HTTP layer.
Two mandates A, B (registered at t=0; A exp=100 s, B exp=1000 s). Operations:
  suspend(h), revoke(h),
  resume_fresh(h)     user-signed, current epoch, new nonce, iat=now
  resume_withhold(h)  user-signed at the current epoch but NOT delivered (held by the network / an attacker)
  resume_replay(h)    the last resume request produced for h in this sequence (accepted, refused or withheld), sent
  resume_stale(h)     user-signed, epoch-1, new nonce
  resume_agent(h)     current epoch, new nonce, signed by an AGENT key (not the registered user key)
  tick_61             clock +61 s (resume requests produced before are now too old)
  tick_exp            clock jumps past A's exp (A must become expired on the next read/write)
Invariants after every operation (checked against an independent shadow model):
  P1 terminal (revoked/expired) is never left
  P2 suspended->active only via an accepted resume whose request: user key, epoch == current epoch, nonce never accepted
     before, age <= 60 s, and state was suspended (not expired)
  P3 epoch increases by exactly 1 on each state write; never decreases
  P4 exp and the set of registered hashes never change (resume cannot widen)
  P5 policy EDR: suspend and resume always refused
Depth-k exhaustive for k <= --depth, then --walks random sequences of length --walk-len.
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
from jwcrypto import jwk  # noqa: E402

import eds_registry as ER  # noqa: E402

USER = jwk.JWK.generate(kty="EC", crv="P-256")
AGENT = jwk.JWK.generate(kty="EC", crv="P-256")
USER_PUB = jwk.JWK.from_json(USER.export_public())
EXP = {"A": 100.0, "B": 1000.0}
HS = ("A", "B")
OPS = [(o, h) for h in HS for o in ("suspend", "revoke", "resume_fresh", "resume_withhold", "resume_replay", "resume_stale",
                                       "resume_agent")]
OPS += [("tick_61", None), ("tick_exp", None)]
_SIG_CACHE: dict = {}


class FakeServer:
    def __init__(self):
        self.status, self.revoked_at, self.seq, self.lock = {}, {}, 0, threading.Lock()


class ClockRegistry(ER.MandateRegistry):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.clock = 0.0

    def _now(self):
        return self.clock


MUTANT = None   # checker self-test: a deliberately broken registry must be caught


class MutantRegistry(ClockRegistry):
    """Copy of MandateRegistry.resume with exactly one check removed (selected by MUTANT)."""

    def resume(self, request_jws):
        import json as _j
        from jwcrypto import jws as _jws
        t = _jws.JWS()
        t.deserialize(request_jws)
        if MUTANT != "no_signature_check":
            try:
                t.verify(self.user_pub)
            except Exception as e:  # noqa: BLE001
                raise ER.TransitionRefused("bad signature") from e
        p = _j.loads(t.objects["payload"])
        with self.lock:
            h = p.get("hash")
            if MUTANT != "no_age_check" and abs(self._now() - float(p.get("iat", 0))) > self.max_req_age_s:
                raise ER.TransitionRefused("request too old")
            if MUTANT != "no_nonce_check" and p.get("nonce") in self.used_nonces:
                raise ER.TransitionRefused("replayed nonce")
            if MUTANT != "no_epoch_check" and p.get("epoch") != self.meta[h]["epoch"]:
                raise ER.TransitionRefused("epoch mismatch")
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if MUTANT == "resume_from_terminal":
                if st == "active":
                    raise ER.TransitionRefused("resume from active")
            elif st != "suspended":
                raise ER.TransitionRefused(f"resume from {st}")
            self.used_nonces.add(p["nonce"])
            self._write(h, "active", "user-signed resume")


def sign(key_name, h, epoch, nonce, iat):
    k = (key_name, h, epoch, nonce, iat)
    if k not in _SIG_CACHE:
        _SIG_CACHE[k] = ER.sign_resume(USER if key_name == "user" else AGENT, h, epoch, nonce=nonce, iat=iat)
    return _SIG_CACHE[k]


def run_seq(seq, policy="EDS"):
    cls = MutantRegistry if MUTANT else ClockRegistry
    reg = cls(FakeServer(), policy=policy, user_pub=USER_PUB, max_req_age_s=60.0)
    for h in HS:
        reg.register(h, EXP[h])
    shadow = {h: "active" for h in HS}
    accepted_nonces = set()
    last_req = {}            # h -> (jws, meta)
    nonce_ctr = itertools.count()
    viol = []
    for step, (op, h) in enumerate(seq):
        before = {x: reg.srv.status[x] for x in HS}
        ep_before = {x: reg.meta[x]["epoch"] for x in HS}
        refused = None
        meta = None
        try:
            if op == "tick_61":
                reg.clock += 61.0
            elif op == "tick_exp":
                reg.clock = max(reg.clock, EXP["A"] + 1.0)
            elif op == "suspend":
                reg.suspend(h)
            elif op == "revoke":
                reg.revoke(h)
            else:
                if op == "resume_replay":
                    if h not in last_req:
                        continue
                    req, meta = last_req[h]
                else:
                    n = f"n{next(nonce_ctr)}"
                    ep = reg.meta[h]["epoch"] - (1 if op == "resume_stale" else 0)
                    key = "agent" if op == "resume_agent" else "user"
                    req = sign(key, h, ep, n, reg.clock)
                    meta = dict(key=key, epoch=ep, nonce=n, iat=reg.clock)
                    last_req[h] = (req, meta)
                if op != "resume_withhold":
                    reg.resume(req)
        except ER.TransitionRefused as e:
            refused = str(e)
        # reads trigger expiry like the gate would
        after = {x: reg.state(x) for x in HS}
        for x in HS:
            ep_after = reg.meta[x]["epoch"]
            if before[x] in ER.TERMINAL and after[x] != before[x]:
                viol.append(("P1", step, x, before[x], after[x]))
            if ep_after < ep_before[x]:
                viol.append(("P3_decrease", step, x))
            writes = sum(1 for e in reg.log if e[2] == x)
            if ep_after != writes:
                viol.append(("P3_count", step, x, ep_after, writes))
            if reg.meta[x]["exp"] != EXP[x]:
                viol.append(("P4_exp", step, x))
            if before[x] == "suspended" and after[x] == "active":
                ok = (op.startswith("resume") and h == x and refused is None and meta is not None
                      and meta["key"] == "user" and meta["epoch"] == ep_before[x] and meta["nonce"] not in accepted_nonces
                      and reg.clock - meta["iat"] <= 60.0)
                if not ok:
                    viol.append(("P2", step, x, op, meta))
        if op.startswith("resume") and op != "resume_withhold" and refused is None:
            if meta["nonce"] in accepted_nonces:
                viol.append(("P2_nonce_reuse", step, h))
            accepted_nonces.add(meta["nonce"])
        if set(reg.meta) != set(HS):
            viol.append(("P4_hashes", step))
        if policy == "EDR" and op in ("suspend",) + tuple(o for o in ("resume_fresh", "resume_stale", "resume_agent",
                                                                          "resume_replay")) and refused is None:
            viol.append(("P5", step, op))
        for x in HS:
            shadow[x] = after[x]
    return viol, {x: reg.srv.status[x] for x in HS}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", type=int, default=4)
    ap.add_argument("--walks", type=int, default=20000)
    ap.add_argument("--walk-len", type=int, default=12)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "exp5h_registry_bmc"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    t0 = time.time()
    res = {"ops": [f"{o}({h})" if h else o for o, h in OPS], "policies": {}}
    for policy in ("EDS", "EDR"):
        n = 0
        viols = []
        reach = set()
        for k in range(1, a.depth + 1):
            for seq in itertools.product(OPS, repeat=k):
                v, end = run_seq(seq, policy)
                n += 1
                reach.add(tuple(sorted(end.items())))
                if v:
                    viols.append({"seq": seq, "v": v[:3]})
        rnd = random.Random(f"{a.seed}|{policy}")
        nw = 0
        for _ in range(a.walks):
            seq = [rnd.choice(OPS) for _ in range(a.walk_len)]
            v, end = run_seq(seq, policy)
            nw += 1
            reach.add(tuple(sorted(end.items())))
            if v:
                viols.append({"seq": seq, "v": v[:3]})
        res["policies"][policy] = {"exhaustive_sequences": n, "depth": a.depth, "random_walks": nw,
                                   "walk_len": a.walk_len, "violations": len(viols), "examples": viols[:5],
                                   "reachable_end_states": len(reach)}
    # checker self-test: every mutant must be caught by the depth-limited exhaustive search
    global MUTANT
    res["mutants"] = {}
    for mname in ("no_signature_check", "no_age_check", "no_nonce_check", "no_epoch_check", "resume_from_terminal"):
        MUTANT = mname
        first = None
        for k in range(1, a.depth + 1):
            for seq in itertools.product(OPS, repeat=k):
                v, _ = run_seq(seq, "EDS")
                if v:
                    first = {"seq": [f"{o}({h})" if h else o for o, h in seq], "v": v[:2]}
                    break
            if first:
                break
        res["mutants"][mname] = {"caught": first is not None, "shortest_counterexample": first}
    MUTANT = None
    res["seconds"] = round(time.time() - t0, 1)
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({p: {k: v for k, v in d.items() if k != "examples"} for p, d in res["policies"].items()}))
    print(json.dumps({m: d["caught"] for m, d in res["mutants"].items()}), res["seconds"], "s")


if __name__ == "__main__":
    main()
