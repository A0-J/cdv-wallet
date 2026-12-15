"""Pool separate AP2 runs and compute burst-aware pointwise confidence intervals."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import ceil, isfinite, log, log1p
from pathlib import Path
from random import Random

from experiments.independent_ap2_load import CONDITIONS, MODES, p95

ALPHA = 0.05
RUNTIME_FIELDS = ("revision", "node", "python", "platform", "inventory_response_ms")


def bernoulli_kl(observed, candidate):
    left = observed * (log(observed) - log(candidate)) if observed else 0.0
    right = (1 - observed) * (log1p(-observed) - log1p(-candidate)) if observed < 1 else 0.0
    return left + right


def bounded_mean_interval(observed, samples):
    """Invert the Hoeffding–Chernoff bound for independent observations in [0, 1]."""
    threshold = log(2 / ALPHA) / samples

    def endpoint(low, high, lower_tail):
        for _ in range(60):
            midpoint = (low + high) / 2
            if midpoint == low or midpoint == high:
                break
            outside = bernoulli_kl(observed, midpoint) > threshold
            if outside == lower_tail:
                low = midpoint
            else:
                high = midpoint
        return low if lower_tail else high

    lower = endpoint(0.0, observed, True) if observed else 0.0
    upper = endpoint(observed, 1.0, False) if observed < 1 else 1.0
    return lower, upper


def rate_interval(bursts):
    active = [(count, denominator) for count, denominator in bursts if denominator]
    events = sum(count for count, _ in active)
    total = sum(denominator for _, denominator in active)
    if not total:
        return {"events": 0, "denominator": 0, "value": None, "ci95": [None, None], "bursts": 0}

    # Put each independent burst's error count in [0, 1] with a common scale.
    scale = len(active) * max(denominator for _, denominator in active)
    lower, upper = bounded_mean_interval(events / scale, len(active))
    return {"events": events, "denominator": total, "value": events / total,
            "ci95": [lower * scale / total, min(1.0, upper * scale / total)], "bursts": len(active)}


def paired_false_approval_interval(pairs):
    """Bound the reserve-minus-refresh rate among all unfulfillable orders."""
    total = 0
    active = []
    for arms in pairs:
        conditions = {row["condition"] for rows in arms.values() for row in rows}
        if len(conditions) != 1:
            raise ValueError("Both policies must use the same inventory condition")
        condition = conditions.pop()
        denominators = {mode: sum(not row["eligible"] for row in arms[mode]) for mode in MODES}
        full = denominators["refresh"]
        if full != denominators["reserve"]:
            raise ValueError("Matched bursts have unequal unfulfillable-order denominators")
        total += full
        counts = {mode: sum(row["approved"] and not row["eligible"] for row in arms[mode]) for mode in MODES}
        if condition != "limited":
            # Empty stock admits neither policy, an outage forces holds, and
            # ample stock leaves no unfulfillable orders. Only limited stock
            # can contribute errors under this workload definition.
            if any(counts.values()):
                raise ValueError("False approval outside the limited-stock condition")
        elif full:
            active.append((counts["reserve"] - counts["refresh"], full))

    if not total:
        return {"events_difference": 0, "denominator": 0, "value": None, "ci95": [None, None], "active_pairs": 0}
    if not active:
        return {"events_difference": 0, "denominator": total, "value": 0.0, "ci95": [0.0, 0.0], "active_pairs": 0}

    difference = sum(count for count, _ in active)
    offset = len(active) * max(denominator for _, denominator in active)
    lower, upper = bounded_mean_interval((difference + offset) / (2 * offset), len(active))
    support = sum(denominator for _, denominator in active) / total
    return {"events_difference": difference, "denominator": total, "value": difference / total,
            "ci95": [max(-support, (2 * lower - 1) * offset / total),
                     min(support, (2 * upper - 1) * offset / total)], "active_pairs": len(active)}


def percentile(sorted_samples, probability):
    rank = (len(sorted_samples) - 1) * probability
    lower = int(rank)
    return sorted_samples[lower] + (rank - lower) * (sorted_samples[ceil(rank)] - sorted_samples[lower])


def interval(samples):
    if not samples:
        return [None, None]
    ordered = sorted(samples)
    return [percentile(ordered, ALPHA / 2), percentile(ordered, 1 - ALPHA / 2)]


def expected_eligible(condition, concurrency):
    # Complete batches consume their available stock, so the eligible count
    # is fixed by the workload, even when the identity of eligible orders varies.
    if condition == "empty":
        return 0
    if condition == "limited":
        return max(1, concurrency // 2)
    return concurrency


def read_batches(paths):
    inputs = []
    for path in paths:
        contents = path.read_bytes()
        inputs.append((json.loads(contents), path.name, sha256(contents).hexdigest()))
    inputs.sort(key=lambda entry: entry[0]["seed"])
    runs = [run for run, _, _ in inputs]
    if len(runs) < 2 or len({run["seed"] for run in runs}) != len(runs):
        raise ValueError("Provide at least two separate, distinct-seed runs")
    runtime = {field: runs[0][field] for field in RUNTIME_FIELDS}
    repetitions_used = {run["repetitions"] for run in runs}
    strata = defaultdict(list)
    sources = []
    for run, name, digest in inputs:
        if run["schema_version"] != 1 or any(run[field] != value for field, value in runtime.items()):
            raise ValueError("Run schema, sandbox, platform and design settings must match")
        # A precision follow-up can add bursts only at selected load levels.
        # Validate each run's declared levels and replication count separately.
        levels = sorted({row["concurrency"] for row in run["summary"]})
        repetitions = run["repetitions"]
        if not levels or min(levels) < 1 or repetitions < 1:
            raise ValueError("Empty experiment design")
        expected = {(level, condition, repeat) for level in levels for condition in CONDITIONS
                    for repeat in range(repetitions)}
        pairs = defaultdict(list)
        for row in run["trials"]:
            pairs[row["pair"]].append(row)
        ids = [row["checkout_id"] for row in run["trials"]]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate checkout ID in run")
        seen = set()
        for pair in pairs.values():
            signature = {(row["concurrency"], row["condition"], row["repeat"]) for row in pair}
            if len(signature) != 1 or {row["mode"] for row in pair} != set(MODES):
                raise ValueError("Invalid matched burst pair")
            level, condition, repeat = signature.pop()
            if (level, condition, repeat) in seen or (level, condition, repeat) not in expected:
                raise ValueError("Unexpected or repeated burst condition")
            seen.add((level, condition, repeat))
            arms = {mode: [row for row in pair if row["mode"] == mode] for mode in MODES}
            for rows in arms.values():
                if len(rows) != level or {row["event"] for row in rows} != set(range(1, level + 1)):
                    raise ValueError("Incomplete burst or duplicate terminal event")
                if sum(row["eligible"] for row in rows) != expected_eligible(condition, level):
                    raise ValueError("Eligibility count differs from the fixed-denominator design")
                for row in rows:
                    if (row["eligible"] != (row["reservation"] or row["free_before"] > 0) or
                            row["fulfilled"] != (row["approved"] and row["eligible"]) or
                            row["approved"] != bool(row.get("psp_transaction_id")) or
                            not isfinite(row["decision_ms"]) or row["decision_ms"] <= 0):
                        raise ValueError("Invalid approval, inventory audit or latency")
            strata[level, run["seed"], condition].append(arms)
        if seen != expected:
            raise ValueError("Run does not cover the full burst design")
        sources.append({"seed": run["seed"], "file": name, "sha256": digest,
                        "levels": levels, "repetitions": repetitions})
    runtime["repetitions"] = repetitions_used.pop() if len(repetitions_used) == 1 else None
    return sources, runtime, sorted({level for level, _, _ in strata}), strata


def analyze(paths, bootstrap_draws, bootstrap_seed):
    sources, runtime, levels, strata = read_batches(paths)
    seeds = [source["seed"] for source in sources]
    rng = Random(bootstrap_seed)
    summary = []
    differences = []
    false_approval_differences = []
    for level in levels:
        groups = [strata[level, seed, condition] for seed in seeds for condition in CONDITIONS
                  if (level, seed, condition) in strata]
        false_approval_differences.append({"concurrency": level,
                                            **paired_false_approval_interval(arms for group in groups for arms in group)})
        latencies = [[{mode: [row["decision_ms"] for row in arms[mode] if row["approved"]]
                       for mode in MODES} for arms in group] for group in groups]
        estimates = {mode: [] for mode in MODES}
        deltas = []
        for _ in range(bootstrap_draws):
            draw = [replica for group in latencies for replica in rng.choices(group, k=len(group))]
            percentiles = {mode: p95([ms for burst in draw for ms in burst[mode]]) for mode in MODES}
            for mode, estimate in percentiles.items():
                if estimate is not None:
                    estimates[mode].append(estimate)
            if all(value is not None for value in percentiles.values()):
                deltas.append(percentiles["reserve"] - percentiles["refresh"])

        p95_by_mode = {}
        for mode in MODES:
            bursts = [arms[mode] for group in groups for arms in group]
            approvals = [row["decision_ms"] for rows in bursts for row in rows if row["approved"]]
            false_approvals = [(sum(row["approved"] and not row["eligible"] for row in rows),
                                sum(not row["eligible"] for row in rows)) for rows in bursts]
            false_holds = [(sum(not row["approved"] and row["eligible"] for row in rows),
                            sum(row["eligible"] for row in rows)) for rows in bursts]
            p95_by_mode[mode] = p95(approvals)
            summary.append({"concurrency": level, "mode": mode, "orders": len(bursts) * level,
                            "bursts": len(bursts), "approvals": len(approvals),
                            "false_approval": rate_interval(false_approvals), "false_hold": rate_interval(false_holds),
                            "approval_p95_ms": {"value": p95_by_mode[mode], "ci95": interval(estimates[mode]),
                                                "bootstrap_draws_with_approvals": len(estimates[mode])}})
        delta = p95_by_mode["reserve"] - p95_by_mode["refresh"] if deltas else None
        differences.append({"concurrency": level, "value": delta, "ci95": interval(deltas)})
    return {"schema_version": 1, "seeds": seeds, "source_runs": sources, "runtime": runtime, "confidence": 1 - ALPHA,
            "bootstrap_draws": bootstrap_draws, "bootstrap_seed": bootstrap_seed, "summary": summary,
            "false_approval_reserve_minus_refresh": false_approval_differences,
            "p95_reserve_minus_refresh_ms": differences}


def render_table(result, tex=False):
    def fmt(metric, scale=1):
        if metric["value"] is None:
            return "--" if tex else "—"
        point = f"{metric['value'] * scale:.2f}"
        low, high = (f"{value * scale:.2f}" for value in metric["ci95"])
        return f"{point} [{low}, {high}]"

    delta = {row["concurrency"]: row for row in result["false_approval_reserve_minus_refresh"]}
    headers = ["Concurrent", "Policy", "Orders", "False approval (%)", "False hold (%)", "Approval p95 (ms)",
               "False approval difference (pp)"]
    rows = [[str(row["concurrency"]), {"refresh": "Refresh", "reserve": "Atomic reservation"}[row["mode"]],
             str(row["orders"]), fmt(row["false_approval"], 100), fmt(row["false_hold"], 100),
             fmt(row["approval_p95_ms"]), fmt(delta[row["concurrency"]], 100) if row["mode"] == "reserve" else ""]
            for row in result["summary"]]
    note = (f"Estimates are shown with pointwise 95% confidence intervals. "
            f"False approvals and false holds use unfulfillable and fulfillable orders as their respective denominators. "
            f"Latency uses {result['bootstrap_draws']:,} matched-burst bootstrap draws stratified by seed and condition. "
            f"The error difference is reservation minus refresh in percentage points. "
            f"The design fixes this difference at zero for concurrency 1. "
            f"Total orders {sum(row['orders'] for row in result['summary']):,} across {len(result['seeds'])} seeds.")
    seed_counts = {level: sum(level in source["levels"] for source in result["source_runs"]) for level in delta}
    if len(set(seed_counts.values())) > 1:
        loads = ", ".join(map(str, seed_counts))
        counts = ", ".join(map(str, seed_counts.values()))
        note += f" At concurrency levels {loads}, the seed counts are {counts}, respectively."
    if tex:
        caption = note.replace("%", r"\%")
        tex_headers = [*headers[:-1], r"\shortstack{False approval\\difference (pp)}"]
        body = [" & ".join(row).replace("%", r"\%") + r" \\" for row in [tex_headers, *rows]]
        return "\n".join([r"\begin{table*}[t]", r"\centering", r"\footnotesize", r"\setlength{\tabcolsep}{3pt}",
                          r"\caption{Independent AP2 sandbox under concurrent demand. " + caption + "}",
                          r"\label{tab:ap2-multiseed}", r"\begin{tabular}{rlrrrrr}", r"\hline", body[0], r"\hline",
                          *body[1:], r"\hline", r"\end{tabular}", r"\end{table*}", ""])
    body = ["| " + " | ".join(row) + " |" for row in [headers, *rows]]
    return "\n".join([body[0], "| ---: | --- | ---: | ---: | ---: | ---: | ---: |", *body[1:], "", note, ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--bootstrap-draws", type=int, default=10_000)
    parser.add_argument("--bootstrap-seed", type=int, default=61703)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.bootstrap_draws < 1:
        parser.error("--bootstrap-draws must be positive")
    result = analyze(args.runs, args.bootstrap_draws, args.bootstrap_seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix(".json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    args.output.with_suffix(".tex").write_text(render_table(result, tex=True), encoding="utf-8")
    print(render_table(result), end="")


if __name__ == "__main__":
    main()
