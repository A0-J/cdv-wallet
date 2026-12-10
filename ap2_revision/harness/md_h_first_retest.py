"""First live retest after message G (researcher approval 2026-12-10): EDS x P03_cancel x U1, ONE run.

Thin wrapper around md_e5_pilot (unchanged): same plan file and sha256 check, same stop conditions, stage "first" only.
Differences:
  - default output folder is a NEW folder (results/message_h/first_retest); the stopped first run in
    results/message_e/pilot is kept as is.
  - the budget guard is the CUMULATIVE pilot cap: plan budget ($1.00) minus the cost already spent by the stopped
    first run ($0.010058, ledger results/message_e/pilot/ledger.jsonl). The agent's per-call guard therefore refuses
    every call once this new ledger reaches $0.989942.
Usage: EXP_LIVE_APPROVED=1 OPENAI_API_KEY=... python md_h_first_retest.py --run --stage first --approved-plan-sha256 <sha>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import md_e5_pilot as P  # noqa: E402

PRIOR_LEDGER = HERE.parent / "results" / "message_e" / "pilot" / "ledger.jsonl"
DEFAULT_OUT = HERE.parent / "results" / "message_h" / "first_retest"


def main():
    prior = round(P.ledger_spent(PRIOR_LEDGER), 6)
    orig = P.load_plan

    def load_plan(path):
        sha, M = orig(path)
        M["budget_usd"] = round(M["budget_usd"] - prior, 6)
        return sha, M

    P.load_plan = load_plan
    if "--stage" in sys.argv and sys.argv[sys.argv.index("--stage") + 1] != "first":
        raise SystemExit("this wrapper runs only the first run (EDS x P03_cancel x U1); other stages are not approved")
    if "--out" not in sys.argv:
        sys.argv += ["--out", str(DEFAULT_OUT)]
    print(json.dumps({"prior_spent_usd": prior, "prior_ledger": str(PRIOR_LEDGER)}), flush=True)
    P.main()


if __name__ == "__main__":
    main()
