"""Message G5: run an existing authority regression (D1 F2 freshness, D2 consume-once, E2 F2 trust) with the message-G
TaskAuthority attached to every primary VersionedStatusServer, exactly as live_run attaches it (it replaces srv.lock by an
RLock shared with the task state and adds the /register_signed and /approval_status routes). The target script itself is
not modified; its own arguments are passed through. Replicas (ReplicaStatusServer) are left as they are.
Usage: python md_g5_with_task_authority.py <target.py> [target args ...]
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import r3n_v2  # noqa: E402
import task_authority_g  # noqa: E402

ATTACHED = []
_orig = r3n_v2.VersionedStatusServer.__init__


def _init(self, *a, **kw):
    _orig(self, *a, **kw)
    if type(self) is r3n_v2.VersionedStatusServer:
        task_authority_g.TaskAuthority(self)
        ATTACHED.append(type(self.lock).__name__)


r3n_v2.VersionedStatusServer.__init__ = _init

if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    sys.argv = [str(target)] + sys.argv[2:]
    try:
        runpy.run_path(str(target), run_name="__main__")
    finally:
        print(f"[task_authority attached to {len(ATTACHED)} primary authority instance(s); lock types {sorted(set(ATTACHED))}]")
