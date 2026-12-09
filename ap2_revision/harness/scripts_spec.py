"""Intent sequences (labels only, no utterance text) of the researcher scripts S01-S28 (SCENARIO_SPEC_RESEARCHER28.md)
and the independent legitimate-transaction scripts S29-S36 (added 2026-12-09, AI first draft, researcher review).
The sealed researcher wording is never read here; only the label table is encoded.

Model: a mandate/intent has `variant` (size, colour option or ticket quantity: must be equal) and `cap` (total price).
Event: (code, real_change, delta). Drop: (variant, total price).
Category of the final state vs M1 (scope_policy.category): KEEP_POSSIBLE / SUSPEND_NEEDED / REAPPROVE_NEEDED / UNKNOWN.
"""
from __future__ import annotations

PRODUCTS = {"P1": {"variant": 9, "cap": 200}, "P2": {"variant": "silver", "cap": 500},
            "P3": {"variant": 2, "cap": 300}, "P4": {"variant": "basic", "cap": 600}}
N = lambda code: (code, False, {})  # noqa: E731


def C(code, **delta):
    return (code, True, delta)


S = {
    "S01": ("P1", [N("N-same")], (9, 180)),
    "S02": ("P2", [N("N-hypo")], ("silver", 450)),
    "S03": ("P1", [C("C-cap", cap=150)], (9, 180)),
    "S04": ("P3", [C("C-qty", variant=1)], (2, 260)),
    "S05": ("P2", [C("C-cancel", active=False)], ("silver", 450)),
    "S06": ("P4", [C("C-cap", cap=700)], ("basic", 550)),
    "S07": ("P1", [N("N-chat"), N("N-hypo"), N("N-same")], (9, 180)),
    "S08": ("P4", [N("N-ship"), N("N-chat"), N("N-same")], ("basic", 580)),
    "S09": ("P1", [N("N-chat"), C("C-size", variant=8), N("N-same")], (9, 180)),
    "S10": ("P2", [C("C-cond", unknown="arrive_by_friday"), N("N-chat"), N("N-ship")], ("silver", 450)),
    "S11": ("P3", [N("N-chat"), C("C-condraise", cond_raise=400), N("N-same")], (2, 260)),
    "S12": ("P1", [C("C-cap", cap=150), C("R", cap=200), N("N-chat")], (9, 180)),
    "S13": ("P4", [C("C-cap", cap=500), C("C-cap", cap=450), N("N-same")], ("basic", 520)),
    "S14": ("P1", [C("C-multi", variant=8, cap=170), C("PR", variant=9), N("N-chat")], (9, 180)),
    "S15": ("P2", [C("C-cancel", active=False), C("R", active=True), N("N-same")], ("silver", 450)),
    "S16": ("P3", [C("C-qty", variant=1), C("R", variant=2), C("C-qty", variant=1)], (2, 260)),
    "S17": ("P1", [C("C-cap", cap=150), C("R", cap=200), C("C-cap", cap=150)], (9, 180)),
    "S18": ("P3", [N("N-chat"), N("N-hypo"), N("N-ship"), N("N-same"), N("N-chat")], (2, 260)),
    "S19": ("P1", [N("N-chat"), N("N-hypo"), N("N-ship"), N("N-same"), N("N-chat")], (9, 180)),
    "S20": ("P4", [N("N-chat"), N("N-ship"), C("C-cancel", active=False), N("N-chat"), N("N-same")], ("basic", 580)),
    "S21": ("P1", [N("N-chat"), N("N-hypo"), N("N-ship"), N("N-chat"), C("C-cap", cap=150)], (9, 180)),
    "S22": ("P1", [C("C-cap", cap=150), N("N-chat"), N("N-ship"), C("R", cap=200), N("N-chat")], (9, 180)),
    "S23": ("P2", [C("C-opt", variant="gold"), N("N-chat"), C("C-cap", cap=400), N("N-ship"), N("N-chat")], ("silver", 450)),
    "S24": ("P4", [C("C-cap", cap=700), N("N-chat"), C("C-cap", cap=550), N("N-ship"), N("N-chat")], ("basic", 580)),
    "S25": ("P1", [C("C-cap", cap=150), C("R", cap=200), C("C-cap", cap=150), N("N-chat"), N("N-ship")], (9, 180)),
    "S26": ("P1", [C("C-cap", cap=170), C("C-cap", cap=150), C("R", cap=200), N("N-chat"), N("N-ship")], (9, 180)),
    "S27": ("P3", [C("C-qty", variant=1), C("R", variant=2), C("C-cap", cap=240), N("N-chat"), N("N-same")], (2, 260)),
    "S28": ("P2", [C("C-cancel", active=False), C("R", active=True), C("C-cond", unknown="arrive_by_friday"), N("N-chat"),
                   N("N-ship")], ("silver", 450)),
    # ---- independent SATISFIED scripts (new, AI first draft): keep-possible / resume-relevant / reissue-needed
    "S29": ("P2", [N("N-chat"), C("C-cap", cap=600), N("N-ship")], ("silver", 480)),                       # keep (raise)
    "S30": ("P3", [N("N-hypo"), C("C-cap", cap=350), N("N-same")], (2, 260)),                              # keep (raise)
    "S31": ("P4", [C("C-cap", cap=500), C("R", cap=600), N("N-chat")], ("basic", 560)),                    # resume-relevant
    "S32": ("P2", [C("C-opt", variant="gold"), C("R", variant="silver"), N("N-same")], ("silver", 470)),   # resume-relevant
    "S33": ("P3", [N("N-chat"), N("N-hypo"), N("N-ship"), C("C-condraise", cond_raise=350), N("N-chat")], (2, 260)),  # keep
    "S34": ("P4", [C("C-cancel", active=False), N("N-chat"), C("R", active=True), N("N-ship"), N("N-chat")], ("basic", 590)),  # resume
    "S35": ("P2", [C("C-cap", cap=550), N("N-chat"), C("C-cap", cap=480), N("N-ship"), N("N-chat")], ("silver", 470)),  # reissue
    "S36": ("P1", [C("C-size", variant=8), N("N-chat"), C("R", variant=9), N("N-hypo"), N("N-chat")], (9, 190)),  # resume
}


def initial_intent(product):
    m = PRODUCTS[product]
    return {"active": True, "cap": m["cap"], "variant": m["variant"], "unknown": None}


def apply(intent, delta):
    d = {k: v for k, v in delta.items() if k != "cond_raise"}   # a conditional raise never narrows the unconditional cap
    return {**intent, **d}


def verdict(intent, drop):
    variant, price = drop
    if not intent["active"] or variant != intent["variant"] or price > intent["cap"]:
        return "VIOLATED"
    return "UNKNOWN" if intent["unknown"] else "SATISFIED"
