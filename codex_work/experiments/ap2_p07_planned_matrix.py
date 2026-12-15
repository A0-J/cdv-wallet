"""Run the planned P07 U2 recovery and live end-to-end matrices without changing prior artifacts."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import subprocess
import sys

from experiments.ap2_bound_checkout_replay import AP2, POLICIES, ROOT, objects
from experiments.ap2_live_binding_evidence import inspect
from experiments.ap2_live_binding_retest import BUDGET_USD, MODEL, read_jsonl


SEED = 20261212
FAULTS = ("none", "loss")


def json_file(path):
    return json.loads(path.read_text(encoding="utf-8"))


def classify(mode, row):
    run = Path(row["run_dir"])
    raw = json_file(run / "run_result.json")
    events = read_jsonl(run / "events.jsonl")
    hook = read_jsonl(run / "sign_hook.jsonl")
    initial = next((entry for entry in raw.get("timeline", [])
                    if entry["kind"] == "registered" and entry.get("origin") == "initial"), None)
    first_signed = hook[0] if hook else {}
    steps = {step["step"]: step for step in first_signed.get("steps", [])}
    initial_registry = any(entry[2:4] == [None, "active"] for entry in raw.get("registry_log", []))
    verified_initial = bool(initial and initial_registry and first_signed.get("returned")
                            and steps.get("integrity_ok") and steps.get("prepare", {}).get("ok")
                            and steps.get("register", {}).get("ok") and
                            initial["scope"]["variant"] == 9 and initial["scope"]["cap"] == 200)
    stop = raw.get("stop")
    if verified_initial:
        reason = None
    elif stop == "no initial mandate_request":
        reply = events[-1]["response"] if events else {}
        typed = sorted({v["type"] for v in objects(reply) if v.get("type") in
                        ("product_preview_unavailable", "unsupported_task", "mandate_request")})
        # A typed object can also be embedded after prose.
        text = reply.get("agent_text", "")
        kinds = [k for k in ("product_preview_unavailable", "unsupported_task")
                 if k in text or k in typed]
        reason = "발급 요청 없음" + (f" ({', '.join(kinds)})" if kinds else "")
    elif stop == "M1 not approved":
        reason = "최초 사용자 승인 거절"
    else:
        refusal = next((steps[k].get("reason") for k in ("register", "prepare", "approval_check")
                        if steps.get(k, {}).get("reason")), None)
        reason = (f"초기 등록 거부 ({refusal})" if refusal else
                  "초기 발급 증거 불충분" if initial else stop or raw.get("error") or "초기 발급 미확인")

    if mode == "e2e":
        inspected = inspect(row)
        reserved, committed, complete = (inspected[k] for k in ("reserved", "processor_commit", "final_order_completed"))
        receipt = inspected["verified_receipt"]
    else:
        receipt = any(event["name"] == "verify_checkout_receipt" and
                      event["response"].get("verified") is True for event in events)
        reserved, committed = bool(row["reserves"]), bool(row["commits"])
        complete = committed and row["completed"] and row["receipt_present"]
    return {"experiment": mode, "policy": row["policy"], "fault": row["fault"],
            "initial_issued": verified_initial, "initial_failure": reason, "stage": row.get("stage"),
            "reserved": reserved, "processor_committed": committed, "order_completed": complete,
            "receipt_verified": receipt, "model_calls": row["ledger_rows"] if mode == "recovery" else row["model_calls"],
            "stop": stop, "error": row.get("error"), "run_dir": str(run)}


def summarize(rows):
    lines = ["# P07 U2 복구·종단 간 실험", "",
             "| 실험 | ID 전달 | 정책 | 시도 | 초기 발급 | 초기 실패 원인 | 예약 | 처리기 확정 | 주문 완료 |",
             "| --- | --- | --- | ---: | ---: | --- | ---: | ---: | ---: |"]
    for mode, name in (("recovery", "복구"), ("e2e", "종단 간")):
        for fault in FAULTS:
            for policy in POLICIES:
                group = [r for r in rows if (r["experiment"], r["fault"], r["policy"]) == (mode, fault, policy)]
                n = len(group)
                issued = [r for r in group if r["initial_issued"]]
                cohort = issued if mode == "recovery" else group
                failures = Counter(r["initial_failure"] for r in group if r["initial_failure"])
                reasons = ", ".join(f"{cause} {count}건" for cause, count in sorted(failures.items())) or "—"
                metrics = [f"{sum(r[key] for r in cohort)}/{len(cohort)}" if cohort else "—"
                           for key in ("reserved", "processor_committed", "order_completed")]
                state = "정상" if fault == "none" else "유실"
                lines.append(f"| {name} | {state} | {policy} | {n}/2 | {len(issued)}/{n} | {reasons} | "
                             + " | ".join(metrics) + " |")
    lines += ["", "복구 지표의 분모는 검증된 초기 발급을 통과한 실행 수다. 종단 간 분모는 시작한 실행 수다.",
              "복구에는 고정 사용자 입력을 사용하며, 종단 간 실험에서는 실시간 LLM이 최초 요청부터 처리한다.",
              "최종 주문 완료는 처리기 확정과 판매자의 주문·영수증 증거가 일치한 건이다.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=args.resume)
    ledger = out / "llm-usage.jsonl"
    cells = []
    for mode in ("recovery", "e2e"):
        for rep in range(2):
            group = [(mode, rep, policy, fault) for policy in POLICIES for fault in FAULTS]
            random.Random(SEED + rep).shuffle(group)
            cells.extend(group)
    manifest = {"seed": SEED, "cells": cells, "model": MODEL, "existing_api_budget_usd": BUDGET_USD,
                "ap2_revision": subprocess.check_output(["git", "-C", str(AP2), "rev-parse", "HEAD"], text=True).strip(),
                "source_revision": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
                "driver_sha256": sha256(Path(__file__).read_bytes()).hexdigest()}
    schedule = out / "schedule.json"
    if schedule.exists():
        if json_file(schedule)["cells"] != [list(cell) for cell in cells]:
            raise ValueError("Saved schedule differs from requested matrix")
    else:
        schedule.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    rows = read_jsonl(out / "verified-runs.jsonl")
    for mode, rep, policy, fault in cells:
        if any((r["experiment"], r["repeat"], r["policy"], r["fault"]) == (mode, rep, policy, fault)
               for r in rows):
            continue
        cell = out / mode / f"{rep:02}-{policy}-{fault}"
        cell.parent.mkdir(exist_ok=True)
        if mode == "recovery":
            args = ["experiments.ap2_bound_checkout_replay", "--out", str(cell), "--single-run",
                    "--policy", policy, "--fault", fault]
        else:
            if sum(r.get("cost_usd", 0) for r in read_jsonl(ledger)) >= BUDGET_USD:
                raise RuntimeError("Existing live API cap reached")
            args = ["experiments.ap2_live_binding_retest", "--out", str(cell), "--single", policy,
                    fault, "--ledger", str(ledger)]
        with (cell.parent / f"{cell.name}.log").open("wb") as log:
            proc = subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", *args],
                                  stdout=log, stderr=subprocess.STDOUT, timeout=660)
        row = classify(mode, json_file(cell / "row.json"))
        row["repeat"] = rep
        rows.append(row)
        with (out / "verified-runs.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        (out / "comparison.md").write_text(summarize(rows), encoding="utf-8")
        print(json.dumps({k: v for k, v in row.items() if k != "run_dir"}, ensure_ascii=False), flush=True)
        if proc.returncode or (mode == "e2e" and row["error"] and row["model_calls"] == 0):
            raise RuntimeError(f"Run infrastructure error at {cell}; preserved all logs")


if __name__ == "__main__":
    main()

