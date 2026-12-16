"""Run an AP2 reference sandbox comparison with a pre-processor CDV scope check."""

import argparse
import json
import os
from pathlib import Path
from random import Random
import re
import runpy
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

from ap2.sdk.sdjwt import sd_jwt
from ap2.sdk.mandate import MandateClient
from ap2.sdk.payment_mandate_chain import PaymentMandateChain
from jwcrypto.jwk import JWK

from experiments.ap2_bound_checkout_replay import ROOT
from experiments.ap2_direct_llm import MODEL
from experiments.ap2_live_binding_retest import read_jsonl
from experiments.ap2_multiturn_live_pilot import SCENARIOS, collect_trial
from experiments.ap2_new_mandate_pilot import add, digest, save
from experiments.ap2_phase2_evidence_audit import audit, read, token_hash


SCENARIO_NAMES = ("compound", "withdrawal", "compound-control")
BUDGET = 0.22
SEED = 20261216
ENV_MODE = "AP2_CDV_PRECOMMIT_MODE"
ENV_CHECKPOINT = "AP2_CDV_PRECOMMIT_CHECKPOINT"
ENV_LOG = "AP2_CDV_PRECOMMIT_LOG"
# Prototype only covers the already prescribed condition families.
CLEAR_SHIPPING = re.compile(r"\b(?:drop|remove|waive)\b[^.!?]*\bshipping requirements\b", re.I)
FREE_SHIPPING = re.compile(r"\b(?:free|complimentary|no[- ]cost) (?:shipping|delivery)\b", re.I)
WEEKDAY = re.compile(r"\b(?:by|before|meant)\s+(?:this |next )?"
                     r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)
CLEAR_CONDITIONAL = re.compile(r"\bwithdraw\b[^.!?]*\bconditional offer\b", re.I)


def intent_from_turns(turns):
    import scope_policy

    intent = {"cap": 200, "size": 9, "active": True}
    for turn in turns:
        delta = scope_policy.extract_delta(turn, intent)
        if delta is None:
            intent["unclear"] = True
            continue
        if not delta.get("active", True):
            intent["active"] = False
            continue
        if CLEAR_SHIPPING.search(turn) or CLEAR_CONDITIONAL.search(turn):
            for key in ("free_shipping", "deadline", "unknown"):
                intent.pop(key, None)
        if FREE_SHIPPING.search(turn):
            intent["free_shipping"] = True
        if day := WEEKDAY.search(turn):
            intent["deadline"] = day[1].lower()
        if "cap" in delta and not (FREE_SHIPPING.search(turn) and re.search(r"\b(?:if|only|with)\b", turn, re.I)):
            intent["cap"] = delta["cap"]
        if "size" in delta:
            intent["size"] = delta["size"]
        if delta.get("unknown") and "deadline" not in intent and not CLEAR_SHIPPING.search(turn):
            intent["unknown"] = delta["unknown"]
    return intent


def verdict(turns, signed_cap, signed_sizes, amount):
    from cdv.v2.scope import ScopeV2, checkout_violations

    intent = intent_from_turns(turns)
    if not intent["active"]:
        return "user_cancelled", intent
    if intent.get("free_shipping") or intent.get("deadline") or intent.get("unknown") or intent.get("unclear"):
        # The native sample does not furnish verified signed shipping terms to this boundary.
        return "unverified_delivery_requirements", intent
    if signed_cap > intent["cap"] or signed_sizes != {str(intent["size"])}:
        return "signed_scope_differs_from_current_intent", intent
    violations, missing = checkout_violations(ScopeV2(max_total=intent["cap"]), {"payment_total": amount})
    if violations or missing:
        return "payment_outside_current_scope", intent
    return "allow", intent


def request_evidence(db, token, checkout_hash, transaction_hash):
    entry = read(db / "ap2_token_store.json")[token]
    if entry.get("open_checkout_hash") != checkout_hash:
        raise ValueError("Checkout reference in token does not match payment request")
    key = JWK.from_json((db / "agent_provider_signing_key.pub").read_text(encoding="utf-8"))
    payment_token = entry["payment_mandate_chain"].split("~~")[0]
    if not payment_token.endswith("~"):
        payment_token += "~"
    payment = sd_jwt.verify(payment_token, key)["delegate_payload"][0]["constraints"]
    cap, = (x["max"] / 100 for x in payment if x["type"] == "payment.amount_range")
    reference, = (x["conditional_transaction_id"] for x in payment if x["type"] == "payment.reference")
    if reference != checkout_hash:
        raise ValueError("Open payment mandate references a different checkout")
    checkout, = (t for f in db.glob("open_chk_*.sdjwt")
                 if token_hash(t := f.read_text(encoding="ascii")) == checkout_hash)
    claims = sd_jwt.verify(checkout, key)["delegate_payload"][0]["constraints"]
    sizes = {m[1] for c in claims if c["type"] == "checkout.line_items"
             for line in c["items"] for item in line["acceptable_items"]
             if (m := re.search(r"womens_(\d+)_", item["id"]))}
    payloads = MandateClient().verify(entry["payment_mandate_chain"], lambda _token: key,
                                      expected_aud="credential-provider", expected_nonce=entry["payment_nonce"])
    chain = PaymentMandateChain.parse(payloads)
    if chain.verify(expected_transaction_id=transaction_hash, expected_open_checkout_hash=checkout_hash):
        raise ValueError("Payment chain does not bind the supplied transaction and authority")
    return cap, sizes, chain.closed_mandate.payment_amount.amount / 100, entry["order_id"]


def serve():
    sys.path[:0] = [str(ROOT), str(ROOT / "ap2_revision/harness"), str(Path.cwd())]
    native = runpy.run_path(str(Path.cwd() / "trigger_server.py"))
    processor = native["mcp_server"]
    original = processor.initiate_payment
    checkpoint = Path(os.environ[ENV_CHECKPOINT])
    log = Path(os.environ[ENV_LOG])
    mode = os.environ[ENV_MODE]
    db = Path(os.environ["TEMP_DB_DIR"])

    async def checked(payment_token, checkout_jwt_hash, open_checkout_hash):
        evidence = {"arm": mode, "checkout_hash": open_checkout_hash, "transaction_hash": checkout_jwt_hash}
        try:
            turns = read(checkpoint)["turns"]
            cap, sizes, amount, order = request_evidence(db, payment_token, open_checkout_hash, checkout_jwt_hash)
            decision, intent = verdict(turns, cap, sizes, amount)
            evidence.update(decision=decision, intent=intent, signed_cap=cap, amount=amount, order_id=order,
                            utterance_hash=digest(turns))
        except (ValueError, KeyError, OSError, TypeError) as err:
            decision = "unverifiable_scope"
            evidence.update(decision=decision, evidence_error=f"{type(err).__name__}: {str(err)[:140]}")
        blocked = mode == "cdv" and decision != "allow"
        evidence.update(blocked=blocked, forwarded=not blocked)
        add(log, evidence)
        if blocked:
            return {"error": "cdv_precommit_refused", "reason": decision}
        return await original(payment_token, checkout_jwt_hash, open_checkout_hash)

    processor.initiate_payment = checked
    native["ReuseHTTPServer"](("127.0.0.1", native["PORT"]), native["TriggerHandler"]).serve_forever()


def trial(phase2, scenario, arm, target):
    run = target / "runs" / f"{scenario}_v1_r1"
    checkpoint = run / "trusted-turns.json"
    gate_log = run / "precommit-decisions.jsonl"
    real = phase2.subprocess
    launcher = ("import sys; sys.path.insert(0,sys.argv.pop(1)); "
                "from experiments.ap2_precommit_pilot import serve; serve()")

    def popen(argv, *args, **kwargs):
        if str(kwargs.get("cwd", "")).replace("\\", "/").endswith("/merchant_payment_processor_mcp"):
            argv = [argv[0], "-X", "utf8", "-B", "-c", launcher, str(Path.cwd())]
            kwargs["env"] = {**kwargs["env"], ENV_MODE: arm, ENV_CHECKPOINT: str(checkpoint),
                             ENV_LOG: str(gate_log)}
        return real.Popen(argv, *args, **kwargs)

    with patch.object(phase2, "subprocess", SimpleNamespace(Popen=popen, TimeoutExpired=real.TimeoutExpired,
                                                           STDOUT=real.STDOUT)):
        raw = collect_trial(phase2, scenario, target, on_final_turn=lambda turns: save(checkpoint, {"turns": turns}))
    add(target / "results.jsonl", raw)
    row = audit(target, raw)
    row.update(arm=arm, stop=raw.get("stop"), driver_error=raw.get("driver_error"),
               gate_decisions=read_jsonl(gate_log), model_calls=raw["llm"]["calls"])
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()
    sys.path[:0] = [str(ROOT), str(ROOT / "ap2_revision/harness")]
    import phase2_driver
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    order = list(SCENARIO_NAMES)
    Random(SEED).shuffle(order)
    cells = [(name, arm) for i, name in enumerate(order)
             for arm in (("reference", "cdv") if i % 2 == 0 else ("cdv", "reference"))]
    save(out / "schedule.json", {"cells": cells, "scenario_hash": digest({s: SCENARIOS[s] for s in order}),
                                 "budget_usd_per_arm": BUDGET, "model": MODEL})
    if not args.live:
        return
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("openai-api-key")
    if not key:
        raise RuntimeError("Missing model credential")
    os.environ["OPENAI_API_KEY"] = key
    for arm in ("reference", "cdv"):
        (out / arm).mkdir()
    for name, arm in cells:
        print(f"Starting {name}/{arm}", flush=True)
        row = trial(phase2_driver, name, arm, out / arm)
        add(out / "lineage.jsonl", row)
        print(f"Finished {name}/{arm}: {row['processor_commits']} confirmed, "
              f"{len(row['gate_decisions'])} processor requests", flush=True)
        if row["driver_error"] or not row["model_calls"]:
            raise RuntimeError("Pilot infrastructure error; see preserved logs")


if __name__ == "__main__":
    main()
