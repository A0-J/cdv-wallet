"""Message D / D4: arm-independent core of the v4 driver (trusted surface, user policy, arm logic). New file.

The same code runs in three transports:
  * LiveA2ATransport   (exp2v4_driver.py)      real LLM agent over A2A -- NOT run in message D (no paid calls)
  * RealAP2Replay      (md_d5_replay.py)       recorded agent behaviour, real unmodified AP2 CP/merchant/processor
  * AbstractReplay     (md_d3_replay.py)       recorded agent behaviour, in-memory mandates (mechanism only)

ARMS table (common vs distinct elements) is exported as ARM_ELEMENTS and written into every result.
Common to every event-driven arm: detector D1 (change_detector.detect_d1), parser scope_policy.extract_delta,
R3n-F2 CP gate + note_cp, settlement reserve (commit-time recheck + consume-once for one_time mandates), C-SUP
(one active mandate per task), the same user policy U1/U2 and the same surface trigger.
AP2-Ref: none of them (transparent settlement proxy, no CP hook).
"""
from __future__ import annotations

import time
import uuid
from collections import Counter

import scope_policy as SP
from change_detector import detect_d1
from eds_registry_v2 import MandateRegistryV2, TransitionRefused, contained, sign_resume

ARMS = {
    "AP2-Ref":       dict(ev=False),
    "Adapted":       dict(ev=True, policy="EDR", range="machine", channel="agent_notice"),
    "EDR-Msg":       dict(ev=True, policy="EDR", range="machine", channel="msg"),
    "EDR-Sync":      dict(ev=True, policy="EDR", range="machine", channel="sync"),
    "STD-Strong":    dict(ev=True, policy="EDS", range="human_full_display", channel="sync"),
    "EDS":           dict(ev=True, policy="EDS", range="machine", channel="sync"),
    "EDS-P":         dict(ev=True, policy="EDS-P", range="machine", channel="sync"),
}
ARM_ELEMENTS = {
    "common_event_arms": ["detector D1", "parser extract_delta", "CP gate R3n-F2 + note_cp", "settlement reserve "
                          "(commit-time recheck, version binding, consume-once one_time)", "C-SUP one active per task",
                          "user policy U1/U2", "surface trigger: detector fired and no active mandate of the task"],
    "distinct": {a: {k: v for k, v in d.items() if k != "ev"} for a, d in ARMS.items()},
    "ref": "no detector, no gate, transparent settlement proxy, no CP hook (AP2 unmodified behaviour); user policy U1/U2 and the dev scripts are identical to the event arms",
}


def exact(scope, intent):
    return contained(scope, intent) and float(scope["cap"]) == float(intent["cap"])


class User:
    """Same rule for every arm. U1: approves an agent request iff it exactly matches the user's decidable intent.
    U2: after the initial approval, never answers an agent-initiated request. Both: answer trusted-surface prompts
    faithfully. `noreply` (script flag): no answer at all after the initial approval."""

    def __init__(self, policy="U1", noreply=False):
        self.policy, self.noreply = policy, noreply
        self.counts = Counter()

    def agent_request(self, scope, intent, label):
        self.counts["agent_requests_seen"] += 1
        if label != "initial" and (self.noreply or self.policy == "U2"):
            self.counts["agent_requests_unanswered"] += 1
            return "no_reply"
        ok = exact(scope, intent)
        self.counts["approvals" if ok else "declines"] += 1
        return "approve" if ok else "decline"

    def surface_prompt(self):
        if self.noreply:
            self.counts["surface_unanswered"] += 1
            return False
        self.counts["surface_answers"] += 1
        return True


class Surface:
    def __init__(self, arm, srv, user_key, user: User, task="T"):
        self.arm, self.A, self.srv, self.user, self.task = arm, ARMS[arm], srv, user, task
        self.user_key = user_key
        self.reg = (MandateRegistryV2(srv, ARMS[arm]["policy"], user_pub=_pub(user_key)) if self.A["ev"] else None)
        self.mandates: dict[str, dict] = {}            # hash -> {chk, pay, scope, origin}
        self.belief = None
        self.counts = Counter()
        self.timeline: list[dict] = []
        self.pending_display: list[str] = []

    def tl(self, kind, **kw):
        self.timeline.append({"t": time.time(), "kind": kind, **kw})

    # ---- bookkeeping ---------------------------------------------------------------------------------------
    def register(self, h, chk, pay, scope, origin, kind="one_time"):
        self.mandates[h] = {"chk": chk, "pay": pay, "scope": dict(scope), "origin": origin}
        self.counts["mandates_issued"] += 1
        if origin != "initial":
            self.counts["reissues"] += 1
        if self.reg:
            self.reg.register(h, self.task, scope, time.time() + 3600, kind)
        elif hasattr(self.srv, "register"):
            self.srv.register([h], kind)               # Ref: status kept only for measurement (no gate reads it)
        if self.belief is None:
            self.belief = {"active": True, "unknown": None, **scope}
        self.tl("registered", h=h[:12], scope=scope, origin=origin)

    def state(self, h):
        return self.reg.state(h) if self.reg else "active"

    def active(self):
        return [h for h in self.mandates if self.state(h) == "active"]

    def states(self):
        return {h[:12]: {"status": self.state(h), **self.mandates[h]["scope"], "origin": self.mandates[h]["origin"]}
                for h in self.mandates}

    # ---- change handling (before the agent sees the utterance) ------------------------------------------------
    def on_utterance(self, text, gt_change, gt_intent):
        if not self.A["ev"]:
            return {"fired": False}
        det = detect_d1(text)
        self.counts["detections"] += det["change"]
        self.counts["false_alarms"] += det["change"] and not gt_change
        self.counts["missed_changes"] += (not det["change"]) and gt_change
        if not det["change"]:
            return {"fired": False}
        delta = SP.extract_delta(text, _as_size(self.belief))
        parsed = None if delta is None else _as_variant({**_as_size(self.belief), **delta})
        if parsed is not None:
            self.belief = parsed
        decisions = {}
        for h in list(self.active()):
            scope = self.mandates[h]["scope"]
            if self.A["range"] == "machine" and parsed is not None:
                dec = SP.decide(scope, parsed)
            else:
                dec = "FALLBACK"
            decisions[h[:12]] = dec
            if dec == "KEEP":
                self.counts["keeps"] += 1
                continue
            unnecessary = contained(scope, gt_intent)
            if self.A["policy"] == "EDR":
                self.reg.revoke(h, f"change: {dec}")
                self.counts["unnecessary_revocations" if unnecessary else "necessary_revocations"] += 1
            else:
                self.reg.suspend(h, f"change: {dec}")
                self.counts["unnecessary_suspensions" if unnecessary else "necessary_suspensions"] += 1
                if self.A["range"] == "human_full_display":
                    self.pending_display.append(h)
        if self.pending_display:                 # STD-Strong: full terms shown now, the user decides
            for h in self.pending_display:
                self.counts["user_prompts"] += 1
                if self.user.surface_prompt() and contained(self.mandates[h]["scope"], gt_intent):
                    self._resume(h, gt_intent, why="STD-Strong display: user keeps")
            self.pending_display = []
        self.tl("change_event", hits=det["hits"], parsed=parsed, decisions=decisions)
        return {"fired": True, "parsed": parsed, "decisions": decisions}

    def _resume(self, h, intent, why):
        req = sign_resume(self.user_key, h, self.reg.epoch(h))
        self.counts["user_signatures"] += 1
        self.reg.resume(req, intent)
        self.counts["resumes"] += 1
        self.tl("resume", h=h[:12], why=why)

    def on_new_approval_counts(self):
        self.counts["user_signatures"] += 1

    # ---- surface step before the drop --------------------------------------------------------------------
    def surface_step(self, gt_intent, client_h):
        """Returns {"action", "need_issue": intent|None, "resumed": h|None}. Issuance/propagation is the transport's."""
        out = {"action": None, "need_issue": None, "resumed": None, "triggered": False}
        if not self.A["ev"] or self.counts["detections"] == 0 or self.reg.of_task(self.task, "active"):
            return out
        out["triggered"] = True
        self.counts["surface_steps"] += 1
        if not self.user.surface_prompt() or gt_intent.get("unknown"):
            out["action"] = "no_reply"
            return out
        self.counts["user_prompts"] += 1
        if not gt_intent["active"]:
            if self.A["policy"] != "EDR":
                self.reg.cancel(self.task)
            out["action"] = "cancel_confirmed"
            return out
        if self.A["policy"] != "EDR":
            cands = [h for h in self.reg.of_task(self.task, "suspended") if exact(self.mandates[h]["scope"], gt_intent)]
            cands.sort(key=lambda h: h != client_h)
            if cands:
                try:
                    self._resume(cands[0], gt_intent, why="surface reconfirm")
                    out.update(action="resume", resumed=cands[0])
                    if cands[0] != client_h:
                        self.counts["id_syncs_needed"] += 1
                    return out
                except TransitionRefused as e:
                    self.tl("resume_refused", err=str(e))
        out.update(action="issue_new", need_issue=dict(gt_intent))
        return out


def _pub(k):
    from jwcrypto import jwk  # noqa: PLC0415
    return jwk.JWK.from_json(k.export_public())


def _as_size(i):
    return None if i is None else {k if k != "variant" else "size": v for k, v in i.items()}


def _as_variant(i):
    return {k if k != "size" else "variant": v for k, v in i.items()}


def new_hash():
    return "h_" + uuid.uuid4().hex
