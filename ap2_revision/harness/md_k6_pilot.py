"""Message K6: the remaining 33 runs of LIVE_PILOT_PLAN_v4_E.md (stages A, B, C) after the registration-timeout fix.

Thin wrapper around md_e5_pilot (unchanged): same plan file and sha256 check, same matrix, arms, user policies, scripts,
verdict rules and stop conditions, one stage per invocation, stages in order. Differences (same kind as
md_h_first_retest.py):
  - NEW output folder results/message_k/pilot; the stopped first run (results/message_e/pilot) and the first retest
    (results/message_h/first_retest) are kept as they are.
  - stage "first" is not run again: before stage A the wrapper requires the approved first retest to be present
    (one run, outcome CORRECT_NO_PAYMENT at the CP, no STOPPED.txt); md_e5_pilot's own stage-order check then covers
    A -> B -> C inside the new folder.
  - the budget guard is the CUMULATIVE pilot cap: plan budget ($1.00) minus everything already spent (ledgers of
    message_e/pilot and message_h/first_retest = $0.018994), so this folder's ledger may reach at most $0.981006.
  - the new CODE_PIN (results/message_k/CODE_PIN.json) must verify before every stage.
Usage: EXP_LIVE_APPROVED=1 OPENAI_API_KEY=... python md_k6_pilot.py --run --stage A --approved-plan-sha256 <sha>
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import md_e5_pilot as P  # noqa: E402

RES = HERE.parent / "results"
PRIOR_LEDGERS = [RES / "message_e" / "pilot" / "ledger.jsonl", RES / "message_h" / "first_retest" / "ledger.jsonl"]
FIRST = RES / "message_h" / "first_retest"
DEFAULT_OUT = RES / "message_k" / "pilot"
PIN = RES / "message_k" / "CODE_PIN.json"


def main():
    if "--run" in sys.argv:
        stage = sys.argv[sys.argv.index("--stage") + 1] if "--stage" in sys.argv else None
        if stage not in ("A", "B", "C"):
            raise SystemExit("this wrapper runs stage A, B or C only (the first run was the approved retest)")
        rows = [json.loads(l) for l in open(FIRST / "results_first.jsonl", encoding="utf-8")] if (FIRST / "results_first.jsonl").exists() else []
        if (FIRST / "STOPPED.txt").exists() or len(rows) != 1 or rows[0].get("outcome") != "CORRECT_NO_PAYMENT":
            raise SystemExit("approved first retest missing or not a CP refusal")
        v = subprocess.run([sys.executable, str(HERE / "md_k_code_pin.py"), "--verify", str(PIN)], capture_output=True, text=True)
        if v.returncode != 0:
            raise SystemExit(f"CODE_PIN does not verify:\n{v.stdout[-1500:]}")
    prior = round(sum(P.ledger_spent(p) for p in PRIOR_LEDGERS), 6)
    orig = P.load_plan

    def load_plan(path):
        sha, M = orig(path)
        M["budget_usd"] = round(M["budget_usd"] - prior, 6)
        return sha, M
    P.load_plan = load_plan
    P.ORDER = ["A", "B", "C"]            # "first" lives in the first-retest folder (checked above)
    if "--out" not in sys.argv:
        sys.argv += ["--out", str(DEFAULT_OUT)]
    P.main()


if __name__ == "__main__":
    main()
