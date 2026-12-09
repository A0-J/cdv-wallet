"""Call the AP2 sample's own check_constraints_against_mandate (unmodified) for given open mandate ids and prices.
Run as a subprocess with TEMP_DB_DIR pointing at a COPY of a run's temp-db (the original results are not touched).
Usage: ap2_constraint_probe.py --chk open_chk_... --pay open_pay_... --prices 180 200 220
Prints {"price": meets_constraints, ...}.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

AP2 = Path(os.environ["AP2_ROOT"])
SRC = AP2 / "code" / "samples" / "python" / "src"
sys.path[:0] = [str(AP2 / "code" / "sdk" / "python"), str(SRC), str(SRC / "roles" / "shopping_agent_v2")]

from shopping_agent import mandate_tools as MT  # noqa: E402


class Ctx:
    def __init__(self, state):
        self.state = state


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chk", required=True)
    ap.add_argument("--pay", required=True)
    ap.add_argument("--prices", nargs="+", type=float, required=True)
    a = ap.parse_args()
    ctx = Ctx({"app:open_checkout_mandate_id": a.chk, "app:open_payment_mandate_id": a.pay})
    out = {}
    for p in a.prices:
        r = MT.check_constraints_against_mandate(price=p, tool_context=ctx)
        out[str(p)] = {"meets": r.get("meets_constraints"), "violations": r.get("violations"), "error": r.get("error"),
                       "price_cap": r.get("price_cap")}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
