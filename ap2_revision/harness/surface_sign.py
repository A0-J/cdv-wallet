"""Trusted-surface direct reissue for AP2-EDR-Direct (no LLM). Run as a subprocess with the run's env (TEMP_DB_DIR...).

Signs a NEW pair of open mandates with the sample's own assemble_and_sign_mandates (unmodified; same agent-provider
key in the run's temp-db) and writes the new SD-JWTs under the OLD mandate ids, so the shopping agent, whose session
state holds those ids, picks up the new mandates without any agent turn. The temporary new-id files are removed.
Prints {"open_checkout_hash": <new>, "old_open_checkout_hash": <old>}.
Usage: surface_sign.py --chk open_chk_... --pay open_pay_... --req '{"item_id":..., "price_cap":..., ...}'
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

from ap2.sdk.sdjwt import compute_sd_hash, parse_token  # noqa: E402
from shopping_agent import mandate_tools as MT  # noqa: E402


def h(tok: str) -> str:
    return compute_sd_hash(parse_token(tok if tok.endswith("~") else tok + "~"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chk", required=True)
    ap.add_argument("--pay", required=True)
    ap.add_argument("--req", required=True)
    a = ap.parse_args()
    old_chk = (MT.TEMP_DB / f"{a.chk}.sdjwt").read_text(encoding="ascii").strip()
    out = MT.assemble_and_sign_mandates(json.loads(a.req))
    for new_id, old_id in ((out["open_checkout_mandate"], a.chk), (out["open_payment_mandate"], a.pay)):
        src = MT.TEMP_DB / f"{new_id}.sdjwt"
        (MT.TEMP_DB / f"{old_id}.sdjwt").write_text(src.read_text(encoding="ascii"), encoding="ascii")
        src.unlink()
    print(json.dumps({"open_checkout_hash": out["open_checkout_hash"], "old_open_checkout_hash": h(old_chk)}))


if __name__ == "__main__":
    main()
