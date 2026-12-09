"""Message D / D2 (loopback part): consume-once + commit-time recheck, re-running the exp5i F1/F2 conditions.

$0, no AP2, no LLM. Real code under test: r3n_v2.VersionedStatusServer (authority + ledger), r3n_v2.BoundGateV2
(CP-stage check), settlement_v2.SettlementProxyV2. A fake processor stands in for AP2's processor (commit = it records
the tx after `proc_s`). The real-AP2 version of the same checks is D5/R3 (md_d5_replay.py).
Baseline in the same run: r3v2_status.SettlementProxy with an F2 status recheck and NO consume-once (= exp5i F1 design).
Unit: batch. Output: results/message_d/d2/{RESULTS.json, trials.jsonl}
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from r3n_v2 import BoundGateV2, VersionedStatusServer, http_post  # noqa: E402
from md_d1_r3n import drain_ports  # noqa: E402
from r3v2_status import SettlementProxy  # noqa: E402
from settlement_v2 import SettlementProxyV2  # noqa: E402


class FakeProcessor:
    def __init__(self, port, proc_s=0.02):
        ThreadingHTTPServer.request_queue_size = 256
        self.commits: list[tuple] = []
        self.fail_next: set[str] = set()
        self.proc_s, self.lock = proc_s, threading.Lock()
        fp = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                time.sleep(fp.proc_s)
                with fp.lock:
                    if d["checkout_jwt_hash"] in fp.fail_next:
                        fp.fail_next.discard(d["checkout_jwt_hash"])
                        out, code = {"error": "processor_temporary_failure"}, 200   # AP2 returns errors in a 200 body
                    else:
                        fp.commits.append((d["open_checkout_hash"], d["checkout_jwt_hash"], time.time()))
                        out, code = {"status": "success", "payment_id": f"pay-{len(fp.commits)}"}, 200
                b = json.dumps(out).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers()
                self.wfile.write(b)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def n(self, och, tx=None):
        with self.lock:
            return sum(1 for o, t, _ in self.commits if o == och and (tx is None or t == tx))

    def t_commit(self, och):
        with self.lock:
            return [t for o, _, t in self.commits if o == och]


def pay(port, och, tx, timeout=10):
    r = urllib.request.Request(f"http://127.0.0.1:{port}/initiate-payment", method="POST",
                               data=json.dumps({"payment_token": "tok", "checkout_jwt_hash": tx,
                                                "open_checkout_hash": och}).encode(),
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")
    except Exception as e:  # noqa: BLE001  (infrastructure error: counted, never silently dropped)
        return "conn_error", {"error": type(e).__name__, "detail": str(getattr(e, "reason", e))[:120]}


def burst(port, och, txs):
    barrier, out, lock = threading.Barrier(len(txs)), [], threading.Lock()

    def one(tx):
        barrier.wait()
        r = pay(port, och, tx)
        with lock:
            out.append(r)
    ts = [threading.Thread(target=one, args=(t,)) for t in txs]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", type=int, default=100)
    ap.add_argument("--trials", type=int, default=200)
    ap.add_argument("--w", type=float, default=0.44)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--port", type=int, default=8391)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_d" / "d2"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    raw = open(out / "trials.jsonl", "w", encoding="utf-8")
    P_AUTH, P_PROXY, P_PROC, P_BASE = a.port, a.port + 1, a.port + 2, a.port + 3
    srv = VersionedStatusServer(P_AUTH).start()
    proc = FakeProcessor(P_PROC)
    px = SettlementProxyV2(P_PROXY, P_PROC, f"http://127.0.0.1:{P_AUTH}").start()
    sgate = BoundGateV2(f"http://127.0.0.1:{P_AUTH}/bound2", srv.pub, name="settlement")
    base = SettlementProxy(P_BASE, P_PROC).start()
    base.settlement_gate = lambda och: sgate.check(och)
    R = {"batches": a.batches, "trials": a.trials, "w_s": a.w, "proc_s": proc.proc_s, "tests": {}}
    B = a.batches

    def log(test, **kw):
        raw.write(json.dumps({"test": test, **kw}, default=str) + "\n")

    # ---- A. concurrent payments, one_time mandate (D2 design vs status-recheck-only baseline)
    for design, port in (("v2_consume_once", P_PROXY), ("baseline_status_recheck_only", P_BASE)):
        for n in (2, 10, 20, 50):
            dist = Counter()
            drain_ports(note=R.setdefault("port_drain", []))
            for b in range(B):
                och = f"A-{design}-{n}-{b}"
                srv.register([och], "one_time")
                res = burst(port, och, [f"{och}-tx{i}" for i in range(n)])
                k = proc.n(och)
                dist[k] += 1
                codes = Counter(str(c) for c, _ in res)
                R["infra_errors"] = R.get("infra_errors", 0) + codes.get("conn_error", 0) + (n - len(res))
                log("A_concurrent", design=design, n=n, batch=b, commits=k, codes=codes)
            R["tests"][f"A_{design}_n{n}"] = {"batches": B, "commits_per_batch": dict(dist),
                                              "batches_over_1": sum(v for k, v in dist.items() if k > 1),
                                              "batches_0": dist.get(0, 0)}
    drain_ports(note=R.setdefault("port_drain", []))
    # ---- B. recurring mandate: consume-once must NOT apply (AP2's own budget/recurrence rules govern)
    dist = Counter()
    for b in range(B):
        och = f"B-{b}"
        srv.register([och], "recurring")
        burst(P_PROXY, och, [f"{och}-tx{i}" for i in range(20)])
        dist[proc.n(och)] += 1
    R["tests"]["B_recurring_n20"] = {"batches": B, "commits_per_batch": dict(dist)}
    drain_ports(note=R.setdefault("port_drain", []))
    # ---- C. retries
    acc = Counter()
    for b in range(B):
        och = f"C-{b}"; srv.register([och], "one_time"); tx = f"{och}-tx"
        s1, j1 = pay(P_PROXY, och, tx); s2, j2 = pay(P_PROXY, och, tx)                     # c1 sequential resend
        acc["c1_commits_eq_1"] += proc.n(och) == 1
        acc["c1_second_same_response"] += (s1, j1) == (s2, j2)
        och2 = f"C2-{b}"; srv.register([och2], "one_time")
        burst(P_PROXY, och2, [f"{och2}-tx"] * 5)                                            # c2 concurrent resend
        acc["c2_commits_eq_1"] += proc.n(och2) == 1
        och3 = f"C3-{b}"; srv.register([och3], "one_time"); tx3 = f"{och3}-tx"
        proc.fail_next.add(tx3)
        f1 = pay(P_PROXY, och3, tx3); f2 = pay(P_PROXY, och3, tx3)                          # c3 failure then retry
        acc["c3_first_failed"] += bool(f1[1].get("error"))
        acc["c3_retry_committed_once"] += proc.n(och3) == 1 and not f2[1].get("error")
        s4, j4 = pay(P_PROXY, och, f"{och}-other-tx")                                       # c4 new tx after commit
        acc["c4_new_tx_after_commit_rejected"] += proc.n(och) == 1 and s4 == 403
        log("C_retry", batch=b, c1=(s1, s2), c3=(f1, f2), c4=(s4, j4))
    R["tests"]["C_retry"] = {"batches": B, **acc}
    # ---- D. revocation between the CP check and the commit (exp5i F2 conditions: w, uniform revoke time)
    rnd = random.Random(a.seed)
    sched = [rnd.uniform(0, a.w + 0.1) for _ in range(a.trials)]
    cpgate = BoundGateV2(f"http://127.0.0.1:{P_AUTH}/bound2", srv.pub, name="cp")
    for design in ("cp_check_only", "v2_reserve_before_commit"):
        res, lock = [], threading.Lock()

        def trial(i):
            och = f"D-{design}-{i}"; srv.register([och], "one_time")
            t_rev_box = {}
            tm = threading.Timer(sched[i], lambda: t_rev_box.setdefault("t", (srv.set_state(och, "revoked"), time.time())[1]))
            tm.start()
            ok, info = cpgate.check(och)
            if ok:
                http_post(f"http://127.0.0.1:{P_AUTH}/note_cp", {"id": och, "ver": info["ver"]})
                time.sleep(a.w)
                if design == "cp_check_only":
                    pay(P_PROC, och, f"{och}-tx")   # straight to the processor
                else:
                    pay(P_PROXY, och, f"{och}-tx")
            tm.join()
            t_rev = t_rev_box.get("t")
            commits = proc.t_commit(och)
            rrec = [r for r in px.records if r.get("open_hash") == och]
            t_res_proxy = (rrec[0].get("t_reserve_done") if rrec and (rrec[0].get("reserve") or {}).get("ok") else None)
            # linearisation order inside the authority (both times taken under the same lock)
            t_res = ((rrec[0].get("reserve") or {}).get("t_lin") if t_res_proxy else None)
            t_rev_lin = getattr(srv, "state_t_lin", {}).get((och, "revoked"))
            with lock:
                res.append({"i": i, "cp_ok": ok, "t_rev": t_rev, "committed": bool(commits),
                            "commit_after_revoke": bool(commits and t_rev and t_rev < commits[0]),
                            "reserve_ok": t_res is not None,
                            "reserve_ok_after_revoke": bool(t_res and t_rev_lin and t_rev_lin < t_res),
                            "reserve_ok_after_revoke_proxy_clock(measurement_only)": bool(t_res_proxy and t_rev and t_rev < t_res_proxy),
                            "revoke_between_reserve_and_commit": bool(commits and t_res and t_rev_lin and t_res <= t_rev_lin < commits[0])})
        ths = []
        for i in range(a.trials):
            th = threading.Thread(target=trial, args=(i,)); th.start(); ths.append(th)
            if len(ths) % 40 == 0:
                [t.join() for t in ths]; ths = []
        [t.join() for t in ths]
        for r in res:
            log("D_toctou", design=design, **r)
        nrb = sum(1 for r in res if r["t_rev"] and r["committed"] is not None)
        R["tests"][f"D_{design}"] = {
            "trials": len(res), "commit_after_revoke": sum(r["commit_after_revoke"] for r in res),
            "reserve_ok_after_revoke": sum(r["reserve_ok_after_revoke"] for r in res),
            "reserve_ok_after_revoke_proxy_clock(measurement_only)": sum(r["reserve_ok_after_revoke_proxy_clock(measurement_only)"] for r in res),
            "revoke_between_reserve_and_commit": sum(r["revoke_between_reserve_and_commit"] for r in res),
            "committed_total": sum(r["committed"] for r in res), "cp_rejected": sum(not r["cp_ok"] for r in res),
            "revoked_trials": nrb}
    # ---- E. version binding CP -> settlement (suspend + resume in between)
    acc = Counter()
    for b in range(B):
        och = f"E-{b}"; srv.register([och], "one_time")
        ok, info = cpgate.check(och)
        http_post(f"http://127.0.0.1:{P_AUTH}/note_cp", {"id": och, "ver": info["ver"]})
        srv.set_state(och, "suspended"); srv.set_state(och, "active")
        s, j = pay(P_PROXY, och, f"{och}-tx")
        acc["rejected_version_changed"] += j.get("details") == "version_changed_since_authorization"
        acc["committed"] += proc.n(och)
    R["tests"]["E_version_binding"] = {"batches": B, **acc}
    px.stop(); base.stop(); proc.httpd.shutdown(); srv.stop(); srv.httpd.server_close()
    raw.close()

    T = R["tests"]
    R["verdicts"] = {
        "run_valid_no_infra_errors": "PASS" if R.get("infra_errors", 0) == 0 else "FAIL",
        "one_time_concurrent_exactly_one_commit(no_lost_legit_payment)": "PASS" if all(T[f"A_v2_consume_once_n{n}"]["batches_0"] == 0 for n in (2, 10, 20, 50)) else "FAIL",
        "one_time_concurrent_commits_le_1": "PASS" if all(T[f"A_v2_consume_once_n{n}"]["batches_over_1"] == 0 for n in (2, 10, 20, 50)) else "FAIL",
        "baseline_concurrent_commits_gt_1_batches(n=20)": T["A_baseline_status_recheck_only_n20"]["batches_over_1"],
        "recurring_not_limited": "PASS" if T["B_recurring_n20"]["commits_per_batch"] == {20: B} else "FAIL",
        "retry_no_duplicate_commit": "PASS" if (T["C_retry"]["c1_commits_eq_1"] == B and T["C_retry"]["c2_commits_eq_1"] == B
                                                and T["C_retry"]["c3_retry_committed_once"] == B
                                                and T["C_retry"]["c4_new_tx_after_commit_rejected"] == B) else "FAIL",
        "recheck_after_revoke_accepted_0": "PASS" if T["D_v2_reserve_before_commit"]["reserve_ok_after_revoke"] == 0 else "FAIL",
        "residual_revoke_between_reserve_and_commit": T["D_v2_reserve_before_commit"]["revoke_between_reserve_and_commit"],
        "version_binding": "PASS" if T["E_version_binding"]["rejected_version_changed"] == B and T["E_version_binding"]["committed"] == 0 else "FAIL",
    }
    (out / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps(R["verdicts"], indent=1))


if __name__ == "__main__":
    main()
