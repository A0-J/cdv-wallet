"""Message G3: the D3 recorded-agent replay (dev scripts P01-P10, U1/U2, recorded / no_rerequest) with the message-G task
authority attached, compared run by run with the original D3 results (results/message_d/d3/runs.jsonl). $0, no process.

Same AbstractReplay purchase model as md_d3_replay; the only difference is issuance: every approve() registers the new
mandate through TaskAuthority.register_signed (the signing hook's authority call) with the Surface's identity, after
md_common.issue() opened the approval on the trusted surface -- i.e. the message-G order approval -> sign -> register.
Mandate verification is a table lookup (abstract hashes; the AP2 signature path is covered by G4 / G6).
Arms: EDR-Sync, STD-Strong, EDS (sync channel). Adapted and EDR-Msg need the live agent's channel (NOT_SUPPORTED in
replay); they share the EDR policy code path with EDR-Sync. EDS-P and AP2-Ref are not run (EDS-P excluded by decision;
Ref has no task authority).
Pass: every run's outcome, committed flag, reissues, id_syncs, user_signatures and final states equal to the original D3
run of the same (mode, U, arm, script); no issuance error.
Usage: python md_g3_replay.py [--out results/message_g/g3_replay]
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402

import task_authority_g as TAG  # noqa: E402
from md_common import agent_records, dev_scripts, run_script, summarize  # noqa: E402
from md_d3_replay import AbstractReplay, _init_offline  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402

ARMS_G3 = ["EDR-Sync", "STD-Strong", "EDS"]
KEYS = ("outcome", "committed", "active_at_end")
COUNTS = ("reissues", "id_syncs", "user_signatures", "mandates_issued", "unnecessary_suspensions", "unnecessary_revocations")


class TA(TAG.TaskAuthority):
    def _install_routes(self):
        pass

    def verify_mandate(self, chk, pay):
        sc = self.scope_table[chk]
        return {"hash": chk, "items": [TAG.ITEM_FMT.format(int(sc["variant"]))], "qty": 1, "cap": float(sc["cap"]),
                "variant": int(sc["variant"])}


class HookedReplay(AbstractReplay):
    def __init__(self, srv, arm, ta):
        super().__init__(srv, arm)
        self.ta = ta
        ta.scope_table = self.scope
        self.refusals = []

    def approve(self, scope, origin):
        h = super().approve(scope, origin)
        ident = self.ta.default_identity
        r = self.ta.register_signed({**ident, "task": "T", "open_checkout": h, "open_payment": h})
        if not r.get("ok"):
            self.refusals.append(r.get("reason"))
            raise RuntimeError(f"registration refused: {r.get('reason')}")
        return h


def key(r):
    return (r.get("agent_mode"), r.get("U"), r.get("arm"), r.get("script"))


def proj(r):
    c = r.get("counts") or {}
    fs = r.get("final_states") or {}
    return {**{k: r.get(k) for k in KEYS}, **{k: c.get(k, 0) for k in COUNTS},
            "final_states": sorted((v["status"], v["variant"], float(v["cap"]), v["origin"] if v["origin"] != "authority" else "?")
                                   for v in fs.values())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_g" / "g3_replay"))
    ap.add_argument("--baseline", default=str(HERE.parent / "results" / "message_d" / "d3" / "runs.jsonl"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    base = {key(r): r for r in map(json.loads, open(a.baseline, encoding="utf-8")) if r.get("arm") in ARMS_G3}
    S, REC = dev_scripts(), agent_records("AP2-Ref")
    rows, diffs, errs = [], [], 0
    with open(out / "runs.jsonl", "w", encoding="utf-8") as f:
        for mode in ("recorded", "no_rerequest"):
            for U in ("U1", "U2"):
                for arm in ARMS_G3:
                    for sid in S:
                        srv = VersionedStatusServer.__new__(VersionedStatusServer)
                        _init_offline(srv)
                        ta = TA(srv, mt=None)
                        ta.default_identity = {"user": "user-1", "session": "session-g3"}
                        tr = HookedReplay(srv, arm, ta)
                        uk = jwk.JWK.generate(kty="EC", crv="P-256")
                        r = run_script(arm, sid, S[sid], REC[sid], U, tr, srv, uk, agent_mode=mode)
                        r["registration_refusals"] = tr.refusals
                        r["task_final"] = ta.snapshot("T")
                        errs += bool(r.get("issuance_errors")) or bool(tr.refusals)
                        b = base.get(key(r))
                        d = None if b is None else {k: (proj(b)[k], proj(r)[k]) for k in proj(r) if proj(b)[k] != proj(r)[k]}
                        if b is None or d:
                            diffs.append({"run": key(r), "baseline_missing": b is None, "diff": d})
                        rows.append(r)
                        f.write(json.dumps(r, default=str) + "\n")
    assert isinstance(threading.RLock(), type(srv.lock))
    summ = summarize(rows)
    res = {"n_runs": len(rows), "arms": ARMS_G3, "baseline": a.baseline, "baseline_runs_matched": len(rows) - sum(1 for d in diffs if d["baseline_missing"]),
           "runs_differing_from_d3": len(diffs), "issuance_errors_or_refusals": errs, "diffs": diffs[:40], "summary": summ,
           "verdict": "PASS" if not diffs and errs == 0 else "FAIL"}
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k not in ("summary", "diffs")}, indent=1))
    for d in diffs[:10]:
        print(d)


if __name__ == "__main__":
    main()
