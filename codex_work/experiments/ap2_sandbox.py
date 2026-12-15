"""Loopback AP2 merchant and wallet benchmark. No payment processor is contacted."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.metadata import version
from itertools import product
import json
from math import ceil
from pathlib import Path
import platform
from random import Random
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter_ns, sleep, time_ns
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from ap2.sdk.jwt_helper import create_jwt, verify_jwt
from jwcrypto.jwk import JWK

from wallet.ap2_checkout import HEADER, issue_quote, quote_hash, sign_mandates, verify_mandates, verify_quote

ARMS = ("refresh", "reserve")
SCENARIOS = ("stable", "sold-before", "sold-during", "unavailable-service")
DELAYS_MS = (15, 45)
HOLD_MS = 2_000
EVIDENCE_TYPE = "cdv-sandbox-inventory-v1"
AP2_REVISION = "b4587ac1d055888a73b4b21750973cffba961793"


def epoch_ms():
    return time_ns() // 1_000_000


class Inventory:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE stock (item TEXT PRIMARY KEY, units INTEGER NOT NULL CHECK(units >= 0));
                CREATE TABLE holds (item TEXT, owner TEXT, expires INTEGER, PRIMARY KEY(item, owner));
                CREATE TABLE events (seq INTEGER PRIMARY KEY, item TEXT, kind TEXT, free INTEGER,
                                     owned INTEGER, committed INTEGER, approved INTEGER);
                CREATE UNIQUE INDEX one_decision ON events(item) WHERE kind = 'decision';
            """)

    @contextmanager
    def write(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def initialize(self, item):
        with self.write() as db:
            db.execute("INSERT INTO stock VALUES (?, 1)", (item,))

    @staticmethod
    def stock(db, item):
        return db.execute("SELECT units FROM stock WHERE item = ?", (item,)).fetchone()[0]

    @staticmethod
    def take_unit(db, item):
        return db.execute("UPDATE stock SET units = units - 1 WHERE item = ? AND units >= 1",
                          (item,)).rowcount == 1

    @staticmethod
    def expire(db, item, now):
        expired = db.execute("DELETE FROM holds WHERE item = ? AND expires <= ?", (item, now)).rowcount
        db.execute("UPDATE stock SET units = units + ? WHERE item = ?", (expired, item))

    def compete(self, item):
        with self.write() as db:
            self.expire(db, item, epoch_ms())
            bought = self.take_unit(db, item)
            db.execute("INSERT INTO events VALUES (NULL, ?, 'competing-order', ?, 0, ?, NULL)",
                       (item, self.stock(db, item), bought))
            return bought

    def evidence(self, item, owner, reserve):
        with self.write() as db:
            now = epoch_ms()
            self.expire(db, item, now)
            if db.execute("SELECT 1 FROM events WHERE item = ? AND kind = 'decision'", (item,)).fetchone():
                return False, now + HOLD_MS
            if not reserve:
                return self.stock(db, item) >= 1, now + HOLD_MS
            row = db.execute("SELECT expires FROM holds WHERE item = ? AND owner = ?", (item, owner)).fetchone()
            if row:
                return True, row[0]
            reserved = self.take_unit(db, item)
            if reserved:
                db.execute("INSERT INTO holds VALUES (?, ?, ?)", (item, owner, now + HOLD_MS))
            return reserved, now + HOLD_MS

    def finish(self, item, owner, approved, mode):
        with self.write() as db:
            old = db.execute("SELECT seq, free, owned, committed, approved FROM events "
                             "WHERE item = ? AND kind = 'decision'", (item,)).fetchone()
            if old:
                event, free, owned, committed, original_approval = old
                if approved != original_approval:
                    raise ValueError("Checkout already has a different terminal decision")
            else:
                self.expire(db, item, epoch_ms())
                free = self.stock(db, item)
                owned = db.execute("DELETE FROM holds WHERE item = ? AND owner = ?", (item, owner)).rowcount
                committed = approved and (bool(owned) if mode == "reserve" else self.take_unit(db, item))
                if owned and not committed:
                    db.execute("UPDATE stock SET units = units + 1 WHERE item = ?", (item,))
                # Record stock and hold ownership before mutation for the outcome oracle.
                event = db.execute("INSERT INTO events VALUES (NULL, ?, 'decision', ?, ?, ?, ?)",
                                   (item, free, owned, committed, approved)).lastrowid
            competitor = db.execute("SELECT committed FROM events WHERE item = ? AND kind = 'competing-order'",
                                    (item,)).fetchone()
            return {"event_id": event, "free_units": free, "owned_units": owned, "fulfilled": bool(committed),
                    "competing_order_fulfilled": bool(competitor[0]) if competitor else None}


@dataclass(frozen=True)
class Trial:
    item: str
    mode: str
    scenario: str
    delay_ms: int
    quote: str


class Sandbox:
    def __init__(self, inventory, merchant_key, inventory_key, wallet_public):
        self.inventory = inventory
        self.merchant_key = merchant_key
        self.inventory_key = inventory_key
        self.wallet_public = wallet_public
        self.trials = {}

    def prepare(self, item, mode, scenario, delay_ms):
        self.inventory.initialize(item)
        if scenario == "sold-before":
            self.inventory.compete(item)
        quote = issue_quote(item, self.merchant_key)
        self.trials[item] = Trial(item, mode, scenario, delay_ms, quote)
        return quote

    def dispatch(self, path, body):
        trial = self.trials[body["item"]]
        if path == "/evidence":
            owner = quote_hash(trial.quote)
            if trial.scenario == "unavailable-service":
                sleep(trial.delay_ms / 1000)
                return 503, {"status": "inventory-service-unavailable"}
            available, expires = self.inventory.evidence(trial.item, owner, trial.mode == "reserve")
            sleep(trial.delay_ms / 2000)
            if trial.scenario == "sold-during":
                self.inventory.compete(trial.item)
            sleep(trial.delay_ms / 2000)
            evidence = {"type": EVIDENCE_TYPE, "quote_hash": owner, "mode": trial.mode,
                        "challenge": body["challenge"], "available": available, "expires_ms": expires}
            return 200, {"evidence": create_jwt(HEADER, evidence, self.inventory_key)}
        if path == "/decision":
            tokens = body.get("mandates")
            if tokens is not None:
                verify_mandates(tokens, trial.quote, self.wallet_public)
            return 200, self.inventory.finish(trial.item, quote_hash(trial.quote), tokens is not None, trial.mode)
        return 404, {"status": "unknown endpoint"}


@contextmanager
def serve(sandbox):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, result = sandbox.dispatch(self.path, data)
            payload = json.dumps(result).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        client = build_opener(ProxyHandler({}))
        base_url = f"http://127.0.0.1:{server.server_port}"

        def post(path, **data):
            request = Request(base_url + path, data=json.dumps(data).encode("utf-8"),
                              headers={"Content-Type": "application/json"})
            try:
                with client.open(request, timeout=10) as reply:
                    return json.load(reply)
            except HTTPError as error:
                if error.code != 503:
                    raise
                with error:
                    return json.load(error)

        try:
            yield post
        finally:
            server.shutdown()
            thread.join()


def approve(post, quote_token, mode, merchant_public, inventory_public, wallet_key):
    start = perf_counter_ns()
    quote = verify_quote(quote_token, merchant_public)
    challenge = uuid4().hex
    response = post("/evidence", item=quote.id, challenge=challenge)
    tokens = None
    reason = response.get("status", "unavailable-item")
    if "evidence" in response:
        evidence = verify_jwt(response["evidence"], inventory_public)
        if (evidence["type"] != EVIDENCE_TYPE or evidence["quote_hash"] != quote_hash(quote_token) or
                evidence["challenge"] != challenge or evidence["mode"] != mode):
            raise ValueError("Inventory evidence does not match the pending request")
        if epoch_ms() >= evidence["expires_ms"]:
            reason = "expired-evidence"
        elif evidence["available"]:
            tokens = sign_mandates(quote_token, wallet_key)
            reason = "approved"
    audit = post("/decision", item=quote.id, mandates=tokens)
    elapsed_ms = (perf_counter_ns() - start) / 1_000_000
    return {"approved": tokens is not None, "reason": reason, "decision_ms": elapsed_ms,
            "eligible": audit["free_units"] + audit["owned_units"] >= 1, "inventory_audit": audit}


def percentile95(values):
    return sorted(values)[ceil(0.95 * len(values)) - 1] if values else None


def summarize(rows):
    eligible = sum(row["eligible"] for row in rows)
    ineligible = len(rows) - eligible
    false_approvals = sum(row["approved"] and not row["eligible"] for row in rows)
    false_holds = sum(not row["approved"] and row["eligible"] for row in rows)
    approvals = [row["decision_ms"] for row in rows if row["approved"]]
    return {"trials": len(rows), "eligible": eligible, "ineligible": ineligible,
            "false_approvals": false_approvals, "false_approval_rate": false_approvals / ineligible if ineligible else None,
            "false_holds": false_holds, "false_hold_rate": false_holds / eligible if eligible else None,
            "approvals": len(approvals), "p95_approval_ms": percentile95(approvals),
            "p95_all_decisions_ms": percentile95([row["decision_ms"] for row in rows])}


def benchmark(trials_per_cell, seed):
    merchant_key, inventory_key, wallet_key = (JWK.generate(kty="EC", crv="P-256") for _ in range(3))
    merchant_public, inventory_public, wallet_public = (JWK.from_json(key.export_public()) for key in
                                                         (merchant_key, inventory_key, wallet_key))
    rng = Random(seed)
    cases = list(product(SCENARIOS, DELAYS_MS, range(trials_per_cell)))
    rng.shuffle(cases)
    rows = []
    with TemporaryDirectory(prefix="ap2-inventory-") as temporary:
        sandbox = Sandbox(Inventory(Path(temporary) / "stock.sqlite"), merchant_key, inventory_key, wallet_public)
        with serve(sandbox) as post:
            for mode in ARMS:
                quote = sandbox.prepare(f"warmup-{mode}", mode, "stable", DELAYS_MS[0])
                approve(post, quote, mode, merchant_public, inventory_public, wallet_key)
            for pair, (scenario, delay, _) in enumerate(cases):
                for mode in rng.sample(ARMS, k=len(ARMS)):
                    item = f"case-{pair}-{mode}"
                    quote = sandbox.prepare(item, mode, scenario, delay)
                    outcome = approve(post, quote, mode, merchant_public, inventory_public, wallet_key)
                    rows.append({"pair": pair, "scenario": scenario, "delay_ms": delay, "mode": mode, **outcome})
    cells = [{"scenario": scenario, "delay_ms": delay, "mode": mode,
              **summarize([row for row in rows if (row["scenario"], row["delay_ms"], row["mode"]) ==
                           (scenario, delay, mode)])} for scenario, delay, mode in product(SCENARIOS, DELAYS_MS, ARMS)]
    return {"schema_version": 1, "ap2_revision": AP2_REVISION, "ap2_distribution": version("ap2"),
            "platform": platform.platform(), "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
            "seed": seed, "trials_per_cell_per_arm": trials_per_cell, "hold_ms": HOLD_MS,
            "summary": {mode: summarize([row for row in rows if row["mode"] == mode]) for mode in ARMS},
            "cells": cells, "trials": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trials-per-cell", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261210)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.trials_per_cell < 1:
        parser.error("--trials-per-cell must be positive")
    result = benchmark(args.trials_per_cell, args.seed)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["summary"] if args.output else result, indent=2))


if __name__ == "__main__":
    main()
