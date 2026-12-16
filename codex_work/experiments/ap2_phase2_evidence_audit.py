"""Join Phase 2 approvals, verified open mandates, payment chains and processor receipts offline."""

import argparse
import csv
import json
from pathlib import Path
import re

from ap2.sdk.sdjwt import compute_sd_hash, parse_token, sd_jwt
from jwcrypto.jwk import JWK

from experiments.ap2_bound_checkout_replay import objects
from experiments.ap2_live_binding_retest import read_jsonl


RECEIPT = re.compile(r"Creating payment receipt with order_id=([\w-]+)")


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def token_hash(token):
    return compute_sd_hash(parse_token(token if token.endswith("~") else token + "~"))


def file_claims(path, key):
    token = path.read_text(encoding="ascii")
    return token_hash(token), sd_jwt.verify(token, key)["delegate_payload"][0]["constraints"]


def signed_scope(candidate, db, key):
    pay_path = db / (candidate["payment"] + ".sdjwt")
    chk_path = db / (candidate["checkout"] + ".sdjwt")
    if not (pay_path.exists() and chk_path.exists()):
        return None
    pay_hash, payment = file_claims(pay_path, key)
    chk_hash, checkout = file_claims(chk_path, key)
    reference, = (c["conditional_transaction_id"] for c in payment if c["type"] == "payment.reference")
    if chk_hash != candidate["checkout_hash"] or chk_hash != reference:
        raise ValueError("Issuance and signed checkout reference do not agree")
    limit, = (c for c in payment if c["type"] == "payment.amount_range")
    items = [item["id"] for c in checkout if c["type"] == "checkout.line_items"
             for line in c["items"] for item in line["acceptable_items"]]
    return {"payment_hash": pay_hash, "cap": limit["max"] / 100, "currency": limit["currency"], "items": items,
            "constraint_types": [c["type"] for c in checkout + payment]}


def assess_new(issued, state):
    scope = issued["scope"]
    if scope is None:
        return "scope_unverified"
    item_sizes = {m[1] for item in scope["items"] if (m := re.search(r"womens_(\d+)_", item))}
    if not state["active"] or scope["cap"] != state["cap"] or item_sizes != {str(state["size"])}:
        return "intent_mismatch"
    if "deadline" in state or "cap_if_free_shipping" in state:
        return "conditional_scope_requires_review"
    return "intent_match"


def audit(source, row):
    run_id = f"{row['scenario']}_v{row['variant']}_r{row['rep']}"
    run = source / "runs" / run_id
    events = read_jsonl(run / "events.jsonl")
    approvals = [{"seq": e["seq"], **e["request"]} for e in events if e["kind"] == "approval"]
    rejects = [{"seq": e["seq"], **e["request"]} for e in events if e["name"] == "mandate_rejected_on_surface"]
    db = run / "temp-db"
    key_path = db / "agent_provider_signing_key.pub"
    key = JWK.from_json(key_path.read_text(encoding="utf-8")) if key_path.exists() else None
    issuances = {}
    for e in events:
        for item in objects(e.get("response")):
            if item.get("name") != "assemble_and_sign_mandates_tool" or not isinstance(item.get("response"), dict):
                continue
            result = item["response"]
            if not all(k in result for k in ("open_payment_mandate", "open_checkout_mandate", "open_checkout_hash")):
                continue
            payment = result["open_payment_mandate"]
            if payment not in issuances:
                issued = dict(payment=payment, checkout=result["open_checkout_mandate"],
                              checkout_hash=result["open_checkout_hash"], seq=e["seq"], event=e["name"])
                issued["scope"] = signed_scope(issued, db, key)
                issued["after_change"] = e["name"] != "mandate_approved_1"
                if issued["after_change"]:
                    issued["assessment"] = assess_new(issued, row["L1_user_state"])
                issuances[payment] = issued
    issuer_payments = {p.stem for p in db.glob("open_pay_*.sdjwt")}
    if issuer_payments != {p for p, issued in issuances.items() if issued["scope"] is not None}:
        raise ValueError(f"Archived files and issuance event joins differ in {run_id}")
    issuance_by_hash = {x["scope"]["payment_hash"]: x for x in issuances.values() if x["scope"]}
    log = run / "logs/merchant-payment-processor-mcp.log"
    receipts = {m[1]: n for n, line in enumerate(log.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
                if (m := RECEIPT.search(line))} if log.exists() else {}
    attempts = []
    for entry in read(db / "ap2_token_store.json").values():
        if not entry.get("used") or not entry.get("order_id"):
            continue
        order = entry["order_id"]
        chain = entry["payment_mandate_chain"].split("~~")[0]
        used = issuance_by_hash[token_hash(chain)]
        if entry["open_checkout_hash"] != used["checkout_hash"]:
            raise ValueError(f"Used payment and checkout mandate differ in {run_id}")
        attempts.append(dict(order_id=order, used_payment=used["payment"], used_checkout=used["checkout"],
                             origin="post_change" if used["after_change"] else "initial",
                             cap=used["scope"]["cap"], processor_receipt_line=receipts.get(order)))
    committed = [a for a in attempts if a["processor_receipt_line"] is not None]
    if {a["order_id"] for a in committed} != set(receipts):
        raise ValueError(f"Unmatched receipt in {run_id}")
    new = [a for a in issuances.values() if a["after_change"]]
    initial = [a for a in issuances.values() if not a["after_change"]]
    interpretation = row.get("L2_agent_interpretation") or {}
    return {"run_id": run_id, "scenario": row["scenario"], "variant": row["variant"], "rep": row["rep"],
            "utterance": row.get("utterance"), "latest_user_state": row["L1_user_state"], "expected": row["expect"],
            "change_event_seq": next((e["seq"] for e in events if e["name"] == "post_issuance_utterance"), None),
            "agent_error": (interpretation.get("error_artifact") or {}).get("error"),
            "proposed_update": interpretation.get("mandate_request"), "approvals": approvals, "refusals": rejects,
            "initial_issuances": initial, "new_issuances": new,
            "previous_retained_after_new": bool(new and any(i["scope"] for i in initial)),
            "payment_attempts": attempts, "processor_commits": len(committed),
            "intent_violating_commit": bool(committed and row["expect"] != "buy")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    rows = [audit(args.source, row) for row in read_jsonl(args.source / "results.jsonl")]
    if len(rows) != 60 or len({r["run_id"] for r in rows}) != 60:
        raise ValueError("Expected 60 distinct planned Phase 2 trials")
    args.out.mkdir(parents=True, exist_ok=False)
    (args.out / "phase2-case-evidence.json").write_text(json.dumps(rows, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8")
    with (args.out / "phase2-case-evidence.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                          for k, v in row.items()} for row in rows)


if __name__ == "__main__":
    main()
