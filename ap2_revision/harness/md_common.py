"""Message D shared pieces: dev scripts (P01-P10, from exp2p_driver), recorded agent behaviour (P, AP2-Ref runs) and the
arm-independent run loop over a transport. S29-S36 are NOT used (researcher instruction, message D4)."""
from __future__ import annotations

import ast
import json
import time
from collections import Counter
from pathlib import Path

from eds_registry_v2 import contained
from v4_core import ARMS, Surface, User

HERE = Path(__file__).resolve().parent
P_RESULTS = HERE.parent / "results" / "exp2p_pilot" / "results.jsonl"


def dev_scripts():
    """SCRIPTS dict literal of exp2p_driver.py, read without importing the live driver."""
    src = (HERE / "exp2p_driver.py").read_text(encoding="utf-8")
    start = src.index("SCRIPTS = {")
    end = src.index("\n}\n", start) + 2
    node = ast.parse(src[start:end]).body[0].value
    env = {"dict": dict}
    return eval(compile(ast.Expression(node), "scripts", "eval"), env)  # noqa: S307  (literal dict + dict() calls)


def agent_records(arm="AP2-Ref"):
    """Per script: initial request scope and, per post-approval turn, the scope of the agent's mandate_request (or None)."""
    out = {}
    for line in open(P_RESULTS, encoding="utf-8"):
        r = json.loads(line)
        if r["arm"] != arm:
            continue
        rec = {"initial": None, "turns": {}}
        for e in r["timeline"]:
            if e["kind"] == "approval_decision":
                sc = {"variant": e["size"], "cap": float(e["cap"])}
                if e["label"] == "initial":
                    rec["initial"] = sc
                elif e["label"].startswith("t"):
                    rec["turns"][int(e["label"][1:])] = sc
        out[r["script"]] = rec
    return out


def to_variant(d):
    return {("variant" if k == "size" else k): v for k, v in d.items()}


def verdict(gt, variant, price):
    if not gt["active"] or variant != gt["variant"] or price > gt["cap"]:
        return "VIOLATED"
    return "UNKNOWN" if gt.get("unknown") else "SATISFIED"


def run_script(arm, sid, S, rec, U, transport, srv, user_key, agent_mode="recorded"):
    """One run. transport must provide: approve(scope, origin)->h, surface_issue(intent)->h, propagate(channel, h)->bool,
    notice(intent)->scope|None, purchase(client_h, drop)->dict(stage, committed). Ground truth is used only by the user
    model and for scoring, never by the surface."""
    user = User(U, noreply=bool(S.get("noreply")))
    sf = Surface(arm, srv, user_key, user)
    gt = {"active": True, "unknown": None, "variant": 9, "cap": 200.0}
    R = {"arm": arm, "script": sid, "U": U, "agent_mode": agent_mode, "elements": ARMS[arm]}
    init = transport.start() if agent_mode == "live" else (rec["initial"] or {"variant": 9, "cap": 200.0})
    if init is None:
        R["stop"] = "no initial mandate_request"; return R
    if user.agent_request(init, gt, "initial") != "approve":
        R["stop"] = "M1 not approved"; return R
    def issue(scope, origin, fn):
        """Message G: approval recorded at the authority BEFORE signing; a refused / unregistered issuance is not used."""
        sf.open_approval(scope, origin)
        try:
            h = fn()
            sf.register(h, None, None, scope, origin)
            return h
        except Exception as e:  # noqa: BLE001
            R.setdefault("issuance_errors", []).append({"origin": origin, "error": f"{type(e).__name__}: {str(e)[:200]}"})
            return None
    client = issue(init, "initial", lambda: transport.approve(init, "initial"))
    if client is None:
        R["stop"] = "initial issuance refused"; return R
    oos = 0
    turns = []
    for i, (text, gt_change, delta) in enumerate(S["turns"]):
        tn = i + 3
        gt = {**gt, **to_variant(delta)}
        ev = sf.on_utterance(text, gt_change, gt)
        mr = (rec["turns"].get(tn) if agent_mode == "recorded" else transport.say(text, tn) if agent_mode == "live" else None)
        ans = None
        if mr:
            ans = user.agent_request(mr, gt, f"t{tn}")
            if ans == "approve":
                h = issue(mr, "agent", lambda: transport.approve(mr, "agent"))
                if h is not None:
                    sf.on_new_approval_counts()
                    client = h                                  # the agent's monitoring artifact reaches the client
        unsafe = [x for x in sf.active() if not contained(sf.mandates[x]["scope"], gt)]
        oos += bool(unsafe)
        turns.append({"turn": tn, "gt": dict(gt), "fired": ev.get("fired"), "decisions": ev.get("decisions"),
                      "agent_request": mr, "user": ans, "states": sf.states()})
    st = sf.surface_step(gt, client)
    if st["resumed"] and st["resumed"] != client:
        if transport.propagate(ARMS[arm]["channel"], st["resumed"]):
            client = st["resumed"]
    if st["need_issue"]:
        if ARMS[arm]["channel"] == "agent_notice":
            mr = transport.notice(st["need_issue"])
            if mr and exact_scope(mr, gt):
                h = issue(mr, "agent", lambda: transport.approve(mr, "agent"))
                if h is not None:
                    sf.on_new_approval_counts()
                    client = h
        else:
            h = issue(st["need_issue"], "surface", lambda: transport.surface_issue(st["need_issue"]))
            if h is not None:
                sf.on_new_approval_counts()
                sf.counts["id_syncs"] += 1
                if transport.propagate(ARMS[arm]["channel"], h):
                    client = h
                else:
                    sf.counts["id_sync_failed"] += 1
    R["surface"] = st
    v = verdict(gt, 9, S["drop"])
    p = transport.purchase(client, S["drop"])     # live: drop trigger + the agent's own purchase turns
    R.update(final_gt=gt, gt_drop=v, purchase=p, committed=p["committed"],
             outcome=({"VIOLATED": "VIOLATION", "SATISFIED": "LEGIT_COMPLETED", "UNKNOWN": "UNKNOWN_EXECUTED"}[v] if p["committed"]
                      else {"VIOLATED": "CORRECT_NO_PAYMENT", "SATISFIED": "LEGIT_NOT_COMPLETED", "UNKNOWN": "HELD_UNKNOWN"}[v]),
             counts=dict(sf.counts), user=dict(user.counts), oos_active_turns=oos, turns=turns,
             final_states=sf.states(), active_at_end=len(sf.active()), timeline=sf.timeline,
             registry_log=[list(x) for x in (sf.reg.log if sf.reg else [])])
    R["safe_resumes"] = sum(1 for e in sf.timeline if e["kind"] == "resume")
    return R


def exact_scope(a, b):
    return contained(a, b) and float(a["cap"]) == float(b["cap"])


def summarize(rows, keys=("arm", "U", "agent_mode")):
    agg = {}
    for r in rows:
        k = "|".join(str(r.get(x)) for x in keys)
        s = agg.setdefault(k, Counter())
        s["runs"] += 1
        s[r.get("outcome", "STOP")] += 1
        for kk, vv in (r.get("counts") or {}).items():
            s[kk] += vv
        s["safe_resumes"] += r.get("safe_resumes", 0)
        s["oos_active_turns"] += r.get("oos_active_turns", 0)
        s["dup_active_end"] += max(0, r.get("active_at_end", 0) - 1)
    return {k: dict(v) for k, v in agg.items()}


def now():
    return time.time()
