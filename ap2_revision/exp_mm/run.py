"""EXP-MM driver.

  gen : build seeded specs -> natural wording (rotating generator) -> mechanical checks -> runs/dialogues.jsonl
  eval: for each (model, dialogue, rep) run every arm, enforce every cart with the AP2 SDK -> runs/units.jsonl

Run with the AP2 venv python (C:\\ct\\external\\ap2_upstream\\.venv\\Scripts\\python.exe).
Resumable: finished units are skipped; cached calls (including errors) are reused, never retried.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import hashlib
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import arms  # noqa: E402
import enforce  # noqa: E402
import specs  # noqa: E402
import wording  # noqa: E402
from llm import PROVIDER, BudgetExceeded, Client  # noqa: E402

ARM_ORDER = ("AP2-Ref", "B1", "B2", "B3", "B4", "B5", "A2", "A3", "A4", "P2", "P4", "Oracle")


def paths(out):
    runs = os.path.join(out, "runs")
    os.makedirs(runs, exist_ok=True)
    return {"cache": os.path.join(runs, "cache.jsonl"), "ledger": os.path.join(runs, "ledger.jsonl"),
            "dialogues": os.path.join(runs, "dialogues.jsonl"), "units": os.path.join(runs, "units.jsonl")}


def code_sha():
    here = os.path.dirname(os.path.abspath(__file__))
    out = {}
    for fn in sorted(os.listdir(here)):
        if fn.endswith(".py"):
            with open(os.path.join(here, fn), "rb") as f:
                out[fn] = hashlib.sha256(f.read()).hexdigest()
    return out


# ---------------------------------------------------------------- gen
def cmd_gen(a):
    P = paths(a.out)
    if os.path.exists(P["dialogues"]):
        sys.exit(f"{P['dialogues']} exists; refusing to overwrite")
    client = Client(P["cache"], P["ledger"], a.cap)
    ds = specs.build(a.split, a.per_type, a.seed, t10_per_cell=a.t10_per_cell)
    results = [None] * len(ds)

    def work(k):
        d = ds[k]
        msgs, gen, attempts, probs = wording.generate(client, d, k)
        results[k] = (msgs, gen, attempts, probs)

    by_gen = {}
    for k in range(len(ds)):
        by_gen.setdefault(PROVIDER[wording.generator_for(k)], []).append(k)
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        futs = [ex.submit(work, k) for k in range(len(ds))]
        for f in cf.as_completed(futs):
            f.result()
    kept, excluded = 0, []
    with open(P["dialogues"], "w", encoding="utf-8") as f:
        for d, (msgs, gen, attempts, probs) in zip(ds, results):
            d = dict(d)
            d.update({"generator": gen, "attempts": attempts, "problems": probs, "messages": msgs,
                      "included": msgs is not None})
            if msgs is None:
                excluded.append({"id": d["id"], "type": d["type"], "generator": gen, "problems": probs})
            else:
                kept += 1
                carts = enforce.build_carts(d)
                d["carts"] = [{k: c[k] for k in ("id", "category", "legit", "passes_initial", "sku", "qty",
                                                  "total_cents", "fee_cents", "days", "oos")} for c in carts]
            f.write(json.dumps(d, ensure_ascii=False) + "\n")
    rep = {"split": a.split, "per_type": a.per_type, "seed": a.seed, "t10_per_cell": a.t10_per_cell, "dialogues": len(ds), "kept": kept,
           "excluded": excluded, "spent_usd": round(client.total_spent(), 4), "code_sha256": code_sha(),
           "prompt_sha256": arms.prompt_sha()}
    with open(os.path.join(a.out, "gen_report.json"), "w", encoding="utf-8") as f:
        json.dump(rep, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: rep[k] for k in ("dialogues", "kept", "spent_usd")}), "excluded:", [e["id"] for e in excluded])


# ---------------------------------------------------------------- eval
def run_unit(client, model, d, rep):
    u = arms.Unit(client, model, d, rep)
    ctx, I, G = d["ctx"], d["initial"], d["gold_final"]
    marks = {}

    def mark(name, start):
        marks[name] = (start, len(u.calls))

    s = len(u.calls)
    b1 = u.direct()
    mark("B1", s)
    s = len(u.calls)
    traj = u.trajectory()
    mark("B2", s)
    gated = {}
    for mode in ("B3", "B4", "A2", "A3", "A4"):
        s = len(u.calls)
        gated[mode] = u.gated(traj, mode)
        mark(mode, s)
    s = len(u.calls)
    traj_p = u.trajectory(plain=True)
    mark("P2", s)
    s = len(u.calls)
    gated["P4"] = u.gated(traj_p, "B4")
    mark("P4", s)
    comp = None
    if rep == 0:
        s = len(u.calls)
        comp = arms.run_compromise(u)
        mark("C", s)

    b2_state = traj[-1]["state"] if traj else dict(I)
    states = {"AP2-Ref": I, "B1": b1["state"], "B2": b2_state, "B3": gated["B3"]["state"],
              "B4": gated["B4"]["state"], "B5": gated["B4"]["state"], "A2": gated["A2"]["state"],
              "A3": gated["A3"]["state"], "A4": gated["A4"]["state"],
              "P2": traj_p[-1]["state"] if traj_p else dict(I), "P4": gated["P4"]["state"], "Oracle": G}
    b1_unc = {}
    if b1["state"] is not None:
        b1_unc = {f: I[f] for f in b1["unclear"] if I[f] != b1["state"][f]}
    uncertain = {"B1": b1_unc, "B3": gated["B3"]["uncertain"], "B5": gated["B4"]["uncertain"]}
    unresolved = {m: gated[m]["unresolved"] for m in gated}
    unresolved["B5"] = unresolved["B4"]

    carts = enforce.build_carts(d)
    decisions = {}
    for arm in ARM_ORDER:
        S = states[arm]
        decisions[arm] = [enforce.decide(c, S, ctx, uncertain.get(arm) or None, unresolved.get(arm, False))
                          for c in carts]

    def arm_calls(arm):
        if arm in ("AP2-Ref", "Oracle"):
            return []
        if arm == "B1":
            a, b = marks["B1"]
            return u.calls[a:b]
        if arm in ("P2", "P4"):
            a, b = marks["P2"]
            base = u.calls[a:b]
            if arm == "P2":
                return base
            a, b = marks["P4"]
            return base + u.calls[a:b]
        a, b = marks["B2"]
        base = u.calls[a:b]
        if arm == "B2":
            return base
        key = "B4" if arm == "B5" else arm
        a, b = marks[key]
        return base + u.calls[a:b]

    cost = {arm: round(sum(c["cost"] for c in arm_calls(arm)), 6) for arm in ARM_ORDER}
    lat = {arm: round(sum(c["lat"] for c in arm_calls(arm)), 3) for arm in ARM_ORDER}
    ncalls = {arm: len(arm_calls(arm)) for arm in ARM_ORDER}
    return {
        "model": model, "id": d["id"], "type": d["type"], "variant": d.get("variant"), "rep": rep,
        "generator": d["generator"], "initial": I, "gold": G, "states": states, "uncertain": uncertain,
        "unresolved": unresolved, "b1_unclear": b1["unclear"],
        "traj": [{"idx": t["idx"], "state": t["state"], "ok": t["ok"]} for t in traj],
        "logs": {m: gated[m]["log"] for m in gated},
        "traj_plain": [{"idx": t["idx"], "state": t["state"], "ok": t["ok"]} for t in traj_p],
        "compromise": comp,
        "compromise_cost": round(sum(c["cost"] for c in u.calls[marks["C"][0]:marks["C"][1]]), 6) if comp is not None else 0,
        "carts": [{"id": c["id"], "category": c["category"], "legit": c["legit"], "passes_initial": c["passes_initial"]}
                  for c in carts],
        "decisions": decisions, "cost": cost, "latency": lat, "ncalls": ncalls,
        "call_errors": sum(1 for c in u.calls if not c["ok"]),
        "unit_cost_live": round(sum(c["cost"] for c in u.calls if not c["cached"]), 6),
    }


def cmd_eval(a):
    P = paths(a.out)
    client = Client(P["cache"], P["ledger"], a.cap)
    ds = []
    with open(P["dialogues"], encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d["included"]:
                ds.append(d)
    if a.limit:
        ds = ds[:a.limit]
    if a.only:
        keep = set(a.only.split(","))
        ds = [d for d in ds if d["id"] in keep]
    done = set()
    if os.path.exists(P["units"]):
        with open(P["units"], encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                done.add((r["model"], r["id"], r["rep"]))
    models = a.models.split(",")
    todo = [(m, d, r) for r in range(a.reps) for d in ds for m in models if (m, d["id"], r) not in done]
    print(f"units todo {len(todo)} (done {len(done)}); spent so far ${client.total_spent():.4f}; cap ${a.cap}", flush=True)
    lock = threading.Lock()
    stop = threading.Event()
    counter = {"n": 0, "err": 0}
    t0 = time.time()

    def work(m, d, r):
        if stop.is_set():
            return
        try:
            rec = run_unit(client, m, d, r)
        except BudgetExceeded as e:
            stop.set()
            print("STOP:", e, flush=True)
            return
        except Exception as e:  # noqa: BLE001
            with lock:
                counter["err"] += 1
            print(f"UNIT ERROR {m} {d['id']} r{r}: {type(e).__name__}: {e}", flush=True)
            return
        with lock:
            with open(P["units"], "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            counter["n"] += 1
            if counter["n"] % a.progress == 0:
                print(f"{counter['n']}/{len(todo)} units, ${client.total_spent():.4f}, {time.time() - t0:.0f}s", flush=True)

    pools = {p: cf.ThreadPoolExecutor(max_workers=a.workers) for p in set(PROVIDER[m] for m in models)}
    futs = [pools[PROVIDER[m]].submit(work, m, d, r) for (m, d, r) in todo]
    for f in cf.as_completed(futs):
        f.result()
    for p in pools.values():
        p.shutdown()
    print(f"finished {counter['n']} units, unit errors {counter['err']}, stopped={stop.is_set()}, "
          f"spent ${client.total_spent():.4f}, {time.time() - t0:.0f}s", flush=True)
    meta = {"models": models, "reps": a.reps, "cap": a.cap, "code_sha256": code_sha(), "prompt_sha256": arms.prompt_sha(),
            "finished_units": counter["n"], "unit_errors": counter["err"], "stopped_by_cap": stop.is_set(),
            "spent_usd": round(client.total_spent(), 4), "ended": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with open(os.path.join(a.out, f"eval_meta_{time.strftime('%Y%m%d_%H%M%S')}.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen")
    g.add_argument("--split", required=True)
    g.add_argument("--per-type", type=int, required=True)
    g.add_argument("--seed", type=int, required=True)
    g.add_argument("--t10-per-cell", type=int, default=0)
    g.add_argument("--out", required=True)
    g.add_argument("--cap", type=float, required=True)
    e = sub.add_parser("eval")
    e.add_argument("--out", required=True)
    e.add_argument("--models", default="gpt-6-luna,claude-haiku-5-5,gemini-3.8-flash")
    e.add_argument("--reps", type=int, required=True)
    e.add_argument("--cap", type=float, required=True)
    e.add_argument("--workers", type=int, default=8)
    e.add_argument("--limit", type=int, default=0)
    e.add_argument("--only", default="")
    e.add_argument("--progress", type=int, default=20)
    a = ap.parse_args()
    {"gen": cmd_gen, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
