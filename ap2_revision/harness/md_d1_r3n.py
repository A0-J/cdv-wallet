"""Message D / D1: reproduce the R3n concurrency false rejects and compare F0 (existing R3n), F1 (per-mandate order)
and F2 (request binding separated from per-mandate state version). $0, loopback, no AP2, no LLM.

Unit of analysis: the BATCH (requests inside a batch are not independent). >= 100 batches per concurrency level.
Classification of a rejection when the mandate is active and no fault is injected:
  false_reject  : any reason other than status_unavailable (i.e. produced by a verification rule)
  infra_error   : status_unavailable (connection refused / timeout; reported separately)
Output: results/message_d/d1/{RESULTS.json, batches.jsonl}
"""
from __future__ import annotations

import argparse
import subprocess
import json
import os
import sys
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402

from r3n_status import BoundGate  # noqa: E402
from r3n_v2 import BoundGateF1, BoundGateV2, ReplicaStatusServer, VersionedStatusServer  # noqa: E402

VARIANTS = ["F0", "F1", "F2"]


class V:
    """Uniform adapter over the three gates."""

    def __init__(self, name, port, pub):
        self.name, self.port = name, port
        if name == "F2":
            self.g = BoundGateV2(f"http://127.0.0.1:{port}/bound2", pub)
        else:
            self.g = (BoundGate if name == "F0" else BoundGateF1)(f"http://127.0.0.1:{port}/bound", pub)

    def check(self, mid, **kw):
        if self.name == "F2":
            return self.g.check(mid, **kw)
        if kw.get("expect_ver") is not None:
            return None, {"reason": "NOT_SUPPORTED"}
        return self.g.check(mid)

    def nonce(self):
        return self.g.new_nonce()

    def make(self, srv, mid, n, **kw):
        if self.name == "F2":
            return srv.bound2(mid, n, self.g.sid, **kw).decode()
        kw.pop("state_as_of", None); kw.pop("ver", None); kw.pop("status", None)
        if "issued_at" in kw:
            kw["observed_at"] = kw.pop("issued_at")
        return srv.bound(mid, n, **kw).decode()

    def verify(self, tok, n, mid):
        return self.g.verify(tok, n, mid)


def classify(results):
    c = Counter()
    for ok, info in results:
        if ok:
            c["accepted"] += 1
        elif info.get("reason") == "status_unavailable":
            c["infra_error"] += 1
            c["ie_" + str(info.get("error"))] += 1
            if info.get("detail"):
                c["ied_" + str(info.get("detail"))[:60]] += 1
        else:
            c["false_reject"] += 1
            c["fr_" + str(info.get("reason"))] += 1
    return c


def observe(v, mid, tries=3):
    """Gate observes the current version; infrastructure failures are retried and reported, never silently passed."""
    for k in range(tries):
        ok, info = v.check(mid)
        if info.get("reason") != "status_unavailable":
            return ok, info, k
        time.sleep(0.2)
    return ok, info, tries


def time_wait_count():
    try:
        out = subprocess.run(["netstat", "-an", "-p", "TCP"], capture_output=True, text=True, timeout=30).stdout
        return sum(1 for l in out.splitlines() if "TIME_WAIT" in l)
    except Exception:  # noqa: BLE001
        return -1


def drain_ports(limit=3000, max_wait_s=300, note=None):
    """Test-infrastructure only: wait until client TIME_WAIT sockets fall below `limit` so that the Windows dynamic port
    range (16,384 ports) is not exhausted by earlier tests. Does not touch any verification rule."""
    t0, n = time.time(), time_wait_count()
    while n > limit and time.time() - t0 < max_wait_s:
        time.sleep(5); n = time_wait_count()
    if note is not None:
        note.append({"waited_s": round(time.time() - t0, 1), "time_wait_after": n})


def concurrent_batch(v, mid_for, c):
    barrier, out, lock = threading.Barrier(c), [], threading.Lock()

    def one(i):
        barrier.wait()
        r = v.check(mid_for(i))
        with lock:
            out.append(r)
    ts = [threading.Thread(target=one, args=(i,)) for i in range(c)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", type=int, default=100)
    ap.add_argument("--restart-batches", type=int, default=20)
    ap.add_argument("--port", type=int, default=8291)
    ap.add_argument("--variants", default="F0,F1,F2")
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_d" / "d1"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    raw = open(out / "batches.jsonl", "w", encoding="utf-8")
    B = a.batches
    VARIANTS = a.variants.split(",")
    R: dict = {"batches": B, "restart_batches": a.restart_batches, "max_age_s": 1.0, "tests": {}, "port_drain": []}

    def log(test, variant, batch, **kw):
        raw.write(json.dumps({"test": test, "variant": variant, "batch": batch, **kw}, default=str) + "\n")

    srv = VersionedStatusServer(a.port).start()
    rep = ReplicaStatusServer(a.port + 1, srv).start()
    srv.register(["m"] + [f"m{i}" for i in range(50)])

    for vn in VARIANTS:
        T = R["tests"].setdefault(vn, {})
        v = V(vn, a.port, srv.pub)
        # ---- T1 sequential
        agg, bad = Counter(), 0
        for b in range(B):
            c = classify([v.check("m") for _ in range(10)])
            agg.update(c); bad += c["false_reject"] > 0
            log("T1_sequential", vn, b, **c)
        T["T1_sequential"] = {"requests": 10 * B, **agg, "batches_with_false_reject": bad}
        # ---- T2 concurrency, same mandate (and distinct mandates at c=20)
        for c in (2, 10, 20, 50):
            for kind in ("same", "distinct") if c == 20 else ("same",):
                drain_ports(note=R["port_drain"])
                agg, bad = Counter(), 0
                for b in range(B):
                    cl = classify(concurrent_batch(v, (lambda i: "m") if kind == "same" else (lambda i: f"m{i}"), c))
                    agg.update(cl); bad += cl["false_reject"] > 0
                    log(f"T2_c{c}_{kind}", vn, b, **cl)
                T[f"T2_c{c}_{kind}"] = {"requests": c * B, **agg, "batches_with_false_reject": bad}
        # sensitivity: c=50 with a 5 s client timeout (separates capacity time-outs from verification rules)
        drain_ports(note=R["port_drain"])
        v5 = V(vn, a.port, srv.pub); v5.g.timeout_s = 5.0
        agg, bad = Counter(), 0
        for b in range(B):
            cl = classify(concurrent_batch(v5, lambda i: "m", 50))
            agg.update(cl); bad += cl["false_reject"] > 0
            log("T2_c50_same_timeout5", vn, b, **cl)
        T["T2_c50_same_timeout5"] = {"requests": 50 * B, **agg, "batches_with_false_reject": bad}
        drain_ports(note=R["port_drain"])
        # ---- T3 order inversion within the same state version
        acc = 0
        for b in range(B):
            n1, n2 = v.nonce(), v.nonce()
            r1, r2 = v.make(srv, "m", n1), v.make(srv, "m", n2)
            o2, i2 = v.verify(r2, n2, "m"); o1, i1 = v.verify(r1, n1, "m")
            acc += o1 and o2
            log("T3_inversion_same_version", vn, b, second_ok=o2, first_ok=o1, reason=i1.get("reason"))
        T["T3_inversion_same_version"] = {"batches": B, "both_accepted": acc, "false_reject_batches": B - acc}
        # ---- T4 replay of a consumed response
        acc = Counter()
        for b in range(B):
            n = v.nonce(); r = v.make(srv, "m", n)
            first = v.verify(r, n, "m")[0]
            same = v.verify(r, n, "m")[0]
            n2 = v.nonce(); newn = v.verify(r, n2, "m")[0]
            srv.bound_override = r.encode()
            net = v.check("m")[0]
            srv.bound_override = None
            acc.update({"first_ok": first, "replay_same_nonce_accepted": same, "replay_new_nonce_accepted": newn,
                        "replay_network_accepted": net})
            log("T4_replay", vn, b, first=first, same=same, new=newn, net=net)
        T["T4_replay"] = {"batches": B, **acc}
        # ---- T5 response from an earlier state version, delivered after the gate saw a newer version
        acc = Counter()
        for b in range(B):
            for change in ("suspend_resume", "revoke"):
                mid = f"t5-{vn}-{b}-{change}"
                srv.register([mid])
                n_old = v.nonce(); r_old = v.make(srv, mid, n_old)          # active, before the change
                if change == "revoke":
                    srv.set_state(mid, "revoked")
                else:
                    srv.set_state(mid, "suspended"); srv.set_state(mid, "active")
                ok_new, info_new, retries = observe(v, mid)              # gate observes the newer version
                ok_old, info = v.verify(r_old, n_old, mid)
                observed = info_new.get("reason") != "status_unavailable"
                acc[f"{change}_old_accepted"] += bool(ok_old and observed)          # verifiable at check time
                acc[f"{change}_old_accepted_gate_never_observed_newer"] += bool(ok_old and not observed)
                acc[f"{change}_new_ok"] += ok_new
                acc[f"{change}_observe_infra_failed"] += info_new.get("reason") == "status_unavailable"
                acc["observe_retries"] += retries
                log("T5_old_version", vn, b, change=change, new_ok=ok_new, new_reason=info_new.get("reason"),
                    old_ok=ok_old, reason=info.get("reason"))
            # 5b: binding to the version authorized earlier (CP -> settlement), then suspend + resume
            if vn != "F2":                     # F0/F1 responses carry no state version to bind to
                acc["bound_not_supported"] += 1
                continue
            mid = f"t5b-{vn}-{b}"
            srv.register([mid])
            ok_cp, info_cp = v.check(mid)
            srv.set_state(mid, "suspended"); srv.set_state(mid, "active")
            ok_set, info_set = v.check(mid, expect_ver=info_cp.get("ver"))
            acc["bound_settlement_accepted_after_change"] += bool(ok_set)
        T["T5_old_version"] = {"batches": B, **acc}
        # ---- T6 stale replica: new nonce + old state
        acc = Counter()
        for b in range(B):
            for case, lag in (("6a_gate_saw_newer", 0.0), ("6b_lag_gt_maxage", 1.6), ("6c_lag_lt_maxage", 0.0)):
                mid = f"t6-{vn}-{b}-{case}"
                srv.register([mid])
                rep.sync()
                if lag:
                    rep.synced_at = time.time() - lag                      # replica last synced `lag` seconds ago
                srv.set_state(mid, "revoked")                               # primary moves on; replica does not
                if case == "6a_gate_saw_newer":
                    _, info_o, _ = observe(v, mid)                          # gate sees the revoked version first
                    acc["6a_observe_infra_failed"] += info_o.get("reason") == "status_unavailable"
                n = v.nonce()
                tok = (rep.bound2(mid, n, v.g.sid).decode() if vn == "F2" else rep.bound(mid, n).decode())
                ok, info = v.verify(tok, n, mid)
                acc[f"{case}_accepted"] += ok
                log("T6_replica", vn, b, case=case, ok=ok, reason=info.get("reason"))
        T["T6_stale_replica"] = {"batches": B, **acc}
        # ---- T7 revocation while the check is in flight (response signed before, delivered after the revoke)
        acc = Counter()
        srv.post_delay_s = 0.06
        for b in range(B):
            mid = f"t7-{vn}-{b}"
            srv.register([mid])
            res = {}
            th = threading.Thread(target=lambda: res.setdefault("r", v.check(mid)))
            t0 = time.time(); th.start()
            time.sleep(0.02); t_rev = time.time(); srv.set_state(mid, "revoked")
            th.join()
            ok, info = res["r"]
            after = v.check(mid)[0]                                      # a recheck (e.g. at settlement)
            rsv = srv.reserve(mid, f"tx-{b}")                             # D2 atomic reservation
            acc["inflight_accepted"] += ok
            acc["recheck_after_revoke_accepted"] += after
            acc["reserve_after_revoke_ok"] += rsv["ok"]
            log("T7_revoke_inflight", vn, b, inflight_ok=ok, reason=info.get("reason"), recheck_ok=after, reserve=rsv)
        srv.post_delay_s = 0.0
        T["T7_revoke_inflight"] = {"batches": B, **acc}

    # ---- T8 restarts (each variant), separate ports
    pkey = jwk.JWK.generate(kty="EC", crv="P-256")
    tmpd = tempfile.mkdtemp(prefix="md_d1_")
    port = a.port + 10
    for vn in VARIANTS:
        acc = Counter()
        for b in range(a.restart_batches):
            sf = os.path.join(tmpd, f"{vn}_{b}.json")
            s1 = VersionedStatusServer(port, key=pkey, state_file=sf).start()
            s1.register(["A", "R"]); s1.set_state("R", "revoked")
            for _ in range(3):
                s1.set_state("A", "suspended"); s1.set_state("A", "active")
            v = V(vn, port, s1.pub)
            pre = (v.check("A")[0], v.check("R")[0])
            n_inflight = v.nonce(); r_inflight = v.make(s1, "A", n_inflight)
            s1.stop(); s1.httpd.server_close()
            # 8a lost state + new key; 8b lost state + same key; 8c persisted state + same key; 8d gate restart
            s2 = VersionedStatusServer(port, key=jwk.JWK.generate(kty="EC", crv="P-256")).start()
            acc["8a_lost_newkey_A_accepted"] += bool(v.check("A")[0])
            s2.stop(); s2.httpd.server_close()
            s3 = VersionedStatusServer(port, key=pkey).start()
            acc["8b_lost_samekey_A_accepted"] += bool(v.check("A")[0])
            s3.stop(); s3.httpd.server_close()
            s4 = VersionedStatusServer(port, key=pkey, state_file=sf).start()
            okA, iA = v.check("A"); okR, _ = v.check("R")
            acc["8c_persisted_A_accepted"] += bool(okA)
            acc["8c_persisted_R_accepted"] += bool(okR)
            acc["8c_restored_flag"] += s4.restored
            acc["8c_A_false_reject_reason_" + str(iA.get("reason"))] += not okA
            v2 = V(vn, port, s4.pub)                                          # 8d: the gate restarts
            acc["8d_inflight_after_gate_restart_accepted"] += bool(v2.verify(r_inflight, n_inflight, "A")[0])
            acc["8d_new_gate_A_accepted"] += bool(v2.check("A")[0])
            acc["pre_A_ok"] += pre[0]; acc["pre_R_ok"] += pre[1]
            s4.stop(); s4.httpd.server_close()
            log("T8_restart", vn, b, pre=pre, A=okA, R=okR, reason=iA.get("reason"))
        R["tests"][vn]["T8_restart"] = {"batches": a.restart_batches, **acc}

    # ---- regression suite (exp5f part B, same checks; F2 additions: other session; same-version reorder)
    for vn in VARIANTS:
        v = V(vn, a.port, srv.pub)
        G = {}
        srv.register(["rg"])
        G["normal_active"] = v.check("rg")[0]
        n = v.nonce(); cap = v.make(srv, "rg", n)
        G["captured_used_once_ok"] = v.verify(cap, n, "rg")[0]
        srv.set_state("rg", "suspended")
        G["nonce_reuse_rejected"] = not v.verify(cap, n, "rg")[0]
        G["replay_rejected"] = not v.verify(cap, v.nonce(), "rg")[0]
        srv.bound_override = cap.encode(); G["replay_network_rejected"] = not v.check("rg")[0]; srv.bound_override = None
        srv.set_state("rg", "active")
        n = v.nonce(); G["late_rejected"] = not v.verify(v.make(srv, "rg", n, issued_at=time.time() - 1.5), n, "rg")[0]
        na, nb = v.nonce(), v.nonce(); ra, rb = v.make(srv, "rg", na), v.make(srv, "rg", nb)
        G["swapped_a_rejected"] = not v.verify(rb, na, "rg")[0]
        G["swapped_b_rejected"] = not v.verify(ra, nb, "rg")[0]
        # older STATE after newer state (security-relevant regression)
        vv = V(vn, a.port, srv.pub)
        n1 = vv.nonce(); old = vv.make(srv, "rg", n1)
        srv.set_state("rg", "suspended"); srv.set_state("rg", "active")
        n2 = vv.nonce(); new = vv.make(srv, "rg", n2)
        G["newer_first_ok"] = vv.verify(new, n2, "rg")[0]
        G["older_state_after_newer_rejected"] = not vv.verify(old, n1, "rg")[0]
        srv.register(["other"])
        n = v.nonce(); G["other_mandate_rejected"] = not v.verify(v.make(srv, "other", n), n, "rg")[0]
        forged = jwk.JWK.generate(kty="EC", crv="P-256"); real = srv.key; srv.key = forged
        n = v.nonce(); fake = v.make(srv, "rg", n); srv.key = real
        G["bad_signature_rejected"] = not v.verify(fake, n, "rg")[0]
        if vn == "F2":
            n = v.nonce(); G["other_session_rejected"] = not v.verify(srv.bound2("rg", n, "someone-else").decode(), n, "rg")[0]
            n = v.nonce(); G["stale_state_as_of_rejected"] = not v.verify(v.make(srv, "rg", n, state_as_of=time.time() - 1.5), n, "rg")[0]
        srv.set_fault("down"); G["down_fail_closed"] = not v.check("rg")[0]
        srv.set_fault("delay", 1.5); G["delay_gt_timeout_fail_closed"] = not v.check("rg")[0]
        srv.set_fault("delay", 0.3); G["delay_lt_timeout_ok"] = bool(v.check("rg")[0])
        srv.set_fault("none")
        G["pending_nonces_left"] = len(v.g.pending)
        G["all_pass"] = all(x for k, x in G.items() if isinstance(x, bool))
        R["tests"][vn]["regression_exp5fB"] = G
    rep.stop(); rep.httpd.server_close(); srv.stop(); srv.httpd.server_close()
    raw.close()

    # ---- verdicts
    V_ = {}
    for vn in VARIANTS:
        T = R["tests"][vn]
        fr = sum(T[k].get("false_reject", 0) for k in T if k.startswith(("T1", "T2"))) + T["T3_inversion_same_version"]["false_reject_batches"]
        infra = sum(T[k].get("infra_error", 0) for k in T if k.startswith(("T1", "T2")))
        infra += sum(v for k, v in T["T5_old_version"].items() if k.endswith("observe_infra_failed"))
        infra += T["T6_stale_replica"].get("6a_observe_infra_failed", 0)
        replay = sum(T["T4_replay"].get(k, 0) for k in ("replay_same_nonce_accepted", "replay_new_nonce_accepted", "replay_network_accepted"))
        old = T["T5_old_version"]["suspend_resume_old_accepted"] + T["T5_old_version"]["revoke_old_accepted"]
        bound = T["T5_old_version"].get("bound_settlement_accepted_after_change", 0)
        rep6 = T["T6_stale_replica"]["6a_gate_saw_newer_accepted"] + T["T6_stale_replica"]["6b_lag_gt_maxage_accepted"]
        V_[vn] = {
            "run_valid_no_infra_errors": "PASS" if infra == 0 else "FAIL",
            "no_false_reject_normal": "PASS" if fr == 0 else "FAIL", "false_rejects_total": fr, "infra_errors_total": infra,
            "replay_accepted_0": "PASS" if replay == 0 else "FAIL", "replay_accepted": replay,
            "verifiable_old_version_accepted_0": "PASS" if old == 0 else "FAIL", "old_version_accepted": old,
            "version_binding_cp_to_settlement": ("NOT_SUPPORTED" if T["T5_old_version"].get("bound_not_supported")
                                                 else "PASS" if bound == 0 else "FAIL"),
            "stale_replica_verifiable_accepted_0": "PASS" if rep6 == 0 else "FAIL", "stale_replica_accepted": rep6,
            "stale_replica_within_maxage_accepted_(bounded_freshness)": T["T6_stale_replica"]["6c_lag_lt_maxage_accepted"],
            "regression_suite": "PASS" if T["regression_exp5fB"]["all_pass"] else "FAIL",
            "restart_persisted_recovers": ("PASS" if T["T8_restart"]["8c_persisted_A_accepted"] == a.restart_batches
                                           and T["T8_restart"]["8c_persisted_R_accepted"] == 0 else "FAIL"),
            "restart_lost_state_safe_reject": ("PASS" if T["T8_restart"]["8a_lost_newkey_A_accepted"] == 0
                                               and T["T8_restart"]["8b_lost_samekey_A_accepted"] == 0 else "FAIL"),
        }
    R["verdicts"] = V_
    (out / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps(V_, indent=1))


if __name__ == "__main__":
    main()
