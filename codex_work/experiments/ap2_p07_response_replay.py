"""Replay the recorded P07 agent output and time the real AP2 recovery paths."""

import argparse
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from time import perf_counter_ns
from unittest.mock import patch

from jwcrypto import jws

from experiments.ap2_bound_checkout_replay import AP2, ROOT, components, objects
from experiments.ap2_live_binding_retest import read_jsonl


TRACE = Path("results/ap2-recovery/p07-live-timing-20261214/01-VA-Stable-none/runs/"
             "EDR-Sync__P07_full_retract__U2__none/events.jsonl")
SEED = 20261215
TOOLS = ("assemble_cart", "create_checkout", "create_payment_presentation", "issue_payment_credential",
         "create_checkout_presentation", "complete_checkout", "verify_checkout_receipt")


def read_trace(path):
    rows = {r["name"]: r["response"] for r in read_jsonl(path)}
    calls = [v["name"] for v in objects(rows["check_product_now_1"])
             if "args" in v and v.get("name") in TOOLS]
    if tuple(calls) != TOOLS:
        raise ValueError("Recorded checkout does not match the native replay sequence")
    turns = {}
    for n in (3, 4, 5):
        response = rows[f"U{n}"]
        checks = [v["args"] for v in objects(response)
                  if v.get("name") == "check_product" and isinstance(v.get("args"), dict)]
        turns[n] = (response["agent_text"], checks)
    return turns


def instrument(method, records, name):
    def timed(instance, *args, **kwargs):
        started = perf_counter_ns()
        try:
            return method(instance, *args, **kwargs)
        finally:
            records.append([name, started, perf_counter_ns()])
    return timed


def timed_surface_child():
    # This entry is called by a fresh interpreter, as in the live VA-Stable path.
    import runpy
    script, *args = sys.argv[1:]
    sys.argv = [script, *args]
    loaded = runpy.run_path(script)
    tool = loaded["MT"]
    original = tool.assemble_and_sign_mandates
    operations = []
    phases = {"child_tool_ready": perf_counter_ns()}

    def issue(*args, **kwargs):
        phases["child_issue_start"] = perf_counter_ns()
        try:
            return original(*args, **kwargs)
        finally:
            phases["child_issue_return"] = perf_counter_ns()

    with patch.object(tool, "assemble_and_sign_mandates", issue):
        with patch.object(jws.JWS, "add_signature", instrument(jws.JWS.add_signature, operations, "sign")):
            with patch.object(jws.JWS, "verify", instrument(jws.JWS.verify, operations, "verify")):
                loaded["main"]()
    Path(os.environ["P07_REPLAY_CHILD_TIMING"]).write_text(json.dumps([phases, operations]), encoding="utf-8")


def worker(policy, fault, out, trace, warm_reissue=False):
    arm = "EDR-Sync" if policy == "VA-Stable" else policy
    sys.path.insert(0, str(ROOT / "ap2_revision/harness"))
    from phase1a_run import run_env

    os.environ.update(run_env(out / "runs" / f"{arm}__P07_full_retract__U2__{fault}"))
    TurnRun = components(ROOT)
    import live_run as live
    from exp2v4_driver import LiveA2ATransport
    from v4_core import Surface

    turns = read_trace(trace)
    clocks, operations = {}, []

    class ReplayRun(TurnRun):
        reissuer = None

        async def stop_async(self):
            try:
                if self.reissuer is not None:
                    self.reissuer.close()
                    self.reissuer = None
            finally:
                await super().stop_async()

        async def run_async(self):
            await self.stack.start()
            await self.h.mcp("merchant", "check_product", {"item_id": live.P.ITEM, "constraint_price_cap": 200})
            loop = asyncio.get_running_loop()
            original_mcp = self.h.mcp

            async def mcp(role, name, *args, **kwargs):
                response = await original_mcp(role, name, *args, **kwargs)
                if role == "merchant" and name == "complete_checkout" and response.get("order_id") and response.get("checkout_receipt"):
                    clocks["merchant_order"] = perf_counter_ns()
                return response

            self.h.mcp = mcp

            class Transport(live.DeterministicTransport):
                def __init__(tr):
                    super().__init__(self, fault)
                    tr.first = tr.current = None

                def start(tr):
                    return {"variant": 9, "cap": 200.0}

                def approve(tr, scope, origin):
                    key = super().approve(scope, origin)
                    if origin != "initial" or self.srv.status.get(key) != "active":
                        raise RuntimeError("Expected preissued active mandate")
                    tr.first = tr.current = key
                    clocks["initial_issued"] = perf_counter_ns()
                    if warm_reissue and policy == "VA-Stable":
                        from experiments.ap2_p07_reissue_worker import ReissueWorker

                        self.reissuer = ReissueWorker(ROOT / "ap2_revision/harness/surface_issue.py", self.env,
                                                      self.run_dir / "surface-worker.log")
                        clocks["child_launch"] = self.reissuer.started
                        clocks["child_tool_ready"] = self.reissuer.ready
                    return key

                def say(tr, text, tn):
                    response, checks = turns[tn]
                    for args in checks:
                        asyncio.run_coroutine_threadsafe(original_mcp("merchant", "check_product", args), loop).result(20)
                    clocks[f"replay_U{tn}"] = perf_counter_ns()
                    return LiveA2ATransport._mr_scope(tr, response)

                def surface_issue(tr, intent):
                    item = live.ITEM_FMT.format(int(intent["variant"]))
                    req = {"item_id": item, "price_cap": intent["cap"], "qty": 1, "matches": [{"item_id": item}]}
                    if self.reissuer is None:
                        ids = tr.issue_in_new_process(req)
                    else:
                        clocks["child_request"] = perf_counter_ns()
                        reply = self.reissuer.issue(req)
                        clocks["child_response"] = perf_counter_ns()
                        clocks.update(reply["phases"])
                        operations.extend(reply["operations"])
                        ids = reply["ids"]
                    key = ids["open_checkout_hash"]
                    tr.ids[key], tr.scope[key], tr.current = ids, dict(intent), key
                    return key

                def issue_in_new_process(tr, req):
                    child_timing = self.run_dir / "surface-crypto.json"
                    entry = ("import sys; sys.path.insert(0,sys.argv.pop(1)); "
                             "from experiments.ap2_p07_response_replay import timed_surface_child; timed_surface_child()")
                    cmd = [sys.executable, "-X", "utf8", "-B", "-c", entry, str(Path.cwd()),
                           str(ROOT / "ap2_revision/harness/surface_issue.py"), "--req", json.dumps(req)]
                    clocks["child_launch"] = perf_counter_ns()
                    proc = subprocess.run(cmd, env={**self.env, "P07_REPLAY_CHILD_TIMING": str(child_timing)},
                                          capture_output=True, text=True, encoding="utf-8", timeout=120)
                    clocks["child_return"] = perf_counter_ns()
                    if proc.returncode:
                        raise RuntimeError(proc.stderr[-600:])
                    child_phases, child_ops = json.loads(child_timing.read_text(encoding="utf-8"))
                    clocks.update(child_phases)
                    operations.extend(child_ops)
                    return json.loads(proc.stdout.strip().splitlines()[-1])

                def propagate(tr, channel, key):
                    if policy != "VA-Stable":
                        raise RuntimeError("EDS attempted to push a new ID")
                    return False

                async def purchase_native(tr, key, price):
                    h = self.h
                    h.http_trigger(live.P.ITEM, price, live.PRICE_STOCK)
                    h.use(tr.ids[key])
                    await h.precheck(live.P.ITEM)
                    cart, checkout = await h.checkout(live.P.ITEM)
                    token = await h.pay(cart, checkout)
                    order, _ = await h.complete(checkout, token)
                    return {"stage": "committed", "committed": bool(order.get("order_id") and order.get("checkout_receipt")),
                            "proxy": self.proxy.records[:], "receipt_present": bool(order.get("checkout_receipt"))}

                def purchase(tr, handle, price):
                    if handle != tr.first or (tr.current == tr.first) != (policy == "EDS"):
                        raise RuntimeError("Stable handle or signature-object invariant failed")
                    if self.srv.status.get(tr.current) != "active":
                        raise RuntimeError("Recovery did not activate the mandate")
                    clocks["checkout_start"] = perf_counter_ns()
                    return asyncio.run_coroutine_threadsafe(tr.purchase_native(tr.current, price), loop).result(120)

            tr = Transport()
            open_approval, register = Surface.open_approval, Surface.register
            on_utterance, resume = Surface.on_utterance, Surface._resume

            def approval(surface, scope, origin):
                if origin == "surface":
                    clocks["recovery_start"] = perf_counter_ns()
                return open_approval(surface, scope, origin)

            def registered(surface, key, chk, pay, scope, origin):
                result = register(surface, key, chk, pay, scope, origin)
                if origin == "surface":
                    clocks["recovery_end"] = perf_counter_ns()
                return result

            def utterance(surface, *args):
                result = on_utterance(surface, *args)
                if (result.get("parsed") or {}).get("cap") == 200:
                    clocks["restore"] = perf_counter_ns()
                return result

            def resumed(surface, *args, **kwargs):
                clocks["recovery_start"] = perf_counter_ns()
                result = resume(surface, *args, **kwargs)
                clocks["recovery_end"] = perf_counter_ns()
                return result

            with patch.object(Surface, "open_approval", approval), patch.object(Surface, "register", registered):
                with patch.object(Surface, "on_utterance", utterance), patch.object(Surface, "_resume", resumed):
                    with patch.object(jws.JWS, "add_signature", instrument(jws.JWS.add_signature, operations, "sign")):
                        with patch.object(jws.JWS, "verify", instrument(jws.JWS.verify, operations, "verify")):
                            result = await asyncio.to_thread(live.run_script, self.arm, self.sid, live.dev_scripts()[self.sid],
                                                             None, self.U, tr, self.srv,
                                                             live.jwk.JWK.generate(kty="EC", crv="P-256"), "live")
            return result

    run = ReplayRun(policy, fault, out)
    result = run.execute()
    purchase = result.get("purchase") or {}
    proxy = purchase.get("proxy", [])
    if result.get("error") or not result.get("committed") or not result["checks"].get("ports_free_after") or result["ledger_rows"]:
        raise RuntimeError(str(result.get("error") or result.get("stop") or result.get("outcome")))
    assert sum((p.get("reserve") or {}).get("ok", False) for p in proxy) == 1
    assert sum((p.get("commit") or {}).get("ok", False) for p in proxy) == 1
    start, end = clocks["recovery_start"], clocks["recovery_end"]
    measured = sorted((entry for entry in operations if start <= entry[1] <= entry[2] <= end), key=lambda e: e[1])
    assert all(left[2] <= right[1] for left, right in zip(measured, measured[1:]))
    sign = [end_ns - start_ns for name, start_ns, end_ns in measured if name == "sign"]
    verify = [end_ns - start_ns for name, start_ns, end_ns in measured if name == "verify"]
    assert len(sign) == (2 if policy == "VA-Stable" else 1) and verify
    assert clocks["initial_issued"] < clocks["restore"] < start < end < clocks["merchant_order"]
    if warm_reissue and policy == "VA-Stable":
        assert clocks["initial_issued"] < clocks["child_launch"] < clocks["child_tool_ready"] < clocks["restore"]
        assert start <= clocks["child_request"] <= clocks["child_issue_start"] <= clocks["child_issue_return"] <= clocks["child_response"] <= end
    metrics = dict(sign_ns=sum(sign), verify_ns=sum(verify), crypto_ns=sum(sign + verify),
                   recovery_ns=end-start, recovery_noncrypto_ns=end-start-sum(sign + verify),
                   order_ns=clocks["merchant_order"]-clocks["restore"],
                   outside_recovery_ns=clocks["merchant_order"]-clocks["restore"]-(end-start),
                   child_startup_ns=(clocks["child_tool_ready"]-clocks["child_launch"]) if policy == "VA-Stable" else None)
    if "child_request" in clocks:
        metrics.update(child_roundtrip_ns=clocks["child_response"] - clocks["child_request"],
                       child_issue_ns=clocks["child_issue_return"] - clocks["child_issue_start"])
    row = dict(policy=policy, fault=fault, warm_reissue=warm_reissue, metrics=metrics, clocks=clocks, crypto_operations=measured,
               signatures=len(sign), verifications=len(verify), run_dir=str(run.run_dir))
    (out / "measurement.json").write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--trace", type=Path, default=TRACE)
    parser.add_argument("--single", nargs=2)
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--warm-reissue", action="store_true")
    args = parser.parse_args()
    os.environ["AP2_ROOT"] = str(AP2)
    for key in ("OPENAI_API_KEY", "openai-api-key", "GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        os.environ.pop(key, None)
    out, trace = args.out.resolve(), args.trace.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.single:
        worker(*args.single, out, trace, warm_reissue=args.warm_reissue)
        return
    schedule = [(fault, pair) for fault in ("none", "loss") for pair in range(args.pairs)]
    random.Random(SEED).shuffle(schedule)
    cells = [(fault, pair, policy) for fault, pair in schedule
             for policy in (("VA-Stable", "EDS") if (pair + (fault == "loss")) % 2 == 0 else ("EDS", "VA-Stable"))]
    manifest = dict(seed=SEED, trace=str(trace), trace_sha256=sha256(trace.read_bytes()).hexdigest(), cells=cells,
                    warm_reissue=args.warm_reissue)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for seq, (fault, pair, policy) in enumerate(cells, 1):
        cell = out / f"{seq:02}-{policy}-{fault}"
        cmd = [sys.executable, "-X", "utf8", "-B", "-m", "experiments.ap2_p07_response_replay",
               "--out", str(cell), "--trace", str(trace), "--single", policy, fault]
        if args.warm_reissue:
            cmd.append("--warm-reissue")
        with cell.with_suffix(".log").open("wb") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=300, check=True)
        row = json.loads((cell / "measurement.json").read_text(encoding="utf-8"))
        with (out / "measurements.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(sequence=seq, pair=pair, **row)) + "\n")
        print(seq, policy, fault, row["metrics"], flush=True)


if __name__ == "__main__":
    main()
