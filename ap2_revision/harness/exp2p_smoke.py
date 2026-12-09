"""$0 verification of the pilot-P prerequisites (no LLM call; no model key is passed to any process).

V1 CP gate hook: the unmodified CP MCP server is spawned over stdio exactly as the agent spawns it (cwd = server dir,
   PYTHONPATH prefixed with cp_gate_hook); issue_payment_credential is called with (a) an unregistered hash, (b) a
   registered active hash, (c) the same hash after suspend. Expect (a)(c) refused at the CP with a log line, (b) passed
   through to the CP's own verification (which then fails on the dummy chain id, as it should).
V2 Session isolation + consent rule: launch_agent_v2 starts the agent server; adapter log shows memory:// and the rule
   length; the AP2 clone's .adk/session.db mtime is unchanged.
V3 Structured sync: ADK session create + PATCH {state_delta: app:...} is accepted and the app-scoped keys are visible
   from a second, new session (app state is shared, as the agent's sessions would see it).
V4 Surface issuance: surface_issue.py creates NEW ids (the earlier files remain), with sign time and bytes.
V5 Registry + settlement gate: EDS suspend -> gate refuses; user-signed resume -> gate accepts; EDR revoke -> refuses.
V6 AP2 clone git status is clean.
Writes results/exp2p_smoke/SMOKE.json (refuses to overwrite).
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase1a_run import AP2, ROLES, run_env, wait_port  # noqa: E402
from r3_status import StatusServer  # noqa: E402
from r3v2_status import StatusGateV2  # noqa: E402
from eds_registry import MandateRegistry, sign_resume  # noqa: E402
from exp2p_driver import ITEM, http_json  # noqa: E402
from jwcrypto import jwk  # noqa: E402

OUT = HERE.parent / "results" / "exp2p_smoke"
SESSION_DB = ROLES / "shopping_agent_v2" / "shopping_agent" / ".adk" / "session.db"


async def v1(env, srv):
    from mcp import ClientSession, StdioServerParameters  # noqa: PLC0415
    from mcp.client.stdio import stdio_client  # noqa: PLC0415
    cp = ROLES / "credentials_provider_mcp"
    p = StdioServerParameters(command=sys.executable, args=["server.py"], cwd=str(cp), env=env)
    out = {}
    async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        tools = {t.name: t for t in (await s.list_tools()).tools}
        out["tool_params"] = sorted(tools["issue_payment_credential"].inputSchema.get("properties", {}))
        args = lambda h: {"payment_mandate_chain_id": "dummy", "open_checkout_hash": h, "checkout_jwt_hash": "x", "payment_nonce": "n"}  # noqa: E731
        for label, h in (("unregistered", "h_unreg"), ("active", "h_ok")):
            res = await s.call_tool("issue_payment_credential", args(h))
            out[label] = res.content[0].text[:200] if res.content else None
        srv.status["h_ok"] = "suspended"
        res = await s.call_tool("issue_payment_credential", args("h_ok"))
        out["suspended"] = res.content[0].text[:200] if res.content else None
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    run_dir = OUT / "run"
    env = run_env(run_dir)
    R = {"started": time.time()}
    db_mtime0 = SESSION_DB.stat().st_mtime if SESSION_DB.exists() else None

    srv = StatusServer(8090).start()
    srv.register(["h_ok"])
    hook_env = {**env, "PYTHONPATH": str(HERE / "cp_gate_hook") + os.pathsep + env["PYTHONPATH"],
                "EXP_CP_GATE_URL": "http://127.0.0.1:8090/status", "EXP_CP_GATE_PUB": srv.pub.export_public(),
                "EXP_HARNESS_DIR": str(HERE), "EXP_CP_GATE_LOG": str(run_dir / "cp_gate.jsonl")}
    R["V1_cp_gate"] = asyncio.run(v1(hook_env, srv))
    R["V1_cp_gate_log"] = [json.loads(x) for x in open(run_dir / "cp_gate.jsonl", encoding="utf-8")] if (run_dir / "cp_gate.jsonl").exists() else []
    a = R["V1_cp_gate"]
    R["V1_pass"] = ("status_check_failed_at_cp" in (a["unregistered"] or "") and "status_check_failed_at_cp" in (a["suspended"] or "")
                    and "status_check_failed_at_cp" not in (a["active"] or "") and len(R["V1_cp_gate_log"]) == 3
                    and a["tool_params"] == sorted(["payment_mandate_chain_id", "open_checkout_hash", "checkout_jwt_hash", "payment_nonce"]))

    # V2/V3: agent server (no model key; no message is sent, so no LLM call can happen)
    agent_env = {**env, "AGENT_MODEL_ID": "gpt-6-luna", "LLM_BUDGET_USD": "0", "LLM_LEDGER": str(run_dir / "ledger.jsonl"),
                 "EXP_ADAPTER_LOG": str(run_dir / "adapter.json"),
                 "EXP_CONSENT_RULE_FILE": str(HERE / "prompts" / "edr_agent_adapted_rule.md")}
    lf = open(run_dir / "logs" / "agent_server.log", "w", encoding="utf-8")
    ap = subprocess.Popen([sys.executable, str(HERE / "llm_adapter" / "launch_agent_v2.py")], env=agent_env, stdout=lf, stderr=subprocess.STDOUT)
    try:
        wait_port(8080, timeout=180)
        time.sleep(2)
        R["V2_adapter"] = json.loads((run_dir / "adapter.json").read_text())
        base = "http://127.0.0.1:8080/apps/shopping_agent/users/exp_surface/sessions"
        s1 = str(uuid.uuid4())
        t0 = time.time()
        http_json("POST", f"{base}/{s1}", {})
        pat = http_json("PATCH", f"{base}/{s1}", {"state_delta": {"app:open_checkout_mandate_id": "open_chk_SMOKE",
                                                                  "app:open_payment_mandate_id": "open_pay_SMOKE"}})
        R["V3_ms"] = round((time.time() - t0) * 1000, 2)
        s2 = str(uuid.uuid4())
        other = http_json("POST", f"http://127.0.0.1:8080/apps/shopping_agent/users/A2A_USER_{s2}/sessions/{s2}", {})
        R["V3_patch_state"] = {k: v for k, v in (pat.get("state") or {}).items() if k.startswith("app:")}
        R["V3_new_session_state"] = {k: v for k, v in (other.get("state") or {}).items() if k.startswith("app:")}
        R["V3_pass"] = R["V3_new_session_state"].get("app:open_checkout_mandate_id") == "open_chk_SMOKE"
    finally:
        ap.terminate()
        try:
            ap.wait(5)
        except subprocess.TimeoutExpired:
            ap.kill()
        lf.close()
    R["V2_session_db_mtime_unchanged"] = (SESSION_DB.stat().st_mtime if SESSION_DB.exists() else None) == db_mtime0
    R["V2_pass"] = (R["V2_adapter"].get("session_service_uri") == "memory://"
                    and R["V2_adapter"].get("instruction_len_after", 0) > R["V2_adapter"].get("instruction_len_before", 0)
                    and R["V2_session_db_mtime_unchanged"])
    R["V2_ledger_rows"] = sum(1 for _ in open(run_dir / "ledger.jsonl")) if (run_dir / "ledger.jsonl").exists() else 0

    # V4 surface issuance twice: both pairs must remain on disk with distinct ids
    req = {"item_id": ITEM.format(9), "item_name": "SuperShoe Limited Edition Gold Sneaker - Women's 9", "price_cap": 200, "qty": 1,
           "matches": [{"item_id": ITEM.format(9), "name": "SuperShoe Limited Edition Gold Sneaker", "price": 101.6}]}
    issued = []
    for _ in range(2):
        r = subprocess.run([sys.executable, str(HERE / "surface_issue.py"), "--req", json.dumps(req)], env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        issued.append(json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else {"err": r.stderr[-300:]})
    R["V4_issued"] = issued
    files = sorted(p.name for p in (run_dir / "temp-db").glob("open_*.sdjwt"))
    R["V4_files"] = files
    R["V4_pass"] = (all("open_checkout_mandate" in x for x in issued) and issued[0]["open_checkout_mandate"] != issued[1]["open_checkout_mandate"]
                    and len(files) == 4)

    # V5 registry + settlement gate (same StatusGateV2 class as the CP hook)
    uk = jwk.JWK.generate(kty="EC", crv="P-256")
    gate = StatusGateV2("R3a+", "http://127.0.0.1:8090/status", srv.pub, max_age_s=1.0, timeout_s=1.0, name="settlement")
    steps = []
    for policy in ("EDS", "EDR"):
        reg = MandateRegistry(srv, policy, user_pub=jwk.JWK.from_json(uk.export_public()))
        h = issued[0]["open_checkout_hash"] + "_" + policy
        reg.register(h, time.time() + 3600); steps.append((policy, "registered", gate.check(h)[0]))
        if policy == "EDS":
            reg.suspend(h, "smoke"); steps.append((policy, "suspended", gate.check(h)[0]))
            reg.resume(sign_resume(uk, h, reg.epoch(h))); steps.append((policy, "resumed", gate.check(h)[0]))
        else:
            reg.revoke(h, "smoke"); steps.append((policy, "revoked", gate.check(h)[0]))
    gate.stop()
    R["V5_steps"] = steps
    R["V5_pass"] = [s[2] for s in steps] == [True, False, True, True, False]
    srv.stop(); srv.httpd.server_close()

    g = subprocess.run(["git", "-C", str(AP2), "status", "--short"], capture_output=True, text=True)
    R["V6_ap2_status"] = g.stdout.strip()
    R["V6_pass"] = g.stdout.strip() == ""
    R["all_pass"] = all(R[k] for k in ("V1_pass", "V2_pass", "V3_pass", "V4_pass", "V5_pass", "V6_pass"))
    (OUT / "SMOKE.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in R.items() if k.endswith("pass")}))


if __name__ == "__main__":
    main()
