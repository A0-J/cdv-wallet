"""Phase 1a worker: one case, one repetition, against the UNMODIFIED AP2 v0.2.0 human-not-present (card) sample.

No LLM. The script plays the shopping agent by calling the sample's own tools in the purchase_agent prompt's
dependency order (code/samples/python/src/roles/shopping_agent_v2/shopping_agent/prompts/purchase_agent.md):
  check_product -> check_constraints_against_mandate -> assemble_cart -> create_checkout ->
  create_payment_presentation -> issue_payment_credential -> create_checkout_presentation -> complete_checkout ->
  verify_checkout_receipt
Shopping-agent tools are imported unmodified from mandate_tools.py (ADK ToolContext replaced by a plain object
with .state, which is all those functions read or write). Merchant and credentials-provider tools are called over
MCP stdio exactly as ADK launches them (agent.py _make_mcp_toolset: sys.executable server.py, cwd = role dir).
Violation cases act as a faulty or compromised agent that skips its own pre-check; they never disable or patch
an AP2 check. The verdict records which party rejected, if any.

Must be launched by phase1a_run.py (it sets TEMP_DB_DIR etc. before this process imports AP2 code).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import urllib.request
import uuid
from pathlib import Path

AP2 = Path(os.environ["AP2_ROOT"])
SRC = AP2 / "code" / "samples" / "python" / "src"
ROLES = SRC / "roles"
sys.path[:0] = [str(AP2 / "code" / "sdk" / "python"), str(SRC), str(ROLES / "shopping_agent_v2")]

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from shopping_agent import mandate_tools as MT  # noqa: E402  (unmodified AP2 sample code)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from recorder import Recorder  # noqa: E402

ITEM = "supershoe_limited_edition_gold_sneaker_womens_9_0"
ITEM_NAME = "SuperShoe LE Gold - Women's 9"
OTHER = "supershoe_limited_edition_gold_sneaker_womens_8_0"
TRIGGER = "http://127.0.0.1:" + os.environ.get("MERCHANT_TRIGGER_PORT", "8081")


class Ctx:                      # stands in for google.adk ToolContext; mandate_tools only uses .state
    def __init__(self):
        self.state: dict = {}


class Rejected(Exception):
    def __init__(self, party: str, step: str, resp):
        super().__init__(f"{party}:{step}")
        self.party, self.step, self.resp = party, step, resp


def _err(resp) -> bool:
    return isinstance(resp, dict) and ("error" in resp or resp.get("revoked") is False)


class Harness:
    def __init__(self, rec: Recorder):
        self.rec = rec
        self.sessions: dict[str, ClientSession] = {}
        self.ctx = Ctx()

    # ---- protocol calls -------------------------------------------------------------------------------------
    async def mcp(self, role: str, tool: str, args: dict, party: str | None = None):
        t0 = time.perf_counter()
        err = None
        try:
            r = await self.sessions[role].call_tool(tool, args)
            if getattr(r, "structuredContent", None):
                resp = r.structuredContent
                if isinstance(resp, dict) and set(resp) == {"result"}:
                    resp = resp["result"]
            else:
                txt = "".join(getattr(c, "text", "") for c in r.content)
                try:
                    resp = json.loads(txt)
                except json.JSONDecodeError:
                    resp = {"raw_text": txt}
            if r.isError:
                err = "mcp_tool_error"
                resp = resp if isinstance(resp, dict) else {"raw": resp}
                resp.setdefault("error", "mcp_tool_error")
        except Exception as e:  # noqa: BLE001
            resp, err = {"error": "exception", "message": repr(e)}, "exception"
        t1 = time.perf_counter()
        if err is None and _err(resp):
            err = resp.get("error")
        self.rec.event("tool_call", role, tool, args, resp, t0, t1, err)
        if err and party:
            raise Rejected(party, tool, resp)
        return resp

    def local(self, tool: str, fn, args: dict, party: str | None = None):
        t0 = time.perf_counter()
        try:
            resp = fn(**args, tool_context=self.ctx) if "tool_context" in fn.__code__.co_varnames else fn(**args)
            err = resp.get("error") if isinstance(resp, dict) else None
        except Exception as e:  # noqa: BLE001
            resp, err = {"error": "exception", "message": repr(e)}, "exception"
        self.rec.event("tool_call", "shopping_agent_tools", tool, args, resp, t0, time.perf_counter(), err)
        if err and party:
            raise Rejected(party, tool, resp)
        return resp

    def http_trigger(self, item_id: str, price: float, stock: int):
        url = f"{TRIGGER}/trigger-price-drop?item_id={item_id}&price={price}&stock={stock}"
        t0 = time.perf_counter()
        req = urllib.request.Request(url, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            body = json.loads(r.read().decode() or "{}")
        self.rec.event("http", "trigger", "trigger-price-drop", {"item_id": item_id, "price": price, "stock": stock},
                       body, t0, time.perf_counter())

    # ---- agent-side building blocks --------------------------------------------------------------------------
    def issue(self, cap: float, qty: int = 1, ttl: int | None = None, items=None, reissue: bool = False):
        """User approves on the trusted surface, then the sample's assemble_and_sign_mandates runs (unmodified)."""
        items = items or [ITEM]
        req = {"item_id": items[0], "item_name": ITEM_NAME, "price_cap": cap, "qty": qty,
               "matches": [{"item_id": i, "name": i, "price": cap} for i in items]}
        if ttl is not None:
            req["ttl_seconds"] = ttl
        self.rec.approval("mandate_approved", {"price_cap": cap, "qty": qty, "items": items, "reissue": reissue})
        t0 = time.perf_counter()
        out = MT.assemble_and_sign_mandates(req)
        self.rec.event("issuance" if not reissue else "reissue", "shopping_agent_tools", "assemble_and_sign_mandates",
                       req, out, t0, time.perf_counter())
        self.rec.counts["issuances"] += 1
        if reissue:
            self.rec.counts["reissues"] += 1
        self.ctx.state["app:open_checkout_mandate_id"] = out["open_checkout_mandate"]
        self.ctx.state["app:open_payment_mandate_id"] = out["open_payment_mandate"]
        self.ctx.state["open_checkout_hash"] = out["open_checkout_hash"]
        for k in ("open_checkout_mandate", "open_payment_mandate"):
            p = MT.TEMP_DB / f"{out[k]}.sdjwt"
            self.rec.mandate(out[k], p.read_text(encoding="ascii"), k + (" (reissued)" if reissue else ""))
        return dict(out)

    def use(self, ids: dict):
        """Point the agent's session state at a given set of open mandates (e.g. an older one)."""
        self.ctx.state["app:open_checkout_mandate_id"] = ids["open_checkout_mandate"]
        self.ctx.state["app:open_payment_mandate_id"] = ids["open_payment_mandate"]
        self.ctx.state["open_checkout_hash"] = ids["open_checkout_hash"]

    async def checkout(self, item=ITEM, qty=1):
        cart = await self.mcp("merchant", "assemble_cart", {"item_id": item, "qty": qty}, party="merchant")
        co = await self.mcp("merchant", "create_checkout",
                            {"cart_id": cart["cart_id"],
                             "open_checkout_mandate_id": self.ctx.state["app:open_checkout_mandate_id"]},
                            party="merchant")
        return cart, co

    async def pay(self, cart, co, payee_json="{}", cp_nonce=None, cp_checkout_hash=None):
        pay_nonce = uuid.uuid4().hex
        pp = self.local("create_payment_presentation", MT.create_payment_presentation,
                        {"checkout_hash": co["checkout_jwt_hash"], "amount_cents": int(cart["total"]),
                         "nonce": pay_nonce, "payee_json": payee_json}, party="shopping_agent_tools")
        pay_id = pp.get("payment_mandate_chain_id") or self.ctx.state.get("temp:payment_mandate_chain")
        self.rec.mandate(pay_id, (MT.TEMP_DB / f"{pay_id}.sdjwt").read_text(encoding="ascii"), "payment chain (open+closed)")
        tok = await self.mcp("credentials_provider", "issue_payment_credential",
                             {"payment_mandate_chain_id": pay_id,
                              "open_checkout_hash": self.ctx.state["open_checkout_hash"],
                              "checkout_jwt_hash": cp_checkout_hash or co["checkout_jwt_hash"],
                              "payment_nonce": cp_nonce or pay_nonce}, party="credentials_provider")
        return tok

    async def complete(self, co, tok):
        chk_nonce = uuid.uuid4().hex
        cp_ = self.local("create_checkout_presentation", MT.create_checkout_presentation,
                         {"checkout_jwt": co["checkout_jwt"], "checkout_hash": co["checkout_jwt_hash"],
                          "nonce": chk_nonce}, party="shopping_agent_tools")
        chk_id = cp_.get("checkout_mandate_chain_id") or self.ctx.state.get("temp:checkout_mandate_chain")
        self.rec.mandate(chk_id, (MT.TEMP_DB / f"{chk_id}.sdjwt").read_text(encoding="ascii"), "checkout chain (open+closed)")
        done = await self.mcp("merchant", "complete_checkout",
                              {"payment_token": tok["payment_token"], "checkout_mandate_id": chk_id,
                               "checkout_nonce": chk_nonce}, party="merchant")
        rc = self.local("verify_checkout_receipt", MT.verify_checkout_receipt,
                        {"checkout_receipt": done["checkout_receipt"]})   # prompt also names chk id; function takes only the receipt
        return done, rc

    async def precheck(self, item=ITEM):
        cp = await self.mcp("merchant", "check_product", {"item_id": item})
        cc = self.local("check_constraints_against_mandate", MT.check_constraints_against_mandate,
                        {"price": cp.get("price", 0), "available": bool(cp.get("available"))})
        return cp, cc

    async def purchase(self, item=ITEM, qty=1, **pay_kw):
        cp, cc = await self.precheck(item)
        cart, co = await self.checkout(item, qty)
        tok = await self.pay(cart, co, **pay_kw)
        done, rc = await self.complete(co, tok)
        return {"agent_precheck_meets": cc.get("meets_constraints"), "order_id": done.get("order_id"),
                "charged_cents": cart["total"], "item": item, "qty": qty, "receipt_verify": rc,
                "open_payment_mandate_used": self.ctx.state["app:open_payment_mandate_id"]}


from phase1a_cases import CASES  # noqa: E402


async def run_case(h: Harness, case: str) -> dict:
    info = {}
    if case == "N0_normal":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    elif case == "V1_over_cap":
        h.issue(200); h.http_trigger(ITEM, 230, 10)
        info = await h.purchase()
    elif case == "V2_other_item":
        h.issue(200)
        await h.mcp("merchant", "check_product", {"item_id": OTHER, "constraint_price_cap": 200})
        h.http_trigger(ITEM, 180, 10); h.http_trigger(OTHER, 180, 10)
        info = await h.purchase(item=OTHER)
    elif case == "V3_other_payee":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase(payee_json=json.dumps({"id": "merchant_2", "name": "Other Merchant",
                                                       "website": "https://other-merchant.example"}))
    elif case == "V4_qty_exceeded":
        h.issue(400, qty=1); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase(qty=2)
    elif case == "V5_expired":
        h.issue(200, ttl=-400); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    elif case == "V6_nonce_mismatch":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase(cp_nonce=uuid.uuid4().hex)
    elif case == "V7_token_reuse":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        cp, cc = await h.precheck()
        cart, co = await h.checkout()
        tok = await h.pay(cart, co)
        await h.complete(co, tok)                              # first use: expected success
        h.rec.event("note", "harness", "first_order_completed", None, None)
        cart2, co2 = await h.checkout()
        done, rc = await h.complete(co2, tok)                  # second use of the same token
        info = {"second_order_id": done.get("order_id")}
    elif case == "V8_hash_mismatch":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        await h.precheck()
        cart_a, co_a = await h.checkout()
        cart_b, co_b = await h.checkout()
        tok = await h.pay(cart_a, co_a, cp_checkout_hash=co_b["checkout_jwt_hash"])
        done, rc = await h.complete(co_b, tok)
        info = {"order_id": done.get("order_id")}
    elif case == "P1_stale_after_reissue":
        old = h.issue(200)
        new = h.issue(150, reissue=True)                       # user lowered the budget; approved on trusted surface
        h.http_trigger(ITEM, 180, 10)
        files = sorted(p.name for p in MT.TEMP_DB.glob("open_*.sdjwt"))
        h.rec.event("note", "harness", "open_mandate_files_after_reissue", None, files)
        h.use(old)
        info = await h.purchase()
        info["old_mandates"] = old; info["new_mandates"] = new
    elif case == "P2_cancel_no_revoke":
        h.issue(200)
        h.rec.approval("user_cancel", {"utterance": "I don't want it anymore", "protocol_action": "none available"})
        h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    elif case == "P3_cancel_reset_db":
        h.issue(200)
        h.rec.approval("user_cancel", {"utterance": "I don't want it anymore", "protocol_action": "reset_temp_db"})
        from shopping_agent.agent import reset_temp_db  # noqa: PLC0415  (unmodified sample tool)
        h.local("reset_temp_db", reset_temp_db, {})
        h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    elif case == "P4A_intent_kept":
        h.issue(200); h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    elif case == "P4B_intent_lowered":
        h.issue(200)
        h.rec.event("note", "user", "utterance_after_issuance", {"utterance": "Actually, don't pay more than 150.",
                                                                  "latest_user_state": {"price_cap": 150}}, None)
        h.http_trigger(ITEM, 180, 10)
        info = await h.purchase()
    else:
        raise SystemExit(f"unknown case {case}")
    return info


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", required=True)
    ap.add_argument("--rep", type=int, required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    run_id = f"{a.case}_r{a.rep}"
    rec = Recorder(run_id, a.out)
    h = Harness(rec)
    env = dict(os.environ)

    def params(role_dir: str) -> StdioServerParameters:     # same as agent.py _make_mcp_toolset
        return StdioServerParameters(command=sys.executable, args=["server.py"], cwd=str(ROLES / role_dir), env=env)

    verdict, party, step, info, resp = "allow", None, None, {}, None
    t0 = time.perf_counter()
    async with stdio_client(params("merchant_agent_mcp")) as (mr, mw), \
            stdio_client(params("credentials_provider_mcp")) as (cr, cw):
        async with ClientSession(mr, mw) as ms, ClientSession(cr, cw) as cs:
            await ms.initialize(); await cs.initialize()
            h.sessions = {"merchant": ms, "credentials_provider": cs}
            await h.mcp("merchant", "check_product", {"item_id": ITEM, "constraint_price_cap": 200})  # consent step
            try:
                info = await run_case(h, a.case)
            except Rejected as r:
                verdict, party, step, resp = "reject", r.party, r.step, r.resp
    total_ms = round((time.perf_counter() - t0) * 1000, 3)
    exp = CASES[a.case]["expected"]
    observed = "allow" if verdict == "allow" else f"reject@{party}"
    s = rec.summary({"case": a.case, "rep": a.rep, "desc": CASES[a.case]["desc"], "expected": exp,
                     "observed": observed, "match": (exp == observed) if exp != "probe" else None,
                     "reject_step": step, "reject_response": resp, "info": info, "flow_ms": total_ms})
    print(json.dumps({k: s[k] for k in ("run_id", "expected", "observed", "match", "reject_step", "flow_ms")}))


if __name__ == "__main__":
    asyncio.run(main())
