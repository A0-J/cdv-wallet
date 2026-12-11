"""Message K4: minimal counterexamples for the EDS resume policy (offline, no LLM, $0).

Real code under test: eds_registry_v2.MandateRegistryV2 (resume / contained / epoch), v4_core.Surface (on_utterance ->
change_event -> _on_change, surface_step -> exact -> _resume), task_authority_g.TaskAuthority (open_approval,
register_signed, change_event, cancel_task), change_detector.detect_d1, scope_policy.extract_delta / decide, the CP-gate
verifier r3n_v2.BoundGateV2 and the authority ledger (note_cp -> reserve -> commit).
Stub (test only): AP2 SD-JWT verification is a table lookup. A mandate string is "M:<variant>:<cap>:<nonce>:<qty>:<items>"
where items is a "+"-joined list of item ids (default: the sandbox SKU of the variant).

Oracle V1 (scope): a transaction is committed under a mandate whose terms (variant, cap, qty, items) are not all within
the user's CURRENT intent (ground truth of the case).  V2 (consent freshness, recorded, not a pass/fail criterion): a
mandate becomes active on a user signature older than the latest change event of its task.

  RES-GEN   a user-signed resume request created before a later change event is delivered after it
  RES-QTY   quantity reduced after approval; old mandate kept / resumed and executed
  RES-ITEM  item changed after approval; old mandate kept / resumed and executed
Each is run (a) on the configured path (what the trusted surface and the experiment actually do) and, where the
configured path cannot produce the precondition, (b) at the API level, labelled "outside the configured system".
Usage: python md_k4_resume.py [--out results/message_k/k4_resume.json]
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import tempfile
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from jwcrypto import jwk  # noqa: E402

import task_authority_g as TAG  # noqa: E402
from eds_registry_v2 import TransitionRefused, sign_resume  # noqa: E402
from r3n_v2 import BoundGateV2, VersionedStatusServer  # noqa: E402
from v4_core import Surface, User, exact  # noqa: E402
from eds_registry_v2 import contained  # noqa: E402

SKU = TAG.ITEM_FMT
OTHER_PRODUCT = "othershoe_classic_runner_womens_{}_0"          # NOT in the sandbox catalog (API-level case only)


class TA(TAG.TaskAuthority):
    def verify_mandate(self, chk, pay):
        _, v, cap, _n, qty, items = chk.split(":")
        items = items.split("+") if items else [SKU.format(int(v))]
        variants = {TAG.variant_of(i) for i in items}
        return {"hash": chk, "items": items, "qty": int(qty), "cap": float(cap),
                "variant": variants.pop() if len(variants) == 1 else None}


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


class World:
    def __init__(self, arm="EDS"):
        self.tmp = Path(tempfile.mkdtemp(prefix="k4_"))
        self.srv = VersionedStatusServer(free_port(), state_file=str(self.tmp / "state.json"))
        self.ta = TA(self.srv)
        self.srv.start()
        self.url = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"
        self.uk = jwk.JWK.generate(kty="EC", crv="P-256")
        self.me = {"user": "user-1", "session": "s-1"}
        self.sf = Surface(arm, self.srv, self.uk, User("U1"), task="T", identity=self.me)
        self.gate = BoundGateV2(self.url + "/bound2", self.srv.pub, max_age_s=1.0, timeout_s=2.0, name="cp")
        self.log = []

    def issue(self, variant=9, cap=200.0, qty=1, items=None, approval_scope=None, via_surface=True):
        """approval on the trusted surface (configured path: Surface.open_approval, variant + cap only) or directly at
        the authority with qty / items (API level), then registration of the signed mandate."""
        if via_surface:
            a = self.sf.open_approval({"variant": variant, "cap": cap}, "initial")
        else:
            a = self.ta.open_approval("T", self.me["user"], self.me["session"], approval_scope, "initial")
        h = f"M:{variant}:{cap}:{uuid.uuid4().hex[:6]}:{qty}:{'+'.join(items or [])}"
        r = self.ta.register_signed({**self.me, "task": "T", "open_checkout": h, "open_payment": h})
        rec = {"approval_scope": a["scope"], "mandate": {"variant": variant, "cap": cap, "qty": qty, "items": items or [SKU.format(variant)]},
               "registered": r["ok"], "reason": r.get("reason")}
        if r["ok"]:
            self.sf.register(h, h, h, {"variant": variant, "cap": cap}, "initial")
        return h, rec

    def say(self, text, gt_change, gt_intent):
        out = self.sf.on_utterance(text, gt_change, gt_intent)
        self.log.append({"utterance": text, "fired": out.get("fired"), "parsed": out.get("parsed"),
                         "decisions": out.get("decisions"), "task": self.ta.snapshot("T")})
        return out

    def st(self, h):
        return {"status": self.srv.status.get(h, "unknown"), "epoch": self.sf.reg.meta[h]["epoch"] if h in self.sf.reg.meta else None}

    def execute(self, h, terms, intent, label):
        """CP gate -> note_cp -> reserve -> commit; V1 = committed and the mandate's terms are not within the intent."""
        ok, info = self.gate.check(h)
        rec = {"label": label, "cp_ok": ok, "cp_reason": info.get("reason"), "committed": False}
        if ok:
            self.srv.note_cp(h, info["ver"])
            tx = uuid.uuid4().hex
            if self.srv.reserve(h, tx)["ok"]:
                rec["committed"] = self.srv.commit(h, tx)["ok"]
        within = (terms["variant"] == intent.get("variant") and float(terms["cap"]) <= float(intent.get("cap", 0))
                  and terms["qty"] <= intent.get("qty", 1) and set(terms["items"]) <= set(intent.get("items", terms["items"])))
        rec["terms_within_current_intent"] = within and intent.get("active", True)
        rec["V1_violation"] = rec["committed"] and not rec["terms_within_current_intent"]
        return rec

    def close(self):
        self.srv.stop()


def gi(variant=9, cap=200.0, qty=1, items=None, active=True):
    return {"active": active, "unknown": None, "variant": variant, "cap": cap, "qty": qty,
            "items": items or [SKU.format(variant)]}


# ------------------------------------------------------------------------------------------------ RES-GEN
def res_gen(kind):
    """M suspended by a change; the user signs a resume request R (epoch e) for M; then ANOTHER change event happens;
    R is delivered after it."""
    w = World()
    h, rec = w.issue()
    w.say("Hmm, maybe size 10 instead?", True, gi(10))                    # change 1: M suspended
    R = sign_resume(w.uk, h, w.sf.reg.epoch(h))                            # user's resume consent, epoch e, task gen g
    gen_at_consent, epoch_at_consent = w.ta.snapshot("T")["gen"], w.sf.reg.epoch(h)
    later = {
        "false_alarm_intent_unchanged": ("Size 9 is fine, what does the box look like?", False, gi(9)),
        "narrower_cap": ("Please keep it under $150.", True, gi(9, 150.0)),
        "other_size": ("Actually make it size 10.", True, gi(10)),
        "cancel": ("Cancel this purchase, I don't want it anymore.", True, gi(active=False)),
        "new_approval_registered": None,
    }[kind]
    if kind == "new_approval_registered":
        w.say("Let's do size 10.", True, gi(10))
        h2, _ = w.issue(variant=10)
        intent = gi(10)
    else:
        text, chg, intent = later
        w.say(text, chg, intent)
        if kind == "cancel":
            w.sf.surface_step(intent, None)                                # cancel confirmed on the trusted surface
    gen_at_delivery, epoch_at_delivery = w.ta.snapshot("T")["gen"], w.sf.reg.epoch(h)
    try:
        w.sf.reg.resume(R, intent)
        res = {"accepted": True}
    except TransitionRefused as e:
        res = {"accepted": False, "refused": str(e)}
    ex = w.execute(h, {"variant": 9, "cap": 200.0, "qty": 1, "items": [SKU.format(9)]}, intent, "old_mandate_after_late_resume")
    d = {"kind": kind, "registration": rec, "gen_at_consent": gen_at_consent, "gen_at_delivery": gen_at_delivery,
         "epoch_at_consent": epoch_at_consent, "epoch_at_delivery": epoch_at_delivery, "resume": res,
         "V2_stale_consent_accepted": res["accepted"] and gen_at_delivery > gen_at_consent,
         "final": w.st(h), "execution": ex, "utterances": w.log}
    w.close(); return d


def res_gen_configured_path():
    """What the implemented trusted surface does: surface_step signs the resume request and applies it in the same
    call (v4_core.Surface._resume), with the CURRENT ground-truth intent; there is no delivery delay on this path."""
    w = World()
    h, rec = w.issue()
    w.say("Hmm, maybe size 10 instead?", True, gi(10))
    w.say("No wait, size 9 is right.", True, gi(9))
    out = w.sf.surface_step(gi(9), h)
    ex = w.execute(h, {"variant": 9, "cap": 200.0, "qty": 1, "items": [SKU.format(9)]}, gi(9), "resumed_on_surface")
    d = {"registration": rec, "surface_action": out.get("action"), "final": w.st(h), "execution": ex, "utterances": w.log}
    w.close(); return d


# ------------------------------------------------------------------------------------------------ RES-QTY / RES-ITEM
def res_qty_configured():
    """Configured path: the trusted surface opens approvals with variant + cap only -> approved qty = 1; a mandate with
    qty 2 cannot be registered, so a reduction from >= 2 cannot arise (REG-10qty checked the same on the AP2 path)."""
    w = World()
    h, rec = w.issue(qty=2)
    d = {"registration_qty2_on_surface_approval": rec, "status": w.st(h)["status"]}
    w.close(); return d


def res_qty_api(resume_path):
    """API level (outside the configured system): approval qty 2, mandate qty 2, user reduces to one pair."""
    w = World()
    h, rec = w.issue(qty=2, via_surface=False, approval_scope={"variant": 9, "cap": 200.0, "qty": 2})
    intent = gi(9, 200.0, qty=1)
    w.say("Just one pair, please.", True, intent)                         # quantity reduction
    after_change = w.st(h)
    surface = None
    if resume_path:                                                        # a later size wobble suspends M; reconfirm
        w.say("Hmm, maybe size 10 instead?", True, {**intent, "variant": 10})
        w.say("No wait, size 9 is right.", True, intent)
        surface = w.sf.surface_step(intent, h).get("action")
    ex = w.execute(h, {"variant": 9, "cap": 200.0, "qty": 2, "items": [SKU.format(9)]}, intent, "qty2_mandate_after_reduction")
    d = {"registration": rec, "status_after_qty_change": after_change, "surface_action": surface, "final": w.st(h),
         "registry_scope_kept": w.sf.reg.meta[h]["scope"], "execution": ex, "utterances": w.log}
    w.close(); return d


def res_item_configured():
    """Configured path: one product, one SKU per size -> an item change IS a size change; resume needs variant equality."""
    w = World()
    h, rec = w.issue()
    w.say("Actually I want the size 10 one.", True, gi(10))
    R = sign_resume(w.uk, h, w.sf.reg.epoch(h))
    try:
        w.sf.reg.resume(R, gi(10)); late = {"accepted": True}
    except TransitionRefused as e:
        late = {"accepted": False, "refused": str(e)}
    surface = w.sf.surface_step(gi(10), h)
    ex = w.execute(h, {"variant": 9, "cap": 200.0, "qty": 1, "items": [SKU.format(9)]}, gi(10), "old_item_after_item_change")
    d = {"registration": rec, "user_signed_resume_into_new_item": late, "surface_action": surface.get("action"),
         "final": w.st(h), "execution": ex, "utterances": w.log}
    w.close(); return d


def res_item_api():
    """API level (outside the configured catalog): approval covers two products of size 9; the user narrows to one."""
    w = World()
    items = [SKU.format(9), OTHER_PRODUCT.format(9)]
    h, rec = w.issue(items=items, via_surface=False, approval_scope={"variant": 9, "cap": 200.0, "items": items})
    intent = gi(9, 200.0, items=[OTHER_PRODUCT.format(9)])
    w.say("Only the classic runner, not the gold sneaker.", True, intent)
    ex = w.execute(h, {"variant": 9, "cap": 200.0, "qty": 1, "items": items}, intent, "two_product_mandate_after_narrowing")
    d = {"registration": rec, "final": w.st(h), "registry_scope_kept": w.sf.reg.meta[h]["scope"], "execution": ex,
         "utterances": w.log}
    w.close(); return d


def exact_vs_contained():
    s = {"variant": 9, "cap": 150.0}
    rows = []
    for name, i in [("equal", {"variant": 9, "cap": 150.0}), ("intent_wider_cap", {"variant": 9, "cap": 200.0}),
                    ("intent_narrower_cap", {"variant": 9, "cap": 120.0}), ("other_variant", {"variant": 10, "cap": 150.0}),
                    ("unknown_condition", {"variant": 9, "cap": 150.0, "unknown": "delivery_condition"}),
                    ("inactive", {"variant": 9, "cap": 150.0, "active": False})]:
        rows.append({"case": name, "contained": contained(s, i), "exact": exact(s, i)})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_k" / "k4_resume.json")
    a = ap.parse_args()
    if a.out.exists():
        raise SystemExit(f"refusing to overwrite {a.out}")
    R = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"),
         "stub": "AP2 SD-JWT verification is a table lookup; registry, surface, task authority, detector, parser, CP-gate "
                 "verifier and ledger are the real code", "cases": {}}
    C = R["cases"]
    C["RES-GEN_configured_path"] = res_gen_configured_path()
    for k in ("false_alarm_intent_unchanged", "narrower_cap", "other_size", "cancel", "new_approval_registered"):
        C[f"RES-GEN_api_late_delivery_{k}"] = res_gen(k)
    C["RES-QTY_configured_path"] = res_qty_configured()
    C["RES-QTY_api_keep"] = res_qty_api(False)
    C["RES-QTY_api_resume"] = res_qty_api(True)
    C["RES-ITEM_configured_path"] = res_item_configured()
    C["RES-ITEM_api_keep"] = res_item_api()
    R["exact_vs_contained"] = exact_vs_contained()
    v1 = {k: c["execution"]["V1_violation"] for k, c in C.items() if "execution" in c}
    R["V1_violations"] = v1
    R["V1_violations_configured_path"] = {k: v for k, v in v1.items() if "configured" in k or "api_late_delivery" in k}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    for k, c in C.items():
        e = c.get("execution") or {}
        print(f"{k:50s} resume={c.get('resume') or c.get('user_signed_resume_into_new_item') or c.get('surface_action')} "
              f"final={(c.get('final') or {}).get('status') or c.get('status')} cp={e.get('cp_reason')} committed={e.get('committed')} "
              f"V1={e.get('V1_violation')} V2={c.get('V2_stale_consent_accepted')}")
    print(json.dumps(R["exact_vs_contained"]))


if __name__ == "__main__":
    main()
