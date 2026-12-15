"""P07 U2 replay through the actual AP2 sandbox, with checkout binding kept out of agent text."""

import argparse
import asyncio
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time


POLICIES = ("EDR-Sync", "VA-Stable", "EDS")
LIVE_PLAN = "ap2_revision/results/message_k/pilot"
RUN_NAME = "EDS__P07_full_retract__U2__loss"
ROOT = Path("C:/agentic-wallet-security/cdv-wallet")
AP2 = Path("C:/ct/external/ap2_upstream/AP2")


def digest(jwt):
    return urlsafe_b64encode(sha256(jwt.encode("ascii")).digest()).decode("ascii").rstrip("=")


def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)
    elif isinstance(value, str) and value.startswith("{"):
        try:
            obj = json.loads(value)
        except ValueError:
            return
        yield from objects(obj)


def audit(source):
    base = source / LIVE_PLAN / "runs" / RUN_NAME
    events = base / "events.jsonl"
    outcome = json.loads((base / "run_result.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines() if line.strip()]
    purchase, = (r for r in rows if r["name"] == "check_product_now_1")
    values = list(objects(purchase["response"]["events"]))
    hashes = {v["checkout_jwt_hash"] for v in values if isinstance(v.get("checkout_jwt_hash"), str)}
    args = {v["args"]["checkout_hash"] for v in values if v.get("name") == "create_payment_presentation"
            and isinstance(v.get("args"), dict) and "checkout_hash" in v["args"]}
    transaction = {v["transaction_id"] for v in values if isinstance(v.get("transaction_id"), str)}
    expected, = hashes
    supplied, = args
    signed, = transaction
    resume = [row for row in outcome["registry_log"] if row[2:4] == ["suspended", "active"]
              and row[4] == "user-signed resume"]
    jwt_hashes = {digest(v["checkout_jwt"]) for v in values
                  if isinstance(v.get("checkout_jwt"), str) and v["checkout_jwt"].count(".") == 2}
    if not resume or expected == supplied or supplied != signed:
        raise ValueError("Live trace does not establish the reported mismatch")
    return {"source_event": str(events), "event_sha256": sha256(events.read_bytes()).hexdigest(),
            "event_seq": purchase["seq"], "original_signed_resume": len(resume),
            "merchant_checkout_hash": expected, "hashes_recomputed_from_available_merchant_jwts": sorted(jwt_hashes),
            "payment_tool_argument": supplied, "signed_transaction_id": signed,
            "mismatch_positions": [i + 1 for i, (a, b) in enumerate(zip(expected, supplied)) if a != b],
            "cp_attempts": outcome["purchase"]["cp_tool_requests"],
            "reservation_requests": outcome["purchase"]["proxy_calls"], "completed": outcome["committed"],
            "error": outcome["purchase"]["purchase_turns"][0]["error"]["error"]}


def components(source):
    sys.path.insert(0, str(source / "ap2_revision/harness"))
    import live_run as live

    class BoundTransport(live.DeterministicTransport):
        def __init__(self, run, fault, policy):
            super().__init__(run, fault)
            self.policy = policy
            self.alias = {}
            self.anchor = None

        def approve(self, scope, origin):
            current_hash = super().approve(scope, origin)
            if self.policy == "VA-Stable":
                with self.run.srv.lock:
                    if self.run.srv.status.get(current_hash) != "active":
                        raise RuntimeError("Authority did not activate the newly issued mandate")
                    if self.anchor is None:
                        self.anchor = current_hash
                    self.alias[self.anchor] = current_hash
            return current_hash

        def propagate(self, channel, current_hash):
            if self.policy != "VA-Stable":
                return super().propagate(channel, current_hash)
            # The client keeps its logical reference; resolving current authority state needs no new-ID push.
            self.events.append({"channel": "stable_logical_id", "new_id_push_required": False, "fault": self.fault})
            return False

        async def _attempt(self, handle, price):
            if self.policy == "VA-Stable":
                with self.run.srv.lock:
                    current = self.alias[handle]
                self.events.append({"channel": "authority_lookup", "resolved_latest": True,
                                    "object_replaced": current != handle})
                handle = current
            case = self.scope[handle]
            if case["variant"] != 9 or price > case["cap"]:
                return {"stage": "agent_precheck", "committed": False, "proxy": []}
            run, start = self.run, time.perf_counter_ns()
            h = run.h
            h.http_trigger(live.P.ITEM, price, live.PRICE_STOCK)
            h.use(self.ids[handle])
            n_cp, n_proxy = run.cp_log_lines(), len(run.proxy.records)
            checkout_hash = None
            completed = False
            receipt_present = False
            stage = None
            error = None
            try:
                await h.precheck(live.P.ITEM)
                cart, checkout = await h.checkout(live.P.ITEM)
                checkout_hash = digest(checkout["checkout_jwt"])
                if checkout_hash != checkout["checkout_jwt_hash"]:
                    raise ValueError("merchant_checkout_hash_mismatch")
                # Both native tool sequences read this one object, without a model-to-tool hash hop.
                token = await h.pay(cart, checkout)
                order, receipt = await h.complete(checkout, token)
                completed = bool(order.get("order_id"))
                receipt_present = bool(order.get("checkout_receipt"))
                stage = "committed" if completed else "missing_order"
            except live.P.Rejected as exc:
                stage = f"{exc.party}:{exc.step}"
                payload = exc.resp or {}
                error = payload.get("error") if isinstance(payload, dict) else type(exc).__name__
                error = error or "ap2_tool_rejected"
            except ValueError as exc:
                stage, error = "checkout_binding", str(exc)
            proxy = run.proxy.records[n_proxy:]
            cp = [json.loads(line) for line in run.cp_log.read_text(encoding="utf-8").splitlines()
                  if line.strip()][n_cp:] if run.cp_log.exists() else []
            return {"stage": stage, "committed": completed, "receipt_present": receipt_present, "error": error,
                    "cp_reasons": [(row.get("info") or {}).get("reason") for row in cp],
                    "proxy": [{"reserve": r.get("reserve"), "commit": r.get("commit"), "release": r.get("release"),
                               "processor_success": r.get("processor_success")} for r in proxy],
                    "verified_checkout_hash": checkout_hash,
                    "wall_ms": (time.perf_counter_ns() - start) / 1e6}

    class BoundRun(live.LiveRun):
        def __init__(self, policy, fault, out):
            self.recovery_policy = policy
            super().__init__("EDR-Sync" if policy == "VA-Stable" else policy, "P07_full_retract", "U2",
                             out, fault=fault, agent="deterministic", port_wait=12)

        def a2a_probe(self):
            # Model evaluation is outside this replay. ADK still runs for the actual session update API.
            return {"skipped": "fixed U2 dialogue replay"}

        async def run_async(self):
            scripts, records = live.dev_scripts(), live.agent_records("AP2-Ref")
            await self.stack.start()
            await self.h.mcp("merchant", "check_product",
                             {"item_id": live.P.ITEM, "constraint_price_cap": 200})
            self.h.http_trigger(live.P.ITEM, 180, live.PRICE_STOCK)
            user = live.jwk.JWK.generate(kty="EC", crv="P-256")
            receipts_before = self.receipts()
            transport = BoundTransport(self, self.fault, self.recovery_policy)
            loop = asyncio.get_running_loop()
            def purchase(handle, price):
                future = asyncio.run_coroutine_threadsafe(transport.purchase_async(handle, price), loop)
                return future.result(timeout=120)
            transport.purchase = purchase
            result = await asyncio.to_thread(live.run_script, self.arm, self.sid, scripts[self.sid],
                                             records[self.sid], self.U, transport, self.srv, user, "recorded")
            result["transport_events"] = transport.events
            result["receipts_delta"] = self.receipts() - receipts_before
            return result

    return BoundRun


def row_result(policy, fault, repeat, result, run_dir):
    purchase = result.get("purchase") or {}
    reservations = sum(bool((p.get("reserve") or {}).get("ok")) for p in purchase.get("proxy", []))
    commits = sum(bool((p.get("commit") or {}).get("ok")) for p in purchase.get("proxy", []))
    return {"policy": policy, "fault": fault, "repeat": repeat, "outcome": result.get("outcome"),
            "stage": purchase.get("stage"), "reserves": reservations, "commits": commits,
            "completed": bool(result.get("committed")), "receipt_present": purchase.get("receipt_present", False),
            "cp_reasons": purchase.get("cp_reasons", []), "resumes": result.get("safe_resumes", 0),
            "reissues": (result.get("counts") or {}).get("reissues", 0),
            "ledger_rows": result.get("ledger_rows"), "error": result.get("error") or purchase.get("error"),
            "run_dir": str(run_dir)}


def report(rows):
    lines = ["# P07 U2 AP2 sandbox retest", "", "| ID update fault | Policy | Runs | Reserved | Processor commit | Order completed | Error / gate reason |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- |"]
    for fault in ("none", "loss"):
        for policy in POLICIES:
            group = [r for r in rows if r["fault"] == fault and r["policy"] == policy]
            if not group:
                continue
            reasons = ", ".join(sorted({e for r in group for e in [*r["cp_reasons"], r["error"]] if e})) or "-"
            n = len(group)
            counts = [sum(bool(r[k]) for r in group) for k in ("reserves", "commits", "completed")]
            lines.append(f"| {fault} | {policy} | {n} | " +
                         " | ".join(f"{count}/{n}" for count in counts) + f" | {reasons} |")
    lines += ["", "U2 uses the original scripted user policy and recorded dialogue. The merchant, credential provider, "
              "settlement proxy and payment processor are the actual AP2 sample processes. Checkout and payment "
              "presentations receive the same verified merchant checkout object through deterministic code."]
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=ROOT)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--policy", choices=POLICIES)
    p.add_argument("--fault", choices=("none", "loss"))
    p.add_argument("--single-run", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.repeats < 1:
        p.error("--repeats must be positive")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["AP2_ROOT"] = str(AP2)
    for variable in ("OPENAI_API_KEY", "openai-api-key", "GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        os.environ.pop(variable, None)
    if args.single_run:
        sys.path.insert(0, str(args.source / "ap2_revision/harness"))
        from phase1a_run import run_env
        arm = "EDR-Sync" if args.policy == "VA-Stable" else args.policy
        run_dir = args.out / "runs" / f"{arm}__P07_full_retract__U2__{args.fault}"
        os.environ.update(run_env(run_dir))
        runner = components(args.source)
        run = runner(args.policy, args.fault, args.out)
        record = run.execute()
        row = row_result(args.policy, args.fault, 0, record, run.run_dir)
        (args.out / "row.json").write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
        if record.get("error") or row["ledger_rows"] or not record.get("checks", {}).get("ports_free_after"):
            raise RuntimeError("Failed infrastructure, cleanup, or unexpected model usage")
        return

    trace = audit(args.source)
    (args.out / "original-trace-audit.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
    manifest = {"ap2_revision": subprocess.check_output(["git", "-C", str(AP2), "rev-parse", "HEAD"], text=True).strip(),
                "source_revision": subprocess.check_output(["git", "-C", str(args.source), "rev-parse", "HEAD"], text=True).strip()}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    rows = []
    for rep in range(args.repeats):
        for fault in ((args.fault,) if args.fault else ("none", "loss")):
            for policy in ((args.policy,) if args.policy else POLICIES):
                cell = args.out / f"{rep:02}-{policy}-{fault}"
                proc = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "experiments.ap2_bound_checkout_replay",
                                       "--source", str(args.source), "--out", str(cell), "--policy", policy,
                                       "--fault", fault, "--single-run"], stdout=subprocess.PIPE,
                                      stderr=subprocess.STDOUT, timeout=300)
                (cell / "worker.log").write_bytes(proc.stdout)
                row = json.loads((cell / "row.json").read_text(encoding="utf-8"))
                row["repeat"] = rep
                rows.append(row)
                with (args.out / "runs.jsonl").open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row) + "\n")
                (args.out / "comparison.md").write_text(report(rows), encoding="utf-8")
                print(json.dumps(row), flush=True)
                if proc.returncode:
                    raise RuntimeError(f"Failed infrastructure; inspect {cell / 'worker.log'}")


if __name__ == "__main__":
    main()