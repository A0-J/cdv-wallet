"""Matched AP2 component evaluation of stable logical IDs and mandate reuse."""

import argparse
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter_ns, sleep

from experiments.ap2_dialogue_changes import AP2_REVISION, OfficialAP2, p95


POLICIES = ("EDR-Sync", "VA-Stable", "EDS")
DEADLINE_MS = 100


@dataclass(frozen=True)
class Quote:
    id: str = "recovery-checkout"
    amount: int = 180
    delivery_days: int = 4


@dataclass(frozen=True)
class SignedMandate:
    digest: str
    checkout: str
    payment: str


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def live_audit(pilot):
    verified = {}
    inputs = {}
    for phase in ("B", "C"):
        path = pilot / f"results_{phase}.jsonl"
        source = path.read_bytes()
        inputs[path.name] = sha256(source).hexdigest()
        for line in source.decode("utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                verified[phase, record["arm"], record["U"], record["fault"]] = (record, path, True)
    for path in sorted((pilot / "runs").glob("*__P07_full_retract__*__loss/run_result.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        key = "C", record["arm"], record["U"], record["fault"]
        verified.setdefault(key, (record, path, False))
        inputs[str(path.relative_to(pilot))] = sha(path)
    rows = []
    for (phase, arm, user, fault), (record, path, collected) in sorted(verified.items()):
        for event in record["timeline"]:
            if event["kind"] == "registered" and event["origin"] == "initial":
                initial = event["h"]
                break
        else:
            raise ValueError(f"No initial registration in {path.name}")
        restores = [event["t"] for event in record["timeline"] if event["kind"] == "change_event"
                    and (event.get("parsed") or {}).get("cap") == 200]
        resume_ids = [event["h"] for event in record["timeline"] if event["kind"] == "resume"]
        registered = {event["h"]: event["origin"] for event in record["timeline"] if event["kind"] == "registered"}
        secure_resume_ids = [event[1] for event in record["registry_log"]
                             if event[2:4] == ["suspended", "active"] and "user-signed resume" in event[4]]
        reserves = [item for item in record["purchase"]["proxy"] if item.get("reserve", {}).get("ok")]
        path_label = "reservation not reached"
        first_reserve = None
        original_reservations = 0
        for item in reserves:
            observed = item["open_hash"]
            match = next((identifier for identifier in registered
                          if observed.startswith(identifier) or identifier.startswith(observed)), None)
            if match is None:
                raise ValueError(f"Reservation did not match a registered mandate in {path.name}")
            is_original = match == initial
            original_reservations += is_original
            if first_reserve is None:
                first_reserve = item["reserve"]["t_lin"]
                path_label = ("resumed original" if is_original else f"new mandate ({registered[match]})")
                if is_original and not any(mid.startswith(match) or match.startswith(mid) for mid in secure_resume_ids):
                    path_label = "original without proven resume"
        if not reserves:
            if secure_resume_ids:
                path_label = "signed resume; reservation not reached"
            elif record["counts"].get("reissues"):
                latest_origin = next(reversed(registered.values()))
                path_label = f"new mandate ({latest_origin}); reservation not reached"
        errors = [item["error"].get("error", "unknown") for item in record["purchase"].get("purchase_turns", ())
                  if isinstance(item.get("error"), dict)]
        rows.append({
            "stage": phase, "seq": record.get("seq"), "policy": arm, "user": user, "fault": fault,
            "source": str(path.relative_to(pilot)), "collected": collected, "outcome": record["outcome"],
            "reserve_path": path_label, "new_mandates": record["counts"].get("reissues", 0),
            "terminal_stage": record["purchase"]["stage"], "purchase_errors": errors,
            "cp_reasons": [decision["reason"] for decision in record["purchase"].get("cp_decisions", ())],
            "successful_reservations": len(reserves),
            "reservation_released": any(item.get("release", {}).get("ok", False)
                                        for item in reserves if item.get("release") is not None),
            "resumes": len(resume_ids), "signed_registry_resumes": len(secure_resume_ids),
            "additional_user_actions": record["counts"].get("user_signatures", 0),
            "original_reservations": original_reservations,
            "restore_to_reserve_ms": (first_reserve - restores[-1]) * 1000 if first_reserve and restores else None,
            "sync_events": [{"channel": event.get("channel"), "fault": event.get("fault"),
                             "session_patch_ok": event.get("adk_session_patch_ok")}
                            for event in record.get("transport_events", ())],
        })
    return {"rows": rows, "source_sha256": inputs, "observed_utc": datetime.now(UTC).isoformat(),
            "stage_counts": {phase: {"collected": sum(r["stage"] == phase and r["collected"] for r in rows),
                                      "observed": sum(r["stage"] == phase for r in rows), "planned": count}
                             for phase, count in (("B", 6), ("C", 4))}}


class Trial:
    def __init__(self, ap2, quote, registry_api, gate_api, policy):
        self.ap2, self.quote, self.policy = ap2, quote, policy
        self.registry_api = registry_api
        self.server = gate_api.VersionedStatusServer(0)
        self.registry = registry_api.MandateRegistryV2(
            self.server, policy="EDS" if policy == "EDS" else "EDR", user_pub=ap2.user_public)
        self.gate = gate_api.BoundGateV2("", self.server.pub, max_age_s=1.0)
        self.signed = {}
        self.logical_id = "purchase-task"
        self.by_logical_id = {}
        self.signatures = {"user_actions": 0, "mandate_signatures": 0, "resume_signatures": 0}
        self.events = []

    def issue(self, cap):
        checkout, payment = self.ap2.open_checkout(), self.ap2.open_payment(cap)
        digest = sha256(checkout.encode()).hexdigest()
        mandate = SignedMandate(digest, checkout, payment)
        # Stable handle resolution is authority-owned. The concrete mandate stays the verification key.
        with self.registry.lock:
            self.registry.register(digest, self.logical_id, {"variant": 9, "cap": cap}, self.ap2.now + 3600)
            self.signed[digest] = mandate
            if self.policy == "VA-Stable":
                self.by_logical_id[self.logical_id] = digest
        self.signatures["user_actions"] += 1
        self.signatures["mandate_signatures"] += 2
        self.events.append({"operation": "issue", "object": digest, "cap": cap})
        return self.logical_id if self.policy == "VA-Stable" else digest

    def authorize(self, handle):
        with self.registry.lock:
            digest = self.by_logical_id[handle] if self.policy == "VA-Stable" else handle
            nonce = self.gate.new_nonce()
            proof = self.server.bound2(digest, nonce, self.gate.sid).decode()
            allowed, verdict = self.gate.verify(proof, nonce, digest)
        if not allowed:
            return digest, None, verdict["reason"]
        mandate = self.signed[digest]
        failures, _ = self.ap2.evaluate(self.quote, mandate.checkout, mandate.payment)
        if failures:
            return digest, None, "mandate_constraint"
        self.server.note_cp(digest, verdict["ver"])
        return digest, verdict["ver"], "active"

    def finish(self, case_name, user, fault):
        initial_handle = self.issue(200)
        original, initial_version, reason = self.authorize(initial_handle)
        if initial_version is None:
            raise RuntimeError(f"Initial approval unavailable: {reason}")
        if self.policy == "EDS":
            self.registry.suspend(original)
        else:
            self.registry.revoke(original)
        self.events.append({"operation": "confirmed_limit_150", "object": original})
        in_progress = self.server.reserve(original, f"{case_name}-before-restore", expect_ver=initial_version)
        if user == "U1":
            # One common intermediate agent request and one after restoration.
            self.issue(150)

        start = perf_counter_ns()
        if user == "U2" and self.policy == "EDS":
            request = self.registry_api.sign_resume(self.ap2.user, original, self.registry.epoch(original))
            self.registry.resume(request, {"active": True, "variant": 9, "cap": 200})
            self.signatures["user_actions"] += 1
            self.signatures["resume_signatures"] += 1
            self.events.append({"operation": "resume", "object": original})
            handle = initial_handle
        else:
            new_handle = self.issue(200)
            # Only the surface-to-client new-ID update is affected by this fault.
            missed = user == "U2" and fault == "drop_id" and self.policy == "EDR-Sync"
            handle = initial_handle if missed else new_handle
            if missed:
                self.events.append({"operation": "id_update_not_delivered"})
        pending = self.server.reserve(original, f"{case_name}-after-restore", expect_ver=initial_version)
        recovered_ms, completion_ok, reserved_original = None, False, False
        attempts = 0
        last_reason = None
        while (perf_counter_ns() - start) / 1_000_000 < DEADLINE_MS:
            attempts += 1
            digest, version, last_reason = self.authorize(handle)
            if version is not None:
                reservation = self.server.reserve(digest, case_name, expect_ver=version)
                last_reason = reservation.get("reason", "reserved")
                if reservation["ok"]:
                    recovered_ms = (perf_counter_ns() - start) / 1_000_000
                    completion_ok = self.server.commit(digest, case_name)["ok"]
                    reserved_original = digest == original
                    break
            sleep(0.010)
        stale = int(in_progress["ok"]) + int(pending["ok"])
        return {"case": case_name, "policy": self.policy, "user": user, "fault": fault,
                "completed": completion_ok, "stale_reservations": stale,
                "valid_reservations_on_original": int(reserved_original),
                "original_gate_version": initial_version,
                "original_stale_probe_reasons": [r.get("reason") for r in (in_progress, pending)],
                "recovery_ms": recovered_ms, "probe_count": attempts, "last_reason": last_reason,
                "user_actions_total": self.signatures["user_actions"],
                "post_initial_user_actions": self.signatures["user_actions"] - 1,
                "post_initial_crypto_signatures": self.signatures["mandate_signatures"] - 2
                                                 + self.signatures["resume_signatures"],
                "post_initial_mandate_signatures": self.signatures["mandate_signatures"] - 2,
                "resume_signatures": self.signatures["resume_signatures"], "events": self.events}


def table(audit, summaries):
    lines = [
        "# P07 recovery comparison", "", "## Recorded live pilot paths", "",
        "| Stage | Seq | Policy | User | Result / terminal stage | Reserved mandate | Reissues / resumes | Added user actions | Restore to reserve (s) |",
        "| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: |",
    ]
    for r in sorted(audit["rows"], key=lambda x: (x["stage"], x["seq"] or 999, x["policy"])):
        sec = f"{r['restore_to_reserve_ms'] / 1000:.2f}" if r["restore_to_reserve_ms"] is not None else "-"
        stage = r["stage"] if r["collected"] else "C (child only)"
        lines.append(f"| {stage} | {r['seq'] or '-'} | {r['policy']} | {r['user']} | {r['outcome']} / {r['terminal_stage']} | "
                     f"{r['reserve_path']} | {r['new_mandates']} / {r['resumes']} | {r['additional_user_actions']} | {sec} |")
    lines += ["", "## Matched local component runs", "",
              "| User | Fault | Policy | Completion | Stale reservations / probes | Valid original-object reservations | "
              "Added user actions / JWS per run | Recovery p50 / p95 (ms) |",
              "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for r in summaries:
        delay = (f"{r['recovery_p50_ms']:.2f} / {r['recovery_p95_ms']:.2f}"
                 if r["recovery_p50_ms"] is not None else f"not reached in {DEADLINE_MS} ms")
        lines.append(f"| {r['user']} | {r['fault']} | {r['policy']} | {r['completed']}/{r['n']} | "
                     f"{r['stale']}/{r['n'] * 2} | {r['valid_original']} | "
                     f"{r['user_actions_mean']:.1f} / {r['crypto_signatures_mean']:.1f} | {delay} |")
    lines.extend([
        "", "## Measurement definitions", "",
        "- Live restore-to-reserve starts at the logged return to the $200 limit. A successful reservation can be "
        "followed by a processor failure and release. Live counts report added user actions after the initial approval.",
        "- The local runs use a signed SDK mandate pair, the original status registry, the original CP verifier and "
        "the original reserve/commit methods, called in-process. They leave out human reaction, an LLM, live transport, "
        "the two-stage signing hook, and a remote processor. Each trial uses a fresh registry and the same $180 quote.",
        "- The input is a confirmed $200 to $150 change and return to $200. U1 approves one fixed agent reissue at each "
        "change. U2 has no agent approval and uses the trusted surface for the final recovery. The fault drops only "
        "the surface-to-client notification carrying a new ID. VA-Stable resolves the current signed object at the "
        "authority through one stable logical ID.",
        "- Stale reservations count acceptances of two ordinary pending reservations with the pre-change authorization "
        "version, before and after restoration. An authorized reservation after a verified same-object resume is "
        "reported separately. Local recovery starts at the scripted $200 restoration and ends at its first successful "
        "reservation. Uncompleted trials have a 100 ms observation limit; latency quantiles use successful runs only.",
        "- Counts distinguish one user authorization action from the number of JWS signatures. Issuing a mandate pair "
        "creates two signatures; a resume creates one. The original pair is excluded from both counts.",
        "- Repetitions are deterministic workload replays with wall-clock measurements, not independent user or traffic samples.",
    ])
    return "\n".join(lines) + "\n"


def evaluate(args):
    root = args.source.resolve(strict=True)
    harness = root / "ap2_revision" / "harness"
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    files = ("eds_registry_v2.py", "r3n_v2.py", "r3n_status.py", "r3_status.py")
    subprocess.run(["git", "-C", str(root), "diff", "--quiet", "HEAD", "--",
                    *(f"ap2_revision/harness/{name}" for name in files)], check=True)
    audit = live_audit(root / "ap2_revision" / "results" / "message_k" / "pilot")
    sys.path.append(str(harness))
    registry_api, gate_api = import_module("eds_registry_v2"), import_module("r3n_v2")
    ap2 = OfficialAP2()
    quote = ap2.quote(Quote())
    rows = []
    for user in ("U1", "U2"):
        for fault in ("none", "drop_id"):
            for rep in range(-1, args.repeats):
                offset = rep % len(POLICIES)
                for policy in POLICIES[offset:] + POLICIES[:offset]:
                    trial = Trial(ap2, quote, registry_api, gate_api, policy)
                    try:
                        row = trial.finish(f"{user}-{fault}-{rep}", user, fault)
                    finally:
                        trial.server.httpd.server_close()
                    if rep >= 0:
                        rows.append({"repeat": rep, **row})
    summaries = []
    for user in ("U1", "U2"):
        for fault in ("none", "drop_id"):
            for policy in POLICIES:
                subset = [row for row in rows if (row["user"], row["fault"], row["policy"]) == (user, fault, policy)]
                latencies = [row["recovery_ms"] for row in subset if row["recovery_ms"] is not None]
                summaries.append({"user": user, "fault": fault, "policy": policy, "n": len(subset),
                                  "completed": sum(row["completed"] for row in subset),
                                  "stale": sum(row["stale_reservations"] for row in subset),
                                  "valid_original": sum(row["valid_reservations_on_original"] for row in subset),
                                  "user_actions_mean": sum(r["post_initial_user_actions"] for r in subset) / len(subset),
                                  "crypto_signatures_mean": sum(r["post_initial_crypto_signatures"] for r in subset) / len(subset),
                                  "recovery_p50_ms": median(latencies) if latencies else None,
                                  "recovery_p95_ms": p95(latencies) if latencies else None})
    return {"experiment": "local AP2 SDK and original EDS/status components; no agent or payment network",
            "source_revision": revision, "sdk_revision": AP2_REVISION,
            "source_sha256": {name: sha(harness / name) for name in files},
            "repeats_per_cell": args.repeats, "deadline_ms": DEADLINE_MS,
            "live": audit, "summary": summaries, "trials": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--refresh-live", action="store_true", help="Read newer live logs without replaying trials.")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    if args.refresh_live:
        result = json.loads(args.output.read_text(encoding="utf-8"))
        result["live"] = live_audit(args.source / "ap2_revision" / "results" / "message_k" / "pilot")
    else:
        result = evaluate(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    args.output.with_suffix(".md").write_text(table(result["live"], result["summary"]), encoding="utf-8")
    print(table(result["live"], result["summary"]))


if __name__ == "__main__":
    main()

