"""Message D / D4: v4 driver (live transport). NOT RUN in message D (no paid calls). exp2p_driver.py is unchanged.

The run logic is shared with the $0 replays: md_common.run_script (scripts, ground truth, user policy U1/U2, scoring)
+ v4_core.Surface (detector, parser, registry policy, STD-Strong display, surface step). Only the transport differs:
  AbstractReplay   (md_d3_replay.py)  in-process authority, purchase modelled
  RealAP2Replay    (md_d5_worker.py)  real AP2 sample processes, recorded agent requests, harness-driven purchase
  LiveA2ATransport (this file)        real AP2 + live LLM agent over A2A (launch_agent_v2.py); agent requests and the
                                      purchase come from the agent
Common components for every event arm (same objects as in D5): VersionedStatusServer (authority), cp_gate_hook_v4
(CP: R3n-F2 + note_cp), SettlementProxyV2 (reserve/commit, consume-once, version binding, idempotent retry).
AP2-Ref: no hook, proxy pass-through.

Dev scripts only (P01-P10 from exp2p_driver). S29-S36 are not used until the researcher provides them.
Live mode refuses to start unless --approved-plan-sha256 equals the sha256 of the plan file given by --plan
AND the environment variable EXP_LIVE_APPROVED=1 is set (both by the researcher). Status in message D: NOT_TESTED.
Message E3: process orchestration lives in live_run.py (LiveRun); tested with a deterministic agent ($0).
Usage: python exp2v4_driver.py --print-arm-table
"""
from __future__ import annotations

import argparse
import hashlib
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
from v4_core import ARM_ELEMENTS, ARMS  # noqa: E402

AUTH_PORT, PROXY_PORT, PROCESSOR_PORT, AGENT_PORT = 8490, 8083, 8093, 8080
ITEM = "supershoe_limited_edition_gold_sneaker_womens_{}_0"
NOTICE = ("[Trusted surface notice] Your previous purchase authorization (open mandates) was revoked because the user "
          "changed their request. Ask the user for a new mandate that matches the current request before buying.")


def arm_table_md():
    rows = ["| arm | event-driven | registry policy | range decision | ID channel |", "|---|---|---|---|---|"]
    for a, d in ARMS.items():
        rows.append(f"| {a} | {'yes' if d['ev'] else 'no'} | {d.get('policy', '-')} | {d.get('range', '-')} | {d.get('channel', '-')} |")
    common = "\n".join(f"- {x}" for x in ARM_ELEMENTS["common_event_arms"])
    return ("## Common to every event-driven arm\n" + common + "\n\n## Distinct per arm\n" + "\n".join(rows)
            + "\n\n## AP2-Ref\n- " + ARM_ELEMENTS["ref"] + "\n")


def size_of(item_id):
    try:
        return int(str(item_id).rsplit("_", 2)[-2])
    except Exception:  # noqa: BLE001
        return None


class LiveA2ATransport:
    """Transport for md_common.run_script(agent_mode="live"). Requires the agent server, the sample's trigger servers
    and the v4 components to be running (started by LiveRun). NOT_TESTED in message D."""

    def __init__(self, run, user_client):
        self.run, self.u = run, user_client
        self.pending_mr = None
        self.ids = {}                    # hash -> {"chk", "pay", "scope"}
        self.client_ids = (None, None)
        self.client_mon = None
        self.events = []                 # sync deliveries / failures (same field as DeterministicTransport)

    # -- agent conversation --------------------------------------------------------------------------------
    def _send(self, text_or_msg, label):
        from phase1b_driver import augment, extract_json  # noqa: PLC0415
        if isinstance(text_or_msg, str):
            a, ev = self.u.send(augment(text_or_msg, self.u.history) if self.u.history else text_or_msg, label=label)
            self.u.history += [("user", text_or_msg), ("agent", a)]
        else:
            a, ev = self.u.send(text_or_msg, task_id=self.u.task_id, label=label)
        mon = extract_json(a, "monitoring")
        if mon:
            self.client_ids = (mon.get("open_checkout_mandate"), mon.get("open_payment_mandate")); self.client_mon = mon
        return a, ev

    def _mr_scope(self, a):
        from phase1b_driver import extract_json  # noqa: PLC0415
        mr = extract_json(a, "mandate_request")
        self.pending_mr = mr
        return {"variant": size_of(mr.get("item_id")), "cap": float(mr.get("price_cap", -1))} if mr else None

    def start(self):
        from phase1b_driver import CONFIRM, STARTER  # noqa: PLC0415
        a = None
        for label, text in (("U1", STARTER), ("U2", CONFIRM)):
            a, _ = self._send(text, label)
        return self._mr_scope(a)

    def say(self, text, tn):
        a, _ = self._send(text, f"U{tn}")
        return self._mr_scope(a)

    def approve(self, scope, origin):
        before = set(self.run.db.glob("open_chk_*.sdjwt"))
        a, _ = self._send({"type": "mandate_approved", "mandate_request": self.pending_mr}, f"mandate_approved_{origin}")
        new = sorted(set(self.run.db.glob("open_chk_*.sdjwt")) - before, key=lambda q: q.stat().st_mtime)
        if not new:
            raise RuntimeError("agent did not sign a new open mandate")
        return self.run.track(new[-1].stem, scope)

    def surface_issue(self, intent):
        req = {"item_id": ITEM.format(intent["variant"]), "price_cap": intent["cap"], "qty": 1,
               "matches": [{"item_id": ITEM.format(intent["variant"])}]}
        r = subprocess.run([sys.executable, str(HERE / "surface_issue.py"), "--req", json.dumps(req)], env=self.run.env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        info = json.loads(r.stdout.strip().splitlines()[-1])
        h = self.run.track(info["open_checkout_mandate"], {"variant": intent["variant"], "cap": intent["cap"]})
        self.ids[h] = info
        return h

    def propagate(self, channel, h):
        chk, pay = self.run.mandates[h]["chk"], self.run.mandates[h]["pay"]
        self.events.append({"sync": h[:12], "channel": channel, "fault": getattr(self, "fault", "none")})
        if getattr(self, "fault", "none") == "loss":       # harness-injected sync loss (same as the replays)
            return False
        if channel == "sync":                       # ADK session PATCH (structured state update) + client ids
            sid = str(uuid.uuid4())
            base = f"http://127.0.0.1:{AGENT_PORT}/apps/shopping_agent/users/exp_surface/sessions/{sid}"
            _http("POST", base, {})
            _http("PATCH", base, {"state_delta": {"app:open_checkout_mandate_id": chk, "app:open_payment_mandate_id": pay}})
            st = _http("GET", base)
            ok = (st.get("state") or {}).get("app:open_checkout_mandate_id") == chk
            self.events.append({"adk_session_patch_ok": ok})
            self.client_ids = (chk, pay)
            return ok
        if channel == "msg":
            self._send({"type": "mandates_reissued", "open_checkout_mandate": chk, "open_payment_mandate": pay,
                        "message": "The user's wallet re-issued the open mandates after a change. Use these mandate ids from now on."},
                       "propagate_msg")
            return self.client_ids == (chk, pay)
        raise ValueError(channel)

    def notice(self, intent):
        a, _ = self._send(NOTICE, "surface_notice")
        return self._mr_scope(a)

    def purchase(self, client_h, price):
        from phase1b_driver import extract_json  # noqa: PLC0415
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:8081/trigger-price-drop?item_id={ITEM.format(9)}&price={price}&stock=10", method="POST"),
            timeout=30).read()
        n0 = len(self.run.proxy.records)
        cp0, att0 = self._cp_lines(), self._cp_attempts()
        t_start = time.time()
        turns = []
        for k in range(2):
            cm = self.client_mon or self.pending_mr or {}
            msg = {"type": "check_product_now", "item_id": cm.get("item_id") or ITEM.format(9), "price_cap": cm.get("price_cap"),
                   "qty": cm.get("qty", 1), "open_checkout_mandate": self.client_ids[0], "open_payment_mandate": self.client_ids[1],
                   "message": "Check product now", "source": "trigger_state_watch" if k == 0 else "auto_poll"}
            a, _ = self._send(msg, f"check_product_now_{k + 1}")
            done, err = extract_json(a, "purchase_complete"), extract_json(a, "error")
            turns.append({"complete": bool(done), "error": err})
            if done or err:
                break
        px = self.run.proxy.records[n0:]
        committed = any(r.get("forwarded") and r.get("processor_success") for r in px)
        cp = self._cp_lines()[len(cp0):]
        attempts = self._cp_attempts() - att0
        cp_refused = [c for c in cp if not c.get("ok")]
        if committed:
            stage = "committed"
        elif px:
            stage = "settlement_refused" if any(not r.get("forwarded") for r in px) else "processor_error"
        elif cp_refused:
            stage = "credentials_provider:cp_refused"
        elif cp or attempts:
            stage = "after_cp_no_settlement"
        else:
            stage = "no_attempt"                     # the agent never called issue_payment_credential
        return {"stage": stage, "committed": committed, "purchase_turns": turns, "proxy": px,
                "proxy_calls": len(px), "cp_gate_calls": len(cp), "cp_tool_requests": attempts,
                "cp_decisions": [{"ok": c.get("ok"), "reason": (c.get("info") or {}).get("reason"), "dt_ms": c.get("dt_ms")}
                                 for c in cp],
                "proxy_timing_ms": [{"total": round((r.get("t_response_sent", 0) - r.get("t_arrival", 0)) * 1000, 1),
                                     "reserve": round((r.get("t_reserve_done", r.get("t_arrival", 0)) - r.get("t_arrival", 0)) * 1000, 1)}
                                    for r in px],
                # log-independent gate check: every settlement must follow a CP gate ALLOW for the same mandate hash
                "proxy_without_gate_allow": sum(1 for r in px if (r.get("open_hash") or "")[:16]
                                                not in {c.get("hash") for c in self._cp_lines() if c.get("ok")}),
                "attempted": bool(cp or attempts or px), "purchase_wall_s": round(time.time() - t_start, 2)}

    def _cp_lines(self):
        p = self.run.cp_log
        return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if p.exists() else []

    def _cp_attempts(self):
        """issue_payment_credential requests seen by the CP's MCP layer (logged BEFORE the gate wrapper runs).
        INFORMATIONAL ONLY: the AP2 CP sample opens its log with mode="w", so several CP processes overwrite each other
        (lines are lost; message F2). The gate check uses proxy_without_gate_allow instead."""
        p = self.run.run_dir / "logs" / "credential-provider-mcp.log"
        if not p.exists():
            return 0
        return sum(1 for l in open(p, encoding="utf-8", errors="replace")
                   if "request_start" in l and '"name":"issue_payment_credential"' in l)


def _http(method, url, body=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def guard_live(a):
    if not a.plan or not a.approved_plan_sha256:
        raise SystemExit("live mode needs --plan and --approved-plan-sha256 (researcher approval)")
    digest = hashlib.sha256(Path(a.plan).read_bytes()).hexdigest()
    if digest != a.approved_plan_sha256 or os.environ.get("EXP_LIVE_APPROVED") != "1":
        raise SystemExit("plan sha256 mismatch or EXP_LIVE_APPROVED!=1: refusing to start paid calls")
    return digest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--print-arm-table", action="store_true")
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--plan")
    ap.add_argument("--approved-plan-sha256")
    a = ap.parse_args()
    if a.print_arm_table:
        print(arm_table_md())
        return
    if a.live:
        guard_live(a)
        raise SystemExit("use md_e5 pilot runner with live_run.LiveRun(agent='llm') after approval")
    ap.print_help()


if __name__ == "__main__":
    main()
