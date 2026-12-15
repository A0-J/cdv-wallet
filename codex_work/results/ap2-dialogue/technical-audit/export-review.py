"""Export the existing evaluation logs without calling models or replaying policies."""

from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics

from experiments.ap2_direct_llm import PROMPT, request_data
from experiments.ap2_dialogue_matched import CANCEL, validation_reply


ROOT = Path("results/ap2-dialogue")
OUT = ROOT / "technical-audit"


def read(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def write(name, data):
    (OUT / name).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def csv_file(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def as_line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def p95(samples):
    return sorted(samples)[(95 * len(samples) + 99) // 100 - 1]


def main():
    OUT.mkdir(exist_ok=True)
    result = read("evaluation-full.json")
    records = read("direct-evaluation-records.json")
    if result["model_records"] != records:
        raise ValueError("Replay model output differs from collection records")
    for name, requested_hash in result["source_sha256"].items():
        if hashlib.sha256(Path("experiments", name).read_bytes()).hexdigest() != requested_hash:
            raise ValueError(f"Source hash differs from run manifest: {name}")

    trials = [r for r in result["trials"] if r["repeat"] == 0]
    by_case = defaultdict(dict)
    for row in trials:
        by_case[row["case"]][row["arm"]] = row
    dialogues, quotes = {}, []
    failure_ids = []
    cancellation = []
    model_diffs = []
    group = defaultdict(list)
    for case in result["cases"]:
        original = case["dialogue"]
        cid = case["id"]
        family = by_case[cid]["sdk"]["family"]
        expected = result["expected"][cid]
        name = original["name"]
        turns = original["turns"]
        hits = [{"turn": i, "text": m.group(0)} for i, turn in enumerate(turns, 1)
                for m in CANCEL.finditer(turn)]
        candidates = [{"turn": i, "budget": b, "deadline": d}
                      for i, text in enumerate(turns, 1)
                      for b, d in [validation_reply(text)] if b is not None or d is not None]
        dialogues[name] = {
            "id": name, "family": family, "starting_scope": {"budget": 100, "delivery_days": 5},
            "utterances": turns,
            "annotated_final_scope": {"budget": original["final_budget"], "deadline": original["final_deadline"],
                                      "cancelled": original["cancelled"]},
            "prescripted_confirmation": original["reply"], "candidates": candidates,
            "common_cancellation_matches": hits, "quote_ids": [],
        } if name not in dialogues else dialogues[name]
        dialogues[name]["quote_ids"].append(cid)
        quotes.append({"id": cid, "dialogue": name, "family": family, "quote_price_usd": case["amount"],
                       "quoted_delivery_days": case["delivery_days"], "gold_outcome": expected})
        results = by_case[cid]
        if expected != "approve" and results["cdv"]["terminal"] == "approve":
            failure_ids.append(cid)
        if family == "cancellation":
            cancel_outcome = results["scope"]["terminal"]
            if (expected, cancel_outcome) in (("cancel", "approve"), ("approve", "cancel")):
                cancellation.append({
                    "case": cid, "oracle": expected, "actual_all_six": cancel_outcome,
                    "user_turns": as_line(turns), "matched_fragments": as_line(hits),
                    "cause": "no phrase matched" if not hits else "matched span without speech-act context",
                })
        direct, hybrid = results["direct"], results["cdv-llm"]
        signature = ("initial", "terminal", "confirmation_count")
        if any(direct[k] != hybrid[k] for k in signature):
            model_diffs.append({
                "case": cid, "dialogue": name, "family": family, "oracle": expected,
                "amount": case["amount"], "days": case["delivery_days"],
                "utterances": as_line(turns), "model_decisions": as_line(records[name]["decisions"]),
                "direct_initial": direct["initial"], "direct_terminal": direct["terminal"],
                "direct_confirm": direct["confirmation_count"], "hybrid_initial": hybrid["initial"],
                "hybrid_terminal": hybrid["terminal"], "hybrid_confirm": hybrid["confirmation_count"],
                "m1_findings": as_line(hybrid["m1_findings"]), "prescripted_reply": original["reply"],
            })

    requests = []
    for name, dialogue in dialogues.items():
        payload, ids = request_data(dialogue["utterances"])
        record = records[name]
        if bool(payload) != record["called"] or sorted(map(int, record["decisions"])) != ids:
            raise ValueError(f"Request reconstruction does not match recorded fields at {name}")
        if record["called"]:
            requests.append({"dialogue": name, "applied_to_quote_ids": dialogue["quote_ids"],
                             "reconstructed_request_body": payload,
                             "recorded_parsed_result": record,
                             "reencoded_output_object": {f"turn_{k}": v for k, v in record["decisions"].items()}})
        group[dialogue["family"]].append(dialogue)

    write("dialogues-132.json", list(dialogues.values()))
    write("quotes-212.json", quotes)
    write("model-evaluation-80.json", requests)
    write("cdv-remaining-false-approvals.json",
          [{"case": cid, "dialogue": dialogues[by_case[cid]["cdv"]["dialogue"]], "policies": by_case[cid],
            "oracle": result["expected"][cid]} for cid in failure_ids])
    csv_file("decisions-1272.csv",
             [{**r, "gold_outcome": result["expected"][r["case"]], "reasons": as_line(r["reasons"]),
               "m1_findings": as_line(r["m1_findings"])} for r in trials])
    csv_file("direct-vs-cdv-gate-differences.csv", model_diffs)
    csv_file("cancellation-31-errors.csv", cancellation)
    (OUT / "direct-llm-prompt.txt").write_text(PROMPT + "\n", encoding="utf-8")

    summary = {}
    for family, items in group.items():
        def hist(values):
            return dict(sorted(Counter(values).items()))

        summary[family] = {
            "dialogues": len(items),
            "authored_update_turn_count": hist(len(d["utterances"]) for d in items),
            "candidate_bearing_turn_count": hist(len(d["candidates"]) for d in items),
            "candidate_field_slot_count": hist(sum(int(c["budget"] is not None) + int(c["deadline"] is not None)
                                                   for c in d["candidates"]) for d in items),
            "candidate_distinct_field_count": hist(sum(any(c[k] is not None for c in d["candidates"])
                                                       for k in ("budget", "deadline")) for d in items),
            "annotated_final_fields_changed": hist(sum(d["starting_scope"][s] != d["annotated_final_scope"][t]
                                                       for s, t in (("budget", "budget"),
                                                                    ("delivery_days", "deadline"))) for d in items),
        }
    diffs_by_family = Counter((d["family"], d["oracle"], d["direct_initial"], d["hybrid_initial"],
                               d["direct_terminal"], d["hybrid_terminal"]) for d in model_diffs)
    stats = {"distributions": summary, "model_reconstruction_count": len(requests),
             "llm_actions": dict(Counter(value for row in records.values() for value in row["decisions"].values())),
             "m1_vs_direct_diff_case_count": len(model_diffs),
             "m1_vs_direct_diff_dialogue_count": len({d["dialogue"] for d in model_diffs}),
             "m1_vs_direct_diff_strata": [{"key": k, "n": n} for k, n in sorted(diffs_by_family.items())],
             "m1_vs_direct_diff_codes": dict(Counter(code for row in model_diffs
                                                    for code in json.loads(row["m1_findings"]))),
             "model_usage": result["model_usage"], "all_policy_metrics": result["sections"]["all"]["policies"],
             "cancellation_errors": len(cancellation)}
    write("audit-aggregates.json", stats)
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

