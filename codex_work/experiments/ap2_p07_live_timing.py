"""Run balanced, randomized P07 U2 live pairs with the existing AP2 worker."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import subprocess
import sys

from experiments.ap2_live_binding_retest import BUDGET_USD, MODEL, read_jsonl


def schedule(seed):
    rng = Random(seed)
    pairs = [(fault, repeat, (repeat == 0) if fault == "none" else (repeat != 0))
             for fault in ("none", "loss") for repeat in range(3)]
    rng.shuffle(pairs)
    rows = []
    for fault, repeat, eds_first in pairs:
        policies = ("EDS", "VA-Stable") if eds_first else ("VA-Stable", "EDS")
        rows.extend(dict(fault=fault, pair=repeat, policy=policy) for policy in policies)
    return [dict(sequence=i, **row) for i, row in enumerate(rows, 1)]


def execute_cell(out, ledger, row, attempt, warm):
    if sum(record.get("cost_usd", 0) for record in read_jsonl(ledger)) >= BUDGET_USD:
        raise SystemExit("Live run reached the shared budget cap")
    suffix = "" if attempt == 1 else f"-r{attempt}"
    cell = out / f"{row['sequence']:02}-{row['policy']}-{row['fault']}{suffix}"
    print(f"Starting {cell.name}", flush=True)
    worker = [sys.executable, "-X", "utf8", "-B", "-m", "experiments.ap2_live_binding_retest",
              "--out", str(cell), "--ledger", str(ledger), "--single", row["policy"], row["fault"]]
    if warm:
        worker.append("--warm-reissue")
    with cell.with_suffix(".log").open("wb") as output:
        proc = subprocess.run(worker, stdout=output, stderr=subprocess.STDOUT, timeout=700)
    report_path = cell / "row.json"
    result = json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else {}
    status = {**row, **result, "attempt": attempt, "returncode": proc.returncode, "cell": str(cell)}
    with (out / "worker-results.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(status) + "\n")
    print(f"Finished {cell.name}, rc={proc.returncode}, reserved={result.get('reserved')}, "
          f"commit={result.get('processor_commit')}, stop={result.get('stop')}", flush=True)
    if proc.returncode or result.get("error") or not result.get("model_calls"):
        raise SystemExit("Live infrastructure failure; see the per-cell worker log")
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=412607)
    parser.add_argument("--warm-reissue", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    ledger = out / "llm-usage.jsonl"
    rows = schedule(args.seed)
    sources = [Path(__file__), Path(__file__).with_name("ap2_checkout_binding.py"),
               Path(__file__).with_name("ap2_live_binding_retest.py")]
    max_attempts = 3 if args.warm_reissue else 1
    if args.warm_reissue:
        sources.append(Path(__file__).with_name("ap2_p07_reissue_worker.py"))
    manifest = dict(seed=args.seed, model=MODEL, budget_usd=BUDGET_USD, script="P07_full_retract",
                    user="U2", warm_reissue=args.warm_reissue, max_attempts=max_attempts,
                    sources={p.name: sha256(p.read_bytes()).hexdigest() for p in sources}, rows=rows)
    (out / "schedule.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        for attempt in range(1, max_attempts + 1):
            result = execute_cell(out, ledger, row, attempt, args.warm_reissue)
            if result.get("initial_issued") or result.get("stop") not in (
                    "no initial mandate_request", "M1 not approved", "initial issuance refused"):
                break


if __name__ == "__main__":
    main()
