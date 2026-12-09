"""R3n: request-bound status check (default freshness policy from 2026-12-09, researcher item 3).

Server: StatusServer (r3_status, unchanged) plus /bound?id=..&nonce=.. which signs
{id, status, nonce, observed_at, seq} with the status key (ES256).
Gate:   for each check a fresh random nonce is generated and remembered as pending; the response is accepted only if
        - the signature verifies,
        - nonce == the nonce of THIS check and it is still pending (single use -> no reuse, no replay, no swap),
        - id == the mandate asked about,
        - now - observed_at <= max_age_s (late arrival -> stale),
        - seq is not older than the newest seq this gate accepted (ordering),
        - status == "active".
        Any error, timeout or mismatch -> refuse (fail closed).
The snapshot policy R3a+ (r3v2_status.StatusGateV2) is kept unchanged as a comparison condition.
Limit kept: the check is not atomic with the processor's commit (window measured ~0.4 s in exp5b).
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.parse
import urllib.request

from jwcrypto import jws

from r3_status import StatusServer


class NonceStatusServer(StatusServer):
    def __init__(self, port):
        super().__init__(port)
        srv = self
        base_handler = self.httpd.RequestHandlerClass
        self.bound_override = None          # bytes to serve instead (stale replica / attacker), for tests

        class H(base_handler):
            def do_GET(self):
                if not self.path.startswith("/bound"):
                    return super().do_GET()
                with srv.lock:
                    srv.requests += 1
                    mode, delay = srv.mode, srv.delay_s
                    override = srv.bound_override
                if mode == "delay" and delay:
                    time.sleep(delay)
                if mode == "down":
                    self.send_response(503); self.end_headers(); return
                if override is not None:
                    body = override
                else:
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    body = srv.bound(q["id"][0], q["nonce"][0])
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
        self.httpd.RequestHandlerClass = H

    def bound(self, mid, nonce, observed_at=None, seq=None) -> bytes:
        with self.lock:
            self.seq += 1
            payload = {"id": mid, "status": self.status.get(mid, "unknown"), "nonce": nonce,
                       "observed_at": time.time() if observed_at is None else observed_at,
                       "seq": self.seq if seq is None else seq}
        s = jws.JWS(json.dumps(payload).encode())
        s.add_signature(self.key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "status-bound+jwt"}))
        return s.serialize(compact=True).encode()


class BoundGate:
    policy = "R3n"

    def __init__(self, url, pub, max_age_s=1.0, timeout_s=1.0, name="gate"):
        self.url, self.pub, self.max_age_s, self.timeout_s, self.name = url, pub, max_age_s, timeout_s, name
        self.pending: set[str] = set()
        self.newest_seq = -1
        self.lock = threading.Lock()
        self.net_requests = self.net_bytes = self.net_errors = 0

    def config(self):
        return {"policy": "R3n", "max_age_s": self.max_age_s, "timeout_s": self.timeout_s, "nonce_single_use": True,
                "no_regression": True, "fail_closed_on_error": True}

    def new_nonce(self) -> str:
        n = secrets.token_urlsafe(16)
        with self.lock:
            self.pending.add(n)
        return n

    def verify(self, tok: str, nonce: str, mid: str, t0=None) -> tuple[bool, dict]:
        """Verify one response for the check that issued `nonce`. Consumes the nonce whatever the outcome."""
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
            if int(p["seq"]) < self.newest_seq:
                return False, {"reason": "status_regressed", "seq": p["seq"], "newest_seq": self.newest_seq, "ms": ms}
            self.newest_seq = int(p["seq"])
        ok = p["status"] == "active"
        return ok, {"reason": "active" if ok else f"status_{p['status']}", "observed_at": p["observed_at"],
                    "age_s": round(age, 3), "seq": p["seq"], "ms": ms}

    def check(self, mid: str) -> tuple[bool, dict]:
        t0 = time.perf_counter()
        nonce = self.new_nonce()
        try:
            with urllib.request.urlopen(f"{self.url}?id={urllib.parse.quote(mid)}&nonce={nonce}", timeout=self.timeout_s) as r:
                body = r.read()
            with self.lock:
                self.net_requests += 1; self.net_bytes += len(body)
            tok = body.decode()
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.pending.discard(nonce); self.net_errors += 1
            return False, {"reason": "status_unavailable", "error": type(e).__name__,
                           "ms": round((time.perf_counter() - t0) * 1000, 3)}
        return self.verify(tok, nonce, mid, t0)

    def stop(self):
        pass
