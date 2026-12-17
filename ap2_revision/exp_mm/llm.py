"""Unified, cached, budget-guarded LLM calls for EXP-MM (OpenAI Responses, Anthropic Messages, Gemini).

Keys are read from files outside the repo and are never printed, logged or put in URLs.
Every live call is appended to a ledger (tokens, cost, latency, status; no prompt text, no key).
Cache: one JSONL file; key = sha256(provider, model, system, user, rep, tag). Errors are cached as
errors too, so a resumed run does not silently retry failed calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.request

KEY_FILES = {
    "openai": r"C:\cdv-wallet\openai_api_key.txt",
    "anthropic": r"C:\cdv-wallet\claude-api-key.txt",
    "google": r"C:\cdv-wallet\gemini-api-key.txt",
}
# USD per 1M tokens (input, output). Gemini thinking tokens are billed as output.
PRICES = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-6.2-sol": (2.00, 10.00),
    "gpt-6-sol": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "gemini-3.8-flash": (0.75, 3.75),
}
PROVIDER = {"gpt-6-luna": "openai", "gpt-6.2-sol": "openai", "gpt-6-sol": "openai", "claude-haiku-5-5": "anthropic",
            "claude-sonnet-5-5": "anthropic", "gemini-3.8-flash": "google"}


class BudgetExceeded(RuntimeError):
    pass


class Result:
    __slots__ = ("text", "ok", "error", "in_tok", "out_tok", "think_tok", "cost", "latency", "cached")

    def __init__(self, text="", ok=True, error=None, in_tok=0, out_tok=0, think_tok=0, cost=0.0, latency=0.0, cached=False):
        self.text, self.ok, self.error = text, ok, error
        self.in_tok, self.out_tok, self.think_tok = in_tok, out_tok, think_tok
        self.cost, self.latency, self.cached = cost, latency, cached

    def to_json(self):
        return {k: getattr(self, k) for k in self.__slots__ if k != "cached"}


def _key(provider):
    with open(KEY_FILES[provider], encoding="utf-8") as f:
        return "".join(f.read().split())


def _post(url, headers, body, timeout=180):
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={**headers, "Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _call_openai(model, system, user, key):
    body = {"model": model, "instructions": system, "input": user, "store": False, "max_output_tokens": 8000}
    d = _post("https://api.openai.com/v1/responses", {"Authorization": f"Bearer {key}"}, body)
    text = "".join(p.get("text", "") for it in d.get("output", []) if it.get("type") == "message"
                   for p in it.get("content", []) if p.get("type") == "output_text")
    u = d.get("usage") or {}
    think = ((u.get("output_tokens_details") or {}).get("reasoning_tokens")) or 0
    return text, u.get("input_tokens", 0), u.get("output_tokens", 0), think, d.get("status")


def _call_anthropic(model, system, user, key):
    body = {"model": model, "max_tokens": 4000, "system": system, "messages": [{"role": "user", "content": user}]}
    d = _post("https://api.anthropic.com/v1/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body)
    text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    u = d.get("usage") or {}
    return text, u.get("input_tokens", 0), u.get("output_tokens", 0), 0, d.get("stop_reason")


def _call_google(model, system, user, key):
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}]}
    d = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
              {"x-goog-api-key": key}, body)
    cands = d.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    u = d.get("usageMetadata") or {}
    think = u.get("thoughtsTokenCount", 0) or 0
    out = (u.get("candidatesTokenCount", 0) or 0) + think  # billed output = candidates + thoughts
    return text, u.get("promptTokenCount", 0) or 0, out, think, (cands[0].get("finishReason") if cands else None)


CALLERS = {"openai": _call_openai, "anthropic": _call_anthropic, "google": _call_google}


class Client:
    def __init__(self, cache_path, ledger_path, cap_usd):
        self.cache_path, self.ledger_path, self.cap = cache_path, ledger_path, cap_usd
        self.lock = threading.Lock()
        self.cache = {}
        self.spent = 0.0          # live spend in this process
        self.spent_cached = 0.0   # spend recorded in the cache from earlier processes of the same run
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        r = json.loads(line)
                        self.cache[r["k"]] = r["v"]
                        self.spent_cached += r["v"].get("cost", 0.0)
        self.keys = {}
        self.stopped = False

    def total_spent(self):
        return self.spent + self.spent_cached

    def _get_key(self, provider):
        if provider not in self.keys:
            self.keys[provider] = _key(provider)
        return self.keys[provider]

    def call(self, model, system, user, rep=0, tag=""):
        provider = PROVIDER[model]
        k = hashlib.sha256(json.dumps([provider, model, system, user, rep, tag]).encode("utf-8")).hexdigest()
        with self.lock:
            if k in self.cache:
                v = self.cache[k]
                return Result(v["text"], v["ok"], v["error"], v["in_tok"], v["out_tok"], v["think_tok"], v["cost"],
                              v["latency"], cached=True)
            if self.stopped or self.total_spent() >= self.cap:
                self.stopped = True
                raise BudgetExceeded(f"cap ${self.cap} reached (spent ${self.total_spent():.4f})")
        key = self._get_key(provider)
        t0 = time.time()
        res = None
        last_err = None
        for attempt in range(7):
            try:
                text, it, ot, th, status = CALLERS[provider](model, system, user, key)
                pin, pout = PRICES[model]
                cost = (it * pin + ot * pout) / 1e6
                res = Result(text, True, None if text else f"empty({status})", it, ot, th, cost, time.time() - t0)
                if not text:
                    res.ok = False
                break
            except urllib.error.HTTPError as e:
                code = e.code
                try:
                    full = e.read().decode("utf-8")
                except Exception:  # noqa: BLE001
                    full = ""
                quota_ids = sorted(set(re.findall(r'"quotaId":\s*"([^"]+)"', full)))
                last_err = f"HTTP {code}: {full[:300]}" + (f" quotaId={quota_ids}" if quota_ids else "")
                if code == 429 and any("PerDay" in q for q in quota_ids):
                    break  # daily quota: retrying within this run cannot succeed
                if code in (429, 500, 502, 503, 504, 529) and attempt < 6:
                    time.sleep(min(60, 2 ** attempt + random.random() * 2))
                    continue
                break
            except Exception as e:  # noqa: BLE001  (timeouts, connection resets)
                last_err = f"{type(e).__name__}: {str(e)[:200]}"
                if attempt < 6:
                    time.sleep(min(60, 2 ** attempt + random.random() * 2))
                    continue
                break
        if res is None:
            res = Result("", False, last_err, 0, 0, 0, 0.0, time.time() - t0)
        # never let a key fragment reach a log
        if res.error and key and key[:8] in res.error:
            res.error = res.error.replace(key, "[key]")
        with self.lock:
            self.spent += res.cost
            self.cache[k] = res.to_json()
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": k, "v": res.to_json()}, ensure_ascii=False) + "\n")
            with open(self.ledger_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model, "tag": tag, "rep": rep,
                                    "ok": res.ok, "error": res.error, "in": res.in_tok, "out": res.out_tok,
                                    "think": res.think_tok, "cost_usd": round(res.cost, 6),
                                    "latency_s": round(res.latency, 2)}) + "\n")
        return res


def extract_json(text):
    """First balanced JSON object in text (handles ``` fences and prose). Returns dict or None."""
    if not text:
        return None
    s = text
    start = s.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(s)):
            ch = s[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(s[start:i + 1])
                        if isinstance(obj, dict):
                            return obj
                    except json.JSONDecodeError:
                        break
                    break
        start = s.find("{", start + 1)
    return None
