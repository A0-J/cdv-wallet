"""exp5i: $0 fault-injection on the status path (loopback HTTP, real NonceStatusServer/BoundGate code, no AP2, no LLM).

Fixed behaviour, mechanism only (FAULT_INJECTION_PLAN.md F1, F2, F7). Results do not generalise to live agents.
F1 concurrent payments with ONE active mandate: N simultaneous gate checks. A status gate is not consume-once, so all
   pass; with a consume-once ledger (SetNX on the checkout-mandate hash, the common element taken from
   arXiv 2602.06345) exactly one passes.
F2 revocation during an in-flight payment (check -> commit window w, the measured AP2 window was 0.40-0.48 s, exp5e):
   revoke at a uniform random time in [0, w + 0.1]. Counts commits that happen after the revoke. Policies:
   single check (check at start) vs re-check immediately before commit.
F7 status service restart with in-memory state: after restart every id is unknown -> gate fails closed (availability
   loss, no safety loss). Shows that the registry must be persisted; not a design claim.
"""
from __future__ import annotations

import argparse
import json
import random
import socket
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from r3n_status import BoundGate, NonceStatusServer  # noqa: E402


def free(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


class ConsumeOnce:
    def __init__(self):
        self.used, self.lock = set(), threading.Lock()

    def setnx(self, k):
        with self.lock:
            if k in self.used:
                return False
            self.used.add(k)
            return True


def f1(url, srv, n):
    out = {}
    for mode in ("status_gate_only", "status_gate_plus_consume_once"):
        mid = f"f1-{mode}"
        srv.register([mid])
        gate, co = BoundGate(url, srv.pub, max_age_s=1.0), ConsumeOnce()
        barrier, res = threading.Barrier(n), []

        def pay():
            barrier.wait()
            ok, info = gate.check(mid)
            if ok and mode.endswith("consume_once"):
                ok = co.setnx(mid)
            res.append(ok)
        ts = [threading.Thread(target=pay) for _ in range(n)]
        [t.start() for t in ts]; [t.join() for t in ts]
        out[mode] = {"concurrent_payments": n, "accepted": sum(res)}
    return out


def f2(url, srv, trials, w, rnd):
    out = {}
    for policy in ("single_check", "recheck_before_commit"):
        gate = BoundGate(url, srv.pub, max_age_s=1.0)
        res, lock = [], threading.Lock()

        def trial(i):
            mid = f"f2-{policy}-{i}"
            srv.register([mid])
            t_rev = rnd.uniform(0, w + 0.1)
            t0 = time.time()
            threading.Timer(t_rev, lambda: srv.revoke([mid])).start()
            ok, _ = gate.check(mid)
            if ok:
                time.sleep(w)
                if policy == "recheck_before_commit":
                    ok, _ = gate.check(mid)
            t_commit = time.time()
            rev_at = srv.revoked_at.get(mid)
            with lock:
                res.append({"committed": ok, "revoked_before_commit": rev_at is not None and rev_at < t_commit,
                            "revoke_offset_s": round(t_rev, 3), "commit_after_revoke": bool(ok and rev_at is not None
                                                                                            and rev_at < t_commit)})
        ths = []
        for i in range(trials):
            th = threading.Thread(target=trial, args=(i,)); th.start(); ths.append(th)
            if len(ths) % 40 == 0:
                [t.join() for t in ths]; ths = []
        [t.join() for t in ths]
        time.sleep(w + 0.2)
        n_rb = sum(r["revoked_before_commit"] for r in res)
        n_bad = sum(r["commit_after_revoke"] for r in res)
        out[policy] = {"trials": len(res), "w_s": w, "revoked_before_commit": n_rb, "committed_after_revoke": n_bad,
                       "committed_after_revoke_among_revoked": round(n_bad / n_rb, 3) if n_rb else None,
                       "committed_total": sum(r["committed"] for r in res)}
    return out


def f7(port, mids):
    srv = NonceStatusServer(port).start()
    srv.register(mids)
    gate = BoundGate(f"http://127.0.0.1:{port}/bound", srv.pub)
    before = [gate.check(m)[0] for m in mids]
    srv.stop(); srv.httpd.server_close()
    during = [gate.check(m)[1]["reason"] for m in mids]
    srv2 = NonceStatusServer(port).start()      # restarted, in-memory state lost, NEW signing key
    gate_old_key = BoundGate(f"http://127.0.0.1:{port}/bound", srv.pub)
    gate_new_key = BoundGate(f"http://127.0.0.1:{port}/bound", srv2.pub)
    after_old = [gate_old_key.check(m)[1]["reason"] for m in mids]
    after_new = [gate_new_key.check(m)[1]["reason"] for m in mids]
    srv2.stop(); srv2.httpd.server_close()
    return {"before_accepted": sum(before), "during_outage": during[:1] + [f"x{len(during)}"],
            "after_restart_old_pinned_key": after_old[:1], "after_restart_new_key": after_new[:1],
            "note": "fail closed throughout; availability needs a persisted registry and key"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8191)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--w", type=float, default=0.44)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "exp5i_faults"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    assert free(a.port) and free(a.port + 1), "port in use"
    srv = NonceStatusServer(a.port).start()
    url = f"http://127.0.0.1:{a.port}/bound"
    res = {"F1": f1(url, srv, a.n), "F2": f2(url, srv, a.trials, a.w, random.Random(a.seed))}
    srv.stop(); srv.httpd.server_close()
    res["F7"] = f7(a.port + 1, ["f7-a", "f7-b"])
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
