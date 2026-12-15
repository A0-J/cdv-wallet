"""Trusted checkout binding for the original ADK shopping-agent tool path."""

from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import sys
from time import time


BOUND = "temp:trusted_checkout_binding"
TOOLS = {"check_constraints_against_mandate", "assemble_cart", "create_checkout",
         "create_payment_presentation", "issue_payment_credential", "create_checkout_presentation",
         "complete_checkout"}


def merchant_checkout(response, *, order=False):
    if isinstance(response, dict):
        if response.get("error") or response.get("isError"):
            return None
        if order and response.get("order_id") and response.get("checkout_receipt"):
            return response
        if not order and isinstance(response.get("checkout_jwt"), str):
            return response
        for key in ("structuredContent", "structured_content", "content", "result"):
            if key in response:
                match = merchant_checkout(response[key], order=order)
                if match is not None:
                    return match
        if response.get("type") == "text" and isinstance(response.get("text"), str):
            try:
                return merchant_checkout(json.loads(response["text"]), order=order)
            except ValueError:
                return None
    if isinstance(response, list):
        candidates = [candidate for item in response
                      if (candidate := merchant_checkout(item, order=order)) is not None]
        return candidates[0] if len(candidates) == 1 else None
    return None


def checkout_digest(token):
    return urlsafe_b64encode(sha256(token.encode("ascii")).digest()).decode("ascii").rstrip("=")


def callbacks(selection_path, log_path, original_after):
    def emit(tool, status, **fields):
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"tool": tool, "status": status, **fields}) + "\n")

    def fail(tool, code):
        emit(tool, "refused", code=code)
        return {"error": code, "message": "A verified checkout for the current mandate is required."}

    def before(tool, args, tool_context):
        name, state = tool.name, tool_context.state
        if name not in TOOLS:
            return None
        # The wallet chooses this pair. A lost new-ID update leaves the old pair here on purpose.
        if not selection_path.exists():
            return None
        pair = json.loads(selection_path.read_text(encoding="utf-8"))
        state["app:open_checkout_mandate_id"] = pair["checkout"]
        state["app:open_payment_mandate_id"] = pair["payment"]
        state["open_checkout_hash"] = pair["open_hash"]
        if name in ("assemble_cart", "create_checkout"):
            state[BOUND] = None
        if name == "create_checkout":
            args["open_checkout_mandate_id"] = pair["checkout"]
        if name not in ("create_payment_presentation", "issue_payment_credential",
                        "create_checkout_presentation", "complete_checkout"):
            return None
        bound = state.get(BOUND)
        if not bound or bound["open_hash"] != pair["open_hash"]:
            return fail(name, "trusted_checkout_missing")
        if name == "complete_checkout":
            if not bound.get("presentation"):
                return fail(name, "trusted_checkout_presentation_missing")
            args.update(bound["presentation"])
            return None
        if name == "issue_payment_credential":
            if not bound.get("payment"):
                return fail(name, "trusted_payment_presentation_missing")
            corrected = args.get("checkout_jwt_hash") != bound["hash"]
            args.update(bound["payment"], checkout_jwt_hash=bound["hash"], open_checkout_hash=pair["open_hash"])
        else:
            corrected = args.get("checkout_hash") != bound["hash"]
            args["checkout_hash"] = bound["hash"]
            if name == "create_checkout_presentation":
                corrected = corrected or args.get("checkout_jwt") != bound["jwt"]
                args["checkout_jwt"] = bound["jwt"]
        emit(name, "bound", model_argument_corrected=corrected, checkout_hash=bound["hash"])
        return None

    def after(tool, args, tool_context, tool_response):
        name, state = tool.name, tool_context.state
        if name == "create_checkout":
            verified = merchant_checkout(tool_response)
            if verified is not None:
                token = verified["checkout_jwt"]
                reported = verified.get("checkout_jwt_hash")
                if checkout_digest(token) != reported:
                    return fail(name, "trusted_merchant_hash_mismatch")
                state[BOUND] = {"jwt": token, "hash": reported, "open_hash": state.get("open_checkout_hash")}
                emit(name, "captured", checkout_hash=reported)
        elif name == "complete_checkout" and merchant_checkout(tool_response, order=True) is not None:
            emit(name, "merchant_order_confirmed", observed_at=time())
        elif name in ("create_payment_presentation", "create_checkout_presentation"):
            if isinstance(tool_response, dict) and not tool_response.get("error") and (bound := state.get(BOUND)):
                if name == "create_payment_presentation" and tool_response.get("payment_mandate_chain_id"):
                    bound["payment"] = {"payment_mandate_chain_id": tool_response["payment_mandate_chain_id"],
                                        "payment_nonce": args["nonce"]}
                if name == "create_checkout_presentation" and tool_response.get("checkout_mandate_chain_id"):
                    bound["presentation"] = {"checkout_mandate_id": tool_response["checkout_mandate_chain_id"],
                                             "checkout_nonce": args["nonce"]}
                state[BOUND] = bound
        return original_after(tool=tool, args=args, tool_context=tool_context, tool_response=tool_response)

    return before, after


def launch():
    harness = Path(os.environ["EXP_BOUND_SOURCE"]).resolve()
    sys.path.insert(0, str(harness / "llm_adapter"))
    import launch_agent  # initializes the original model and budget guard

    import google.adk.cli.fast_api as fast_api

    original = fast_api.get_fast_api_app
    def memory_app(*args, **kwargs):
        kwargs["session_service_uri"] = "memory://"
        return original(*args, **kwargs)
    fast_api.get_fast_api_app = memory_app

    agent_dir = Path(os.environ["AP2_ROOT"]) / "code/samples/python/src/roles/shopping_agent_v2"
    os.chdir(agent_dir)
    sys.path.insert(0, str(agent_dir))
    sys.path.insert(0, str(harness))
    from shopping_agent import agent as sample
    from shopping_agent import mandate_tools
    import sign_hook_g

    sign_hook_g.install(mandate_tools, os.environ["EXP_SIGN_HOOK_URL"], log_path=os.environ["EXP_SIGN_HOOK_LOG"])
    # Every agent which can receive merchant tools uses the same contract.
    for agent in (sample.consent_agent, sample.monitoring_agent, sample.purchase_agent):
        before, after = callbacks(Path(os.environ["EXP_BOUND_SELECTION"]),
                                  Path(os.environ["EXP_BOUND_LOG"]), agent.after_tool_callback)
        agent.before_tool_callback = before
        agent.after_tool_callback = after
    Path(os.environ["EXP_ADAPTER_LOG"]).write_text(json.dumps({
        "sign_hook": True, "sign_hook_identity": sign_hook_g.env_identity(),
        "checkout_binding": True, "session_service_uri": "memory://",
    }), encoding="utf-8")
    sys.argv = ["run_server.py"]
    runpy.run_path(str(agent_dir / "run_server.py"), run_name="__main__")


if __name__ == "__main__":
    launch()

