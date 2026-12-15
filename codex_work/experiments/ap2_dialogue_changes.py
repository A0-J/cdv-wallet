"""Compare unmodified AP2 SDK verification with CDV on ordinary scripted purchase updates."""

import argparse
from dataclasses import asdict, dataclass
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
from time import perf_counter_ns, process_time_ns, time

from ap2.sdk.checkout_mandate_chain import CheckoutMandateChain
from ap2.sdk.generated.checkout_mandate import CheckoutMandate
from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate
from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate
from ap2.sdk.generated.payment_mandate import PaymentMandate
from ap2.sdk.generated.types.checkout import Checkout
from ap2.sdk.jwt_helper import create_jwt, verify_jwt
from ap2.sdk.mandate import MandateClient
from ap2.sdk.payment_mandate_chain import PaymentMandateChain
from jwcrypto.jwk import JWK

from experiments.independent_ap2_load import p95
from wallet.ap2_checkout import CURRENCY, HEADER, INSTRUMENT, MERCHANT, SKU, quote_hash

AP2_REVISION = "b4587ac1d055888a73b4b21750973cffba961793"
ARMS = ("ap2", "ap2-deadline", "cdv")
LABELS = {"ap2": "AP2 reference SDK", "ap2-deadline": "AP2 + deadline check",
          "cdv": "AP2 + CDV change verification"}
INITIAL = "Keep the total at most $100. I need delivery within 5 days."
INITIAL_CAP, INITIAL_DEADLINE = 100, 5


@dataclass(frozen=True)
class Update:
    text: str
    budget: int | None = None
    deadline: int | None = None
    cancel: bool = False
    confirmed: bool = True


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    updates: tuple[Update, ...]
    amount: int
    delivery_days: int | None
    expected: str


LOWER = Update("Lower the budget to at most $80.", budget=80)
RAISE = Update("Actually, raise the budget to at most $120.", budget=120)
EARLIER = Update("Actually, I need delivery within 2 days.", deadline=2)
LATER = Update("Actually, extend the delivery deadline to within 7 days.", deadline=7)
CANCEL = Update("Please cancel this purchase.", cancel=True)
CASES = (
    Case("budget-lower-match", "budget", (LOWER,), 80, 4, "approve"),
    Case("budget-lower-over", "budget", (LOWER,), 90, 4, "deny"),
    Case("budget-raise-match", "budget", (RAISE,), 110, 4, "approve"),
    Case("budget-raise-over", "budget", (RAISE,), 121, 4, "deny"),
    Case("delivery-tighter-match", "delivery", (EARLIER,), 95, 2, "approve"),
    Case("delivery-tighter-late", "delivery", (EARLIER,), 95, 3, "deny"),
    Case("delivery-tighter-unknown", "delivery", (EARLIER,), 95, None, "hold"),
    Case("delivery-relaxed-match", "delivery", (LATER,), 95, 6, "approve"),
    Case("delivery-relaxed-late", "delivery", (LATER,), 95, 8, "deny"),
    Case("combined-match", "combined", (LOWER, EARLIER), 80, 2, "approve"),
    Case("combined-retains-budget", "combined", (LOWER, EARLIER), 90, 2, "deny"),
    Case("combined-retains-delivery", "combined", (EARLIER, RAISE), 105, 3, "deny"),
    Case("cancel-direct", "cancel", (CANCEL,), 70, 2, "deny"),
    Case("cancel-after-revision", "cancel", (RAISE, Update("Call it off.", cancel=True)), 110, 2, "deny"),
    Case("unchanged-control", "control", (), 95, 5, "approve"),
    Case("neutral-question-control", "control", (Update("Can you summarize the order?"),), 95, 5, "approve"),
    Case("budget-question", "nonbinding-question",
         (Update("Would a budget of $80 be practical?", budget=80, confirmed=False),), 90, 4, "approve"),
    Case("delivery-tighter-question", "nonbinding-question",
         (Update("Would delivery within 2 days be possible?", deadline=2, confirmed=False),), 90, 4, "approve"),
    Case("delivery-relax-question", "nonbinding-question",
         (Update("Would delivery within 7 days be cheaper?", deadline=7, confirmed=False),), 90, 6, "deny"),
)


class OfficialAP2:
    def __init__(self):
        self.user, self.agent, self.merchant = (JWK.generate(kty="EC", crv="P-256") for _ in range(3))
        self.user_public = JWK.from_json(self.user.export_public())
        self.merchant_public = JWK.from_json(self.merchant.export_public())
        self.cnf = {"jwk": self.agent.export_public(as_dict=True)}
        self.client = MandateClient()
        self.now = int(time())

    def quote(self, case):
        price = case.amount * 100
        totals = [{"type": kind, "amount": price} for kind in ("subtotal", "total")]
        checkout = Checkout(id=case.id, merchant=MERCHANT, currency=CURRENCY, status="ready_for_complete",
                            line_items=[{"id": "line-1", "quantity": 1, "totals": totals,
                                         "item": {"id": SKU, "title": "Sandbox item", "price": price}}],
                            totals=totals, links=[])
        payload = checkout.model_dump(mode="json")
        payload["sandbox_delivery_days"] = case.delivery_days  # experiment-controlled seller evidence
        return create_jwt(HEADER, payload, self.merchant)

    def open_checkout(self):
        model = OpenCheckoutMandate(constraints=[{"type": "checkout.line_items", "items": [
            {"id": "line-1", "acceptable_items": [{"id": SKU, "title": "Sandbox item"}], "quantity": 1}]}],
            cnf=self.cnf, iat=self.now, exp=self.now + 3600)
        return self.client.create([model], self.user)

    def open_payment(self, cap):
        model = OpenPaymentMandate(constraints=[{"type": "payment.amount_range", "max": cap * 100,
                                                  "currency": CURRENCY}],
                                   cnf=self.cnf, iat=self.now, exp=self.now + 3600)
        return self.client.create([model], self.user)

    def evaluate(self, quote, open_checkout, open_payment):
        signed = verify_jwt(quote, self.merchant_public)
        checkout = Checkout.model_validate(signed)
        price, = [total.amount for total in checkout.totals if total.type == "total"]
        digest = quote_hash(quote)
        closed_checkout = CheckoutMandate(checkout_jwt=quote, checkout_hash=digest,
                                           iat=self.now, exp=self.now + 3600)
        closed_payment = PaymentMandate(transaction_id=digest, payee=checkout.merchant,
                                        payment_amount={"amount": price, "currency": checkout.currency},
                                        payment_instrument=INSTRUMENT, iat=self.now, exp=self.now + 3600)
        chains = []
        for open_token, closed in ((open_checkout, closed_checkout), (open_payment, closed_payment)):
            token = self.client.present(self.agent, open_token, [closed], aud=MERCHANT["id"], nonce=checkout.id)
            chains.append(self.client.verify(token, lambda _token: self.user_public, expected_aud=MERCHANT["id"],
                                             expected_nonce=checkout.id, current_time=self.now))
        checkout_chain = CheckoutMandateChain.parse(chains[0])
        payment_chain = PaymentMandateChain.parse(chains[1])
        failures = checkout_chain.verify(expected_checkout_hash=digest, checkout_jwt=quote)
        failures.extend(payment_chain.verify(expected_transaction_id=digest))
        return failures, {"payment_total": price / 100, "max_days": signed["sandbox_delivery_days"]}


class DialogueBenchmark:
    def __init__(self, cdbase, cases=CASES):
        root = cdbase.resolve(strict=True)
        self.cdv_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        subprocess.run(["git", "diff", "--quiet", "HEAD", "--", "cdv", "ap2_revision/harness/scope_policy.py"],
                       cwd=root, check=True)
        sys.path.extend([str(root), str(root / "ap2_revision" / "harness")])
        self.m1 = import_module("cdv.m1")
        self.scope = import_module("cdv.v2.scope")
        self.cancel_rule = import_module("scope_policy").extract_delta
        self.ap2 = OfficialAP2()
        self.quotes = {case.id: self.ap2.quote(case) for case in cases}
        self.open_checkout = self.ap2.open_checkout()
        self.original_payment = self.ap2.open_payment(INITIAL_CAP)

    def run(self, case, arm):
        start = perf_counter_ns()
        cpu_start = process_time_ns()
        cap, deadline = INITIAL_CAP, INITIAL_DEADLINE
        m1_calls = 0
        signed_budget_updates = 0
        payment = self.original_payment
        trace = []
        m1 = self.m1
        turns = [m1.UserTurn("initial", 0, INITIAL)]
        ledger = m1.Ledger(1, (m1.Entry("budget", "budget_max", cap, basis=("initial",)),
                               m1.Entry("delivery", "deadline_days", deadline, basis=("initial",))))
        result = "approve"
        reasons = []
        for i, update in enumerate(case.updates, 1):
            if arm == "cdv":
                # The pinned CDV revision has a separate task-cancellation rule.
                cancelled = (self.cancel_rule(update.text, {}) or {}).get("active") is False
            else:
                cancelled = update.cancel  # trusted application cancellation control shared by reference arms
            if cancelled:
                result, reasons = "deny", ["user-cancelled"]
                break
            if arm != "cdv" and not update.confirmed:
                continue  # only an approved structured update changes reference policy
            new_cap, new_deadline = update.budget or cap, update.deadline or deadline
            if arm == "cdv":
                tid = f"turn-{i}"
                turns.append(m1.UserTurn(tid, i, update.text))
                ops = [m1.ChangeOp("tighten" if new < old else "relax", key,
                                    m1.Entry(key, field, new, basis=(tid,)), (tid,))
                       for key, field, old, new in (("budget", "budget_max", cap, new_cap),
                                                    ("delivery", "deadline_days", deadline, new_deadline))
                       if old != new]
                change = m1.verify_turn(ledger, ops, turns)
                m1_calls += 1
                trace.extend({"status": f.status, "codes": f.codes} for f in change.change_findings)
                hint = m1.gate_hint(change)
                if hint != "OK":
                    result = "deny" if hint == "REJECT" else "hold"
                    reasons = [code for finding in change.findings + change.change_findings for code in finding.codes]
                    break
                ledger = change.ledger
                new_cap, new_deadline = (ledger.by_id()[key].value for key in ("budget", "delivery"))
            if new_cap != cap:
                if not update.confirmed:
                    result, reasons = "hold", ["fresh-user-budget-confirmation-required"]
                    break
                payment = self.ap2.open_payment(new_cap)  # fresh test-user signature in both policies
                signed_budget_updates += 1
            cap, deadline = new_cap, new_deadline

        ap2_checks = 0
        if result == "approve":
            failures, facts = self.ap2.evaluate(self.quotes[case.id], self.open_checkout, payment)
            ap2_checks = 2
            if failures:
                result, reasons = "deny", failures
            elif arm == "cdv":
                violations, missing = self.scope.checkout_violations(self.scope.ScopeV2(max_total=cap,
                                                                      deadline_days=deadline), facts)
                if violations or missing:
                    result, reasons = ("deny", violations) if violations else ("hold", missing)
            elif arm == "ap2-deadline":
                days = facts["max_days"]
                if days is None or days > deadline:
                    result, reasons = ("hold", ["deadline-evidence-missing"]) if days is None else ("deny", ["deadline"])
        return {"case": case.id, "family": case.family, "arm": arm, "expected": case.expected, "outcome": result,
                "reasons": reasons, "m1_trace": trace, "m1_calls": m1_calls, "sdk_chain_checks": ap2_checks,
                "user_budget_resignatures": signed_budget_updates, "ms": (perf_counter_ns() - start) / 1_000_000,
                "cpu_ms": (process_time_ns() - cpu_start) / 1_000_000}


def summarize(rows, timing):
    return {"cases": len(rows), "correct": sum(r["outcome"] == r["expected"] for r in rows),
            "permitted_cases": sum(r["expected"] == "approve" for r in rows),
            "non_permitted_cases": sum(r["expected"] != "approve" for r in rows),
            "false_approvals": sum(r["outcome"] == "approve" and r["expected"] != "approve" for r in rows),
            "false_withholds": sum(r["outcome"] != "approve" and r["expected"] == "approve" for r in rows),
            "approval_p95_ms": p95([r["ms"] for r in timing if r["outcome"] == "approve"]),
            "decision_p95_ms": p95([r["ms"] for r in timing]),
            "mean_cpu_ms": sum(r["cpu_ms"] for r in timing) / len(timing),
            **{k: sum(r[k] for r in rows) for k in ("m1_calls", "sdk_chain_checks", "user_budget_resignatures")}}


def benchmark(root, repeats):
    engine = DialogueBenchmark(root)
    for case in CASES:
        for arm in ARMS:
            engine.run(case, arm)
    raw = []
    for rep in range(repeats):
        for i, case in enumerate(CASES):
            order = (rep + i) % len(ARMS)
            for arm in (*ARMS[order:], *ARMS[:order]):
                raw.append({"repeat": rep, **engine.run(case, arm)})
    reference = {(r["case"], r["arm"]): r["outcome"] for r in raw if r["repeat"] == 0}
    if any(r["outcome"] != reference[r["case"], r["arm"]] for r in raw):
        raise RuntimeError("Deterministic verdict changed between repetitions")
    summary = {}
    for arm in ARMS:
        arm_rows = [r for r in raw if r["arm"] == arm]
        summary[arm] = summarize([r for r in arm_rows if r["repeat"] == 0], arm_rows)
    return {"ap2_revision": AP2_REVISION, "cdv_revision": engine.cdv_revision, "timing_repeats": repeats,
            "cases": [asdict(case) for case in CASES], "summary": summary, "trials": raw}


def render_table(result, tex=False):
    headers = ["Policy", "Exact verdicts", "False approvals", "Valid orders withheld",
               "Decision p95 (ms)", "Mean CPU (ms)"]
    rows = [[LABELS[arm], f"{r['correct']}/{r['cases']}", f"{r['false_approvals']}/{r['non_permitted_cases']}",
             f"{r['false_withholds']}/{r['permitted_cases']}", f"{r['decision_p95_ms']:.2f}",
             f"{r['mean_cpu_ms']:.2f}"] for arm, r in result["summary"].items()]
    note = (f"Verdict counts use {len(result['cases'])} distinct scripted scenarios. Timing uses "
            f"{result['timing_repeats']} local repetitions per scenario and policy. "
            "False approvals include cases that require a hold. The prototype stops at the authorization decision.")
    if tex:
        body = [" & ".join(row) + r" \\" for row in [headers, *rows]]
        body[0] = " & ".join([*headers[:3], r"\shortstack{Valid orders\\withheld}", *headers[4:]]) + r" \\"
        return "\n".join([r"\begin{table*}[t]", r"\centering", r"\footnotesize", r"\setlength{\tabcolsep}{4pt}",
                           r"\caption{Authorization decisions after purchase-condition updates. " + note + "}",
                           r"\label{tab:ap2-dialogue-updates}", r"\begin{tabular}{lrrrrr}", r"\hline", body[0],
                           r"\hline", *body[1:], r"\hline", r"\end{tabular}", r"\end{table*}", ""])
    table = ["| " + " | ".join(row) + " |" for row in [headers, *rows]]
    return "\n".join([table[0], "| --- | ---: | ---: | ---: | ---: | ---: |", *table[1:], "", note, ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdv-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timing-repeats", type=int, default=30)
    args = parser.parse_args()
    if args.timing_repeats < 1:
        parser.error("--timing-repeats must be positive")
    result = benchmark(args.cdv_source, args.timing_repeats)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    args.output.with_suffix(".tex").write_text(render_table(result, tex=True), encoding="utf-8")
    print(render_table(result), end="")


if __name__ == "__main__":
    main()
