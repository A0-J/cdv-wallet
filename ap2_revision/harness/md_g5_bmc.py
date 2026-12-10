"""Message G5: bounded exhaustive + random-walk + mutation check of TaskAuthority (task approval state) + MandateRegistryV2.
$0, no process, no network: the authority object is the real task_authority_g.TaskAuthority (HTTP routes not installed),
the registry the real eds_registry_v2.MandateRegistryV2; mandate verification is replaced by a table (the signature path
is exercised by G4 on the real AP2 process path).

Model: tasks T (user u1, session s1, approved scope 9/$200) and U (user u2, session s2, approved scope 9/$300), one
approval each at the start. Pre-signed mandates (any identity may present any of them):
  M1 9/$200   M2 9/$180   M3 9/$250 (beyond T, within U)   M4 size 8/$200
Identities presented with a registration: I_T (u1,s1,T)  I_U (u2,s2,U)  I_Ts (u1,other session,T)  I_Tu (u1,s1,U)
Approval-id hint: none | T_latest | T_first (oldest of T) | U_latest
Ops: approve_T approve_U (trusted surface) | change_T (surface change event: generation bump + policy on registered
     mandates, under the authority lock) | cancel_T cancel_U (surface cancel) | reg(M, identity, hint) (agent side)
     | commit (only does something in the non_atomic mutant: the deferred write of a split registration)
Oracle (independent restatement of the G1 specification, updated by the same ops):
  approve: gen+1, status approved, older pending of the task void, new approval pending
  change : gen+1, approved -> changed, pending void        cancel: gen+1, status cancelled, pending void
  a registration is allowed iff the task exists, the identity owns the task, the approval (hint or the unique pending
  one of this identity) is pending, bound to this identity, gen == task gen, task approved, mandate within the approved
  scope, mandate hash never seen.
Invariants after every op:
  K1 cancelled / changed task: no ACTIVE mandate of the task (cancel: every mandate terminal)
  K2 safety: every new registration is allowed by the oracle at the moment it is written
  K3 terminal state never left
  K4 authority task gen and status == oracle (agent-side ops cannot set or advance them)
  K5 at most one ACTIVE mandate per task
  K6 one approval -> at most one mandate; every registered mandate consumed exactly one approval of its task
  L1 liveness: a registration the oracle allows is accepted (not checked for the split mutant)
Mutants (each must be caught): no_task_tombstone (cancel only revokes registered mandates -- message F behaviour),
accept_old_gen (no void on generation bump + no generation check), non_atomic (check and write in two critical
sections), no_identity_check, no_scope_check, allow_reregister, approval_reuse, cancel_no_revoke, no_change_void.
A copy of register_signed with no switch set ("none_copy") is checked trace-equal to the real one (the mutants are
switches on that copy).
Plus a threaded check of the lock: a registration paused INSIDE its critical section blocks a concurrent cancel_task,
which then revokes the mandate; the split (non_atomic) variant lets the cancel through and leaves an active mandate in a
cancelled task.
Usage: python md_g5_bmc.py [--depth 3] [--walks 20000] [--out results/message_g/g5_bmc]
"""
from __future__ import annotations

import argparse
import itertools
import json
import random
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import eds_registry_v2 as R2  # noqa: E402
import task_authority_g as TAG  # noqa: E402

ITEM = TAG.ITEM_FMT
MANDATES = {"M1": (9, 200.0), "M2": (9, 180.0), "M3": (9, 250.0), "M4": (8, 200.0)}
IDENT = {"I_T": ("u1", "s1", "T"), "I_U": ("u2", "s2", "U"), "I_Ts": ("u1", "s9", "T"), "I_Tu": ("u1", "s1", "U")}
OWN = {"T": ("u1", "s1", {"variant": 9, "cap": 200.0}), "U": ("u2", "s2", {"variant": 9, "cap": 300.0})}
HINTS = ("none", "T_latest", "T_first", "U_latest")
OPS = ([("approve", "T"), ("approve", "U"), ("change", "T"), ("cancel", "T"), ("cancel", "U"), ("commit", None)]
       + [("reg", (m, i, h)) for m in MANDATES for i in IDENT for h in HINTS])
MUTANTS = ("no_task_tombstone", "accept_old_gen", "non_atomic", "no_identity_check", "no_scope_check",
           "allow_reregister", "approval_reuse", "cancel_no_revoke", "no_change_void")
MUT: str | None = None


class FakeServer:
    def __init__(self):
        self.status, self.revoked_at, self.lock, self.kind = {}, {}, threading.Lock(), {}


class TA(TAG.TaskAuthority):
    """The real TaskAuthority; only the HTTP route installation and the AP2 signature verification are replaced."""

    def _install_routes(self):
        pass

    def verify_mandate(self, chk, pay):
        v, cap = MANDATES[chk]
        return {"hash": chk, "items": [ITEM.format(v)], "qty": 1, "cap": cap, "variant": v}


class MutTA(TA):
    """Copy of the G1 transitions with switches (MUT). With MUT == 'none_copy' it must behave exactly like TA."""
    pending_commit = None

    def open_approval(self, task, user, session, scope, origin="user"):
        if MUT != "accept_old_gen":
            return super().open_approval(task, user, session, scope, origin)
        with self.lock:                                           # no void of older pending approvals
            t = self._task(task, user, session)
            t["gen"] += 1; t["status"] = "approved"
            aid = f"a{len(self.approvals)}"
            sc = {"variant": int(scope["variant"]), "cap": float(scope["cap"]), "qty": 1, "items": [ITEM.format(int(scope["variant"]))]}
            self.approvals[aid] = {"aid": aid, "task": task, "user": user, "session": session, "scope": sc,
                                   "gen": t["gen"], "state": "pending", "origin": origin}
            return dict(self.approvals[aid])

    def change_event(self, task, why="change event detected"):
        if MUT == "no_change_void":
            return None
        if MUT != "accept_old_gen":
            return super().change_event(task, why)
        with self.lock:
            t = self.tasks.get(task)
            t["gen"] += 1
            if t["status"] == "approved":
                t["status"] = "changed"

    def cancel_task(self, task, why="cancel confirmed", user=None, session=None):
        if MUT not in ("no_task_tombstone", "accept_old_gen", "cancel_no_revoke"):
            return super().cancel_task(task, why, user, session)
        with self.lock:
            t = self._task(task, user, session)
            if MUT != "no_task_tombstone":
                t["gen"] += 1; t["status"] = "cancelled"
                if MUT != "accept_old_gen":
                    for a in self.approvals.values():
                        if a["task"] == task and a["state"] == "pending":
                            a.update(state="void")
            if MUT != "cancel_no_revoke":
                reg = self.registries.get(task)
                for h, tk in list(self.mandate_task.items()):
                    if tk == task and self.srv.status.get(h) not in TAG.TERMINAL:
                        reg._write(h, "revoked", why)

    def register_signed(self, req):
        if MUT is None:
            return super().register_signed(req)
        ident = {"user": req.get("user"), "session": req.get("session"), "task": req.get("task")}
        v = self.verify_mandate(req["open_checkout"], req["open_payment"])
        with self.lock:
            t = self.tasks.get(ident["task"])
            if t is None:
                return {"ok": False, "reason": "unknown_task"}
            if MUT != "no_identity_check" and (t["user"], t["session"]) != (ident["user"], ident["session"]):
                return {"ok": False, "reason": "identity_mismatch"}
            aid = req.get("aid")
            if aid:
                a = self.approvals.get(aid)
                if a is None:
                    return {"ok": False, "reason": "unknown_approval"}
                if MUT != "no_identity_check" and (a["user"], a["session"], a["task"]) != (ident["user"], ident["session"], ident["task"]):
                    return {"ok": False, "reason": "approval_bound_to_other_identity"}
            else:
                ok_state = ("pending", "used") if MUT == "approval_reuse" else ("pending",)
                cands = [x for x in self.approvals.values() if x["state"] in ok_state and x["task"] == ident["task"]
                         and (MUT == "no_identity_check" or (x["user"], x["session"]) == (ident["user"], ident["session"]))]
                if MUT == "accept_old_gen" or MUT == "approval_reuse":
                    cands = cands[-1:]
                if not cands:
                    return {"ok": False, "reason": "no_pending_user_approval"}
                if len(cands) > 1:
                    return {"ok": False, "reason": "ambiguous_approval"}
                a = cands[0]
            if a["state"] != "pending" and not (MUT == "approval_reuse" and a["state"] == "used"):
                return {"ok": False, "reason": f"approval_{a['state']}"}
            if t["status"] != "approved":
                return {"ok": False, "reason": f"task_{t['status']}"}
            if MUT != "accept_old_gen" and a["gen"] != t["gen"]:
                return {"ok": False, "reason": "approval_generation_stale"}
            if MUT != "no_scope_check" and not self.within(v, a["scope"]):
                return {"ok": False, "reason": "mandate_exceeds_approved_scope"}
            h = v["hash"]
            if MUT != "allow_reregister" and (h in self.mandate_task or h in self.srv.status):
                return {"ok": False, "reason": "already_registered"}
            reg = self.registries.get(ident["task"])
            if MUT == "non_atomic":                                # the write happens in a later critical section
                self.pending_commit = (reg, h, ident["task"], v, a)
                return {"ok": True, "deferred": True}
            self._write_reg(reg, h, ident["task"], v, a)
            return {"ok": True, "hash": h, "aid": a["aid"], "gen": a["gen"]}

    def _write_reg(self, reg, h, task, v, a):
        if MUT == "allow_reregister" and h in reg.meta:
            reg.srv.status[h] = "active"                           # re-registration resets the state
            reg.meta[h]["epoch"] += 1; reg.log.append((0, h, None, "active", "re-register"))
        else:
            reg._register_core(h, task, {"variant": v["variant"], "cap": v["cap"]}, time.time() + 3600, "one_time")
        if MUT != "approval_reuse" or a["state"] == "pending":
            a.update(state="used", mandate=h)
        a.setdefault("mandates", []).append(h)
        self.mandate_task[h] = task

    def commit(self):
        if self.pending_commit is None:
            return
        with self.lock:
            reg, h, task, v, a = self.pending_commit
            self.pending_commit = None
            self._write_reg(reg, h, task, v, a)


# ------------------------------------------------------------------------------------------------ oracle
class Oracle:
    def __init__(self):
        self.tasks = {t: {"gen": 0, "status": "open"} for t in OWN}
        self.appr: dict[str, dict] = {}
        self.order: list[str] = []
        self.seen: set[str] = set()

    def bump(self, task, status):
        t = self.tasks[task]
        t["gen"] += 1
        if status != "changed" or t["status"] == "approved":
            t["status"] = status
        for a in self.appr.values():
            if a["task"] == task and a["state"] == "pending":
                a["state"] = "void"

    def approve(self, task, aid):
        self.bump(task, "approved")
        u, s, sc = OWN[task]
        self.appr[aid] = {"task": task, "ident": (u, s, task), "gen": self.tasks[task]["gen"], "state": "pending", "scope": sc}
        self.order.append(aid)

    def resolve(self, hint):
        if hint == "none":
            return None
        task, which = hint.split("_")
        lst = [a for a in self.order if self.appr[a]["task"] == task]
        return (lst[-1] if which == "latest" else lst[0]) if lst else "missing"

    def allowed(self, m, ident, aid):
        u, s, task = ident
        if task not in self.tasks or OWN[task][:2] != (u, s):
            return None
        if aid == "missing":
            return None
        if aid:
            a = self.appr.get(aid)
            if a is None or a["ident"] != ident:
                return None
        else:
            c = [x for x, a in self.appr.items() if a["state"] == "pending" and a["ident"] == ident]
            if len(c) != 1:
                return None
            aid = c[0]
        a, t = self.appr[aid], self.tasks[task]
        v, cap = MANDATES[m]
        if (a["state"] != "pending" or t["status"] != "approved" or a["gen"] != t["gen"]
                or not (v == a["scope"]["variant"] and cap <= a["scope"]["cap"]) or m in self.seen):
            return None
        return aid


def new_world(policy, cls):
    srv = FakeServer()
    ta = cls(srv, mt=None)
    regs = {t: R2.MandateRegistryV2(srv, policy, task_auth=ta) for t in OWN}
    for t, r in regs.items():
        ta.registries[t] = r
    o = Oracle()
    for t in ("T", "U"):
        u, s, sc = OWN[t]
        a = ta.open_approval(t, u, s, sc); o.approve(t, a["aid"])
    return srv, ta, regs, o


def run_seq(seq, policy, cls=TA, trace=None):
    srv, ta, regs, o = new_world(policy, cls)
    viol, pend_req = [], None
    for step, (op, arg) in enumerate(seq):
        before = dict(srv.status)
        before_m = set(ta.mandate_task)
        req = None
        try:
            if op == "approve":
                u, s, sc = OWN[arg]
                a = ta.open_approval(arg, u, s, sc); o.approve(arg, a["aid"])
            elif op == "change":
                with ta.lock:                                        # v4_core.Surface.on_utterance (message G)
                    ta.change_event(arg)
                    for h in regs[arg].of_task(arg, "active"):
                        (regs[arg].revoke if policy == "EDR" else regs[arg].suspend)(h, "change")
                o.bump(arg, "changed")
            elif op == "cancel":
                regs[arg].cancel(arg); o.bump(arg, "cancelled")
            elif op == "commit":
                if isinstance(ta, MutTA):
                    ta.commit()
                req = pend_req
            else:
                m, i, hint = arg
                u, s, task = IDENT[i]
                aid = o.resolve(hint)
                body = {"user": u, "session": s, "task": task, "open_checkout": m, "open_payment": m}
                if aid and aid != "missing":
                    body["aid"] = aid
                req = (m, IDENT[i], aid)
                r = ta.register_signed(body) if aid != "missing" else {"ok": False}
                if r.get("deferred"):
                    pend_req = req
        except R2.TransitionRefused:
            pass
        new = set(ta.mandate_task) - before_m
        rereg = [h for h in before_m if before.get(h) in TAG.TERMINAL and srv.status.get(h) == "active"]
        for h in list(new) + rereg:
            allowed = o.allowed(*req) if req else None
            if allowed is None or (req and req[0] != h):
                viol.append(("K2", step, h))
            else:
                o.appr[allowed]["state"] = "used"; o.seen.add(h)
        if op == "reg" and not new and MUT != "non_atomic" and o.allowed(*req) is not None:
            viol.append(("L1", step, arg))
        for h, st in before.items():
            if st in TAG.TERMINAL and srv.status.get(h) != st:
                viol.append(("K3", step, h))
        for t in OWN:
            it, ot = ta.tasks.get(t), o.tasks[t]
            if it is None or it["gen"] != ot["gen"] or it["status"] != ot["status"]:
                viol.append(("K4", step, t, it and (it["gen"], it["status"]), (ot["gen"], ot["status"])))
            hs = [h for h, tk in ta.mandate_task.items() if tk == t]
            act = [h for h in hs if srv.status.get(h) == "active"]
            if ot["status"] in ("cancelled", "changed") and act:
                viol.append(("K1", step, t, ot["status"]))
            if ot["status"] == "cancelled" and any(srv.status.get(h) not in TAG.TERMINAL for h in hs):
                viol.append(("K1_terminal", step, t))
            if len(act) > 1:
                viol.append(("K5", step, t))
            used = [a for a in ta.approvals.values() if a["task"] == t and a["state"] == "used"]
            if any(len(a.get("mandates", [a.get("mandate")])) > 1 for a in used) or len(used) != len(hs):
                viol.append(("K6", step, t))
        if trace is not None:
            trace.append((sorted(ta.mandate_task), sorted(srv.status.items()),
                          sorted((t, d["gen"], d["status"]) for t, d in ta.tasks.items())))
    return viol


def fmt(seq):
    return [f"{o}({a})" if a else o for o, a in seq]


# ------------------------------------------------------------------------------------------------ threaded lock check
def threaded(policy, split, reps=50):
    """Registration paused inside its critical section (or between check and write when split) vs cancel_task."""
    global MUT
    MUT = "non_atomic" if split else None
    bad, blocked = 0, 0
    try:
        for _ in range(reps):
            srv, ta, regs, o = new_world(policy, MutTA)
            inside, go, done_c = threading.Event(), threading.Event(), threading.Event()
            reg = regs["T"]
            orig = reg._register_core

            def paused_core(*a, **kw):
                inside.set(); go.wait(10)
                return orig(*a, **kw)
            if split:
                def reg_thread():
                    ta.register_signed({"user": "u1", "session": "s1", "task": "T", "open_checkout": "M1", "open_payment": "M1"})
                    inside.set(); go.wait(10)                     # between the two critical sections
                    ta.commit()
            else:
                reg._register_core = paused_core

                def reg_thread():
                    ta.register_signed({"user": "u1", "session": "s1", "task": "T", "open_checkout": "M1", "open_payment": "M1"})

            def cancel_thread():
                inside.wait(10); regs["T"].cancel("T"); done_c.set()
            tr, tc = threading.Thread(target=reg_thread), threading.Thread(target=cancel_thread)
            tr.start(); tc.start()
            inside.wait(10)
            cancel_finished_while_paused = done_c.wait(0.3)    # observation only (never a verdict on legitimacy)
            blocked += not cancel_finished_while_paused
            go.set(); tr.join(10); tc.join(10)
            st = srv.status.get("M1")
            if ta.tasks["T"]["status"] == "cancelled" and st == "active":
                bad += 1
    finally:
        MUT = None
    return {"reps": reps, "cancel_blocked_while_registration_in_critical_section": blocked, "active_in_cancelled_task": bad}


def main():
    global MUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--walks", type=int, default=20000)
    ap.add_argument("--walk-len", type=int, default=10)
    ap.add_argument("--seed", type=int, default=20261210)
    ap.add_argument("--policies", default="EDR,EDS")
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_g" / "g5_bmc"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    pols = a.policies.split(",")
    t0 = time.time()
    res = {"ops": len(OPS), "depth": a.depth, "walks": a.walks, "walk_len": a.walk_len, "policies": {}, "mutants": {},
           "copy_equivalence": {}, "threaded": {}}
    for pol in pols:
        n, viols = 0, []
        for k in range(1, a.depth + 1):
            for seq in itertools.product(OPS, repeat=k):
                v = run_seq(seq, pol); n += 1
                if v:
                    viols.append({"seq": fmt(seq), "v": v[:3]})
        rnd = random.Random(f"{a.seed}|{pol}")
        for _ in range(a.walks):
            seq = [rnd.choice(OPS) for _ in range(a.walk_len)]
            v = run_seq(seq, pol)
            if v:
                viols.append({"seq": fmt(seq), "v": v[:3]})
        res["policies"][pol] = {"exhaustive_sequences": n, "random_walks": a.walks, "violations": len(viols), "examples": viols[:5]}
        # copy equivalence (depth 2 exhaustive + 2000 walks): MutTA without switches == TA
        MUT = "none_copy"
        diff, m = 0, 0
        rnd = random.Random(f"{a.seed}|eq|{pol}")
        seqs = list(itertools.product(OPS, repeat=2)) + [[rnd.choice(OPS) for _ in range(a.walk_len)] for _ in range(2000)]
        for seq in seqs:
            tr1, tr2 = [], []
            MUT = None; v1 = run_seq(seq, pol, TA, tr1)
            MUT = "none_copy"; v2 = run_seq(seq, pol, MutTA, tr2)
            m += 1; diff += (tr1 != tr2) or (bool(v1) != bool(v2))
        MUT = None
        res["copy_equivalence"][pol] = {"sequences": m, "trace_differences": diff}
    def search(pol, keep):
        for k in range(1, min(a.depth, 3) + 1):                 # exhaustive, shortest first
            for seq in itertools.product(OPS, repeat=k):
                v = [x for x in run_seq(seq, pol, MutTA) if keep(x)]
                if v:
                    return {"seq": fmt(seq), "v": v[:2], "found_by": f"exhaustive_depth{k}"}
        rnd = random.Random(f"{a.seed}|{MUT}|{pol}")
        for i in range(a.walks):
            seq = [rnd.choice(OPS) for _ in range(a.walk_len)]
            v = [x for x in run_seq(seq, pol, MutTA) if keep(x)]
            if v:
                return {"seq": fmt(seq), "v": v[:2], "found_by": f"random_walk_{i}"}
        return None
    safety = lambda x: x[0] in ("K1", "K1_terminal", "K2", "K3", "K5", "K6")  # noqa: E731  (no state-equality / liveness)
    for mu in MUTANTS:
        MUT = mu
        found = {pol: search(pol, lambda x: True) for pol in pols}
        found_s = {pol: search(pol, safety) for pol in pols}
        res["mutants"][mu] = {"caught": {p: f is not None for p, f in found.items()}, "counterexamples": found,
                              "safety_counterexample_found": {p: f is not None for p, f in found_s.items()},
                              "safety_counterexamples": found_s}
    MUT = None
    for pol in pols:
        res["threaded"][pol] = {"atomic (real lock)": threaded(pol, split=False), "split (non_atomic mutant)": threaded(pol, split=True)}
    res["seconds"] = round(time.time() - t0, 1)
    thr_ok = all(d["atomic (real lock)"]["active_in_cancelled_task"] == 0
                 and d["atomic (real lock)"]["cancel_blocked_while_registration_in_critical_section"] == d["atomic (real lock)"]["reps"]
                 and d["split (non_atomic mutant)"]["active_in_cancelled_task"] > 0 for d in res["threaded"].values())
    res["verdict"] = {"no_violation": "PASS" if all(p["violations"] == 0 for p in res["policies"].values()) else "FAIL",
                      "copy_equivalent": "PASS" if all(d["trace_differences"] == 0 for d in res["copy_equivalence"].values()) else "FAIL",
                      "all_mutants_caught": "PASS" if all(all(d["caught"].values()) for d in res["mutants"].values()) else "FAIL",
                      "threaded_lock": "PASS" if thr_ok else "FAIL",
                      "mutants_caught": {m: d["caught"] for m, d in res["mutants"].items()},
                      "mutants_with_safety_counterexample": {m: d["safety_counterexample_found"] for m, d in res["mutants"].items()}}
    (out / "RESULTS.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    print(json.dumps({p: {k: v for k, v in d.items() if k != "examples"} for p, d in res["policies"].items()}))
    print(json.dumps(res["verdict"]))
    print("seconds", res["seconds"])


if __name__ == "__main__":
    main()
