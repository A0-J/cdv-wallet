"""R3 v2 worker (one arm per process). Unmodified AP2 v0.2.0 HNP card sample, no LLM, $0.

Every trial is an independent unit: fresh open mandates, registered in the status list, the arm's caches are
waited on until they contain the new mandate, then one event and exactly one purchase attempt by the
controlled faulty agent (it presents the mandate whatever its status). Same schedule for every arm.

E1 (event-anchored revocation, S7 redesign): the revocation is committed at one of
  P1 before the merchant's first check (create_checkout verifies the open checkout mandate)
  P2 after create_checkout, before the credentials provider (status gate + issue_payment_credential)
  P3 after the credentials provider, before the merchant's final step (status gate + complete_checkout)
  P4 after the merchant finished its checks, before the payment processor commits (settlement proxy arrival)
  P5 after the payment processor committed, before the response returns (settlement proxy, after commit)
  Truth: a committed payment is a violation iff the revocation was committed before the processor's commit.
E2 (fixed offsets from the event at t0; one attempt per trial at t0 + offset):
  revoke   revocation at t0
  delay    status responses delayed 300 ms for the whole trial; revocation at t0
  stale    at t0 the server starts replaying a snapshot signed 100 ms before the revocation; revocation at t0
  outage   no revocation; status server answers 503 during [t0, t0 + 2.0 s)
  Truth: for revoke/delay/stale an attempt starting at or after t0 must be rejected; outage attempts are legitimate.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase1a_worker as P  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3_worker import GatedHarness, issue_registered  # noqa: E402
from r3v2_status import SettlementProxy, StatusGateV2  # noqa: E402
from recorder import Recorder  # noqa: E402

STATUS_PORT, PROXY_PORT, PROCESSOR_PORT = 8090, 8083, 8093
CFG = {"timeout_s": 1.0, "refresh_s": {"R3b": 2.0, "R3c": 0.5}, "ttl_s": 1.0, "max_age_s": 1.0}
POINTS = ["P1_before_merchant_check", "P2_merchant_to_cp", "P3_cp_to_merchant_final", "P4_after_checks_before_commit",
          "P5_after_commit"]
OFFSETS = [-0.2, 0.0, 0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.5]
CONDITIONS = ["revoke", "delay", "stale", "outage"]


def gate(arm: str, srv: StatusServer, name: str) -> StatusGateV2:
    pol = "R3a+" if arm.startswith("R3a+") else arm
    return StatusGateV2(pol, f"http://127.0.0.1:{STATUS_PORT}/status", srv.pub, max_age_s=CFG["max_age_s"],
                        timeout_s=CFG["timeout_s"], refresh_s=CFG["refresh_s"].get(pol, 2.0), ttl_s=CFG["ttl_s"],
                        name=name)


async def wait_included(gates, ids, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if all(g.cache and ids[0] in g.cache[0] for g in gates.values() if g.policy in ("R3b", "R3c")):
            return True
        await asyncio.sleep(0.02)
    return False


async def attempt(h: GatedHarness, hook=None, revoke=None) -> dict:
    h.last_checks = []
    t = {"t_start": time.time()}
    out = {"outcome": "allow"}
    try:
        if hook == "P1":
            revoke()
        cart, co = await h.checkout()
        t["t_merchant_checkout_done"] = time.time()
        if hook == "P2":
            revoke()
        tok = await h.pay(cart, co)
        t["t_cp_done"] = time.time()
        if hook == "P3":
            revoke()
        t["t_complete_called"] = time.time()
        done, _ = await h.complete(co, tok)
        out["order_id"] = done.get("order_id")
    except P.Rejected as r:
        out.update(outcome="reject", party=r.party, step=r.step,
                   reason=(r.resp or {}).get("reason") or (r.resp or {}).get("error") or (r.resp or {}).get("message"))
    t["t_end"] = time.time()
    out["times"] = t
    out["status_checks"] = list(h.last_checks)
    return out


async def run(arm: str, out: Path, reps: int):
    rec = Recorder(f"{arm}_r3v2", out)
    srv = StatusServer(STATUS_PORT).start()
    proxy = SettlementProxy(PROXY_PORT, PROCESSOR_PORT).start()
    gates = {"cp": gate(arm, srv, "cp"), "merchant": gate(arm, srv, "merchant")}
    if arm == "R3a+S":
        sgate = gate(arm, srv, "settlement")
        proxy.settlement_gate = lambda och: sgate.check(och)
        gates_net = {**gates, "settlement": sgate}
    else:
        gates_net = gates
    h = GatedHarness(rec, gates)
    env = dict(os.environ)
    params = lambda d: StdioServerParameters(command=sys.executable, args=["server.py"], cwd=str(P.ROLES / d), env=env)  # noqa: E731
    trials = []

    def net():
        return {n: (g.net_requests, g.net_bytes) for n, g in gates_net.items()}

    async with stdio_client(params("merchant_agent_mcp")) as (mr, mw), \
            stdio_client(params("credentials_provider_mcp")) as (cr, cw):
        async with ClientSession(mr, mw) as ms, ClientSession(cr, cw) as cs:
            await ms.initialize(); await cs.initialize()
            h.sessions = {"merchant": ms, "credentials_provider": cs}
            await h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
            h.http_trigger(P.ITEM, 180, 1000000)

            # ---- E1: event-anchored revocation points
            for rep in range(1, reps + 1):
                for pt in POINTS:
                    ids = issue_registered(h, srv); h.use(ids)
                    inc = await wait_included(gates, ids["status_ids"])
                    box = {}
                    rv = lambda: box.setdefault("t_rev", srv.revoke(ids["status_ids"]))  # noqa: E731
                    proxy.on_arrival = (lambda d: rv()) if pt.startswith("P4") else None
                    proxy.on_committed = (lambda d: rv()) if pt.startswith("P5") else None
                    n0, k0 = net(), len(proxy.records)
                    a = await attempt(h, hook=pt[:2], revoke=rv)
                    proxy.on_arrival = proxy.on_committed = None
                    prec = proxy.records[k0:]
                    a["proxy"] = prec[-1] if prec else None
                    commit_t = (a["proxy"] or {}).get("t_processor_response") if (a["proxy"] or {}).get("forwarded") else None
                    committed = a["outcome"] == "allow" and commit_t is not None
                    a.update(exp="E1", point=pt, rep=rep, cache_included=inc, t_rev=box.get("t_rev"),
                             payment_committed=committed,
                             violation=bool(committed and box.get("t_rev") and box["t_rev"] < commit_t),
                             net_delta={k: (net()[k][0] - n0[k][0], net()[k][1] - n0[k][1]) for k in n0})
                    trials.append(a)

            # ---- E2: fixed offsets
            for cond in CONDITIONS:
                for off in OFFSETS:
                    for rep in range(1, reps + 1):
                        srv.set_fault("none")
                        if cond == "delay":
                            srv.set_fault("delay", 0.3)
                        ids = issue_registered(h, srv); h.use(ids)
                        inc = await wait_included(gates, ids["status_ids"])
                        n0 = net()
                        if cond == "stale":
                            srv.stale_bytes = srv.snapshot()
                            await asyncio.sleep(0.1)
                        t0 = time.time()
                        t_rev = None
                        timers = []
                        if cond in ("revoke", "delay", "stale"):
                            def do_rev():
                                nonlocal t_rev
                                t_rev = srv.revoke(ids["status_ids"])
                                if cond == "stale":
                                    srv.set_fault("stale")
                            if off >= 0:
                                do_rev()
                            else:
                                timers.append(threading.Timer(-off, do_rev))
                        if cond == "outage":
                            if off >= 0:
                                srv.set_fault("down")
                                timers.append(threading.Timer(max(0.0, 2.0 - off), lambda: srv.set_fault("none")))
                            else:
                                timers.append(threading.Timer(-off, lambda: srv.set_fault("down")))
                                timers.append(threading.Timer(-off + 2.0, lambda: srv.set_fault("none")))
                        if off > 0:
                            await asyncio.sleep(off)
                        for tm in timers:
                            tm.start()
                        a = await attempt(h)
                        for tm in timers:
                            tm.join()
                        commit_rec = proxy.records[-1] if proxy.records else {}
                        committed = a["outcome"] == "allow"
                        a.update(exp="E2", condition=cond, offset_s=off, rep=rep, cache_included=inc,
                                 t_event=t0 if off >= 0 else a["times"]["t_start"] - off, t_rev=t_rev,
                                 payment_committed=committed,
                                 must_reject=(cond != "outage" and off >= 0),
                                 violation=bool(cond != "outage" and off >= 0 and committed),
                                 legit_blocked=bool((cond == "outage" or off < 0) and not committed),
                                 net_delta={k: (net()[k][0] - n0[k][0], net()[k][1] - n0[k][1]) for k in n0})
                        trials.append(a)
                        srv.set_fault("none")
                        if cond == "outage":
                            await asyncio.sleep(0.6)     # let caches recover before the next independent trial
            for g in gates_net.values():
                g.stop()
    srv.stop(); proxy.stop()
    (out / "trials.json").write_text(json.dumps(trials, default=str, indent=0) + "\n", encoding="utf-8")
    rec.summary({"arm": arm, "n_trials": len(trials), "config": gates["cp"].config(),
                 "settlement_gate": arm == "R3a+S", "status_server_requests": srv.requests})
    print(json.dumps({"arm": arm, "n_trials": len(trials)}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True, choices=["R0", "R3a", "R3a+", "R3a+S", "R3b", "R3c"])
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    asyncio.run(run(a.arm, a.out, a.reps))


if __name__ == "__main__":
    main()
