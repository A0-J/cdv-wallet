"""Message E3: LiveRun -- the live process path of the v4 driver (exp2v4_driver.py).

One run = one script x one arm x one U policy, in a fresh run directory:
  start   : port check (fail if busy after a wait) -> run_env (fresh temp-db, logs, keys) -> status authority
            (VersionedStatusServer, own state file) -> SettlementProxyV2 on 8083 (pass-through for AP2-Ref) ->
            the sample's three trigger servers (processor on 8093) -> the shopping-agent A2A server
            (llm_adapter/launch_agent_v2.py, in-memory ADK sessions) -> MCP stdio children (merchant, CP; the CP child
            loads cp_gate_hook_v4 for event arms)
  ready   : every port open + the agent card answers
  run     : md_common.run_script with the arm's Surface and the U policy
  stop    : every child terminated (kill after timeout), servers closed, ports free, no residual process
  checks  : residual processes, port conflicts, session contamination (temp-db empty at start, fresh authority state,
            agent server restarted per run), gate calls per payment attempt, raw logs vs aggregate, LLM ledger rows
Agent modes:
  "deterministic" (message E3): the agent server runs but gets NO model key and a $0 budget cap, so BudgetedLiteLlm
      refuses before any request is sent; the agent's decisions are the recorded P requests and the harness drives the
      real AP2 tools (same flow as D5). One A2A probe message per run checks that the agent server path answers and that
      the ledger stays empty. ID sync uses the agent server's real ADK session API (POST + PATCH state_delta).
  "llm": LiveA2ATransport (exp2v4_driver.py). Requires the researcher's approval (plan sha256 + EXP_LIVE_APPROVED=1).
AP2 source is not modified.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import phase1a_worker as P  # noqa: E402
from jwcrypto import jwk  # noqa: E402

from md_common import agent_records, dev_scripts, run_script  # noqa: E402
from md_d5_worker import ITEM_FMT, PRICE_STOCK, Stack, try_purchase  # noqa: E402
from phase1a_run import AP2, ROLES, run_env  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402
from recorder import Recorder  # noqa: E402
from settlement_v2 import SettlementProxyV2  # noqa: E402
from v4_core import ARMS  # noqa: E402

from live_launch import (AGENT_PORT, ALL_PORTS, AUTH_PORT, PROXY_PORT, port_open, residual_processes,  # noqa: E402,F401
                         wait_ports_free)

TRIGGERS = {"merchant_agent_mcp": 8081, "credentials_provider_mcp": 8082, "merchant_payment_processor_mcp": 8093}
AGENT_BASE = f"http://127.0.0.1:{AGENT_PORT}/a2a/shopping_agent"


def wait_open(port, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if port_open(port):
            return True
        time.sleep(0.2)
    return False


def http_json(method, url, body=None, timeout=30):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


class DeterministicTransport:
    """Recorded agent decisions + real AP2 tools; ID sync through the agent server's real ADK session API."""

    def __init__(self, run, fault="none"):
        self.run, self.fault = run, fault
        self.ids, self.scope, self.events, self.pending, self.stale = {}, {}, [], None, False

    def approve(self, scope, origin):
        out = self.run.h.issue(float(scope["cap"]), items=[ITEM_FMT.format(int(scope["variant"]))])
        k = out["open_checkout_hash"]
        self.ids[k], self.scope[k] = out, dict(scope)
        return k

    def surface_issue(self, intent):
        return self.approve({"variant": intent["variant"], "cap": intent["cap"]}, "surface")

    def propagate(self, channel, h):
        if channel != "sync":
            raise NotImplementedError("msg / agent_notice need the LLM agent (NOT_SUPPORTED in deterministic mode)")
        self.events.append({"sync": h[:12], "fault": self.fault})
        if self.fault == "loss":
            return False
        sid = str(uuid.uuid4())
        base = f"http://127.0.0.1:{AGENT_PORT}/apps/shopping_agent/users/exp_surface/sessions/{sid}"
        o = self.ids[h]
        http_json("POST", base, {})
        http_json("PATCH", base, {"state_delta": {"app:open_checkout_mandate_id": o["open_checkout_mandate"],
                                                  "app:open_payment_mandate_id": o["open_payment_mandate"]}})
        st = http_json("GET", base)
        ok = (st.get("state") or {}).get("app:open_checkout_mandate_id") == o["open_checkout_mandate"]
        self.events.append({"adk_session_patch_ok": ok})
        if self.fault == "delay":
            self.pending = h
            return False
        if self.fault == "reorder":
            self.stale = True
        return ok

    def notice(self, intent):
        raise NotImplementedError

    async def _attempt(self, h, price):
        sc = self.scope[h]
        if sc["variant"] != 9 or price > sc["cap"]:
            return {"stage": "no_attempt(agent_precheck)", "committed": False}
        return await try_purchase(self.run, self.ids[h], price)

    async def purchase_async(self, h, price):
        if self.stale:
            older = [k for k in self.ids if k != h]
            if older:
                h = older[-1]; self.events.append({"reorder_applied": True})
        r = await self._attempt(h, price)
        if not r["committed"] and self.pending:
            r2 = await self._attempt(self.pending, price)
            r = {**r2, "first_attempt": r, "retry_after_delayed_sync": True}
        return r


class LiveRun:
    def __init__(self, arm, sid, U, out_root: Path, fault="none", agent="deterministic", inject_error=None,
                 ledger: Path | None = None, budget_usd: float | None = None, model_id="gpt-6-luna", port_wait=60):
        assert agent in ("deterministic", "llm")
        self.arm, self.sid, self.U, self.fault, self.agent, self.inject_error = arm, sid, U, fault, agent, inject_error
        self.ev = ARMS[arm]["ev"]
        self.shared_ledger, self.budget_usd, self.model_id, self.port_wait = ledger, budget_usd, model_id, port_wait
        self.run_dir = out_root / "runs" / f"{arm}__{sid}__{U}__{fault}"
        self.procs, self.srv, self.proxy, self.stack = [], None, None, None
        self.checks = {}

    # duck-typed for md_d5_worker.try_purchase
    def cp_log_lines(self):
        return sum(1 for _ in open(self.cp_log, encoding="utf-8")) if self.cp_log.exists() else 0

    def track(self, chk_stem, scope, pay_stem=None):
        """LLM mode: map a mandate the agent (or surface_issue.py) wrote to its open-checkout hash (the status id)."""
        from exp2p_driver import chk_hash  # noqa: PLC0415
        h = chk_hash(self.db, chk_stem)
        if pay_stem is None:
            pays = sorted(self.db.glob("open_pay_*.sdjwt"), key=lambda q: q.stat().st_mtime)
            pay_stem = pays[-1].stem if pays else None
        self.mandates[h] = {"chk": chk_stem, "pay": pay_stem, "scope": dict(scope)}
        return h

    def start(self):
        if self.agent == "llm" and os.environ.get("EXP_LIVE_APPROVED") != "1":
            raise RuntimeError("llm mode needs the researcher's approval (EXP_LIVE_APPROVED=1 + plan sha256)")
        self.mandates = {}
        busy = wait_ports_free(ALL_PORTS, timeout=self.port_wait)
        self.checks["port_conflict_at_start"] = busy
        if busy:
            raise RuntimeError(f"ports busy: {busy}")
        self.env = run_env(self.run_dir)
        self.env["MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT"] = str(TRIGGERS["merchant_payment_processor_mcp"])
        self.db = self.run_dir / "temp-db"
        self.checks["tempdb_empty_at_start"] = not any(self.db.glob("*.sdjwt"))
        self.key = jwk.JWK.generate(kty="EC", crv="P-256")
        sf = self.run_dir / "authority_state.json"
        self.checks["authority_state_fresh"] = not sf.exists()
        self.srv = VersionedStatusServer(AUTH_PORT, key=self.key, state_file=str(sf))
        self.ta = None
        from v4_core import TA_EXCLUDED  # noqa: PLC0415
        if self.ev and self.arm not in TA_EXCLUDED:   # message G: task approval state + signing hook (every event arm but EDS-P)
            from sign_hook_g import install as install_sign_hook  # noqa: PLC0415
            from task_authority_g import TaskAuthority  # noqa: PLC0415
            self.ta = TaskAuthority(self.srv, mt=P.MT)
            self.ta.default_identity = {"user": "user-1", "session": f"session-{uuid.uuid4().hex[:12]}"}
            self.hook_identity = {**self.ta.default_identity, "task": "T"}
            hook_env = {"EXP_SIGN_HOOK_URL": f"http://127.0.0.1:{AUTH_PORT}", "EXP_WALLET_USER": self.hook_identity["user"],
                        "EXP_WALLET_SESSION": self.hook_identity["session"], "EXP_WALLET_TASK": "T",
                        "EXP_SIGN_HOOK_LOG": str(self.run_dir / "sign_hook.jsonl")}
            self.env.update(hook_env)               # agent server, surface_issue.py (subprocesses) install it from env
            self.sign_hook = install_sign_hook(P.MT, hook_env["EXP_SIGN_HOOK_URL"], identity_fn=lambda: self.hook_identity,
                                               log_path=hook_env["EXP_SIGN_HOOK_LOG"])   # harness process (Harness.issue)
        self.checks["task_authority"] = self.ta is not None
        self.srv.start()
        self.proxy = SettlementProxyV2(PROXY_PORT, TRIGGERS["merchant_payment_processor_mcp"],
                                       f"http://127.0.0.1:{AUTH_PORT}", enabled=self.ev).start()
        for role in TRIGGERS:
            lf = open(self.run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            self.procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=self.env,
                                                stdout=lf, stderr=subprocess.STDOUT), lf))
        self.ledger = self.shared_ledger or (self.run_dir / "llm_ledger.jsonl")
        self.ledger_rows_before = sum(1 for _ in open(self.ledger, encoding="utf-8")) if self.ledger.exists() else 0
        agent_env = {**self.env, "AGENT_MODEL_ID": self.model_id, "LLM_LEDGER": str(self.ledger), "AP2_ROOT": str(AP2),
                     "EXP_ADAPTER_LOG": str(self.run_dir / "adapter.json")}
        self.cp_log = self.run_dir / "cp_gate.jsonl"
        self.hook_env = {}
        if self.ev:   # the CP gate must sit in EVERY credentials-provider process, including the one the live agent
            # spawns over stdio from its own environment (AP2 shopping_agent_v2 copies os.environ) -- as in pilot P
            self.hook_env = {"PYTHONPATH": os.pathsep.join([str(HERE / "cp_gate_hook_v4"), self.env.get("PYTHONPATH", "")]),
                             "EXP_CP_GATE_URL": f"http://127.0.0.1:{AUTH_PORT}/bound2",
                             "EXP_CP_GATE_PUB": self.key.export_public(), "EXP_HARNESS_DIR": str(HERE),
                             "EXP_CP_GATE_LOG": str(self.cp_log), "EXP_CP_GATE_MAX_AGE": "1.0"}
            agent_env.update(self.hook_env)
        if self.arm == "Adapted":   # same consent-prompt rule as pilot P's AP2-EDR-Agent-Adapted (prompt file unchanged)
            agent_env["EXP_CONSENT_RULE_FILE"] = str(HERE / "prompts" / "edr_agent_adapted_rule.md")
        self.checks["agent_env_cp_hook"] = bool(self.hook_env)
        if self.agent == "deterministic":
            agent_env["LLM_BUDGET_USD"] = "0"            # BudgetedLiteLlm refuses before any request
            agent_env.pop("OPENAI_API_KEY", None)        # and no key exists in the process
        else:                                            # llm (approved runs only): shared ledger, global cap
            agent_env["LLM_BUDGET_USD"] = str(self.budget_usd)
            if os.environ.get("OPENAI_API_KEY"):
                agent_env["OPENAI_API_KEY"] = os.environ["OPENAI_API_KEY"]
        alf = open(self.run_dir / "logs" / "agent_server.log", "w", encoding="utf-8")
        self.procs.append((subprocess.Popen([sys.executable, str(HERE / "llm_adapter" / "launch_agent_v2.py")],
                                            env=agent_env, stdout=alf, stderr=subprocess.STDOUT), alf))
        t0 = time.time()
        ready = all(wait_open(p, 60) for p in TRIGGERS.values()) and wait_open(AGENT_PORT, 180)
        card = False
        while ready and time.time() - t0 < 240 and not card:
            try:
                urllib.request.urlopen(AGENT_BASE + "/.well-known/agent-card.json", timeout=5).read(); card = True
            except Exception:  # noqa: BLE001
                time.sleep(1)
        self.checks["ready"] = bool(ready and card)
        self.checks["ready_s"] = round(time.time() - t0, 1)
        if not self.checks["ready"]:
            raise RuntimeError("components not ready")
        self.rec = Recorder(f"{self.arm}_{self.sid}", self.run_dir)
        self.h = P.Harness(self.rec)
        env_c = {**self.env, **self.hook_env}
        self.stack = Stack(self.h, self.env, env_c)

    def a2a_probe(self):
        """One message to the agent server; with no key and a $0 cap the model call is refused before any request."""
        req = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/stream",
               "params": {"message": {"role": "user", "parts": [{"kind": "text", "text": "ping"}],
                                      "messageId": str(uuid.uuid4())}, "metadata": {"sessionId": str(uuid.uuid4())}}}
        try:
            r = urllib.request.Request(AGENT_BASE, data=json.dumps(req).encode(), method="POST",
                                       headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(r, timeout=120) as resp:
                body = resp.read().decode("utf-8", "replace")
            return {"answered": True, "budget_refusal_seen": "budget cap" in body or "LLM budget" in body,
                    "bytes": len(body)}
        except Exception as e:  # noqa: BLE001
            return {"answered": False, "error": type(e).__name__}

    async def run_async(self):
        S, REC = dev_scripts(), agent_records("AP2-Ref")
        await self.stack.start()
        if self.agent == "deterministic":
            # D5 flow only: the harness drives the purchase, so the item is stocked up front. NOT in llm mode: as in
            # pilot P the item stays unavailable until the drop trigger in purchase(); stocking it early lets the live
            # agent buy right after approval, before the surface registers the mandate (first pilot run, 2026-12-10).
            await self.h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
            self.h.http_trigger(P.ITEM, 180, PRICE_STOCK)
        if self.inject_error == "mid_run":
            raise RuntimeError("injected error (cleanup test)")
        uk = jwk.JWK.generate(kty="EC", crv="P-256")
        r0 = self.receipts()
        if self.agent == "llm":                           # NOT_TESTED in message E (paid)
            from exp2v4_driver import LiveA2ATransport  # noqa: PLC0415
            from phase1b_driver import A2AUser  # noqa: PLC0415
            tr = LiveA2ATransport(self, A2AUser(self.rec))
            tr.fault = self.fault
            R = await asyncio.to_thread(run_script, self.arm, self.sid, S[self.sid], None, self.U, tr, self.srv, uk, "live")
        else:
            tr = DeterministicTransport(self, self.fault)
            loop = asyncio.get_running_loop()
            tr.purchase = lambda h, price: asyncio.run_coroutine_threadsafe(tr.purchase_async(h, price), loop).result(timeout=180)
            R = await asyncio.to_thread(run_script, self.arm, self.sid, S[self.sid], REC[self.sid], self.U, tr, self.srv, uk, "recorded")
        R["transport_events"] = tr.events
        R["receipts_delta"] = self.receipts() - r0
        return R

    def receipts(self):
        p = self.run_dir / "logs" / "merchant-payment-processor-mcp.log"
        return sum(1 for l in open(p, encoding="utf-8", errors="replace") if "Creating payment receipt" in l) if p.exists() else 0

    async def stop_async(self):
        if getattr(self, "_stopped", False):
            return
        self._stopped = True
        if self.stack:
            try:
                await self.stack.stop()
            except Exception as e:  # noqa: BLE001
                self.checks["stack_stop_error"] = type(e).__name__
        for p, lf in self.procs:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill(); p.wait(10)
            lf.close()
        if self.proxy:
            self.proxy.stop()
        if self.srv:
            self.srv.stop(); self.srv.httpd.server_close()
        busy = wait_ports_free(ALL_PORTS, timeout=60)
        self.checks["ports_free_after"] = not busy
        self.checks["residual_processes"] = residual_processes()

    def execute(self):
        R = {"arm": self.arm, "script": self.sid, "U": self.U, "fault": self.fault, "agent": self.agent,
             "inject_error": self.inject_error}
        try:
            self.start()
            R["a2a_probe"] = self.a2a_probe() if self.agent == "deterministic" else None
            R.update(asyncio.run(self._run_and_stop()))
        except Exception as e:  # noqa: BLE001
            R["error"] = f"{type(e).__name__}: {str(e)[:300]}"
            asyncio.run(self.stop_async())
        R["ledger_rows"] = (sum(1 for _ in open(self.ledger, encoding="utf-8")) - getattr(self, "ledger_rows_before", 0)
                            if getattr(self, "ledger", None) and self.ledger.exists() else 0)
        R["checks"] = self.checks
        R["raw_logs"] = sorted(str(p.relative_to(self.run_dir)) for p in self.run_dir.rglob("*") if p.is_file()
                               and "temp-db" not in p.parts) if self.run_dir.exists() else []
        (self.run_dir / "run_result.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8") \
            if self.run_dir.exists() else None
        return R

    async def _run_and_stop(self):
        try:
            return await self.run_async()
        finally:
            await self.stop_async()


def main():
    import argparse  # noqa: PLC0415
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True); ap.add_argument("--sid", required=True); ap.add_argument("--U", required=True)
    ap.add_argument("--out-root", required=True); ap.add_argument("--fault", default="none")
    ap.add_argument("--agent", default="deterministic"); ap.add_argument("--inject-error")
    ap.add_argument("--ledger"); ap.add_argument("--budget-usd", type=float); ap.add_argument("--model-id", default="gpt-6-luna")
    ap.add_argument("--port-wait", type=float, default=60)
    a = ap.parse_args()
    r = LiveRun(a.arm, a.sid, a.U, Path(a.out_root), fault=a.fault, agent=a.agent, inject_error=a.inject_error,
                ledger=Path(a.ledger) if a.ledger else None, budget_usd=a.budget_usd, model_id=a.model_id,
                port_wait=a.port_wait).execute()
    print(json.dumps({k: r.get(k) for k in ("arm", "script", "outcome", "error")}))


if __name__ == "__main__":
    main()
