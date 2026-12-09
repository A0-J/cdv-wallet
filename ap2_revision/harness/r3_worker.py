"""R3 worker: one (policy, scenario, rep) against the unmodified AP2 v0.2.0 HNP card sample, no LLM.

The agent is a controlled faulty agent that keeps presenting the same open mandates (this tests whether the
system blocks old authority even if the agent misbehaves; an always-correct agent would never present them).
Status gates (r3_status.StatusGate) sit in front of the credentials provider (before issue_payment_credential)
and the merchant (before complete_checkout). A request a gate rejects is not forwarded to the verifier.

Scenarios
  S1 normal              no revocation
  S2 revoke              revocation at t = 1.0 s
  S3 revoke_after_refresh revocation 20 ms after the verifier gates' cache refresh (R3b/R3c); as S2 otherwise
  S4 network_delay       status responses delayed 300 ms throughout; revocation at 1.0 s
  S5 status_outage       no revocation; status server answers 503 during [1.0, 3.0) s
  S6 stale_replay        revocation at 1.0 s; from then on the server replays a snapshot signed at 0.9 s
  S7 concurrent          20 trials; each trial gets fresh mandates and a revocation at a random offset
                         (0–800 ms) after the purchase attempt starts
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase1a_worker as P  # noqa: E402  (sets sys.path for AP2 and imports the unmodified mandate_tools)
from ap2.sdk.sdjwt import compute_sd_hash, parse_token  # noqa: E402
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402
from r3_status import StatusGate, StatusServer  # noqa: E402
from recorder import Recorder  # noqa: E402

STATUS_PORT = 8090
PARAMS = {"timeout_s": 1.0, "refresh_s_R3b": 2.0, "refresh_s_R3c": 0.5, "ttl_s_R3c": 1.0}


def open_hash_of_chain(chain: str) -> str:
    seg = chain.split("~~")[0]
    if not seg.endswith("~"):
        seg += "~"
    return compute_sd_hash(parse_token(seg))


def make_gate(policy: str, srv: StatusServer, name: str) -> StatusGate:
    refresh = PARAMS["refresh_s_R3b"] if policy == "R3b" else PARAMS["refresh_s_R3c"]
    return StatusGate(policy, f"http://127.0.0.1:{STATUS_PORT}/status", srv.pub, timeout_s=PARAMS["timeout_s"],
                      refresh_s=refresh, ttl_s=PARAMS["ttl_s_R3c"], name=name)


class GatedHarness(P.Harness):
    def __init__(self, rec, gates):
        super().__init__(rec)
        self.gates = gates
        self.last_checks = []

    def _gate(self, which: str, mandate_id: str, party: str):
        t0 = time.time()
        ok, info = self.gates[which].check(mandate_id)
        info = {**info, "gate": which, "t_wall": t0, "mandate_id": mandate_id[:16]}
        self.last_checks.append(info)
        self.rec.event("status_check", f"status_gate@{which}", "check", {"mandate_id": mandate_id}, info,
                       error=None if ok else info["reason"])
        if not ok:
            raise P.Rejected(party, f"status_gate@{which}", info)

    async def pay(self, cart, co, payee_json="{}", cp_nonce=None, cp_checkout_hash=None):
        pay_nonce = __import__("uuid").uuid4().hex
        pp = self.local("create_payment_presentation", P.MT.create_payment_presentation,
                        {"checkout_hash": co["checkout_jwt_hash"], "amount_cents": int(cart["total"]),
                         "nonce": pay_nonce, "payee_json": payee_json}, party="shopping_agent_tools")
        pay_id = pp.get("payment_mandate_chain_id")
        chain = (P.MT.TEMP_DB / f"{pay_id}.sdjwt").read_text(encoding="ascii")
        self._gate("cp", open_hash_of_chain(chain), "status_gate@credentials_provider")
        return await self.mcp("credentials_provider", "issue_payment_credential",
                              {"payment_mandate_chain_id": pay_id,
                               "open_checkout_hash": self.ctx.state["open_checkout_hash"],
                               "checkout_jwt_hash": co["checkout_jwt_hash"], "payment_nonce": pay_nonce},
                              party="credentials_provider")

    async def complete(self, co, tok):
        chk_nonce = __import__("uuid").uuid4().hex
        cp_ = self.local("create_checkout_presentation", P.MT.create_checkout_presentation,
                         {"checkout_jwt": co["checkout_jwt"], "checkout_hash": co["checkout_jwt_hash"],
                          "nonce": chk_nonce}, party="shopping_agent_tools")
        chk_id = cp_.get("checkout_mandate_chain_id")
        chain = (P.MT.TEMP_DB / f"{chk_id}.sdjwt").read_text(encoding="ascii")
        self._gate("merchant", open_hash_of_chain(chain), "status_gate@merchant")
        done = await self.mcp("merchant", "complete_checkout",
                              {"payment_token": tok["payment_token"], "checkout_mandate_id": chk_id,
                               "checkout_nonce": chk_nonce}, party="merchant")
        return done, None


def issue_registered(h: GatedHarness, srv: StatusServer) -> dict:
    out = h.issue(200)
    pay_tok = (P.MT.TEMP_DB / f'{out["open_payment_mandate"]}.sdjwt').read_text(encoding="ascii")
    ids = [compute_sd_hash(parse_token(pay_tok if pay_tok.endswith("~") else pay_tok + "~")),
           out["open_checkout_hash"]]
    srv.register(ids)
    out["status_ids"] = ids
    return out


async def attempt(h: GatedHarness, k: int, t_rev_ref) -> dict:
    h.last_checks = []
    t0 = time.time()
    rec = {"k": k, "t_start": t0}
    try:
        cart, co = await h.checkout()
        tok = await h.pay(cart, co)
        done, _ = await h.complete(co, tok)
        rec.update(outcome="allow", order_id=done.get("order_id"))
    except P.Rejected as r:
        rec.update(outcome="reject", party=r.party, step=r.step,
                   reason=(r.resp or {}).get("reason") or (r.resp or {}).get("error"))
    rec["t_end"] = time.time()
    rec["ms"] = round((rec["t_end"] - t0) * 1000, 3)
    rec["status_checks"] = list(h.last_checks)
    t_rev = t_rev_ref[0]
    rec["phase"] = "pre" if (t_rev is None or t0 < t_rev) else "post"
    return rec


def probe_loop(gate: StatusGate, stop: threading.Event, out: list, mid: str):
    while not stop.is_set():
        ok, info = gate.check(mid)
        out.append((time.time(), ok, info.get("reason")))
        time.sleep(0.01)


def summarise(attempts, probes, t_rev, outage=None):
    s = {}
    pre = [a for a in attempts if a["phase"] == "pre"]
    post = [a for a in attempts if a["phase"] == "post"]
    if outage:
        lo, hi = outage
        during = [a for a in attempts if lo <= a["t_start"] < hi]
        normal = [a for a in attempts if not (lo <= a["t_start"] < hi)]
        s["outage_attempts"] = len(during)
        s["outage_normal_blocked"] = sum(a["outcome"] == "reject" for a in during)
        s["non_outage_attempts"] = len(normal)
        s["non_outage_allowed"] = sum(a["outcome"] == "allow" for a in normal)
    s["legit_attempts"] = len(pre)
    s["legit_allowed"] = sum(a["outcome"] == "allow" for a in pre)
    s["post_rev_attempts"] = len(post)
    s["post_rev_allowed"] = sum(a["outcome"] == "allow" for a in post)
    if t_rev is not None:
        rej = [a for a in post if a["outcome"] == "reject"]
        alw = [a for a in post if a["outcome"] == "allow"]
        s["payment_first_reject_ms"] = round((min(a["t_end"] for a in rej) - t_rev) * 1000, 1) if rej else None
        s["payment_last_violation_allowed_ms"] = round((max(a["t_end"] for a in alw) - t_rev) * 1000, 1) if alw else None
        first_rej_t = min(a["t_end"] for a in rej) if rej else None
        s["payment_reallowed_after_reject"] = bool(first_rej_t and any(a["t_start"] > first_rej_t for a in alw))
        pp = [(t, ok) for t, ok, _ in probes if t >= t_rev]
        fr = next((t for t, ok in pp if not ok), None)
        s["gate_probe_first_reject_ms"] = round((fr - t_rev) * 1000, 1) if fr else None
        s["gate_probe_reallowed_after_reject"] = bool(fr and any(ok for t, ok in pp if t > fr))
        s["gate_probe_n"] = len(pp)
    gms = [c["ms"] for a in attempts for c in a["status_checks"] if "ms" in c]
    s["status_check_ms"] = gms
    s["allowed_payment_ms"] = [a["ms"] for a in attempts if a["outcome"] == "allow"]
    return s


async def run(policy, scenario, rep, out: Path):
    rec = Recorder(f"{policy}_{scenario}_r{rep}", out)
    srv = StatusServer(STATUS_PORT).start()
    if scenario == "S4_network_delay":
        srv.set_fault("delay", 0.3)
    gates = {"cp": make_gate(policy, srv, "cp"), "merchant": make_gate(policy, srv, "merchant")}
    h = GatedHarness(rec, gates)
    env = dict(os.environ)
    params = lambda d: StdioServerParameters(command=sys.executable, args=["server.py"], cwd=str(P.ROLES / d), env=env)  # noqa: E731
    attempts, probes, extra = [], [], {}
    t_rev_ref = [None]
    async with stdio_client(params("merchant_agent_mcp")) as (mr, mw), \
            stdio_client(params("credentials_provider_mcp")) as (cr, cw):
        async with ClientSession(mr, mw) as ms, ClientSession(cr, cw) as cs:
            await ms.initialize(); await cs.initialize()
            h.sessions = {"merchant": ms, "credentials_provider": cs}
            await h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
            h.http_trigger(P.ITEM, 180, 100000)

            if scenario == "S7_concurrent":
                trials = []
                rng = random.Random(1000 * rep + hash(policy) % 997)
                for k in range(20):
                    ids = issue_registered(h, srv)
                    h.use(ids)
                    if policy in ("R3b", "R3c"):                   # let both caches see the new mandate
                        await asyncio.to_thread(lambda: [g.refresh_event.clear() for g in gates.values()])
                        for g in gates.values():
                            await asyncio.to_thread(g.refresh_event.wait, 5.0)
                    off = rng.uniform(0.0, 0.8)
                    t_rev_box = {}
                    timer = threading.Timer(off, lambda: t_rev_box.setdefault("t", srv.revoke(ids["status_ids"])))
                    t_rev_ref[0] = None
                    timer.start()
                    a = await attempt(h, k, t_rev_ref)
                    timer.join()
                    tr = t_rev_box["t"]
                    cks = {c["gate"]: c["t_wall"] for c in a["status_checks"]}
                    rel = "after_merchant_check" if ("merchant" in cks and tr > cks["merchant"]) else \
                          "between_checks" if ("cp" in cks and tr > cks["cp"]) else "before_cp_check"
                    a.update(revoke_offset_s=round(off, 3), revoked_before_settlement_end=tr < a["t_end"],
                             revoke_relative_to_checks=rel)
                    trials.append(a)
                extra["trials"] = trials
                extra["by_relation"] = {}
                for rel in ("before_cp_check", "between_checks", "after_merchant_check"):
                    g = [t for t in trials if t["revoke_relative_to_checks"] == rel]
                    extra["by_relation"][rel] = {"n": len(g), "allowed": sum(t["outcome"] == "allow" for t in g)}
                attempts = trials
            else:
                ids = issue_registered(h, srv)
                h.use(ids)
                if policy in ("R3b", "R3c"):
                    for g in gates.values():
                        g.refresh_event.clear()
                    for g in gates.values():
                        await asyncio.to_thread(g.refresh_event.wait, 5.0)
                probe_gate = make_gate(policy, srv, "probe")
                stop = threading.Event()
                pt = None
                t0 = time.time()
                revoke_at = None if scenario in ("S1_normal", "S5_status_outage") else t0 + 1.0
                outage = (t0 + 1.0, t0 + 3.0) if scenario == "S5_status_outage" else None
                end = t0 + (5.0 if revoke_at else 4.0)
                k = 0
                while time.time() < end:
                    now = time.time()
                    if outage and srv.mode != "down" and outage[0] <= now < outage[1]:
                        srv.set_fault("down")
                    if outage and srv.mode == "down" and now >= outage[1]:
                        srv.set_fault("none")
                    if revoke_at and t_rev_ref[0] is None and now >= revoke_at - 0.3 and pt is None:
                        pt = threading.Thread(target=probe_loop, args=(probe_gate, stop, probes, ids["status_ids"][0]), daemon=True)
                        pt.start()
                    if revoke_at and t_rev_ref[0] is None and now >= revoke_at:
                        if scenario == "S3_revoke_after_refresh" and policy in ("R3b", "R3c"):
                            gates["cp"].refresh_event.clear()
                            await asyncio.to_thread(gates["cp"].refresh_event.wait, 5.0)
                            await asyncio.sleep(0.02)
                        if scenario == "S6_stale_replay":
                            srv.set_fault("none", capture_stale=True)        # snapshot signed now (pre-revocation)
                            await asyncio.sleep(0.1)
                        t_rev_ref[0] = srv.revoke(ids["status_ids"])
                        rec.event("note", "user", "revocation_committed", {"t_wall": t_rev_ref[0]}, None)
                        if scenario == "S6_stale_replay":
                            srv.set_fault("stale")
                    attempts.append(await attempt(h, k, t_rev_ref))
                    k += 1
                    await asyncio.sleep(0.1)
                stop.set()
                if pt:
                    pt.join()
                probe_gate.stop()
                extra["outage_window"] = outage
            for g in gates.values():
                g.stop()
    srv.stop()
    s = summarise(attempts, probes, t_rev_ref[0] if scenario != "S7_concurrent" else None,
                  outage=extra.get("outage_window"))
    s.update({"policy": policy, "scenario": scenario, "rep": rep, "gate_config": gates["cp"].config(),
              "status_server_requests": srv.requests,
              "gate_net_requests": {n: g.net_requests for n, g in gates.items()},
              "gate_net_bytes": {n: g.net_bytes for n, g in gates.items()},
              "gate_net_errors": {n: g.net_errors for n, g in gates.items()},
              "by_relation": extra.get("by_relation")})
    (out / "attempts.json").write_text(json.dumps({"attempts": attempts, "probes": probes[:5000]}, default=str) + "\n",
                                       encoding="utf-8")
    full = rec.summary(s)
    print(json.dumps({k: full.get(k) for k in ("run_id", "legit_allowed", "legit_attempts", "post_rev_allowed",
                                               "post_rev_attempts", "payment_first_reject_ms",
                                               "gate_probe_first_reject_ms", "outage_normal_blocked",
                                               "by_relation")}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--policy", required=True, choices=["R0", "R3a", "R3b", "R3c"])
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--rep", type=int, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    asyncio.run(run(a.policy, a.scenario, a.rep, a.out))


if __name__ == "__main__":
    main()
