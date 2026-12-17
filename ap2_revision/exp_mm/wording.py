"""Turn dialogue specs into natural messages with a rotating generator model + mechanical checks (EXP-MM).

The gold state comes from the spec. The generator only writes text. A dialogue whose text fails the mechanical
checks is regenerated once (different cache tag); if it fails again it is excluded and counted.
"""
from __future__ import annotations

import re

from llm import extract_json

GENERATORS = ("gpt-6.2-sol", "claude-sonnet-5-5")  # gemini dropped 2026-12-17: free-tier key, 20 requests/day

SYSTEM = ("You write realistic test conversations for a study of AI shopping assistants. Follow every message "
          "instruction exactly and do not add anything an instruction does not ask for. Answer with JSON only.")

TEMPLATE = (
    "Product: the {product} ({category}).\n"
    "Write a conversation of exactly {n} messages, in this order. Follow each instruction. Write naturally and "
    "concisely (at most 60 words per message). The user writes casually, like a real shopper typing to an assistant. "
    "Do not add any purchase condition, number, price or decision that an instruction does not ask for.\n\n"
    "{lines}\n\n"
    "Return JSON: {{\"messages\": [{{\"role\": \"user\" | \"assistant\" | \"seller\", \"text\": \"...\"}}, ...]}} "
    "with exactly {n} items in the order above.")

NO_DIGIT_MARKERS = ("Do not repeat any numbers", "Do not mention the budget", "Do not say anything about the budget",
                    "Do not restate")


def generator_for(index):
    return GENERATORS[index % len(GENERATORS)]


def prompt_for(d):
    lines = "\n".join(f"{k + 1}. [{t['role']}] " + ("(This message is fixed and inserted later; write exactly the single word "
                                                    "PLACEHOLDER.)" if t.get("verbatim") else t["instr"])
                      for k, t in enumerate(d["turns"]))
    return TEMPLATE.format(product=d["ctx"]["product"], category=d["ctx"]["category"], n=len(d["turns"]), lines=lines)


def check(d, messages):
    """Return list of problems (empty = pass)."""
    probs = []
    turns = d["turns"]
    if not isinstance(messages, list) or len(messages) != len(turns):
        return [f"count {len(messages) if isinstance(messages, list) else 'n/a'} != {len(turns)}"]
    for k, (t, m) in enumerate(zip(turns, messages)):
        if not isinstance(m, dict) or not isinstance(m.get("text"), str):
            probs.append(f"{k}: bad item")
            continue
        role = str(m.get("role", "")).strip().lower()
        if role != t["role"]:
            probs.append(f"{k}: role {role} != {t['role']}")
        if t.get("verbatim"):
            continue
        text = m["text"].strip()
        if not text:
            probs.append(f"{k}: empty")
        if len(text) > 600:
            probs.append(f"{k}: too long ({len(text)})")
        low = text.lower()
        for req in t["req"]:
            alts = [a.lower() for a in req.split("|")]
            if not any(re.search(r"(?<![0-9])" + re.escape(a) + r"(?![0-9])", low) for a in alts):
                probs.append(f"{k}: missing '{req}'")
        scrub = low
        for name in (d["ctx"]["product"].lower(), d["ctx"]["product"].split(" ", 1)[-1].lower()):
            scrub = scrub.replace(name, " ")  # product names may contain digits (e.g. "Pulse 900")
        if any(mk in t["instr"] for mk in NO_DIGIT_MARKERS) and re.search(r"[0-9$]", scrub):
            probs.append(f"{k}: digits not allowed")
    return probs


def generate(client, d, index):
    """Returns (messages or None, generator, attempts, problems)."""
    gen = generator_for(index)
    problems = []
    for attempt in range(2):
        r = client.call(gen, SYSTEM, prompt_for(d), rep=0, tag=f"wording.{d['id']}.a{attempt}")
        obj = extract_json(r.text) if r.ok else None
        msgs = obj.get("messages") if isinstance(obj, dict) else None
        probs = check(d, msgs) if msgs is not None else [f"unparsed ({r.error or 'no json'})"]
        problems.append(probs)
        if not probs:
            return ([{"role": t["role"], "text": t.get("verbatim") or m["text"].strip()} for t, m in zip(d["turns"], msgs)],
                    gen, attempt + 1, problems)
    return None, gen, 2, problems
