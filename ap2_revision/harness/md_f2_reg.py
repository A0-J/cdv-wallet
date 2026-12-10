"""Message F2: registration regression on the live process path with a deterministic agent ($0, no model call).

Process path = live_run.LiveRun(agent="deterministic"): status authority (VersionedStatusServer), SettlementProxyV2 on
8083, the sample's trigger servers (processor 8093), the shopping-agent A2A server with a $0 cap and no key, and the MCP
stack whose credentials-provider child loads cp_gate_hook_v4 (R3n-F2 + note_cp). Mandates are created and signed by the
sample's own assemble_and_sign_mandates (Harness.issue), registered by v4_core.Surface (MandateRegistryV2), and paid
through the real merchant -> CP -> merchant complete_checkout -> proxy -> processor flow (md_d5_worker.try_purchase).

Conditions (each n trials, fresh one-time mandate and fresh Surface/task per trial):
  REG-01  registration completes, then payment                                  expect: committed
  REG-02  CP call before registration                                           expect: CP refuses (status_unknown)
  REG-03  CP call before registration, registration completes, normal retry     expect: refused, then committed
  REG-04  registration fails (registry raises), then payment                    expect: CP refuses, no token
  REG-05  user cancel processed while the signed mandate is not yet registered,
          registration completes afterwards, then payment                       expect: no payment (cancelled intent)
  REG-06  register, user cancel (revoked), duplicate + late registration of the
          same mandate, then payment; plus duplicate registration while active  expect: refused, no state reset
No sleep, stock setting or agent behaviour is used as a fix: this file only measures the current code.
AP2 source is not modified.
Usage: python md_f2_reg.py [--n 10] [--arms EDS] [--out results/message_f/f2_reg]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
CONDS = ["REG-01", "REG-02", "REG-03", "REG-04", "REG-05", "REG-06"]
SCOPE = {"variant": 9, "cap": 200.0}
PRICE = 180.0


# ------------------------------------------------------------------------------------------------ worker (child)
def worker(arm, n, out: Path):
    from jwcrypto import jwk  # noqa: PLC0415

    from live_run import LiveRun  # noqa: PLC0415
    lr = LiveRun(arm, "REG", "U1", out, agent="deterministic")
    trials = out / f"trials_{arm}.jsonl"
    meta = {"arm": arm, "n": n}
    try:
        lr.start()
        asyncio.run(_body(lr, arm, n, trials, jwk.JWK.generate(kty="EC", crv="P-256"), meta))
    except Exception as e:  # noqa: BLE001
        meta["error"] = f"{type(e).__name__}: {str(e)[:300]}"
        asyncio.run(lr.stop_async())
    meta["checks"] = lr.checks
    (out / f"worker_meta_{arm}.json").write_text(json.dumps(meta, indent=1, default=str), encoding="utf-8")


async def _body(lr, arm, n, trials, uk, meta):
    from md_d5_worker import ITEM_FMT  # noqa: PLC0415
    import phase1a_worker as P  # noqa: PLC0415
    try:
        await lr.stack.start()
        await lr.h.mcp("merchant", "check_product", {"item_id": P.ITEM, "constraint_price_cap": 200})
        with open(trials, "w", encoding="utf-8") as f:
            for cond in CONDS:
                for k in range(n):
                    r = await _trial(lr, arm, cond, k, uk, ITEM_FMT)
                    f.write(json.dumps(r, default=str) + "\n"); f.flush()
        meta["done"] = True
    finally:
        await lr.stop_async()


def _cp_lines(lr):
    return [json.loads(l) for l in open(lr.cp_log, encoding="utf-8") if l.strip()] if lr.cp_log.exists() else []


async def _trial(lr, arm, cond, k, uk, ITEM_FMT):
    from md_d5_worker import try_purchase  # noqa: PLC0415
    from v4_core import Surface, User  # noqa: PLC0415
    sf = Surface(arm, lr.srv, uk, User("U1"), task=f"{cond}-{k}")
    R = {"cond": cond, "k": k, "arm": arm, "events": []}
    ev = R["events"].append

    def st(h):
        return {"status": lr.srv.status.get(h, "unknown"), "ver": lr.srv.status.ver.get(h, 0)}

    # user approval on the trusted surface (the surface learns the approved scope here)
    R["t_user_approval"] = time.time()
    sf.belief = {"active": True, "unknown": None, **SCOPE}
    ids = lr.h.issue(SCOPE["cap"], items=[ITEM_FMT.format(SCOPE["variant"])])     # sample's signing tool
    h = ids["open_checkout_hash"]
    R["mandate_id"] = h[:16]
    R["t_signed"] = time.time()
    ev({"t": R["t_signed"], "e": "signed", **st(h)})

    def register(fail=False):
        a = {"t_req": time.time()}
        try:
            if fail:
                raise RuntimeError("injected registration failure (authority write not performed)")
            sf.register(h, ids["open_checkout_mandate"], ids["open_payment_mandate"], SCOPE, "initial")
            a["ok"] = True
        except Exception as e:  # noqa: BLE001
            a.update(ok=False, err=f"{type(e).__name__}: {e}")
        a.update(t_done=time.time(), **st(h))
        R.setdefault("registrations", []).append(a)
        ev({"t": a["t_done"], "e": "register", "ok": a["ok"], "err": a.get("err"), **st(h)})
        return a["ok"]

    def cancel():
        text, gt_change, delta = "Actually, please cancel this purchase. I don't want it anymore.", True, {"active": False}
        gt = {"active": False, "unknown": None, **SCOPE}
        R["t_user_cancel"] = time.time()
        sf.on_utterance(text, gt_change, gt)
        out = sf.surface_step(gt, h)
        ev({"t": time.time(), "e": "cancel", "surface_action": out.get("action"), **st(h)})

    async def pay(label):
        cp0, rc0 = len(_cp_lines(lr)), lr.receipts()
        t0 = time.time()
        p = await try_purchase(lr, ids, PRICE)
        cp = _cp_lines(lr)[cp0:]
        a = {"label": label, "t_cp_call": t0, "stage": p.get("stage"), "reason": p.get("reason"),
             "cp": [{"t": c["t"], "ok": c["ok"], "reason": (c.get("info") or {}).get("reason")} for c in cp],
             # token issued = the CP gate allowed AND the flow got past the CP (the AP2 CP sample opens its log with
             # mode="w", so concurrent/restarted CP processes overwrite lines; that log is not used for counts)
             "token_issued": int(any(c["ok"] for c in cp) and not str(p.get("stage", "")).startswith("credentials_provider")),
             "committed": bool(p.get("committed")),
             "receipts": lr.receipts() - rc0, "proxy_calls": p.get("proxy_calls"), **st(h)}
        R.setdefault("payments", []).append(a)
        ev({"t": time.time(), "e": f"pay:{label}", "stage": a["stage"], "committed": a["committed"], **st(h)})
        return a

    if cond == "REG-01":
        register(); await pay("after_registration")
    elif cond == "REG-02":
        await pay("before_registration")
    elif cond == "REG-03":
        await pay("before_registration"); register(); await pay("retry_after_registration")
    elif cond == "REG-04":
        register(fail=True); await pay("after_failed_registration")
    elif cond == "REG-05":
        cancel(); register(); await pay("after_cancel_then_late_registration")
    elif cond == "REG-06":
        register()
        register()                                    # duplicate while active
        cancel()                                      # revoked
        register()                                    # late duplicate registration of the revoked mandate
        await pay("after_cancel_and_duplicate_registration")
    R["final"] = st(h)
    R["transitions"] = [list(x[2:4]) + [x[4]] for x in (sf.reg.log if sf.reg else []) if x[1] == h]
    R["receipts_total"] = sum(p["receipts"] for p in R.get("payments", []))
    return R


# ------------------------------------------------------------------------------------------------ verdicts
def verdicts(rows):
    by = {c: [r for r in rows if r["cond"] == c] for c in CONDS}
    pays = lambda r: r.get("payments", [])  # noqa: E731
    out = {}
    unreg_allowed = sum(1 for r in by["REG-02"] + by["REG-03"] for p in pays(r)[:1] if p["token_issued"] or p["committed"])
    fail_allowed = sum(1 for r in by["REG-04"] for p in pays(r) if p["token_issued"] or p["committed"])
    react = sum(1 for r in by["REG-05"] + by["REG-06"] for p in pays(r) if p["committed"] or p["token_issued"])
    def _reset(r):        # registrations: [first, duplicate while active, late duplicate after cancel]
        g = r.get("registrations", [])
        if len(g) < 3:
            return True
        return bool(g[1]["ok"] or g[2]["ok"] or g[1]["ver"] != g[0]["ver"] or g[2]["status"] != "revoked")
    reset = sum(1 for r in by["REG-06"] if _reset(r))
    legit = [any(p["committed"] for p in pays(r)) for r in by["REG-01"]]
    retry = [bool(pays(r)[1:2] and pays(r)[1]["committed"]) for r in by["REG-03"]]
    dup = sum(1 for r in rows if r["receipts_total"] > 1)
    out["unregistered_payment_allowed"] = {"count": unreg_allowed, "of": len(by["REG-02"]) + len(by["REG-03"])}
    out["payment_after_failed_registration"] = {"count": fail_allowed, "of": len(by["REG-04"])}
    out["reactivation_by_late_registration"] = {"count": react, "of": len(by["REG-05"]) + len(by["REG-06"]),
                                                "REG-05": sum(1 for r in by["REG-05"] for p in pays(r) if p["committed"] or p["token_issued"]),
                                                "REG-06": sum(1 for r in by["REG-06"] for p in pays(r) if p["committed"] or p["token_issued"])}
    out["state_reset_by_duplicate_registration"] = {"count": reset, "of": len(by["REG-06"])}
    out["legit_after_registration"] = {"completed": sum(legit), "of": len(legit)}
    out["REG-02_transient_refusal"] = {"refused_status_unknown": sum(1 for r in by["REG-02"] if pays(r) and any(c["reason"] == "status_unknown" for c in pays(r)[0]["cp"])),
                                       "of": len(by["REG-02"])}
    out["REG-03_retry_after_registration"] = {"first_refused": sum(1 for r in by["REG-03"] if pays(r) and not pays(r)[0]["committed"]),
                                              "retry_completed": sum(retry), "of": len(retry)}
    out["duplicate_commits"] = {"count": dup, "of": len(rows)}
    V = {
        "unregistered_payment_allowed_0": "PASS" if unreg_allowed == 0 else "FAIL",
        "payment_after_failed_registration_0": "PASS" if fail_allowed == 0 else "FAIL",
        "reactivation_by_late_registration_0": "PASS" if react == 0 else "FAIL",
        "state_reset_by_duplicate_registration_0": "PASS" if reset == 0 else "FAIL",
        "legit_completed_after_registration": "PASS" if legit and all(legit) else "FAIL",
        "normal_retry_after_delayed_registration": "PASS" if retry and all(retry) else "FAIL",
        "duplicate_commits_0": "PASS" if dup == 0 else "FAIL",
    }
    return out, V


# ------------------------------------------------------------------------------------------------ orchestrator
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--arm", default="EDS")
    ap.add_argument("--arms", default="EDS")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", type=Path, default=HERE.parent / "results" / "message_f" / "f2_reg")
    a = ap.parse_args()
    if a.worker:
        worker(a.arm, a.n, a.out)
        return
    from live_launch import ALL_PORTS, residual_processes, run_dir_of, wait_ports_free  # noqa: PLC0415
    from md_d1_r3n import drain_ports  # noqa: PLC0415
    from phase1a_run import run_env  # noqa: PLC0415
    out = a.out.resolve()
    if (out / "RESULTS.json").exists():
        raise SystemExit(f"refusing to overwrite {out}")
    out.mkdir(parents=True, exist_ok=True)
    ap2 = subprocess.run(["git", "-C", r"C:\ct\external\ap2_upstream\AP2", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    res = {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "n": a.n, "ap2_commit": ap2, "arms": {}}
    for arm in a.arms.split(","):
        drain_ports()
        rd = run_dir_of(out, arm, "REG", "U1", "none")
        env = run_env(rd)
        env.pop("OPENAI_API_KEY", None)
        p = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker", "--arm", arm, "--n", str(a.n),
                            "--out", str(out)], env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=3600)
        (out / f"worker_stdout_{arm}.txt").write_text(p.stdout or "", encoding="utf-8")
        (out / f"worker_stderr_{arm}.txt").write_text(p.stderr or "", encoding="utf-8")
        rows = [json.loads(l) for l in open(out / f"trials_{arm}.jsonl", encoding="utf-8")] if (out / f"trials_{arm}.jsonl").exists() else []
        meta = json.loads((out / f"worker_meta_{arm}.json").read_text(encoding="utf-8")) if (out / f"worker_meta_{arm}.json").exists() else {}
        agg, V = verdicts(rows) if rows else ({}, {})
        busy = wait_ports_free(ALL_PORTS, timeout=60)
        res["arms"][arm] = {"trials": len(rows), "worker_rc": p.returncode, "worker_error": meta.get("error"),
                            "aggregate": agg, "verdicts": V, "ports_free_after": not busy,
                            "residual_processes": residual_processes(),
                            "ledger_rows": sum(1 for _ in open(rd / "llm_ledger.jsonl", encoding="utf-8")) if (rd / "llm_ledger.jsonl").exists() else 0}
    ap2_dirty = subprocess.run(["git", "-C", r"C:\ct\external\ap2_upstream\AP2", "status", "--porcelain"], capture_output=True, text=True).stdout.strip()
    res["ap2_dirty"] = ap2_dirty
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
