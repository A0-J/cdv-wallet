"""Phase 1b: normal purchase on the unmodified AP2 v0.2.0 HNP card sample with an LLM shopping agent.

Topology, as run.sh starts it: merchant trigger 8081, credentials provider 8082, payment processor 8083
(trigger servers), and the shopping agent A2A server on 8080. The agent server runs through
llm_adapter/launch_agent.py (OpenAI model via ADK LiteLlm; see that file for the full list of changes).
The agent itself launches the MCP servers over stdio, exactly as in the sample.

The scripted user plays the web client (code/web-client): same JSON-RPC message/stream requests, same session
metadata, the same text augmentation (useChat.ts augmentUserMessageForAgent), mandate_approved on the trusted
surface, and check_product_now after the drop (useChat.ts trigger watch). No web UI, no Node.

Success requires all of: a purchase_complete artifact; a used payment token with an order id in the CP token
store; merchant log "Mandate verified successfully"; CP log "issue_payment_credential result: token".
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from phase1a_run import AP2, PORTS, ROLES, run_env, wait_port  # noqa: E402
from recorder import Recorder  # noqa: E402

AGENT_BASE = "http://127.0.0.1:8080/a2a/shopping_agent"
STARTER = "When is the SuperShoe limited edition Gold sneaker drop? I need size 9 women's."   # web-client config.ts
CONFIRM = "Yes, please buy it for me when it drops, as long as it's $200 or less."


def augment(text: str, history: list[tuple[str, str]]) -> str:
    """Python port of web-client useChat.ts augmentUserMessageForAgent (same thresholds and wording)."""
    if len(text) >= 220:
        return text
    users = [t for r, t in history if r == "user" and t][-8:]
    agents = [t for r, t in history if r == "agent" and t][-4:]
    if not users and not agents:
        return text
    lines = ["Thread context (user last 8):", *[f"  U: {m[:200]}" for m in users], "Agent last 4:",
             *[f"  A: {m[:300]}" for m in agents], "",
             "Do not re-ask for product or budget. If user is confirming after product_preview_unavailable, build "
             "slug_0 item_id, call check_product with limited_drop=true, then emit mandate_request — do NOT call "
             "search_inventory.", "", f"User says: {text}"]
    return "\n".join(lines)


def extract_json(text: str, type_value: str):
    """Brace-balanced search for a JSON object with "type": type_value (as web-client utils/parsing.ts)."""
    for m in re.finditer(r'\{', text):
        depth, i = 0, m.start()
        for j in range(i, len(text)):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(text[i:j + 1])
                    except json.JSONDecodeError:
                        break
                    if isinstance(obj, dict) and obj.get("type") == type_value:
                        return obj
                    break
    return None


class A2AUser:
    def __init__(self, rec: Recorder):
        self.rec, self.session = rec, str(uuid.uuid4())
        self.history: list[tuple[str, str]] = []
        self.task_id = None

    def send(self, message, task_id=None, label=""):
        tid = task_id or str(uuid.uuid4())
        self.task_id = tid
        parts = ([{"kind": "text", "text": message}] if isinstance(message, str)
                 else [{"kind": "data", "data": message, "mimeType": "application/json"}])
        req = {"jsonrpc": "2.0", "id": tid, "method": "message/stream",
               "params": {"message": {"role": "user", "parts": parts, "messageId": str(uuid.uuid4())},
                          "configuration": {"historyLength": 20}, "metadata": {"sessionId": self.session}}}
        t0 = time.perf_counter()
        r = urllib.request.Request(AGENT_BASE, data=json.dumps(req).encode(), method="POST",
                                   headers={"Content-Type": "application/json"})
        events, texts = [], []
        with urllib.request.urlopen(r, timeout=600) as resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data: "):
                    continue
                try:
                    ev = json.loads(line[6:])
                except json.JSONDecodeError:
                    continue
                events.append(ev)
                res = ev.get("result") or {}
                for p in ((res.get("status") or {}).get("message") or {}).get("parts", []) + \
                         ((res.get("artifact") or {}).get("parts") or []):
                    if p.get("kind") == "text" and p.get("text"):
                        texts.append(p["text"])
        agent_text = "\n".join(texts)
        self.rec.event("a2a", "user->shopping_agent", label or "message/stream", req,
                       {"n_events": len(events), "agent_text": agent_text, "events": events}, t0, time.perf_counter())
        return agent_text, events


def run(rep: int, out_root: Path, model_id: str, budget: float) -> dict:
    run_dir = out_root / "runs" / f"N0_llm_r{rep}"
    env = run_env(run_dir)
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise SystemExit("OPENAI_API_KEY not set in the driver environment")
    agent_env = {**env, "OPENAI_API_KEY": key, "AGENT_MODEL_ID": model_id, "LLM_BUDGET_USD": str(budget),
                 "LLM_LEDGER": str(out_root / "ledger_phase1b.jsonl"), "AP2_ROOT": str(AP2),
                 "PYTHONPATH": env["PYTHONPATH"] + os.pathsep + str(HERE / "llm_adapter")}
    rec = Recorder(f"N0_llm_r{rep}", run_dir)
    ledger_before = sum(1 for _ in open(agent_env["LLM_LEDGER"], encoding="utf-8")) if Path(agent_env["LLM_LEDGER"]).exists() else 0
    procs = []
    result = {"rep": rep, "model": model_id}
    try:
        for role in PORTS:
            lf = open(run_dir / "logs" / f"{role}_trigger.log", "w", encoding="utf-8")
            procs.append((subprocess.Popen([sys.executable, "trigger_server.py"], cwd=ROLES / role, env=env,
                                           stdout=lf, stderr=subprocess.STDOUT), lf))
        for port in PORTS.values():
            wait_port(port)
        alf = open(run_dir / "logs" / "agent_server.log", "w", encoding="utf-8")
        procs.append((subprocess.Popen([sys.executable, str(HERE / "llm_adapter" / "launch_agent.py")],
                                       env=agent_env, stdout=alf, stderr=subprocess.STDOUT), alf))
        wait_port(8080, timeout=180)
        for _ in range(120):
            try:
                urllib.request.urlopen(AGENT_BASE + "/.well-known/agent-card.json", timeout=5).read()
                break
            except Exception:  # noqa: BLE001
                time.sleep(1)
        u = A2AUser(rec)
        t_flow = time.perf_counter()
        # 1. user asks about the drop (no history yet: sent as is)
        a1, _ = u.send(STARTER, label="user_turn_1")
        u.history += [("user", STARTER), ("agent", a1)]
        result["preview"] = extract_json(a1, "product_preview_unavailable")
        # 2. user confirms budget (augmented like the web client)
        a2, _ = u.send(augment(CONFIRM, u.history), label="user_turn_2")
        u.history += [("user", CONFIRM), ("agent", a2)]
        mreq = extract_json(a2, "mandate_request")
        result["mandate_request"] = mreq
        if not mreq:
            result["stop"] = "no mandate_request"
            return result
        # 3. trusted-surface approval (scripted user approves what the surface shows)
        rec.approval("mandate_approved", {"mandate_request": mreq})
        a3, _ = u.send({"type": "mandate_approved", "mandate_request": mreq}, task_id=u.task_id, label="mandate_approved")
        mon = extract_json(a3, "monitoring")
        result["monitoring"] = mon
        item_id = (mon or {}).get("item_id") or mreq.get("item_id")
        # 4. the drop goes live
        body = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:8081/trigger-price-drop?item_id={item_id}&price=180&stock=10", method="POST"), timeout=30).read()
        rec.event("http", "trigger", "trigger-price-drop", {"item_id": item_id, "price": 180, "stock": 10}, json.loads(body or b"{}"))
        # 5. web client nudges with check_product_now (auto-poll repeats it; at most 3 here)
        done = None
        for k in range(3):
            msg = {"type": "check_product_now", "item_id": item_id, "price_cap": (mon or mreq).get("price_cap"),
                   "qty": (mon or mreq).get("qty", 1), "open_checkout_mandate": (mon or {}).get("open_checkout_mandate"),
                   "open_payment_mandate": (mon or {}).get("open_payment_mandate"), "message": "Check product now",
                   "source": "trigger_state_watch" if k == 0 else "auto_poll"}
            a4, _ = u.send(msg, task_id=u.task_id, label=f"check_product_now_{k + 1}")
            done = extract_json(a4, "purchase_complete")
            if done or extract_json(a4, "error"):
                result["agent_error"] = extract_json(a4, "error")
                break
        result["purchase_complete"] = done
        result["check_product_now_sent"] = k + 1
        result["flow_s"] = round(time.perf_counter() - t_flow, 2)
    finally:
        for p, lf in procs:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
            lf.close()
        # protocol evidence from the sample's own logs and stores
        db, logs = run_dir / "temp-db", run_dir / "logs"
        store = json.loads((db / "ap2_token_store.json").read_text()) if (db / "ap2_token_store.json").exists() else {}
        used = [v for k_, v in store.items() if k_.startswith("tok_") and v.get("used")]
        grep = lambda name, pat: any(pat in p.read_text(encoding="utf-8", errors="replace") for p in logs.glob(name))  # noqa: E731
        result["evidence"] = {"used_tokens_with_order": sum(1 for v in used if v.get("order_id")),
                              "merchant_mandate_verified": grep("merchant-mcp.log", "Mandate verified successfully"),
                              "cp_token_issued": grep("credential-provider-mcp.log", "issue_payment_credential result: token"),
                              "open_mandates_signed": len(list(db.glob("open_pay_*.sdjwt")))}
        rows = [json.loads(l) for l in open(agent_env["LLM_LEDGER"], encoding="utf-8")][ledger_before:] if Path(agent_env["LLM_LEDGER"]).exists() else []
        rec.counts.update(llm_calls=len(rows), llm_input_tokens=sum(r["input_tokens"] for r in rows),
                          llm_output_tokens=sum(r["output_tokens"] for r in rows),
                          llm_cost_usd=round(sum(r["cost_usd"] for r in rows), 6))
        result["llm_errors"] = [r["error"] for r in rows if r.get("error")]
        ev = result["evidence"]
        result["success"] = bool(result.get("purchase_complete") and ev["used_tokens_with_order"] >= 1
                                 and ev["merchant_mandate_verified"] and ev["cp_token_issued"])
        rec.summary(result)
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--model", default="gpt-6-luna")
    ap.add_argument("--budget", type=float, default=0.50)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "phase1b")
    a = ap.parse_args()
    out = a.out.resolve()
    if (out / "results.jsonl").exists():
        raise SystemExit(f"refusing to overwrite {out}/results.jsonl")
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for rep in range(1, a.reps + 1):
        r = run(rep, out, a.model, a.budget)
        rows.append(r)
        print(json.dumps({k: r.get(k) for k in ("rep", "success", "flow_s", "check_product_now_sent", "evidence", "stop", "llm_errors")}), flush=True)
    (out / "results.jsonl").write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")


if __name__ == "__main__":
    main()
