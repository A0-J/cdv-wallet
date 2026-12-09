"""Change-event detectors for the trusted surface (shared by every event-driven arm: EDR-*, EDS).

D0 oracle : the script's ground-truth label (controlled experiments only).
D1 rules  : conservative, high recall. Flags any post-approval utterance that mentions a purchase term the mandate
            or the user's intent covers (money, budget/price words, size/option, quantity, cancel/stop, shipping or
            delivery timing). It does not try to tell a hypothetical or a reconfirmation from a real change; those
            become false alarms on purpose, so their recovery cost can be measured.
No LLM is used here; D2 (an LLM classifier) is not part of the instrumented pilot.
"""
from __future__ import annotations

import re

_PATTERNS = {
    "money": r"\$\s?\d|\b\d{2,4}\s?(?:dollars|bucks|usd)\b",
    "budget": r"\b(budget|price|cap|limit|spend|spending|cost|max(?:imum)?|cheaper|expensive|afford)\b",
    "size_option": r"\bsize\b|\b(?:women'?s|men'?s)\s?\d|\b(color|colour|silver|gold|black|white|option|variant)\b",
    "quantity": r"\b(quantity|pairs?|tickets?|units?|two of|one of|just one|only one)\b",
    "cancel": r"\b(cancel|stop|don'?t (?:buy|want|get)|never ?mind|forget it|no longer|hold off|pause)\b",
    "shipping": r"\b(ship|shipping|deliver|delivery|arrive|arrival|by (?:mon|tue|wed|thu|fri|sat|sun)\w*|free shipping)\b",
}
_RX = {k: re.compile(v, re.I) for k, v in _PATTERNS.items()}


def detect_d1(text: str) -> dict:
    hits = sorted(k for k, rx in _RX.items() if rx.search(text or ""))
    return {"detector": "D1", "change": bool(hits), "hits": hits}


def detect_d0(label_change: bool) -> dict:
    return {"detector": "D0", "change": bool(label_change), "hits": []}
