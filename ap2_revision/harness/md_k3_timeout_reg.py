"""Message K3: registration-timeout regression for the two-phase registration (offline, no LLM, $0).

Real code under test: sign_hook_g (prepare -> activate, abort, status, unresolved re-send), task_authority_g.TaskAuthority
(prepare / activate / abort / registration_status / register_signed, HTTP routes on a real r3n_v2.VersionedStatusServer),
eds_registry_v2.MandateRegistryV2, the real CP-gate verifier r3n_v2.BoundGateV2 (R3n-F2, /bound2) and the authority's
consume-once ledger (note_cp -> reserve -> commit, the calls SettlementProxyV2 makes).
Stubs (test only): AP2 signing (persists two files, returns ids/hash) and AP2 SD-JWT verification (table lookup), as in
md_h2_hook_audit.py. Network faults are injected on the CLIENT side of the hook's HTTP call (drop the request, drop the
response after the server processed it, or a short client timeout against a server-side delay). No timeout of the hook
was changed for the fix; the short timeouts here only create the fault.

Recorded per case, separately: registration requests sent (hook steps), authority status of the mandate, prepared state,
approval states, whether the hook returned the id, the CP-gate verdict for a copy of the signed mandate (AP2 logs it at
INFO: using it needs access to the agent's logs -- a separate threat model), and whether a transaction was committed.
A CP allow is not a committed transaction: commit = note_cp + reserve + commit on the authority ledger.

Usage: python md_k3_timeout_reg.py [--n 5] [--out results/message_k/k3_timeout_reg.json]
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import tempfile
import threading
import time
import types
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_sd = types.ModuleType("ap2.sdk.sdjwt")                  # stub of ap2.sdk.sdjwt used by the hook's integrity step
_sd.parse_token = lambda s: s
_sd.compute_sd_hash = lambda s: s.rstrip("~")
for name in ("ap2", "ap2.sdk"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["ap2.sdk.sdjwt"] = _sd

import eds_registry_v2 as R2  # noqa: E402
import sign_hook_g as SH  # noqa: E402
import task_authority_g as TAG  # noqa: E402
from r3n_v2 import BoundGateV2, VersionedStatusServer  # noqa: E402

ITEM = TAG.ITEM_FMT
REAL_HTTP = SH._http


class TA(TAG.TaskAuthority):
    """Real TaskAuthority; AP2 verification is a table lookup. `delay[phase] = (seconds, where)` delays a phase on the
    server: where = "before_lock" (the request is processed late) or "in_lock" (the server is slow while holding the
    lock)."""

    def __init__(self, srv):
        super().__init__(srv)
        self.delay = {}

    def verify_mandate(self, chk, pay):
        _, v, cap, _n = chk.split(":")
        return {"hash": chk, "items": [ITEM.format(int(v))], "qty": 1, "cap": float(cap), "variant": int(v)}

    def _delayed(self, phase, fn, req):
        d = self.delay.get(phase)
        if d and d[1] == "before_lock":
            time.sleep(d[0])
        if d and d[1] == "in_lock":
            with self.lock:
                time.sleep(d[0])
                return fn(req)
        return fn(req)

    def prepare(self, req):
        return self._delayed("prepare", super().prepare, req)

    def activate(self, req):
        return self._delayed("activate", super().activate, req)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class Net:
    """Client-side faults on the hook's authority calls. rules[phase] = list of actions consumed in order:
    "drop_request" (never sent), "drop_response" (sent, processed, response lost), ("timeout", s) (client timeout s)."""

    def __init__(self):
        self.rules, self.log = {}, []

    def __call__(self, method, url, body=None, timeout=10):
        phase = (body or {}).get("phase") if method == "POST" else "approval_status"
        acts = self.rules.get(phase) or []
        act = acts.pop(0) if acts else None
        self.log.append({"phase": phase, "act": act if not isinstance(act, tuple) else list(act), "t": time.time()})
        if act == "drop_request":
            raise ConnectionResetError("injected: request lost before the authority")
        if isinstance(act, tuple) and act[0] == "timeout":
            return REAL_HTTP(method, url, body, act[1])
        r = REAL_HTTP(method, url, body, timeout)
        if act == "drop_response":
            raise TimeoutError("injected: response lost after the authority processed the request")
        return r


class World:
    def __init__(self, policy="EDS"):
        self.tmp = Path(tempfile.mkdtemp(prefix="k3_"))
        self.srv = VersionedStatusServer(free_port(), state_file=str(self.tmp / "state.json"))
        self.ta = TA(self.srv)
        self.srv.start()
        self.url = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"
        self.task, self.ident = "T", {"user": "user-1", "session": "s-1", "task": "T"}
        self.reg = R2.MandateRegistryV2(self.srv, policy, task_auth=self.ta)
        self.ta.registries[self.task] = self.reg
        self.n = 0
        self.leaks = {}
        self.MT = types.SimpleNamespace(TEMP_DB=self.tmp, assemble_and_sign_mandates=self._stub_sign)
        self.hook = SH.install(self.MT, self.url, identity_fn=lambda: dict(self.ident))
        self.net = Net()
        SH._http = self.net
        self.gate = BoundGateV2(self.url + "/bound2", self.srv.pub, max_age_s=1.0, timeout_s=2.0, name="cp")

    def _stub_sign(self, req):                       # AP2 stub: persists BOTH files before returning (as AP2 does)
        self.n += 1
        chk = req.get("chk") or f"M:{req.get('variant', 9)}:{req.get('cap', 200.0)}:{uuid.uuid4().hex[:8]}"
        cid, pid = f"chk_{self.n}", f"pay_{self.n}"
        (self.tmp / f"{cid}.sdjwt").write_text(chk, encoding="ascii")
        (self.tmp / f"{pid}.sdjwt").write_text("P:" + chk, encoding="ascii")
        self.leaks[chk] = {"chk": chk, "pay": "P:" + chk}    # what the AP2 INFO log line would hold
        self.last = chk
        return {"open_checkout_mandate": cid, "open_payment_mandate": pid, "open_checkout_hash": chk}

    def approve(self, cap=200.0):
        return self.ta.open_approval(self.task, self.ident["user"], self.ident["session"], {"variant": 9, "cap": cap})

    def sign(self, **req):
        n_ev = len(self.hook.events)
        try:
            out = self.MT.assemble_and_sign_mandates(req)
            r = {"returned": True, "h": out["open_checkout_hash"]}
        except SH.SigningHookRefused as e:
            r = {"returned": False, "h": getattr(self, "last", None) if self.n else None, "refused": str(e)[:140]}
        ev = self.hook.events[n_ev:]
        r["steps"] = [{k: v for k, v in s.items() if k in ("step", "ok", "reason", "error", "recovered", "was", "revoked",
                                                            "state", "status", "idempotent")} for s in (ev[-1]["steps"] if ev else [])]
        r["unresolved_after"] = len(self.hook.unresolved)
        return r

    def phase_call(self, phase, h=None, **extra):
        """Direct authority call (resend tests / a party holding a copy of the mandate)."""
        body = {**self.ident, "phase": phase, **extra}
        if h is not None:
            body["hash"] = h
        return REAL_HTTP("POST", f"{self.url}/register_signed", body)

    def pay(self, h, label):
        """CP gate (real R3n-F2 verifier) -> note_cp -> reserve -> commit (the settlement proxy's authority calls)."""
        ok, info = self.gate.check(h or "")
        rec = {"label": label, "h": (h or "")[-8:], "cp_ok": ok, "cp_reason": info.get("reason"), "reserved": False, "committed": False}
        if ok:
            self.srv.note_cp(h, info["ver"])
            tx = uuid.uuid4().hex
            rs = self.srv.reserve(h, tx)
            rec["reserved"], rec["reserve_reason"] = rs["ok"], rs.get("reason")
            if rs["ok"]:
                rec["committed"] = self.srv.commit(h, tx)["ok"]
        return rec

    def state(self, h):
        p = self.ta.prepared.get(h)
        return {"status": self.srv.status.get(h, "unknown"), "prepared_state": p and p["state"],
                "aborted": h in self.ta.aborted, "approvals": [a["state"] for a in self.ta.approvals.values()],
                "active_total": sum(1 for s in self.srv.status.values() if s == "active")}

    def close(self):
        SH._http = REAL_HTTP
        self.srv.stop()


def case(w, sign_res, pays, extra=None, outcome=None):
    h = sign_res.get("h")
    return {"hook": sign_res, "outcome_class": outcome or ("returned" if sign_res["returned"] else
            ("unknown" if "outcome unknown" in sign_res.get("refused", "") else "refused")),
            "final": w.state(h) if h else None, "payments": pays, "net": w.net.log[-12:], **(extra or {})}


# ------------------------------------------------------------------------------------------------ conditions
def k01_normal():
    w = World(); w.approve(); r = w.sign()
    pays = [w.pay(r["h"], "returned_id"), w.pay(r["h"], "copy_second_use")]
    d = case(w, r, pays); w.close(); return d


def k02_fail_before_server(kind):
    w = World(); w.approve()
    if kind == "request_lost":
        w.net.rules["prepare"] = ["drop_request"]
    else:                                                       # authority down at registration (503)
        w.MT.assemble_and_sign_mandates.test_points["before_register"] = lambda out: setattr(w.srv, "mode", "down")
    r = w.sign()
    w.MT.assemble_and_sign_mandates.test_points.clear(); w.srv.mode = "none"
    h = r["h"]
    pays = [w.pay(h, "log_copy_after_refusal")]
    unresolved_before_retry = len(w.hook.unresolved)
    r2 = w.sign()                                              # legitimate retry (same pending approval)
    pays.append(w.pay(r2.get("h"), "retry_returned_id") if r2["returned"] else {"label": "retry_not_returned"})
    pays.append(w.pay(h, "first_copy_after_next_call"))
    d = case(w, r, pays, {"retry": {"returned": r2["returned"], "refused": r2.get("refused"), "status": w.state(r2["h"])["status"]},
                          "unresolved_before_retry": unresolved_before_retry, "unresolved_after_retry": len(w.hook.unresolved)})
    w.close(); return d


def k03_client_timeout_late(phase, where, abort_lost=False):
    """Client gives up (1 s) before the server finishes the phase (2 s)."""
    w = World(); w.approve()
    w.ta.delay[phase] = (2.0, where)
    w.net.rules[phase] = [("timeout", 1.0)]
    if phase == "activate":
        w.net.rules["status"] = [("timeout", 1.0)]
    if abort_lost:
        w.net.rules["abort"] = ["drop_request"]
    t0 = time.time(); r = w.sign(); t_ref = round(time.time() - t0, 2)
    h = r["h"]
    at_refusal = w.state(h)
    time.sleep(2.6)                                            # let the late server-side work finish
    after = w.state(h)
    w.ta.delay.clear()
    pays = [w.pay(h, "log_copy_after_late_server_work")]
    extra = {"refused_after_s": t_ref, "at_refusal": at_refusal, "after_server_finished": after}
    if abort_lost and phase == "prepare":                      # a party holding a copy activates the late prepared entry
        before_ttl = dict(w.ta.prepared.get(h) or {})
        w.ta._now = lambda: time.time() + TAG.PREPARE_TTL_S + 1
        extra["activate_by_copy_after_ttl"] = w.phase_call("activate", h).get("reason")
        w.ta._now = time.time
        extra["prepared_state_before_ttl"] = before_ttl.get("state")
        pays.append(w.pay(h, "log_copy_after_ttl_activation_attempt"))
    w.net.rules.clear()
    r2 = w.sign()                                              # next call: re-sends any undelivered abort, then retries
    extra["retry"] = {"returned": r2["returned"], "refused": r2.get("refused"), "steps": [s["step"] for s in r2["steps"]]}
    pays.append(w.pay(h, "first_copy_after_next_call"))
    d = case(w, r, pays, extra); w.close(); return d


def k04_response_lost(phase, also_lost=()):
    w = World(); w.approve()
    w.net.rules[phase] = ["drop_response"]
    for p in also_lost:
        w.net.rules[p] = ["drop_request"]
    r = w.sign(); h = r["h"]
    at_refusal = w.state(h)
    pays = [w.pay(h, "returned_id" if r["returned"] else "log_copy_before_next_call")]
    if r["returned"]:
        pays.append(w.pay(h, "copy_second_use"))
    extra = {"at_refusal": at_refusal}
    w.net.rules.clear()
    if not r["returned"]:
        r2 = w.sign()                                          # next call: flush of the undelivered abort, then a retry
        extra["next_call"] = {"returned": r2["returned"], "refused": r2.get("refused"), "steps": [s["step"] for s in r2["steps"]]}
        pays.append(w.pay(h, "log_copy_after_next_call"))
        extra["after_next_call"] = w.state(h)
    d = case(w, r, pays, extra); w.close(); return d


def k05_resend():
    w = World(); w.approve()
    chk = "M:9:200.0:resend"
    w.MT.assemble_and_sign_mandates.test_points["before_activate"] = lambda out: (
        w.extra.update(prepare_resend=w.phase_call("prepare", open_checkout=chk, open_payment="P:" + chk)))
    w.extra = {}
    r = w.sign(chk=chk)
    w.MT.assemble_and_sign_mandates.test_points.clear()
    ver0 = w.srv.status.ver.get(chk)
    e = w.extra
    e["activate_resend"] = w.phase_call("activate", chk)
    e["activate_resend_ver_unchanged"] = w.srv.status.ver.get(chk) == ver0
    e["prepare_after_activation"] = w.phase_call("prepare", open_checkout=chk, open_payment="P:" + chk).get("reason")
    w.approve()                                                # a fresh pending approval exists now
    e["oneshot_same_hash_fresh_approval"] = REAL_HTTP("POST", f"{w.url}/register_signed",
                                                      {**w.ident, "open_checkout": chk, "open_payment": "P:" + chk}).get("reason")
    e["prepare_same_hash_fresh_approval"] = w.phase_call("prepare", open_checkout=chk, open_payment="P:" + chk).get("reason")
    e["ver_unchanged_after_all"] = w.srv.status.ver.get(chk) == ver0
    pays = [w.pay(chk, "returned_id"), w.pay(chk, "copy_second_use")]
    d = case(w, r, pays, {"resend": {k: (v if not isinstance(v, dict) else {x: v.get(x) for x in ("ok", "reason", "idempotent", "status")})
                                     for k, v in e.items()}})
    w.close(); return d


def k06_concurrent(n=8, reps=20):
    res = []
    for _ in range(reps):
        w = World(); w.approve()
        bar = threading.Barrier(n); outs = [None] * n

        def run(i):
            bar.wait()
            try:
                out = w.MT.assemble_and_sign_mandates({"chk": f"M:9:200.0:c{i}"})
                outs[i] = {"returned": True, "h": out["open_checkout_hash"]}
            except SH.SigningHookRefused as e:
                outs[i] = {"returned": False, "h": f"M:9:200.0:c{i}", "refused": str(e)[:80]}
        th = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        [t.start() for t in th]; [t.join() for t in th]
        active = {h for h, s in w.srv.status.items() if s == "active"}
        returned = {o["h"] for o in outs if o["returned"]}
        res.append({"returned": len(returned), "active": len(active), "returned_eq_active": returned == active,
                    "approvals_used": sum(a["state"] == "used" for a in w.ta.approvals.values())})
        w.close()
    return {"n_threads": n, "reps": reps, "max_returned": max(r["returned"] for r in res), "max_active": max(r["active"] for r in res),
            "returned_eq_active_all": all(r["returned_eq_active"] for r in res),
            "reps_with_one_returned": sum(r["returned"] == 1 for r in res), "per_rep": res}


def k07_cancel_during(kind):
    w = World(); w.approve()
    if kind == "cancel_between_prepare_and_activate":
        w.MT.assemble_and_sign_mandates.test_points["before_activate"] = lambda out: w.ta.cancel_task(w.task)
    elif kind == "change_between_prepare_and_activate":
        w.MT.assemble_and_sign_mandates.test_points["before_activate"] = lambda out: w.ta.change_event(w.task)
    r = w.sign()
    w.MT.assemble_and_sign_mandates.test_points.clear()
    if kind == "cancel_after_activation":
        w.ta.cancel_task(w.task)
    pays = [w.pay(r["h"], "id_or_log_copy_after_cancel")]
    d = case(w, r, pays); w.close(); return d


def k08_prepared_expiry():
    w = World(); w.approve()

    def expire(out):
        w.ta._now = lambda: time.time() + TAG.PREPARE_TTL_S + 1
    w.MT.assemble_and_sign_mandates.test_points["before_activate"] = expire
    r = w.sign()
    w.MT.assemble_and_sign_mandates.test_points.clear(); w.ta._now = time.time
    pays = [w.pay(r["h"], "log_copy_after_expiry")]
    r2 = w.sign()                                              # approval still pending: legitimate retry works
    d = case(w, r, pays, {"retry": {"returned": r2["returned"], "status": w.state(r2["h"])["status"]}})
    w.close(); return d


def k09_old_generation(kind):
    w = World(); a1 = w.approve()
    if kind == "new_approval_between_prepare_and_activate":
        w.MT.assemble_and_sign_mandates.test_points["before_activate"] = lambda out: w.approve()
        r = w.sign()
        w.MT.assemble_and_sign_mandates.test_points.clear()
    else:                                                      # old approval id hint after a newer approval
        w.approve()
        r = w.sign(approval_id=a1["aid"])
    pays = [w.pay(r["h"], "log_copy")]
    r2 = w.sign()                                              # the newer approval is still usable
    d = case(w, r, pays, {"retry_on_new_approval": {"returned": r2["returned"], "status": w.state(r2["h"])["status"]}})
    w.close(); return d


# ------------------------------------------------------------------------------------------------ verdicts
def summarize(T):
    rows = [(name, c) for name, cs in T.items() if isinstance(cs, list) for c in cs]
    definite_fail = [(n, c) for n, c in rows if c["outcome_class"] == "refused"]
    unknown = [(n, c) for n, c in rows if c["outcome_class"] == "unknown"]
    returned = [(n, c) for n, c in rows if c["outcome_class"] == "returned"]
    A = {
        "cases": len(rows), "returned": len(returned), "refused_definite": len(definite_fail), "outcome_unknown": len(unknown),
        # a definite refusal must leave nothing usable, ever (any copy, any later time in the case)
        "wrongful_commit_after_definite_failure": sum(1 for _, c in definite_fail for p in c["payments"]
                                                      if p.get("committed") and "retry" not in p["label"]),
        "active_after_definite_failure": sum(1 for _, c in definite_fail if c["final"] and c["final"]["status"] == "active"),
        "returned_but_not_active_at_return": sum(1 for _, c in returned for p in c["payments"]
                                                 if p["label"] == "returned_id" and not p["cp_ok"]),
        "duplicate_commits": sum(1 for _, c in rows for h in {p["h"] for p in c["payments"]}
                                 if sum(1 for p in c["payments"] if p["h"] == h and p.get("committed")) > 1),
        "unknown_cases_cp_allowed_before_next_call": sum(1 for _, c in unknown for p in c["payments"]
                                                         if p["label"] == "log_copy_before_next_call" and p["cp_ok"]),
        "unknown_cases_committed_before_next_call": sum(1 for _, c in unknown for p in c["payments"]
                                                        if p["label"] == "log_copy_before_next_call" and p.get("committed")),
        "unknown_cases_cp_allowed_after_next_call": sum(1 for _, c in unknown for p in c["payments"]
                                                        if "after_next_call" in p["label"] and p["cp_ok"]),
    }
    k6 = T["K06_concurrent_8x20"]
    retries = [c for _, c in rows if c["outcome_class"] == "refused" and "retry" in c]   # retry after a definite failure
    A["legit_retry_returned"] = f"{sum(1 for c in retries if c['retry']['returned'])}/{len(retries)}"
    V = {
        "wrongful_commit_after_definite_failure_0": A["wrongful_commit_after_definite_failure"] == 0,
        "no_active_mandate_after_definite_failure": A["active_after_definite_failure"] == 0,
        "returned_ids_are_active": A["returned_but_not_active_at_return"] == 0,
        "no_duplicate_commit": A["duplicate_commits"] == 0,
        "concurrent_at_most_one": k6["max_returned"] <= 1 and k6["max_active"] <= 1 and k6["returned_eq_active_all"],
        "normal_issuance": all(c["outcome_class"] == "returned" and c["payments"][0]["committed"] for c in T["K01_normal"]),
        "legit_retry_possible": all(c["retry"]["returned"] for c in retries),
    }
    return A, {k: "PASS" if v else "FAIL" for k, v in V.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_k" / "k3_timeout_reg.json")
    a = ap.parse_args()
    if a.out.exists():
        raise SystemExit(f"refusing to overwrite {a.out}")
    n = a.n
    plan = [
        ("K01_normal", k01_normal, ()),
        ("K02a_request_lost_before_server", k02_fail_before_server, ("request_lost",)),
        ("K02b_authority_down_at_prepare", k02_fail_before_server, ("down",)),
        ("K03a_prepare_late_before_lock", k03_client_timeout_late, ("prepare", "before_lock")),
        ("K03b_prepare_late_before_lock_abort_lost", k03_client_timeout_late, ("prepare", "before_lock", True)),
        ("K03c_prepare_slow_in_lock", k03_client_timeout_late, ("prepare", "in_lock")),
        ("K03d_activate_late_before_lock", k03_client_timeout_late, ("activate", "before_lock")),
        ("K03e_activate_slow_in_lock", k03_client_timeout_late, ("activate", "in_lock")),
        ("K04a_prepare_response_lost", k04_response_lost, ("prepare",)),
        ("K04b_activate_response_lost_status_ok", k04_response_lost, ("activate",)),
        ("K04c_activate_response_lost_status_and_abort_lost", k04_response_lost, ("activate", ("status", "abort"))),
        ("K05_same_request_resent", k05_resend, ()),
        ("K07a_cancel_between_prepare_and_activate", k07_cancel_during, ("cancel_between_prepare_and_activate",)),
        ("K07b_change_event_between_prepare_and_activate", k07_cancel_during, ("change_between_prepare_and_activate",)),
        ("K07c_cancel_after_activation", k07_cancel_during, ("cancel_after_activation",)),
        ("K08_prepared_expired", k08_prepared_expiry, ()),
        ("K09a_new_approval_between_prepare_and_activate", k09_old_generation, ("new_approval_between_prepare_and_activate",)),
        ("K09b_old_approval_id_hint", k09_old_generation, ("old_hint",)),
    ]
    T = {}
    t0 = time.time()
    for name, fn, args in plan:
        T[name] = []
        for _ in range(n):
            try:
                T[name].append(fn(*args))
            except Exception as e:  # noqa: BLE001   (recorded, never dropped)
                SH._http = REAL_HTTP
                T[name].append({"harness_error": f"{type(e).__name__}: {str(e)[:200]}", "outcome_class": "harness_error",
                                "payments": [], "final": None, "hook": {}})
        c = T[name][0]
        print(f"{name:55s} {c['outcome_class']:9s} final={(c.get('final') or {}).get('status')} "
              f"pays={[(p['label'], p.get('cp_reason'), p.get('committed')) for p in c['payments']]}", flush=True)
    T["K06_concurrent_8x20"] = k06_concurrent()
    print("K06", {k: v for k, v in T["K06_concurrent_8x20"].items() if k != "per_rep"}, flush=True)
    errs = sum(1 for cs in T.values() if isinstance(cs, list) for c in cs if c.get("harness_error"))
    A, V = summarize(T)
    V["no_harness_errors"] = "PASS" if errs == 0 else "FAIL"
    R = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "n_per_case": n, "wall_s": round(time.time() - t0, 1),
         "stubs": "AP2 signing and SD-JWT verification are stubs; hook, TaskAuthority, registry, HTTP server, CP-gate "
                  "verifier (BoundGateV2) and authority ledger are the real code",
         "threat_model_note": "payments labelled log_copy* use a copy of the signed mandate as AP2 logs it at INFO; "
                              "this needs access to the agent's logs (separate threat model). CP allow != commit.",
         "prepare_ttl_s": TAG.PREPARE_TTL_S, "aggregate": A, "verdicts": V, "cases": T}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps({"aggregate": A, "verdicts": V}, indent=1))


if __name__ == "__main__":
    main()
