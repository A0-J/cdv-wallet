"""Run the fixed purchase-dialogue policies on an independently authored evaluation set."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
from math import comb
from pathlib import Path

from experiments.ap2_dialogue_changes import AP2_REVISION, p95
from experiments.ap2_dialogue_holdout_cases import fixtures
from experiments.ap2_dialogue_matched import ARMS, DIALOGUES, MatchedBenchmark, checkout_cases, summarize


MODEL_ARMS = {"direct": "AP2 + Direct LLM", "cdv-llm": "AP2 + same LLM + CDV gate"}
FAMILIES = ("budget", "delivery", "cancellation")


def binomial_cdf(k, n, probability):
    return sum(comb(n, j) * probability**j * (1 - probability)**(n - j) for j in range(k + 1))


def upper(k, n, tail):
    if k == n:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(56):
        mid = (lo + hi) / 2
        if binomial_cdf(k, n, mid) > tail:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def paired(rows, arm_a, arm_b):
    """Bonferroni projection of exact binomial intervals on the two discordance probabilities."""
    cases = defaultdict(dict)
    for row in rows:
        cases[row["case"]][row["arm"]] = row["terminal"] == "approve"
    counts = Counter((outcome[arm_a], outcome[arm_b]) for outcome in cases.values())
    n = len(cases)
    a, b = counts[True, False], counts[False, True]
    # Each discordance margin gets a 97.5% two-sided CP interval (1.25% per tail).
    upper_a, upper_b = upper(a, n, .0125), upper(b, n, .0125)
    lower_a, lower_b = 1 - upper(n - a, n, .0125), 1 - upper(n - b, n, .0125)
    return {
        "n": n, "a_only": a, "b_only": b, "both": counts[True, True], "neither": counts[False, False],
        "delta_pp": 100 * (b - a) / n,
        "ci95_pp": [100 * (lower_b - upper_a), 100 * (upper_b - lower_a)],
    }


def partition(split):
    if split == "development":
        return tuple(("development", "valid" if c.expected == "approve" else "ineligible", c)
                     for c in checkout_cases())
    rows = tuple(fixtures())
    development = {dialogue.turns for dialogue in DIALOGUES}
    evaluation = {case.dialogue.turns for _, _, case in rows}
    if development & evaluation:
        raise ValueError("Exact dialogue duplication across development and evaluation")
    if len(evaluation) != len({case.dialogue.name for _, _, case in rows}):
        raise ValueError("Exact duplicate dialogue across evaluation clusters")
    return rows


def benchmark(root, repeats, split, model_run):
    items = partition(split)
    cases = tuple(case for _, _, case in items)
    engine = MatchedBenchmark(root, cases)
    arms = list(ARMS) + (list(MODEL_ARMS) if model_run else [])
    family = {case.id: name for name, _, case in items}
    expected = {case.id: case.expected for case in cases}

    def measure(case, arm):
        decisions = None
        if arm in MODEL_ARMS:
            decisions = {int(i): d for i, d in model_run[case.dialogue.name]["decisions"].items()}
        return engine.run(case, arm, model_decisions=decisions)

    for case in cases:
        for arm in arms:
            measure(case, arm)
    timed = []
    for rep in range(repeats):
        for i, case in enumerate(cases):
            shift = (rep + i) % len(arms)
            for arm in arms[shift:] + arms[:shift]:
                timed.append({"repeat": rep, "family": family[case.id], **measure(case, arm)})
    first = [row for row in timed if row["repeat"] == 0]
    signature = {(r["case"], r["arm"]): (r["initial"], r["terminal"], r["confirmation_count"]) for r in first}
    if any((r["initial"], r["terminal"], r["confirmation_count"]) != signature[r["case"], r["arm"]] for r in timed):
        raise ValueError("Measured policy outcomes varied across local repeats")
    sections = {}
    for name in ("all", *(FAMILIES if split == "evaluation" else ())):
        matched = [row for row in first if name == "all" or row["family"] == name]
        timing = [row for row in timed if name == "all" or row["family"] == name]
        adverse = [row for row in matched if expected[row["case"]] != "approve"]
        if split == "evaluation" and len({r["case"] for r in adverse}) != len({r["dialogue"] for r in adverse}):
            raise ValueError("Exact paired interval requires one adverse quote per dialogue")
        section = {"dialogues": len({row["dialogue"] for row in matched}), "policies": {}}
        for arm in arms:
            arm_rows = [row for row in matched if row["arm"] == arm]
            metrics = summarize(arm_rows, [row for row in timing if row["arm"] == arm], expected)
            metrics["valid_confirmed"] = sum(r["confirmation_count"] for r in arm_rows
                                             if expected[r["case"]] == "approve")
            metrics["ineligible_confirmed"] = metrics["confirmed"] - metrics["valid_confirmed"]
            section["policies"][arm] = metrics
        if split == "evaluation" and name != "all":
            section["cdv_vs_scope"] = paired(adverse, "scope", "cdv")
            section["cdv_vs_confirm"] = paired(adverse, "confirm", "cdv")
            if model_run:
                section["direct_vs_scope"] = paired(adverse, "scope", "direct")
                section["cdv_gate_vs_same_llm"] = paired(adverse, "direct", "cdv-llm")
        sections[name] = section

    model_usage = None
    if model_run:
        used = [v for v in model_run.values() if v["called"]]
        in_tokens = sum(v["usage"]["input_tokens"] for v in used)
        out_tokens = sum(v["usage"]["output_tokens"] for v in used)
        model_usage = {"calls": len(used), "models": sorted({v["model"] for v in used}),
                       "input_tokens": in_tokens, "output_tokens": out_tokens,
                       "list_cost_usd": (in_tokens * .10 + out_tokens * .50) / 1_000_000,
                       "api_p95_ms": p95([v["api_ms"] for v in used])}
    module = Path(__file__).resolve().parent
    frozen_files = ("ap2_dialogue_holdout_cases.py", "ap2_dialogue_matched.py", "ap2_direct_llm.py", Path(__file__).name)
    return {"split": split, "ap2_revision": AP2_REVISION, "cdv_revision": engine.cdv_revision,
            "timing_repeats": repeats, "sections": sections, "model_usage": model_usage,
            "source_sha256": {name: sha256((module / name).read_bytes()).hexdigest() for name in frozen_files},
            "model_records": model_run, "expected": expected, "cases": [asdict(c) for c in cases], "trials": timed}


def report(result):
    labels = ARMS | MODEL_ARMS
    lines = [
        "| Dialogue type | Comparison (B − A) | A only false approvals | B only | Difference (pp) | 95% CI (pp) |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    names = {"cdv_vs_scope": ("scope", "cdv"), "cdv_vs_confirm": ("confirm", "cdv"),
             "direct_vs_scope": ("scope", "direct"), "cdv_gate_vs_same_llm": ("direct", "cdv-llm")}
    for family, section in result["sections"].items():
        for key, (a, b) in names.items():
            if key in section:
                r = section[key]
                low, high = r["ci95_pp"]
                lines.append(f"| {family} | {labels[b]} − {labels[a]} | {r['a_only']}/{r['n']} | "
                             f"{r['b_only']}/{r['n']} | {r['delta_pp']:+.1f} | {low:+.1f} to {high:+.1f} |")
    if result["split"] == "development":
        lines = []
    lines.extend([
        "", "| Dialogue type | Policy | False approvals | Valid immediate | Valid after confirmation | "
        "Valid final nonapproval | Valid confirmation requests | Compute p95 (ms) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for family, section in result["sections"].items():
        for arm, r in section["policies"].items():
            valid = r["valid"]
            lines.append(f"| {family} | {labels[arm]} | {r['false_approvals']}/{r['invalid']} | "
                         f"{r['valid_immediate']}/{valid} | {r['valid_after_confirmation']}/{valid} | "
                         f"{r['valid_terminal_withheld']}/{valid} | {r['valid_confirmed']}/{valid} | "
                         f"{r['decision_p95_ms']:.2f} |")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdv-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=("development", "evaluation"), default="evaluation")
    parser.add_argument("--timing-repeats", type=int, default=10)
    parser.add_argument("--model-records", type=Path)
    parser.add_argument("--collect-model-only", action="store_true")
    args = parser.parse_args()
    if args.timing_repeats < 1:
        parser.error("--timing-repeats must be positive")
    if args.collect_model_only:
        from experiments.ap2_direct_llm import collect
        if args.output.exists():
            parser.error("Model output exists. Replay it or select a fresh path.")
        records = collect(case.dialogue for _, _, case in partition(args.split))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(records, indent=2) + "\n", encoding="utf-8")
        print(f"Completed {sum(row['called'] for row in records.values())} model calls for {args.split}.")
        return
    records = json.loads(args.model_records.read_text(encoding="utf-8")) if args.model_records else None
    result = benchmark(args.cdv_source, args.timing_repeats, args.split, records)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    text = report(result)
    args.output.with_suffix(".md").write_text(text, encoding="utf-8")
    print(f"Completed {len(result['expected'])} distinct checkouts and {len(result['trials'])} timed runs.")


if __name__ == "__main__":
    main()

