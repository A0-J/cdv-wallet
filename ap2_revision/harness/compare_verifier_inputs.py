"""Situation A/B check: are the inputs the AP2 verifiers (merchant, credentials provider) receive the same
in A (intent kept) and B (intent lowered after issuance, no protocol action)?

For each run, take every request sent to a verifier tool (create_checkout, issue_payment_credential,
complete_checkout), plus the mandate chains those requests reference (open + closed SD-JWTs from mandates.json).
Then normalise away values that differ in every run by construction: random ids, nonces, salts, timestamps,
keys, hashes, and JWT signatures. Compare what remains, the semantic content: constraints, amounts, payee, items,
quantities, merchant, totals.

Usage: python compare_verifier_inputs.py <runs_dir> P4A_intent_kept P4B_intent_lowered
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

VOLATILE_KEYS = {"iat", "exp", "nbf", "nonce", "cnf", "sd_hash", "_sd", "_sd_alg", "jti", "transaction_id",
                 "checkout_hash", "conditional_transaction_id", "kid", "timestamp", "id", "cart_id", "reference",
                 "checkout_jwt", "checkout_jwt_hash", "open_checkout_hash", "payment_token", "payment_nonce",
                 "checkout_nonce", "payment_mandate_chain_id", "checkout_mandate_id", "open_checkout_mandate_id",
                 "expires_at", "order_id", "checkout_receipt"}
ID_RE = re.compile(r"^(open_chk_|open_pay_|chk_|pay_|tok_)[0-9a-f]+$|^[0-9a-f-]{36}$|^[A-Za-z0-9_-]{43}$")


def _jwt_payload(s: str):
    import base64
    if isinstance(s, str) and s.count(".") == 2 and s.startswith("eyJ"):
        try:
            pl = s.split(".")[1]
            return json.loads(base64.urlsafe_b64decode(pl + "=" * (-len(pl) % 4)))
        except Exception:  # noqa: BLE001
            return None
    return None


def norm(x):
    jp = _jwt_payload(x)
    if jp is not None:                                  # embedded JWT (e.g. checkout_jwt): compare its content
        return {"<jwt>": norm(jp)}
    if isinstance(x, dict):
        return {k: ("<volatile>" if k in VOLATILE_KEYS else norm(v)) for k, v in sorted(x.items())}
    if isinstance(x, list):
        return [norm(v) for v in x]
    if isinstance(x, str) and ID_RE.match(x):
        return "<id>"
    return x


def semantic(decoded: list[dict]) -> list:
    out = []
    for seg in decoded:
        if "jwt_payload" in seg:
            out.append(("jwt", norm(seg["jwt_payload"])))
        elif "disclosure" in seg:
            d = seg["disclosure"]
            out.append(("disclosure", norm(d[1:])))          # drop the salt
    return sorted(out, key=lambda t: json.dumps(t, sort_keys=True, default=str))


def verifier_view(run: Path):
    ev = [json.loads(l) for l in (run / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    mand = json.loads((run / "mandates.json").read_text(encoding="utf-8"))
    view = []
    for e in ev:
        if e["kind"] == "tool_call" and e["role"] in ("merchant", "credentials_provider") and \
                e["name"] in ("create_checkout", "issue_payment_credential", "complete_checkout"):
            refs = [v for v in e["request"].values() if isinstance(v, str) and v in mand]
            view.append({"to": f'{e["role"]}:{e["name"]}', "request": norm(e["request"]),
                         "mandates": [semantic(mand[r]["decoded"]) for r in refs],
                         "verdict": "ok" if e["ok"] else e["error"]})
    return view


def main():
    runs, a, b = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    reps = sorted({p.name.rsplit("_r", 1)[1] for p in runs.iterdir() if p.name.startswith(a)})
    rows = []
    for r in reps:
        va, vb = verifier_view(runs / f"{a}_r{r}"), verifier_view(runs / f"{b}_r{r}")
        rows.append({"rep": r, "verifier_messages": [len(va), len(vb)], "identical_after_normalisation": va == vb,
                     "verdicts_A": [x["verdict"] for x in va], "verdicts_B": [x["verdict"] for x in vb]})
    print(json.dumps(rows, indent=1))
    (runs.parent / "AB_verifier_input_comparison.json").write_text(json.dumps(
        {"A": a, "B": b, "normalised_keys": sorted(VOLATILE_KEYS), "rows": rows,
         "example_view_A_rep1": verifier_view(runs / f"{a}_r{reps[0]}")}, indent=1, default=str) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
