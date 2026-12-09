"""R3 v2 additions (new file; r3_status.py and the first R3 results are left unchanged).

R3a+ : direct per-check fetch (as R3a) plus the two checks Issue #386's discussion already specifies, applied
       to the direct path: (1) freshness — reject if now - observed_at > max_age_s; (2) no regression — reject a
       snapshot whose seq/observed_at is older than the newest one this gate has already accepted.
       R3a omitted these checks by construction (our configuration), so R3a's stale-replay failure is an
       implementation gap of that configuration, not a new research problem.

SettlementProxy: transparent HTTP proxy in front of the sample's payment processor trigger server. The merchant
       posts to the fixed URL http://127.0.0.1:8083/initiate-payment (common/constants.py); the real payment
       processor runs on another port via its own MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT variable. The proxy
       forwards bytes unchanged and records: request arrival (the merchant has finished its checks), forward to
       the processor, processor response (payment committed by the processor), response sent back. It exposes
       hooks so a revocation can be committed at an exact point, and an optional status check at settlement.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from r3_status import StatusGate


class StatusGateV2(StatusGate):
    def __init__(self, policy, url, pub, max_age_s=1.0, **kw):
        base = "R3a" if policy in ("R3a+",) else policy
        super().__init__(base, url, pub, **kw)
        self.policy = policy
        self.max_age_s = max_age_s
        self.newest = (-1, 0.0)          # (seq, observed_at) of the newest accepted snapshot

    def config(self):
        c = super().config()
        if self.policy == "R3a+":
            c.update(policy="R3a+", freshness_bound_on_observed_at=True, max_age_s=self.max_age_s,
                     no_regression=True, fail_closed_on_error=True)
        return c

    def check(self, mandate_id):
        if self.policy != "R3a+":
            return super().check(mandate_id)
        t0 = time.perf_counter()
        now = time.time()
        try:
            statuses, obs, seq = self._fetch()
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.net_errors += 1
            return False, {"reason": "status_unavailable", "error": type(e).__name__,
                           "ms": round((time.perf_counter() - t0) * 1000, 3)}
        ms = round((time.perf_counter() - t0) * 1000, 3)
        with self.lock:
            if (seq, obs) < self.newest:
                return False, {"reason": "status_regressed", "seq": seq, "newest_seq": self.newest[0], "ms": ms}
            self.newest = (seq, obs)
        if now - obs > self.max_age_s:
            return False, {"reason": "status_stale", "age_s": round(now - obs, 3), "seq": seq, "ms": ms}
        st = statuses.get(mandate_id, "unknown")
        ok = st == "active"
        return ok, {"reason": "active" if ok else f"status_{st}", "observed_at": obs, "age_s": round(now - obs, 3),
                    "seq": seq, "ms": ms}


class SettlementProxy:
    def __init__(self, listen_port: int, target_port: int):
        self.target = f"http://127.0.0.1:{target_port}"
        self.records: list[dict] = []
        self.on_arrival = None           # callable(body_dict) -> None ; e.g. commit a revocation here
        self.on_committed = None         # callable(body_dict) -> None ; after the processor answered
        self.settlement_gate = None      # optional callable(open_checkout_hash) -> (ok, info)
        px = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                rec = {"path": self.path, "t_arrival": time.time()}
                n = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(n)
                try:
                    data = json.loads(body or b"{}")
                except json.JSONDecodeError:
                    data = {}
                if px.on_arrival:
                    px.on_arrival(data)
                    rec["t_hook_arrival_done"] = time.time()
                if px.settlement_gate:
                    ok, info = px.settlement_gate(data.get("open_checkout_hash", ""))
                    rec["settlement_check"] = info
                    if not ok:
                        out = json.dumps({"error": "status_check_failed_at_settlement", "details": info.get("reason")}).encode()
                        rec.update(t_response_sent=time.time(), forwarded=False, status=403)
                        px.records.append(rec)
                        self.send_response(403); self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
                        return
                rec["t_forward"] = time.time()
                req = urllib.request.Request(px.target + self.path, data=body, method="POST",
                                             headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        status, out = r.status, r.read()
                except urllib.error.HTTPError as e:
                    status, out = e.code, e.read()
                rec["t_processor_response"] = time.time()
                rec["status"] = status
                if px.on_committed:
                    px.on_committed(data)
                    rec["t_hook_committed_done"] = time.time()
                self.send_response(status); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
                rec.update(t_response_sent=time.time(), forwarded=True)
                px.records.append(rec)

        import urllib.error  # noqa: F401
        self.httpd = ThreadingHTTPServer(("127.0.0.1", listen_port), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
