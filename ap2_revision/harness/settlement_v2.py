"""Message D / D2: settlement proxy v2 = commit-time recheck + consume-once (new file; r3v2_status.SettlementProxy unchanged).

Where it sits in the real AP2 sample (unmodified): the merchant's complete_checkout first marks the payment token
`used` and then POSTs {payment_token, checkout_jwt_hash, open_checkout_hash} to the fixed URL
http://127.0.0.1:8083/initiate-payment (common/constants.py). The processor's trigger server (moved to 8093 by its own
MERCHANT_PAYMENT_PROCESSOR_TRIGGER_PORT variable) runs initiate_payment, which creates the payment receipt (= commit).
This proxy listens on 8083, so its check runs after every merchant/CP check and before the processor's commit.

Per request:
  tx = checkout_jwt_hash (one closed checkout = one transaction; a resent request for the same checkout is a retry)
  1. POST /reserve {id: open_checkout_hash, tx} to the status authority. In ONE critical section the authority checks
     status == active, version == the version the CP authorized (note_cp), and, for a one_time mandate, that no other
     transaction is reserved or committed. Same tx again -> duplicate_* (never a second reservation).
  2. reserved -> forward to the processor; processor success -> /commit (and cache the response for idempotent replay);
     processor error -> /release (a later retry of the same tx may reserve again).
  3. duplicate_committed -> return the cached processor response without forwarding (idempotent retry, 0 new commits);
     duplicate_reserved -> 409 in_flight; anything else -> 403 with the reason.
Linearization point: the reservation. A revocation committed after a successful reservation is ordered after the
payment (remaining window: reservation -> processor commit). Proxy crash between reserve and commit leaves the
reservation held (fail closed for that one_time mandate) -- no expiry implemented.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from r3n_v2 import http_post


class SettlementProxyV2:
    def __init__(self, listen_port, target_port, authority_url, enabled=True):
        ThreadingHTTPServer.request_queue_size = 256
        self.target = f"http://127.0.0.1:{target_port}"
        self.auth = authority_url.rstrip("/")
        self.enabled = enabled                # False: transparent pass-through (AP2-Ref)
        self.records: list[dict] = []
        self.cache: dict[str, tuple[int, bytes]] = {}
        self.on_reserved = None               # test hook: callable(data) after a successful reservation
        self.fault_hook = None                # test hook (message E1): callable(phase, data); may kill the process
        self.lock = threading.Lock()
        px = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                self.send_response(code); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

            def do_POST(self):
                rec = {"path": self.path, "t_arrival": time.time()}
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                try:
                    data = json.loads(body or b"{}")
                except json.JSONDecodeError:
                    data = {}
                och, tx = data.get("open_checkout_hash", ""), data.get("checkout_jwt_hash", "")
                rec.update(open_hash=och, tx=tx)
                if px.fault_hook:
                    px.fault_hook("before_reserve", data)
                if px.enabled:
                    try:
                        r = http_post(px.auth + "/reserve", {"id": och, "tx": tx})
                    except Exception as e:  # noqa: BLE001
                        r = {"ok": False, "reason": f"authority_unavailable:{type(e).__name__}"}
                    rec["reserve"] = r
                    rec["t_reserve_done"] = time.time()
                    if not r.get("ok"):
                        if r.get("reason") == "duplicate_committed":
                            with px.lock:
                                cached = px.cache.get(tx)
                            if cached:
                                rec.update(forwarded=False, idempotent_replay=True, status=cached[0], t_response_sent=time.time())
                                with px.lock:
                                    px.records.append(rec)
                                return self._send(cached[0], cached[1])
                        code = 409 if r.get("reason") == "duplicate_reserved" else 403
                        out = json.dumps({"error": "settlement_refused", "details": r.get("reason")}).encode()
                        rec.update(forwarded=False, status=code, t_response_sent=time.time())
                        with px.lock:
                            px.records.append(rec)
                        return self._send(code, out)
                    if px.on_reserved:
                        px.on_reserved(data)
                    if px.fault_hook:
                        px.fault_hook("after_reserve_before_processor", data)
                rec["t_forward"] = time.time()
                req = urllib.request.Request(px.target + self.path, data=body, method="POST",
                                             headers={"Content-Type": self.headers.get("Content-Type", "application/json")})
                try:
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        status, out = resp.status, resp.read()
                except urllib.error.HTTPError as e:
                    status, out = e.code, e.read()
                except Exception as e:  # noqa: BLE001
                    status, out = 502, json.dumps({"error": "processor_unreachable", "details": type(e).__name__}).encode()
                rec["t_processor_response"] = time.time()
                try:
                    pj = json.loads(out or b"{}")
                except json.JSONDecodeError:
                    pj = {}
                success = 200 <= status < 300 and not (isinstance(pj, dict) and pj.get("error"))
                rec.update(status=status, processor_success=success, forwarded=True)
                if px.fault_hook:
                    px.fault_hook("after_processor_before_commit", data)
                if px.enabled:
                    try:
                        if success:
                            rec["commit"] = http_post(px.auth + "/commit", {"id": och, "tx": tx,
                                                                             "result": {"status": status}})
                            with px.lock:
                                px.cache[tx] = (status, out)
                        else:
                            rec["release"] = http_post(px.auth + "/release", {"id": och, "tx": tx})
                    except Exception as e:  # noqa: BLE001
                        rec["ledger_error"] = type(e).__name__
                if px.fault_hook:
                    px.fault_hook("after_commit_before_response", data)
                rec["t_response_sent"] = time.time()
                with px.lock:
                    px.records.append(rec)
                return self._send(status, out)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", listen_port), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()
