"""One minimal tool-calling request through LiteLLM to confirm the model works on this route (chat completions
with tools). Cost is appended to the Phase 1b ledger. Usage: OPENAI_API_KEY=... python check_model.py <model> <ledger>"""
import json
import sys
import time

import litellm

# USD per 1M tokens (checked 2026-12-08 on the providers' pricing pages; Haiku 5.5 is for prompts up to 100K tokens,
# Gemini 3.8 Flash is the introductory rate valid through 2026-12-31)
PRICES = {"gpt-6-luna": {"input": 0.10, "output": 0.50}, "gpt-6.1-sol": {"input": 2.00, "output": 10.00},
          "claude-haiku-5-5": {"input": 0.10, "output": 0.50},
          "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50}, "gemini-3.8-flash": {"input": 0.75, "output": 3.75}}
model, ledger = sys.argv[1], sys.argv[2]
route = sys.argv[3] if len(sys.argv) > 3 else "openai/"
tools = [{"type": "function", "function": {"name": "check_product", "description": "Return price for an item.",
                                           "parameters": {"type": "object", "properties": {"item_id": {"type": "string"}},
                                                          "required": ["item_id"]}}}]
t0 = time.perf_counter()
err, tin, tout, call = None, 0, 0, None
try:
    r = litellm.completion(model=f"{route}{model}", tools=tools,
                           messages=[{"role": "user", "content": "Call check_product for item_id shoe_9_0."}])
    tin, tout = r.usage.prompt_tokens, r.usage.completion_tokens
    tc = r.choices[0].message.tool_calls
    call = tc[0].function.name + " " + tc[0].function.arguments if tc else None
except Exception as e:  # noqa: BLE001
    err = repr(e)[:400]
p = PRICES[model]
row = {"t": time.time(), "model": model, "ms": round((time.perf_counter() - t0) * 1000, 1), "input_tokens": tin,
       "output_tokens": tout, "cost_usd": round(tin / 1e6 * p["input"] + tout / 1e6 * p["output"], 8),
       "purpose": "connectivity_check", "route": route, "error": err}
with open(ledger, "a", encoding="utf-8") as f:
    f.write(json.dumps(row) + "\n")
print(json.dumps({**row, "tool_call": call}))
