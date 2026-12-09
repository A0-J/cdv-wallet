"""$0 controlled test of status-freshness policies (researcher item 3, 2026-12-09). Same for EDR and EDS: the gate only
reads a status; suspended and revoked are both non-active.

Policies
  R3a+   signed snapshot of all statuses (seq, observed_at); direct fetch per check; max_age 1.0 s; no regression
  R3n    request-bound: the gate sends a fresh random nonce and the mandate id; the server signs
         {id, status, nonce, observed_at}; the gate requires the nonce echo (a captured response cannot be replayed)
  R3c-T  TTL cache: background refresh every T/2, reject if the cached snapshot is older than T (T = 0.5, 1.0, 2.0 s)
Tests
  T1 replay: a response captured while the mandate was active is served again (network attacker or stale replica)
     d seconds after capture, after the mandate was suspended. Accepted?  d in {0.1, 0.3, 0.5, 0.8, 0.95, 1.2, 1.5}
  T2 exposure: suspend at t0 and check every 5 ms; exposure = time of the first rejection - t0.
  T3 check latency (ms) P50/P95/P99 over 300 checks, and status-server requests per check.
Writes results/exp5e_freshness/RESULTS.json (refuses to overwrite).
"""
from __future__ import annotations

import json
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk, jws  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402

OUT = HERE.parent / "results" / "exp5e_freshness"


class NonceStatusServer(StatusServer):
    """StatusServer plus a request-bound endpoint /bound?id=..&nonce=.. (the snapshot endpoint is unchanged)."""

    def __init__(self, port):
        super().__init__(port)
        srv = self
        base_handler = self.httpd.RequestHandlerClass

        class H(base_handler):
            def do_GET(self):
                if not self.path.startswith("/bound"):
                    return super().do_GET()
                with srv.lock:
                    srv.requests += 1
                    mode, stale = srv.mode, srv.bound_stale
                if mode == "stale" and stale:
                    body = stale
                else:
                    q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                    body = srv.bound(q["id"][0], q["nonce"][0])
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
                self.wfile.write(body)
        self.httpd.RequestHandlerClass = H
        self.bound_stale = None

    def bound(self, mid, nonce) -> bytes:
        with self.lock:
            self.seq += 1
            payload = {"id": mid, "status": self.status.get(mid, "unknown"), "nonce": nonce, "observed_at": time.time(),
                       "seq": self.seq}
        s = jws.JWS(json.dumps(payload).encode())
        s.add_signature(self.key, alg="ES256", protected=json.dumps({"alg": "ES256", "typ": "status-bound+jwt"}))
        return s.serialize(compact=True).encode()


class BoundGate:
    policy = "R3n"

    def __init__(self, url, pub, max_age_s=1.0, timeout_s=1.0):
        self.url, self.pub, self.max_age_s, self.timeout_s = url, pub, max_age_s, timeout_s

    def check(self, mid):
        t0 = time.perf_counter()
        nonce = secrets.token_urlsafe(16)
        try:
            with urllib.request.urlopen(f"{self.url}?id={urllib.parse.quote(mid)}&nonce={nonce}", timeout=self.timeout_s) as r:
                tok = r.read().decode()
            t = jws.JWS(); t.deserialize(tok); t.verify(self.pub)
            p = json.loads(t.payload)
        except Exception as e:  # noqa: BLE001
            return False, {"reason": "status_unavailable", "error": type(e).__name__}
        ms = round((time.perf_counter() - t0) * 1000, 3)
        if p.get("nonce") != nonce or p.get("id") != mid:
            return False, {"reason": "response_not_bound_to_request", "ms": ms}
        if time.time() - p["observed_at"] > self.max_age_s:
            return False, {"reason": "status_stale", "ms": ms}
        ok = p["status"] == "active"
        return ok, {"reason": "active" if ok else f"status_{p['status']}", "ms": ms}

    def stop(self):
        pass


def pct(xs, q):
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(q * len(xs)))], 3) if xs else None


def make_gate(name, srv, port):
    if name == "R3a+":
        return StatusGateV2("R3a+", f"http://127.0.0.1:{port}/status", srv.pub, max_age_s=1.0, timeout_s=1.0, name=name)
    if name == "R3n":
        return BoundGate(f"http://127.0.0.1:{port}/bound", srv.pub)
    ttl = float(name.split("-")[1])
    g = StatusGateV2("R3c", f"http://127.0.0.1:{port}/status", srv.pub, timeout_s=1.0, refresh_s=ttl / 2, ttl_s=ttl, name=name)
    return g


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    port = 8092
    srv = NonceStatusServer(port).start()
    policies = ["R3a+", "R3n", "R3c-0.5", "R3c-1.0", "R3c-2.0"]
    R = {"T1_replay": {}, "T2_exposure_s": {}, "T3": {}}
    for pol in policies:
        # T1 replay of a response captured while active
        acc = {}
        for d in (0.1, 0.3, 0.5, 0.8, 0.95, 1.2, 1.5):
            mid = f"t1_{pol}_{d}"
            srv.register([mid])
            g = make_gate(pol, srv, port)
            time.sleep(0.6 if pol.startswith("R3c") else 0.05)        # caches warm up
            g.check(mid)                                              # the gate has seen this mandate active
            srv.stale_bytes = srv.snapshot()                          # captured while active
            srv.bound_stale = srv.bound(mid, "captured-nonce")
            t_cap = time.time()
            srv.status[mid] = "suspended"
            srv.set_fault("stale")
            time.sleep(max(0.0, d - (time.time() - t_cap)))
            acc[str(d)] = g.check(mid)[0]
            srv.set_fault("none")
            g.stop()
        R["T1_replay"][pol] = acc
        # T2 exposure after a suspension
        exp = []
        for i in range(20):
            mid = f"t2_{pol}_{i}"
            srv.register([mid])
            g = make_gate(pol, srv, port)
            time.sleep(0.6 if pol.startswith("R3c") else 0.05)
            g.check(mid)
            time.sleep((i % 10) * 0.037)                              # spread the event over the refresh phase
            with srv.lock:
                srv.status[mid] = "suspended"; t0 = time.time()
            while g.check(mid)[0]:
                time.sleep(0.005)
            exp.append(time.time() - t0)
            g.stop()
        R["T2_exposure_s"][pol] = {"p50": pct(exp, .5), "p95": pct(exp, .95), "max": round(max(exp), 3)}
        # T3 latency and server cost
        mid = f"t3_{pol}"
        srv.register([mid])
        g = make_gate(pol, srv, port)
        time.sleep(0.6 if pol.startswith("R3c") else 0.05)
        r0 = srv.requests
        lat = []
        for _ in range(300):
            t0 = time.perf_counter(); g.check(mid); lat.append((time.perf_counter() - t0) * 1000)
        R["T3"][pol] = {"p50_ms": pct(lat, .5), "p95_ms": pct(lat, .95), "p99_ms": pct(lat, .99),
                        "server_requests_per_check": round((srv.requests - r0) / 300, 3)}
        g.stop()
    srv.stop(); srv.httpd.server_close()
    (OUT / "RESULTS.json").write_text(json.dumps(R, indent=1), encoding="utf-8")
    print(json.dumps(R, indent=1))


if __name__ == "__main__":
    main()
