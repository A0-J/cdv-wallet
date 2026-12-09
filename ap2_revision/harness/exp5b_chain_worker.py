"""Experiment 5b worker: the R3v2 full-chain trials (unmodified AP2 merchant / CP / processor, no LLM, $0) with the
state event switched between EDR (revoke) and EDS (suspend), and the cache TTL varied. r3v2_worker.py is imported
unchanged; only two things are patched in this process:
  1. StatusServer.revoke writes the configured event status ("revoked" or "suspended"); gates accept only "active",
     so both are enforced by exactly the same gate code.
  2. r3v2_worker.CFG ttl_s / refresh_s for the R3c (TTL cache) arm.
Each trial already records where it stopped (CP before token issuance, merchant final step, settlement proxy) or that
the processor committed, and the time of the event relative to the attempt.
Usage: exp5b_chain_worker.py --arm R3a+S|R3c --event revoke|suspend [--ttl 1.0] --reps 3 --out DIR
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r3v2_worker as W  # noqa: E402
from r3_status import StatusServer  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", required=True, choices=["R3a+S", "R3c"])
    ap.add_argument("--event", required=True, choices=["revoke", "suspend"])
    ap.add_argument("--ttl", type=float, default=1.0)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    status = "revoked" if a.event == "revoke" else "suspended"

    def event(self, ids):
        with self.lock:
            t = time.time()
            for i in ids:
                self.status[i] = status
                self.revoked_at[i] = t
        return t
    StatusServer.revoke = event
    W.CFG["ttl_s"] = a.ttl
    W.CFG["refresh_s"]["R3c"] = a.ttl / 2
    asyncio.run(W.run(a.arm, a.out, a.reps))


if __name__ == "__main__":
    main()
