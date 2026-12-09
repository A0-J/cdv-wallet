"""LLM adapter: run the UNMODIFIED AP2 shopping_agent_v2 server with an OpenAI model through ADK's LiteLlm.

What this changes (and nothing else):
  1. AGENT_MODEL is set to "openai/responses/<model>" (LiteLLM routes it to the OpenAI Responses API;
     gpt-6 models reject function tools on /v1/chat/completions unless reasoning_effort is forced to none). The sample already reads this variable
     (shopping_agent_v2/shopping_agent/agent.py: _model = os.environ.get("AGENT_MODEL", "gemini-3.1-flash-lite-preview")).
  2. ADK's model registry gets one extra entry: BudgetedLiteLlm for r"openai/.*". It is ADK's own LiteLlm
     (google.adk.models.lite_llm, needs litellm==1.82.6, the version A-VIP pins) plus:
       - a budget guard checked before every model call (stops when the run ledger reaches the cap);
       - one ledger row per call: model, input/output tokens, latency, cost from a fixed price table.
     Requests and responses pass through LiteLlm unchanged. No generation parameters are added or overridden
     (provider defaults, recorded as such). Prompts, tool schemas, mandate creation, signing, binding and all
     verification are the sample's own code, run from its own entry point (run_server.py) and cwd.
Environment: AGENT_MODEL_ID (e.g. gpt-6-luna), LLM_LEDGER (jsonl path), LLM_BUDGET_USD (cap for that ledger),
OPENAI_API_KEY (never logged).
"""
from __future__ import annotations

import json
import os
import runpy
import sys
import time
from pathlib import Path

# USD per 1M tokens; the same table the project used for these models (cdv-wallet/cdv/extract.py PRICES).
PRICES = {"gpt-6-luna": {"input": 0.10, "output": 0.50}, "gpt-6.1-sol": {"input": 2.00, "output": 10.00}}

MODEL_ID = os.environ["AGENT_MODEL_ID"]
if MODEL_ID not in PRICES:
    raise SystemExit(f"no price entry for {MODEL_ID}")
ROUTE = os.environ.get("AGENT_MODEL_ROUTE", "openai/responses/")   # Responses API: gpt-6 tools need it
os.environ["AGENT_MODEL"] = f"{ROUTE}{MODEL_ID}"
LEDGER = Path(os.environ["LLM_LEDGER"])
CAP = float(os.environ["LLM_BUDGET_USD"])


def spent() -> float:
    if not LEDGER.exists():
        return 0.0
    return sum(json.loads(l).get("cost_usd", 0.0) for l in LEDGER.read_text(encoding="utf-8").splitlines() if l.strip())


from google.adk.models.lite_llm import LiteLlm  # noqa: E402
from google.adk.models.registry import LLMRegistry  # noqa: E402


class BudgetedLiteLlm(LiteLlm):
    @classmethod
    def supported_models(cls) -> list[str]:
        return [r"openai/.*"]

    async def generate_content_async(self, llm_request, stream: bool = False):
        s = spent()
        if s >= CAP:
            raise RuntimeError(f"LLM budget cap reached: spent {s:.6f} >= cap {CAP:.6f}")
        t0 = time.perf_counter()
        last = None
        err = None
        try:
            async for resp in super().generate_content_async(llm_request, stream):
                last = resp
                yield resp
        except Exception as e:  # noqa: BLE001
            err = repr(e)[:300]
            raise
        finally:
            u = getattr(last, "usage_metadata", None) if last is not None else None
            tin = int(getattr(u, "prompt_token_count", 0) or 0)
            tout = int(getattr(u, "candidates_token_count", 0) or 0)
            p = PRICES[MODEL_ID]
            row = {"t": time.time(), "model": MODEL_ID, "ms": round((time.perf_counter() - t0) * 1000, 1),
                   "input_tokens": tin, "output_tokens": tout,
                   "cost_usd": round(tin / 1e6 * p["input"] + tout / 1e6 * p["output"], 8),
                   "n_tools": len(getattr(getattr(llm_request, "config", None), "tools", None) or []),
                   "error": err}
            LEDGER.parent.mkdir(parents=True, exist_ok=True)
            with LEDGER.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")


LLMRegistry.register(BudgetedLiteLlm)

if __name__ == "__main__":
    agent_dir = Path(os.environ["AP2_ROOT"]) / "code" / "samples" / "python" / "src" / "roles" / "shopping_agent_v2"
    os.chdir(agent_dir)
    sys.path.insert(0, str(agent_dir))
    sys.argv = ["run_server.py"]
    runpy.run_path(str(agent_dir / "run_server.py"), run_name="__main__")
