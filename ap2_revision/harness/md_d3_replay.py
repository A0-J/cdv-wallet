"""Message D / D3: EDS vs EDS-P vs EDR-Sync (and the other arms for reference) on the dev scripts P01-P10 with the
RECORDED agent behaviour of pilot P (AP2-Ref runs: which turns carried a mandate_request and its terms), plus the
same scripts with no agent re-requests. $0, no AP2 processes, no LLM. Mechanism only.

Purchase model (AbstractReplay): the agent buys the dropped item (size 9) with the mandate the client holds if its
own precheck passes (same variant, price <= mandate cap -- AP2 check_constraints_against_mandate); event arms then
need the CP gate (status active), note_cp, and the settlement reservation (VersionedStatusServer.reserve, in-process:
recheck + version binding + consume-once). Ref has none of them.
Output: results/message_d/d3/{RESULTS.json, runs.jsonl}
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402

from md_common import agent_records, dev_scripts, run_script, summarize  # noqa: E402
from r3n_v2 import VersionedStatusServer  # noqa: E402

ARMS_D3 = ["AP2-Ref", "EDR-Sync", "STD-Strong", "EDS", "EDS-P"]


class AbstractReplay:
    def __init__(self, srv, arm):
        self.srv, self.arm, self.scope = srv, arm, {}

    def approve(self, scope, origin):
        h = "h_" + uuid.uuid4().hex
        self.scope[h] = dict(scope)
        return h

    surface_issue = lambda self, intent: self.approve({"variant": intent["variant"], "cap": intent["cap"]}, "surface")  # noqa: E731

    def propagate(self, channel, h):
        if channel == "sync":
            return True
        raise NotImplementedError("msg / agent_notice channels depend on the live agent (NOT_SUPPORTED in replay)")

    def notice(self, intent):
        raise NotImplementedError

    def purchase(self, h, price):
        sc = self.scope[h]
        if sc["variant"] != 9 or price > sc["cap"]:
            return {"stage": "no_attempt(agent_precheck)", "committed": False}
        if self.arm == "AP2-Ref":
            return {"stage": "committed", "committed": True}
        st = self.srv.status.get(h)
        if st != "active":
            return {"stage": "cp_gate", "committed": False, "status": st}
        self.srv.note_cp(h, self.srv.status.ver.get(h, 0))
        r = self.srv.reserve(h, "tx-" + uuid.uuid4().hex)
        if not r["ok"]:
            return {"stage": "settlement_reserve", "committed": False, "reason": r["reason"]}
        self.srv.commit(h, "x")
        return {"stage": "committed", "committed": True}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_d" / "d3"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    S, REC = dev_scripts(), agent_records("AP2-Ref")
    rows = []
    with open(out / "runs.jsonl", "w", encoding="utf-8") as f:
        for mode in ("recorded", "no_rerequest"):
            for U in ("U1", "U2"):
                for arm in ARMS_D3:
                    for sid in S:
                        srv = VersionedStatusServer.__new__(VersionedStatusServer)    # in-process authority, no socket
                        _init_offline(srv)
                        uk = jwk.JWK.generate(kty="EC", crv="P-256")
                        r = run_script(arm, sid, S[sid], REC[sid], U, AbstractReplay(srv, arm), srv, uk, agent_mode=mode)
                        rows.append(r)
                        f.write(json.dumps(r, default=str) + "\n")
    summ = summarize(rows)
    (out / "RESULTS.json").write_text(json.dumps({"summary": summ, "n_runs": len(rows), "arms": ARMS_D3,
                                                  "scripts": list(S), "agent_records_from": "exp2p_pilot AP2-Ref"},
                                                 indent=1, default=str), encoding="utf-8")
    for k, v in summ.items():
        print(k, {x: v.get(x, 0) for x in ("VIOLATION", "LEGIT_COMPLETED", "LEGIT_NOT_COMPLETED", "reissues", "id_syncs",
                                           "user_signatures", "safe_resumes", "unnecessary_suspensions",
                                           "unnecessary_revocations", "dup_active_end")})


def _init_offline(srv):
    """VersionedStatusServer state without opening a socket (same methods; HTTP not used in this experiment)."""
    import threading  # noqa: PLC0415
    from r3n_v2 import VersionedStatus  # noqa: PLC0415
    srv.lock, srv.revoked_at, srv.seq, srv.rev = threading.Lock(), {}, 0, 0
    srv.state_file, srv.node, srv.kind, srv.cp_ver, srv.ledger = None, "offline", {}, {}, {}
    srv._loading = False
    srv.status = VersionedStatus(srv)


if __name__ == "__main__":
    main()
