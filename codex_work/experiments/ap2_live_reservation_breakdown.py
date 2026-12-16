"""Offline wall-clock decomposition of the saved warm-worker P07 live trials."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re

from experiments.ap2_live_binding_retest import read_jsonl
from experiments.ap2_p07_live_timing_analysis import document


MCP_END = re.compile(r"event=request_(?:success|error) method=tools/call\b.*?duration_ms=([0-9.]+)")


def log_time(line):
    return datetime.strptime(line[:23], "%Y-%m-%d %H:%M:%S,%f").replace(tzinfo=timezone.utc).timestamp()


def coverage(intervals, start, end):
    merged = []
    for a, b in sorted((max(start, a), min(end, b)) for a, b in intervals):
        if a >= b:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return sum(b - a for a, b in merged)


def measure(row, calls):
    path = Path(row["run_dir"])
    raw = document(path / "run_result.json")
    proxy, = [p for p in raw["purchase"]["proxy"] if (p.get("reserve") or {}).get("ok")]
    start, end = row["restore"], row["stages"]["reserved"]
    logs = [(path / "logs" / f"{role}.log").read_text(encoding="utf-8", errors="replace").splitlines()
            for role in ("merchant-mcp", "credential-provider-mcp")]
    anchor, = [log_time(line) for line in logs[0] if "Sending POST" in line and "initiate-payment" in line]
    delta = proxy["t_arrival"] - anchor
    offset = round(delta / 1800) * 1800
    if abs(delta - offset) > 0.05:
        raise ValueError(f"Unaligned service clocks for slot {row['sequence']}")

    model = [(call["t"] - call["ms"] / 1000, call["t"]) for call in calls]
    timing = row["recovery_timing"]
    recover = [(timing["started_at"], timing["started_at"] + row["local_recovery_s"])]
    if not start < recover[0][0] < recover[0][1] < end:
        raise ValueError(f"Unordered recovery interval for slot {row['sequence']}")
    tools = []
    for lines in logs:
        for line in lines:
            match = MCP_END.search(line)
            if match:
                finish = log_time(line) + offset
                tools.append((finish - float(match[1]) / 1000, finish))
    if not any(a < end < b for a, b in tools):
        raise ValueError(f"No merchant request surrounds reservation in slot {row['sequence']}")
    api_s = coverage(model, start, end)
    tool_s = coverage(tools, start, end)
    recovery_s = coverage(recover, start, end)
    tool_recovery_s = coverage(tools + recover, start, end)
    measured = coverage(model + recover + tools, start, end)
    if abs((tool_recovery_s - tool_s) - recovery_s) > 0.002:
        raise ValueError(f"Tool and recovery intervals overlap in slot {row['sequence']}")
    return {key: row[key] for key in ("sequence", "policy", "fault", "pair", "attempt")} | {
        "llm_s": measured - tool_recovery_s, "observed_tool_s": tool_s,
        "recovery_s": recovery_s, "unattributed_s": end - start - measured,
        "to_reservation_s": end - start, "after_reservation_s": row["stages"]["order"] - end,
        "to_order_s": row["stages"]["order"] - start, "clock_anchor_residual_ms": (delta - offset) * 1000,
        "llm_wrapper_overlap_s": api_s - (measured - tool_recovery_s),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = []
    offset = 0
    ledger = read_jsonl(args.directory / "llm-usage.jsonl")
    for row in document(args.directory / "verified-stage-timings.json"):
        end = offset + row["model_calls"]
        if row["order_completed"]:
            output.append(measure(row, ledger[offset:end]))
        offset = end
    if offset != len(ledger):
        raise ValueError("The sequential ledger does not reconcile with run model-call counts")
    args.out.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
