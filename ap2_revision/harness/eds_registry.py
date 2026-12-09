"""Mandate state registry with an explicit state machine (new file; r3_status.py is left unchanged).

Used by the deterministic tests (exp5) and the micro-benchmark (exp4). The live pilot's Registry in
exp2_live_driver.py wrote any status string directly; this module is the reference for what EDS and EDR are allowed to do.

States: active, suspended, revoked, expired.  revoked and expired are terminal.
Each entry is keyed by the open checkout mandate hash (the value the settlement gate checks), carries the mandate's
`exp`, and an `epoch` that increases on every transition.

Transitions (policy "EDS"):
    active    --suspend-->  suspended        (change event; any trusted-surface event, no user signature needed)
    suspended --resume-->   active           (requires a user-signed resume request bound to hash + epoch + nonce)
    active|suspended --revoke--> revoked     (change event in EDR, cancel in EDS, or new mandate approved)
    any non-terminal --(now > exp)--> expired (evaluated on every read and write)
Policy "EDR" has no suspend/resume: only active --revoke--> revoked.

Invariants checked by the tests:
    I1 terminal states are never left; resume of revoked/expired is refused
    I2 resume never changes the mandate: the entry's hash and exp are fixed at registration (no widening)
    I3 resume needs a valid ES256 signature by the registered user key over {hash, epoch, nonce, action, iat}
    I4 a resume request is single-use and bound to the current epoch (no replay after later transitions)
    I5 the gate accepts a payment only if the snapshot it verified says active (gate side, r3v2 StatusGateV2)
"""
from __future__ import annotations

import json
import threading
import time
import uuid

from jwcrypto import jwk, jws

TERMINAL = {"revoked", "expired"}


class TransitionRefused(Exception):
    pass


class MandateRegistry:
    def __init__(self, server, policy: str = "EDS", user_pub: jwk.JWK | None = None, max_req_age_s: float = 60.0):
        assert policy in ("EDS", "EDR")
        self.srv = server                    # r3_status.StatusServer: its .status dict is what snapshots publish
        self.policy = policy
        self.user_pub = user_pub
        self.max_req_age_s = max_req_age_s
        self.meta: dict[str, dict] = {}      # hash -> {"exp", "epoch"}
        self.used_nonces: set[str] = set()
        self.log: list[tuple] = []           # (wall, seq_after_write, hash, from, to, why)
        self.lock = threading.Lock()

    # -- helpers ------------------------------------------------------------------------------------------
    def _now(self):
        return time.time()

    def _expire_if_due(self, h):
        m = self.meta[h]
        if self.srv.status.get(h) not in TERMINAL and self._now() > m["exp"]:
            self._write(h, "expired", "exp passed")

    def _write(self, h, to, why):
        with self.srv.lock:
            frm = self.srv.status.get(h)
            self.srv.status[h] = to
            if to == "revoked":
                self.srv.revoked_at[h] = time.time()
            seq = self.srv.seq
        self.meta[h]["epoch"] += 1
        self.log.append((time.time(), seq, h, frm, to, why))

    def state(self, h):
        with self.lock:
            if h in self.meta:
                self._expire_if_due(h)
            return self.srv.status.get(h, "unknown")

    # -- operations ---------------------------------------------------------------------------------------
    def register(self, h: str, exp: float):
        with self.lock:
            if h in self.meta:
                raise TransitionRefused("already registered")
            self.meta[h] = {"exp": float(exp), "epoch": 0}
            self._write(h, "active", "approved on trusted surface")

    def suspend(self, h, why="change event"):
        if self.policy != "EDS":
            raise TransitionRefused("policy has no suspend")
        with self.lock:
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if st != "active":
                raise TransitionRefused(f"suspend from {st}")
            self._write(h, "suspended", why)

    def revoke(self, h, why="revoke"):
        with self.lock:
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if st in TERMINAL or st is None:
                raise TransitionRefused(f"revoke from {st}")
            self._write(h, "revoked", why)

    def epoch(self, h):
        with self.lock:
            return self.meta[h]["epoch"]

    def resume(self, request_jws: str):
        """request_jws: compact JWS signed by the user key over {hash, epoch, nonce, action:'resume', iat}."""
        if self.policy != "EDS":
            raise TransitionRefused("policy has no resume")
        try:
            t = jws.JWS()
            t.deserialize(request_jws)
            t.verify(self.user_pub)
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
                raise TransitionRefused("epoch mismatch (request made for an earlier state)")
            self._expire_if_due(h)
            st = self.srv.status.get(h)
            if st != "suspended":
                raise TransitionRefused(f"resume from {st}")
            self.used_nonces.add(p["nonce"])
            self._write(h, "active", "user-signed resume")


def sign_resume(user_key: jwk.JWK, h: str, epoch: int, nonce: str | None = None, iat: float | None = None,
                action: str = "resume") -> str:
    payload = {"hash": h, "epoch": epoch, "nonce": nonce or uuid.uuid4().hex, "action": action,
               "iat": time.time() if iat is None else iat}
    s = jws.JWS(json.dumps(payload).encode())
    s.add_signature(user_key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "eds-resume+jwt"}))
    return s.serialize(compact=True)
