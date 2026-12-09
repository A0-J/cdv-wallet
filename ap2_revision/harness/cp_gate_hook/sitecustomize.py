"""Experiment-only CP-side status gate (AP2 source is not modified).

Python imports sitecustomize at start-up when this directory is on PYTHONPATH. It does nothing unless
EXP_CP_GATE_URL is set AND the process is the sample's credentials_provider_mcp server (its cwd). There it wraps the
tool `issue_payment_credential` so that, before the CP's own verification runs, the open checkout hash the call is
bound to is checked against the signed status service (R3a+: direct fetch, freshness bound, no regression, fail
closed). A non-active status returns an error and no payment token is issued. Every decision is appended to
EXP_CP_GATE_LOG. The same gate is used for every arm except AP2-Ref (which does not set EXP_CP_GATE_URL).

The sample CP imports the standalone `fastmcp` package (3.x): `from fastmcp import FastMCP`. Both that class and the
mcp SDK's FastMCP are patched (the first version patched only the latter and therefore never ran; found by
exp2p_smoke.py V1 on 2026-12-09).
"""
import os

if os.environ.get("EXP_CP_GATE_URL") and os.path.basename(os.getcwd()) == "credentials_provider_mcp":
    import functools
    import json
    import sys
    import time

    sys.path.insert(0, os.environ["EXP_HARNESS_DIR"])
    from jwcrypto import jwk  # noqa: E402
    from r3v2_status import StatusGateV2  # noqa: E402

    _gate = StatusGateV2("R3a+", os.environ["EXP_CP_GATE_URL"], jwk.JWK.from_json(os.environ["EXP_CP_GATE_PUB"]),
                         max_age_s=float(os.environ.get("EXP_CP_GATE_MAX_AGE", "1.0")), timeout_s=1.0, name="cp")
    _log = os.environ.get("EXP_CP_GATE_LOG")

    def _gated(fn):
        @functools.wraps(fn)
        def gated(*args, **kwargs):
            och = kwargs.get("open_checkout_hash") if "open_checkout_hash" in kwargs else (args[1] if len(args) > 1 else None)
            t0 = time.time()
            ok, info = _gate.check(och or "")
            if _log:
                with open(_log, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": t0, "stage": "cp_before_token", "hash": (och or "")[:16], "ok": ok,
                                        "info": info}) + "\n")
            if not ok:
                return {"error": "status_check_failed_at_cp", "message": f"mandate status: {info.get('reason')}"}
            return fn(*args, **kwargs)
        return gated

    def _target(fn):
        return getattr(fn, "__name__", "") == "issue_payment_credential"

    def _patch(cls):
        """Wrap cls.tool for both call forms: @mcp.tool() / @mcp.tool(name=...) and mcp.tool(fn)."""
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
