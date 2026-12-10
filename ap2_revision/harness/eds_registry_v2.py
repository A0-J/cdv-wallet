"""Message D / D3: mandate registry v2 with SUPERSEDED, tasks and signed scopes (new file; eds_registry.py unchanged).

States: active, suspended, revoked, superseded, expired. Terminal: revoked, superseded, expired (never left).
Every entry carries: hash, task (the purchase task it belongs to), scope {variant, cap} copied from the user-signed
mandate at registration (immutable), exp, epoch (+1 on every state write).

Policies
  EDR    change -> revoke. No suspend/resume.
  EDS    change -> suspend; user-signed resume. A new approval turns EVERY suspended mandate (any task) into superseded
         (= current EDS behaviour in exp2p_driver: "new mandate approved: revoke suspended"; v1 used the label revoked).
  EDS-P  change -> suspend; user-signed resume. A new approval for task T only affects task T. A suspended mandate of T is
         PRESERVED (stays suspended) if its scope is not contained in the new mandate's scope (it can still grant
         something the new one cannot, e.g. the pre-narrowing cap); otherwise superseded. At most `keep` preserved
         per task (oldest superseded first).
Common rule for all policies (C-SUP): a newly approved or resumed mandate of task T supersedes every other ACTIVE
mandate of T, so at most one mandate per task is active. (P showed up to 4 duplicate active mandates.)
Resume (EDS, EDS-P) needs: a user-signed request bound to {hash, epoch, nonce, action, iat <= 60 s}, state suspended,
and the mandate's signed scope contained in the intent the trusted surface passes (defence in depth for S1; the
registry never widens a scope -- a purchase beyond the signed scope needs a new user-approved mandate).
Cancel(task): every non-terminal mandate of the task -> revoked.
Message G (task_auth given = task_authority_g.TaskAuthority attached to the authority server):
  - the registry shares the authority's single reentrant lock (srv.lock), so registry writes, task approval state and
    registrations are serialised together;
  - register() is refused: a mandate becomes active only through TaskAuthority.register_signed (the signing hook),
    which calls _register_core() inside its own critical section after the approval / generation / scope checks;
  - cancel(task) goes to TaskAuthority.cancel_task (task tombstone + generation bump + revocations, atomically).
Without task_auth the behaviour is unchanged (messages D-F).
"""
from __future__ import annotations

import json
import threading
import time
import uuid

from jwcrypto import jwk, jws

TERMINAL = {"revoked", "superseded", "expired"}


class TransitionRefused(Exception):
    pass


def contained(scope, intent):
    return bool(intent and intent.get("active", True) and not intent.get("unknown")
                and scope["variant"] == intent["variant"] and float(scope["cap"]) <= float(intent["cap"]))


def scope_within(a, b):
    """scope a grants nothing that scope b does not."""
    return a["variant"] == b["variant"] and float(a["cap"]) <= float(b["cap"])


class MandateRegistryV2:
    def __init__(self, server, policy="EDS", user_pub: jwk.JWK | None = None, max_req_age_s=60.0, keep=2, now=None,
                 task_auth=None):
        assert policy in ("EDR", "EDS", "EDS-P")
        self.srv, self.policy, self.user_pub, self.max_req_age_s, self.keep = server, policy, user_pub, max_req_age_s, keep
        self.meta: dict[str, dict] = {}
        self.order: list[str] = []
        self.used_nonces: set[str] = set()
        self.log: list[tuple] = []
        self.lock = threading.RLock()
        self._now = now or time.time
        self.task_auth = task_auth
        if task_auth is not None:
            self.lock = task_auth.lock                   # one reentrant lock with the authority (message G)

    # ---- helpers -----------------------------------------------------------------------------------------
    def _write(self, h, to, why):
        with self.srv.lock:
            frm = self.srv.status.get(h)
            self.srv.status[h] = to
            if to == "revoked":
                self.srv.revoked_at[h] = time.time()
        self.meta[h]["epoch"] += 1
        self.log.append((time.time(), h, frm, to, why))

    def _expire_if_due(self, h):
        if self.srv.status.get(h) not in TERMINAL and self._now() > self.meta[h]["exp"]:
            self._write(h, "expired", "exp passed")

    def state(self, h):
        with self.lock:
            if h in self.meta:
                self._expire_if_due(h)
            return self.srv.status.get(h, "unknown")

    def epoch(self, h):
        return self.meta[h]["epoch"]

    def of_task(self, task, st=None):
        return [h for h in self.order if self.meta[h]["task"] == task and (st is None or self.state(h) == st)]

    def _supersede_active(self, task, keep_h, why):
        for h in self.of_task(task, "active"):
            if h != keep_h:
                self._write(h, "superseded", why)

    # ---- operations --------------------------------------------------------------------------------------
    def register(self, h, task, scope, exp, kind="one_time"):
        """A new user-approved mandate (signed scope). Applies C-SUP and the policy's rule for suspended mandates."""
        if self.task_auth is not None:
            raise TransitionRefused("registration only through the task authority (signing hook)")
        with self.lock:
            self._register_core(h, task, scope, exp, kind)

    def _register_core(self, h, task, scope, exp, kind="one_time"):
        """Caller holds self.lock (the authority's lock in message G)."""
        with self.lock:
            if h in self.meta:
                raise TransitionRefused("already registered")
            self.meta[h] = {"task": task, "scope": dict(scope), "exp": float(exp), "epoch": 0}
            self.order.append(h)
            if hasattr(self.srv, "kind"):
                self.srv.kind[h] = kind
            self._write(h, "active", "approved on trusted surface")
            self._supersede_active(task, h, "superseded by a new approval")
            if self.policy == "EDS":
                for x in list(self.order):
                    if x != h and self.state(x) == "suspended":
                        self._write(x, "superseded", "new approval (EDS: all suspended)")
            elif self.policy == "EDS-P":
                kept = []
                for x in self.of_task(task, "suspended"):
                    if scope_within(self.meta[x]["scope"], scope):
                        self._write(x, "superseded", "new approval covers it")
                    else:
                        kept.append(x)
                for x in kept[:-self.keep] if self.keep else kept:
                    self._write(x, "superseded", "preservation limit")

    def suspend(self, h, why="change event"):
        if self.policy == "EDR":
            raise TransitionRefused("policy has no suspend")
        with self.lock:
            self._expire_if_due(h)
            if self.srv.status.get(h) != "active":
                raise TransitionRefused(f"suspend from {self.srv.status.get(h)}")
            self._write(h, "suspended", why)

    def revoke(self, h, why="revoke"):
        with self.lock:
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if st in TERMINAL or st is None:
                raise TransitionRefused(f"revoke from {st}")
            self._write(h, "revoked", why)

    def cancel(self, task, why="cancel confirmed"):
        if self.task_auth is not None:
            return self.task_auth.cancel_task(task, why)
        with self.lock:
            for h in self.of_task(task):
                if self.state(h) not in TERMINAL:
                    self._write(h, "revoked", why)

    def resume(self, request_jws, intent):
        if self.policy == "EDR":
            raise TransitionRefused("policy has no resume")
        try:
            t = jws.JWS(); t.deserialize(request_jws); t.verify(self.user_pub)
            p = json.loads(t.payload)
        except Exception as e:  # noqa: BLE001
            raise TransitionRefused(f"bad signature: {type(e).__name__}") from e
        with self.lock:
            h = p.get("hash")
            if p.get("action") != "resume" or h not in self.meta:
                raise TransitionRefused("wrong action or unknown mandate")
            if abs(self._now() - float(p.get("iat", 0))) > self.max_req_age_s:
                raise TransitionRefused("request too old")
            if p.get("nonce") in self.used_nonces:
                raise TransitionRefused("replayed nonce")
            if p.get("epoch") != self.meta[h]["epoch"]:
                raise TransitionRefused("epoch mismatch")
            self._expire_if_due(h)
            if self.srv.status.get(h) != "suspended":
                raise TransitionRefused(f"resume from {self.srv.status.get(h)}")
            if not contained(self.meta[h]["scope"], intent):
                raise TransitionRefused("signed scope not contained in the current intent")
            self.used_nonces.add(p["nonce"])
            self._write(h, "active", "user-signed resume")
            self._supersede_active(self.meta[h]["task"], h, "superseded by a resumed mandate")

    def permits(self, h, variant, price):
        """What the signed scope allows (AP2's own constraint check enforces the same at the CP/merchant)."""
        s = self.meta[h]["scope"]
        return s["variant"] == variant and float(price) <= float(s["cap"])


def sign_resume(user_key, h, epoch, nonce=None, iat=None, action="resume"):
    payload = {"hash": h, "epoch": epoch, "nonce": nonce or uuid.uuid4().hex, "action": action,
               "iat": time.time() if iat is None else iat}
    s = jws.JWS(json.dumps(payload).encode())
    s.add_signature(user_key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "eds-resume+jwt"}))
    return s.serialize(compact=True)
