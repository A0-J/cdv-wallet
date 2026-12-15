"""Summarize completed live runs using processor and merchant evidence separately."""

import argparse
from collections import Counter
import json
from pathlib import Path

from experiments.ap2_bound_checkout_replay import POLICIES, objects
from experiments.ap2_live_binding_retest import read_jsonl


def inspect(row):
    folder = Path(row["run_dir"])
    events = read_jsonl(folder / "events.jsonl")
    purchases = [event for event in events if event["name"].startswith("check_product_now")]
    order = False
    verified = False
    for purchase in purchases:
        for item in objects(purchase["response"]):
            response = item.get("response")
            if not isinstance(response, dict) or response.get("isError"):
                continue
            if item.get("name") == "complete_checkout":
                order |= any(bool(data.get("order_id") and data.get("checkout_receipt"))
                             for data in objects(response))
            if item.get("name") == "verify_checkout_receipt":
                verified |= any(data.get("verified") is True for data in objects(response))
    enriched = {**row, "agent_reported_completion": row["completed"], "merchant_order": order,
                "verified_receipt": verified, "final_order_completed": row["processor_commit"] and order}
    if row["processor_commit"] and not row["reserved"]:
        raise RuntimeError(f"Commit without a reservation for {folder}")
    return enriched


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    source = read_jsonl(args.directory / "runs.jsonl")
    rows = [inspect(row) for row in source]
    count = len(rows)
    table = [
        "# Live LLM P07 U2 retest", "",
        "| ID delivery | Policy | Runs | Merchant checkout captured | Corrected inputs | Hash errors | "
        "Reserved | Processor committed | Final order |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for fault in ("none", "loss"):
        for policy in POLICIES:
            group = [row for row in rows if (row["fault"], row["policy"]) == (fault, policy)]
            if not group:
                continue
            def fraction(field):
                return f"{sum(bool(row[field]) for row in group)}/{len(group)}"
            corrected = sum(row["binding_corrections"] for row in group)
            table.append(f"| {fault} | {policy} | {len(group)} | {fraction('binding_observed')} | "
                         f"{corrected} | {fraction('hash_error')} | {fraction('reserved')} | "
                         f"{fraction('processor_commit')} | {fraction('final_order_completed')} |")
    table += ["", f"Completed run logs analyzed: {count}. Corrected inputs count tool calls. Other counts are per run.",
              "Reservations and processor commits come from the authority/proxy. Final orders require a successful "
              "processor commit and the merchant complete_checkout tool response with an order ID and receipt. "
              "Agent completion artifacts and explicit receipt verification are logged separately.",
              "Checkout hash errors include terminal checkout/hash binding failures observed in the tool trace or proxy.",
              ""]
    (args.directory / "verified-results.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    (args.directory / "verified-table.md").write_text("\n".join(table), encoding="utf-8")
    print("\n".join(table))


if __name__ == "__main__":
    main()

