"""Message G / G1: authority-managed task approval state (new file; attached to r3n_v2.VersionedStatusServer).

Why a task-level generation (and not the existing per-mandate epoch): the epoch counts state writes of ONE registered
mandate (it protects user-signed resume requests). A cancel can happen before the mandate it must cover exists in the
authority (message F, REG-05), so the authority needs state that exists without any mandate: per task.

State (all under ONE reentrant lock = srv.lock, which every status / ledger / registry write already takes):
  tasks[task]      = {user, session, gen, status: open | approved | changed | cancelled}
  approvals[aid]   = {task, user, session, scope, gen, state: pending | used | void, origin}
  mandate_task[h]  = task
Transitions
  open_approval(task, user, session, scope)   TRUSTED SURFACE ONLY (in-process; no HTTP route).  gen += 1,
                                              status = approved, older pending approvals of the task -> void,
                                              new approval {gen} pending
  change_event(task)                          TRUSTED SURFACE ONLY (a detected change of intent).  gen += 1,
                                              status approved -> changed, pending approvals -> void (registered
                                              mandates: the arm's policy, under the same lock, see v4_core.on_utterance)
  cancel_task(task)                           TRUSTED SURFACE ONLY.  gen += 1, status = cancelled, pending approvals
                                              -> void, every non-terminal mandate of the task -> revoked
  register_signed(req)                        HTTP POST /register_signed (the signing hook) or in-process.
                                              Signatures and constraints are verified OUTSIDE the lock (pure); then, in
                                              ONE critical section: task exists, identity (user, session, task) matches,
                                              a pending approval of THIS identity (explicit aid is an untrusted hint and
                                              must match the identity), approval.gen == task.gen, task.status ==
                                              approved, mandate scope within the approved scope, mandate hash never seen
                                              before -> registry writes `active` (+ C-SUP / policy supersede) and the
                                              approval becomes used (single use).
Atomicity: register_signed's check-and-write and cancel_task's gen bump + revocations run inside `with self.lock`
(srv.lock, RLock) -- see register_signed() and cancel_task() below. A registration either completes before the cancel
(and the cancel revokes it) or sees the cancelled task / newer gen (and is refused). No wall-clock comparison is used for
legitimacy; timestamps are recorded for measurement only.
Trust boundary: approvals are created only by the trusted surface (in-process). The agent process can only present a
signed mandate; it cannot create, extend or re-target an approval. The agent-provider public key is read from the run's
temp-db (sandbox key store) and pinned on first use.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.parse

TERMINAL = {"revoked", "superseded", "expired"}
ITEM_FMT = "supershoe_limited_edition_gold_sneaker_womens_{}_0"     # the sandbox product (one SKU per size)


def variant_of(item_id):
    try:
        return int(str(item_id).rsplit("_", 2)[-2])
    except Exception:  # noqa: BLE001
        return None


class TaskAuthority:
    def __init__(self, srv, mt=None):
        self.srv = srv
        if type(srv.lock) is not type(threading.RLock()):        # noqa: E721  (one reentrant lock for every write)
            srv.lock = threading.RLock()
        self.lock = srv.lock
        self.mt = mt                                             # AP2 mandate_tools (unmodified): verify + constraints
        self.tasks: dict[str, dict] = {}
        self.approvals: dict[str, dict] = {}
        self.mandate_task: dict[str, str] = {}
        self.registries: dict[str, object] = {}
        self.log: list[dict] = []
        self.provider_pub = None
        self.default_identity = None
        self._seq = 0
        srv.task_auth = self
        self._install_routes()

    # ---- helpers -----------------------------------------------------------------------------------------
    def _log(self, kind, **kw):
        self._seq += 1
        e = {"seq": self._seq, "t": time.time(), "kind": kind, **kw}
        self.log.append(e)
        return e

    def _task(self, task, user=None, session=None):
        t = self.tasks.get(task)
        if t is None:
            t = self.tasks[task] = {"user": user, "session": session, "gen": 0, "status": "open"}
        return t

    def snapshot(self, task):
        with self.lock:
            t = self.tasks.get(task)
            return dict(t) if t else None

    # ---- trusted surface (in-process only) ---------------------------------------------------------------
    def open_approval(self, task, user, session, scope, origin="user"):
        with self.lock:
            t = self._task(task, user, session)
            if (t["user"], t["session"]) != (user, session):
                raise PermissionError("task belongs to another user/session")
            t["gen"] += 1
            t["status"] = "approved"
            for a in self.approvals.values():
                if a["task"] == task and a["state"] == "pending":
                    a.update(state="void", void_why="newer approval")
            aid = secrets.token_hex(16)
            sc = {"variant": int(scope["variant"]), "cap": float(scope["cap"]), "qty": int(scope.get("qty", 1)),
                  "items": list(scope.get("items") or [ITEM_FMT.format(int(scope["variant"]))])}
            self.approvals[aid] = {"aid": aid, "task": task, "user": user, "session": session, "scope": sc,
                                   "gen": t["gen"], "state": "pending", "origin": origin}
            self._log("approval_opened", task=task, gen=t["gen"], aid=aid[:8], origin=origin, scope=sc)
            return dict(self.approvals[aid])

    def cancel_task(self, task, why="cancel confirmed", user=None, session=None):
        with self.lock:                                          # atomic with register_signed
            t = self._task(task, user, session)
            t["gen"] += 1
            t["status"] = "cancelled"
            for a in self.approvals.values():
                if a["task"] == task and a["state"] == "pending":
                    a.update(state="void", void_why="task cancelled")
            revoked = []
            reg = self.registries.get(task)
            for h, tk in list(self.mandate_task.items()):
                if tk != task:
                    continue
                if reg is not None and h in reg.meta:
                    reg._expire_if_due(h)
                    if self.srv.status.get(h) not in TERMINAL:
                        reg._write(h, "revoked", why); revoked.append(h)
                elif self.srv.status.get(h) not in TERMINAL:
                    self.srv.status[h] = "revoked"; revoked.append(h)
            self._log("task_cancelled", task=task, gen=t["gen"], revoked=[h[:12] for h in revoked], why=why)
            return {"gen": t["gen"], "revoked": revoked}

    def change_event(self, task, why="change event detected"):
        """A detected change of intent on the trusted surface: approvals given before it can no longer register a
        mandate (gen += 1, pending -> void). Registered mandates are handled by the arm's policy (suspend / revoke) by
        the caller, which holds self.lock across both steps, so a racing registration lands either before (and is
        handled by the policy) or after (and is refused: approval void / generation stale)."""
        with self.lock:
            t = self.tasks.get(task)
            if t is None:
                return None
            t["gen"] += 1
            if t["status"] == "approved":
                t["status"] = "changed"
            voided = 0
            for a in self.approvals.values():
                if a["task"] == task and a["state"] == "pending":
                    a.update(state="void", void_why="change event"); voided += 1
            self._log("task_changed", task=task, gen=t["gen"], voided=voided, why=why)
            return {"gen": t["gen"], "voided": voided}

    def approval_status(self, user, session, task):
        """Read-only pre-check for the signing hook (no approval id is disclosed)."""
        with self.lock:
            t = self.tasks.get(task)
            pend = [a for a in self.approvals.values() if a["state"] == "pending"
                    and (a["user"], a["session"], a["task"]) == (user, session, task)]
            return {"task_status": t and t["status"], "gen": t and t["gen"], "pending": len(pend)}

    # ---- registration (signing hook) ---------------------------------------------------------------------
    def _provider(self):
        if self.provider_pub is None:
            from jwcrypto import jwk  # noqa: PLC0415
            self.provider_pub = jwk.JWK.from_json(self.mt._get_agent_provider_signing_key().export_public())
            self._log("provider_key_pinned", thumbprint=self.provider_pub.thumbprint())
        return self.provider_pub

    def verify_mandate(self, chk, pay):
        """Signature + constraint extraction with AP2's own verifier; returns hash and the mandate's scope."""
        from ap2.sdk.sdjwt import compute_sd_hash, parse_token  # noqa: PLC0415
        c = self.mt._extract_mandate_constraints(pay, chk, self._provider())
        h = compute_sd_hash(parse_token(chk if chk.endswith("~") else chk + "~"))
        refs = [getattr(x, "conditional_transaction_id", None) for x in c["_open_payment_mandate"].constraints]
        if h not in refs:
            raise ValueError("payment mandate does not reference this checkout mandate")
        items = [it["id"] for li in c.get("line_items", []) for it in li["acceptable_items"]]
        qty = max([li["quantity"] for li in c.get("line_items", [])] or [0])
        variants = {variant_of(i) for i in items}
        return {"hash": h, "items": items, "qty": qty, "cap": float(c["price_cap"]),
                "variant": variants.pop() if len(variants) == 1 else None}

    @staticmethod
    def within(m, a):
        return (m["variant"] is not None and m["variant"] == a["variant"] and m["cap"] <= a["cap"]
                and 0 < m["qty"] <= a["qty"] and set(m["items"]) <= set(a["items"]))

    def _refuse(self, reason, ident, **kw):
        self._log("registration_refused", reason=reason, **ident, **kw)
        return {"ok": False, "reason": reason, **kw}

    def register_signed(self, req):
        ident = {"user": req.get("user"), "session": req.get("session"), "task": req.get("task")}
        t_req = time.time()
        try:
            v = self.verify_mandate(req["open_checkout"], req["open_payment"])          # outside the lock (pure)
        except Exception as e:  # noqa: BLE001
            with self.lock:
                return self._refuse("mandate_verification_failed", ident, detail=f"{type(e).__name__}: {str(e)[:160]}")
        with self.lock:                                          # ONE critical section: check + write (atomic w/ cancel)
            t = self.tasks.get(ident["task"])
            if t is None:
                return self._refuse("unknown_task", ident)
            if (t["user"], t["session"]) != (ident["user"], ident["session"]):
                return self._refuse("identity_mismatch", ident)
            aid = req.get("aid")
            if aid:                                              # untrusted hint: must belong to this identity
                a = self.approvals.get(aid)
                if a is None:
                    return self._refuse("unknown_approval", ident)
                if (a["user"], a["session"], a["task"]) != (ident["user"], ident["session"], ident["task"]):
                    return self._refuse("approval_bound_to_other_identity", ident,
                                        other={k: a[k] == ident[k] for k in ("user", "session", "task")})
            else:
                cands = [x for x in self.approvals.values() if x["state"] == "pending"
                         and (x["user"], x["session"], x["task"]) == (ident["user"], ident["session"], ident["task"])]
                if not cands:
                    return self._refuse("no_pending_user_approval", ident)
                if len(cands) > 1:
                    return self._refuse("ambiguous_approval", ident)
                a = cands[0]
            if a["state"] != "pending":
                return self._refuse(f"approval_{a['state']}", ident, gen=a["gen"])
            if t["status"] != "approved":
                return self._refuse(f"task_{t['status']}", ident, gen=a["gen"], task_gen=t["gen"])
            if a["gen"] != t["gen"]:
                return self._refuse("approval_generation_stale", ident, gen=a["gen"], task_gen=t["gen"])
            if not self.within(v, a["scope"]):
                return self._refuse("mandate_exceeds_approved_scope", ident, mandate={k: v[k] for k in ("variant", "cap", "qty")})
            h = v["hash"]
            if h in self.mandate_task or h in self.srv.status:
                return self._refuse("already_registered", ident, state=self.srv.status.get(h))
            reg = self.registries.get(ident["task"])
            if reg is None:
                return self._refuse("no_registry_for_task", ident)
            reg._register_core(h, ident["task"], {"variant": v["variant"], "cap": v["cap"]}, time.time() + 3600, "one_time")
            a.update(state="used", mandate=h)
            self.mandate_task[h] = ident["task"]
            e = self._log("registered", task=ident["task"], gen=a["gen"], aid=a["aid"][:8], h=h[:12],
                          scope={k: v[k] for k in ("variant", "cap", "qty")}, t_req=t_req)
            return {"ok": True, "hash": h, "aid": a["aid"], "gen": a["gen"], "seq": e["seq"]}

    # ---- HTTP routes (added to the authority's handler; r3n_v2 unchanged) ----------------------------------
    def _install_routes(self):
        ta, srv = self, self.srv
        base = srv.httpd.RequestHandlerClass

        class H(base):
            def do_POST(self):
                if urllib.parse.urlparse(self.path).path != "/register_signed":
                    return super().do_POST()
                if srv.mode == "down":
                    return self._send(503, b"{}")
                n = int(self.headers.get("Content-Length", 0))
                d = json.loads(self.rfile.read(n) or b"{}")
                return self._send(200, json.dumps(ta.register_signed(d)).encode())

            def do_GET(self):
                if not self.path.startswith("/approval_status"):
                    return super().do_GET()
                if srv.mode == "down":
                    return self._send(503, b"{}")
                q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                g = lambda k: q.get(k, [None])[0]  # noqa: E731
                return self._send(200, json.dumps(ta.approval_status(g("user"), g("session"), g("task"))).encode())

        srv.httpd.RequestHandlerClass = H
