"""Common evaluation recorder for the AP2 revision experiments (Phase 1a onward).

One JSONL event per protocol message or harness action, plus a per-run summary. The same schema is used
later for LLM runs; the llm_* fields stay zero in Phase 1a (no model calls).

Event fields:
  run_id, seq, kind (tool_call | http | approval | issuance | reissue | note), role (merchant | credentials_provider |
  payment_processor | shopping_agent_tools | trigger | user), name, request, response, ok, error,
  t_start, t_end, ms, req_bytes, resp_bytes
Summary fields: see Recorder.summary().
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path
from typing import Any


def _b(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"))


def decode_sdjwt(token: str) -> list[dict]:
    """Best-effort decode of every JWT segment (issuer JWT and KB hops) in an SD-JWT / dSD-JWT chain.
    Disclosures are decoded too. For the record only; verification is done by AP2 code, never here."""
    out = []
    if not isinstance(token, str):
        return out
    for hop in token.split("~~"):
        parts = hop.split("~")
        for i, p in enumerate(parts):
            if not p:
                continue
            if p.count(".") == 2:
                try:
                    h, pl, _ = p.split(".")
                    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
                    out.append({"jwt_header": json.loads(base64.urlsafe_b64decode(pad(h))),
                                "jwt_payload": json.loads(base64.urlsafe_b64decode(pad(pl)))})
                except Exception as e:  # noqa: BLE001
                    out.append({"undecodable_jwt": str(e)})
            else:
                try:
                    out.append({"disclosure": json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))})
                except Exception:  # noqa: BLE001
                    pass
    return out


class Recorder:
    def __init__(self, run_id: str, out_dir: Path):
        self.run_id = run_id
        self.out_dir = out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        self.events_path = out_dir / "events.jsonl"
        self.events_path.write_text("", encoding="utf-8")
        self.seq = 0
        self.counts = {"approvals": 0, "issuances": 0, "reissues": 0, "tool_calls": 0, "http_calls": 0,
                       "llm_calls": 0, "llm_input_tokens": 0, "llm_output_tokens": 0, "llm_cost_usd": 0.0,
                       "messages": 0, "bytes": 0}
        self.t0 = time.perf_counter()
        self.mandates: dict[str, dict] = {}

    def event(self, kind: str, role: str, name: str, request: Any = None, response: Any = None,
              t_start: float | None = None, t_end: float | None = None, error: str | None = None) -> dict:
        self.seq += 1
        t_end = t_end if t_end is not None else time.perf_counter()
        t_start = t_start if t_start is not None else t_end
        rq, rs = _b(request), _b(response)
        ev = {"run_id": self.run_id, "seq": self.seq, "kind": kind, "role": role, "name": name,
              "request": request, "response": response, "ok": error is None, "error": error,
              "t_start": round(t_start - self.t0, 6), "t_end": round(t_end - self.t0, 6),
              "ms": round((t_end - t_start) * 1000, 3), "req_bytes": rq, "resp_bytes": rs}
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
        if kind == "tool_call":
            self.counts["tool_calls"] += 1
        if kind == "http":
            self.counts["http_calls"] += 1
        if kind in ("tool_call", "http"):
            self.counts["messages"] += 2          # request + response
            self.counts["bytes"] += rq + rs
        return ev

    def approval(self, what: str, detail: dict):
        self.counts["approvals"] += 1
        self.event("approval", "user", what, request=detail)

    def mandate(self, mandate_id: str, token: str, label: str):
        self.mandates[mandate_id] = {"label": label, "raw": token, "decoded": decode_sdjwt(token)}

    def summary(self, extra: dict) -> dict:
        s = {"run_id": self.run_id, "wall_ms": round((time.perf_counter() - self.t0) * 1000, 3), **self.counts, **extra}
        (self.out_dir / "summary.json").write_text(json.dumps(s, indent=2, ensure_ascii=False, default=str) + "\n",
                                                   encoding="utf-8")
        (self.out_dir / "mandates.json").write_text(json.dumps(self.mandates, indent=2, ensure_ascii=False,
                                                               default=str) + "\n", encoding="utf-8")
        return s
