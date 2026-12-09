"""Message E1: SettlementProxyV2 as its own OS process, so a crash really loses its in-memory state (response cache,
in-flight requests) and really drops the merchant's connection. --crash-at PHASE kills the process (os._exit) the
first time a request reaches PHASE. Phases: before_reserve, after_reserve_before_processor,
after_processor_before_commit, after_commit_before_response, none.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from settlement_v2 import SettlementProxyV2  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=int, default=8083)
    ap.add_argument("--target", type=int, default=8093)
    ap.add_argument("--auth", required=True)
    ap.add_argument("--crash-at", default="none")
    ap.add_argument("--log", required=True)
    a = ap.parse_args()
    px = SettlementProxyV2(a.listen, a.target, a.auth, enabled=True)

    def note(kind, **kw):
        with open(a.log, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.time(), "pid": os.getpid(), "kind": kind, **kw}) + "\n")
            f.flush(); os.fsync(f.fileno())

    def hook(phase, data):
        note("phase", phase=phase, tx=data.get("checkout_jwt_hash", "")[:16])
        if phase == a.crash_at:
            note("crash", phase=phase)
            os._exit(137)

    px.fault_hook = hook
    px.start()
    note("started", crash_at=a.crash_at)
    threading.Event().wait()


if __name__ == "__main__":
    main()
