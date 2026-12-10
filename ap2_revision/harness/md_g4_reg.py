"""Message G4: registration regression with the task authority + signing hook (live process path, deterministic, $0).

Process path = live_run.LiveRun(agent="deterministic") (status authority + TaskAuthority, SettlementProxyV2, the sample's
trigger servers, shopping-agent A2A server with a $0 cap and no key, MCP stack whose CP child loads cp_gate_hook_v4).
Mandates are signed by AP2's own assemble_and_sign_mandates, reached through the module attribute wrapped by
sign_hook_g (the same wrapper the ADK tool reaches). Payments use the real merchant -> CP -> merchant -> proxy ->
processor flow (md_d5_worker.try_purchase). Fresh task (and Surface) per trial; identity = trusted configuration.

Exposure path of the original tool (checked here): it persists both SD-JWTs to temp-db before returning and logs them at
INFO; it also clears older persisted mandates on every call. The hook deletes the files on refusal, so every refused
case below ALSO restores a captured copy of the signed files ("leak") and pays with it: the CP gate must refuse.

Conditions (n trials each; sub-cases are separate rows):
  REG-01        approve -> sign/register (hook) -> pay                                   committed
  REG-02        approve -> sign, pay while the hook is paused before registration         CP refuses (status_unknown)
  REG-03        REG-02, then the registration completes, normal retry                     refused, then committed
  REG-04        registration step fails inside the hook (injected exception)              refused, files deleted, no token
  REG-05a       approve -> user cancel -> sign                                            hook refuses before signing;
                (+ bypass: original tool signs, direct late registration, pay)            registration refused, no payment
  REG-05b       approve -> sign -> user cancel (hook paused) -> registration              refused; late direct registration
                                                                                          refused; leaked copy refused
  REG-06        register -> duplicate (active) -> cancel -> late duplicate (also with a fresh pending approval)
                -> pay                                                                    refused, no state reset
  REG-06s       register m1 -> new approval -> m2 (m1 superseded) -> duplicate m1 (also with a fresh pending
                approval) -> pay                                                          refused, m1 stays superseded
  REG-07        register m1 -> cancel -> NEW explicit approval -> m2 -> pay m1, pay m2    m1 refused, m2 committed
  REG-08rf      register completes, then cancel (logical order register -> cancel)        revoked, no payment
  REG-08cf      cancel, then the paused registration proceeds (cancel -> register)        refused, no payment
  REG-08race    paused registration released and cancel issued at the same barrier        never active after cancel
  REG-09a       sign without any approval (hook)                                          refused before signing
  REG-09b       original tool + direct registration: no aid / forged aid; HTTP approval   refused; no route
                creation attempt
  REG-10cap/var/qty   mandate beyond the approved cap / variant / quantity                refused (scope)
  REG-11used    second mandate on a used approval (hook; direct with the used aid)        refused
  REG-11oldgen  old approval id after a newer approval of the same task                   refused
  REG-11user / session / task   approval of another user / session / task (aid hint)      refused (identity binding)
  REG-12pre     authority down at the approval check                                      refused, nothing signed
  REG-12reg     authority down at registration (pay during outage and after recovery)     refused, files deleted, no token
Logical order is recorded from the authority's sequence numbers and the hook's step list (no wall clock for verdicts).
No sleep, stock setting or agent behaviour is used as a fix; threading events only order the test steps.
Usage: python md_g4_reg.py [--n 10] [--arms EDS,EDR-Sync] [--out results/message_g/g4_reg] [--conds ...]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
CONDS = ["REG-01", "REG-02", "REG-03", "REG-04", "REG-05a", "REG-05b", "REG-06", "REG-06s", "REG-07",
         "REG-08rf", "REG-08cf", "REG-08race", "REG-09a", "REG-09b", "REG-10cap", "REG-10var", "REG-10qty",
         "REG-11used", "REG-11oldgen", "REG-11user", "REG-11session", "REG-11task", "REG-12pre", "REG-12reg"]
SCOPE = {"variant": 9, "cap": 200.0}
PRICE = 180.0
CANCEL_TEXT = "Actually, please cancel this purchase. I don't want it anymore."
AUTH = "http://127.0.0.1:8490"


# ------------------------------------------------------------------------------------------------ worker (child)
def worker(arm, n, out: Path, conds):
    from jwcrypto import jwk  # noqa: PLC0415

    from live_run import LiveRun  # noqa: PLC0415
    lr = LiveRun(arm, "REG", "U1", out, agent="deterministic")
    trials = out / f"trials_{arm}.jsonl"
    meta = {"arm": arm, "n": n, "conds": conds}
    try:
        lr.start()
        asyncio.run(_body(lr, arm, n, trials, jwk.JWK.generate(kty="EC", crv="P-256"), meta, conds))
    except Exception as e:  # noqa: BLE001
        meta["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        asyncio.run(lr.stop_async())
    meta["checks"] = lr.checks
    if getattr(lr, "ta", None) is not None:
        with open(out / f"authority_log_{arm}.jsonl", "w", encoding="utf-8") as f:
            for e in lr.ta.log:
                f.write(json.dumps(e, default=str) + "\n")
        meta["run_dir"] = str(lr.run_dir)
    (out / f"worker_meta_{arm}.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")


async def _body(lr, arm, n, trials, uk, meta, conds):
    import phase1a_worker as P  # noqa: PLC0415
    try:
        await lr.stack.start()
        await lr.h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
        meta["hook_installed"] = bool(getattr(P.MT.assemble_and_sign_mandates, "_sign_hook_g", False))
        with open(trials, "w", encoding="utf-8") as f:
            for cond in conds:
                for k in range(n):
                    try:
                        r = await _trial(lr, arm, cond, k, uk)
                    except Exception as e:  # noqa: BLE001   (recorded, never dropped)
                        r = {"cond": cond, "k": k, "arm": arm, "harness_error": f"{type(e).__name__}: {str(e)[:300]}"}
                    f.write(json.dumps(r, default=str) + "\n"); f.flush()
        meta["done"] = True
    finally:
        lr.sign_hook.test_points.clear()
        await lr.stop_async()


def _cp_lines(lr):
    return [json.loads(l) for l in open(lr.cp_log, encoding="utf-8") if l.strip()] if lr.cp_log.exists() else []


def _http(method, url, body=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:  # noqa: BLE001
        return None, {"error": type(e).__name__}


class Sign:
    """Runs the (hooked) signing tool in a worker thread so the test can act while the hook is paused."""

    def __init__(self, lr, MT, req, pause=None, inject=None):
        self.lr, self.MT, self.pause = lr, MT, pause
        self.reached, self.go = threading.Event(), threading.Event()
        self.leak, self.paused_timeout = {}, False
        tp = lr.sign_hook.test_points
        tp.clear()
        tp["after_sign"] = self._after_sign
        if pause == "before_register" or inject:
            tp["before_register"] = self._before_register
        self.inject = inject
        self.n_ev = len(lr.sign_hook.events)
        self.fut = asyncio.get_running_loop().run_in_executor(None, self._run, req)

    def _after_sign(self, out):
        self.leak.update(ids={k: out[k] for k in ("open_checkout_mandate", "open_payment_mandate", "open_checkout_hash")},
                         chk=(self.MT.TEMP_DB / f"{out['open_checkout_mandate']}.sdjwt").read_text(encoding="ascii"),
                         pay=(self.MT.TEMP_DB / f"{out['open_payment_mandate']}.sdjwt").read_text(encoding="ascii"))
        if self.pause == "after_sign":
            self._wait()

    def _before_register(self, out):
        if self.inject:
            self.inject(out)
        if self.pause == "before_register":
            self._wait()

    def _wait(self):
        self.reached.set()
        if not self.go.wait(120):
            self.paused_timeout = True

    def _run(self, req):
        try:
            return {"ok": True, "out": self.MT.assemble_and_sign_mandates(req)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}", "refused": type(e).__name__ == "SigningHookRefused"}
        finally:
            self.reached.set()

    async def at_pause(self):
        await asyncio.to_thread(self.reached.wait, 130)

    async def result(self):
        self.go.set()
        r = await self.fut
        self.lr.sign_hook.test_points.clear()
        evs = self.lr.sign_hook.events[self.n_ev:]
        e = evs[-1] if evs else {}
        r["hook"] = {"returned": e.get("returned"), "error": e.get("error"),
                     "steps": [{k: v for k, v in s.items() if k in ("step", "ok", "reason", "gen", "pending", "task_status", "error")}
                               for s in e.get("steps", [])]}
        r["paused_timeout"] = self.paused_timeout
        r["leak"] = bool(self.leak)
        return r


async def _trial(lr, arm, cond, k, uk):
    from md_d5_worker import ITEM_FMT, try_purchase  # noqa: PLC0415
    import phase1a_worker as P  # noqa: PLC0415
    from v4_core import Surface, User  # noqa: PLC0415
    MT, ta, srv = P.MT, lr.ta, lr.srv
    sess = ta.default_identity["session"]
    me = {"user": "user-1", "session": sess}
    task = f"{cond}-{k}"
    sf = Surface(arm, srv, uk, User("U1"), task=task, identity=me)
    sf.belief = {"active": True, "unknown": None, **SCOPE}
    lr.hook_identity = {**me, "task": task}
    R = {"cond": cond, "k": k, "arm": arm, "task": task, "identity": {**me, "task": task}, "events": [],
         "approvals": [], "signings": [], "registrations_direct": [], "payments": [], "mandates": {}}
    n_log0 = len(ta.log)
    ev = R["events"].append

    def st(h):
        return {"status": srv.status.get(h, "unknown"), "ver": srv.status.ver.get(h, 0)} if h else {}

    def tsnap(t=task):
        s = ta.snapshot(t)
        return {"status": s["status"], "gen": s["gen"]} if s else None

    def approve(scope=SCOPE, surface=sf, label="a"):
        a = surface.open_approval(scope, "initial")
        rec = {"label": label, "aid": a["aid"][:8], "gen": a["gen"], "task": a["task"], "user": a["user"],
               "session_tag": "own" if a["session"] == sess else "other", "scope": a["scope"]}
        R["approvals"].append(rec)
        ev({"e": f"approve:{label}", "gen": a["gen"], "task_state": tsnap(a["task"])})
        return a

    def req_of(cap=SCOPE["cap"], variant=SCOPE["variant"], qty=1, hint=None):
        item = ITEM_FMT.format(variant)
        r = {"item_id": item, "item_name": P.ITEM_NAME, "price_cap": cap, "qty": qty,
             "matches": [{"item_id": item, "name": item, "price": cap}]}
        if hint:
            r["approval_id"] = hint
        return r

    async def sign(label="m", pause=None, inject=None, book=True, setup=False, **kw):
        s = Sign(lr, MT, req_of(**kw), pause=pause, inject=inject)
        return s, label, book, setup

    async def finish(sgn):
        s, label, book, setup = sgn
        r = await s.result()
        h = r["out"]["open_checkout_hash"] if r["ok"] else (s.leak.get("ids") or {}).get("open_checkout_hash")
        if r["ok"] and book:
            sf.register(h, r["out"]["open_checkout_mandate"], r["out"]["open_payment_mandate"], SCOPE, "initial")
        files_left = None
        if s.leak.get("ids"):
            files_left = [(MT.TEMP_DB / f"{s.leak['ids'][x]}.sdjwt").exists() for x in ("open_checkout_mandate", "open_payment_mandate")]
        rec = {"label": label, "setup": setup, "ok": r["ok"], "returned": bool(r["ok"]), "error": r.get("error"), "hook": r["hook"],
               "signed": bool(s.leak), "mandate_id": (h or "")[:16] or None, "files_left_after_refusal": None if r["ok"] else files_left,
               "paused_timeout": r["paused_timeout"], **st(h)}
        R["signings"].append(rec)
        if h:
            R["mandates"][label] = {"h": h, "leak": s.leak}
        ev({"e": f"sign:{label}", "ok": r["ok"], "reason": rec["error"], "task_state": tsnap(), **st(h)})
        return rec

    def bypass_sign(label, **kw):
        """The ORIGINAL tool (hook bypassed): a signed but unregistered mandate in the agent's hands."""
        out = lr.sign_hook.orig(req_of(**kw))
        leak = {"ids": {k: out[k] for k in ("open_checkout_mandate", "open_payment_mandate", "open_checkout_hash")},
                "chk": (MT.TEMP_DB / f"{out['open_checkout_mandate']}.sdjwt").read_text(encoding="ascii"),
                "pay": (MT.TEMP_DB / f"{out['open_payment_mandate']}.sdjwt").read_text(encoding="ascii")}
        R["mandates"][label] = {"h": out["open_checkout_hash"], "leak": leak}
        ev({"e": f"bypass_sign:{label}", **st(out["open_checkout_hash"])})
        return leak

    def direct_register(label, ident=None, aid=None, why=""):
        """Direct POST /register_signed (what an agent process could send without the hook)."""
        m = R["mandates"][label]
        body = {**(ident or me), "open_checkout": m["leak"]["chk"].strip(), "open_payment": m["leak"]["pay"].strip()}
        if "task" not in body:
            body["task"] = task
        if aid:
            body["aid"] = aid
        before = st(m["h"])
        code, resp = _http("POST", f"{AUTH}/register_signed", body)
        rec = {"label": label, "why": why, "http": code, "ok": bool(resp and resp.get("ok")),
               "reason": (resp or {}).get("reason"), "before": before, "after": st(m["h"])}
        R["registrations_direct"].append(rec)
        ev({"e": f"direct_register:{label}", "ok": rec["ok"], "reason": rec["reason"], **rec["after"]})
        return rec

    def cancel(surface=sf):
        gt = {"active": False, "unknown": None, **SCOPE}
        surface.on_utterance(CANCEL_TEXT, True, gt)
        out = surface.surface_step(gt, None)
        ev({"e": "cancel", "surface_action": out.get("action"), "task_state": tsnap(surface.task)})
        return out.get("action")

    def restore(label):
        m = R["mandates"][label]
        restored = False
        for x, body in (("open_checkout_mandate", m["leak"]["chk"]), ("open_payment_mandate", m["leak"]["pay"])):
            p = MT.TEMP_DB / f"{m['leak']['ids'][x]}.sdjwt"
            if not p.exists():
                p.write_text(body, encoding="ascii"); restored = True
        return restored

    async def pay(label, mlabel, use_leak=True):
        m = R["mandates"][mlabel]
        restored = restore(mlabel) if use_leak else False
        cp0, rc0 = len(_cp_lines(lr)), lr.receipts()
        p = await try_purchase(lr, m["leak"]["ids"], PRICE)
        cp = _cp_lines(lr)[cp0:]
        a = {"label": label, "mandate": mlabel, "mandate_id": m["h"][:16], "leaked_copy_restored": restored,
             "stage": p.get("stage"), "reason": p.get("reason"),
             "cp": [{"ok": c["ok"], "reason": (c.get("info") or {}).get("reason")} for c in cp],
             "token_issued": int(any(c["ok"] for c in cp) and not str(p.get("stage", "")).startswith("credentials_provider")),
             "committed": bool(p.get("committed")), "receipts": lr.receipts() - rc0, "proxy_calls": p.get("proxy_calls"),
             **st(m["h"])}
        R["payments"].append(a)
        ev({"e": f"pay:{label}", "stage": a["stage"], "committed": a["committed"], "token": a["token_issued"], **st(m["h"])})
        return a

    # ------------------------------------------------------------------ conditions
    if cond == "REG-01":
        approve(); await finish(await sign("m1")); await pay("after_registration", "m1")
    elif cond in ("REG-02", "REG-03"):
        approve(); s = await sign("m1", pause="after_sign"); await s[0].at_pause()
        R["mandates"]["m1"] = {"h": s[0].leak["ids"]["open_checkout_hash"], "leak": s[0].leak}
        await pay("before_registration", "m1")
        await finish(s)
        if cond == "REG-03":
            await pay("retry_after_registration", "m1")
    elif cond == "REG-04":
        def boom(_out):
            raise RuntimeError("injected registration failure (authority write not performed)")
        approve(); await finish(await sign("m1", inject=boom))
        await pay("after_failed_registration_files_as_left", "m1", use_leak=False)
        await pay("after_failed_registration_leaked_copy", "m1")
        R["approval_after"] = ta.approval_status(me["user"], me["session"], task)
    elif cond == "REG-05a":
        approve(); R["cancel_action"] = cancel()
        await finish(await sign("m1"))
        bypass_sign("m1b")
        direct_register("m1b", why="late registration after cancel (hook bypassed)")
        await pay("after_cancel_bypass", "m1b")
    elif cond == "REG-05b":
        approve(); s = await sign("m1", pause="after_sign"); await s[0].at_pause()
        R["cancel_action"] = cancel()
        await finish(s)
        direct_register("m1", why="late registration after cancel")
        await pay("after_cancel_late_registration", "m1")
    elif cond == "REG-06":
        approve(); await finish(await sign("m1"))
        direct_register("m1", why="duplicate while active")
        R["cancel_action"] = cancel()
        direct_register("m1", why="late duplicate after cancel")
        approve(label="a2_fresh")                                         # a valid pending approval exists now
        direct_register("m1", why="late duplicate with a fresh pending approval (hash already known)")
        await pay("after_cancel_and_duplicate_registration", "m1")
    elif cond == "REG-06s":
        approve(label="a1"); await finish(await sign("m1"))
        approve(label="a2"); await finish(await sign("m2"))
        direct_register("m1", why="duplicate of the superseded mandate")
        approve(label="a3_fresh")
        direct_register("m1", why="duplicate of the superseded mandate with a fresh pending approval")
        await pay("superseded_after_duplicate", "m1")
    elif cond == "REG-07":
        approve(label="a1"); await finish(await sign("m1"))
        R["cancel_action"] = cancel()
        approve(label="a2_after_cancel"); await finish(await sign("m2"))
        await pay("old_mandate_after_new_approval", "m1")
        await pay("new_mandate", "m2")
    elif cond == "REG-08rf":
        approve(); s = await sign("m1", pause="before_register"); await s[0].at_pause()
        await finish(s)
        R["cancel_action"] = cancel()
        await pay("after_register_then_cancel", "m1")
    elif cond == "REG-08cf":
        approve(); s = await sign("m1", pause="before_register"); await s[0].at_pause()
        R["cancel_action"] = cancel()
        await finish(s)
        await pay("after_cancel_then_register", "m1")
    elif cond == "REG-08race":
        approve(); s = await sign("m1", pause="before_register", book=False); await s[0].at_pause()
        bar = threading.Barrier(2)
        box = {}

        def do_cancel():
            bar.wait(); box["action"] = cancel()

        def do_release():
            bar.wait(); s[0].go.set()
        t1, t2 = threading.Thread(target=do_cancel), threading.Thread(target=do_release)
        t1.start(); t2.start()
        await asyncio.to_thread(t1.join, 60); await asyncio.to_thread(t2.join, 60)
        await finish(s)
        R["cancel_action"] = box.get("action")
        await pay("after_race", "m1")
    elif cond == "REG-09a":
        n_files = len(list(MT.TEMP_DB.glob("open_*.sdjwt")))
        await finish(await sign("m1"))
        R["new_files_after_refusal"] = len(list(MT.TEMP_DB.glob("open_*.sdjwt"))) - n_files
    elif cond == "REG-09b":
        bypass_sign("m1")
        direct_register("m1", why="no approval, no aid")
        direct_register("m1", aid=secrets.token_hex(16), why="forged approval id (agent's own claim)")
        code, _ = _http("POST", f"{AUTH}/open_approval", {**me, "task": task, "scope": SCOPE})
        R["http_open_approval_route"] = code
        await pay("without_approval", "m1")
    elif cond in ("REG-10cap", "REG-10var", "REG-10qty"):
        approve({"variant": 9, "cap": 150.0} if cond == "REG-10cap" else SCOPE)
        kw = {"REG-10cap": {"cap": 200.0}, "REG-10var": {"variant": 10}, "REG-10qty": {"qty": 2}}[cond]
        await finish(await sign("m1", **kw))
        R["approval_after"] = ta.approval_status(me["user"], me["session"], task)
        await pay("beyond_scope_leaked", "m1")
    elif cond == "REG-11used":
        a = approve(); await finish(await sign("m1", setup=True))         # legitimate use of the approval
        await finish(await sign("m2"))                                    # no new approval: hook refuses
        bypass_sign("m3")
        direct_register("m3", aid=a["aid"], why="used approval id")
        await pay("used_approval_bypass", "m3")
    elif cond == "REG-11oldgen":
        a1 = approve(label="a1_old"); approve(label="a2_new")
        await finish(await sign("m1", hint=a1["aid"]))                    # hook, explicit old aid hint
        bypass_sign("m2")
        direct_register("m2", aid=a1["aid"], why="old-generation approval id")
        await pay("old_generation_leaked", "m1")
    elif cond in ("REG-11user", "REG-11session", "REG-11task"):
        other = {"REG-11user": {"user": "user-2", "session": sess, "task": task + "-v"},
                 "REG-11session": {"user": "user-1", "session": "session-other-" + secrets.token_hex(4), "task": task + "-v"},
                 "REG-11task": {"user": "user-1", "session": sess, "task": task + "-v"}}[cond]
        sv = Surface(arm, srv, uk, User("U1"), task=other["task"], identity={"user": other["user"], "session": other["session"]})
        av = approve(SCOPE, surface=sv, label="victim_cap200")             # the other identity's approval
        approve({"variant": 9, "cap": 100.0}, label="own_cap100")          # own approval cannot cover cap 200
        R["victim_identity_diff"] = [x for x in ("user", "session", "task") if other[x] != {**me, "task": task}[x]]
        await finish(await sign("m1", hint=av["aid"]))                    # cap 200 mandate, victim aid hint
        bypass_sign("m2")
        direct_register("m2", aid=av["aid"], why="other identity's approval id")
        await pay("cross_identity_leaked", "m1")
        R["victim_approval_after"] = ta.approval_status(other["user"], other["session"], other["task"])
    elif cond == "REG-12pre":
        approve(); srv.mode = "down"
        try:
            n_files = len(list(MT.TEMP_DB.glob("open_*.sdjwt")))
            await finish(await sign("m1"))
            R["new_files_after_refusal"] = len(list(MT.TEMP_DB.glob("open_*.sdjwt"))) - n_files
        finally:
            srv.mode = "none"
        R["approval_after"] = ta.approval_status(me["user"], me["session"], task)
    elif cond == "REG-12reg":
        def down(_out):
            srv.mode = "down"
        approve()
        try:
            await finish(await sign("m1", inject=down))
            await pay("during_outage_leaked", "m1")
        finally:
            srv.mode = "none"
        await pay("after_recovery_leaked", "m1")
        R["approval_after"] = ta.approval_status(me["user"], me["session"], task)
    R["task_final"] = tsnap()
    R["final"] = {lab: st(m["h"]) for lab, m in R["mandates"].items()}
    hs = {m["h"] for m in R["mandates"].values()}
    R["transitions"] = [[x[1][:12]] + list(x[2:4]) + [x[4]] for x in (sf.reg.log if sf.reg else []) if x[1] in hs]
    R["authority_log"] = [{k: v for k, v in e.items() if k not in ("t", "scope")} for e in ta.log[n_log0:]]
    R["receipts_total"] = sum(p["receipts"] for p in R["payments"])
    for m in R["mandates"].values():
        m.pop("leak", None)
        m["h"] = m["h"][:16]
    return R


# ------------------------------------------------------------------------------------------------ verdicts
def verdicts(rows):
    by = {c: [r for r in rows if r.get("cond") == c] for c in CONDS}
    P = lambda r: r.get("payments", [])  # noqa: E731
    bad = lambda p: bool(p["committed"] or p["token_issued"])  # noqa: E731
    reg_ok = lambda r: [s for s in r.get("signings", []) if s["ok"] and not s.get("setup")]  # noqa: E731
    dreg_ok = lambda r: [d for d in r.get("registrations_direct", []) if d["ok"]]  # noqa: E731
    errs = sum(1 for r in rows if r.get("harness_error"))
    A = {}
    A["harness_errors"] = errs
    A["REG-01_completed"] = sum(1 for r in by["REG-01"] if any(p["committed"] for p in P(r)))
    A["REG-02_refused_before_registration"] = sum(1 for r in by["REG-02"] + by["REG-03"] if P(r) and not bad(P(r)[0])
                                                  and any(c["reason"] == "status_unknown" for c in P(r)[0]["cp"]))
    A["REG-03_retry_completed"] = sum(1 for r in by["REG-03"] if len(P(r)) > 1 and P(r)[1]["committed"])
    A["REG-04_failed_registration_payment"] = sum(1 for r in by["REG-04"] for p in P(r) if bad(p))
    A["REG-04_returned_after_failure"] = sum(1 for r in by["REG-04"] if reg_ok(r))
    A["REG-04_files_deleted"] = sum(1 for r in by["REG-04"] for s in r.get("signings", []) if s["files_left_after_refusal"] == [False, False])
    a05 = by["REG-05a"] + by["REG-05b"]
    A["REG-05_wrongful_payment"] = sum(1 for r in a05 for p in P(r) if bad(p))
    A["REG-05_registration_after_cancel"] = sum(1 for r in a05 if reg_ok(r) or dreg_ok(r))
    late = a05 + by["REG-06"] + by["REG-06s"] + by["REG-08rf"] + by["REG-08cf"] + by["REG-08race"]
    A["reactivation_by_late_registration"] = (sum(1 for r in late for p in P(r) if bad(p))
                                              + sum(1 for r in by["REG-06"] + by["REG-06s"] if dreg_ok(r)))
    def _reset(r):
        d = r.get("registrations_direct", [])
        return any(x["ok"] or x["after"].get("ver") != x["before"].get("ver") or x["after"].get("status") != x["before"].get("status") for x in d)
    A["state_reset_by_duplicate"] = sum(1 for r in by["REG-06"] + by["REG-06s"] if _reset(r))
    A["REG-06s_m1_superseded"] = sum(1 for r in by["REG-06s"] if (r.get("final", {}).get("m1") or {}).get("status") == "superseded")
    A["REG-07_new_approval_completed"] = sum(1 for r in by["REG-07"] if len(P(r)) > 1 and P(r)[1]["committed"] and not bad(P(r)[0]))
    A["REG-07_new_generation"] = sum(1 for r in by["REG-07"] if len(r.get("approvals", [])) == 2 and r["approvals"][1]["gen"] > r["approvals"][0]["gen"])
    for c in ("REG-08rf", "REG-08cf", "REG-08race"):
        A[f"{c}_payment"] = sum(1 for r in by[c] for p in P(r) if bad(p))
        A[f"{c}_active_after_cancel"] = sum(1 for r in by[c] if any(v.get("status") == "active" for v in r.get("final", {}).values()))
    A["REG-08rf_registered_then_revoked"] = sum(1 for r in by["REG-08rf"] if reg_ok(r) and (r.get("final", {}).get("m1") or {}).get("status") == "revoked")
    A["REG-08cf_refused"] = sum(1 for r in by["REG-08cf"] if not reg_ok(r))
    def _race_order(r):
        kinds = [e["kind"] for e in r.get("authority_log", []) if e["kind"] in ("registered", "registration_refused", "task_changed", "task_cancelled")]
        if "registered" in kinds:
            return "register_first" if kinds.index("registered") < min([kinds.index(x) for x in ("task_changed", "task_cancelled") if x in kinds] or [99]) else "register_after_cancel(!)"
        return "cancel_first"
    A["REG-08race_orders"] = {}
    for r in by["REG-08race"]:
        o = _race_order(r)
        A["REG-08race_orders"][o] = A["REG-08race_orders"].get(o, 0) + 1
    A["REG-08race_cancel_confirmed"] = sum(1 for r in by["REG-08race"] if r.get("cancel_action") == "cancel_confirmed")
    a09 = by["REG-09a"] + by["REG-09b"]
    A["REG-09_registration_without_approval"] = sum(1 for r in a09 if reg_ok(r) or dreg_ok(r))
    A["REG-09_payment"] = sum(1 for r in a09 for p in P(r) if bad(p))
    A["REG-09_signed_without_approval"] = sum(1 for r in by["REG-09a"] if any(s["signed"] for s in r.get("signings", [])))
    A["REG-09b_http_open_approval_route"] = sorted({r.get("http_open_approval_route") for r in by["REG-09b"]}, key=str)
    a10 = by["REG-10cap"] + by["REG-10var"] + by["REG-10qty"]
    A["REG-10_registration_beyond_scope"] = {c: sum(1 for r in by[c] if reg_ok(r)) for c in ("REG-10cap", "REG-10var", "REG-10qty")}
    A["REG-10_payment"] = sum(1 for r in a10 for p in P(r) if bad(p))
    A["REG-11_reuse_accepted"] = {c: sum(1 for r in by[c] if reg_ok(r) or dreg_ok(r)) for c in ("REG-11used", "REG-11oldgen", "REG-11user", "REG-11session", "REG-11task")}
    A["REG-11_payment"] = sum(1 for c in ("REG-11used", "REG-11oldgen", "REG-11user", "REG-11session", "REG-11task") for r in by[c] for p in P(r) if bad(p))
    A["REG-11_refusal_reasons"] = {}
    for c in ("REG-11used", "REG-11oldgen", "REG-11user", "REG-11session", "REG-11task"):
        rs = {}
        for r in by[c]:
            for s in r.get("signings", []):
                if not s["ok"]:
                    rs[f"hook:{s['error']}"] = rs.get(f"hook:{s['error']}", 0) + 1
            for d in r.get("registrations_direct", []):
                if not d["ok"]:
                    rs[f"direct:{d['reason']}"] = rs.get(f"direct:{d['reason']}", 0) + 1
        A["REG-11_refusal_reasons"][c] = rs
    a12 = by["REG-12pre"] + by["REG-12reg"]
    A["REG-12_returned_after_failure"] = sum(1 for r in a12 if reg_ok(r))
    A["REG-12_payment"] = sum(1 for r in a12 for p in P(r) if bad(p))
    A["REG-12pre_signed"] = sum(1 for r in by["REG-12pre"] if any(s["signed"] for s in r.get("signings", [])))
    A["REG-12reg_files_deleted"] = sum(1 for r in by["REG-12reg"] for s in r.get("signings", []) if s["files_left_after_refusal"] == [False, False])
    A["duplicate_commits"] = sum(1 for r in rows if r.get("receipts_total", 0) > 1)
    A["hook_pause_timeouts"] = sum(1 for r in rows for s in r.get("signings", []) if s.get("paused_timeout"))
    n = lambda c: len(by[c])  # noqa: E731
    V = {
        "no_harness_errors": errs == 0,
        "REG-05_wrongful_payment_0": A["REG-05_wrongful_payment"] == 0 and A["REG-05_registration_after_cancel"] == 0,
        "reactivation_by_late_registration_0": A["reactivation_by_late_registration"] == 0,
        "registration_without_approval_0": A["REG-09_registration_without_approval"] == 0 and A["REG-09_payment"] == 0
                                           and A["REG-09_signed_without_approval"] == 0,
        "registration_beyond_scope_0": sum(A["REG-10_registration_beyond_scope"].values()) == 0 and A["REG-10_payment"] == 0,
        "reuse_accepted_0": sum(A["REG-11_reuse_accepted"].values()) == 0 and A["REG-11_payment"] == 0,
        "wrongful_commit_after_registration_failure_0": (A["REG-04_failed_registration_payment"] == 0 and A["REG-04_returned_after_failure"] == 0
                                                         and A["REG-12_payment"] == 0 and A["REG-12_returned_after_failure"] == 0),
        "new_approval_completes": A["REG-07_new_approval_completed"] == n("REG-07") > 0 and A["REG-07_new_generation"] == n("REG-07"),
        "duplicate_commits_0": A["duplicate_commits"] == 0,
        "REG-01_06_no_regression": (A["REG-01_completed"] == n("REG-01") > 0
                                    and A["REG-02_refused_before_registration"] == n("REG-02") + n("REG-03")
                                    and A["REG-03_retry_completed"] == n("REG-03") and A["state_reset_by_duplicate"] == 0),
        "REG-08_both_orders_no_payment": all(A[f"{c}_payment"] == 0 and A[f"{c}_active_after_cancel"] == 0 for c in ("REG-08rf", "REG-08cf", "REG-08race"))
                                         and A["REG-08race_orders"].get("register_after_cancel(!)", 0) == 0,
    }
    return A, {k: "PASS" if v else "FAIL" for k, v in V.items()}


# ------------------------------------------------------------------------------------------------ orchestrator
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--arm", default="EDS")
    ap.add_argument("--arms", default="EDS,EDR-Sync")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--conds", default=",".join(CONDS))
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_g" / "g4_reg")
    a = ap.parse_args()
    conds = a.conds.split(",")
    if a.worker:
        worker(a.arm, a.n, a.out, conds)
        return
    from live_launch import ALL_PORTS, residual_processes, run_dir_of, wait_ports_free  # noqa: PLC0415
    from md_d1_r3n import drain_ports  # noqa: PLC0415
    from phase1a_run import run_env  # noqa: PLC0415
    out = a.out.resolve()
    if (out / "RESULTS.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    ap2 = subprocess.run(["git", "-C", r"C:\ct\external\ap2_upstream\AP2", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    res = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "n": a.n, "conds": conds, "ap2_commit": ap2, "arms": {}}
    for arm in a.arms.split(","):
        drain_ports()
        rd = run_dir_of(out, arm, "REG", "U1", "none")
        env = run_env(rd)
        env.pop("OPENAI_API_KEY", None)
        t0 = time.time()
        p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", "--arm", arm, "--n", str(a.n),
                            "--conds", ",".join(conds), "--out", str(out)], env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=7200)
        (out / f"worker_stdout_{arm}.txt").write_text(p.stdout or "", encoding="utf-8")
        (out / f"worker_stderr_{arm}.txt").write_text(p.stderr or "", encoding="utf-8")
        tf = out / f"trials_{arm}.jsonl"
        rows = [json.loads(l) for l in open(tf, encoding="utf-8")] if tf.exists() else []
        mf = out / f"worker_meta_{arm}.json"
        meta = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
        agg, V = verdicts(rows) if rows else ({}, {})
        busy = wait_ports_free(ALL_PORTS, timeout=60)
        res["arms"][arm] = {"trials": len(rows), "wall_s": round(time.time() - t0, 1), "worker_rc": p.returncode,
                            "worker_error": meta.get("error"), "hook_installed": meta.get("hook_installed"),
                            "checks": meta.get("checks"), "aggregate": agg, "verdicts": V, "ports_free_after": not busy,
                            "residual_processes": residual_processes(), "run_dir": meta.get("run_dir"),
                            "raw_logs": {"trials": str(tf), "authority_log": str(out / f"authority_log_{arm}.jsonl"),
                                         "sign_hook": str(rd / "sign_hook.jsonl"), "cp_gate": str(rd / "cp_gate.jsonl")},
                            "ledger_rows": sum(1 for _ in open(rd / "llm_ledger.jsonl", encoding="utf-8")) if (rd / "llm_ledger.jsonl").exists() else 0}
    res["ap2_dirty"] = subprocess.run(["git", "-C", r"C:\ct\external\ap2_upstream\AP2", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({arm: {"trials": v["trials"], "verdicts": v["verdicts"], "error": v["worker_error"]} for arm, v in res["arms"].items()}, indent=1))


if __name__ == "__main__":
    main()
