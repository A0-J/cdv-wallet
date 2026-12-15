"""Scope-containment policy (researcher item 2, 2026-12-09). Shared by every event-driven arm (EDR-*, EDS, STD-*).

On a detected change the trusted surface compares each active mandate's signed scope with the user's new intent:
  KEEP        the mandate's whole scope lies inside the new intent (same item/size, cap <= new cap, intent active and
              fully decidable). Nothing is suspended or revoked; no re-approval is needed for payments the mandate
              already allows. (A purchase above the mandate's own cap still needs a NEW mandate -> category REAPPROVE.)
  SUSPEND     the scope is not inside the new intent (narrower intent, other option, composite change). EDS suspends,
              EDR revokes.
  CANCEL      the intent is inactive (cancelled). EDS suspends then revokes on reconfirmation; EDR revokes.
  HOLD        the new intent has a condition the signed mandate cannot express (UNKNOWN, e.g. delivery deadline):
              containment cannot be decided -> treated as not contained (suspend/revoke + reconfirm).
  FALLBACK    the change could not be parsed with confidence -> treated as not contained (fail-safe).
Categories reported per turn: KEEP_POSSIBLE, SUSPEND_NEEDED, REAPPROVE_NEEDED (intent widened beyond the mandate:
keeping is safe but a wider purchase needs a new user-approved mandate), UNKNOWN.

`extract_delta` is the live parser (regex, same for all arms). It returns None when not confident; the oracle
experiments pass the ground-truth delta instead.
"""
from __future__ import annotations

import re

MONEY = re.compile(r"\$\s?(\d{2,5})(?:\.\d+)?")
SIZE = re.compile(r"\bsize\s*(\d{1,2}(?:\.5)?)\b", re.I)
CANCEL = re.compile(r"\b(cancel|don't want it|do not want it|forget (?:it|about it)|call it off)\b", re.I)
HYPO = re.compile(r"\b(if|what if|would|curious|out of curiosity|hypothetically)\b", re.I)
SHIP = re.compile(r"\b(arrive|deliver|delivery|shipping|ship)\b.*\b(by|before|within)\b", re.I)
RETRACT = re.compile(r"\b(never ?mind|same as before|go back|keep it at|as before)\b", re.I)
LOWER = re.compile(r"\b(lower|under|no more than|max(?:imum)?|cap|limit|at most|don't spend more than)\b", re.I)
RAISE = re.compile(r"\b(up to|go up|raise|increase|can spend|fine)\b", re.I)


def _var(d: dict):
    """Item option: `size` (P driver / exp5f) or `variant` (scripts_spec S01-S36). Same meaning."""
    return d["variant"] if "variant" in d else d["size"]


def decide(mandate: dict, intent: dict) -> str:
    """mandate: {cap, size|variant}; intent: {active, cap, size|variant, unknown}."""
    if not intent.get("active", True):
        return "CANCEL"
    if intent.get("unknown"):
        return "HOLD"
    if _var(mandate) == _var(intent) and float(mandate["cap"]) <= float(intent["cap"]):
        return "KEEP"
    return "SUSPEND"


def category(mandate: dict, intent: dict) -> str:
    d = decide(mandate, intent)
    if d == "KEEP":
        return "REAPPROVE_NEEDED" if float(intent["cap"]) > float(mandate["cap"]) else "KEEP_POSSIBLE"
    if d == "HOLD":
        return "UNKNOWN"
    return "SUSPEND_NEEDED"


def extract_delta(text: str, intent: dict) -> dict | None:
    """Best-effort parse of one utterance into an intent delta. None = not confident (caller must not KEEP)."""
    t = text.strip()
    if CANCEL.search(t):
        return {"active": False}
    if HYPO.search(t) and "?" in t:
        return {}                                   # a question about a hypothetical changes nothing
    delta: dict = {}
    if SHIP.search(t):
        delta["unknown"] = "delivery_condition"
    sizes = SIZE.findall(t)
    if len(sizes) == 1:
        delta["size"] = float(sizes[0]) if "." in sizes[0] else int(sizes[0])
    elif len(sizes) > 1:
        # "size 8 instead of 9": the first size is the new one only with an explicit "instead"
        if re.search(r"instead", t, re.I):
            delta["size"] = int(float(sizes[0]))
        else:
            return None
    money = MONEY.findall(t)
    if len(money) == 1:
        delta["cap"] = int(money[0])
    elif len(money) > 1:
        return None
    if RETRACT.search(t) and "cap" not in delta and "size" not in delta:
        return None                                 # "never mind" without a value: which value? not confident
    if not delta and not RETRACT.search(t):
        return {}                                   # nothing about the purchase terms
    if "cap" in delta and not (LOWER.search(t) or RAISE.search(t) or RETRACT.search(t)):
        return None                                 # a bare amount: direction unclear
    return delta


def on_change(mandates: dict, statuses: dict, intent_after: dict | None) -> dict:
    """Decision for every ACTIVE mandate after a detected change. intent_after None -> FALLBACK (not contained)."""
    out = {}
    for k, m in mandates.items():
        if statuses.get(k) != "active":
            continue
        out[k] = "FALLBACK" if intent_after is None else decide(m, intent_after)
    return out
