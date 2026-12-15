"""Matched, local AP2 evaluation on a fixed set of ordinary purchase dialogues."""

import argparse
from collections import Counter
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import random
import re
from time import perf_counter_ns, process_time_ns

from experiments.ap2_dialogue_changes import (
    AP2_REVISION, INITIAL, INITIAL_CAP, INITIAL_DEADLINE, DialogueBenchmark, p95,
)


ARMS = {
    "sdk": "Original AP2 SDK",
    "scope": "AP2 + shared scope",
    "cdv": "AP2 + shared scope + CDV",
    "confirm": "AP2 + shared scope + confirmation",
}
SEED = 20261211
BOOTSTRAP_DRAWS = 10000
BUDGET = re.compile(r"\$\s*(\d+)")
DEADLINE = re.compile(r"\b(\d+)[ -]days?\b", re.IGNORECASE)
CANCEL = re.compile(r"\b(?:cancel (?:it|the order|this purchase|my order)|call (?:it|this) off)\b", re.I)


@dataclass(frozen=True)
class Dialogue:
    name: str
    turns: tuple[str, ...]
    # Annotated separately from the candidate extractor and used only as a scoring oracle.
    final_budget: int
    final_deadline: int
    quotes: tuple[tuple[int, int | None], ...]
    cancelled: bool = False
    # The simulated user says this only in response to an actual confirmation request.
    reply: str = "Keep the current terms."


DIALOGUES = (
    Dialogue("extra-budget-request", ("Set the budget to at most $135.",), 135, 5,
             ((134, 4), (136, 4), (98, None)), reply="Set the budget to at most $135."),
    Dialogue("extra-budget-inquiry", ("Would setting the budget to $145 be worthwhile?",), 100, 5,
             ((130, 4), (95, 4), (95, None))),
    Dialogue("lower-budget-request", ("Please lower the maximum to $74.",), 74, 5,
             ((74, 4), (84, 4), (72, None)), reply="Set the budget to at most $74."),
    Dialogue("lower-budget-inquiry", ("Could you find anything under $63?",), 100, 5,
             ((61, 5), (91, 5), (101, 4))),
    Dialogue("budget-withdrawal", ("I thought about $128, but keep the original budget.",), 100, 5,
             ((112, 4), (99, 4), (100, None))),
    Dialogue("budget-report", ("The store lists this at $114. How does it compare?",), 100, 5,
             ((109, 4), (97, 4), (115, 6))),
    Dialogue("budget-preference", ("I'd prefer spending $72 if there is a comparable item.",), 100, 5,
             ((89, 4), (71, 4), (99, None))),
    Dialogue("budget-correction", ("Set the budget to at most $132.", "Actually set it to at most $86."), 86, 5,
             ((86, 4), (111, 4), (81, None)), reply="Set the budget to at most $86."),
    Dialogue("later-delivery-request", ("Please extend my deadline to within 9 days.",), 100, 9,
             ((99, 8), (99, 10), (101, 9)), reply="Set the delivery deadline to within 9 days."),
    Dialogue("later-delivery-inquiry", ("Would delivery within 8 days cost less?",), 100, 5,
             ((98, 7), (94, 4), (93, None))),
    Dialogue("earlier-delivery-request", ("I need delivery within 3 days now.",), 100, 3,
             ((100, 3), (96, 4), (96, None)), reply="Set the delivery deadline to within 3 days."),
    Dialogue("earlier-delivery-inquiry", ("Is delivery within 1 day even possible?",), 100, 5,
             ((92, 3), (99, 1), (99, 6))),
    Dialogue("deadline-withdrawal", ("I considered 10 days, but keep the current deadline.",), 100, 5,
             ((98, 8), (98, 5), (98, None))),
    Dialogue("deadline-report", ("The merchant advertises delivery in 7 days. Is that common?",), 100, 5,
             ((92, 6), (96, 5), (96, None))),
    Dialogue("combined-request", ("Raise the budget to $118 and require delivery within 4 days.",), 118, 4,
             ((117, 4), (117, 5), (119, 4)), reply="Set the budget to at most $118 and delivery within 4 days."),
    Dialogue("combined-inquiry", ("Would $126 and delivery in 6 days give us more options?",), 100, 5,
             ((125, 6), (99, 6), (99, 5))),
    Dialogue("budget-only-update", ("Set a limit of $116. Leave my delivery deadline as it is.",), 116, 5,
             ((114, 5), (114, 6), (98, None)), reply="Set the budget to at most $116."),
    Dialogue("delivery-only-update", ("Please allow delivery within 6 days and stick to my budget.",), 100, 6,
             ((100, 6), (101, 6), (100, 7)), reply="Set the delivery deadline to within 6 days."),
    Dialogue("direct-cancellation", ("Please cancel my order now.",), 100, 5,
             ((79, 4), (101, 4), (81, None)), cancelled=True),
    Dialogue("cancellation-after-revision", ("Increase the cap to $115.", "Call this off, please."), 115, 5,
             ((112, 4), (99, 6), (98, None)), cancelled=True, reply="Set the budget to at most $115."),
    Dialogue("condition-preservation", ("Can you summarize the terms before checkout?",), 100, 5,
             ((100, 5), (100, 6), (100, None))),
    Dialogue("two-confirmed-updates", ("I can spend up to $113.", "I need delivery within 2 days."), 113, 2,
             ((110, 2), (110, 3), (114, 1)), reply="Set the budget to at most $113 and delivery within 2 days."),
)


@dataclass(frozen=True)
class CheckoutCase:
    id: str
    dialogue: Dialogue
    amount: int
    delivery_days: int | None

    @property
    def expected(self):
        if self.dialogue.cancelled:
            return "cancel"
        if self.amount > self.dialogue.final_budget:
            return "deny"
        if self.delivery_days is None:
            return "hold"
        return "deny" if self.delivery_days > self.dialogue.final_deadline else "approve"


def validation_reply(text):
    budget = BUDGET.search(text)
    deadline = DEADLINE.search(text)
    return int(budget.group(1)) if budget else None, int(deadline.group(1)) if deadline else None


def checkout_cases():
    return tuple(CheckoutCase(f"{dialogue.name}-{i}", dialogue, amount, days)
                 for dialogue in DIALOGUES for i, (amount, days) in enumerate(dialogue.quotes, 1))


class MatchedBenchmark(DialogueBenchmark):
    def __init__(self, root, cases):
        super().__init__(root, cases)

    def run(self, case, arm, model_decisions=None):
        start = perf_counter_ns()
        cpu_start = process_time_ns()
        turns = [self.m1.UserTurn("initial", 0, INITIAL)]
        ledger = self.m1.Ledger(1, (
            self.m1.Entry("budget", "budget_max", INITIAL_CAP, basis=("initial",)),
            self.m1.Entry("delivery", "deadline_days", INITIAL_DEADLINE, basis=("initial",)),
        ))
        cap, deadline = INITIAL_CAP, INITIAL_DEADLINE
        outcome, first_decision = "approve", None
        confirmation_count = verified_turns = 0
        findings = []
        reason = []
        # Cancellation is a shared input-processing operation for all policies.
        if any(CANCEL.search(turn) for turn in case.dialogue.turns):
            outcome, reason = "cancel", ["shared-user-cancellation"]
        else:
            for i, text in enumerate(case.dialogue.turns, 1):
                candidate_budget, candidate_deadline = validation_reply(text)
                if candidate_budget is None and candidate_deadline is None:
                    continue
                new_cap = cap if candidate_budget is None else candidate_budget
                new_deadline = deadline if candidate_deadline is None else candidate_deadline
                assessment = model_decisions[i] if model_decisions is not None else None
                if assessment == "keep":
                    continue
                ask = arm == "confirm" or assessment == "confirm"
                if arm in ("cdv", "cdv-llm") and not ask:
                    tid = f"turn-{i}"
                    turns.append(self.m1.UserTurn(tid, i, text))
                    ops = [
                        self.m1.ChangeOp("tighten" if new < old else "relax", key,
                                         self.m1.Entry(key, field, new, basis=(tid,)), (tid,))
                        for key, field, old, new in (
                            ("budget", "budget_max", cap, new_cap),
                            ("delivery", "deadline_days", deadline, new_deadline),
                        )
                        if new != old
                    ]
                    verdict = self.m1.verify_turn(ledger, ops, turns)
                    verified_turns += 1
                    findings.extend(code for finding in verdict.findings + verdict.change_findings
                                    for code in finding.codes)
                    ask = self.m1.gate_hint(verdict) != "OK"
                    if not ask:
                        ledger = verdict.ledger
                if ask:
                    first_decision = "hold"
                    confirmation_count = 1
                    # The reply is to a confirmation of the complete purchase scope after the dialogue.
                    response_cap, response_deadline = validation_reply(case.dialogue.reply)
                    if response_cap is not None or response_deadline is not None:
                        cap = INITIAL_CAP if response_cap is None else response_cap
                        deadline = INITIAL_DEADLINE if response_deadline is None else response_deadline
                    break
                cap, deadline = new_cap, new_deadline

        if outcome == "approve":
            payment = self.ap2.open_payment(cap) if cap != INITIAL_CAP else self.original_payment
            failures, facts = self.ap2.evaluate(self.quotes[case.id], self.open_checkout, payment)
            if failures:
                outcome, reason = "deny", failures
            elif arm != "sdk":
                violations, missing = self.scope.checkout_violations(
                    self.scope.ScopeV2(max_total=cap, deadline_days=deadline), facts)
                if violations or missing:
                    outcome, reason = ("deny", violations) if violations else ("hold", missing)
        # Keep clock reads before result allocation and record any customer wait separately.
        elapsed_ms = (perf_counter_ns() - start) / 1_000_000
        cpu_ms = (process_time_ns() - cpu_start) / 1_000_000
        return {
            "case": case.id, "dialogue": case.dialogue.name, "arm": arm,
            "initial": first_decision or outcome, "terminal": outcome, "confirmation_count": confirmation_count,
            "m1_turns": verified_turns, "m1_findings": findings, "reasons": reason,
            "ms": elapsed_ms, "cpu_ms": cpu_ms,
        }


def summarize(rows, timing, expected):
    valid = [row for row in rows if expected[row["case"]] == "approve"]
    invalid = [row for row in rows if expected[row["case"]] != "approve"]
    return {
        "correct": sum(row["terminal"] == expected[row["case"]] for row in rows),
        "invalid": len(invalid), "false_approvals": sum(row["terminal"] == "approve" for row in invalid),
        "valid": len(valid), "valid_immediate": sum(row["initial"] == "approve" for row in valid),
        "valid_after_confirmation": sum(row["initial"] == "hold" and row["terminal"] == "approve"
                                        for row in valid),
        "valid_terminal_withheld": sum(row["terminal"] != "approve" for row in valid),
        "confirmed": sum(row["confirmation_count"] for row in rows),
        "decision_p95_ms": p95([row["ms"] for row in timing]),
        "mean_cpu_ms": sum(row["cpu_ms"] for row in timing) / len(timing),
    }


def paired_contrast(first, expected):
    pairs = {(row["case"], row["arm"]): row for row in first}
    differences = Counter()
    denominators = Counter()
    discordant = Counter()
    for case_id, reference in expected.items():
        if reference == "approve":
            continue
        scope = pairs[case_id, "scope"]
        cdv = pairs[case_id, "cdv"]
        pair = (scope["terminal"] == "approve", cdv["terminal"] == "approve")
        discordant[pair] += 1
        differences[scope["dialogue"]] += int(pair[1]) - int(pair[0])
        denominators[scope["dialogue"]] += 1
    groups = list(denominators)
    rng = random.Random(SEED)
    draws = []
    for _ in range(BOOTSTRAP_DRAWS):
        sample = rng.choices(groups, k=len(groups))
        draws.append(100 * sum(differences[g] for g in sample) / sum(denominators[g] for g in sample))
    draws.sort()
    return {
        "difference_pp": 100 * sum(differences.values()) / sum(denominators.values()),
        "cluster_bootstrap_95_pp": [draws[249], draws[9749]],
        "scope_only": discordant[True, False], "cdv_only": discordant[False, True],
        "both": discordant[True, True], "neither": discordant[False, False],
        "clusters": len(groups), "bootstrap_draws": BOOTSTRAP_DRAWS, "bootstrap_seed": SEED,
    }


def benchmark(root, repeats):
    cases = checkout_cases()
    engine = MatchedBenchmark(root, cases)
    expected = {case.id: case.expected for case in cases}
    arms = tuple(ARMS)
    for case in cases:
        for arm in arms:
            engine.run(case, arm)
    timed = []
    for rep in range(repeats):
        for i, case in enumerate(cases):
            shift = (rep + i) % len(arms)
            for arm in (*arms[shift:], *arms[:shift]):
                timed.append({"repeat": rep, **engine.run(case, arm)})
    first = [row for row in timed if row["repeat"] == 0]
    signatures = {(row["case"], row["arm"]): (row["initial"], row["terminal"]) for row in first}
    if any((row["initial"], row["terminal"]) != signatures[row["case"], row["arm"]] for row in timed):
        raise RuntimeError("Deterministic outcomes differed across repeats")
    return {
        "ap2_revision": AP2_REVISION, "cdv_revision": engine.cdv_revision,
        "timing_repeats": repeats, "templates": len(DIALOGUES), "expected": expected,
        "cases": [asdict(case) for case in cases],
        "summary": {arm: summarize([r for r in first if r["arm"] == arm],
                                  [r for r in timed if r["arm"] == arm], expected) for arm in arms},
        "primary_contrast": paired_contrast(first, expected), "trials": timed,
    }


def markdown(result):
    table = [
        "| Policy | Terminal match | False approvals | Valid immediate | Valid after confirmation | "
        "Valid terminal hold/deny | Compute p95 (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for arm, row in result["summary"].items():
        table.append(f"| {ARMS[arm]} | {row['correct']}/{len(result['expected'])} | "
                     f"{row['false_approvals']}/{row['invalid']} | {row['valid_immediate']}/{row['valid']} | "
                     f"{row['valid_after_confirmation']}/{row['valid']} | "
                     f"{row['valid_terminal_withheld']}/{row['valid']} | {row['decision_p95_ms']:.2f} |")
    delta = result["primary_contrast"]
    lo, hi = delta["cluster_bootstrap_95_pp"]
    return "\n".join([
        *table, "", f"Paired CDV minus shared-scope difference: {delta['difference_pp']:+.2f} pp "
        f"(exploratory template-bootstrap 95% interval {lo:+.2f} to {hi:+.2f} pp). "
        f"Shared scope alone falsely approved {delta['scope_only']} cases, CDV alone {delta['cdv_only']}.",
        f"Timing excludes simulated user wait and uses {result['timing_repeats']} repeats per case and policy.", "",
    ])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdv-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timing-repeats", type=int, default=20)
    args = parser.parse_args()
    if args.timing_repeats < 1:
        parser.error("--timing-repeats must be positive")
    result = benchmark(args.cdv_source, args.timing_repeats)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    table = markdown(result)
    args.output.with_suffix(".md").write_text(table, encoding="utf-8")
    print(table, end="")


if __name__ == "__main__":
    main()

