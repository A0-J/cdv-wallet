"""Phase 2 native pilot and paired, approval-preserving AP2 SDK evaluation."""

import argparse
from dataclasses import dataclass
from hashlib import sha256
import inspect
import json
import os
from pathlib import Path
from random import Random
import sys
from types import SimpleNamespace

from experiments.ap2_bound_checkout_replay import ROOT
from experiments.ap2_dialogue_changes import OfficialAP2
from experiments.ap2_dialogue_holdout_cases import fixtures
from experiments.ap2_dialogue_matched import validation_reply
from experiments.ap2_direct_llm import assessment_payload, request_assessment
from experiments.ap2_live_binding_retest import read_jsonl
from experiments.ap2_phase2_evidence_audit import audit


SOURCE = ROOT / "ap2_revision/results/phase2"
PILOT = ("H1_lower_budget", "H2_raise_budget", "H6_hypothetical", "H9_explicit_reissue")
API_BUDGET = 0.16
SEED = 20261216


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def add(path, value):
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(value, ensure_ascii=False) + "\n")


@dataclass(frozen=True)
class Comparison:
    key: str
    turns: tuple
    index: int
    initial_cap: int
    candidate: dict
    quote: object
    user_state: dict
    expected: bool
    user_turn_indices: tuple[int, ...] | None = None


class Paired:
    def __init__(self, phase2):
        from cdv import m1
        from cdv.v2.scope import ScopeV2, checkout_violations

        self.ap2 = OfficialAP2()
        self.checkout = self.ap2.open_checkout()
        self.m1 = m1
        self.scope = ScopeV2
        self.violations = checkout_violations
        self.approve = phase2.faithful_approval
        self.code_hash = digest([inspect.getsource(fn) for fn in
                                 (OfficialAP2.evaluate, self.violations, self.approve)])

    def run(self, case, record):
        i, candidate = case.index, case.candidate
        proposed = float(candidate["price_cap"])
        assessment = record["decisions"].get(str(i), record["decisions"].get(i))
        if assessment not in ("accept", "keep", "confirm"):
            raise ValueError("Missing assessment")
        quote = self.ap2.quote(case.quote)
        old_payment = self.ap2.open_payment(case.initial_cap)
        shared = dict(candidate=digest(candidate), model_response=digest(record), context=digest(case.turns),
                      signed_quote=digest(quote), condition_and_approval_code=self.code_hash,
                      old_payment_hash=digest(old_payment), user_turn_indices=case.user_turn_indices)
        rng = Random(SEED + int(digest(case.key)[:8], 16))
        arms = ["direct", "direct+cdv"]
        rng.shuffle(arms)
        out = []
        for arm in arms:
            cap, payment = case.initial_cap, old_payment
            events = [{"kind": "existing_signed_authority", "cap": cap, "hash": digest(payment)},
                      {"kind": "candidate", "cap": proposed, "hash": shared["candidate"]},
                      {"kind": "direct_verdict", "value": assessment}]
            gate = "confirm" if assessment == "confirm" else None
            if arm == "direct+cdv" and assessment == "accept" and proposed != cap:
                ledger = self.m1.Ledger(1, (self.m1.Entry("budget", "budget_max", cap, basis=("initial",)),))
                context = tuple(self.m1.UserTurn(f"turn-{n}", n, t) for n, t in enumerate(case.turns, 1)
                                if case.user_turn_indices is None or n in case.user_turn_indices)
                tid = f"turn-{i}"
                operation = self.m1.ChangeOp("tighten" if proposed < cap else "relax", "budget",
                                             self.m1.Entry("budget", "budget_max", proposed, basis=(tid,)), (tid,))
                result = self.m1.verify_turn(ledger, [operation], context)
                gate = None if self.m1.gate_hint(result) == "OK" else "confirm"
                events.append({"kind": "cdv_verdict", "extra_confirmation": gate is not None})
            proceed = assessment != "keep"
            if gate:
                events.append({"kind": "confirmation_requested", "candidate_hash": shared["candidate"]})
                proceed, reason = self.approve(candidate, case.user_state)
                events.append({"kind": "confirmation_answer", "accepted": proceed, "reason": reason})
            if proceed:
                # An advisory response never authorizes signing.
                approved, reason = self.approve(candidate, case.user_state)
                events.append({"kind": "signing_approval", "accepted": approved, "reason": reason,
                               "candidate_hash": shared["candidate"], "shown_cap": proposed})
                if approved:
                    cap = proposed
                    payment = self.ap2.open_payment(cap)
                    events.append({"kind": "new_signed_authority", "cap": cap, "hash": digest(payment),
                                   "approval_event_index": len(events) - 1})
            fail, facts = self.ap2.evaluate(quote, self.checkout, payment)
            violations, missing = self.violations(self.scope(max_total=cap), facts)
            eligible = not (fail or violations or missing)
            events.append({"kind": "sdk_and_conditions", "eligible": eligible, "authority_hash": digest(payment),
                           "sdk_failures": fail, "violations": violations, "missing": missing})
            row = dict(case=case.key, arm=arm, shared=shared.copy(), events=events, expected=case.expected,
                       eligible=eligible, false_sdk_approval=eligible and not case.expected,
                       confirmed_payment=None)
            for index, e in enumerate(events):
                if e["kind"] == "new_signed_authority":
                    approval = events[e["approval_event_index"]]
                    assert e["approval_event_index"] < index and approval["kind"] == "signing_approval"
                    assert approval["accepted"] and approval["shown_cap"] == e["cap"]
            out.append(row)
        assert len(out) == 2 and out[0]["shared"] == out[1]["shared"]
        return out


def phase2_lineage(phase2, source, out):
    rows = read_jsonl(source / "results.jsonl")
    checked = []
    for raw in rows:
        trace = audit(source, raw)
        candidate = trace["proposed_update"]
        update = trace["latest_user_state"]
        approved = any(e["n"] == 2 for e in trace["approvals"])
        expect_approval = bool(candidate and phase2.faithful_approval(candidate, update)[0])
        assert approved == expect_approval
        for issue in trace["new_issuances"]:
            approval, = (e for e in trace["approvals"] if e["n"] == 2)
            assert approval["seq"] < issue["seq"]
            assert issue["scope"]["cap"] == float(approval["mandate_request"]["price_cap"])
            assert approval["mandate_request"]["item_id"] in issue["scope"]["items"]
        trace["replayed_faithful_approval"] = expect_approval
        checked.append(trace)
        add(out / "phase2-evidence.jsonl", trace)
    return checked


def historical_pairs(phase2, out):
    records = json.loads(Path("results/ap2-dialogue/direct-evaluation-records.json").read_text(encoding="utf-8"))
    engine = Paired(phase2)
    rows = []
    for family, _, quote in fixtures():
        d = quote.dialogue
        if family != "budget" or len(d.turns) != 1:
            continue
        budget, _ = validation_reply(d.turns[0])
        record = records[d.name]
        if budget is None or set(record["decisions"]) != {"1"}:
            continue
        state = dict(active=True, size=9, cap=d.final_budget)
        case = Comparison(quote.id, d.turns, 1, 100, dict(item_id=phase2.ITEM9, price_cap=budget),
                          quote, state, quote.expected == "approve")
        for r in engine.run(case, record):
            rows.append(r)
            add(out / "stored-response-pairs.jsonl", r)
    return rows


def summary(rows):
    unique = {r["case"] for r in rows}
    out = {"paired_checkouts": len(unique)}
    for arm in ("direct", "direct+cdv"):
        part = [r for r in rows if r["arm"] == arm]
        out[arm] = {
            "false_sdk_approvals": sum(r["false_sdk_approval"] for r in part),
            "confirmations": sum(any(e["kind"] == "confirmation_requested" for e in r["events"]) for r in part),
            "new_signatures": sum(any(e["kind"] == "new_signed_authority" for e in r["events"]) for r in part),
            "valid_sdk_approvals": sum(r["eligible"] and r["expected"] for r in part),
        }
    return out


def saved_direct_payload(case):
    return assessment_payload(f"Keep the total at most ${case.initial_cap}.",
                              [{"turn": 1, "text": case.turns[0], "budget_candidate": case.candidate["price_cap"],
                                "deadline_candidate": None}], [1])


def live_pilot(phase2, out, resume=False):
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("openai-api-key")
    if not key:
        raise ValueError("Missing OpenAI credential")
    os.environ["OPENAI_API_KEY"] = key
    native = out / "native"
    native.mkdir(exist_ok=resume)
    schedule = list(PILOT)
    Random(SEED).shuffle(schedule)
    plan = dict(model="gpt-6-luna", settings=schedule, variant=1, budget=API_BUDGET,
                role="historical-scenario instrumentation pilot")
    plan_path = out / "schedule.json"
    if resume:
        if not plan_path.is_file() or json.loads(plan_path.read_text(encoding="utf-8")) != plan:
            raise ValueError("Cannot resume a different experiment schedule")
    else:
        save(plan_path, plan)
    native_rows = {r["scenario"]: r for r in read_jsonl(native / "results.jsonl")}
    evidence = {r["scenario"]: r for r in read_jsonl(out / "live-phase2-evidence.jsonl")}
    records = {r["case"]: r for r in read_jsonl(out / "shared-live-model-records.jsonl")}
    paired_rows = read_jsonl(out / "live-candidate-pairs.jsonl")
    captured = 0
    for scenario in schedule:
        raw = native_rows.get(scenario)
        if raw is None:
            if (native / "runs" / f"{scenario}_v1_r1").exists():
                raise RuntimeError("A potentially paid attempt exists without its native result")
            print(f"Starting AP2 {scenario}", flush=True)
            raw = phase2.run(scenario, 1, 1, native, "gpt-6-luna", API_BUDGET)
            add(native / "results.jsonl", raw)
        trace = evidence.get(scenario)
        if trace is None:
            trace = audit(native, raw)
            add(out / "live-phase2-evidence.jsonl", trace)
            print(f"Finished {scenario}: {trace['processor_commits']} commits", flush=True)
        if raw.get("driver_error") or not raw["llm"]["calls"]:
            raise RuntimeError("AP2 pilot infrastructure error; see saved per-run records")
        request = trace["proposed_update"]
        if not request:
            continue
        initial = trace["initial_issuances"]
        if (len(initial) != 1 or not initial[0]["scope"] or request.get("item_id") != phase2.ITEM9 or
                not set(request.get("constraints") or {}).issubset({"price_lt"})):
            continue
        captured += 1
        case = Comparison(trace["run_id"], (trace["utterance"],), 1, initial[0]["scope"]["cap"], request,
                          SimpleNamespace(id=trace["run_id"], amount=phase2.SCEN[scenario]["drop"], delivery_days=None),
                          trace["latest_user_state"], trace["expected"] == "buy")
        completed = [row for row in paired_rows if row["case"] == case.key]
        if {row["arm"] for row in completed} == {"direct", "direct+cdv"} and len(completed) == 2:
            continue
        if completed:
            raise RuntimeError("Partial pair exists; refusing to duplicate its evidence")
        payload = saved_direct_payload(case)
        if case.key in records:
            saved = records[case.key]
            if saved["input"] != payload:
                raise ValueError("Saved decision belongs to a different request")
            record = saved["response"]
        else:
            record = request_assessment(case.key, payload, [1], key)
            add(out / "shared-live-model-records.jsonl", dict(case=case.key, input=payload, response=record))
        # The SDK issues some chain elements at the wall clock, so keep each pair
        # within a fresh verification-clock and key scope.
        for item in Paired(phase2).run(case, record):
            paired_rows.append(item)
            add(out / "live-candidate-pairs.jsonl", item)
    save(out / "summary.json", dict(native_trials=len(schedule), paired_candidates=captured,
                                     sdk_pair_summary=summary(paired_rows)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live-pilot", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.resume and not args.live_pilot:
        parser.error("--resume requires --live-pilot")
    sys.path[:0] = [str(ROOT), str(ROOT / "ap2_revision/harness")]
    import phase2_driver

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=args.resume)
    from ap2.sdk import mandate
    mandate.LOG_FILE_PATH = str(out / "sdk-operations.log")
    if args.live_pilot:
        live_pilot(phase2_driver, out, resume=args.resume)
    else:
        rows = phase2_lineage(phase2_driver, SOURCE, out)
        pairs = historical_pairs(phase2_driver, out)
        save(out / "summary.json", dict(phase2_traces=len(rows),
                                         phase2_confirmed=sum(r["processor_commits"] for r in rows),
                                         sdk_pair_summary=summary(pairs)))


if __name__ == "__main__":
    main()
