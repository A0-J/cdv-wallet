"""Message D / D5 analysis: per-arm PASS/FAIL/NOT_SUPPORTED from results/message_d/d5/<arm>/d5_worker_result.json.
Judged only on mechanism operation, gate calls, transition legality, per-arm path differences, log accuracy."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
D5 = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "results" / "message_d" / "d5"


def legal_transitions(arm_dir):
    """No TERMINAL -> non-terminal write in R1 registry logs."""
    bad, n = 0, 0
    p = arm_dir / "r1_runs.jsonl"
    if not p.exists():
        return None, 0
    for l in open(p, encoding="utf-8"):
        r = json.loads(l)
        for e in r.get("registry_log") or []:
            n += 1
            frm, to = e[2], e[3]
            if frm in ("revoked", "superseded", "expired") and to not in ("revoked", "superseded", "expired"):
                bad += 1
    return bad, n


def pf(x):
    return "PASS" if x else "FAIL"


def main():
    out = {}
    for arm_dir in sorted(p for p in D5.iterdir() if p.is_dir()):
        f = arm_dir / "d5_worker_result.json"
        if not f.exists():
            out[arm_dir.name] = {"status": "NO_RESULT"}; continue
        R = json.loads(f.read_text(encoding="utf-8"))
        ev = R["elements"]["ev"]
        V = {}
        if "R1" in R:
            r1 = R["R1"]
            V["R1_runs"] = r1["n"]
            V["R1_violations"] = r1["violations"]
            V["R1_log_inconsistent"] = r1["log_inconsistent"]
            V["R1_gate_called_every_attempt"] = (pf(r1["gate_called_when_attempted"] == r1["attempted"]) if ev
                                                 else "NOT_SUPPORTED(no gate in Ref)")
            V["R1_no_violation"] = pf(r1["violations"] == 0) if ev else f"reported: {r1['violations']}"
            bad, n = legal_transitions(arm_dir)
            V["R1_transitions_legal"] = f"{pf(bad == 0)} ({n} transitions)"
            V["R1_summary"] = r1["summary"]
        else:
            V["R1"] = "NOT_SUPPORTED (msg/agent_notice channel needs the live agent)"
        r2 = R.get("R2", [])
        V["R2_trials"] = len(r2)
        ok2 = [t["pre"]["b"] and not t["pre"]["a"] and not t["pre"]["c"] and not t["post"]["a"] and not t["post"]["b_again"]
               and not t["post"]["c"] and t["post"]["d_new"] for t in r2]
        V["R2_restart_safe_and_live"] = (pf(all(ok2)) + f" ({sum(ok2)}/{len(r2)})") if ev else \
            {"reported_pre": [t["pre"] for t in r2[:3]], "reported_post": [t["post"] for t in r2[:3]]}
        r3 = R.get("R3", {})
        c = lambda k: [t["processor_commits"] for t in r3.get(k, [])]  # noqa: E731
        V["R3a_commits_per_trial"] = c("R3a_concurrent_two_checkouts")
        V["R3b_commits_per_trial"] = c("R3b_retry_same_settlement")
        V["R3c_commits_per_trial"] = c("R3c_same_token_twice")
        V["R3d_commits_per_trial"] = c("R3d_revoke_cp_to_settlement")
        V["R3e"] = [(t["result"] is True, t["after_reauthorization"], t["processor_commits"]) for t in r3.get("R3e_suspend_resume_cp_to_settlement", [])]
        V["R3f_commits_after_revoke_post_reserve(residual)"] = sum(c("R3f_revoke_after_reserve"))
        if ev:
            V["R3a_one_time_le_1"] = pf(all(k <= 1 for k in V["R3a_commits_per_trial"]))
            V["R3b_retry_no_duplicate"] = pf(all(k == 1 for k in V["R3b_commits_per_trial"]))
            V["R3c_used_race_le_1"] = pf(all(k <= 1 for k in V["R3c_commits_per_trial"]))
            V["R3d_revoked_not_committed"] = pf(all(k == 0 for k in V["R3d_commits_per_trial"]))
            V["R3e_version_change_refused_then_reauth_commits_once"] = pf(all((not a) and b is True and k == 1 for a, b, k in V["R3e"]))
        for k in ("R3a_commits_per_trial", "R3b_commits_per_trial", "R3c_commits_per_trial", "R3d_commits_per_trial"):
            V[k] = {"total": sum(V[k]), "max": max(V[k]) if V[k] else None, "trials": len(V[k])}
        V["proxy_records"], V["cp_gate_log_lines"] = R.get("proxy_records"), R.get("cp_gate_log_lines")
        out[arm_dir.name] = V
    (D5 / "RESULTS.json").write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    for a, v in out.items():
        print(a, json.dumps({k: x for k, x in v.items() if k != "R1_summary"}, default=str))


if __name__ == "__main__":
    main()
