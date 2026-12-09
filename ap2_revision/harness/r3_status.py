"""R3: status-list revocation for open mandates, as proposed in AP2 Issue #386 (not our contribution).

Issue #386 (google-agentic-commerce/AP2, opened 2026-10-21) proposes an SD-JWT VC Status List, a verifier
obligation to check revocation status and fail closed, and, in the discussion, a short-TTL cache whose clock
starts at the issuer's observation time (observed_at), with failed refreshes never extending a positive status.
This module is a minimal local realisation for measurement only:

  StatusServer  issuer-side status service. Signs every snapshot (ES256 JWS) with observed_at and a sequence
                number. Fault modes: none | delay | down (HTTP 503) | stale (replays the bytes of a snapshot
                captured earlier, i.e. a validly signed but old status).
  StatusGate    verifier-side check placed in front of an AP2 verifier (sidecar; AP2 code is not modified).
                Policies:
                  R0   no status check (AP2 as is)
                  R3a  fetch status on every check; verify signature; fail closed on fetch error;
                       no freshness bound on observed_at
                  R3b  background refresh every refresh_s; lookup uses the last good snapshot whatever its age;
                       a failed refresh keeps the previous snapshot (the behaviour Issue #386 warns about)
                  R3c  background refresh every refresh_s; lookup fails closed unless now - observed_at <= ttl_s;
                       an older snapshot never replaces a newer one (observed_at starts the clock, Issue #386)
Configured TTL / refresh periods are parameters, not measured revocation delays.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from jwcrypto import jwk, jws


class StatusServer:
    def __init__(self, port: int):
        self.key = jwk.JWK.generate(kty="EC", crv="P-256")
        self.pub = jwk.JWK.from_json(self.key.export_public())
        self.port = port
        self.status: dict[str, str] = {}
        self.revoked_at: dict[str, float] = {}     # wall-clock time the revocation was committed
        self.seq = 0
        self.mode, self.delay_s, self.stale_bytes = "none", 0.0, None
        self.lock = threading.Lock()
        self.requests = 0
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                pass

            def do_GET(self):
                with srv.lock:
                    srv.requests += 1
                    mode, delay, stale = srv.mode, srv.delay_s, srv.stale_bytes
                if mode == "delay" and delay:
                    time.sleep(delay)
                if mode == "down":
                    self.send_response(503); self.end_headers(); return
                body = stale if (mode == "stale" and stale) else srv.snapshot()
                self.send_response(200)
                self.send_header("Content-Type", "application/jose")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()

    def snapshot(self) -> bytes:
        with self.lock:
            self.seq += 1
            payload = {"statuses": dict(self.status), "observed_at": time.time(), "seq": self.seq}
        s = jws.JWS(json.dumps(payload).encode())
        s.add_signature(self.key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "statuslist+jwt"}))
        return s.serialize(compact=True).encode()

    def register(self, ids):
        with self.lock:
            for i in ids:
                self.status[i] = "active"

    def revoke(self, ids) -> float:
        with self.lock:
            t = time.time()
            for i in ids:
                self.status[i] = "revoked"
                self.revoked_at[i] = t
        return t

    def set_fault(self, mode: str, delay_s: float = 0.0, capture_stale: bool = False):
        with self.lock:
            self.mode, self.delay_s = mode, delay_s
        if capture_stale:
            self.stale_bytes = self.snapshot()


class StatusGate:
    def __init__(self, policy: str, url: str, pub: jwk.JWK, timeout_s=1.0, refresh_s=2.0, ttl_s=1.0, name="gate"):
        self.policy, self.url, self.pub, self.name = policy, url, pub, name
        self.timeout_s, self.refresh_s, self.ttl_s = timeout_s, refresh_s, ttl_s
        self.cache = None                     # (statuses, observed_at, seq)
        self.last_refresh_wall = 0.0
        self.net_requests = self.net_bytes = self.net_errors = 0
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self.refresh_event = threading.Event()
        if policy in ("R3b", "R3c"):
            self._fetch_into_cache()
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()

    def config(self) -> dict:
        return {"policy": self.policy, "timeout_s": self.timeout_s,
                "refresh_s": self.refresh_s if self.policy in ("R3b", "R3c") else None,
                "ttl_s": self.ttl_s if self.policy == "R3c" else None,
                "fail_closed_on_error": self.policy in ("R3a", "R3c"),
                "freshness_bound_on_observed_at": self.policy == "R3c"}

    def stop(self):
        self._stop.set()

    def _fetch(self):
        with self.lock:
            self.net_requests += 1
        req = urllib.request.Request(self.url, method="GET")
        with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
            body = r.read()
        with self.lock:
            self.net_bytes += len(body) + len(self.url) + 64       # rough request overhead
        t = jws.JWS()
        t.deserialize(body.decode())
        t.verify(self.pub)                                          # raises on a bad signature
        p = json.loads(t.payload)
        return p["statuses"], float(p["observed_at"]), int(p["seq"])

    def _fetch_into_cache(self):
        try:
            snap = self._fetch()
        except Exception:  # noqa: BLE001
            with self.lock:
                self.net_errors += 1
            return False
        with self.lock:
            if self.policy == "R3c" and self.cache and snap[1] < self.cache[1]:
                return False                                       # never move backwards in observed_at
            self.cache = snap
            self.last_refresh_wall = time.time()
        self.refresh_event.set()
        return True

    def _loop(self):
        while not self._stop.wait(self.refresh_s):
            self._fetch_into_cache()

    def check(self, mandate_id: str) -> tuple[bool, dict]:
        t0 = time.perf_counter()
        now = time.time()
        if self.policy == "R0":
            return True, {"reason": "no_status_check", "ms": 0.0}
        if self.policy == "R3a":
            try:
                statuses, obs, seq = self._fetch()
            except Exception as e:  # noqa: BLE001
                with self.lock:
                    self.net_errors += 1
                return False, {"reason": "status_unavailable", "error": type(e).__name__,
                               "ms": round((time.perf_counter() - t0) * 1000, 3)}
        else:
            with self.lock:
                c = self.cache
            if c is None:
                return False, {"reason": "no_status_cached", "ms": round((time.perf_counter() - t0) * 1000, 3)}
            statuses, obs, seq = c
            if self.policy == "R3c" and now - obs > self.ttl_s:
                return False, {"reason": "status_stale", "age_s": round(now - obs, 3), "seq": seq,
                               "ms": round((time.perf_counter() - t0) * 1000, 3)}
        st = statuses.get(mandate_id, "unknown")
        ok = st == "active"
        return ok, {"reason": "active" if ok else f"status_{st}", "observed_at": obs, "age_s": round(now - obs, 3),
                    "seq": seq, "ms": round((time.perf_counter() - t0) * 1000, 3)}
