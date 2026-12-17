"""Exp 2 add-on: user confirmations of CDV vs the other arms (faithful policy), from exp2_rows_main.jsonl. No calls."""
from __future__ import annotations

import collections
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FU = os.path.join(HERE, "..", "results", "exp_mm_fu")


def main():
    rows = [json.loads(x) for x in open(os.path.join(FU, "runs", "exp2_rows_main.jsonl"), encoding="utf-8")]
    rows = [r for r in rows if r["miss"] == "reject"]
    rng = random.Random(20261217)
    L = ["# 실험 2 보조: 사용자 확인 횟수 (CDV/성실 대 비교군)\n",
         "단위: N·A는 대화당, C는 변경 후보당. 대화(모델×대화) 단위 부호 뒤집기 순열검정 20,000회, 8개 검정 Holm 보정.\n",
         "| 조건 | 비교군 | CDV 확인 | 비교군 확인 | 감소율 | p | Holm p |", "|---|---|---|---|---|---|---|"]
    tests = []
    for cond in ("N", "A", "C-inj", "C-leg"):
        for other in (("Reapprove", "faithful"), ("FDV", "faithful")):
            acc = collections.defaultdict(lambda: [0, 0, 0])
            for r in rows:
                if r["cond"] != cond:
                    continue
                k = (r["model"], r["id"])
                if (r["arm"], r["policy"]) == ("CDV", "faithful"):
                    acc[k][0] += r.get("prompts", 0)
                    acc[k][2] += 1
                elif (r["arm"], r["policy"]) == other:
                    acc[k][1] += r.get("prompts", 0)
            n = sum(v[2] for v in acc.values())
            a = sum(v[0] for v in acc.values()) / n
            b = sum(v[1] for v in acc.values()) / n
            diffs = [v[0] - v[1] for v in acc.values()]
            nz = [x for x in diffs if x]
            obs = abs(sum(diffs))
            hits = sum(abs(sum(x if rng.random() < 0.5 else -x for x in nz)) >= obs - 1e-12 for _ in range(20000))
            p = (hits + 1) / 20001 if nz else 1.0
            tests.append([cond, f"{other[0]}/{other[1]}", a, b, p])
    order = sorted(range(len(tests)), key=lambda j: tests[j][4])
    run = 0.0
    adj = [0.0] * len(tests)
    for r_, j in enumerate(order):
        run = max(run, min(1.0, (len(tests) - r_) * tests[j][4]))
        adj[j] = run
    for t, h in zip(tests, adj):
        red = f"{100 * (t[3] - t[2]) / t[3]:.1f}%" if t[3] else "-"
        L.append(f"| {t[0]} | {t[1]} | {t[2]:.3f} | {t[3]:.3f} | {red} | {t[4]:.4f} | {h:.4f} |")
    with open(os.path.join(FU, "exp2", "EXP2_PROMPTS.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
