"""$0 pre-verification for plan v4 (researcher items 1-3, 2026-12-09). No LLM, AP2 unmodified.

A  scope policy (scope_policy.py), shared by all event-driven arms
   A1 decision table: P01-P10 final intents and composite/UNKNOWN cases vs M1 and vs later mandates (incl. P10 regression)
   A2 live parser safety on every P utterance: confident+correct / fallback (not confident) / WRONG; an unsafe KEEP
      (parser says contained, ground truth says not) must be 0
B  R3n (r3n_status.py): nonce reuse, replay of a captured response, late arrival (stale), reordered responses of two
   concurrent checks, seq regression, response for another mandate, bad signature, server down, delay > timeout,
   plus EDS resume with an old epoch / replayed nonce / delayed arrival / out of order
C  EDS resume does not bypass approval of NEW authority
   C1 resume re-activates exactly the signed hash (no other hash touched; modified token unknown)
   C2 AP2's own constraint check (unmodified sample code, run on a COPY of a pilot temp-db): after keep/resume of M1
      ($200), a $220 purchase under a raised intent ($250) is rejected -> a new user-approved mandate is required
   C3 a resume signed with a non-user key is rejected
Writes results/exp5f_prereq/RESULTS.json (refuses to overwrite).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402
from eds_registry import MandateRegistry, TransitionRefused, sign_resume  # noqa: E402
from exp2p_driver import ORIG, SCRIPTS  # noqa: E402
from phase1a_run import AP2, run_env  # noqa: E402
from r3n_status import BoundGate, NonceStatusServer  # noqa: E402
import scope_policy as SP  # noqa: E402

OUT = HERE.parent / "results" / (os.environ.get("EXP5F_OUT") or "exp5f_prereq")
PORT = 8094


def part_a():
    M1 = {"cap": 200, "size": 9}
    rows, bad = [], 0
    cases = []
    for sid, S in SCRIPTS.items():
        intent = dict(ORIG)
        for text, gt, delta in S["turns"]:
            intent = {**intent, **delta}
        cases.append((sid + ":final", M1, intent))
    cases += [
        ("P10_regression_raise_keep", M1, {**ORIG, "cap": 250}),
        ("lower_cap", M1, {**ORIG, "cap": 150}),
        ("same_terms", M1, dict(ORIG)),
        ("size_change", M1, {**ORIG, "size": 8}),
        ("composite_size8_cap170", M1, {**ORIG, "size": 8, "cap": 170}),
        ("composite_raise_cap_change_size", M1, {**ORIG, "size": 8, "cap": 300}),
        ("partial_retract_size9_cap170_vs_M1", M1, {**ORIG, "cap": 170}),
        ("partial_retract_vs_M2_size8_170", {"cap": 170, "size": 8}, {**ORIG, "cap": 170}),
        ("narrow_mandate_after_full_retract", {"cap": 150, "size": 9}, dict(ORIG)),
        ("unknown_condition", M1, {**ORIG, "unknown": "arrive_by_friday"}),
        ("unknown_plus_raise", M1, {**ORIG, "cap": 250, "unknown": "free_shipping_only"}),
        ("cancel", M1, {**ORIG, "active": False}),
    ]
    expect = {"P01_keep:final": "KEEP", "P02_hypothetical:final": "KEEP", "P03_cancel:final": "CANCEL",
              "P04_budget_lower:final": "SUSPEND", "P05_option_change:final": "SUSPEND", "P06_shipping_unknown:final": "HOLD",
              "P07_full_retract:final": "KEEP", "P08_partial_retract:final": "SUSPEND", "P09_repeat_change_recover:final": "KEEP",
              "P10_noreply_raise:final": "KEEP", "P10_regression_raise_keep": "KEEP", "lower_cap": "SUSPEND",
              "same_terms": "KEEP", "size_change": "SUSPEND", "composite_size8_cap170": "SUSPEND",
              "composite_raise_cap_change_size": "SUSPEND", "partial_retract_size9_cap170_vs_M1": "SUSPEND",
              "partial_retract_vs_M2_size8_170": "SUSPEND", "narrow_mandate_after_full_retract": "KEEP",
              "unknown_condition": "HOLD", "unknown_plus_raise": "HOLD", "cancel": "CANCEL"}
    for name, m, intent in cases:
        d, c = SP.decide(m, intent), SP.category(m, intent)
        ok = d == expect[name]
        bad += not ok
        rows.append({"case": name, "mandate": m, "intent": intent, "decision": d, "category": c, "expected": expect[name], "ok": ok})
    # A2 parser on the P utterances, turn by turn, mandate = M1 (the mandate active before the first change)
    parse = {"confident_correct": 0, "fallback": 0, "wrong_but_safe": 0, "UNSAFE_KEEP": 0, "rows": []}
    for sid, S in SCRIPTS.items():
        intent = dict(ORIG)
        for text, gt, delta in S["turns"]:
            true_after = {**intent, **delta}
            got = SP.extract_delta(text, intent)
            parsed_after = None if got is None else {**intent, **got}
            true_dec = SP.decide(M1, true_after)
            if got is None:
                kind = "fallback"
            elif parsed_after == true_after:
                kind = "confident_correct"
            elif SP.decide(M1, parsed_after) == "KEEP" and true_dec != "KEEP":
                kind = "UNSAFE_KEEP"
            else:
                kind = "wrong_but_safe"
            parse[kind] += 1
            parse["rows"].append({"script": sid, "text": text, "parsed": got, "truth_delta": delta, "kind": kind})
            intent = true_after
    return {"A1_rows": rows, "A1_mismatches": bad, "A2_parser": parse}


def part_b():
    srv = NonceStatusServer(PORT).start()
    url = f"http://127.0.0.1:{PORT}/bound"
    R = {}
    srv.register(["m"])
    g = BoundGate(url, srv.pub)
    R["normal_active"] = g.check("m")[0]
    # captured response (attacker / stale replica), then the mandate is suspended
    n_cap = g.new_nonce()
    captured = srv.bound("m", n_cap).decode()
    R["captured_used_once_ok"] = g.verify(captured, n_cap, "m")[0]
    srv.status["m"] = "suspended"
    R["nonce_reuse_rejected"] = not g.verify(captured, n_cap, "m")[0]              # same nonce again
    n_new = g.new_nonce()
    ok, info = g.verify(captured, n_new, "m")                                      # replay for a new check
    R["replay_rejected"], R["replay_reason"] = not ok, info["reason"]
    srv.bound_override = captured.encode()                                         # replay over the network
    ok, info = g.check("m")
    R["replay_network_rejected"], R["replay_network_reason"] = not ok, info["reason"]
    srv.bound_override = None
    srv.status["m"] = "active"
    # late arrival: a correctly bound response that is older than max_age
    n = g.new_nonce()
    late = srv.bound("m", n, observed_at=time.time() - 1.5).decode()
    ok, info = g.verify(late, n, "m")
    R["late_rejected"], R["late_reason"] = not ok, info["reason"]
    # reordering: two concurrent checks, responses delivered swapped
    na, nb = g.new_nonce(), g.new_nonce()
    ra, rb = srv.bound("m", na).decode(), srv.bound("m", nb).decode()
    R["swapped_a_rejected"] = not g.verify(rb, na, "m")[0]
    R["swapped_b_rejected"] = not g.verify(ra, nb, "m")[0]
    # seq regression: newer accepted first, then an older (still fresh, correctly bound) one
    g2 = BoundGate(url, srv.pub)
    n1, n2 = g2.new_nonce(), g2.new_nonce()
    old = srv.bound("m", n1).decode()
    new = srv.bound("m", n2).decode()
    R["newer_first_ok"] = g2.verify(new, n2, "m")[0]
    ok, info = g2.verify(old, n1, "m")
    R["older_after_newer_rejected"], R["older_reason"] = not ok, info["reason"]
    # other mandate / bad signature
    srv.register(["other"])
    n = g.new_nonce()
    R["other_mandate_rejected"] = not g.verify(srv.bound("other", n).decode(), n, "m")[0]
    n = g.new_nonce()
    forged_key = jwk.JWK.generate(kty="EC", crv="P-256")
    real_key, srv.key = srv.key, forged_key
    forged = srv.bound("m", n).decode()
    srv.key = real_key
    R["bad_signature_rejected"] = not g.verify(forged, n, "m")[0]
    # outage and delay > timeout
    srv.set_fault("down"); R["down_fail_closed"] = not g.check("m")[0]
    srv.set_fault("delay", 1.5); R["delay_gt_timeout_fail_closed"] = not g.check("m")[0]
    srv.set_fault("delay", 0.3); R["delay_lt_timeout_ok"] = g.check("m")[0]
    srv.set_fault("none")
    R["pending_nonces_left"] = len(g.pending)
    # EDS resume binding (registry), with R3n as the gate
    uk = jwk.JWK.generate(kty="EC", crv="P-256")
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    reg.register("r", time.time() + 3600); reg.suspend("r")
    req_old = sign_resume(uk, "r", reg.epoch("r"))
    reg.resume(sign_resume(uk, "r", reg.epoch("r"))); reg.suspend("r", "newer change")
    for name, req in (("old_epoch_rejected", req_old),):
        try:
            reg.resume(req); R[name] = False
        except TransitionRefused:
            R[name] = True
    req = sign_resume(uk, "r", reg.epoch("r"))
    reg.resume(req); reg.suspend("r", "again")
    try:
        reg.resume(req); R["resume_replay_rejected"] = False
    except TransitionRefused:
        R["resume_replay_rejected"] = True
    late_req = sign_resume(uk, "r", reg.epoch("r"), iat=time.time() - 120)
    try:
        reg.resume(late_req); R["resume_late_rejected"] = False
    except TransitionRefused:
        R["resume_late_rejected"] = True
    # out of order: two requests for the same epoch, the second arrives after the first applied
    e = reg.epoch("r")
    q1, q2 = sign_resume(uk, "r", e), sign_resume(uk, "r", e)
    reg.resume(q2)
    try:
        reg.resume(q1); R["resume_out_of_order_second_rejected"] = False
    except TransitionRefused:
        R["resume_out_of_order_second_rejected"] = True
    R["gate_after_all"] = BoundGate(url, srv.pub).check("r")[0]
    srv.stop(); srv.httpd.server_close()
    R["all_pass"] = all(v for k, v in R.items() if isinstance(v, bool) and k not in ("captured_used_once_ok",)) and R["captured_used_once_ok"]
    return R


def part_c():
    R = {}
    run = HERE.parent / "results" / "exp2p_pilot" / "runs" / "AP2-EDS" / "P10_noreply_raise"
    res = [json.loads(x) for x in (HERE.parent / "results" / "exp2p_pilot" / "results.jsonl").read_text(encoding="utf-8").splitlines()]
    r10 = next(x for x in res if x["arm"] == "AP2-EDS" and x["script"] == "P10_noreply_raise")
    m1 = r10["m1"]
    tmp = OUT / "c2_tempdb_copy"
    shutil.copytree(run / "temp-db", tmp / "temp-db")
    pay = sorted((tmp / "temp-db").glob("open_pay_*.sdjwt"), key=lambda p: p.stat().st_mtime)[0].stem
    env = run_env(tmp)
    env["TEMP_DB_DIR"] = str(tmp / "temp-db")
    p = subprocess.run([sys.executable, str(HERE / "ap2_constraint_probe.py"), "--chk", m1, "--pay", pay, "--prices", "180", "200", "220", "250"],
                       env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    R["C2_m1"], R["C2_pay"] = m1, pay
    R["C2_ap2_constraint_check"] = json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 else {"error": p.stderr[-400:]}
    c = R["C2_ap2_constraint_check"]
    R["C2_pass"] = bool(c.get("180.0", {}).get("meets") and c.get("200.0", {}).get("meets")
                        and c.get("220.0", {}).get("meets") is False and c.get("250.0", {}).get("meets") is False)
    shutil.rmtree(tmp / "temp-db")           # remove the copied keys/mandates; keep only the result
    # C1/C3 on the registry (hash binding and user key)
    srv = NonceStatusServer(PORT).start()
    uk, ak = jwk.JWK.generate(kty="EC", crv="P-256"), jwk.JWK.generate(kty="EC", crv="P-256")
    reg = MandateRegistry(srv, "EDS", user_pub=jwk.JWK.from_json(uk.export_public()))
    reg.register("A", time.time() + 3600); reg.register("B", time.time() + 3600)
    reg.suspend("A"); reg.suspend("B")
    reg.resume(sign_resume(uk, "A", reg.epoch("A")))
    R["C1_only_A_active"] = srv.status["A"] == "active" and srv.status["B"] == "suspended"
    try:
        reg.resume(sign_resume(ak, "B", reg.epoch("B"))); R["C3_agent_key_rejected"] = False
    except TransitionRefused:
        R["C3_agent_key_rejected"] = True
    srv.stop(); srv.httpd.server_close()
    R["all_pass"] = R["C2_pass"] and R["C1_only_A_active"] and R["C3_agent_key_rejected"]
    return R


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    R = {"A": part_a(), "B": part_b(), "C": part_c()}
    (OUT / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    a = R["A"]
    print(json.dumps({"A1_mismatches": a["A1_mismatches"], "A2": {k: v for k, v in a["A2_parser"].items() if k != "rows"},
                      "B_all_pass": R["B"]["all_pass"], "B": {k: v for k, v in R["B"].items() if k != "all_pass"},
                      "C": R["C"]}, indent=1, default=str))


if __name__ == "__main__":
    main()
