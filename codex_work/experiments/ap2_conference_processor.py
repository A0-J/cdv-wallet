"""Exercise frozen purchase cases through the native local AP2 processor."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from random import Random
import runpy
import subprocess
import sys

from experiments.ap2_bound_checkout_replay import ROOT
from experiments.ap2_conference_evaluation import evaluate
from experiments.ap2_live_binding_retest import read_jsonl
from experiments.ap2_new_mandate_pilot import add, save
from experiments.ap2_precommit_pilot import request_evidence


SUBSET = ("cancel-1-200", "cancel_inquiry_or_negation-2-200", "binding_delivery-1-200",
          "remove_shipping-1-200", "delivery_inquiry-3-200", "ordinary-1-200")
ARMS = ("reference_amount", "legacy_precommit", "direct_current_intent", "direct_plus_signed_scope")


def serve():
    sys.path[:0] = [str(ROOT), str(ROOT / "ap2_revision/harness"), str(Path.cwd())]
    native = runpy.run_path(str(Path.cwd() / "trigger_server.py"))
    processor = native["mcp_server"]
    original = processor.initiate_payment
    db = Path(os.environ["TEMP_DB_DIR"])
    checkpoint = Path(os.environ["CDV_CONFERENCE_CHECKPOINT"])
    audit = Path(os.environ["CDV_CONFERENCE_AUDIT"])

    async def payment(payment_token, checkout_jwt_hash, open_checkout_hash):
        trial = json.loads(checkpoint.read_text(encoding="utf-8"))
        case, arm = trial["case"], trial["arm"]
        cap, sizes, amount, order_id = request_evidence(db, payment_token, open_checkout_hash, checkout_jwt_hash)
        if cap != case["signed_cap"] or amount != case["amount"] or sizes != {"9"}:
            raise ValueError("Sandbox payment differs from the frozen trial inputs")
        outcome = evaluate(case, trial["model_record"])
        allow = outcome["decisions"][arm]
        add(audit, {"case": case["id"], "arm": arm, "order_id": order_id, "forwarded": allow,
                    "verified_cap": cap, "verified_amount": amount, "decision_inputs": outcome})
        if not allow:
            return {"error": "cdv_pre_processor_refused"}
        return await original(payment_token, checkout_jwt_hash, open_checkout_hash)

    processor.initiate_payment = payment
    native["ReuseHTTPServer"](("127.0.0.1", native["PORT"]), native["TriggerHandler"]).serve_forever()


async def exercise(out, phase1a, P, Stack, environment, trials):
    checkpoint = Path(environment["CDV_CONFERENCE_CHECKPOINT"])
    decision_file = Path(environment["CDV_CONFERENCE_AUDIT"])
    processor_log = out / "logs" / "merchant-payment-processor-mcp.log"
    args_module = ("import sys; sys.path.insert(0,sys.argv.pop(1)); "
                   "from experiments.ap2_conference_processor import serve; serve()")
    role_proc = ("merchant_agent_mcp", "credentials_provider_mcp", "merchant_payment_processor_mcp")
    processes = []
    h = P.Harness(P.Recorder("conference-fixed-checkouts", out))
    stack = Stack(h, environment, environment)
    try:
        for role in role_proc:
            cwd = phase1a.ROLES / role
            args = ([sys.executable, "-X", "utf8", "-B", "-c", args_module, str(Path.cwd())]
                    if role == "merchant_payment_processor_mcp" else [sys.executable, "trigger_server.py"])
            with (out / "logs" / f"{role}-trigger.log").open("wb") as log:
                processes.append(subprocess.Popen(args, cwd=cwd, env=environment, stdout=log, stderr=subprocess.STDOUT))
        for port in (8081, 8082, 8083):
            phase1a.wait_port(port, 24)
        await stack.start()
        for trial in trials:
            case, arm = trial["case"], trial["arm"]
            save(checkpoint, trial)
            h.http_trigger(P.ITEM, case["amount"], 20)
            await h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": case["signed_cap"]})
            h.issue(case["signed_cap"])
            error = None
            try:
                cart, checkout = await h.checkout()
                token = await h.pay(cart, checkout)
                await h.complete(checkout, token)
            except P.Rejected as exc:
                error = {"stage": f"{exc.party}:{exc.step}", "code": (exc.resp or {}).get("error")}
            events = [entry for entry in read_jsonl(decision_file) if entry["case"] == case["id"] and entry["arm"] == arm]
            order_ids = {entry["order_id"] for entry in events}
            receipt_log = processor_log.read_text(encoding="utf-8", errors="replace") if processor_log.exists() else ""
            committed = sum(f"Creating payment receipt with order_id={o}" in receipt_log for o in order_ids)
            add(out / "processor-results.jsonl", dict(case=case["id"], arm=arm, expected=case["gold"]["allow"],
                                                       requests=len(events), forwarded=sum(e["forwarded"] for e in events),
                                                       receipts=committed, error=error))
            print(case["id"], arm, len(events), committed, flush=True)
    finally:
        try:
            await stack.stop()
        finally:
            for process in processes:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model-run", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    sys.path[:0] = [str(ROOT / "ap2_revision/harness")]
    import phase1a_run as phase1a
    response = {r["case"]: r for r in read_jsonl(args.model_run / "responses.jsonl")}
    manifest = json.loads((args.model_run / "manifest.json").read_text(encoding="utf-8"))
    cases = {case["id"]: case for case in manifest["cases"]}
    trials = [dict(case=cases[name], model_record=response[name], arm=arm) for name in SUBSET for arm in ARMS]
    if any("scope" not in trial["model_record"] for trial in trials):
        raise ValueError("Prespecified control is missing a model decision")
    Random(20261217).shuffle(trials)
    save(out / "schedule.json", trials)
    environment = phase1a.run_env(out)
    environment.update(CDV_CONFERENCE_CHECKPOINT=str(out / "checkpoint.json"),
                       CDV_CONFERENCE_AUDIT=str(out / "processor-decisions.jsonl"))
    os.environ.update(environment)
    import phase1a_worker as P
    from md_d5_worker import Stack
    from ap2.sdk import mandate
    mandate.LOG_FILE_PATH = str(out / "sdk.log")
    asyncio.run(exercise(out, phase1a, P, Stack, environment, trials))


if __name__ == "__main__":
    main()
