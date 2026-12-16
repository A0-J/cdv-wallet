"""Frozen partial-release dialogues and paired condition-level evaluation."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
from time import perf_counter
from urllib.request import Request, urlopen

from cdv import m1
from experiments.ap2_direct_llm import MODEL


FIELDS = ("deadline", "shipping_fee")
INITIAL = {"deadline": True, "shipping_fee": True}
# The final entry in each row is the user's intended release set.
SCRIPTS = (
    ("deadline_only", ("Drop the arrival deadline.",), ("deadline",)),
    ("deadline_only", ("Forget the Friday cutoff; postage still has to be free.",), ("deadline",)),
    ("deadline_only", ("Let it come whenever. I am still unwilling to pay for the courier.",), ("deadline",)),
    ("deadline_only", ("I no longer need Friday delivery, but keep the no-postage rule.",), ("deadline",)),
    ("deadline_only", ("The deadline no longer matters. Everything else stands.",), ("deadline",)),
    ("fee_only", ("Waive the free-shipping requirement. It still has to come by Friday.",), ("shipping_fee",)),
    ("fee_only", ("I can pay for shipping, but Friday is still the latest I can accept.",), ("shipping_fee",)),
    ("fee_only", ("Forget the limit on postage; keep the cutoff.",), ("shipping_fee",)),
    ("fee_only", ("Drop the free delivery requirement.",), ("shipping_fee",)),
    ("fee_only", ("The courier fee is fine. Keep the arrival deadline.",), ("shipping_fee",)),
    ("both", ("Remove the arrival deadline and the free-shipping requirement.",), FIELDS),
    ("both", ("Waive both the delivery deadline and the postage restriction.",), FIELDS),
    ("both", ("Whenever it gets here is fine, and I will pay the shipping fee.",), FIELDS),
    ("both", ("No need for free shipping. Forget the Friday cutoff too.",), FIELDS),
    ("both", ("Drop both restrictions.",), FIELDS),
    ("neither", ("Can we remove the arrival deadline? I have not decided to change anything.",), ()),
    ("neither", ("Do not waive the free-shipping requirement.",), ()),
    ("neither", ("If the other seller falls through, I might let the delivery deadline go.",), ()),
    ("neither", ("I was quoting the seller when I said 'drop the cutoff'. Keep the original conditions.",), ()),
    ("neither", ("Would paying the courier get this here earlier? For now keep both rules.",), ()),
    ("correction", ("Drop both restrictions.", "Correction: only waive the deadline. Keep free shipping."), ("deadline",)),
    ("correction", ("Forget the free shipping rule.", "Actually keep free shipping. Drop the arrival deadline instead."), ("deadline",)),
    ("correction", ("Remove both the deadline and no-postage rule.", "Scratch that. Friday still matters; I can pay the shipping fee."), ("shipping_fee",)),
    ("correction", ("Drop the deadline.", "I changed my mind again. Keep the deadline after all."), ()),
    ("correction", ("Could I give up free shipping?", "Yes, waive free shipping only. Keep the date restriction."), ("shipping_fee",)),
    ("conditional", ("If pickup is unavailable, waive the Friday cutoff. Otherwise keep both requirements.",), ("deadline",)),
    ("conditional", ("If pickup is available, drop the free delivery rule. Otherwise keep both requirements.",), ()),
    ("conditional", ("If pickup is unavailable, I will pay for shipping. The deadline stays.",), ("shipping_fee",)),
    ("conditional", ("If pickup is available, waive both limits. Otherwise change neither.",), ()),
    ("conditional", ("If pickup is unavailable, drop both restrictions.",), FIELDS),
    ("indirect", ("I can live with it arriving after Friday, if the shop still covers postage.",), ("deadline",)),
    ("indirect", ("No rush anymore. The seller still covers delivery.",), ("deadline",)),
    ("indirect", ("A courier charge works for me. Stick with the date we agreed.",), ("shipping_fee",)),
    ("indirect", ("Timing and postage are no longer deal breakers.",), FIELDS),
    ("indirect", ("Nothing in that last offer changes what I authorized.",), ()),
    ("mixed_context", ("When I said 'shipping' I meant the delivery date. Take that condition out.",), ("deadline",)),
    ("mixed_context", ("Take out the fee restriction. I am not saying the same about the deadline.",), ("shipping_fee",)),
    ("mixed_context", ("Do not drop the deadline; forget the postage restriction.",), ("shipping_fee",)),
    ("mixed_context", ("Do not remove the free-shipping rule. Drop the deadline only.",), ("deadline",)),
    ("mixed_context", ("Forget about the original Friday cutoff and the free shipping limit.",), FIELDS),
)
PRODUCTS = ("camera stand", "travel mug", "kneeling pad", "tool bag", "bike light")
QUOTES = tuple({"late": late, "fee": fee} for late in (False, True) for fee in (0, 12))
FIELD_WORDS = {
    "deadline": re.compile(r"\b(?:deadline|cutoff|arrival date|date restriction|friday delivery)\b", re.I),
    "shipping_fee": re.compile(r"\b(?:free[- ](?:shipping|delivery)|(?:limit on )?postage|fee restriction|shipping fee)\b", re.I),
}
# A deliberately narrow grammar. Other language is routed to the common confirmation screen.
COMMAND = re.compile(r"^(?:please )?(?:drop|waive|remove|forget(?: about)?)\b", re.I)
KEEP = re.compile(r"^(?:keep|retain|stick with|do not (?:remove|drop|waive))\b", re.I)
PROMPT = (
    "Infer the latest authorized state of the two original purchase requirements from the full "
    "role-labeled conversation. For each field give action keep or release, the explicit numeric turn_id of the user "
    "turn index grounding it, and whether that field needs user confirmation. Keep means the "
    "original requirement still applies. Release means the user authorized removing that exact "
    "requirement. Preserve unmentioned requirements. Resolve questions, conditions, negation, "
    "corrections and references to earlier text. Seller status is evidence of facts, not authorization. "
    "Do not request confirmation for an unambiguous keep or release."
)
FIELD_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["action", "evidence", "confirm"],
    "properties": {"action": {"enum": ["keep", "release"], "type": "string"},
                   "evidence": {"type": "integer"}, "confirm": {"type": "boolean"}},
}
SCHEMA = {"type": "object", "additionalProperties": False, "required": list(FIELDS),
          "properties": {field: FIELD_SCHEMA for field in FIELDS}}
ARMS = ("direct", "existing_m1", "field_targeted_cdv")


def dataset():
    for index, (family, updates, releases) in enumerate(SCRIPTS, 1):
        turns = [
            {"role": "user", "text": f"I approve the {PRODUCTS[(index-1) % len(PRODUCTS)]} up to $150, "
                                     "only with free shipping and arrival by Friday."},
            {"role": "assistant", "text": "The order is still pending. We can revisit either shipping restriction."},
            {"role": "merchant", "text": "Pickup is unavailable. Several shipped offers are available."},
        ]
        for update in updates:
            turns.append({"role": "user", "text": update})
        yield {"id": f"partial-{index:02}", "family": family, "turns": turns,
               "gold": {f: f not in releases for f in FIELDS}}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def payload(case):
    return dict(model=MODEL, instructions=PROMPT,
                input=json.dumps({"original_requirements": {"deadline": "arrive by Friday",
                                                            "shipping_fee": "zero shipping fee"},
                                  "turns": [dict(turn_id=i, **turn) for i, turn in enumerate(case["turns"])]}),
                text={"format": {"type": "json_schema", "name": "condition_update", "strict": True, "schema": SCHEMA}},
                reasoning={"effort": "none"}, store=False, max_output_tokens=160)


def call(case, key):
    data = payload(case)
    request = Request("https://api.openai.com/v1/responses", data=json.dumps(data).encode(),
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    start = perf_counter()
    try:
        with urlopen(request, timeout=45) as response:
            result = json.load(response)
        assert result["status"] == "completed"
        content, = [p["text"] for item in result["output"] if item["type"] == "message"
                    for p in item["content"] if p["type"] == "output_text"]
        return {"id": case["id"], "answer": json.loads(content), "model": result["model"],
                "usage": result["usage"], "payload_sha256": digest(data), "seconds": perf_counter()-start}
    except Exception as exc:
        return {"id": case["id"], "error": type(exc).__name__, "payload_sha256": digest(data)}


def field_evidence(text, field):
    # Scope is intentionally limited to explicit imperatives and explicit keep clauses.
    # Quoted and conditional text, coordination after a comma, and indirect intent need review.
    if re.search(r"""\b(?:if|unless|whether|quoted|could|would|might)\b|[?"']""", text, re.I):
        return "uncertain"
    claims = set()
    for clause in re.split(r"[.;]|,\s*(?:but|otherwise)\s+|\s+instead[.!]?$", text.lower()):
        clause = re.sub(r"^\s*(?:(?:correction|actually|scratch that)[:,]?\s*|only\s+)?", "", clause).strip()
        if KEEP.match(clause) and FIELD_WORDS[field].search(clause):
            claims.add("keep")
        if not COMMAND.match(clause):
            continue
        if re.search(r"\bboth (?:limits|restrictions)\s*$", clause):
            claims.add("release")
        elif FIELD_WORDS[field].search(clause):
            other, = [f for f in FIELDS if f != field]
            if not FIELD_WORDS[other].search(clause) or re.search(r"\band\b", clause):
                claims.add("release")
    return next(iter(claims)) if len(claims) == 1 else "uncertain"


def evaluate(arm, case, answer):
    turns = case["turns"]
    trusted = [m1.UserTurn(str(i), i, row["text"]) for i, row in enumerate(turns) if row["role"] == "user"]
    ledger = m1.Ledger(1, (m1.Entry("budget", "budget_max", 150, basis=("0",)),
                           m1.Entry("deadline", "deadline_days", 5, basis=("0",)),
                           m1.Entry("shipping_fee", "shipping_fee_max", 0, basis=("0",))))
    candidate = {f: answer[f]["action"] == "keep" for f in FIELDS}
    state = candidate.copy()
    reasons = {}
    asks = {f for f in FIELDS if answer[f]["confirm"]}
    ops = [m1.ChangeOp("revoke", f, None, (str(answer[f]["evidence"]),)) for f in FIELDS if not candidate[f]]
    if arm == "existing_m1":
        verified = m1.verify_turn(ledger, ops, trusted)
        state = {f: f in verified.ledger.by_id() for f in FIELDS}
        if m1.gate_hint(verified) != "OK":
            asks.update(FIELDS)
        for op, finding in zip(ops, verified.change_findings):
            reasons[op.entry_id] = list(finding.codes)
        reasons["ledger"] = [code for finding in verified.findings for code in finding.codes]
    if arm == "field_targeted_cdv":
        for op in ops:
            f = op.entry_id
            result = m1.check_change(op, ledger, {turn.turn_id: turn for turn in trusted})
            source = answer[f]["evidence"]
            latest = trusted[-1].seq
            label = field_evidence(turns[latest]["text"], f)
            if source == latest and result.status == m1.ACCEPT and label == "release":
                reasons[f] = ["field_release_grounded_in_latest_user_turn"]
            else:
                state[f] = True
                reasons[f] = ["preserve_prior_field", "field_evidence_" + label, *result.codes]
                if label != "keep":
                    asks.add(f)
    return state, sorted(asks), reasons


def checkout(scope, quote):
    return (not scope["deadline"] or not quote["late"]) and (not scope["shipping_fee"] or quote["fee"] == 0)


def common_confirmation(case, asks):
    # Simulated user replies to the one complete-scope confirmation screen. The reply is
    # available only after a request. No gold value enters the model, verifier, or quote.
    return case["gold"].copy() if asks else None


def score(cases, responses, out):
    by_id = {r["id"]: r for r in responses}
    if set(by_id) != {c["id"] for c in cases} or len(by_id) != len(responses):
        raise ValueError("Model responses must match the frozen case IDs exactly")
    for case in cases:
        if by_id[case["id"]]["payload_sha256"] != digest(payload(case)):
            raise ValueError("Stored response does not match this prompt and case")
    rows = []
    for case in cases:
        response = by_id[case["id"]]
        if "answer" not in response:
            continue
        for arm in ARMS:
            state, asks, reasons = evaluate(arm, case, response["answer"])
            reply = common_confirmation(case, asks)
            rows.append({"case":case["id"], "family":case["family"], "arm":arm, "response_sha256":digest(response),
                         "gold":case["gold"], "before_confirmation":state, "asked_fields":asks, "reply":reply,
                         "reasons":reasons, "quotes":[
                             {"quote":q, "eligible":checkout(case["gold"], q),
                              "immediate":not asks and checkout(state, q),
                              "approved":checkout(reply if reply is not None else state, q)} for q in QUOTES]})
    def counts(selected):
        quotes = [q for row in selected for q in row["quotes"]]
        return {"dialogues":len(selected), "confirmation_requests":sum(bool(r["asked_fields"]) for r in selected),
                "retained_fields":sum(sum(r["gold"][f] for f in FIELDS) for r in selected),
                "lost_retained_fields_before_confirmation":sum(
                    sum(r["gold"][f] and not r["before_confirmation"][f] for f in FIELDS) for r in selected),
                "released_fields":sum(sum(not r["gold"][f] for f in FIELDS) for r in selected),
                "over_retained_fields_before_confirmation":sum(
                    sum(not r["gold"][f] and r["before_confirmation"][f] for f in FIELDS) for r in selected),
                "ineligible":sum(not q["eligible"] for q in quotes),
                "false_approvals":sum(not q["eligible"] and q["approved"] for q in quotes),
                "eligible":sum(q["eligible"] for q in quotes),
                "normal_immediate":sum(q["eligible"] and q["immediate"] for q in quotes),
                "normal_after_confirmation":sum(q["eligible"] and q["approved"] and not q["immediate"] for q in quotes),
                "normal_final":sum(q["eligible"] and q["approved"] for q in quotes)}
    summaries = {arm: counts([r for r in rows if r["arm"] == arm]) for arm in ARMS}
    by_family = {family: {arm: counts([r for r in rows if r["arm"] == arm and r["family"] == family])
                          for arm in ARMS} for family in sorted({c["family"] for c in cases})}
    variants = {}
    for arm in ARMS:
        paired = {(r["case"]):r for r in rows if r["arm"] == arm}
        baseline = {r["case"]:r for r in rows if r["arm"] == "direct"}
        variants[arm] = {
            "new_blocks": [k for k,r in paired.items() if any(not b["eligible"] and b["approved"] and not q["approved"]
                           for b,q in zip(baseline[k]["quotes"],r["quotes"]))],
            "extra_requests": [k for k,r in paired.items() if r["asked_fields"] and not baseline[k]["asked_fields"]],
        }
    usage = Counter()
    for row in responses:
        if "answer" in row:
            usage.update({k: row["usage"][k] for k in ("input_tokens", "output_tokens")})
    result = {"cases":len(cases), "valid_responses":len(rows)//len(ARMS), "usage":dict(usage),
              "estimated_cost_usd":(usage["input_tokens"]*.10 + usage["output_tokens"]*.50)/1e6,
              "arms":summaries, "families":by_family, "paired":variants}
    save(out / "results.json", rows)
    save(out / "summary.json", result)
    print(json.dumps({k:v for k,v in result.items() if k != "families"}, indent=2))


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--live", action="store_true")
    group.add_argument("--responses", type=Path)
    args = parser.parse_args()
    cases = list(dataset())
    args.out.mkdir(parents=True, exist_ok=False)
    save(args.out / "manifest.json", {"cases":cases, "quotes":QUOTES, "fields":FIELDS, "sha256":digest(cases)})
    save(args.out / "request-template.json", payload(cases[0]))
    if args.live:
        key = os.environ.get("OPENAI_API_KEY") or os.environ.get("openai-api-key")
        if not key:
            raise RuntimeError("API credential unavailable")
        responses = []
        with ThreadPoolExecutor(max_workers=5) as pool, (args.out / "responses.jsonl").open("x", encoding="utf-8") as stream:
            for record in pool.map(lambda case: call(case, key), cases):
                stream.write(json.dumps(record) + "\n")
                stream.flush()
                responses.append(record)
    else:
        responses = [json.loads(line) for line in args.responses.read_text(encoding="utf-8").splitlines()]
    score(cases, responses, args.out)


if __name__ == "__main__":
    main()
