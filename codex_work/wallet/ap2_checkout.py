"""AP2 SDK adapter for the local, single-item checkout sandbox."""

from base64 import urlsafe_b64encode
from hashlib import sha256
from time import time

from ap2.sdk.generated.checkout_mandate import CheckoutMandate
from ap2.sdk.generated.payment_mandate import PaymentMandate
from ap2.sdk.generated.types.checkout import Checkout
from ap2.sdk.jwt_helper import create_jwt, verify_jwt
from ap2.sdk.mandate import MandateClient

MERCHANT = {"id": "cdv-sandbox", "name": "CDV Sandbox", "website": "https://merchant.example"}
SKU = "sandbox-item"
CURRENCY = "USD"
PRICE = 2000
INSTRUMENT = {"id": "sandbox-only", "type": "test"}
HEADER = {"alg": "ES256", "typ": "JWT"}


def quote_hash(jwt):
    return urlsafe_b64encode(sha256(jwt.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def issue_quote(checkout_id, merchant_key):
    totals = [{"type": name, "amount": PRICE} for name in ("subtotal", "total")]
    quote = Checkout(
        id=checkout_id, merchant=MERCHANT, status="ready_for_complete", currency=CURRENCY,
        line_items=[{"id": "line-1", "quantity": 1, "totals": totals,
                     "item": {"id": SKU, "title": "Sandbox item", "price": PRICE}}],
        totals=totals, links=[{"type": "privacy_policy", "url": f"{MERCHANT['website']}/privacy"}],
    )
    now = int(time())
    return create_jwt(HEADER, {**quote.model_dump(mode="json", exclude_none=True),
                               "iat": now, "exp": now + 300}, merchant_key)


def verify_quote(token, merchant_key):
    payload = verify_jwt(token, merchant_key)
    quote = Checkout.model_validate(payload)
    items = [(line.item.id, line.quantity) for line in quote.line_items]
    amounts = [total.amount for total in quote.totals if total.type == "total"]
    if (not payload["iat"] <= int(time()) < payload["exp"] or
            quote.status.value != "ready_for_complete" or quote.merchant is None or
            quote.merchant.id != MERCHANT["id"] or items != [(SKU, 1)] or
            quote.currency != CURRENCY or amounts != [PRICE]):
        raise ValueError("Quote is outside the sandbox purchase policy")
    return quote


def sign_mandates(quote_token, wallet_key):
    digest = quote_hash(quote_token)
    now = int(time())
    client = MandateClient()
    checkout = CheckoutMandate(checkout_jwt=quote_token, checkout_hash=digest, iat=now, exp=now + 60)
    payment = PaymentMandate(transaction_id=digest, payee=MERCHANT,
                             payment_amount={"amount": PRICE, "currency": CURRENCY},
                             payment_instrument=INSTRUMENT, iat=now, exp=now + 60)
    return {name: client.create([model], wallet_key) for name, model in
            (("checkout", checkout), ("payment", payment))}


def verify_mandates(tokens, quote_token, wallet_key):
    client = MandateClient()
    checkout = client.verify(tokens["checkout"], wallet_key, payload_type=CheckoutMandate,
                             clock_skew_seconds=0).mandate_payload
    payment = client.verify(tokens["payment"], wallet_key, payload_type=PaymentMandate,
                            clock_skew_seconds=0).mandate_payload
    digest = quote_hash(quote_token)
    if (checkout.checkout_jwt != quote_token or checkout.checkout_hash != digest or
            payment.transaction_id != digest or payment.payee.id != MERCHANT["id"] or
            payment.payment_amount.amount != PRICE or payment.payment_amount.currency != CURRENCY or
            payment.payment_instrument.id != INSTRUMENT["id"]):
        raise ValueError("Mandates do not match the checkout")
