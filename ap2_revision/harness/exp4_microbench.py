"""Experiment 4 (no LLM, $0): cost of the authority-management mechanism itself, EDR-Direct vs EDS.

What is compared (one recovery = the user keeps the original conditions after a change event):
  EDR-Direct: revoke old entry; trusted surface obtains the user's confirmation (1 user ES256 signature, verified);
              AP2 sample signer issues a NEW open checkout + open payment mandate (assemble_and_sign_mandates,
              unmodified, agent-provider key); new hash registered active. The new mandate ids must then reach
              the agent/merchant/CP (counted as 1 distribution message; not executed here).
  EDS:        suspend entry; trusted surface obtains the user's confirmation (1 user ES256 signature on the resume
              request, verified by the registry); entry goes back to active. No new mandate.
Both use the same user-confirmation crypto so the difference is only what EDR re-issues.

Sections:
  A  per-recovery time and operation counts (in-process, warm), n reps
  B  k repeated change/recovery cycles per mandate: mandates stored, status-list entries, snapshot bytes
  C  managed mandates N in {1,100,1000,10000}: registry write time, snapshot bytes, gate check latency (HTTP)
  D  concurrent gate checks C in {1,10,50,100}: throughput and latency percentiles
  E  injected status-server delay {0,10,50,100,500} ms: gate check latency and decision

Writes results/exp4_microbench/RESULTS.json (refuses to overwrite). Run with the AP2 venv python.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import sys
import threading
import time
import tracemalloc
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "results" / "exp4_microbench"
AP2 = Path(os.environ.get("AP2_ROOT", r"C:\ct\external\ap2_upstream\AP2"))
TMP = OUT / "temp-db"
if __name__ == "__main__" and (OUT / "RESULTS.json").exists():
    sys.exit(f"{OUT / 'RESULTS.json'} exists; refusing to overwrite")
TMP.mkdir(parents=True, exist_ok=True)
SRC_DB = sorted((HERE.parent / "results" / "exp2_live_pilot" / "runs" / "AP2-EDS").glob("H7_conditional_v1_r1/temp-db"))[0]
for f in ("agent_provider_signing_key.pem", "agent_provider_signing_key.pub", "agent_signing_key.pem", "agent_signing_key.pub",
          "merchant_signing_key.pem", "merchant_signing_key.pub"):
    shutil.copy(SRC_DB / f, TMP / f)
os.environ.update({"TEMP_DB_DIR": str(TMP), "AGENT_PUBLIC_KEY_PATH": str(TMP / "agent_signing_key.pub"),
                   "MERCHANT_SIGNING_KEY_PATH": str(TMP / "merchant_signing_key.pem"), "FLOW": "card"})
SRC = AP2 / "code" / "samples" / "python" / "src"
sys.path[:0] = [str(HERE), str(AP2 / "code" / "sdk" / "python"), str(SRC), str(SRC / "roles" / "shopping_agent_v2")]

from jwcrypto import jwk  # noqa: E402

from eds_registry import MandateRegistry, sign_resume  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402
from shopping_agent import mandate_tools as MT  # noqa: E402

PORT = 8191
REQ = json.loads(next(l for l in open(HERE.parent / "results" / "exp2_live_pilot" / "results.jsonl", encoding="utf-8")
                      if '"mandate_request_1": {' in l))
REQ = {k: REQ["mandate_request_1"][k] for k in ("item_id", "item_name", "price_cap", "qty", "matches")}


def q(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 4)


def pct(xs):
    return {"n": len(xs), "mean": round(statistics.mean(xs), 4), "p50": q(xs, .5), "p95": q(xs, .95), "p99": q(xs, .99)}


class Env:
    def __init__(self, policy):
        self.srv = StatusServer(PORT).start()
        self.user = jwk.JWK.generate(kty="EC", crv="P-256")
        self.reg = MandateRegistry(self.srv, policy, user_pub=jwk.JWK.from_json(self.user.export_public()))
        self.gate = StatusGateV2("R3a+", f"http://127.0.0.1:{PORT}/status", self.srv.pub, max_age_s=1.0, timeout_s=2.0)

    def close(self):
        self.gate.stop(); self.srv.stop(); self.srv.httpd.server_close()


def ap2_sign():
    out = MT.assemble_and_sign_mandates(dict(REQ))
    size = sum((TMP / f"{out[k]}.sdjwt").stat().st_size for k in ("open_checkout_mandate", "open_payment_mandate"))
    return out, size


# ---------------------------------------------------------------------------------------------------------- A
def section_a(reps):
    res = {}
    for policy in ("EDR", "EDS"):
        e = Env(policy)
        t_total, t_sign, t_user, t_state, bytes_new = [], [], [], [], []
        try:
            for i in range(reps):
                out, _ = ap2_sign()                                    # the original mandate (not timed)
                h = out["open_checkout_hash"]
                e.reg.register(h, time.time() + 3600)
                (e.reg.revoke if policy == "EDR" else e.reg.suspend)(h)
                t0 = time.perf_counter()
                ta = time.perf_counter()
                req = sign_resume(e.user, h, e.reg.epoch(h))           # user confirmation on the trusted surface
                tb = time.perf_counter()
                if policy == "EDS":
                    e.reg.resume(req)                                   # verify + state write
                    tc = td = time.perf_counter()
                else:
                    from jwcrypto import jws  # noqa: PLC0415
                    t = jws.JWS(); t.deserialize(req); t.verify(e.reg.user_pub)   # same verification work as EDS
                    tc = time.perf_counter()
                    new, size = ap2_sign()                              # re-issue with the same constraints
                    td = time.perf_counter()
                    e.reg.register(new["open_checkout_hash"], time.time() + 3600)
                    bytes_new.append(size)
                te = time.perf_counter()
                t_total.append((te - t0) * 1000); t_user.append((tb - ta) * 1000)
                t_sign.append((td - tc) * 1000); t_state.append((te - td + (tc - tb if policy == "EDS" else 0)) * 1000)
            res[policy] = {"recovery_ms": pct(t_total), "user_confirmation_sign_ms": pct(t_user),
                           "mandate_signing_ms": pct(t_sign) if policy == "EDR" else 0.0,
                           "state_write_ms": pct(t_state),
                           "per_recovery_ops": {"user_signatures": 1, "signature_verifications": 1,
                                                "mandate_signatures_ap2": 2 if policy == "EDR" else 0,
                                                "new_mandates_stored": 2 if policy == "EDR" else 0,
                                                "new_mandate_bytes": round(statistics.mean(bytes_new)) if bytes_new else 0,
                                                "status_entries_added": 1 if policy == "EDR" else 0,
                                                "state_writes": 2 if policy == "EDR" else 1,
                                                "id_distribution_messages": 1 if policy == "EDR" else 0}}
        finally:
            e.close()
    return res


# ---------------------------------------------------------------------------------------------------------- B
def section_b():
    res = {}
    for k in (1, 5, 10, 20):
        row = {}
        for policy in ("EDR", "EDS"):
            e = Env(policy)
            try:
                for f in TMP.glob("open_*.sdjwt"):
                    f.unlink()
                out, _ = ap2_sign()
                h = out["open_checkout_hash"]
                e.reg.register(h, time.time() + 3600)
                t0 = time.perf_counter()
                for _ in range(k):
                    if policy == "EDS":
                        e.reg.suspend(h)
                        e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h)))
                    else:
                        e.reg.revoke(h)
                        out, _ = ap2_sign()
                        h = out["open_checkout_hash"]
                        e.reg.register(h, time.time() + 3600)
                ms = (time.perf_counter() - t0) * 1000
                row[policy] = {"total_ms": round(ms, 2), "mandate_files": len(list(TMP.glob("open_*.sdjwt"))),
                               "mandate_bytes": sum(p.stat().st_size for p in TMP.glob("open_*.sdjwt")),
                               "status_entries": len(e.srv.status), "snapshot_bytes": len(e.srv.snapshot()),
                               "transitions": len(e.reg.log)}
            finally:
                e.close()
        res[f"k={k}"] = row
    return res


# ---------------------------------------------------------------------------------------------------------- C
def section_c():
    res = {}
    for n in (1, 100, 1000, 10000):
        e = Env("EDS")
        try:
            tracemalloc.start()
            for i in range(n):
                e.reg.register(f"m{i:06d}" + "x" * 37, time.time() + 3600)   # 43-char ids, same length as AP2 hashes
            mem = tracemalloc.get_traced_memory()[1]; tracemalloc.stop()
            w = []
            for i in range(min(n, 200)):
                h = f"m{i:06d}" + "x" * 37
                t0 = time.perf_counter(); e.reg.suspend(h); e.reg.resume(sign_resume(e.user, h, e.reg.epoch(h)))
                w.append((time.perf_counter() - t0) * 1000)
            chk = []
            for i in range(50):
                ok, info = e.gate.check(f"m{i % n:06d}" + "x" * 37)
                chk.append(info["ms"])
            res[f"N={n}"] = {"suspend+resume_ms": pct(w), "snapshot_bytes": len(e.srv.snapshot()),
                             "gate_check_ms": pct(chk), "registry_peak_alloc_bytes": mem}
        finally:
            e.close()
    return res


# ---------------------------------------------------------------------------------------------------------- D
def section_d(n_mandates=1000, per_thread=40):
    res = {}
    for c in (1, 10, 50, 100):
        e = Env("EDS")
        try:
            for i in range(n_mandates):
                e.reg.register(f"m{i:06d}" + "x" * 37, time.time() + 3600)
            lat, errs, lock = [], 0, threading.Lock()

            def worker(seed):
                nonlocal errs
                for j in range(per_thread):
                    ok, info = e.gate.check(f"m{(seed * 31 + j) % n_mandates:06d}" + "x" * 37)
                    with lock:
                        lat.append(info["ms"])
                        errs += info["reason"] == "status_unavailable"
            th = [threading.Thread(target=worker, args=(s,)) for s in range(c)]
            t0 = time.perf_counter()
            for t in th:
                t.start()
            for t in th:
                t.join()
            wall = time.perf_counter() - t0
            res[f"C={c}"] = {"checks": len(lat), "throughput_per_s": round(len(lat) / wall, 1), "latency_ms": pct(lat),
                             "fail_closed_unavailable": errs}
        finally:
            e.close()
    return res


# ---------------------------------------------------------------------------------------------------------- E
def section_e():
    res = {}
    for d in (0, 10, 50, 100, 500):
        e = Env("EDS")
        try:
            e.reg.register("a" * 43, time.time() + 3600)
            e.reg.register("s" * 43, time.time() + 3600); e.reg.suspend("s" * 43)
            if d:
                e.srv.set_fault("delay", delay_s=d / 1000)
            lat, dec = [], []
            for i in range(20):
                ok, info = e.gate.check(("a" if i % 2 == 0 else "s") * 43)
                lat.append(info["ms"]); dec.append((i % 2 == 0, ok))
            res[f"delay={d}ms"] = {"gate_check_ms": pct(lat),
                                   "active_allowed": sum(ok for a, ok in dec if a), "suspended_allowed": sum(ok for a, ok in dec if not a)}
        finally:
            e.close()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=200)
    a = ap.parse_args()
    t0 = time.time()
    for _ in range(5):
        ap2_sign()                                                       # warm-up
    res = {"note": "in-process, warm; one machine; times exclude LLM and human response",
           "A_per_recovery": section_a(a.reps)}
    print("A", json.dumps(res["A_per_recovery"])[:800], flush=True)
    res["B_repeated_cycles"] = section_b(); print("B", res["B_repeated_cycles"], flush=True)
    res["C_managed_mandates"] = section_c(); print("C", json.dumps(res["C_managed_mandates"])[:800], flush=True)
    res["D_concurrency"] = section_d(); print("D", json.dumps(res["D_concurrency"])[:800], flush=True)
    res["E_status_delay"] = section_e(); print("E", json.dumps(res["E_status_delay"])[:800], flush=True)
    res["wall_s"] = round(time.time() - t0, 1)
    (OUT / "RESULTS.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    shutil.rmtree(TMP)
    print("wrote", OUT / "RESULTS.json")


if __name__ == "__main__":
    main()
