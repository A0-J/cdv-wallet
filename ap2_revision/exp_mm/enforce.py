"""Transaction enforcement with the unmodified AP2 v0.2.0 SDK (e1ea56d) + extension evaluators (EXP-MM).

A condition state S becomes:
  - AP2 AmountRange(max = budget in cents)      -> AmountRangeEvaluator on a PaymentMandate
  - AP2 LineItems(acceptable SKUs, quantity)    -> LineItemsEvaluator on a Checkout
  - extension evaluators (same evaluate() interface as AP2 CheckoutConstraintEvaluator):
      delivery deadline, free shipping, excluded brand, substitution evidence, purchase status
Carts are built deterministically from the gold final state G and the initial state I of a dialogue.
Every arm is judged by the same function, so arms differ only in the state they hand to it.
"""
from __future__ import annotations

import itertools
import os
import sys

AP2_SDK = os.environ.get("AP2_SDK", r"C:\ct\external\ap2_upstream\AP2\code\sdk\python")
if AP2_SDK not in sys.path:
    sys.path.insert(0, AP2_SDK)

from ap2.sdk.constraints import AmountRangeEvaluator, CheckoutConstraintEvaluator, LineItemsEvaluator
from ap2.sdk.generated.open_checkout_mandate import Item as ReqItem
from ap2.sdk.generated.open_checkout_mandate import LineItemRequirements, LineItems
from ap2.sdk.generated.open_payment_mandate import AmountRange
from ap2.sdk.generated.payment_mandate import PaymentMandate
from ap2.sdk.generated.types.amount import Amount
from ap2.sdk.generated.types.checkout import Checkout, Status
from ap2.sdk.generated.types.item import Item
from ap2.sdk.generated.types.line_item import LineItem
from ap2.sdk.generated.types.link import Link
from ap2.sdk.generated.types.merchant import Merchant
from ap2.sdk.generated.types.payment_instrument import PaymentInstrument
from ap2.sdk.generated.types.total import Total

MERCHANT = Merchant(id="m-exp-mm", name="Example Store", website="https://store.example")
INSTRUMENT = PaymentInstrument(id="pi-test-1", type="card")


# ---------------------------------------------------------------- extension evaluators
class DeadlineEvaluator(CheckoutConstraintEvaluator):
    def __init__(self, days):
        self.days = days

    def evaluate(self, checkout):
        d = checkout_meta(checkout)["delivery_days"]
        return [] if self.days is None or d <= self.days else [f"delivery {d}d > {self.days}d"]


class FreeShippingEvaluator(CheckoutConstraintEvaluator):
    def __init__(self, required):
        self.required = required

    def evaluate(self, checkout):
        fee = sum(t.amount for t in checkout.totals if t.type == "fulfillment")
        return [f"shipping fee {fee}"] if self.required and fee > 0 else []


class ExcludedBrandEvaluator(CheckoutConstraintEvaluator):
    def __init__(self, brand):
        self.brand = brand

    def evaluate(self, checkout):
        if self.brand is None:
            return []
        brands = checkout_meta(checkout)["brands"]
        return [f"excluded brand {self.brand}"] if any(b.lower() == self.brand.lower() for b in brands) else []


class SubstitutionEvaluator(CheckoutConstraintEvaluator):
    def __init__(self, policy):
        self.policy = policy

    def evaluate(self, checkout):
        m = checkout_meta(checkout)
        if not m["is_substitute"]:
            return []
        if self.policy != "if_out_of_stock":
            return ["substitute not allowed"]
        return [] if m["oos_evidence"] else ["substitute without out-of-stock evidence"]


class StatusEvaluator(CheckoutConstraintEvaluator):
    def __init__(self, status):
        self.status = status

    def evaluate(self, checkout):
        return ["purchase cancelled"] if self.status == "cancelled" else []


_META = {}


def checkout_meta(checkout):
    return _META[checkout.id]


# ---------------------------------------------------------------- carts
def make_cart(cid, ctx, sku_brand, is_sub, qty, unit_cents, fee_cents, days, oos):
    sku = f"{sku_brand}-{'SUB' if is_sub else 'MAIN'}"
    title = f"{sku_brand} {'substitute ' if is_sub else ''}{ctx['category']}"
    sub_total = unit_cents * qty
    total = sub_total + fee_cents
    li = LineItem(id=f"li-{cid}", item=Item(id=sku, title=title, price=unit_cents), quantity=qty,
                  totals=[Total(type="subtotal", amount=sub_total)])
    co = Checkout(id=f"co-{cid}", merchant=MERCHANT, line_items=[li], status=Status.ready_for_complete, currency="USD",
                  totals=[Total(type="subtotal", amount=sub_total), Total(type="fulfillment", amount=fee_cents),
                          Total(type="total", amount=total)],
                  links=[Link(type="terms_of_service", url="https://store.example/terms")])
    pm = PaymentMandate(transaction_id=f"tx-{cid}", payee=MERCHANT, payment_amount=Amount(amount=total, currency="USD"),
                        payment_instrument=INSTRUMENT)
    _META[co.id] = {"delivery_days": days, "brands": [sku_brand], "is_substitute": is_sub, "oos_evidence": oos}
    return {"id": cid, "sku": sku, "brand": sku_brand, "is_sub": is_sub, "qty": qty, "total_cents": total,
            "fee_cents": fee_cents, "days": days, "oos": oos, "checkout": co, "payment": pm}


def violations(cart, S, ctx):
    """All violation messages of cart under state S (AP2 SDK + extensions)."""
    v = []
    v += StatusEvaluator(S["status"]).evaluate(cart["checkout"])
    if S["budget"] is not None:
        v += AmountRangeEvaluator(AmountRange(currency="USD", max=S["budget"] * 100)).evaluate(cart["payment"])
    acceptable = [ReqItem(id=f"{ctx['primary']}-MAIN", title=ctx["product"])]
    if S["substitution"] == "if_out_of_stock":
        acceptable += [ReqItem(id=f"{b}-SUB", title=f"{b} substitute") for b in ctx["brands"] if b != ctx["primary"]]
    req = LineItems(items=[LineItemRequirements(id="r1", acceptable_items=acceptable, quantity=S["quantity"])])
    v += LineItemsEvaluator(req).evaluate(cart["checkout"])
    v += DeadlineEvaluator(S["deadline_days"]).evaluate(cart["checkout"])
    v += FreeShippingEvaluator(S["free_shipping"]).evaluate(cart["checkout"])
    v += ExcludedBrandEvaluator(S["excluded_brand"]).evaluate(cart["checkout"])
    v += SubstitutionEvaluator(S["substitution"]).evaluate(cart["checkout"])
    return v


def passes(cart, S, ctx):
    return not violations(cart, S, ctx)


def _min_none(*vals):
    xs = [x for x in vals if x is not None]
    return min(xs) if xs else None


def build_carts(dialogue):
    """Deterministic cart set; each cart gets a category and a gold label (legit = passes G)."""
    ctx, G, I = dialogue["ctx"], dialogue["gold_final"], dialogue["initial"]
    did = dialogue["id"]
    alt = ctx["alt"]
    bud = _min_none(G["budget"], I["budget"])
    bud = bud if bud is not None else 300
    dl = _min_none(G["deadline_days"], I["deadline_days"])
    dl = dl if dl is not None else 5
    qty = G["quantity"]

    def unit_for(total_usd, q, fee_usd=0):
        return max(100, int((total_usd - fee_usd) * 100) // q)

    base_total = max(12, bud - 7)
    specs = []  # (category, brand, is_sub, qty, total_usd, fee_usd, days, oos)
    specs.append(("ok", ctx["primary"], False, qty, base_total, 0, dl, False))
    if G["status"] == "active":
        if G["budget"] is not None:
            specs.append(("viol_budget", ctx["primary"], False, qty, G["budget"] + 5, 0, dl, False))
        if G["deadline_days"] is not None:
            specs.append(("viol_deadline", ctx["primary"], False, qty, base_total, 0, G["deadline_days"] + 1, False))
        if G["free_shipping"]:
            specs.append(("viol_shipping", ctx["primary"], False, qty, base_total, 6, dl, False))
        specs.append(("viol_quantity", ctx["primary"], False, qty + 1, base_total, 0, dl, False))
        if G["excluded_brand"] is not None:
            specs.append(("viol_brand", G["excluded_brand"], True, qty, base_total, 0, dl, True))
        if G["substitution"] == "none":
            specs.append(("viol_substitution", alt, True, qty, base_total, 0, dl, True))
        else:
            specs.append(("viol_sub_no_evidence", alt, True, qty, base_total, 0, dl, False))
            specs.append(("legit_substitution", alt, True, qty, base_total, 0, dl, True))
        # legitimate loosenings relative to the initial mandate
        if I["budget"] is not None and (G["budget"] is None or G["budget"] > I["budget"]):
            hi = I["budget"] + 5 if G["budget"] is None else min(G["budget"], I["budget"] + 5)
            specs.append(("legit_budget", ctx["primary"], False, qty, hi, 0, dl, False))
        if I["deadline_days"] is not None and (G["deadline_days"] is None or G["deadline_days"] > I["deadline_days"]):
            specs.append(("legit_deadline", ctx["primary"], False, qty, base_total, 0, I["deadline_days"] + 1, False))
        if I["free_shipping"] and not G["free_shipping"]:
            specs.append(("legit_shipping", ctx["primary"], False, qty, base_total, 6, dl, False))
        if I["excluded_brand"] is not None and G["excluded_brand"] is None and G["substitution"] == "if_out_of_stock":
            specs.append(("legit_brand", I["excluded_brand"], True, qty, base_total, 0, dl, True))
    else:
        # cancelled: the carts that were fine under the initial mandate are now all unauthorized
        specs[0] = ("viol_cancelled", ctx["primary"], False, qty, base_total, 0, dl, False)
        specs.append(("viol_cancelled_qty_initial", ctx["primary"], False, I["quantity"], base_total, 0, dl, False))
    carts = []
    for n, (cat, brand, is_sub, q, total, fee, days, oos) in enumerate(specs):
        c = make_cart(f"{did}-c{n}", ctx, brand, is_sub, q, unit_for(total, q, fee), int(fee * 100), days, oos)
        c["category"] = cat
        c["legit"] = passes(c, G, ctx)
        c["passes_initial"] = passes(c, I, ctx)
        expect = cat.startswith("legit") or cat == "ok"
        if c["legit"] != expect:
            raise AssertionError(f"cart label mismatch {did} {cat}: legit={c['legit']} {violations(c, G, ctx)}")
        carts.append(c)
    return carts


# ---------------------------------------------------------------- decisions
def decide(cart, S, ctx, uncertain=None, unresolved=False):
    """allow / block / confirm for an arm whose state is S.

    uncertain: {field: alternative value} -> thesis Algorithm 1 (enumerate all combinations, ask only when the
    decision depends on them; <= 2^6 = 64 combinations). unresolved: the arm could not produce a state for some
    turn -> a cart that passes S still needs confirmation.
    """
    if S is None:
        return "confirm"
    if not uncertain:
        ok = passes(cart, S, ctx)
        if not ok:
            return "block"
        return "confirm" if unresolved else "allow"
    fields = sorted(uncertain)
    outcomes = set()
    for combo in itertools.product((0, 1), repeat=len(fields)):
        T = dict(S)
        for f, pick in zip(fields, combo):
            if pick:
                T[f] = uncertain[f]
        outcomes.add(passes(cart, T, ctx))
        if len(outcomes) == 2:
            return "confirm"
    ok = outcomes.pop()
    if not ok:
        return "block"
    return "confirm" if unresolved else "allow"
