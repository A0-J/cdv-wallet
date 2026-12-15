"""Render a publication table from an independent AP2 sandbox run."""

import argparse
import json
from pathlib import Path


def rate(count, total, tex):
    if not total:
        return "--" if tex else "—"
    percent = r"\%" if tex else "%"
    return f"{count}/{total} ({count / total:.1%})".replace("%", percent)


def metrics(row, tex):
    return [str(row["concurrency"]), {"refresh": "Refresh", "reserve": "Atomic reservation"}[row["mode"]],
            str(row["orders"]), str(row["approvals"]), rate(row["false_approvals"], row["ineligible"], tex),
            rate(row["false_holds"], row["eligible"], tex),
            f"{row['p95_approval_ms']:.2f}" if row["p95_approval_ms"] is not None else "--"]


def render(result, tex):
    labels = ["Concurrent orders", "Policy", "Orders", "Approvals", "False approval", "False hold", "Approval p95 (ms)"]
    rows = [labels, *(metrics(row, tex) for row in result["summary"])]
    total = sum(row["orders"] for row in result["summary"])
    note = (f"Self-hosted third-party AP2 demo with an experimental inventory ledger. "
            f"{total:,} orders, {result['repetitions']} bursts per condition, policy and concurrency level. "
            "The rates use ineligible and eligible orders, respectively. Approval p95 uses completed AP2 approvals.")
    if tex:
        body = [" & ".join(row) + r" \\" for row in rows]
        return "\n".join([r"\begin{table*}[t]", r"\centering",
                           r"\caption{Approval outcomes under concurrent load in a third-party AP2 sandbox. " + note + "}",
                           r"\label{tab:independent-ap2-load}", r"\begin{tabular}{rlrrrrr}", r"\hline", body[0],
                           r"\hline", *body[1:], r"\hline", r"\end{tabular}", r"\end{table*}", ""])
    body = ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join([body[0], "| ---: | --- | ---: | ---: | ---: | ---: | ---: |", *body[1:], "", note, ""])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--tex", type=Path)
    args = parser.parse_args()
    result = json.loads(args.report.read_bytes())
    if args.tex:
        args.tex.write_text(render(result, tex=True), encoding="utf-8")
    print(render(result, tex=False), end="")


if __name__ == "__main__":
    main()
