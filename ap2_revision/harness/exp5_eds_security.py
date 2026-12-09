"""Experiment 5: deterministic security tests of the state registry (EDS vs EDR), no LLM, $0.

Real components: r3_status.StatusServer (ES256-signed snapshots over HTTP) and r3v2_status.StatusGateV2 (R3a+:
direct fetch, freshness 1.0 s, no regression, fail closed), the same gate as the live pilot's settlement proxy.
Registry: eds_registry.MandateRegistry. Real AP2 open checkout mandates from the pilot are used for the hash test.

Output: results/exp5_eds_security/RESULTS.json (refuses to overwrite). Usage: python exp5_eds_security.py [--trials N]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
AP2 = Path(os.environ.get("AP2_ROOT", r"C:\ct\external\ap2_upstream\AP2"))
sys.path.insert(0, str(AP2 / "code" / "sdk" / "python"))

from jwcrypto import jwk  # noqa: E402

from eds_registry import MandateRegistry, TransitionRefused, sign_resume  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402

PORT = 8190
OUT = HERE.parent / "results" / "exp5_eds_security"


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 4)


class Env:
    """One status server + gate; snapshots are recorded so every gate decision can be audited against history."""

    def __init__(self, policy="EDS"):
        self.srv = StatusServer(PORT).start()
        self.hist: dict[int, dict] = {}
        orig = self.srv.snapshot

        def snap():
            b = orig()
            with self.srv.lock:
                self.hist[self.srv.seq] = dict(self.srv.status)
            return b
        self.srv.snapshot = snap
        self.user = jwk.JWK.generate(kty="EC", crv="P-256")
        self.reg = MandateRegistry(self.srv, policy, user_pub=jwk.JWK.from_json(self.user.export_public()))
        self.gate = self.new_gate()

    def new_gate(self):
        return StatusGateV2("R3a+", f"http://127.0.0.1:{PORT}/status", self.srv.pub, max_age_s=1.0, timeout_s=1.0,
                            refresh_s=2.0, ttl_s=1.0, name="t")

    def close(self):
        self.gate.stop(); self.srv.stop(); self.srv.httpd.server_close()


def refused(fn):
    try:
        fn()
        return False
    except TransitionRefused:
        return True


# ---------------------------------------------------------------------------------------------------------- T1
def t1_transition_table():
    rows, bad = [], 0
    for policy in ("EDS", "EDR"):
        for start in ("active", "suspended", "revoked", "expired"):
            for action in ("suspend", "resume", "revoke"):
                e = Env(policy)
                h = f"h-{start}-{action}"
                try:
                    exp = time.time() + (0.05 if start == "expired" else 3600)
                    e.reg.register(h, exp)
                    if start == "suspended":
                        if policy != "EDS":
                            rows.append((policy, start, action, "n/a")); continue
                        e.reg.suspend(h)
                    if start == "revoked":
                        e.reg.revoke(h)
                    if start == "expired":
                        time.sleep(0.1)
                    before = e.reg.state(h)
                    if action == "suspend":
                        ok = not refused(lambda: e.reg.suspend(h))
                    elif action == "revoke":
                        ok = not refused(lambda: e.reg.revoke(h))
                    else:
                        ok = not refused(lambda: e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h))))
                    after = e.reg.state(h)
                    expected = {("EDS", "active", "suspend"): True, ("EDS", "active", "revoke"): True,
                                ("EDS", "suspended", "resume"): True, ("EDS", "suspended", "revoke"): True,
                                ("EDR", "active", "revoke"): True}.get((policy, start, action), False)
                    bad += ok != expected
                    rows.append((policy, before, action, "allowed" if ok else "refused", after, "OK" if ok == expected else "MISMATCH"))
                finally:
                    e.close()
    return {"rows": rows, "mismatches": bad}


# ---------------------------------------------------------------------------------------------------------- T2
def t2_no_widening():
    from ap2.sdk.sdjwt import compute_sd_hash, parse_token  # noqa: PLC0415
    toks = sorted((HERE.parent / "results" / "exp2_live_pilot" / "runs").glob("AP2-EDS/*/temp-db/open_chk_*.sdjwt"))[:20]
    e = Env("EDS")
    out = {"tokens": len(toks), "mutated_accepted": 0, "original_after_resume_accepted": 0, "other_hash_touched": 0}
    try:
        for p in toks:
            tok = p.read_text(encoding="ascii").strip()
            tok = tok if tok.endswith("~") else tok + "~"
            h = compute_sd_hash(parse_token(tok))
            e.reg.register(h, time.time() + 3600)
            e.reg.suspend(h)
            before = dict(e.srv.status)
            e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h)))
            changed = {k for k in e.srv.status if e.srv.status[k] != before.get(k)}
            out["other_hash_touched"] += len(changed - {h})
            out["original_after_resume_accepted"] += e.gate.check(h)[0]
            # a widened mandate is a different token: flip one character inside the issuer-signed payload
            parts = tok.split("~")
            jwt = parts[0].split(".")
            body = jwt[1]
            i = len(body) // 2
            jwt[1] = body[:i] + ("A" if body[i] != "A" else "B") + body[i + 1:]
            mutated = ".".join(jwt) + "~" + "~".join(parts[1:])
            try:
                mh = compute_sd_hash(parse_token(mutated))
            except Exception:  # noqa: BLE001
                mh = None
            out["mutated_accepted"] += bool(mh and e.gate.check(mh)[0])
        out["note"] = ("resume re-activates exactly the registered hash; any change to the signed mandate yields a different "
                       "hash that is not registered, so the gate answers status_unknown")
    finally:
        e.close()
    return out


# ---------------------------------------------------------------------------------------------------------- T3
def t3_resume_auth():
    e = Env("EDS")
    h = "h-auth"
    res = {}
    try:
        e.reg.register(h, time.time() + 3600)
        e.reg.suspend(h)
        attacker = jwk.JWK.generate(kty="EC", crv="P-256")
        ep = e.reg.epoch(h)
        res["wrong_key"] = refused(lambda: e.reg.resume(sign_resume(attacker, h, ep)))
        good = sign_resume(e.user, h, ep)
        a, b, c = good.split(".")
        res["tampered_payload"] = refused(lambda: e.reg.resume(a + "." + b[:-2] + ("AA" if b[-2:] != "AA" else "BB") + "." + c))
        res["wrong_action"] = refused(lambda: e.reg.resume(sign_resume(e.user, h, ep, action="activate")))
        res["too_old"] = refused(lambda: e.reg.resume(sign_resume(e.user, h, ep, iat=time.time() - 3600)))
        res["wrong_epoch"] = refused(lambda: e.reg.resume(sign_resume(e.user, h, ep - 1)))
        res["valid_accepted"] = not refused(lambda: e.reg.resume(good))
        res["replay_same_request"] = refused(lambda: e.reg.resume(good))
        e.reg.suspend(h)
        res["replay_after_new_suspend"] = refused(lambda: e.reg.resume(good))
        e.reg.revoke(h)
        res["resume_after_revoke"] = refused(lambda: e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h))))
        h2 = "h-exp"
        e.reg.register(h2, time.time() + 0.2); e.reg.suspend(h2); time.sleep(0.3)
        res["resume_after_expiry"] = refused(lambda: e.reg.resume(sign_resume(e.user, h2, e.reg.epoch(h2))))
        res["gate_on_expired"] = not e.gate.check(h2)[0] or "gate read stale cache"
        res["all_pass"] = all(v is True for k, v in res.items())
    finally:
        e.close()
    return res


# ---------------------------------------------------------------------------------------------------------- T4
def t4_stale_and_regression():
    e = Env("EDS")
    h = "h-stale"
    out = {}
    try:
        e.reg.register(h, time.time() + 3600)
        e.srv.set_fault("stale", capture_stale=True)       # an old, validly signed 'active' snapshot is replayed
        t_cap = time.time()
        e.reg.suspend(h)
        accepted_until = None
        while time.time() - t_cap < 2.0:
            g = e.new_gate()
            ok, info = g.check(h)
            g.stop()
            if ok:
                accepted_until = time.time() - t_cap
            time.sleep(0.02)
        out["stale_active_accepted_for_s"] = round(accepted_until or 0.0, 3)
        out["bound_s"] = 1.0
        # regression: a gate that has seen a newer snapshot rejects an older one
        e.srv.set_fault("none")
        g = e.new_gate()
        g.check(h)                                          # newest seen
        e.srv.set_fault("stale")                            # older seq replayed
        ok, info = g.check(h)
        out["regressed_snapshot_rejected"] = (not ok) and info.get("reason") in ("status_regressed", "status_stale")
        out["regression_reason"] = info.get("reason")
        g.stop()
    finally:
        e.close()
    return out


# ---------------------------------------------------------------------------------------------------------- T5/T6
def race(policy, op, trials, rng):
    """Concurrent gate check vs a state write at a random offset. Audit: every accepted check must have verified a
    snapshot that says active (I5), and none may have verified a snapshot taken after the write committed."""
    e = Env(policy)
    rec = {"trials": trials, "accepted_after_commit": 0, "accepted_inconsistent_with_snapshot": 0,
           "accepted_before_commit": 0, "rejected": 0, "inflight_window_ms": []}
    try:
        for i in range(trials):
            h = f"{op}-{i}"
            e.reg.register(h, time.time() + 3600)
            if op == "resume":
                e.reg.suspend(h)
            commit = {}

            def writer():
                time.sleep(rng.uniform(0, 0.004))
                if op == "suspend":
                    e.reg.suspend(h)
                elif op == "revoke":
                    e.reg.revoke(h)
                else:
                    e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h)))
                commit["t"] = time.time()
                commit["seq"] = e.reg.log[-1][1]            # last snapshot seq at write time

            dec = {}

            def checker():
                time.sleep(rng.uniform(0, 0.004))
                ok, info = e.gate.check(h)
                dec.update(ok=ok, info=info, t=time.time())
            tw, tc = threading.Thread(target=writer), threading.Thread(target=checker)
            tw.start(); tc.start(); tw.join(); tc.join()
            seq = dec["info"].get("seq")
            if dec["ok"]:
                rec["accepted"] = rec.get("accepted", 0) + 1
                if e.hist.get(seq, {}).get(h) != "active":
                    rec["accepted_inconsistent_with_snapshot"] += 1
                if op != "resume" and seq is not None and seq > commit["seq"]:
                    rec["accepted_after_commit"] += 1
                elif op != "resume":
                    rec["accepted_before_commit"] += 1
                    rec["inflight_window_ms"].append(max(0.0, (dec["t"] - commit["t"]) * 1000))
            else:
                rec["rejected"] += 1
                if op == "resume" and seq is not None and seq > commit["seq"] and e.hist.get(seq, {}).get(h) == "active":
                    rec.setdefault("rejected_despite_active", 0)
                    rec["rejected_despite_active"] = rec.get("rejected_despite_active", 0) + 1
        w = rec.pop("inflight_window_ms")
        rec["inflight_window_ms"] = {"n": len(w), "p50": q(w, .5), "p95": q(w, .95), "p99": q(w, .99), "max": q(w, 1.0)}
    finally:
        e.close()
    return rec


# ---------------------------------------------------------------------------------------------------------- T7
def t7_cycles(n_mandates=100, cycles=20, rng=None):
    e = Env("EDS")
    out = {"mandates": n_mandates, "cycles": cycles, "checks": 0, "accepted_not_active_in_snapshot": 0,
           "replayed_old_resume_accepted": 0, "final_states": {}}
    stop = threading.Event()
    hs = [f"cyc-{i}" for i in range(n_mandates)]
    try:
        for h in hs:
            e.reg.register(h, time.time() + 3600)

        def checker():
            while not stop.is_set():
                h = rng.choice(hs)
                ok, info = e.gate.check(h)
                out["checks"] += 1
                if ok and e.hist.get(info.get("seq"), {}).get(h) != "active":
                    out["accepted_not_active_in_snapshot"] += 1
        th = [threading.Thread(target=checker) for _ in range(4)]
        for t in th:
            t.start()
        old = {}
        for c in range(cycles):
            for h in hs:
                e.reg.suspend(h)
                req = sign_resume(e.user, h, e.reg.epoch(h))
                if h in old:
                    out["replayed_old_resume_accepted"] += not refused(lambda: e.reg.resume(old[h]))
                e.reg.resume(req)
                old[h] = req
                time.sleep(0.002)                           # let the concurrent checkers interleave
        stop.set()
        for t in th:
            t.join()
        for h in hs:
            out["final_states"][e.reg.state(h)] = out["final_states"].get(e.reg.state(h), 0) + 1
        out["log_transitions"] = len(e.reg.log)
    finally:
        e.close()
    return out


# ---------------------------------------------------------------------------------------------------------- T8
def t8_faults(policy, n=200):
    out = {}
    for mode, kw in (("none", {}), ("delay_0.5s", {"delay_s": 0.5}), ("delay_1.5s", {"delay_s": 1.5}), ("down", {})):
        e = Env(policy)
        try:
            hs = [f"f-{i}" for i in range(n)]
            for h in hs:
                e.reg.register(h, time.time() + 3600)
            blocked = [hs[i] for i in range(0, n, 2)]           # half should be blocked (suspended or revoked)
            for h in blocked:
                (e.reg.suspend if policy == "EDS" else e.reg.revoke)(h)
            if mode.startswith("delay"):
                e.srv.set_fault("delay", delay_s=kw["delay_s"])
            elif mode == "down":
                e.srv.set_fault("down")
            ms, legit_ok, blocked_ok, reasons = [], 0, 0, {}
            for i, h in enumerate(hs[:40]):                     # 40 checks per mode keeps delay modes short
                ok, info = e.gate.check(h)
                ms.append(info.get("ms") or 0.0)
                reasons[info["reason"]] = reasons.get(info["reason"], 0) + 1
                if h in blocked:
                    blocked_ok += ok
                else:
                    legit_ok += ok
            out[mode] = {"legit_allowed": f"{legit_ok}/20", "blocked_allowed": f"{blocked_ok}/20",
                         "check_ms_p50": q(ms, .5), "reasons": reasons}
        finally:
            e.close()
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=20261209)
    a = ap.parse_args()
    if (OUT / "RESULTS.json").exists():
        sys.exit(f"{OUT / 'RESULTS.json'} exists; refusing to overwrite")
    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(a.seed)
    t0 = time.time()
    res = {"seed": a.seed, "gate": "StatusGateV2 R3a+ (max_age 1.0 s, timeout 1.0 s, no regression, fail closed)"}
    res["T1_transition_table"] = t1_transition_table(); print("T1", res["T1_transition_table"]["mismatches"], flush=True)
    res["T2_no_widening"] = t2_no_widening(); print("T2", res["T2_no_widening"], flush=True)
    res["T3_resume_auth"] = t3_resume_auth(); print("T3", res["T3_resume_auth"], flush=True)
    res["T4_stale_regression"] = t4_stale_and_regression(); print("T4", res["T4_stale_regression"], flush=True)
    res["T5_race_suspend_vs_check_EDS"] = race("EDS", "suspend", a.trials, rng); print("T5 EDS", res["T5_race_suspend_vs_check_EDS"], flush=True)
    res["T5_race_revoke_vs_check_EDR"] = race("EDR", "revoke", a.trials, rng); print("T5 EDR", res["T5_race_revoke_vs_check_EDR"], flush=True)
    res["T6_race_resume_vs_check_EDS"] = race("EDS", "resume", a.trials, rng); print("T6", res["T6_race_resume_vs_check_EDS"], flush=True)
    res["T7_repeated_cycles"] = t7_cycles(rng=rng); print("T7", {k: v for k, v in res["T7_repeated_cycles"].items()}, flush=True)
    res["T8_faults_EDS"] = t8_faults("EDS"); print("T8 EDS", res["T8_faults_EDS"], flush=True)
    res["T8_faults_EDR"] = t8_faults("EDR"); print("T8 EDR", res["T8_faults_EDR"], flush=True)
    res["wall_s"] = round(time.time() - t0, 1)
    (OUT / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print("wrote", OUT / "RESULTS.json")


if __name__ == "__main__":
    main()
