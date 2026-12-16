"""Paired diagnostic isolating field_evidence with the remaining checks fixed."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import patch
from experiments import ap2_partial_condition_eval as trial

root = Path("results/ap2-dialogue")
source = root / "partial-condition-evaluation-20261216-verified"
out = root / "partial-field-ablation-v1"
out.mkdir(exist_ok=False)
cases = json.loads((source / "manifest.json").read_text())["cases"]
records = {r["id"]:r for r in map(json.loads, (source / "responses.jsonl").read_text().splitlines())}
original = json.loads((source / "results.json").read_text())
rows = []
totals = {}
for mode in ("observed", "forced_extra_release"):
    for enabled in (False, True):
        stats = Counter()
        for case in cases:
            key = case["id"]
            record = records[key]
            assert record["payload_sha256"] == trial.digest(trial.payload(case))
            answer = deepcopy(record["answer"])
            gold = case["gold"]
            if mode == "forced_extra_release":
                if sum(gold.values()) != 1:
                    continue
                field = next(f for f in gold if gold[f])
                answer[field] = dict(action="release", evidence=len(case["turns"])-1, confirm=False)
            with patch.object(trial, "field_evidence", trial.field_evidence if enabled else lambda text, field: "release"):
                state, asks, reasons = trial.evaluate("field_targeted_cdv", case, answer)
            if enabled and mode == "observed":
                saved, = [r for r in original if r["case"] == key and r["arm"] == "field_targeted_cdv"]
                assert state == saved["before_confirmation"] and asks == saved["asked_fields"]
            stats["dialogues"] += 1
            stats["asks"] += bool(asks)
            stats["lost_conditions"] += sum(gold[f] and not state[f] for f in gold)
            stats["over_retained"] += sum(not gold[f] and state[f] for f in gold)
            reply = trial.common_confirmation(case, asks)
            for q in trial.QUOTES:
                valid = trial.checkout(gold, q)
                approved = trial.checkout(reply or state, q)
                stats["valid" if valid else "invalid"] += 1
                stats["wrong_approval"] += not valid and approved
                stats["immediate_valid"] += valid and not asks and approved
                stats["final_valid"] += valid and approved
            rows.append(dict(mode=mode, enabled=enabled, case=key, answer=answer, state=state, asks=asks, reasons=reasons))
        totals[f"{mode}_{enabled}"] = stats
trial.save(out / "pairs.json", rows)
trial.save(out / "summary.json", totals)
print(json.dumps(totals))
