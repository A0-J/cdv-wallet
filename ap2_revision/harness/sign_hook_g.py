"""Message G / G2: signing-tool hook (AP2 source NOT modified; the function is wrapped from outside).

Coupling point: AP2 shopping_agent_v2 `mandate_tools.assemble_and_sign_mandates(mandate_request)`. The ADK tool
`assemble_and_sign_mandates_tool` calls it through the module global, so replacing the module attribute wraps the tool
the LLM agent uses (agent process: llm_adapter/launch_agent_v2.py), the harness signing path (phase1a_worker
Harness.issue, deterministic agent) and the trusted-surface issuance (surface_issue.py) with the same code.

Order enforced by the wrapper (fail closed at every step):
  1. a pending user approval exists for this identity at the authority (read-only pre-check; nothing is signed otherwise)
  2. AP2's original signing function runs (it persists both SD-JWTs to temp-db BEFORE returning -- exposure path:
     the files exist before registration; the CP gate refuses an unregistered mandate, status_unknown)
  3. the persisted SD-JWTs are re-read and verified (signature, payment -> checkout reference, hash)
  4.+5. POST /register_signed: the authority re-verifies and, in one critical section, checks task state, approval
     generation, identity and scope, then registers (see task_authority_g.register_signed)
  6. only after a successful registration are the mandate ids returned to the caller (the agent / ADK session state)
On any failure the persisted files are deleted (best effort) and SigningHookRefused (a ValueError, so the AP2 tool
returns {"error": ...} to the agent) is raised: a failed registration is never a successful issuance.
Message K (registration timeout fix; see task_authority_g "two-phase registration"):
  4. becomes PREPARE (all checks, nothing usable) and 5. ACTIVATE (the one step that makes the mandate usable); the
  step that reaches `active` keeps the name "register" in the step log.
  Whenever the hook does NOT return the id after prepare was sent and the outcome is not a definite prepare refusal
  (timeout, lost response, activate refusal, error), it sends ABORT for the hash (tombstone; one it activated is
  revoked). A definite prepare refusal created nothing, so nothing is aborted. A lost ACTIVATE response is first resolved with one
  read-only STATUS query: activated + active -> the id is returned (recovered), anything else -> abort + refusal.
  If the abort itself cannot be delivered, the hash is kept in `unresolved` and the abort is re-sent at the start of
  the next call; the refusal names the outcome "unknown" (never reported as a successful or a failed registration).
  No timeout was lengthened and no sleep was added.
Identity (user, session, task) comes from trusted configuration (env of the agent process / the harness), never from the
LLM. An `approval_id` field inside mandate_request is forwarded only as an untrusted hint that the authority must match.
No sleep, stock state or LLM behaviour is used for the ordering.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
import urllib.request


class SigningHookRefused(ValueError):
    pass


def _http(method, url, body=None, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "{}")


def env_identity():
    return {"user": os.environ.get("EXP_WALLET_USER"), "session": os.environ.get("EXP_WALLET_SESSION"),
            "task": os.environ.get("EXP_WALLET_TASK")}


def install(MT, authority_url, identity_fn=env_identity, log_path=None, test_points=None):
    """Wrap MT.assemble_and_sign_mandates once. Returns the wrapper (its .events list records every call)."""
    if getattr(MT.assemble_and_sign_mandates, "_sign_hook_g", False):
        return MT.assemble_and_sign_mandates
    orig = MT.assemble_and_sign_mandates
    tp = test_points if test_points is not None else {}
    unresolved: dict[str, dict] = {}                     # message K: hash -> identity, abort not yet delivered

    def log(e):
        wrapped.events.append(e)
        if log_path:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(e) + "\n")

    def cleanup(out):
        for k in ("open_checkout_mandate", "open_payment_mandate"):
            try:
                (MT.TEMP_DB / f"{out[k]}.sdjwt").unlink(missing_ok=True)
            except OSError:
                pass

    def post(body, step, name):
        """One authority call. -> (response | None, error name | None). Never raises."""
        try:
            return _http("POST", f"{authority_url}/register_signed", body), None
        except Exception as ex:  # noqa: BLE001
            step(name, ok=False, error=type(ex).__name__)
            return None, type(ex).__name__

    def abort(ident, h, step, why):
        r, err = post({**ident, "phase": "abort", "hash": h, "why": why}, step, "abort")
        if r is not None and r.get("ok"):
            step("abort", ok=True, was=r.get("was"), revoked=r.get("revoked"))
            unresolved.pop(h, None)
            return True
        unresolved[h] = dict(ident)                            # re-sent at the next call
        step("abort_undelivered", error=err or (r or {}).get("reason"))
        return False

    def flush(step):
        for h, ident in list(unresolved.items()):
            abort(ident, h, step, "re-sent: earlier outcome unknown")

    def wrapped(mandate_request):
        ident = dict(identity_fn())
        e = {"t0": time.time(), "identity": ident, "pid": os.getpid(), "steps": []}
        step = lambda name, **kw: e["steps"].append({"step": name, "t": time.time(), **kw})  # noqa: E731
        try:
            if unresolved:
                flush(step)
            # 1. trusted user approval exists (pre-check; the authoritative check is inside register_signed)
            q = urllib.parse.urlencode({k: ident[k] or "" for k in ("user", "session", "task")})
            try:
                st = _http("GET", f"{authority_url}/approval_status?{q}")
            except Exception as ex:  # noqa: BLE001
                step("approval_check", ok=False, error=type(ex).__name__)
                raise SigningHookRefused(f"authority unavailable before signing: {type(ex).__name__}") from ex
            step("approval_check", ok=st.get("pending", 0) > 0, **st)
            if not st.get("pending"):
                raise SigningHookRefused(f"no pending user approval (task {st.get('task_status')})")
            # 2. original AP2 signing (persists the SD-JWTs to temp-db before returning)
            out = orig(mandate_request)
            sent_prepare = False
            step("signed", h=out["open_checkout_hash"][:12])
            if tp.get("after_sign"):
                tp["after_sign"](out)                             # tests only: pause / inject between sign and register
            try:
                # 3. integrity of what was persisted
                chk = (MT.TEMP_DB / f"{out['open_checkout_mandate']}.sdjwt").read_text(encoding="ascii").strip()
                pay = (MT.TEMP_DB / f"{out['open_payment_mandate']}.sdjwt").read_text(encoding="ascii").strip()
                from ap2.sdk.sdjwt import compute_sd_hash, parse_token  # noqa: PLC0415
                if compute_sd_hash(parse_token(chk if chk.endswith("~") else chk + "~")) != out["open_checkout_hash"]:
                    raise SigningHookRefused("persisted checkout mandate does not match the returned hash")
                step("integrity_ok")
                if tp.get("before_register"):
                    tp["before_register"](out)
                h = out["open_checkout_hash"]
                # 4. PREPARE: authority checks task state, generation, identity, scope; nothing becomes usable
                body = {**ident, "phase": "prepare", "open_checkout": chk, "open_payment": pay}
                hint = (mandate_request or {}).get("approval_id") if isinstance(mandate_request, dict) else None
                if hint:
                    body["aid"] = hint
                sent_prepare = True
                r, err = post(body, step, "prepare")
                if r is None:
                    abort(ident, h, step, f"prepare outcome unknown: {err}")
                    raise SigningHookRefused(f"authority unavailable at registration: {err}")
                step("prepare", ok=bool(r.get("ok")), reason=r.get("reason"), gen=r.get("gen"))
                if not r.get("ok"):                              # definite refusal: nothing was created, nothing to abort
                    raise SigningHookRefused(f"registration refused: {r.get('reason')}")
                if tp.get("before_activate"):
                    tp["before_activate"](out)                    # tests only
                # 5. ACTIVATE: the one step that makes the mandate usable (re-checked in one critical section)
                r, err = post({**ident, "phase": "activate", "hash": h}, step, "activate")
                if r is None:                                    # outcome unknown: one read-only status query
                    q, qerr = post({**ident, "phase": "status", "hash": h}, step, "status")
                    if q is not None and q.get("prepared_state") == "activated" and q.get("status") == "active":
                        step("status", ok=True, recovered=True, gen=q.get("gen"))
                        r = {"ok": True, "status": "active", "gen": q.get("gen"), "recovered": True}
                    else:
                        step("status_unresolved", state=(q or {}).get("prepared_state"), status=(q or {}).get("status"),
                             error=qerr)
                        delivered = abort(ident, h, step, f"activate outcome unknown: {err}")
                        raise SigningHookRefused(f"registration outcome {'aborted' if delivered else 'unknown'} "
                                                 f"(activate: {err})")
                ok = bool(r.get("ok")) and r.get("status") == "active"
                step("register", ok=ok, reason=r.get("reason") or (None if ok else f"status_{r.get('status')}"),
                     gen=r.get("gen"), recovered=r.get("recovered"), idempotent=r.get("idempotent"))
                if not ok:
                    abort(ident, h, step, f"activate refused: {r.get('reason') or r.get('status')}")
                    raise SigningHookRefused(f"registration refused: {r.get('reason') or 'status_' + str(r.get('status'))}")
            except Exception as ex:  # noqa: BLE001
                if sent_prepare and not isinstance(ex, SigningHookRefused):
                    abort(ident, out["open_checkout_hash"], step, f"hook error: {type(ex).__name__}")
                cleanup(out)
                step("cleanup_persisted_files")
                if isinstance(ex, SigningHookRefused):
                    raise
                raise SigningHookRefused(f"registration failed: {type(ex).__name__}: {str(ex)[:120]}") from ex
            # 6. return only after registration
            e.update(ok=True, h=out["open_checkout_hash"][:16], returned=True, t1=time.time())
            log(e)
            return out
        except Exception as ex:  # noqa: BLE001   (refusals and errors of the original signing function alike)
            e.update(ok=False, returned=False, error=f"{type(ex).__name__}: {str(ex)[:200]}", t1=time.time())
            log(e)
            raise

    wrapped._sign_hook_g = True
    wrapped.events = []
    wrapped.test_points = tp                  # tests only (empty in agent / surface processes)
    wrapped.orig = orig
    wrapped.unresolved = unresolved           # message K: aborts still to be delivered (inspected by tests)
    MT.assemble_and_sign_mandates = wrapped
    return wrapped
