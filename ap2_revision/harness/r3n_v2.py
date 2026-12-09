"""Message D / D1-D2: R3n variants and the versioned status authority (new file; r3n_status.py is left unchanged).

What the existing R3n (F0, r3n_status.BoundGate) orders, at code level:
  NonceStatusServer.bound() increments ONE server-wide counter `seq` for every RESPONSE it signs (not for every state
  change). BoundGate keeps ONE `newest_seq` for the whole gate and rejects any response with seq < newest_seq.
  Invariant provided: "monotonic reads per gate over response-generation order": once the gate accepted a response
  generated at position s, it never accepts a response generated earlier, for ANY mandate. The security-relevant
  consequence is per-mandate: the gate never accepts an older view of mandate m after a newer view of m. Everything
  else it orders (two responses that show the SAME state of m; responses about different mandates) carries no
  authorization meaning and is what produced the concurrent false rejects (exp5i: 21/200).
  F0 also uses `observed_at` = time the response was SIGNED, so a lagging replica that signs now is indistinguishable
  from the primary (no state-freshness check).

F1 BoundGateF1: same server responses, the `newest_seq` check is kept per mandate instead of per gate.
F2 BoundGateV2 + VersionedStatusServer (/bound2): request freshness and state version are separated.
  request freshness  : gate nonce (single use, consumed on verify), echo of nonce, mandate id and session id;
                       issued_at age <= max_age
  state version      : per-mandate `ver` (increments on every state write of that mandate; the EDS epoch is the
                       registry's count of the same writes) and `state_as_of` (time the SERVING node's state was known
                       current: now for the primary, last sync time for a replica); state_as_of age <= max_age;
                       per-mandate no regression: ver >= highest ver this gate accepted for that mandate (EQUAL allowed:
                       independent concurrent responses about the same version are all valid)
  binding (optional) : expect_ver: accept only if ver == the version an earlier stage authorized (CP -> settlement)
  integrity          : ES256 with the pinned status key; fail closed on any error
The authority also offers an atomic check-and-reserve ledger for consume-once (D2): /reserve, /commit, /release.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request

from jwcrypto import jwk, jws

from r3n_status import BoundGate, NonceStatusServer


class VersionedStatus(dict):
    """status dict whose every write bumps the mandate's version and the server revision (writers hold srv.lock)."""

    def __init__(self, srv, init=None, ver=None):
        super().__init__(init or {})
        self.srv = srv
        self.ver = dict(ver or {})

    def __setitem__(self, k, v):
        super().__setitem__(k, v)
        self.ver[k] = self.ver.get(k, 0) + 1
        self.srv.rev += 1
        self.srv.persist()


class VersionedStatusServer(NonceStatusServer):
    """Primary status authority. Serves /status (R3a+), /bound (F0/F1 payload) and /bound2 (F2 payload), plus the
    consume-once ledger. key: pass a key object to keep the signing key across a restart (key store stand-in);
    state_file: persist status, versions, revision, kinds and ledger (atomic replace) so a restart can recover."""

    def __init__(self, port, key=None, state_file=None, node="primary"):
        # Windows/stdlib default listen backlog is 5; with 20-50 simultaneous checks connections were refused
        # (URLError) before any verification ran. Same server for F0/F1/F2, so the change applies to all variants.
        import http.server  # noqa: PLC0415
        http.server.ThreadingHTTPServer.request_queue_size = 256
        super().__init__(port)
        if key is not None:
            self.key = key
            self.pub = jwk.JWK.from_json(key.export_public())
        self.node, self.state_file, self.rev = node, state_file, 0
        self.kind: dict[str, str] = {}               # mandate -> one_time | recurring (from the signed constraints)
        self.cp_ver: dict[str, int] = {}             # mandate -> version authorized at the CP (token issuance)
        self.ledger: dict[str, dict] = {}            # mandate -> {tx: {"state": reserved|committed, ...}}
        self.post_delay_s = 0.0                      # delay AFTER signing (response in flight while state changes)
        self.restored = False
        self._loading = True
        st, ver = {}, {}
        if state_file and os.path.exists(state_file):
            d = json.load(open(state_file, encoding="utf-8"))
            st, ver, self.rev = d["status"], d["ver"], d["rev"]
            self.kind, self.cp_ver, self.ledger = d["kind"], d["cp_ver"], d["ledger"]
            self.restored = True
        self.status = VersionedStatus(self, st, ver)
        self._loading = False
        try:                                         # Windows default backlog is 5: concurrent checks would be refused
            self.httpd.socket.listen(256)
        except OSError:
            pass
        srv = self
        base = self.httpd.RequestHandlerClass

        class H(base):
            def do_GET(self):
                if self.path.startswith("/bound?"):            # F0/F1 payload (same as NonceStatusServer) + post delay
                    with srv.lock:
                        srv.requests += 1
                        mode, delay, override = srv.mode, srv.delay_s, srv.bound_override
                    if mode == "delay" and delay:
                        time.sleep(delay)
                    if mode == "down":
                        self.send_response(503); self.end_headers(); return
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    body = override if override is not None else srv.bound(q["id"][0], q["nonce"][0])
                    if srv.post_delay_s:
                        time.sleep(srv.post_delay_s)
                    return self._send(200, body)
                if self.path.startswith("/bound2"):
                    with srv.lock:
                        srv.requests += 1
                        mode, delay = srv.mode, srv.delay_s
                        override = srv.bound_override
                    if mode == "delay" and delay:
                        time.sleep(delay)
                    if mode == "down":
                        self.send_response(503); self.end_headers(); return
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    body = override if override is not None else srv.bound2(q["id"][0], q["nonce"][0], q.get("sid", [""])[0])
                    if srv.post_delay_s:
                        time.sleep(srv.post_delay_s)
                    return self._send(200, body)
                return super().do_GET()

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                d = json.loads(self.rfile.read(n) or b"{}")
                path = urllib.parse.urlparse(self.path).path
                if srv.mode == "down":
                    return self._send(503, b"{}")
                fn = {"/reserve": srv.reserve, "/commit": srv.commit, "/release": srv.release,
                      "/note_cp": srv.note_cp}.get(path)
                if not fn:
                    return self._send(404, b"{}")
                return self._send(200, json.dumps(fn(**d)).encode())

            def _send(self, code, body):
                self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
        self.httpd.RequestHandlerClass = H

    # ---- persistence -------------------------------------------------------------------------------------
    def persist(self):
        if self.state_file and not getattr(self, "_loading", True):
            tmp = self.state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"status": dict(self.status), "ver": self.status.ver, "rev": self.rev, "kind": self.kind,
                           "cp_ver": self.cp_ver, "ledger": self.ledger}, f)
                f.flush(); os.fsync(f.fileno())
            os.replace(tmp, self.state_file)

    def register(self, ids, kind="one_time"):
        with self.lock:
            for i in ids:
                self.kind[i] = kind
                self.status[i] = "active"

    def set_state(self, mid, st):
        with self.lock:
            self.status[mid] = st
            if not hasattr(self, "state_t_lin"):
                self.state_t_lin = {}
            self.state_t_lin[(mid, st)] = time.time()      # time of the write, taken inside the authority lock

    # ---- F2 response -------------------------------------------------------------------------------------
    def view(self, mid):
        """(status, ver, rev, state_as_of) as this node knows it. Caller holds the lock."""
        return self.status.get(mid, "unknown"), self.status.ver.get(mid, 0), self.rev, time.time()

    def bound2(self, mid, nonce, sid="", issued_at=None, state_as_of=None, ver=None, status=None) -> bytes:
        with self.lock:
            st, v, rev, as_of = self.view(mid)
        now = time.time()
        payload = {"id": mid, "sid": sid, "nonce": nonce, "status": st if status is None else status,
                   "ver": v if ver is None else ver, "rev": rev, "node": self.node,
                   "state_as_of": as_of if state_as_of is None else state_as_of,
                   "issued_at": now if issued_at is None else issued_at}
        s = jws.JWS(json.dumps(payload).encode())
        s.add_signature(self.key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "status-bound2+jwt"}))
        return s.serialize(compact=True).encode()

    # ---- consume-once ledger (atomic with the state check: one lock) ---------------------------------------
    def note_cp(self, id, ver):  # noqa: A002
        with self.lock:
            self.cp_ver[id] = int(ver)
            self.persist()
        return {"ok": True}

    def reserve(self, id, tx, expect_ver=None, use_cp_ver=True):  # noqa: A002
        """Atomically: state active, version unchanged since the CP authorized it, and (one_time) not yet consumed by
        another transaction. Same tx again: idempotent (returns the stored outcome, never a second reservation)."""
        with self.lock:
            st, v = self.status.get(id, "unknown"), self.status.ver.get(id, 0)
            led = self.ledger.setdefault(id, {})
            if tx in led:
                return {"ok": False, "reason": f"duplicate_{led[tx]['state']}", "prior": led[tx], "ver": v}
            if st != "active":
                return {"ok": False, "reason": f"status_{st}", "ver": v}
            want = expect_ver if expect_ver is not None else (self.cp_ver.get(id) if use_cp_ver else None)
            if want is not None and int(want) != v:
                return {"ok": False, "reason": "version_changed_since_authorization", "ver": v, "authorized_ver": want}
            if self.kind.get(id, "one_time") == "one_time" and any(e["state"] in ("reserved", "committed") for e in led.values()):
                return {"ok": False, "reason": "consumed", "ver": v}
            led[tx] = {"state": "reserved", "t": time.time(), "ver": v}
            self.persist()
            return {"ok": True, "ver": v, "t_lin": led[tx]["t"]}     # t_lin: taken inside the authority lock

    def commit(self, id, tx, result=None):  # noqa: A002
        with self.lock:
            e = self.ledger.get(id, {}).get(tx)
            if not e or e["state"] != "reserved":
                return {"ok": False, "reason": "no_reservation"}
            e.update(state="committed", t_commit=time.time(), result=result)
            self.persist()
            return {"ok": True}

    def release(self, id, tx):  # noqa: A002
        with self.lock:
            e = self.ledger.get(id, {}).get(tx)
            if not e or e["state"] != "reserved":
                return {"ok": False, "reason": "no_reservation"}
            del self.ledger[id][tx]
            self.persist()
            return {"ok": True}


class ReplicaStatusServer(VersionedStatusServer):
    """Honest replica: same signing key (it is a legitimate node), serves the state copied at the last sync.
    F0 /bound payload: seq continues from the primary's seq at sync time, observed_at = now (as F0 code does)."""

    def __init__(self, port, primary: VersionedStatusServer):
        super().__init__(port, key=primary.key, node="replica")
        self.primary, self.synced_at = primary, None

    def sync(self):
        with self.primary.lock:
            st, ver, rev, seq = dict(self.primary.status), dict(self.primary.status.ver), self.primary.rev, self.primary.seq
        with self.lock:
            dict.clear(self.status); dict.update(self.status, st)
            self.status.ver = ver; self.rev = rev; self.seq = seq
            self.synced_at = time.time()

    def view(self, mid):
        return self.status.get(mid, "unknown"), self.status.ver.get(mid, 0), self.rev, self.synced_at or 0.0


class BoundGateF1(BoundGate):
    """F1: F0 with the no-regression check kept per mandate."""
    policy = "R3n-F1"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.newest_by_id: dict[str, int] = {}

    def verify(self, tok, nonce, mid, t0=None):
        """Identical to BoundGate.verify except that `newest_seq` is looked up and updated per mandate."""
        ms = round((time.perf_counter() - t0) * 1000, 3) if t0 else None
        with self.lock:
            was_pending = nonce in self.pending
            self.pending.discard(nonce)
        if not was_pending:
            return False, {"reason": "nonce_not_pending", "ms": ms}
        try:
            t = jws.JWS(); t.deserialize(tok); t.verify(self.pub)
            p = json.loads(t.payload)
        except Exception as e:  # noqa: BLE001
            return False, {"reason": "bad_signature", "error": type(e).__name__, "ms": ms}
        if p.get("nonce") != nonce:
            return False, {"reason": "response_not_bound_to_request", "ms": ms}
        if p.get("id") != mid:
            return False, {"reason": "response_for_other_mandate", "ms": ms}
        age = time.time() - float(p["observed_at"])
        if age > self.max_age_s:
            return False, {"reason": "status_stale", "age_s": round(age, 3), "ms": ms}
        with self.lock:
            newest = self.newest_by_id.get(mid, -1)
            if int(p["seq"]) < newest:
                return False, {"reason": "status_regressed", "seq": p["seq"], "newest_seq": newest, "ms": ms}
            self.newest_by_id[mid] = int(p["seq"])
        ok = p["status"] == "active"
        return ok, {"reason": "active" if ok else f"status_{p['status']}", "seq": p["seq"], "ms": ms}


class BoundGateV2:
    """F2 gate (see module doc)."""
    policy = "R3n-F2"

    def __init__(self, url, pub, max_age_s=1.0, timeout_s=1.0, name="gate", sid=None):
        self.url, self.pub, self.max_age_s, self.timeout_s, self.name = url, pub, max_age_s, timeout_s, name
        self.sid = sid or secrets.token_hex(8)
        self.pending: set[str] = set()
        self.highest_ver: dict[str, int] = {}
        self.lock = threading.Lock()
        self.net_requests = self.net_errors = 0

    def config(self):
        return {"policy": self.policy, "max_age_s": self.max_age_s, "timeout_s": self.timeout_s, "nonce_single_use": True,
                "session_bound": True, "state_freshness": "state_as_of", "no_regression": "per-mandate version, equal allowed",
                "fail_closed_on_error": True}

    def new_nonce(self):
        n = secrets.token_urlsafe(16)
        with self.lock:
            self.pending.add(n)
        return n

    def verify(self, tok, nonce, mid, t0=None, expect_ver=None, sid=None):
        ms = round((time.perf_counter() - t0) * 1000, 3) if t0 else None
        with self.lock:
            was = nonce in self.pending
            self.pending.discard(nonce)
        if not was:
            return False, {"reason": "nonce_not_pending", "ms": ms}
        try:
            t = jws.JWS(); t.deserialize(tok); t.verify(self.pub)
            p = json.loads(t.payload)
        except Exception as e:  # noqa: BLE001
            return False, {"reason": "bad_signature", "error": type(e).__name__, "ms": ms}
        if p.get("nonce") != nonce:
            return False, {"reason": "response_not_bound_to_request", "ms": ms}
        if p.get("id") != mid:
            return False, {"reason": "response_for_other_mandate", "ms": ms}
        if p.get("sid") != (sid or self.sid):
            return False, {"reason": "response_for_other_session", "ms": ms}
        now = time.time()
        if now - float(p["issued_at"]) > self.max_age_s:
            return False, {"reason": "response_stale", "age_s": round(now - float(p["issued_at"]), 3), "ms": ms}
        if now - float(p["state_as_of"]) > self.max_age_s:
            return False, {"reason": "state_stale", "state_age_s": round(now - float(p["state_as_of"]), 3), "ms": ms}
        v = int(p["ver"])
        with self.lock:
            if v < self.highest_ver.get(mid, -1):
                return False, {"reason": "version_regressed", "ver": v, "highest": self.highest_ver[mid], "ms": ms}
            self.highest_ver[mid] = max(v, self.highest_ver.get(mid, -1))
        if expect_ver is not None and v != int(expect_ver):
            return False, {"reason": "version_changed_since_authorization", "ver": v, "expect_ver": expect_ver, "ms": ms}
        ok = p["status"] == "active"
        return ok, {"reason": "active" if ok else f"status_{p['status']}", "ver": v, "node": p.get("node"),
                    "state_age_s": round(now - float(p["state_as_of"]), 3), "ms": ms}

    def fetch(self, mid, nonce, base=None):
        u = f"{base or self.url}?id={urllib.parse.quote(mid)}&nonce={nonce}&sid={self.sid}"
        with urllib.request.urlopen(u, timeout=self.timeout_s) as r:
            return r.read().decode()

    def check(self, mid, expect_ver=None, base=None):
        t0 = time.perf_counter()
        nonce = self.new_nonce()
        try:
            tok = self.fetch(mid, nonce, base)
            with self.lock:
                self.net_requests += 1
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.pending.discard(nonce); self.net_errors += 1
            return False, {"reason": "status_unavailable", "error": type(e).__name__,
                           "detail": str(getattr(e, "reason", e))[:120],
                           "ms": round((time.perf_counter() - t0) * 1000, 3)}
        return self.verify(tok, nonce, mid, t0, expect_ver=expect_ver)


def http_post(url, body, timeout=2.0):
    r = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        return json.loads(resp.read() or b"{}")
