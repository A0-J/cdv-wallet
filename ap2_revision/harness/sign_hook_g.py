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

    def wrapped(mandate_request):
        ident = dict(identity_fn())
        e = {"t0": time.time(), "identity": ident, "pid": os.getpid(), "steps": []}
        step = lambda name, **kw: e["steps"].append({"step": name, "t": time.time(), **kw})  # noqa: E731
        try:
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
                # 4.+5. authority: task state, generation, identity, scope -> register (atomic)
                body = {**ident, "open_checkout": chk, "open_payment": pay}
                hint = (mandate_request or {}).get("approval_id") if isinstance(mandate_request, dict) else None
                if hint:
                    body["aid"] = hint
                try:
                    r = _http("POST", f"{authority_url}/register_signed", body)
                except Exception as ex:  # noqa: BLE001
                    step("register", ok=False, error=type(ex).__name__)
                    raise SigningHookRefused(f"authority unavailable at registration: {type(ex).__name__}") from ex
                step("register", ok=bool(r.get("ok")), reason=r.get("reason"), gen=r.get("gen"))
                if not r.get("ok"):
                    raise SigningHookRefused(f"registration refused: {r.get('reason')}")
            except Exception as ex:  # noqa: BLE001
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
    MT.assemble_and_sign_mandates = wrapped
    return wrapped
