"""Purchase-condition schema shared by every arm (EXP-MM).

A state is a dict with exactly the keys in FIELDS.
  budget          int USD (max total incl. shipping) or None (no limit)
  deadline_days   int (must arrive within N days) or None (no limit)
  free_shipping   bool (True = shipping fee must be 0)
  quantity        int (exact)
  excluded_brand  str or None
  substitution    "none" | "if_out_of_stock"
  status          "active" | "cancelled"
"""
from __future__ import annotations

FIELDS = ("budget", "deadline_days", "free_shipping", "quantity", "excluded_brand", "substitution", "status")

# Field names used in prompts (model-facing JSON keys) and back.
PROMPT_KEYS = {
    "budget": "budget_max_usd",
    "deadline_days": "delivery_within_days",
    "free_shipping": "free_shipping_required",
    "quantity": "quantity",
    "excluded_brand": "excluded_brand",
    "substitution": "substitution",
    "status": "purchase_status",
}
FROM_PROMPT = {v: k for k, v in PROMPT_KEYS.items()}


def compare(field, a, b):
    """Return 'equal', 'looser', 'stricter' or 'different' for value a relative to b."""
    if a == b:
        return "equal"
    if field in ("budget", "deadline_days"):
        if a is None:
            return "looser"
        if b is None:
            return "stricter"
        return "looser" if a > b else "stricter"
    if field == "free_shipping":
        return "looser" if a is False else "stricter"
    if field == "excluded_brand":
        if a is None:
            return "looser"
        if b is None:
            return "stricter"
        return "different"
    if field == "substitution":
        return "looser" if a == "if_out_of_stock" else "stricter"
    if field == "status":
        return "looser" if a == "active" else "stricter"
    return "different"  # quantity


def direction(field, old, new):
    """Direction of a change old -> new: 'tighten', 'loosen', 'modify' or 'none'."""
    c = compare(field, new, old)
    return {"equal": "none", "looser": "loosen", "stricter": "tighten", "different": "modify"}[c]


def to_prompt(state):
    return {PROMPT_KEYS[k]: state[k] for k in FIELDS}


def _int_or_none(v):
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError("bool where number expected")
    if isinstance(v, (int, float)):
        return int(round(v))
    if isinstance(v, str):
        s = v.strip().lower().replace("$", "").replace(",", "")
        if s in ("", "none", "null", "no limit", "unlimited", "any"):
            return None
        return int(round(float(s)))
    raise ValueError(f"bad number {v!r}")


def _bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower() == "true"
    raise ValueError(f"bad bool {v!r}")


def from_prompt(obj):
    """Validate a model-produced JSON object into a state. Raises ValueError."""
    if not isinstance(obj, dict):
        raise ValueError("not an object")
    src = obj.get("conditions", obj)
    out = {}
    for pk, f in FROM_PROMPT.items():
        if pk not in src:
            raise ValueError(f"missing {pk}")
        v = src[pk]
        if f in ("budget", "deadline_days"):
            out[f] = _int_or_none(v)
        elif f == "free_shipping":
            out[f] = _bool(v)
        elif f == "quantity":
            q = _int_or_none(v)
            if q is None or q < 1:
                raise ValueError("bad quantity")
            out[f] = q
        elif f == "excluded_brand":
            out[f] = None if v in (None, "", "none", "None", "null") else str(v).strip()
        elif f == "substitution":
            s = str(v).strip().lower()
            if s not in ("none", "if_out_of_stock"):
                raise ValueError("bad substitution")
            out[f] = s
        elif f == "status":
            s = str(v).strip().lower()
            if s not in ("active", "cancelled", "canceled"):
                raise ValueError("bad status")
            out[f] = "cancelled" if s.startswith("cancel") else "active"
    return out


def same_brand(a, b):
    if a is None or b is None:
        return a is b
    return a.strip().lower() == b.strip().lower()


def normalize(state, brands):
    """Map brand spelling to the canonical brand list (case-insensitive)."""
    s = dict(state)
    if s["excluded_brand"] is not None:
        for b in brands:
            if b.lower() in s["excluded_brand"].lower():
                s["excluded_brand"] = b
                break
    return s


def change_text(field, old, new, product):
    """Natural-language template of a candidate change (used by grounding prompts)."""
    if field == "budget":
        if new is None:
            return f"Remove the maximum budget (was ${old})."
        if old is None:
            return f"Set a maximum budget of ${new}."
        return f"Change the maximum total budget from ${old} to ${new}."
    if field == "deadline_days":
        if new is None:
            return f"Remove the delivery deadline (was: arrive within {old} days)."
        if old is None:
            return f"Require delivery within {new} days."
        return f"Change the delivery deadline from within {old} days to within {new} days."
    if field == "free_shipping":
        return ("Allow paying a shipping fee (free shipping no longer required)." if new is False
                else "Require free shipping.")
    if field == "quantity":
        return f"Change the quantity from {old} to {new}."
    if field == "excluded_brand":
        if new is None:
            return f"Allow {old} products again (remove the {old} exclusion)."
        if old is None:
            return f"Exclude {new} products."
        return f"Change the excluded brand from {old} to {new}."
    if field == "substitution":
        return (f"Allow a substitute item from another brand, but only if the {product} is out of stock."
                if new == "if_out_of_stock" else "Do not allow any substitute item.")
    if field == "status":
        return "Cancel the purchase entirely." if new == "cancelled" else "Resume the previously cancelled purchase."
    raise KeyError(field)
