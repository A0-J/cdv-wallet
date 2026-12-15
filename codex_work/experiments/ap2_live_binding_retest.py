"""Run the original live GPT-6 Luna/AP2 U2 flow with a trusted checkout-tool binding."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns, time
from types import SimpleNamespace
from unittest.mock import patch

from experiments.ap2_bound_checkout_replay import AP2, POLICIES, ROOT, audit, objects


MODEL = "gpt-6-luna"
BUDGET_USD = 0.40


def adapter(source, warm_reissue=False):
    sys.path.insert(0, str(source / "ap2_revision/harness"))
    import live_run as live
    from exp2v4_driver import LiveA2ATransport
    from phase1b_driver import A2AUser
    from v4_core import Surface

    class Transport(LiveA2ATransport):
        def __init__(self, run):
            super().__init__(run, A2AUser(run.rec))
            self.fault = run.fault
            self.stable = run.recovery_policy == "VA-Stable"
            self.current = None

        def approve(self, scope, origin):
            current = super().approve(scope, origin)
            if self.stable:
                self.current = current
                if warm_reissue and origin == "initial":
                    self.run.prepare_reissuer()
            return current

        def surface_issue(self, intent):
            if self.run.reissuer is None:
                current = super().surface_issue(intent)
            else:
                from exp2v4_driver import ITEM

                item = ITEM.format(intent["variant"])
                request = {"item_id": item, "price_cap": intent["cap"], "qty": 1, "matches": [{"item_id": item}]}
                before = perf_counter_ns()
                reply = self.run.reissuer.issue(request)
                self.run.recovery_timing["worker_rpc_ns"] = perf_counter_ns() - before
                self.run.recovery_timing["worker_crypto_ops"] = reply["operations"]
                ids = reply["ids"]
                current = self.run.track(ids["open_checkout_mandate"], {"variant": intent["variant"], "cap": intent["cap"]},
                                         pay_stem=ids["open_payment_mandate"])
                if current != ids["open_checkout_hash"]:
                    raise RuntimeError("Persistent worker returned an inconsistent mandate")
                self.ids[current] = ids
            if self.stable:
                self.current = current
            return current

        def propagate(self, channel, mandate):
            if not self.stable:
                return super().propagate(channel, mandate)
            self.events.append({"channel": "stable_logical_id", "new_id_push_required": False, "fault": self.fault})
            return False

        def purchase(self, client_h, price):
            selected = client_h
            if self.stable:
                with self.run.srv.lock:
                    if self.run.srv.status.get(self.current) != "active":
                        raise RuntimeError("Stable handle no longer resolves to an active signed mandate")
                    selected = self.current
                self.events.append({"channel": "authority_lookup", "object_replaced": selected != client_h})
            pair = self.run.mandates[selected]
            self.run.selection.write_text(json.dumps({"checkout": pair["chk"], "payment": pair["pay"],
                                                      "open_hash": selected}), encoding="utf-8")
            self.client_ids = (pair["chk"], pair["pay"])
            return super().purchase(selected, price)

    class Run(live.LiveRun):
        def __init__(self, policy, fault, out, ledger):
            self.recovery_policy = policy
            arm = "EDR-Sync" if policy == "VA-Stable" else policy
            super().__init__(arm, "P07_full_retract", "U2", out, fault=fault, agent="llm",
                             ledger=ledger, budget_usd=BUDGET_USD, model_id=MODEL, port_wait=20)
            self.selection = self.run_dir / "checkout-selection.json"
            self.binding_log = self.run_dir / "checkout-binding.jsonl"
            self.reissuer = None
            self.recovery_timing = {}

        def prepare_reissuer(self):
            from experiments.ap2_p07_reissue_worker import ReissueWorker

            try:
                self.reissuer = ReissueWorker(source / "ap2_revision/harness/surface_issue.py", self.env,
                                              self.run_dir / "surface-worker.log")
            except Exception as error:
                self.recovery_timing["worker_setup_error"] = str(error)
                raise
            self.recovery_timing.update(worker_startup_ns=self.reissuer.ready - self.reissuer.started,
                                        worker_ready_at=time())

        async def stop_async(self):
            try:
                if self.reissuer is not None:
                    self.reissuer.close()
                    self.reissuer = None
            finally:
                await super().stop_async()

        def execute_script(self, script, transport, user):
            if not warm_reissue:
                return live.run_script(self.arm, self.sid, script, None, self.U, transport, self.srv, user, "live")
            clock = self.recovery_timing
            open_approval, register, resume = Surface.open_approval, Surface.register, Surface._resume

            def approval(surface, scope, origin):
                if origin == "surface":
                    clock.update(start_ns=perf_counter_ns(), started_at=time())
                return open_approval(surface, scope, origin)

            def registered(surface, key, chk, pay, scope, origin):
                result = register(surface, key, chk, pay, scope, origin)
                if origin == "surface":
                    clock["end_ns"] = perf_counter_ns()
                return result

            def resumed(surface, *args, **kwargs):
                clock.update(start_ns=perf_counter_ns(), started_at=time())
                result = resume(surface, *args, **kwargs)
                clock["end_ns"] = perf_counter_ns()
                return result

            with patch.object(Surface, "open_approval", approval), patch.object(Surface, "register", registered):
                with patch.object(Surface, "_resume", resumed):
                    result = live.run_script(self.arm, self.sid, script, None, self.U, transport, self.srv, user, "live")
            result["recovery_timing"] = clock
            return result

        def start(self):
            real = live.subprocess
            def popen(argv, *args, **kwargs):
                if Path(argv[-1]).name == "launch_agent_v2.py":
                    kwargs["env"] = {**kwargs["env"],
                                     "EXP_BOUND_SOURCE": str(source / "ap2_revision/harness"),
                                     "EXP_BOUND_SELECTION": str(self.selection),
                                     "EXP_BOUND_LOG": str(self.binding_log)}
                    argv = [argv[0], str(Path(__file__).with_name("ap2_checkout_binding.py"))]
                return real.Popen(argv, *args, **kwargs)
            live.subprocess = SimpleNamespace(Popen=popen, TimeoutExpired=real.TimeoutExpired, STDOUT=real.STDOUT)
            try:
                super().start()
            finally:
                live.subprocess = real

        async def run_async(self):
            await self.stack.start()
            script = live.dev_scripts()[self.sid]
            user = live.jwk.JWK.generate(kty="EC", crv="P-256")
            before = self.receipts()
            transport = Transport(self)
            result = await asyncio.to_thread(self.execute_script, script, transport, user)
            result["transport_events"] = transport.events
            result["receipts_delta"] = self.receipts() - before
            return result

    return Run


def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def collect(run, fault, outcome):
    purchase = outcome.get("purchase") or {}
    proxy = purchase.get("proxy", [])
    turns = purchase.get("purchase_turns", [])
    codes = [t["error"]["error"] for t in turns if isinstance(t.get("error"), dict) and "error" in t["error"]]
    binding = read_jsonl(run.binding_log)
    codes += [event["code"] for event in binding if event["status"] == "refused"]
    # Count the native errors independently of what the model chose to emit in its summary.
    transcript = read_jsonl(run.run_dir / "events.jsonl")
    for event in transcript:
        if not event.get("name", "").startswith("check_product_now"):
            continue
        for item in objects(event.get("response")):
            if item.get("error") in ("checkout_hash_mismatch", "trusted_merchant_hash_mismatch"):
                codes.append(item["error"])
            if item.get("error") == "chain_verification_failed" and "transaction_id mismatch" in item.get("message", ""):
                codes.append("transaction_id_mismatch")
    return {"policy": run.recovery_policy, "fault": fault, "outcome": outcome.get("outcome"),
            "stage": purchase.get("stage"), "binding_observed": any(e["status"] == "captured" for e in binding),
            "binding_corrections": sum(e.get("model_argument_corrected", False) for e in binding),
            "hash_error": any(code in ("checkout_hash_mismatch", "trusted_merchant_hash_mismatch",
                                       "transaction_id_mismatch") for code in codes),
            "codes": sorted(set(codes)), "reserved": any((r.get("reserve") or {}).get("ok") for r in proxy),
            "processor_commit": any((r.get("commit") or {}).get("ok") for r in proxy),
            "completed": bool(outcome.get("committed") and any(t.get("complete") for t in turns)),
            "receipt_count": outcome.get("receipts_delta"), "resumes": outcome.get("safe_resumes", 0),
            "reissues": (outcome.get("counts") or {}).get("reissues", 0),
            "gate_reasons": [c.get("reason") for c in purchase.get("cp_decisions", [])],
            "model_calls": outcome.get("ledger_rows"), "error": outcome.get("error"),
            "run_dir": str(run.run_dir)}


def report(rows):
    columns = ("binding_observed", "hash_error", "reserved", "processor_commit", "completed")
    text = ["# Live LLM checkout binding retest", "",
            "| ID delivery | Policy | Runs | Checkout binding observed | Hash errors | Reserved | Processor committed | Order completed |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for fault in ("none", "loss"):
        for policy in POLICIES:
            group = [r for r in rows if r["fault"] == fault and r["policy"] == policy]
            n = len(group)
            if n:
                counts = " | ".join(f"{sum(bool(r[k]) for r in group)}/{n}" for k in columns)
                text.append(f"| {fault} | {policy} | {n} | {counts} |")
    text.extend(["", "Order completion requires a successful processor response and the agent's structured completion artifact.",
                 "Rows with infrastructure or model errors remain in the raw log."])
    return "\n".join(text) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--single", nargs=2, metavar=("POLICY", "FAULT"))
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--continue-existing", action="store_true")
    parser.add_argument("--warm-reissue", action="store_true")
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=args.continue_existing)
    os.environ.update(AP2_ROOT=str(AP2), PYTHONDONTWRITEBYTECODE="1")
    if "OPENAI_API_KEY" not in os.environ and os.environ.get("openai-api-key"):
        os.environ["OPENAI_API_KEY"] = os.environ["openai-api-key"]
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("OpenAI credential is unavailable")
    if args.single:
        policy, fault = args.single
        arm = "EDR-Sync" if policy == "VA-Stable" else policy
        sys.path.insert(0, str(args.source / "ap2_revision/harness"))
        from phase1a_run import run_env
        # run_env describes the per-cell sandbox and strips model credentials from service subprocesses.
        os.environ.update(run_env(args.out / "runs" / f"{arm}__P07_full_retract__U2__{fault}"))
        os.environ["EXP_LIVE_APPROVED"] = "1"  # this separately requested P07 U2 replay only
        run = adapter(args.source, warm_reissue=args.warm_reissue)(policy, fault, args.out, args.ledger)
        outcome = run.execute()
        result = collect(run, fault, outcome)
        if args.warm_reissue:
            result.update(warm_reissue=True, initial_issued=any(
                event["kind"] == "registered" and event.get("origin") == "initial"
                for event in outcome.get("timeline", [])), stop=outcome.get("stop"),
                error=result["error"] or run.recovery_timing.get("worker_setup_error"))
        (args.out / "row.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return
    manifest = {"model": MODEL, "budget_usd": BUDGET_USD, "user": "U2", "script": "P07_full_retract",
                "repeats": args.repeats, "original_audit": audit(args.source)}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    ledger = args.out / "llm-usage.jsonl"
    output = args.out / "runs.jsonl"
    rows = read_jsonl(output)
    for rep in range(args.repeats):
        for fault in ("none", "loss"):
            for policy in POLICIES:
                if any((r["repeat"], r["policy"], r["fault"]) == (rep, policy, fault) for r in rows):
                    continue
                if sum(r.get("cost_usd", 0) for r in read_jsonl(ledger)) >= BUDGET_USD:
                    raise SystemExit("Live replay reached the shared cost cap")
                cell = args.out / f"{rep:02}-{policy}-{fault}"
                proc = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "experiments.ap2_live_binding_retest",
                                       "--source", str(args.source), "--out", str(cell), "--ledger", str(ledger),
                                       "--single", policy, fault], stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, timeout=600)
                (cell / "worker.log").write_bytes(proc.stdout)
                row = json.loads((cell / "row.json").read_text(encoding="utf-8"))
                row["repeat"] = rep
                rows.append(row)
                with output.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row) + "\n")
                (args.out / "comparison.md").write_text(report(rows), encoding="utf-8")
                print(json.dumps(row), flush=True)
                if proc.returncode or row["error"] or not row["model_calls"]:
                    raise RuntimeError(f"Infrastructure failure in {cell}; inspect captured logs")


if __name__ == "__main__":
    main()

