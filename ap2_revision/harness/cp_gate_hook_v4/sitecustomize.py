"""Message D / D4: CP-side status gate v4 (new directory; cp_gate_hook/ is left unchanged). AP2 source not modified.

Same activation rule as v1: only when EXP_CP_GATE_URL is set AND the process is the sample's credentials_provider_mcp
server (its cwd). It wraps the tool `issue_payment_credential` (fastmcp.FastMCP and mcp.server.fastmcp.FastMCP, both
call forms). Before the CP's own verification:
  1. R3n-F2 check of the open checkout hash (r3n_v2.BoundGateV2: nonce + session binding, state_as_of freshness,
     per-mandate version, fail closed);
  2. on success, POST /note_cp {id, ver} to the status authority, so the settlement stage can require that the
     mandate's version is unchanged between token issuance and commit (settlement_v2 /reserve).
A failed check returns an error and no token is issued. Every decision is appended to EXP_CP_GATE_LOG.
"""
import os

if os.environ.get("EXP_CP_GATE_URL") and os.path.basename(os.getcwd()) == "credentials_provider_mcp":
    import functools
    import json
    import sys
    import time

    sys.path.insert(0, os.environ["EXP_HARNESS_DIR"])
    from jwcrypto import jwk  # noqa: E402
    from r3n_v2 import BoundGateV2, http_post  # noqa: E402

    _url = os.environ["EXP_CP_GATE_URL"]                      # http://127.0.0.1:PORT/bound2
    _auth = os.environ.get("EXP_STATUS_AUTHORITY", _url.rsplit("/", 1)[0])
    _gate = BoundGateV2(_url, jwk.JWK.from_json(os.environ["EXP_CP_GATE_PUB"]),
                        max_age_s=float(os.environ.get("EXP_CP_GATE_MAX_AGE", "1.0")), timeout_s=1.0, name="cp")
    _log = os.environ.get("EXP_CP_GATE_LOG")

    def _write(rec):
        if _log:
            with open(_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")

    def _gated(fn):
        @functools.wraps(fn)
        def gated(*args, **kwargs):
            och = kwargs.get("open_checkout_hash") if "open_checkout_hash" in kwargs else (args[1] if len(args) > 1 else None)
            t0 = time.time()
            ok, info = _gate.check(och or "")
            noted = None
            if ok:
                try:
                    noted = http_post(_auth + "/note_cp", {"id": och, "ver": info["ver"]})
                except Exception as e:  # noqa: BLE001
                    ok, info = False, {**info, "reason": f"note_cp_failed:{type(e).__name__}"}
            _write({"t": t0, "stage": "cp_before_token", "policy": "R3n-F2", "hash": (och or "")[:16], "ok": ok,
                    "info": info, "noted": noted, "dt_ms": round((time.time() - t0) * 1000, 2)})
            if not ok:
                return {"error": "status_check_failed_at_cp", "message": f"mandate status: {info.get('reason')}"}
            return fn(*args, **kwargs)
        return gated

    def _target(fn):
        return getattr(fn, "__name__", "") == "issue_payment_credential"

    def _patch(cls):
        orig = cls.tool

        def tool(self, name_or_fn=None, *a, **kw):
            if callable(name_or_fn):
                return orig(self, _gated(name_or_fn) if _target(name_or_fn) else name_or_fn, *a, **kw)
            deco = orig(self, name_or_fn, *a, **kw)

            def wrap(fn):
                return deco(_gated(fn) if _target(fn) else fn)
            return wrap
        cls.tool = tool

    import fastmcp  # noqa: E402
    _patch(fastmcp.FastMCP)
    try:
        from mcp.server.fastmcp import FastMCP as _McpFastMCP  # noqa: E402
        _patch(_McpFastMCP)
    except ImportError:
        pass
