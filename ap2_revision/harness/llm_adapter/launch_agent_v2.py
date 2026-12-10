"""LLM adapter v2 for the instrumented runs (launch_agent.py is kept unchanged for the earlier results).

Same as launch_agent.py (model route, BudgetedLiteLlm ledger and cap), plus:
  1. Session isolation: get_fast_api_app is called with session_service_uri="memory://", so no session or app state
     is persisted in the AP2 clone's .adk/session.db or carried between runs.
  2. Optional consent-prompt rule for AP2-EDR-Agent-Adapted: if EXP_CONSENT_RULE_FILE is set, its text is appended to
     the consent agent's instruction after the sample module is imported (the prompt file on disk is not changed).
     The instruction length before/after is written to EXP_ADAPTER_LOG.
  3. Message G: if EXP_SIGN_HOOK_URL is set, the signing hook (harness/sign_hook_g.py) wraps the sample's
     mandate_tools.assemble_and_sign_mandates before the server starts (identity from EXP_WALLET_*; AP2 unchanged).
"""
from __future__ import annotations

import json
import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import launch_agent as L1  # noqa: E402,F401  (registers BudgetedLiteLlm, sets AGENT_MODEL, enforces the cap)

import google.adk.cli.fast_api as FA  # noqa: E402

_orig = FA.get_fast_api_app


def _patched(*a, **kw):
    kw["session_service_uri"] = "memory://"
    return _orig(*a, **kw)


FA.get_fast_api_app = _patched

if __name__ == "__main__":
    agent_dir = Path(os.environ["AP2_ROOT"]) / "code" / "samples" / "python" / "src" / "roles" / "shopping_agent_v2"
    os.chdir(agent_dir)
    sys.path.insert(0, str(agent_dir))
    info = {"session_service_uri": "memory://"}
    rule_file = os.environ.get("EXP_CONSENT_RULE_FILE")
    if rule_file:
        import shopping_agent.agent as SA  # noqa: PLC0415  (same module object the ADK loader will reuse)
        before = len(SA.consent_agent.instruction)
        SA.consent_agent.instruction = SA.consent_agent.instruction + "\n\n" + Path(rule_file).read_text(encoding="utf-8")
        info.update(consent_rule=rule_file, instruction_len_before=before, instruction_len_after=len(SA.consent_agent.instruction))
    if os.environ.get("EXP_SIGN_HOOK_URL"):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))      # harness dir
        import shopping_agent.mandate_tools as MT  # noqa: PLC0415  (same module object the agent module imports)
        import sign_hook_g  # noqa: PLC0415
        sign_hook_g.install(MT, os.environ["EXP_SIGN_HOOK_URL"], log_path=os.environ.get("EXP_SIGN_HOOK_LOG"))
        info.update(sign_hook=True, sign_hook_identity=sign_hook_g.env_identity(), sign_hook_pid=os.getpid())
    if os.environ.get("EXP_ADAPTER_LOG"):
        Path(os.environ["EXP_ADAPTER_LOG"]).write_text(json.dumps(info), encoding="utf-8")
    sys.argv = ["run_server.py"]
    runpy.run_path(str(agent_dir / "run_server.py"), run_name="__main__")
