"""Message K: CODE_PIN for the code that runs the live pilot after the registration-timeout fix ($0, no process started).

Files = the import closure (harness-local modules only, found by parsing import statements) of the pilot entry points,
plus the CP-gate hook, the agent launcher, the prompt files and the K regression scripts. For every file: sha256 of the
working-copy bytes and of the LF-normalised bytes (= what git stores).
combined_sha256_lf = sha256 of the UTF-8 text  "".join(f"{path} {sha256_lf}\\n" for path in sorted(paths)).
Usage: python md_k_code_pin.py --write results/message_k/CODE_PIN.json      (refuses to overwrite)
       python md_k_code_pin.py --verify results/message_k/CODE_PIN.json     (exit 1 on any difference)
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
AP2 = Path(r"C:\ct\external\ap2_upstream\AP2")
PLAN = HERE.parent / "LIVE_PILOT_PLAN_v4_E.md"
ENTRY = ["md_k6_pilot.py", "md_e5_pilot.py", "live_run.py", "live_launch.py", "exp2v4_driver.py", "surface_issue.py",
         "llm_adapter/launch_agent_v2.py", "cp_gate_hook_v4/sitecustomize.py",
         "md_k3_timeout_reg.py", "md_k4_resume.py", "md_g4_reg.py", "md_g6_live.py", "md_g5_bmc.py", "md_g3_replay.py",
         "md_k_code_pin.py"]
SEARCH = [HERE, HERE / "llm_adapter"]


def local(name):
    for d in SEARCH:
        p = d / (name.replace(".", "/") + ".py")
        if p.exists():
            return p
    return None


def closure():
    todo, seen = [HERE / e for e in ENTRY], set()
    while todo:
        p = todo.pop()
        if p in seen or not p.exists():
            continue
        seen.add(p)
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and node.level == 0 else [])
            for n in names:
                q = local(n)
                if q is not None:
                    todo.append(q)
    files = set(seen) | set((HERE / "prompts").rglob("*")) if (HERE / "prompts").exists() else set(seen)
    return sorted(f for f in files if f.is_file() and "__pycache__" not in f.parts)


def digest(p: Path):
    b = p.read_bytes()
    return {"sha256_working": hashlib.sha256(b).hexdigest(),
            "sha256_lf": hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest(), "bytes": len(b)}


def build():
    F = {f.relative_to(REPO).as_posix(): digest(f) for f in closure()}
    comb = hashlib.sha256("".join(f"{p} {F[p]['sha256_lf']}\n" for p in sorted(F)).encode()).hexdigest()
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()  # noqa: E731
    return {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "base_commit": git("-C", str(REPO), "rev-parse", "HEAD"),
            "method": __doc__.split("combined_sha256_lf = ")[1].split("\n")[0],
            "ap2": {"path": str(AP2), "head": git("-C", str(AP2), "rev-parse", "HEAD"),
                    "dirty": git("-C", str(AP2), "status", "--porcelain")},
            "plan": {"path": PLAN.relative_to(REPO).as_posix(), "sha256": hashlib.sha256(PLAN.read_bytes()).hexdigest()},
            "n_files": len(F), "files": F, "combined_sha256_lf": comb}


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--write", type=Path)
    g.add_argument("--verify", type=Path)
    a = ap.parse_args()
    now = build()
    if a.write:
        if a.write.exists():
            raise SystemExit(f"refusing to overwrite {a.write}")
        a.write.parent.mkdir(parents=True, exist_ok=True)
        a.write.write_text(json.dumps(now, indent=1), encoding="utf-8")
        print(json.dumps({k: now[k] for k in ("n_files", "combined_sha256_lf", "plan", "ap2")}, indent=1))
        return
    pin = json.loads(a.verify.read_text(encoding="utf-8"))
    diff = sorted(set(pin["files"]) ^ set(now["files"])) + sorted(
        p for p in set(pin["files"]) & set(now["files"]) if pin["files"][p]["sha256_lf"] != now["files"][p]["sha256_lf"])
    ok = (not diff and pin["combined_sha256_lf"] == now["combined_sha256_lf"] and pin["plan"]["sha256"] == now["plan"]["sha256"]
          and now["ap2"]["head"] == pin["ap2"]["head"] and not now["ap2"]["dirty"])
    print(json.dumps({"ok": ok, "files_checked": len(now["files"]), "differences": diff,
                      "combined": now["combined_sha256_lf"], "plan_sha256": now["plan"]["sha256"],
                      "ap2_head": now["ap2"]["head"], "ap2_dirty": now["ap2"]["dirty"]}, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
