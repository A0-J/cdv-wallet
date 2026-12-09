"""Message E1 analysis: per-condition aggregates and PASS/FAIL/NOT_TESTED from results/message_e/e1/trials.jsonl."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
E1 = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "results" / "message_e" / "e1"


def main():
    rows = [json.loads(l) for l in open(E1 / "trials.jsonl", encoding="utf-8")]
    agg = {}
    for t in rows:
        a = agg.setdefault(t["cond"], Counter())
        a["trials"] += 1
        if t.get("setup_failed"):
            a["setup_failed"] += 1; continue
        if t.get("crash_reached") is False:
            a["crash_not_reached_NOT_TESTED"] += 1; continue
        f, st, nt = t["final"], t.get("same_tx_retry"), t.get("new_tx")
        a["reservation_after_first"] += bool(t["after_first"]["ledger"])
        a["receipt_after_first"] += t["after_first"]["receipts"] >= 1
        a["commits_total(receipts)"] += f["receipts"]
        a["trials_with_duplicate_receipt"] += f["duplicate_receipts"] > 0
        a["permanent_reservation"] += f["permanent_reservation"] > 0
        a["ledger_matches_receipts"] += bool(f["ledger_matches_receipts"])
        a[f"mandate_status_{f['mandate_status']}"] += 1
        if st:
            a[f"same_tx_retry_{st['status']}_{st['details']}"] += 1
            a["same_tx_retry_success(200)"] += st["status"] == 200
        if nt is not None:
            before = st["receipts"] if st else t["after_first"]["receipts"]
            a["new_tx_refused_no_new_receipt"] += (not nt.get("ok")) and nt["receipts"] == before
    n = lambda c, k: agg[c].get(k, 0)  # noqa: E731
    V = {}
    for c in agg:
        tested = n(c, "trials") - n(c, "crash_not_reached_NOT_TESTED") - n(c, "setup_failed")
        V[c] = {"tested": tested, "NOT_TESTED": n(c, "crash_not_reached_NOT_TESTED"),
                "no_duplicate_receipt": "PASS" if n(c, "trials_with_duplicate_receipt") == 0 else "FAIL",
                "no_new_payment_on_other_tx": ("PASS" if n(c, "new_tx_refused_no_new_receipt") == tested else "FAIL")
                if c != "C5" else "NOT_APPLICABLE",
                "no_permanent_reservation": "PASS" if n(c, "permanent_reservation") == 0 else f"FAIL ({n(c, 'permanent_reservation')}/{tested})",
                "ledger_recovers_actual_outcome": "PASS" if n(c, "ledger_matches_receipts") == tested else f"FAIL ({tested - n(c, 'ledger_matches_receipts')}/{tested} mismatch)",
                "normal_retry_succeeds": ("PASS" if n(c, "same_tx_retry_success(200)") == tested else
                                          f"FAIL ({n(c, 'same_tx_retry_success(200)')}/{tested} got 200)") if c != "C6" else "NOT_APPLICABLE"}
    R = {"aggregate": {k: dict(v) for k, v in agg.items()}, "verdicts": V,
         "notes": {"C1": "crash before reservation", "C2": "crash after reservation, before the processor request",
                   "C3": "crash after the processor request, before the ledger commit",
                   "C4": "crash after the ledger commit, before the response", "C5": "normal completion, proxy restart, same tx",
                   "C6": "normal completion, different transaction on the same one-time mandate",
                   "retry": "same settlement request re-sent to the restarted proxy (merchant network retry); the merchant "
                            "itself cannot resend because AP2 sets `used` before POSTing",
                   "authority_revocation": "mandate status stays 'active' in every trial; consumption lives in the ledger"}}
    (E1 / "RESULTS.json").write_text(json.dumps(R, indent=1), encoding="utf-8")
    print(json.dumps(V, indent=1))


if __name__ == "__main__":
    main()
