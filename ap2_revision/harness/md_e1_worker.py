"""Message E1 worker: settlement-proxy failure regression on the REAL AP2 sandbox path (unmodified AP2 v0.2.0 HNP card
sample, no LLM, $0). Started by md_e1_run.py (sample trigger servers, processor on 8093).

Components as in D5 event arms: VersionedStatusServer (authority, state persisted to a file), cp_gate_hook_v4 inside the
real CP process, SettlementProxyV2 on 8083 -- here as a separate OS process (md_e1_proxy_proc.py) that is killed.
Truth sources (independent of the proxy): processor log receipts ("Creating payment receipt"), authority ledger.

Conditions (each n trials, each trial = a fresh one-time mandate):
  C1 crash before reservation                C2 crash after reservation, before the processor request
  C3 crash after the processor request, before the ledger commit
  C4 crash after the ledger commit, before the response
  C5 normal completion, proxy restart, same transaction retried
  C6 normal completion, a different transaction (new checkout = new request id) on the same one-time mandate
In C1-C4, after the crash the proxy is restarted (no crash) and the harness (a) re-sends the SAME settlement request
(the merchant's network retry; the merchant itself cannot resend because AP2 marks the token `used` before POSTing),
then (b) the agent tries a NEW transaction on the same mandate through the real merchant. A crash phase that is not
reached in a trial is recorded as NOT_TESTED for that trial (never counted as success).
No new transaction protocol is added: whatever the existing reserve/commit design does is measured as is.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import phase1a_worker as P  # noqa: E402
from jwcrypto import jwk  # noqa: E402

from md_d5_worker import AUTH_PORT, PRICE_STOCK, PROCESSOR_PORT, PROXY_PORT, Stack  # noqa: E402
from phase1a_run import wait_port  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402
from recorder import Recorder  # noqa: E402

PHASE = {"C1": "before_reserve", "C2": "after_reserve_before_processor", "C3": "after_processor_before_commit",
         "C4": "after_commit_before_response", "C5": "none", "C6": "none"}


def receipts(logs: Path) -> int:
    p = logs / "merchant-payment-processor-mcp.log"
    if not p.exists():
        return 0
    return sum(1 for l in open(p, encoding="utf-8", errors="replace") if "Creating payment receipt" in l)


def post_proxy(body, timeout=30):
    req = urllib.request.Request(f"http://127.0.0.1:{PROXY_PORT}/initiate-payment", data=json.dumps(body).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:  # noqa: BLE001
            return e.code, {}
    except Exception as e:  # noqa: BLE001
        return "conn_error", {"error": type(e).__name__}


class ProxyProc:
    def __init__(self, out: Path):
        self.out, self.p = out, None
        self.log = out / "proxy_phases.jsonl"

    def start(self, crash_at="none"):
        self.p = subprocess.Popen([sys.executable, str(HERE / "md_e1_proxy_proc.py"), "--listen", str(PROXY_PORT),
                                   "--target", str(PROCESSOR_PORT), "--auth", f"http://127.0.0.1:{AUTH_PORT}",
                                   "--crash-at", crash_at, "--log", str(self.log)],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_port(PROXY_PORT, timeout=30)
        return self.p.pid

    def crashed(self, timeout=10.0):
        try:
            return self.p.wait(timeout) == 137
        except subprocess.TimeoutExpired:
            return False

    def stop(self):
        if self.p and self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(10)
            except subprocess.TimeoutExpired:
                self.p.kill(); self.p.wait(10)
        # wait until the port is free again
        end = time.time() + 30
        while time.time() < end:
            import socket  # noqa: PLC0415
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", PROXY_PORT)) != 0:
                    return
            time.sleep(0.1)


async def flow(h, o):
    """checkout + CP token through the real sample; returns (co, tok) or raises P.Rejected."""
    h.use(o)
    cart, co = await h.checkout()
    tok = await h.pay(cart, co)
    return co, tok


async def complete(h, co, tok):
    try:
        d, _ = await h.complete(co, tok)
        return {"ok": bool(d.get("order_id"))}
    except P.Rejected as e:
        return {"ok": False, "where": f"{e.party}:{e.step}",
                "msg": str((e.resp or {}).get("message") or (e.resp or {}).get("error"))[:300]}


async def trial(cond, i, h, srv, px: ProxyProc, logs: Path):
    och_o = h.issue(200.0)
    och = och_o["open_checkout_hash"]
    srv.register([och], "one_time")
    h.http_trigger(P.ITEM, 180.0, PRICE_STOCK)
    T = {"cond": cond, "i": i}
    r0 = receipts(logs)
    px.start(PHASE[cond])
    try:
        co, tok = await flow(h, och_o)
    except P.Rejected as e:
        px.stop()
        return {**T, "setup_failed": f"{e.party}:{e.step}"}
    body = {"payment_token": tok["payment_token"], "checkout_jwt_hash": co["checkout_jwt_hash"], "open_checkout_hash": och}
    T["first"] = await complete(h, co, tok)
    if cond in ("C1", "C2", "C3", "C4"):
        T["crash_reached"] = px.crashed()
        if not T["crash_reached"]:
            px.stop()
    else:
        px.stop()                                        # C5/C6: planned restart after a normal completion
        T["crash_reached"] = None
    T["after_first"] = {"receipts": receipts(logs) - r0, "ledger": dict(srv.ledger.get(och, {}))}
    T["reserved_after_first"] = any(e["state"] == "reserved" for e in srv.ledger.get(och, {}).values())
    px.start("none")
    try:
        if cond != "C6":
            st, js = post_proxy(body)                    # same transaction again (network retry)
            T["same_tx_retry"] = {"status": st, "details": js.get("details") or js.get("error"),
                                  "receipts": receipts(logs) - r0}
        if cond != "C5":
            try:                                         # a different transaction on the same one-time mandate
                co2, tok2 = await flow(h, och_o)
                T["new_tx"] = await complete(h, co2, tok2)
            except P.Rejected as e:
                T["new_tx"] = {"ok": False, "where": f"{e.party}:{e.step}"}
            T["new_tx"]["receipts"] = receipts(logs) - r0
    finally:
        px.stop()
    led = srv.ledger.get(och, {})
    T["final"] = {"receipts": receipts(logs) - r0,
                  "ledger_states": sorted(e["state"] for e in led.values()),
                  "ledger_committed": sum(e["state"] == "committed" for e in led.values()),
                  "permanent_reservation": sum(e["state"] == "reserved" for e in led.values()),
                  "mandate_status": srv.status.get(och)}
    T["final"]["duplicate_receipts"] = max(0, T["final"]["receipts"] - 1)
    T["final"]["ledger_matches_receipts"] = T["final"]["ledger_committed"] == T["final"]["receipts"]
    return T


async def main_async(a):
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    logs = Path(os.environ["LOGS_DIR"])
    key = jwk.JWK.generate(kty="EC", crv="P-256")
    srv = VersionedStatusServer(AUTH_PORT, key=key, state_file=str(out / "authority_state.json")).start()
    h = P.Harness(Recorder("e1", out))
    env = dict(os.environ)
    env_c = dict(env, PYTHONPATH=os.pathsep.join([str(HERE / "cp_gate_hook_v4"), env.get("PYTHONPATH", "")]),
                 EXP_CP_GATE_URL=f"http://127.0.0.1:{AUTH_PORT}/bound2", EXP_CP_GATE_PUB=key.export_public(),
                 EXP_HARNESS_DIR=str(HERE), EXP_CP_GATE_LOG=str(out / "cp_gate.jsonl"), EXP_CP_GATE_MAX_AGE="1.0")
    stack = Stack(h, env, env_c)
    await stack.start()
    px = ProxyProc(out)
    rows = []
    try:
        await h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
        with open(out / "trials.jsonl", "a", encoding="utf-8") as f:
            for cond in a.conds.split(","):
                for i in range(a.n):
                    t = await trial(cond, i, h, srv, px, logs)
                    rows.append(t)
                    f.write(json.dumps(t, default=str) + "\n"); f.flush()
    finally:
        px.stop()
        await stack.stop()
        srv.stop(); srv.httpd.server_close()
    print(json.dumps({"done": len(rows)}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--conds", default="C1,C2,C3,C4,C5,C6")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
