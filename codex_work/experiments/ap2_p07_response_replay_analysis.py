"""Summarize a completed P07 replay matrix and its paired latency decomposition."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, median

from experiments.ap2_live_binding_retest import read_jsonl


PAIR_METRICS = ("sign_ns", "verify_ns", "crypto_ns", "recovery_ns", "recovery_noncrypto_ns",
                "outside_recovery_ns", "order_ns")
WORKER_METRICS = ("child_startup_ns", "child_roundtrip_ns", "child_issue_ns")


def stats(values):
    return {"median_ms": median(values) / 1e6, "mean_ms": mean(values) / 1e6,
            "min_ms": min(values) / 1e6, "max_ms": max(values) / 1e6}


def analyze(directory):
    rows = read_jsonl(directory / "measurements.jsonl")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    actual = [[row["fault"], row["pair"], row["policy"]] for row in rows]
    if actual != manifest["cells"] or sha256(Path(manifest["trace"]).read_bytes()).hexdigest() != manifest["trace_sha256"]:
        raise ValueError("Incomplete matrix, unexpected execution order, or changed replay trace")
    warm = manifest.get("warm_reissue", False)
    if any(row.get("warm_reissue", False) != warm for row in rows):
        raise ValueError("Worker mode differs from the recorded schedule")

    report = []
    for fault in ("none", "loss"):
        group = [row for row in rows if row["fault"] == fault]
        policies = {}
        for policy in ("VA-Stable", "EDS"):
            subset = [row for row in group if row["policy"] == policy]
            policies[policy] = {"runs": len(subset), "signatures": sorted({r["signatures"] for r in subset}),
                                "verifications": sorted({r["verifications"] for r in subset})}
            for key in (*PAIR_METRICS, *WORKER_METRICS):
                values = [row["metrics"][key] for row in subset if row["metrics"].get(key) is not None]
                policies[policy][key] = stats(values) if values else None
        values = {name: [] for name in PAIR_METRICS}
        for number in sorted({r["pair"] for r in group}):
            matched = {r["policy"]: r["metrics"] for r in group if r["pair"] == number}
            delta = {name: matched["VA-Stable"][name] - matched["EDS"][name] for name in values}
            assert delta["order_ns"] == delta["crypto_ns"] + delta["recovery_noncrypto_ns"] + delta["outside_recovery_ns"]
            for name, saving in delta.items():
                values[name].append(saving)
        report.append(dict(fault=fault, policies=policies, paired_savings={key: stats(v) for key, v in values.items()},
                           pairs=len(values["order_ns"]), faster=sum(v > 0 for v in values["order_ns"])))
    return report, warm


def table(report, warm=False):
    lines = ["# P07 post-issuance AP2 replay", "",
             "| ID setting | Policy | Completed | JWS sign, verify (count) | Sign | Verify | Reissue or resume | Restore to order |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for cell in report:
        for policy, metrics in cell["policies"].items():
            times = " | ".join(f"{metrics[key]['median_ms']:.3f}" for key in
                               ("sign_ns", "verify_ns", "recovery_ns", "order_ns"))
            n = metrics["runs"]
            sign, verify = (" / ".join(map(str, metrics[key])) for key in ("signatures", "verifications"))
            lines.append(f"| {cell['fault']} | {policy} | {n}/{n} | {sign}, {verify} | {times} |")
    lines += ["", "Times are in milliseconds. The first table gives per-policy medians.", "",
              "| ID setting | Pairs | JWS sign + verify | Other recovery work | Outside recovery | Restore to order |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for cell in report:
        a = cell["paired_savings"]
        values = " | ".join(f"{a[key]['mean_ms']:.3f}" for key in
                            ("crypto_ns", "recovery_noncrypto_ns", "outside_recovery_ns", "order_ns"))
        lines.append(f"| {cell['fault']} | {cell['pairs']} | {values} |")
    lines += ["", "The second table gives mean within-pair savings (VA-Stable minus EDS). Components "
              "sum to the final column before rounding. Other recovery work includes object construction, authority "
              "operations, local transport and any remaining overhead within reissue or resume. "
              "Outside recovery includes the rest of the restoration-to-order interval.", ""]
    if warm:
        lines += ["| ID setting | Worker setup before replay | IPC round trip during recovery | Issuance inside worker |",
                  "| --- | ---: | ---: | ---: |"]
        for cell in report:
            worker = cell["policies"]["VA-Stable"]
            times = " | ".join(f"{worker[key]['median_ms']:.3f}" for key in WORKER_METRICS)
            lines.append(f"| {cell['fault']} | {times} |")
        lines += ["", "Worker figures are medians in milliseconds. Worker setup precedes replay and is excluded "
                  "from the recovery and order intervals. IPC includes processing inside the worker.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    path = parser.parse_args().directory
    report, warm = analyze(path)
    (path / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    (path / "paper-tables.md").write_text(table(report, warm), encoding="utf-8")
    print(table(report, warm))


if __name__ == "__main__":
    main()
