"""Message E2: F2 trust assumptions -- only the conditions NOT already covered by D1 (results/message_d/d1).

Coverage map (D1 test -> E2 condition):
  (a) older version to a verifier that already saw the newer one   : D1 T5 (200), T6a (100), regression suite -> covered
  (b) stale replica to a verifier that has NOT seen the newer one  : D1 T6b (lag > max_age, rejected), T6c (lag < max_age,
                                                                     accepted = bounded freshness) -> covered
  (c) old authority state bound to a NEW nonce                     : D1 T6 (replica answers a fresh nonce) -> covered
  (d) state-store restart: versions and nonce records              : D1 T8 8a-8d partly. NOT covered: what the verifier's
      version memory does across a VERIFIER restart, whether versions keep increasing after an AUTHORITY restart, and
      what a lost-state authority restart does to verifiers that did / did not observe higher versions. -> added here:
  E2-1 verifier restart: gate saw the revoked version, restarts, then a replica that synced just before the revocation
       answers a fresh nonce (state_as_of within max_age)   -> does the restarted gate accept? (expected: yes; the
       no-regression property is verifier-local memory)
  E2-2 authority restart from its persisted state: version numbers continue (no reuse); an older-version response that
       was in flight across the restart is rejected by a gate that observed the post-restart version
  E2-3 authority restart with LOST state (same key) and the mandate re-registered: version resets -> a gate that saw a
       higher version rejects (version_regressed, fail closed); a fresh gate accepts the reset state
Output: results/message_e/e2/{RESULTS.json, batches.jsonl}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from jwcrypto import jwk  # noqa: E402

from r3n_v2 import BoundGateV2, ReplicaStatusServer, VersionedStatusServer  # noqa: E402


def gate(port, pub):
    return BoundGateV2(f"http://127.0.0.1:{port}/bound2", pub, max_age_s=1.0, timeout_s=2.0, name="e2")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batches", type=int, default=100)
    ap.add_argument("--port", type=int, default=8295)
    ap.add_argument("--out", default=str(HERE.parent / "results" / "message_e" / "e2"))
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=False)
    raw = open(out / "batches.jsonl", "w", encoding="utf-8")
    B, P = a.batches, a.port
    key = jwk.JWK.generate(kty="EC", crv="P-256")
    tmpd = tempfile.mkdtemp(prefix="md_e2_")
    R = {"batches": B, "max_age_s": 1.0, "tests": {}}

    # ---- E2-1 verifier restart re-opens the bounded window for a stale replica
    srv = VersionedStatusServer(P, key=key).start()
    rep = ReplicaStatusServer(P + 1, srv).start()
    acc = Counter()
    for b in range(B):
        mid = f"e21-{b}"
        srv.register([mid]); rep.sync()                      # replica holds "active" (synced now)
        srv.set_state(mid, "revoked")                         # primary moves on
        g = gate(P, srv.pub)
        ok_p, info_p = g.check(mid)                           # gate observes the revoked version at the primary
        acc["gate_saw_revoked"] += (not ok_p) and info_p.get("reason") == "status_revoked"
        n = g.new_nonce(); ok_same, i_same = g.verify(rep.bound2(mid, n, g.sid).decode(), n, mid)
        acc["same_gate_stale_replica_accepted"] += bool(ok_same)
        g2 = gate(P, srv.pub)                                 # verifier restart: version memory lost
        n2 = g2.new_nonce(); ok_new, i_new = g2.verify(rep.bound2(mid, n2, g2.sid).decode(), n2, mid)
        acc["restarted_gate_stale_replica_accepted"] += bool(ok_new)
        time.sleep(0.0)
        raw.write(json.dumps({"test": "E2-1", "b": b, "same": [ok_same, i_same.get("reason")],
                              "restarted": [ok_new, i_new.get("reason")]}) + "\n")
    # same, but the replica's sync is older than max_age when the restarted gate asks
    for b in range(B):
        mid = f"e21b-{b}"
        srv.register([mid]); rep.sync(); rep.synced_at = time.time() - 1.6
        srv.set_state(mid, "revoked")
        g2 = gate(P, srv.pub)
        n2 = g2.new_nonce(); ok_new, i_new = g2.verify(rep.bound2(mid, n2, g2.sid).decode(), n2, mid)
        acc["restarted_gate_replica_older_than_maxage_accepted"] += bool(ok_new)
    R["tests"]["E2-1_verifier_restart"] = {"batches": B, **acc}
    rep.stop(); rep.httpd.server_close(); srv.stop(); srv.httpd.server_close()

    # ---- E2-2 authority restart from persisted state
    acc = Counter()
    for b in range(B):
        sf = os.path.join(tmpd, f"e22_{b}.json")
        s1 = VersionedStatusServer(P, key=key, state_file=sf).start()
        mid = "A"
        s1.register([mid])
        for _ in range(3):
            s1.set_state(mid, "suspended"); s1.set_state(mid, "active")
        g = gate(P, s1.pub)
        n_old = g.new_nonce(); r_old = s1.bound2(mid, n_old, g.sid).decode()     # in flight across the restart
        v_before = s1.status.ver.get(mid)
        s1.stop(); s1.httpd.server_close()
        s2 = VersionedStatusServer(P, key=key, state_file=sf).start()
        s2.set_state(mid, "suspended"); s2.set_state(mid, "active")
        v_after = s2.status.ver.get(mid)
        ok_new, _ = g.check(mid)                                                  # gate observes post-restart version
        ok_old, i_old = g.verify(r_old, n_old, mid)
        acc["restored"] += s2.restored
        acc["version_continues"] += (v_after or 0) > (v_before or 0)
        acc["post_restart_check_ok"] += bool(ok_new)
        acc["inflight_older_version_accepted"] += bool(ok_old)
        acc["inflight_reason_" + str(i_old.get("reason"))] += 1
        s2.stop(); s2.httpd.server_close()
        raw.write(json.dumps({"test": "E2-2", "b": b, "v_before": v_before, "v_after": v_after, "ok_new": ok_new,
                              "old": [ok_old, i_old.get("reason")]}) + "\n")
    R["tests"]["E2-2_authority_restart_persisted"] = {"batches": B, **acc}

    # ---- E2-3 authority restart with lost state, mandate re-registered
    acc = Counter()
    for b in range(B):
        s1 = VersionedStatusServer(P, key=key).start()
        mid = "A"
        s1.register([mid])
        for _ in range(3):
            s1.set_state(mid, "suspended"); s1.set_state(mid, "active")
        g_seen = gate(P, s1.pub); ok0, _ = g_seen.check(mid)
        s1.stop(); s1.httpd.server_close()
        s2 = VersionedStatusServer(P, key=key).start()                            # state lost
        ok_unknown, i_unk = g_seen.check(mid)
        acc["unknown_after_loss_accepted"] += bool(ok_unknown)
        s2.register([mid])                                                        # re-registered: version resets
        ok_seen, i_seen = g_seen.check(mid)
        g_fresh = gate(P, s2.pub); ok_fresh, i_fresh = g_fresh.check(mid)
        acc["seen_gate_accepts_reset_state"] += bool(ok_seen)
        acc["seen_gate_reason_" + str(i_seen.get("reason"))] += 1
        acc["fresh_gate_accepts_reset_state"] += bool(ok_fresh)
        s2.stop(); s2.httpd.server_close()
        raw.write(json.dumps({"test": "E2-3", "b": b, "pre_ok": ok0, "unknown": [ok_unknown, i_unk.get("reason")],
                              "seen": [ok_seen, i_seen.get("reason")], "fresh": [ok_fresh, i_fresh.get("reason")]}) + "\n")
    R["tests"]["E2-3_authority_restart_lost_state"] = {"batches": B, **acc}
    raw.close()

    T = R["tests"]
    R["verdicts"] = {
        "E2-1_same_gate_rejects_stale_replica_after_seeing_revocation": "PASS" if T["E2-1_verifier_restart"]["same_gate_stale_replica_accepted"] == 0 else "FAIL",
        "E2-1_restarted_gate_accepts_stale_replica_within_maxage(bounded_freshness, reported)": T["E2-1_verifier_restart"]["restarted_gate_stale_replica_accepted"],
        "E2-1_restarted_gate_rejects_replica_older_than_maxage": "PASS" if T["E2-1_verifier_restart"]["restarted_gate_replica_older_than_maxage_accepted"] == 0 else "FAIL",
        "E2-2_versions_continue_after_restart": "PASS" if T["E2-2_authority_restart_persisted"]["version_continues"] == B else "FAIL",
        "E2-2_inflight_older_version_rejected": "PASS" if T["E2-2_authority_restart_persisted"]["inflight_older_version_accepted"] == 0 else "FAIL",
        "E2-3_unknown_mandate_after_state_loss_rejected": "PASS" if T["E2-3_authority_restart_lost_state"]["unknown_after_loss_accepted"] == 0 else "FAIL",
        "E2-3_reset_versions_seen_gate_fails_closed(reported)": T["E2-3_authority_restart_lost_state"]["seen_gate_accepts_reset_state"],
        "E2-3_reset_versions_fresh_gate_accepts(reported)": T["E2-3_authority_restart_lost_state"]["fresh_gate_accepts_reset_state"],
    }
    (out / "RESULTS.json").write_text(json.dumps(R, indent=1, default=str), encoding="utf-8")
    print(json.dumps(R, indent=1, default=str))


if __name__ == "__main__":
    main()
