"""Message H2-1: offline ($0) control-flow audit of the signing hook (sign_hook_g) + TaskAuthority registration.

Real code under test: sign_hook_g.install / wrapped, task_authority_g.TaskAuthority (HTTP routes on a real
r3n_v2.VersionedStatusServer), eds_registry_v2.MandateRegistryV2. Stubs (test only, labelled in the output):
  - AP2 signing (`assemble_and_sign_mandates`) is replaced by a stub that persists two files and returns ids/hash,
  - AP2 SD-JWT parsing/verification (ap2.sdk.sdjwt, TaskAuthority.verify_mandate) is replaced by a table lookup.
The AP2 parts themselves were exercised with real AP2 in G4 (REG-01..12); this script covers the conditions G4 did
not: client-side registration TIMEOUT (server finishes after the client gave up) and CONCURRENT signing calls on one
approval, and repeats normal / refused / down / duplicate / post-registration cancel on the same harness.
No LLM, no network beyond 127.0.0.1, no change to any pinned file.  Output: results/message_h2/hook_audit.json
"""
from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# --- stub of ap2.sdk.sdjwt used by the hook's integrity step (test only) ---------------------------------------
_sd = types.ModuleType("ap2.sdk.sdjwt")
_sd.parse_token = lambda s: s
_sd.compute_sd_hash = lambda s: s.rstrip("~")
for name in ("ap2", "ap2.sdk"):
    sys.modules.setdefault(name, types.ModuleType(name))
sys.modules["ap2.sdk.sdjwt"] = _sd

import eds_registry_v2 as R2  # noqa: E402
import sign_hook_g as SH  # noqa: E402
import task_authority_g as TAG  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402

ITEM = TAG.ITEM_FMT
OUT = HERE.parent / "results" / "message_h2" / "hook_audit.json"


class TA(TAG.TaskAuthority):
    """Real TaskAuthority; only AP2 signature verification is a table lookup. `reg_delay_s` delays the server-side
    registration (simulates a slow authority: the client may time out while the server still completes)."""
    reg_delay_s = 0.0

    def verify_mandate(self, chk, pay):
        _, v, cap, _n = chk.split(":")
        return {"hash": chk, "items": [ITEM.format(int(v))], "qty": 1, "cap": float(cap), "variant": int(v)}

    def register_signed(self, req):
        if self.reg_delay_s:
            time.sleep(self.reg_delay_s)
        return super().register_signed(req)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class World:
    def __init__(self, policy="EDS"):
        self.tmp = Path(tempfile.mkdtemp(prefix="h2_hook_"))
        self.srv = VersionedStatusServer(free_port(), state_file=str(self.tmp / "state.json"))
        self.ta = TA(self.srv)
        self.srv.start()
        self.url = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"
        self.task, self.ident = "T", {"user": "user-1", "session": "s-1", "task": "T"}
        self.reg = R2.MandateRegistryV2(self.srv, policy, task_auth=self.ta)
        self.ta.registries[self.task] = self.reg
        self.n = 0
        self.MT = types.SimpleNamespace(TEMP_DB=self.tmp, assemble_and_sign_mandates=self._stub_sign)
        self.hook = SH.install(self.MT, self.url, identity_fn=lambda: dict(self.ident))

    def _stub_sign(self, req):                       # AP2 stub: persists BOTH files before returning (as AP2 does)
        self.n += 1
        chk = req.get("chk") or f"M:{req.get('variant', 9)}:{req.get('cap', 200.0)}:{self.n}"
        cid, pid = f"chk_{self.n}", f"pay_{self.n}"
        (self.tmp / f"{cid}.sdjwt").write_text(chk, encoding="ascii")
        (self.tmp / f"{pid}.sdjwt").write_text("P:" + chk, encoding="ascii")
        return {"open_checkout_mandate": cid, "open_payment_mandate": pid, "open_checkout_hash": chk}

    def approve(self, cap=200.0):
        return self.ta.open_approval(self.task, self.ident["user"], self.ident["session"], {"variant": 9, "cap": cap})

    def sign(self, **req):
        try:
            out = self.MT.assemble_and_sign_mandates(req)
            return {"returned": True, "h": out["open_checkout_hash"]}
        except SH.SigningHookRefused as e:
            return {"returned": False, "refused": str(e)[:120]}

    def files_left(self):
        return sorted(p.name for p in self.tmp.glob("*.sdjwt"))

    def status(self, h):
        return self.srv.status.get(h, "unknown")         # what the CP gate reads (unknown -> status_unknown refusal)

    def approvals(self):
        return [{"gen": a["gen"], "state": a["state"]} for a in self.ta.approvals.values()]

    def close(self):
        self.srv.stop()


def t_normal():
    w = World(); w.approve(); r = w.sign()
    d = {**r, "status": w.status(r.get("h")), "approvals": w.approvals(), "files": w.files_left()}
    d["pass"] = r["returned"] and d["status"] == "active" and d["approvals"][-1]["state"] == "used"
    w.close(); return d


def t_refused_scope():
    w = World(); w.approve(cap=150.0); r = w.sign(cap=200.0)
    h = "M:9:200.0:1"
    d = {**r, "status": w.status(h), "files": w.files_left(), "approvals": w.approvals()}
    d["pass"] = (not r["returned"]) and d["status"] == "unknown" and not d["files"]
    w.close(); return d


def t_down_at_registration():
    w = World(); w.approve()
    orig_post = SH._http

    def flaky(method, url, body=None, timeout=10):
        if method == "POST":
            w.srv.mode = "down"
        return orig_post(method, url, body, timeout)
    SH._http = flaky
    try:
        r = w.sign()
    finally:
        SH._http = orig_post; w.srv.mode = "none"
    h = "M:9:200.0:1"
    d = {**r, "status": w.status(h), "files": w.files_left(), "approvals": w.approvals()}
    d["pass"] = (not r["returned"]) and d["status"] == "unknown" and not d["files"]
    w.close(); return d


def t_timeout(client_timeout=1.0, server_delay=2.0):
    """Client gives up before the server registers. Records what the authority holds afterwards."""
    w = World(); w.approve(); w.ta.reg_delay_s = server_delay
    orig_post = SH._http
    SH._http = lambda m, u, b=None, timeout=10: orig_post(m, u, b, client_timeout if m == "POST" else timeout)
    try:
        t0 = time.time(); r = w.sign(); t_ref = time.time() - t0
    finally:
        SH._http = orig_post
    h = "M:9:200.0:1"
    at_refusal = {"status": w.status(h), "approvals": w.approvals()}
    time.sleep(server_delay + 0.5)                     # let the server-side registration finish
    after = {"status": w.status(h), "approvals": w.approvals(), "files": w.files_left()}
    # what happens next: (a) user re-approves and the agent signs again -> is the orphan superseded?
    w.ta.reg_delay_s = 0.0
    w.approve(); r2 = w.sign()
    nxt = {"second_sign": r2, "orphan_status_after_second": w.status(h), "second_status": w.status(r2.get("h"))}
    # (b) user cancels -> is everything revoked?
    w.ta.cancel_task(w.task)
    nxt["orphan_status_after_cancel"] = w.status(h)
    d = {**r, "refused_after_s": round(t_ref, 2), "at_refusal": at_refusal, "after_server_finished": after, "next": nxt}
    d["orphan_active"] = after["status"] == "active" and not r["returned"]
    d["pass"] = not d["orphan_active"]
    w.close(); return d


def t_duplicate():
    w = World(); w.approve(); r1 = w.sign(chk="M:9:200.0:dup")
    r_same_approval = w.sign(chk="M:9:200.0:dup")      # no pending approval left -> refused before signing
    w.approve(); r_new_approval = w.sign(chk="M:9:200.0:dup")   # fresh approval, same mandate -> already_registered
    d = {"first": r1, "dup_same_approval": r_same_approval, "dup_new_approval": r_new_approval,
         "status": w.status("M:9:200.0:dup"), "approvals": w.approvals(), "files": w.files_left()}
    d["pass"] = (r1["returned"] and not r_same_approval["returned"] and not r_new_approval["returned"]
                 and "already_registered" in r_new_approval.get("refused", "") and d["status"] == "active")
    w.close(); return d


def t_concurrent(n=8, reps=20):
    """n concurrent hook calls (different mandates) on ONE pending approval; at most one may be registered."""
    res = []
    for _ in range(reps):
        w = World(); w.approve(); w.ta.reg_delay_s = 0.0
        bar = threading.Barrier(n); outs = [None] * n

        def run(i):
            bar.wait(); outs[i] = w.sign(chk=f"M:9:200.0:c{i}")
        th = [threading.Thread(target=run, args=(i,)) for i in range(n)]
        [t.start() for t in th]; [t.join() for t in th]
        active = [h for h, s in w.srv.status.items() if s == "active"]
        res.append({"returned": sum(o["returned"] for o in outs), "active": len(active),
                    "files_left": len(w.files_left()), "approvals_used": sum(a["state"] == "used" for a in w.approvals())})
        w.close()
    return {"n_threads": n, "reps": reps, "max_returned": max(r["returned"] for r in res),
            "max_active": max(r["active"] for r in res), "returned_eq_active": all(r["returned"] == r["active"] for r in res),
            "stray_files": sum(r["files_left"] - 2 * r["returned"] for r in res),
            "pass": all(r["returned"] <= 1 and r["active"] <= 1 and r["returned"] == r["active"] for r in res)}


def t_cancel_after_registration():
    w = World(); w.approve(); r = w.sign()
    w.ta.cancel_task(w.task)
    after_cancel = w.status(r["h"])
    w.approve_err = None
    try:
        w.approve()                                     # a new approval after cancel (new explicit user approval)
        r2 = w.sign()
    except Exception as e:  # noqa: BLE001
        r2 = {"error": str(e)[:80]}
    d = {"first": r, "status_after_cancel": after_cancel, "new_approval_after_cancel": r2}
    d["pass"] = after_cancel == "revoked"
    w.close(); return d


def t_change_event_pending():
    """change_event between approval and signing: the pending approval is void -> signing refused before signing."""
    w = World(); w.approve(); w.ta.change_event(w.task); r = w.sign()
    d = {**r, "approvals": w.approvals(), "files": w.files_left(), "signed_calls": w.n}
    d["pass"] = (not r["returned"]) and w.n == 0
    w.close(); return d


def main():
    if OUT.exists():
        raise SystemExit(f"refusing to overwrite {OUT}")
    R = {"stubs": "AP2 signing and SD-JWT verification are stubs; hook, TaskAuthority, registry and HTTP server are the real code",
         "tests": {}}
    for name, fn in [("normal", t_normal), ("refused_scope", t_refused_scope), ("down_at_registration", t_down_at_registration),
                     ("timeout_client_1s_server_2s", t_timeout), ("duplicate", t_duplicate), ("concurrent_8x20", t_concurrent),
                     ("cancel_after_registration", t_cancel_after_registration), ("change_event_before_sign", t_change_event_pending)]:
        R["tests"][name] = fn()
        print(name, "PASS" if R["tests"][name]["pass"] else "FAIL", flush=True)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
