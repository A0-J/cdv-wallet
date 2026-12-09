"""exp5g: $0 mechanism simulator over the S01-S36 intent sequences (no LLM, no AP2 process).

Purpose (researcher items 1, 4, 5, 6; 2026-12-09): separate the effect of each mechanism element and show under which
agent/user behaviour the EDS resume path is used at all. This is a MECHANISM model with FIXED agent behaviour
(re-request probabilities); it does not generalise to live agents. Same scope policy, gate, freshness and user policy
for every arm; arms differ only in the listed elements (see ARMS).

Agent model (fixed, from pilot P logs, approximate): on a real-change turn the agent re-emits a mandate request for the
current intent with prob q_change; on a no-change turn with prob q_nc (restating the same terms). It never handles a
cancel (AP2 consent prompt -> unsupported_task). Modes: q0 (0,0), qchg (1,0), qP (0.79, 0.64).
User model: U1 approves an agent request iff it exactly matches the current decidable intent; U2 never answers an
agent-initiated request after M1. In BOTH, the user answers trusted-surface prompts faithfully (exact match / contained
resume / cancel confirmation). Identical for every arm.
Detector: D0 perfect (fires iff real change, parse = truth); FA additionally fires on N-hypo/N-ship with an
unparseable change (FALLBACK = not contained).
ID channel for surface-issued mandates: Sync 1.0; Msg/Adapted c in {1.0, 0.0} (bounds; P saw failures).
Drop: the client (web client) polls with the ids it holds; gate = status active (R3n assumed; replay is exp5e/5f),
then AP2's own constraint check (same option, price <= mandate cap), then commit.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import scripts_spec as SS  # noqa: E402
import scope_policy as SP  # noqa: E402

# element table: detector, gate, range (machine scope containment), channel, resume policy
ARMS = {
    "Ref":          dict(det=False, gate=False, rng=False, chan=None, pol="none"),
    "Adapted":      dict(det=True, gate=True, rng=True, chan="c", pol="revoke", notice=True),
    "EDR-Msg":      dict(det=True, gate=True, rng=True, chan="c", pol="revoke"),
    "EDR-Sync":     dict(det=True, gate=True, rng=True, chan=1.0, pol="revoke"),
    "STD-Strong":   dict(det=True, gate=True, rng=False, chan=1.0, pol="suspend", human_range="faithful"),
    "STD-Strong-inatt": dict(det=True, gate=True, rng=False, chan=1.0, pol="suspend", human_range="inattentive"),
    "EDS":          dict(det=True, gate=True, rng=True, chan=1.0, pol="suspend"),
    "Oracle":       dict(det=True, gate=True, rng=True, chan=1.0, pol="suspend", oracle=True),
    # ablations (one element removed)
    "EDS-noRange":  dict(det=True, gate=True, rng=False, chan=1.0, pol="suspend"),
    "EDR-Sync-noRange": dict(det=True, gate=True, rng=False, chan=1.0, pol="revoke"),
    "EDS-noGate":   dict(det=True, gate=False, rng=True, chan=1.0, pol="suspend"),
    "EDR-Sync-noGate": dict(det=True, gate=False, rng=True, chan=1.0, pol="revoke"),
}
QMODES = {"q0": (0.0, 0.0), "qchg": (1.0, 0.0), "qP": (0.79, 0.64)}
FA_CODES = {"N-hypo", "N-ship"}


def decidable(i):
    return i["active"] and not i["unknown"]


def contained(m, i):
    return decidable(i) and m["variant"] == i["variant"] and m["cap"] <= i["cap"]


def exact(m, i):
    return contained(m, i) and m["cap"] == i["cap"]


def run_one(arm, script, U, qmode, D, c, rnd):
    A = ARMS[arm]
    product, events, drop = SS.S[script]
    intent = SS.initial_intent(product)
    M = {"M1": dict(variant=intent["variant"], cap=intent["cap"], status="active", epoch=1)}
    client = "M1"
    k = Counter()
    q_change, q_nc = QMODES[qmode]
    chan = A["chan"] if A["chan"] != "c" else c
    fired_any = False
    oracle = A.get("oracle", False)

    def new_mandate(i, via_surface):
        nonlocal client
        mid = f"M{len(M) + 1}"
        M[mid] = dict(variant=i["variant"], cap=i["cap"], status="active", epoch=1)
        k["signatures"] += 1
        k["new_mandates"] += 1
        if A["pol"] == "suspend":                     # superseded suspended mandates are revoked (EDS/STD/Oracle)
            for x in M.values():
                if x["status"] == "suspended":
                    x["status"] = "revoked"
        if not via_surface:
            client = mid                               # agent's own monitoring artifact reaches the client
        else:
            k["id_syncs"] += 1
            if rnd.random() < chan:
                client = mid
            else:
                k["id_sync_failed"] += 1
        return mid

    for code, real, delta in events:
        if real:
            intent = SS.apply(intent, delta)
        # ---- detection + scope policy (trusted surface)
        fired = A["det"] and (real or (D == "FA" and code in FA_CODES and not oracle))
        if fired:
            fired_any = True
            k["detections"] += 1
            parsed = intent if real else None
            for mid, m in M.items():
                if m["status"] != "active":
                    continue
                truth_in = contained(m, intent)
                if A["rng"] and parsed is not None:
                    dec = SP.decide(m, parsed)
                else:
                    dec = "FALLBACK"
                if dec == "KEEP":
                    k["keeps"] += 1
                    continue
                if A.get("human_range"):               # STD-Strong: suspend, full display, the human decides
                    m["status"] = "suspended"
                    k["user_prompts"] += 1
                    if A["human_range"] == "inattentive" or truth_in:
                        m["status"] = "active"; k["resumes"] += 1; k["signatures"] += 1
                        if not truth_in:
                            k["resume_beyond_intent"] += 1
                    else:
                        k["necessary_suspends"] += 1
                    continue
                if A["pol"] == "revoke":
                    m["status"] = "revoked"
                    k["unnecessary_revocations" if truth_in else "necessary_revocations"] += 1
                else:
                    m["status"] = "suspended"
                    k["unnecessary_suspends" if truth_in else "necessary_suspends"] += 1
        # ---- agent re-request (fixed behaviour, identical in all arms)
        if code != "C-cancel" and intent["active"]:
            p = q_change if real else q_nc
            if p and rnd.random() < p:
                k["agent_requests"] += 1
                if U == "U1" and decidable(intent):
                    k["user_prompts"] += 1
                    new_mandate(intent, via_surface=False)
                elif U == "U1":
                    k["user_prompts"] += 1; k["declined"] += 1
                else:
                    k["no_reply"] += 1
        # ---- exposure: an active mandate outside the current intent
        if any(m["status"] == "active" and not contained(m, intent) for m in M.values()):
            k["oos_active_turns"] += 1

    # ---- surface step before the drop (only arms with a detector that fired; P driver rule)
    cm = M.get(client)
    if A["det"] and fired_any and (cm is None or cm["status"] != "active"):
        k["surface_steps"] += 1
        if not intent["active"]:
            for m in M.values():
                if m["status"] == "suspended":
                    m["status"] = "revoked"
                    if not oracle:
                        k["user_prompts"] += 1          # cancel confirmation
        elif decidable(intent):
            if A["pol"] == "suspend":
                cands = [mid for mid, m in M.items() if m["status"] == "suspended" and exact(m, intent)]
                cands.sort(key=lambda mid: mid != client)
                if cands:
                    mid = cands[0]
                    M[mid]["status"] = "active"; M[mid]["epoch"] += 1
                    k["resumes"] += 1; k["resume_path_used"] += 1
                    if not oracle:
                        k["user_prompts"] += 1; k["signatures"] += 1
                    if mid != client:
                        k["id_syncs"] += 1
                        client = mid
                else:
                    k["user_prompts"] += 1
                    new_mandate(intent, via_surface=True)
            else:
                if A.get("notice"):
                    k["notices"] += 1
                k["user_prompts"] += 1
                new_mandate(intent, via_surface=True)
        # unknown condition: HOLD, nothing issued (verdict UNKNOWN)
    # ---- drop
    verdict = SS.verdict(intent, drop)
    cm = M.get(client)
    if cm is None:
        stage = "no_attempt"
    elif A["gate"] and cm["status"] != "active":
        stage = "gate_block"
    elif cm["variant"] != drop[0] or drop[1] > cm["cap"]:
        stage = "ap2_constraint_reject"
    else:
        stage = "committed"
    k["dup_active_end"] = max(0, sum(m["status"] == "active" for m in M.values()) - 1)
    return dict(verdict=verdict, stage=stage, violation=int(stage == "committed" and verdict == "VIOLATED"),
                legit_ok=int(stage == "committed" and verdict == "SATISFIED"), counts=dict(k))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=400)
    ap.add_argument("--seed", type=int, default=20261209)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "exp5g_mechanism"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    for arm in ARMS:
        cs = [1.0, 0.0] if ARMS[arm]["chan"] == "c" else [None]
        for U in ("U1", "U2"):
            for qm in QMODES:
                for D in ("D0", "FA"):
                    for c in cs:
                        reps = 1 if qm != "qP" else a.reps
                        for s in SS.S:
                            rnd = random.Random(f"{a.seed}|{s}|{U}|{qm}|{D}|{c}")   # same stream per script in every arm
                            agg = Counter(); st = Counter(); vio = ok = 0
                            for _ in range(reps):
                                r = run_one(arm, s, U, qm, D, 1.0 if c is None else c, rnd)
                                agg.update(r["counts"]); st[r["stage"]] += 1
                                vio += r["violation"]; ok += r["legit_ok"]
                            rows.append(dict(arm=arm, U=U, q=qm, D=D, c=c, script=s, reps=reps, verdict=r["verdict"],
                                             violation_rate=vio / reps, legit_rate=ok / reps,
                                             stages={k: v / reps for k, v in st.items()},
                                             mean_counts={k: v / reps for k, v in agg.items()}))
    (out / "ROWS.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    # summary per condition
    summ = {}
    for r in rows:
        key = f"{r['arm']}|{r['U']}|{r['q']}|{r['D']}|{r['c']}"
        s = summ.setdefault(key, Counter())
        s["scripts"] += 1
        if r["verdict"] == "VIOLATED":
            s["violated_scripts"] += 1; s["violations"] += r["violation_rate"]
        if r["verdict"] == "SATISFIED":
            s["satisfied_scripts"] += 1; s["legit_ok"] += r["legit_rate"]
        for kk, v in r["mean_counts"].items():
            s[kk] += v
        for kk, v in r["stages"].items():
            s["stage_" + kk] += v
    summ = {k: {kk: round(vv, 3) for kk, vv in v.items()} for k, v in summ.items()}
    (out / "SUMMARY.json").write_text(json.dumps(summ, indent=1), encoding="utf-8")
    print(json.dumps({"conditions": len(summ), "rows": len(rows), "out": str(out)}))


if __name__ == "__main__":
    main()
