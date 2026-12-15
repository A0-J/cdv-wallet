"""Compare inventory policies through the independently authored ucp-demo AP2 stack."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, ExitStack
from datetime import UTC, datetime
import json
from math import ceil
import os
from pathlib import Path
import platform
from random import Random
import secrets
import socket
import subprocess
from threading import Barrier, Lock
from time import monotonic, perf_counter_ns, sleep
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

REVISION = "67da8cdde6c7715a9ab59040c54b3b6261cf11bc"
SERVICES = {
    "AGENT": "shopping-agent", "MERCHANT": "merchant-portal",
    "CREDENTIALS": "credentials-provider", "PAYMENTS": "payment-provider",
}
MODES = ("refresh", "reserve")
CONDITIONS = ("ample", "limited", "empty", "inventory-outage")
MERCHANT = "wavelength"
PRODUCT = "cadence-anc-pro"


def request(base, path, payload=None, headers=None):
    opener = build_opener(ProxyHandler({}))
    data = json.dumps(payload).encode() if payload is not None else None
    req = Request(base + path, data, {"Content-Type": "application/json", **(headers or {})})
    try:
        with opener.open(req, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        with error:
            raise RuntimeError(f"{path} HTTP {error.code}: {error.read().decode()[:550]}") from error


def available_ports():
    # Hold all sockets until every distinct port has been chosen.
    with ExitStack() as stack:
        sockets = [stack.enter_context(closing(socket.socket())) for _ in SERVICES]
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return {role: sock.getsockname()[1] for role, sock in zip(SERVICES, sockets)}


@contextmanager
def launch(root, logs):
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if revision != REVISION:
        raise ValueError(f"Expected independent sandbox revision {REVISION}, got {revision}")
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], cwd=root, check=True)
    node_version = subprocess.check_output(["node", "--version"], text=True).strip()
    ports = available_ports()
    urls = {role: f"http://127.0.0.1:{port}" for role, port in ports.items()}
    env = {key: value for key, value in os.environ.items()
           if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT", "COMSPEC"}}
    env.update({"UCP_HOST": "127.0.0.1", "DEMO_SIMULATION_SECRET": secrets.token_hex(24),
                "PSP_VELOCITY_LIMIT": "100000", "PASSKEYS": "0"})
    env.update({f"{role}_PORT": str(port) for role, port in ports.items()})
    preloader = Path(__file__).with_name("loopback_only.mjs").resolve().as_uri()
    processes = {}
    logs.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        try:
            for role, app in SERVICES.items():
                log = stack.enter_context((logs / f"{app}.log").open("w", encoding="utf-8"))
                processes[role] = subprocess.Popen(
                    ["node", "--import", preloader, "--import", "tsx", f"apps/{app}/src/server.ts"],
                    cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                )
            deadline = monotonic() + 30
            for role, server in processes.items():
                profile = f"/m/{MERCHANT}/.well-known/ucp" if role == "MERCHANT" else "/.well-known/ucp"
                while True:
                    if server.poll() is not None or monotonic() >= deadline:
                        raise RuntimeError(f"{role} failed to start. See {logs}")
                    try:
                        if request(urls[role], profile).get("keys"):
                            break
                    except URLError:
                        sleep(0.1)
            # Keep the documented test wallet's budget and PSP velocity ceiling
            # above the workload, so inventory policy remains the varied factor.
            request(urls["CREDENTIALS"], "/api/wallet/policy", {"budget": 1_000_000_000},
                    {"Origin": urls["CREDENTIALS"]})
            yield urls, node_version
        finally:
            for server in processes.values():
                if server.poll() is None:
                    server.terminate()
            for server in processes.values():
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()


class Stock:
    """One independent inventory ledger per burst, shared by all orders in it."""

    def __init__(self, units):
        self.units = units
        self.holds = set()
        self.lock = Lock()
        self.sequence = 0

    def check(self, checkout, mode):
        with self.lock:
            if self.units == 0:
                return False
            if mode == "reserve":
                self.units -= 1
                self.holds.add(checkout)
            return True

    def finish(self, checkout, approved):
        with self.lock:
            self.sequence += 1
            reserved = checkout in self.holds
            free = self.units
            eligible = reserved or free > 0
            if reserved:
                self.holds.remove(checkout)
                if not approved:
                    self.units += 1
            elif approved and eligible:
                self.units -= 1
            return {"event": self.sequence, "free_before": free, "reservation": reserved,
                    "eligible": eligible, "fulfilled": approved and eligible}


def prepare(agent):
    session = request(agent, "/api/session", {})["session_id"]
    ctx = {"session_id": session}
    request(agent, "/api/intent", {**ctx, "human_present": True,
                                    "text": "I'm looking for over-ear noise-cancelling headphones. "
                                            "Budget is under $300, and I need them delivered within 2 days."})
    request(agent, "/api/select", {**ctx, "product_id": PRODUCT, "merchant_id": MERCHANT})
    quote = request(agent, "/api/checkout", ctx)
    if quote["status"] != "ready_for_complete" or quote["merchant_signed"] is not True:
        raise ValueError("Agent did not validate the independent merchant quote")
    return ctx, quote["checkout_id"]


def run_burst(agent, mode, condition, concurrency, response_ms):
    initial_units = (0 if condition == "empty" else max(1, concurrency // 2) if condition == "limited"
                     else concurrency)
    stock = Stock(initial_units)
    start = Barrier(concurrency, timeout=30)

    def run_order(prepared):
        ctx, checkout = prepared
        start.wait()
        begin = perf_counter_ns()
        admitted = condition != "inventory-outage" and stock.check(checkout, mode)
        sleep(response_ms / 1000)
        order_id = None
        reason = "inventory-outage" if condition == "inventory-outage" else "out-of-stock"
        if admitted:
            payment = request(agent, "/api/pay", ctx)
            if payment.get("consent", {}).get("kind") != "closed":
                raise ValueError("The independent wallet did not open a closed-mandate consent")
            result = request(agent, "/api/pay/confirm", {**ctx, "simulate_user": True})
            order_id = result.get("order", {}).get("id")
            if not order_id or not order_id.startswith("ord_"):
                raise ValueError("Independent AP2 checkout did not return an order")
            reason = "approved"
        approved = order_id is not None
        audit = stock.finish(checkout, approved)
        return {"approved": approved, "checkout_id": checkout, "order_id": order_id,
                "decision_ms": (perf_counter_ns() - begin) / 1_000_000,
                "reason": reason, **audit}

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        # Keep quote preparation and its traffic outside of the timed burst.
        prepared = list(pool.map(prepare, [agent] * concurrency))
        rows = list(pool.map(run_order, prepared))
    if len({row["checkout_id"] for row in rows}) != concurrency:
        raise RuntimeError("Duplicate checkout id in the independent sandbox")
    if sum(row["fulfilled"] for row in rows) + stock.units != initial_units or stock.holds:
        raise RuntimeError("Unexpected final inventory state")
    return initial_units, rows


def p95(samples):
    return sorted(samples)[ceil(0.95 * len(samples)) - 1] if samples else None


def summarize(rows):
    eligible = sum(row["eligible"] for row in rows)
    ineligible = len(rows) - eligible
    false_approvals = sum(row["approved"] and not row["eligible"] for row in rows)
    false_holds = sum(not row["approved"] and row["eligible"] for row in rows)
    approved = [row["decision_ms"] for row in rows if row["approved"]]
    return {"orders": len(rows), "eligible": eligible, "ineligible": ineligible,
            "false_approvals": false_approvals, "false_approval_rate": false_approvals / ineligible if ineligible else None,
            "false_holds": false_holds, "false_hold_rate": false_holds / eligible if eligible else None,
            "approvals": len(approved), "p95_approval_ms": p95(approved),
            "p95_all_decisions_ms": p95([row["decision_ms"] for row in rows])}


def benchmark(root, output, levels, repetitions, seed, response_ms):
    rng = Random(seed)
    cases = [(concurrency, condition, repeat) for concurrency in levels
             for condition in CONDITIONS for repeat in range(repetitions)]
    rng.shuffle(cases)
    rows = []
    with launch(root, output.parent / (output.stem + "-logs")) as (urls, node_version):
        for mode in MODES:
            run_burst(urls["AGENT"], mode, "ample", 1, response_ms)
        for index, (concurrency, condition, repeat) in enumerate(cases, 1):
            for mode in rng.sample(MODES, k=len(MODES)):
                units, burst = run_burst(urls["AGENT"], mode, condition, concurrency, response_ms)
                rows.extend({"pair": index, "repeat": repeat, "concurrency": concurrency, "condition": condition,
                             "mode": mode, "initial_units": units, **row} for row in burst)
            if index % 20 == 0 or index == len(cases):
                print(f"Completed {index}/{len(cases)} burst pairs", flush=True)
        # Check the mock PSP's recorded payment mandate verification for each completed order.
        transactions = request(urls["PAYMENTS"], "/api/psp/state")["transactions"]
        by_checkout = {txn["checkout_id"]: txn for txn in transactions}
        for row in rows:
            if row["approved"]:
                txn = by_checkout.get(row["checkout_id"], {})
                checks = txn.get("mandate_verification", {})
                required = ("signature", "amount", "payee", "checkout_binding", "credentials")
                if not all(checks.get(field) for field in required):
                    raise RuntimeError(f"Missing PSP verification for {row['checkout_id']}")
                row["psp_transaction_id"] = txn["transaction_id"]
    summary = [{"concurrency": concurrency, "mode": mode,
                **summarize([r for r in rows if r["concurrency"] == concurrency and r["mode"] == mode])}
               for concurrency in levels for mode in MODES]
    cells = [{"concurrency": concurrency, "mode": mode, "condition": condition,
              **summarize([r for r in rows if (r["concurrency"], r["mode"], r["condition"]) ==
                           (concurrency, mode, condition)])}
             for concurrency in levels for mode in MODES for condition in CONDITIONS]
    return {"schema_version": 1, "revision": REVISION, "node": node_version, "python": platform.python_version(),
            "platform": platform.platform(), "finished_utc": datetime.now(UTC).isoformat(), "seed": seed,
            "repetitions": repetitions, "inventory_response_ms": response_ms, "summary": summary,
            "cells": cells, "trials": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sandbox", type=Path, default=Path("results/independent-ucp-demo"))
    parser.add_argument("--output", type=Path, default=Path("results/independent-ap2-load.json"))
    parser.add_argument("--levels", type=int, nargs="+", default=[1, 4, 8, 16, 32])
    parser.add_argument("--repetitions", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--response-ms", type=int, default=15)
    args = parser.parse_args()
    if (args.repetitions < 1 or min(args.levels) < 1 or max(args.levels) > 64 or
            len(set(args.levels)) != len(args.levels) or args.response_ms < 0):
        parser.error("Specify distinct concurrency levels from 1 to 64, positive repetitions and a nonnegative delay")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = benchmark(args.sandbox.resolve(), args.output, args.levels, args.repetitions, args.seed, args.response_ms)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
