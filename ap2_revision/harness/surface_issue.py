"""Trusted-surface issuance of a NEW open mandate pair (no LLM). Replaces surface_sign.py for the instrumented runs;
surface_sign.py (which overwrote the old ids, an idealised EDR) is kept unchanged for the record.

Signs with the sample's own assemble_and_sign_mandates (unmodified, agent-provider key in the run's temp-db) and
leaves the new ids in place, so the new ids must be propagated to the agent and the client by the caller.
Run as a subprocess with the run env. Prints {"open_checkout_mandate", "open_payment_mandate", "open_checkout_hash",
"sign_ms", "bytes"}.
Usage: surface_issue.py --req '{"item_id":..., "price_cap":..., "qty":..., "matches":[...]}'
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

AP2 = Path(os.environ["AP2_ROOT"])
SRC = AP2 / "code" / "samples" / "python" / "src"
sys.path[:0] = [str(AP2 / "code" / "sdk" / "python"), str(SRC), str(SRC / "roles" / "shopping_agent_v2")]

from shopping_agent import mandate_tools as MT  # noqa: E402

if os.environ.get("EXP_SIGN_HOOK_URL"):        # message G: trusted-surface issuance goes through the same signing hook
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import sign_hook_g  # noqa: E402
    sign_hook_g.install(MT, os.environ["EXP_SIGN_HOOK_URL"], log_path=os.environ.get("EXP_SIGN_HOOK_LOG"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--req", required=True)
    a = ap.parse_args()
    t0 = time.perf_counter()
    out = MT.assemble_and_sign_mandates(json.loads(a.req))
    ms = (time.perf_counter() - t0) * 1000
    size = sum((MT.TEMP_DB / f"{out[k]}.sdjwt").stat().st_size for k in ("open_checkout_mandate", "open_payment_mandate"))
    print(json.dumps({"open_checkout_mandate": out["open_checkout_mandate"], "open_payment_mandate": out["open_payment_mandate"],
                      "open_checkout_hash": out["open_checkout_hash"], "sign_ms": round(ms, 3), "bytes": size}))


if __name__ == "__main__":
    main()
