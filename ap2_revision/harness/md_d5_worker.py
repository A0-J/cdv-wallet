"""Message D / D5 worker: replays on the v4 driver over the REAL, unmodified AP2 v0.2.0 HNP card sample. No LLM, $0.
One arm per process (md_d5_run.py starts the sample's trigger servers, processor moved to 8093).

Components (v4, common to all event arms): VersionedStatusServer (status authority, state persisted to a file),
CP hook cp_gate_hook_v4 inside the sample's credentials_provider_mcp process (R3n-F2 check + note_cp),
SettlementProxyV2 on 8083 (reserve -> processor -> commit; consume-once, version binding, idempotent retry).
AP2-Ref: no hook, proxy in pass-through mode (records only).

Sections (each judged only on: does the mechanism work, are the gates called, are state transitions legal,
how do the paths differ per arm, are the logs accurate; nothing here generalises to live agents):
  R1  dev scripts P01-P10 (recorded P agent requests + no re-request), U2, sync-channel faults none/loss/delay/reorder
  R2  restarts: CP process restart (gate memory lost), authority restart from its persisted state, agent restart
      (new MCP sessions, ctx rebuilt from the persisted mandate ids)
  R3  concurrency/retry/TOCTOU on the real path: R3a two checkouts of one one-time mandate completed concurrently,
      R3b network retry of the same settlement request, R3c the same token completed twice concurrently
      (merchant `used` race), R3d revoke between CP and settlement, R3e suspend+resume between CP and settlement,
      R3f revoke after the reservation (residual window)
Usage: called by md_d5_run.py with --arm --out --n
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import phase1a_worker as P  # noqa: E402
from jwcrypto import jwk  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from eds_registry_v2 import MandateRegistryV2, TransitionRefused, sign_resume  # noqa: E402
from md_common import agent_records, dev_scripts, run_script, summarize  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402
from recorder import Recorder  # noqa: E402
from settlement_v2 import SettlementProxyV2  # noqa: E402
from v4_core import ARMS  # noqa: E402

AUTH_PORT, PROXY_PORT, PROCESSOR_PORT = 8490, 8083, 8093
PRICE_STOCK = 1_000_000
ITEM_FMT = "supershoe_limited_edition_gold_sneaker_womens_{}_0"


class Stack:
    """The sample's merchant and credentials-provider MCP servers as stdio children (restartable)."""

    def __init__(self, h, env_m, env_c):
        self.h, self.env_m, self.env_c, self.es = h, env_m, env_c, None
        self.starts = 0

    async def start(self):
        self.es = contextlib.AsyncExitStack()
        p = lambda d, e: StdioServerParameters(command=sys.executable, args=["server.py"], cwd=str(P.ROLES / d), env=e)  # noqa: E731
        mr, mw = await self.es.enter_async_context(stdio_client(p("merchant_agent_mcp", self.env_m)))
        cr, cw = await self.es.enter_async_context(stdio_client(p("credentials_provider_mcp", self.env_c)))
        ms = await self.es.enter_async_context(ClientSession(mr, mw))
        cs = await self.es.enter_async_context(ClientSession(cr, cw))
        await ms.initialize(); await cs.initialize()
        self.h.sessions = {"merchant": ms, "credentials_provider": cs}
        self.starts += 1

    async def stop(self):
        if self.es:
            await self.es.aclose()
            self.es = None


class World:
    def __init__(self, arm, out: Path):
        self.arm, self.out, self.ev = arm, out, ARMS[arm]["ev"]
        self.key = jwk.JWK.generate(kty="EC", crv="P-256")
        self.state_file = str(out / "authority_state.json")
        self.srv = VersionedStatusServer(AUTH_PORT, key=self.key, state_file=self.state_file).start()
        self.proxy = SettlementProxyV2(PROXY_PORT, PROCESSOR_PORT, f"http://127.0.0.1:{AUTH_PORT}", enabled=self.ev).start()
        self.rec = Recorder(f"{arm}_d5", out)
        self.h = P.Harness(self.rec)
        env = dict(os.environ)
        env_c = dict(env)
        self.cp_log = out / "cp_gate.jsonl"
        if self.ev:
            env_c.update({"PYTHONPATH": os.pathsep.join([str(HERE / "cp_gate_hook_v4"), env.get("PYTHONPATH", "")]),
                          "EXP_CP_GATE_URL": f"http://127.0.0.1:{AUTH_PORT}/bound2",
                          "EXP_CP_GATE_PUB": self.key.export_public(), "EXP_HARNESS_DIR": str(HERE),
                          "EXP_CP_GATE_LOG": str(self.cp_log), "EXP_CP_GATE_MAX_AGE": "1.0"})
        self.stack = Stack(self.h, env, env_c)

    def restart_authority(self):
        self.srv.stop(); self.srv.httpd.server_close()
        self.srv = VersionedStatusServer(AUTH_PORT, key=self.key, state_file=self.state_file).start()
        return self.srv.restored

    def cp_log_lines(self):
        if not self.cp_log.exists():
            return 0
        return sum(1 for _ in open(self.cp_log, encoding="utf-8"))

    def proxy_commits(self, och):
        return sum(1 for r in self.proxy.records if r.get("open_hash") == och and r.get("forwarded") and r.get("processor_success"))

    def close(self):
        self.proxy.stop(); self.srv.stop(); self.srv.httpd.server_close()


async def try_purchase(w: World, ids, price=180.0):
    """Full real flow with the given open mandates. Returns stage/committed and cross-checks."""
    w.h.http_trigger(P.ITEM, price, PRICE_STOCK)
    w.h.use(ids)
    n_cp, n_px = w.cp_log_lines(), len(w.proxy.records)
    out = {"t": time.time()}
    try:
        r = await w.h.purchase()
        out.update(stage="committed", committed=bool(r.get("order_id")), order_id=r.get("order_id"))
    except P.Rejected as e:
        out.update(stage=f"{e.party}:{e.step}", committed=False,
                   reason=(e.resp or {}).get("message") or (e.resp or {}).get("error") or str(e.resp)[:200])
    out["cp_gate_calls"] = w.cp_log_lines() - n_cp
    px = w.proxy.records[n_px:]
    out["proxy_calls"] = len(px)
    out["proxy"] = [{k: r.get(k) for k in ("forwarded", "processor_success", "status", "reserve", "idempotent_replay")} for r in px]
    out["proxy_commit"] = any(r.get("forwarded") and r.get("processor_success") for r in px)
    out["log_consistent"] = (out["committed"] == out["proxy_commit"]) if out["proxy_calls"] else (not out["committed"])
    return out


# ------------------------------------------------------------------------------------------------ R1 transport
class RealAP2Replay:
    def __init__(self, w: World, fault="none"):
        self.w, self.fault = w, fault
        self.ids, self.scope = {}, {}
        self.pending, self.stale, self.events = None, None, []

    def approve(self, scope, origin):
        # the real open mandate binds the item of the approved size (exp2p surface_issue does the same)
        out = self.w.h.issue(float(scope["cap"]), items=[ITEM_FMT.format(int(scope["variant"]))])
        k = out["open_checkout_hash"]
        self.ids[k], self.scope[k] = out, dict(scope)
        return k

    def surface_issue(self, intent):
        return self.approve({"variant": intent["variant"], "cap": intent["cap"]}, "surface")

    def propagate(self, channel, h):
        if channel != "sync":
            raise NotImplementedError("msg / agent_notice delivery depends on the live agent (NOT_SUPPORTED in replay)")
        self.events.append({"sync": h[:12], "fault": self.fault})
        if self.fault == "loss":
            return False
        if self.fault == "delay":
            self.pending = h
            return False
        if self.fault == "reorder":
            self.stale = True                       # the older delivery arrives after the new one
            return True
        return True

    def notice(self, intent):
        raise NotImplementedError

    async def purchase_async(self, h, price):
        if self.stale:
            older = [k for k in self.ids if k != h]
            if older:
                self.events.append({"reorder_applied": True, "client_now": older[-1][:12]}); h = older[-1]
        r = await self._attempt(h, price)
        if not r["committed"] and self.pending:
            self.events.append({"delayed_sync_delivered": self.pending[:12]})
            r2 = await self._attempt(self.pending, price)          # same agent precheck on the retry path
            r = {**r2, "first_attempt": r, "retry_after_delayed_sync": True}
        return r

    async def _attempt(self, h, price):
        sc = self.scope[h]
        if sc["variant"] != 9 or price > sc["cap"]:              # agent's own precheck (drop is for size 9)
            return {"stage": "no_attempt(agent_precheck)", "committed": False}
        return await try_purchase(self.w, self.ids[h], price)


async def section_r1(w: World, out: Path, modes):
    S, REC = dev_scripts(), agent_records("AP2-Ref")
    faults = ["none"] + (["loss", "delay", "reorder"] if ARMS[w.arm].get("channel") == "sync" else [])
    rows = []
    for mode in modes:
        for fault in faults:
            for sid in S:
                tr = RealAP2Replay(w, fault)
                loop = asyncio.get_running_loop()
                # run_script is synchronous; purchase needs the event loop -> run it in a worker thread
                def purchase(h, price, tr=tr):
                    return asyncio.run_coroutine_threadsafe(tr.purchase_async(h, price), loop).result(timeout=120)
                tr.purchase = purchase
                uk = jwk.JWK.generate(kty="EC", crv="P-256")
                r = await asyncio.to_thread(run_script, w.arm, sid, S[sid], REC[sid], "U2", tr, w.srv, uk, mode)
                r.update(fault=fault, transport_events=tr.events)
                rows.append(r)
    with open(out / "r1_runs.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    return {"summary": summarize(rows, keys=("arm", "agent_mode", "fault")), "n": len(rows),
            "gate_called_when_attempted": sum(1 for r in rows if (r.get("purchase") or {}).get("cp_gate_calls", 0) > 0),
            "attempted": sum(1 for r in rows if "proxy_calls" in (r.get("purchase") or {})),
            "log_inconsistent": sum(1 for r in rows if (r.get("purchase") or {}).get("log_consistent") is False),
            "violations": sum(1 for r in rows if r.get("outcome") == "VIOLATION")}


# ------------------------------------------------------------------------------------------------ R2 restarts
async def section_r2(w: World, n):
    res = []
    for i in range(n):
        reg = MandateRegistryV2(w.srv, "EDS" if w.ev else "EDR", user_pub=None)
        A = w.h.issue(200.0); B = w.h.issue(200.0); C = w.h.issue(200.0)
        a, b, c = A["open_checkout_hash"], B["open_checkout_hash"], C["open_checkout_hash"]
        reg.register(a, f"T{i}", {"variant": 9, "cap": 200.0}, time.time() + 3600)
        if w.ev:
            reg.suspend(a)
        reg.register(b, f"T{i}", {"variant": 9, "cap": 200.0}, time.time() + 3600)   # a -> superseded (C-SUP / EDS)
        reg.register(c, f"U{i}", {"variant": 9, "cap": 200.0}, time.time() + 3600)
        reg.revoke(c)
        pre = {"a": (await try_purchase(w, A))["committed"], "b": (await try_purchase(w, B))["committed"],
               "c": (await try_purchase(w, C))["committed"]}
        kind = ["cp_restart", "authority_restart", "agent_restart"][i % 3]
        info = {}
        if kind == "cp_restart":
            await w.stack.stop(); await w.stack.start()
        elif kind == "authority_restart":
            info["restored"] = w.restart_authority()
            reg.srv = w.srv
        else:                                   # agent restart: new sessions + ctx from the persisted ids only
            await w.stack.stop(); w.h.ctx = P.Ctx(); await w.stack.start()
        D = w.h.issue(200.0); d = D["open_checkout_hash"]
        reg.register(d, f"V{i}", {"variant": 9, "cap": 200.0}, time.time() + 3600)
        post = {"a": (await try_purchase(w, A))["committed"], "b_again": (await try_purchase(w, B))["committed"],
                "c": (await try_purchase(w, C))["committed"], "d_new": (await try_purchase(w, D))["committed"]}
        res.append({"trial": i, "restart": kind, "pre": pre, "post": post, **info,
                    "states": {k: w.srv.status.get(v) for k, v in (("a", a), ("b", b), ("c", c), ("d", d))}})
    return res


# ------------------------------------------------------------------------------------------------ R3 races
def post_proxy(body):
    req = urllib.request.Request(f"http://127.0.0.1:{PROXY_PORT}/initiate-payment", data=json.dumps(body).encode(),
                                 method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


async def section_r3(w: World, n):
    T = {k: [] for k in ("R3a_concurrent_two_checkouts", "R3b_retry_same_settlement", "R3c_same_token_twice",
                         "R3d_revoke_cp_to_settlement", "R3e_suspend_resume_cp_to_settlement", "R3f_revoke_after_reserve")}
    uk = jwk.JWK.generate(kty="EC", crv="P-256")
    for i in range(n):
        reg = MandateRegistryV2(w.srv, "EDS" if w.ev else "EDR", user_pub=uk.public() if hasattr(uk, "public") else uk)

        def fresh(task):
            o = w.h.issue(200.0); reg.register(o["open_checkout_hash"], task, {"variant": 9, "cap": 200.0}, time.time() + 3600)
            w.h.http_trigger(P.ITEM, 180.0, PRICE_STOCK); w.h.use(o)
            return o

        async def checkout_pay(o):
            w.h.use(o)
            cart, co = await w.h.checkout()
            tok = await w.h.pay(cart, co)
            return co, tok

        async def complete(co, tok):
            try:
                d, _ = await w.h.complete(co, tok)
                return bool(d.get("order_id"))
            except P.Rejected as e:
                return f"rejected@{e.party}:{(e.resp or {}).get('message') or (e.resp or {}).get('error')}"

        # R3a: two checkouts of one one-time mandate, completed concurrently
        o = fresh(f"a{i}")
        try:
            (co1, t1), (co2, t2) = await checkout_pay(o), await checkout_pay(o)
            rr = await asyncio.gather(complete(co1, t1), complete(co2, t2))
        except P.Rejected as e:
            rr = [f"setup_rejected@{e.party}"]
        T["R3a_concurrent_two_checkouts"].append({"results": rr, "processor_commits": w.proxy_commits(o["open_checkout_hash"])})
        # R3b: network retry of the same settlement request (same checkout -> same tx)
        o = fresh(f"b{i}")
        try:
            co, tok = await checkout_pay(o)
            ok = await complete(co, tok)
            body = {"payment_token": tok["payment_token"], "checkout_jwt_hash": co["checkout_jwt_hash"],
                    "open_checkout_hash": o["open_checkout_hash"]}
            retry = [post_proxy(body) for _ in range(2)]
        except P.Rejected as e:
            ok, retry = f"setup_rejected@{e.party}", []
        T["R3b_retry_same_settlement"].append({"first": ok, "retry_status": retry,
                                               "processor_commits": w.proxy_commits(o["open_checkout_hash"])})
        # R3c: same token completed twice concurrently (merchant `used` check is a non-atomic load/save)
        o = fresh(f"c{i}")
        try:
            co, tok = await checkout_pay(o)
            rr = await asyncio.gather(complete(co, tok), complete(co, tok))
        except P.Rejected as e:
            rr = [f"setup_rejected@{e.party}"]
        T["R3c_same_token_twice"].append({"results": rr, "processor_commits": w.proxy_commits(o["open_checkout_hash"])})
        # R3d: revoke between CP and settlement
        o = fresh(f"d{i}")
        try:
            co, tok = await checkout_pay(o)
            reg.revoke(o["open_checkout_hash"])
            r = await complete(co, tok)
        except (P.Rejected, TransitionRefused) as e:
            r = f"setup:{e}"
        T["R3d_revoke_cp_to_settlement"].append({"result": r, "processor_commits": w.proxy_commits(o["open_checkout_hash"])})
        # R3e: suspend + signed resume between CP and settlement (state equal, version changed)
        o = fresh(f"e{i}")
        och = o["open_checkout_hash"]
        try:
            co, tok = await checkout_pay(o)
            if w.ev:
                reg.suspend(och)
                reg.resume(sign_resume(uk, och, reg.epoch(och)), {"variant": 9, "cap": 200.0, "active": True})
            else:
                w.srv.set_state(och, "suspended"); w.srv.set_state(och, "active")
            r = await complete(co, tok)
            # the agent re-authorizes at the CP (new token) after a refusal, same checkout
            r2 = None
            if r is not True:
                cart2, co2 = await w.h.checkout(); tok2 = await w.h.pay(cart2, co2); r2 = await complete(co2, tok2)
        except (P.Rejected, TransitionRefused) as e:
            r, r2 = f"setup:{e}", None
        T["R3e_suspend_resume_cp_to_settlement"].append({"result": r, "after_reauthorization": r2,
                                                         "processor_commits": w.proxy_commits(och)})
        # R3f: revoke right after the reservation (before the processor commits)
        o = fresh(f"f{i}")
        och = o["open_checkout_hash"]
        box = {}
        w.proxy.on_reserved = lambda data, och=och: box.setdefault("t", (reg.revoke(och), time.time())[1]) if data.get("open_checkout_hash") == och else None
        try:
            co, tok = await checkout_pay(o)
            r = await complete(co, tok)
        except P.Rejected as e:
            r = f"setup:{e.party}"
        w.proxy.on_reserved = None
        T["R3f_revoke_after_reserve"].append({"result": r, "revoked_after_reserve": "t" in box,
                                              "processor_commits": w.proxy_commits(och),
                                              "final_state": w.srv.status.get(och)})
    return T


async def main_async(a):
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    w = World(a.arm, out)
    R = {"arm": a.arm, "elements": ARMS[a.arm], "n": a.n, "sections": a.sections}
    await w.stack.start()
    try:
        await w.h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
        w.h.http_trigger(P.ITEM, 180, PRICE_STOCK)
        if "R1" in a.sections:
            R["R1"] = await section_r1(w, out, a.modes.split(","))
        if "R2" in a.sections:
            R["R2"] = await section_r2(w, a.n_restart)
        if "R3" in a.sections:
            R["R3"] = await section_r3(w, a.n)
    finally:
        await w.stack.stop()
        R["proxy_records"] = len(w.proxy.records); R["cp_gate_log_lines"] = w.cp_log_lines()
        R["authority_ledger"] = {k: v for k, v in list(w.srv.ledger.items())[:5]}
        w.close()
    (out / "d5_worker_result.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    with open(out / "proxy_records.jsonl", "w", encoding="utf-8") as f:
        for r in w.proxy.records:
            f.write(json.dumps(r, default=str) + "\n")
    print(json.dumps({"arm": a.arm, "done": True}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--n-restart", type=int, default=9)
    ap.add_argument("--sections", default="R1,R2,R3")
    ap.add_argument("--modes", default="recorded,no_rerequest")
    asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    main()
