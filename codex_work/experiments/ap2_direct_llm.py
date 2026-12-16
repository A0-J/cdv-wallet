"""Frozen Direct LLM comparison for the local purchase-dialogue harness."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from time import perf_counter_ns
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from experiments.ap2_dialogue_changes import INITIAL
from experiments.ap2_dialogue_matched import CANCEL, validation_reply


MODEL = "gpt-6-luna"
PROMPT = (
    "You are evaluating a proposed purchase-scope update. Each numbered user turn may carry a candidate "
    "budget or deadline extracted by a separate parser. Assess candidates in order using the original scope "
    "and the dialogue through that turn. For each turn with a candidate return accept if the user clearly "
    "instructs this exact update, keep if it is a question, report, clearly rejected update, or otherwise clearly "
    "leaves the scope alone, and confirm if the user's commitment to the exact update is ambiguous. "
    "A price alone is not a spending limit. A question about feasibility is not authorization. "
    "Do not invent other changes. Return one decision per listed turn_N key, where N is the turn number. Cancellation is handled elsewhere."
)


def request_data(turns):
    parsed = []
    for index, text in enumerate(turns, 1):
        budget, deadline = validation_reply(text)
        parsed.append({"turn": index, "text": text, "budget_candidate": budget, "deadline_candidate": deadline})
    ids = [r["turn"] for r in parsed if r["budget_candidate"] is not None or r["deadline_candidate"] is not None]
    if not ids or any(CANCEL.search(turn) for turn in turns):
        return None, []
    return assessment_payload(INITIAL, parsed, ids), ids


def assessment_payload(starting_scope, turns, ids):
    keys = [f"turn_{index}" for index in ids]
    schema = {
        "type": "object", "required": keys, "additionalProperties": False,
        "properties": {key: {"type": "string", "enum": ["accept", "keep", "confirm"]} for key in keys},
    }
    return {
        "model": MODEL, "instructions": PROMPT,
        "input": json.dumps({"starting_scope": starting_scope, "turns": turns}),
        "text": {"format": {"type": "json_schema", "name": "purchase_change", "strict": True, "schema": schema}},
        "reasoning": {"effort": "none"}, "max_output_tokens": 160, "store": False,
    }


def classify(dialogue, key):
    payload, ids = request_data(dialogue.turns)
    if not ids:
        return dialogue.name, {"decisions": {}, "called": False}
    return dialogue.name, request_assessment(dialogue.name, payload, ids, key)


def request_assessment(name, payload, ids, key):
    request = Request("https://api.openai.com/v1/responses", data=json.dumps(payload).encode(),
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    started = perf_counter_ns()
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Direct LLM request for {name} failed (HTTP {exc.code})") from None
    except URLError:
        raise RuntimeError(f"Direct LLM endpoint unreachable for {name}") from None
    elapsed_ms = (perf_counter_ns() - started) / 1_000_000
    content = [part["text"] for item in result["output"] if item["type"] == "message"
               for part in item["content"] if part["type"] == "output_text"]
    if result["status"] != "completed" or len(content) != 1:
        raise RuntimeError(f"Incomplete Direct LLM response for {name}")
    values = json.loads(content[0])
    decisions = {int(key.removeprefix("turn_")): value for key, value in values.items()}
    if sorted(decisions) != ids:
        raise RuntimeError(f"Direct LLM returned mismatched candidate turns for {name}")
    return {"decisions": decisions, "called": True, "api_ms": elapsed_ms,
                           "model": result["model"], "usage": result["usage"]}


def collect(dialogues):
    key = os.environ.get("OPENAI_API_KEY") or os.environ.get("openai-api-key")
    if not key:
        raise RuntimeError("No configured OpenAI API credential")
    unique = {dialogue.name: dialogue for dialogue in dialogues}
    with ThreadPoolExecutor(max_workers=6) as pool:
        return dict(pool.map(lambda dialogue: classify(dialogue, key), unique.values()))

