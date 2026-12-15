"""Validate P07 live stage timings against raw service and tool evidence."""

import argparse
from itertools import groupby
import json
from pathlib import Path
from statistics import mean, median

from experiments.ap2_live_binding_evidence import inspect
from experiments.ap2_live_binding_retest import read_jsonl


STAGES = ("active", "reserved", "committed", "order")
LABELS = ("Authority active", "First valid reservation", "Processor committed", "Merchant order")
INITIAL_STOPS = ("no initial mandate_request", "M1 not approved", "initial issuance refused")


def document(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def measure(row):
    if not row.get("run_dir"):
        return {**row, "error": "worker did not produce a run folder", "stages": {}, "elapsed_s": {}}
    folder = Path(row["run_dir"])
    raw = document(folder / "run_result.json")
    timeline = raw.get("timeline", [])
    restore = next((item["t"] for item in timeline if item["kind"] == "change_event"
                    and (item.get("parsed") or {}).get("cap") == 200), None)
    initial = next((item["h"] for item in timeline if item["kind"] == "registered"
                    and item.get("origin") == "initial"), None)
    replacement = next((item["h"] for item in timeline if item["kind"] == "registered"
                        and item.get("origin") == "surface"), None)
    is_eds = row["policy"] == "EDS"
    target = initial if is_eds else replacement
    registry = raw.get("registry_log", [])
    activation = next(((at, key) for at, key, old, new, why in registry
                       if restore is not None and at >= restore and target and key.startswith(target)
                       and new == "active"
                       and (not is_eds or (old == "suspended" and why == "user-signed resume"))), (None, None))
    active, active_hash = activation
    proxies = [entry for entry in (raw.get("purchase") or {}).get("proxy", [])
               if active_hash and entry.get("open_hash") == active_hash]
    reserved = min((entry["reserve"]["t_lin"] for entry in proxies
                    if (entry.get("reserve") or {}).get("ok")), default=None)
    ledger = document(folder / "authority_state.json").get("ledger", {}).get(active_hash, {})
    commits = [ledger.get(entry.get("tx"), {}) for entry in proxies if (entry.get("commit") or {}).get("ok")]
    committed = min((entry["t_commit"] for entry in commits if entry.get("state") == "committed"),
                    default=None)
    processor_response = min((entry["t_processor_response"] for entry in proxies
                              if (entry.get("commit") or {}).get("ok")), default=None)
    binding = read_jsonl(folder / "checkout-binding.jsonl")
    order_events = [item["observed_at"] for item in binding
                    if item["tool"] == "complete_checkout" and item["status"] == "merchant_order_confirmed"]
    order = min(order_events, default=None)
    corroborated = inspect(row)
    errors = []
    if bool(reserved) != row["reserved"]:
        errors.append("reservation does not match successful proxy evidence")
    if bool(committed) != row["processor_commit"]:
        errors.append("commit does not match authority ledger")
    if bool(order) != corroborated["merchant_order"]:
        errors.append("order response timestamp and tool transcript disagree")
    if len(order_events) > 1 or len(commits) > 1:
        errors.append("multiple order or commit events")
    ordered = [t for t in (restore, active, reserved, processor_response, committed, order) if t is not None]
    if ordered != sorted(ordered):
        errors.append("stage clocks not ordered")
    attempts = read_jsonl(folder / "sign_hook.jsonl")
    # Each fulfilled provider hook returns one signed checkout/payment pair.
    signed_pairs = [entry for entry in attempts if entry.get("ok") and entry.get("returned")]
    added_pairs = sum(entry["t0"] >= restore for entry in signed_pairs) if restore is not None else None
    resumes = raw.get("safe_resumes", 0)
    signatures = 2 * added_pairs + resumes if added_pairs is not None else None
    reused = bool(initial and active_hash and active_hash.startswith(initial)) if active else None
    if active and (signatures != (1 if is_eds else 2) or reused != is_eds):
        errors.append("unexpected recovered object or signature count")
    recovery = raw.get("recovery_timing", {})
    local_s = None
    if row.get("warm_reissue") and active:
        start_ns, end_ns = recovery.get("start_ns"), recovery.get("end_ns")
        if start_ns is None or end_ns is None or start_ns > end_ns:
            errors.append("missing or unordered timed recovery operation")
        else:
            local_s = (end_ns - start_ns) / 1e9
            if not restore <= recovery["started_at"] <= active:
                errors.append("local recovery starts outside restoration and activation")
        if not is_eds and not (recovery.get("worker_ready_at", float("inf")) < restore
                               and recovery.get("worker_rpc_ns", float("inf")) <= (local_s or 0) * 1e9):
            errors.append("persistent worker not ready before restoration or recovery did not use it")
    stages = dict(active=active, reserved=reserved, committed=committed, order=order)
    elapsed = {name: t - restore if t is not None and restore is not None else None for name, t in stages.items()}
    intervals = {}
    previous = restore
    for name, t in stages.items():
        intervals[name] = t - previous if t is not None and previous is not None else None
        previous = t
    return {**row, "initial_issued": bool(initial), "stop": raw.get("stop"),
            "restore": restore, "stages": stages, "elapsed_s": elapsed, "interval_s": intervals,
            "processor_response": processor_response, "order_completed": corroborated["final_order_completed"],
            "receipt_verified": corroborated["verified_receipt"], "reused_mandate_object": reused,
            "recovery_timing": recovery, "local_recovery_s": local_s,
            "transport_events": raw.get("transport_events", []),
            "recovery_signatures": signatures if active else None, "user_approvals": raw.get("counts", {}).get("user_signatures"),
            "measurement_errors": errors}


def observations(rows, section, metric):
    return [row[section][metric] for row in rows if row.get(section, {}).get(metric) is not None
            and not row.get("measurement_errors")]


def summarize(values):
    return f"{median(values):.3f} ({min(values):.3f}–{max(values):.3f}; {len(values)})" if values else "—"


def warm_groups(rows):
    pairs = {}
    for row in rows:
        if row.get("initial_issued") and not row["measurement_errors"]:
            pairs.setdefault((row["fault"], row["pair"]), {})[row["policy"]] = row
    results = []
    for fault in ("none", "loss"):
        group = [row for row in rows if row["fault"] == fault]
        matched = [pair for (kind, _), pair in pairs.items() if kind == fault and len(pair) == 2]
        policies = {}
        for policy in ("VA-Stable", "EDS"):
            subset = [r for r in group if r["policy"] == policy]
            eligible = [r for r in subset if r["initial_issued"]]
            policies[policy] = dict(attempts=len(subset), eligible=len(eligible),
                                    stages={k: sum(r["stages"][k] is not None for r in eligible) for k in STAGES},
                                    order_completed=sum(r["order_completed"] for r in eligible),
                                    local_recovery_s=[r["local_recovery_s"] for r in eligible
                                                      if r["local_recovery_s"] is not None],
                                    elapsed_s={k: observations(eligible, "elapsed_s", k) for k in STAGES})
        paired = {k: [] for k in ("local", *STAGES)}
        for pair in matched:
            va, eds = pair["VA-Stable"], pair["EDS"]
            for k in paired:
                if k == "local":
                    a, b = va["local_recovery_s"], eds["local_recovery_s"]
                else:
                    a, b = va["elapsed_s"][k], eds["elapsed_s"][k]
                if a is not None and b is not None:
                    paired[k].append(a - b)
        results.append(dict(fault=fault, policies=policies, paired_savings_s=paired))
    return results


def warm_tables(results):
    lines = ["# Live AP2 with a prestarted reissuance worker", "",
             "Timing cells show median (min–max; count), in seconds. Stage times start at the restored $200 scope. "
             "The local recovery operation starts after the scripted trusted-surface confirmation.", "",
             "| ID setting | Policy | Initial issued / attempts | Orders / initial issued | Local recovery | "
             "To active | To reservation | To processor commit | To order |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for group in results:
        for policy, row in group["policies"].items():
            times = [summarize(row["local_recovery_s"])] + [summarize(row["elapsed_s"][k]) for k in STAGES]
            lines.append(f"| {group['fault']} | {policy} | {row['eligible']}/{row['attempts']} | "
                         f"{row['order_completed']}/{row['eligible']} | " + " | ".join(times) + " |")
    lines += ["", "## Within-pair savings (VA-Stable minus EDS)", "",
              "| ID setting | Local recovery | To active | To reservation | To processor commit | To order |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for group in results:
        values = group["paired_savings_s"]
        lines.append(f"| {group['fault']} | " + " | ".join(summarize(values[k]) for k in ("local", *STAGES)) + " |")
    lines += ["", "Means are useful for comparison to the recorded-response replay and are expressed here in milliseconds.", "",
              "| ID setting | Local recovery | To active | To reservation | To processor commit | To order |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for group in results:
        values = group["paired_savings_s"]
        averages = [f"{1e3 * mean(values[k]):.3f} ({len(values[k])})" if values[k] else "—" for k in ("local", *STAGES)]
        lines.append(f"| {group['fault']} | " + " | ".join(averages) + " |")
    lines += ["", "Eligibility requires successful initial issuance. Each slot retains all attempts and retries only "
              "pre-issuance misses. Post-issuance outcomes are kept on their first eligible attempt. Timing differences "
              "use both observations at the indicated endpoint. Worker initialization precedes the first "
              "post-issuance dialogue turn and is excluded from the reported intervals.", ""]
    return "\n".join(lines)


def tables(rows):
    lines = ["# Live AP2 sandbox timing after restoration", "",
             "P07 U2, GPT-6 Luna. Three scheduled pairs per condition. Timing cells show median "
             "(min–max; measured runs), in seconds.", "",
             "| ID notification condition | Policy | Initial issued / started | Activated / started | "
             "Reserved / started | Processor committed / started | Order completed / started | Recovery signatures |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    groups = [(fault, policy, [r for r in rows if r["fault"] == fault and r["policy"] == policy])
              for fault in ("none", "loss") for policy in ("VA-Stable", "EDS")]
    for fault, policy, group in groups:
        n = len(group)
        counts = [sum(bool(row.get("initial_issued")) for row in group)]
        counts += [sum(bool(row["stages"].get(k)) for row in group) for k in STAGES[:-1]]
        counts += [sum(bool(row.get("order_completed")) for row in group)]
        signature_counts = sorted({r["recovery_signatures"] for r in group if r.get("recovery_signatures") is not None})
        signature_text = ", ".join(map(str, signature_counts)) if signature_counts else "—"
        lines.append(f"| {fault} | {policy} | " + " | ".join(f"{x}/{n}" for x in counts) + f" | {signature_text} |")
    for key, header in (("elapsed_s", "Cumulative time from restored intent"),
                        ("interval_s", "Time since the preceding milestone")):
        lines += ["", f"## {header}", "",
                  "| ID notification condition | Policy | " + " | ".join(LABELS) + " |",
                  "| --- | --- | ---: | ---: | ---: | ---: |"]
        for fault, policy, group in groups:
            values = [summarize(observations(group, key, stage)) for stage in STAGES]
            lines.append(f"| {fault} | {policy} | " + " | ".join(values) + " |")
    lines += ["", "## Paired cumulative differences (EDS minus VA-Stable)", "",
              "| ID notification condition | " + " | ".join(LABELS) + " | Faster final orders with EDS |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for fault in ("none", "loss"):
        pairs = {}
        for row in rows:
            if row["fault"] == fault:
                pairs.setdefault(row["pair"], {})[row["policy"]] = row
        diffs = {}
        for stage in STAGES:
            diffs[stage] = []
            for pair in pairs.values():
                e = observations([pair["EDS"]], "elapsed_s", stage) if "EDS" in pair else []
                v = observations([pair["VA-Stable"]], "elapsed_s", stage) if "VA-Stable" in pair else []
                if e and v:
                    diffs[stage].append(e[0] - v[0])
        wins = sum(d < 0 for d in diffs["order"])
        values = [summarize(diffs[k]) for k in STAGES]
        lines.append(f"| {fault} | " + " | ".join(values) + f" | {wins}/{len(diffs['order'])} |")
    lines += ["", "The clock starts at the harness event accepting the restored $200 scope. Activation is the "
              "authority's active transition for the usable mandate. The first reservation is the authority's "
              "linearization timestamp. Processor commitment is the persisted authority commit following a "
              "successful processor response. Final order time is the shopping agent's receipt of the AP2 merchant "
              "tool response containing an order ID and receipt, corroborated by the transcript. Explicit receipt "
              "verification is tracked separately. The stages use the same host wall clock.", "",
              "Each matched pair used the same scenario and notification setting in consecutive isolated sessions. "
              "Execution order and pair order were fixed before the first run. Timing summaries include observed stages "
              "with valid timestamps. All attempted runs remain in the completion denominators. "
              "Paired timing uses only pairs with both timestamps for the reported stage.", "",
              "The loss setting suppresses a new logical ID notification if one is emitted. Both policies "
              "resolve recovery with the stable logical ID in this P07 flow, so no such notification is dropped. "
              "Recovery signing covers provider Checkout/Payment Mandate signatures and the user resume signature. "
              "Live timing includes the sandbox services and live LLM workflow.", ""]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    directory = args.directory
    manifest = document(directory / "schedule.json")
    workers = read_jsonl(directory / "worker-results.jsonl")
    actual = []
    for sequence, attempts in groupby(workers, key=lambda row: row["sequence"]):
        attempts = list(attempts)
        expected = manifest["rows"][sequence - 1]
        if any(any(row[k] != v for k, v in expected.items()) or row.get("attempt", 1) != i
               for i, row in enumerate(attempts, 1)):
            raise SystemExit("Worker results disagree with scheduled slot or attempt")
        if any(row.get("initial_issued") or row.get("stop") not in INITIAL_STOPS for row in attempts[:-1]):
            raise SystemExit("Retried a slot after initial issuance or a non-eligibility failure")
        actual.append(expected)
    if actual != manifest["rows"][:len(actual)]:
        raise SystemExit("Worker results differ from the prespecified execution order")
    rows = [measure(row) for row in workers]
    (directory / "verified-stage-timings.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    if manifest.get("warm_reissue"):
        results = warm_groups(rows)
        (directory / "warm-summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
        report = warm_tables(results) + "\n" + tables(rows)
    else:
        report = tables(rows)
    (directory / "paper-tables.md").write_text(report, encoding="utf-8")
    for row in rows:
        print(row["sequence"], row["policy"], row["fault"], row.get("elapsed_s"),
              row.get("measurement_errors"), row.get("stop"), row.get("error"))
    if any(row.get("measurement_errors") for row in rows):
        raise SystemExit("One or more runs failed stage evidence validation")


if __name__ == "__main__":
    main()
