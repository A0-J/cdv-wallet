"""Paired P07 U2 recovery timing with real SDK signatures and the existing authority."""

import argparse
from collections import defaultdict
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import random
from statistics import median, quantiles
import subprocess
import sys
from time import perf_counter_ns
from unittest.mock import patch

from ap2.sdk.generated.open_checkout_mandate import OpenCheckoutMandate
from ap2.sdk.generated.open_payment_mandate import OpenPaymentMandate
from jwcrypto import jws

from experiments.ap2_dialogue_changes import AP2_REVISION, OfficialAP2
from experiments.ap2_mandate_recovery import Quote, SignedMandate, Trial


POLICIES = ("VA-Stable", "EDS")
FAULTS = ("normal", "id_loss")
METRICS = ("sign_ns", "verify_ns", "crypto_ns", "active_ns", "first_reservation_ns")
SEED = 20261214
SOURCE = Path("C:/agentic-wallet-security/cdv-wallet")


def time_call(method, readings):
    def measured(instance, *args, **kwargs):
        started = perf_counter_ns()
        try:
            return method(instance, *args, **kwargs)
        finally:
            readings.append(perf_counter_ns() - started)
    return measured


def fixed_recovery(ap2, quote, registry_api, gate_api, policy, fault, pair):
    trial = Trial(ap2, quote, registry_api, gate_api, policy)
    try:
        handle = trial.issue(200)
        original, version, reason = trial.authorize(handle)
        if version is None:
            raise RuntimeError(f"Initial authority is unavailable: {reason}")
        if policy == "EDS":
            trial.registry.suspend(original)
        else:
            trial.registry.revoke(original)
        assert trial.registry.state(original) in ("suspended", "revoked")

        # Both policies retain the client handle. Neither sends a new-ID notification
        # during this scenario, so arming the loss condition does not drop a message.
        intent = {"active": True, "variant": 9, "cap": 200}
        sign_times, verify_times = [], []
        original_sign, original_verify = jws.JWS.add_signature, jws.JWS.verify
        with patch.object(jws.JWS, "add_signature", time_call(original_sign, sign_times)):
            with patch.object(jws.JWS, "verify", time_call(original_verify, verify_times)):
                restored = perf_counter_ns()
                if policy == "VA-Stable":
                    checkout, payment = ap2.open_checkout(), ap2.open_payment(intent["cap"])

                    ap2.client.verify(checkout, ap2.user_public, payload_type=OpenCheckoutMandate,
                                      current_time=ap2.now)
                    ap2.client.verify(payment, ap2.user_public, payload_type=OpenPaymentMandate,
                                      current_time=ap2.now)
                    target = sha256(checkout.encode()).hexdigest()
                    with trial.registry.lock:
                        trial.registry.register(target, trial.logical_id, intent, ap2.now + 3600)
                        trial.signed[target] = SignedMandate(target, checkout, payment)
                        trial.by_logical_id[handle] = target
                else:
                    target = original
                    request = registry_api.sign_resume(ap2.user, original, trial.registry.epoch(original))
                    trial.registry.resume(request, intent)
                active = perf_counter_ns()
        expected = 2 if policy == "VA-Stable" else 1
        if len(sign_times) != expected or len(verify_times) != expected:
            raise RuntimeError(f"{policy}: expected {expected} signatures and checks; "
                               f"observed {len(sign_times)}, {len(verify_times)}")
        if trial.registry.state(target) != "active" or (target == original) != (policy == "EDS"):
            raise RuntimeError("Recovered object or authority state differs from the restored intent")

        selected, current_version, reason = trial.authorize(handle)
        if current_version is None or selected != target:
            raise RuntimeError(f"Recovered authorization is unavailable: {reason}")
        tx = f"{fault}-{pair}"
        result = trial.server.reserve(selected, tx, expect_ver=current_version)
        reserved = perf_counter_ns()
        completed = result["ok"] and trial.server.commit(selected, tx)["ok"]
        if not completed:
            raise RuntimeError(f"Valid checkout did not reserve and commit: {result}")
        return {
            "fault": fault, "pair": pair, "policy": policy,
            "user_confirmations": 1, "signatures": expected, "signature_verifications": expected,
            "reused_object": target == original, "id_notification_sent": False,
            "sign_ns": sum(sign_times), "verify_ns": sum(verify_times),
            "crypto_ns": sum(sign_times) + sum(verify_times), "active_ns": active - restored,
            "first_reservation_ns": reserved - restored, "reserved": result["ok"], "committed": completed,
        }
    finally:
        trial.server.httpd.server_close()


def summarize(trials):
    groups = defaultdict(list)
    matched = defaultdict(dict)
    for trial in trials:
        groups[trial["fault"], trial["policy"]].append(trial)
        matched[trial["fault"], trial["pair"]][trial["policy"]] = trial

    def stats(samples):
        q1, _, q3 = quantiles(samples, n=4, method="inclusive")
        return {"median_ms": median(samples) / 1e6, "q1_ms": q1 / 1e6, "q3_ms": q3 / 1e6}

    summary = []
    for fault in FAULTS:
        policies = {}
        pairs = [p for (kind, _), p in matched.items() if kind == fault]
        for policy in POLICIES:
            rows = groups[fault, policy]
            policies[policy] = {metric: stats([r[metric] for r in rows]) for metric in METRICS}
        paired = {}
        for metric in METRICS:
            changes = [p["EDS"][metric] - p["VA-Stable"][metric] for p in pairs]
            paired[metric] = {**stats(changes), "eds_faster_pairs": sum(x < 0 for x in changes)}
        summary.append({"fault": fault, "pairs": len(pairs), "policies": policies, "eds_minus_va": paired})
    return summary


def write_table(result):
    lines = [
        "# P07 U2 고정 입력 복구 계측", "",
        "| ID 전달 조건 | 정책 | 완료 | 복구 서명 수 | 서명 | 서명 검증 | 서명+검증 | 권한 활성화 | 첫 정상 예약 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for group in result["summary"]:
        count = group["pairs"]
        fault = "정상" if group["fault"] == "normal" else "유실 설정"
        for policy, metrics in group["policies"].items():
            medians = " | ".join(f"{metrics[key]['median_ms']:.3f}" for key in METRICS)
            lines.append(f"| {fault} | {policy} | {count}/{count} | {2 if policy == 'VA-Stable' else 1} | {medians} |")
    lines.extend(["", "시간은 밀리초 단위 중앙값이다. 초기 발급, 상점 견적 서명, 초기 CP 검증, $150 제한 적용은 계측 이전에 완료한다.",
                  "서명·검증은 복구 객체의 JWS 서명과 서명 검증 함수만 잰다. 권한 활성화는 $200 복원부터 승인 객체의 등록·재개가 반환될 때까지다.",
                  "첫 정상 예약은 같은 시작부터 결속·CP 확인 및 권한기관의 첫 정상 예약 응답까지다.",
                  "유실 설정은 새 ID 알림을 대상으로 한다. 두 정책 모두 이 복구에서는 알림을 발송하지 않아 실제 유실된 메시지는 없다.",
                  "동일 호스트의 AP2 SDK·권한기관 컴포넌트 계측이다. 원격 결제, LLM 호출, 사용자 대기 시간은 포함하지 않는다.", ""])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pairs", type=int, default=40)
    args = parser.parse_args()
    if args.pairs < 4 or args.pairs % 2:
        parser.error("--pairs requires an even number of at least four")
    args.out.mkdir(parents=True, exist_ok=False)
    source = args.source.resolve()
    sys.path.insert(0, str(source / "ap2_revision/harness"))
    registry_api = import_module("eds_registry_v2")
    gate_api = import_module("r3n_v2")
    rng = random.Random(SEED)
    schedule = []
    for fault in FAULTS:
        orders = [POLICIES] * (args.pairs // 2) + [POLICIES[::-1]] * (args.pairs // 2)
        rng.shuffle(orders)
        schedule.extend((fault, i, order) for i, order in enumerate(orders))
    rng.shuffle(schedule)
    manifest = {"seed": SEED, "pairs_per_condition": args.pairs, "schedule": schedule,
                "ap2_revision": AP2_REVISION, "authority_revision": subprocess.check_output(
                    ["git", "-c", f"safe.directory={source.as_posix()}", "-C", str(source), "rev-parse", "HEAD"],
                    text=True).strip()}
    (args.out / "schedule.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    trials = []
    for fault, pair, order in [(fault, -i-1, POLICIES) for fault in FAULTS for i in range(3)] + schedule:
        ap2 = OfficialAP2()
        quote = ap2.quote(Quote())
        for policy in order:
            result = fixed_recovery(ap2, quote, registry_api, gate_api, policy, fault, pair)
            if pair >= 0:
                trials.append(result)
    summary = summarize(trials)
    result = {"schedule": manifest, "runs": len(trials), "summary": summary, "trials": trials}
    (args.out / "results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    report = write_table(result)
    (args.out / "comparison.md").write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()

