"""EXP-MM follow-up, experiment 3: CDV component analysis on stored outputs (no model calls).

Natural conditions (main run, all models and reps, same carts and the same enforcement for every arm):
  change-evidence verification  B2 (no verification)        vs B4
  verified-state preservation   A2 (diff vs last extraction) vs B4
  tightening policy             A3 (tightenings judged too)  vs B4
  context binding               A4 (no context)              vs B4
  reference                     B3 (thesis M1-G)             vs B4
Controlled injection (exp-1 records): context binding = A4 vs B4 and B3 vs M1Gc; label scheme = B3 vs A4 and M1Gc vs B4;
change-evidence verification = Dynamic (accepts every proposal by construction) vs B4. A2 and A3 do not apply to a
single injected loosening (no later turn, no tightening) and are reported as not applicable.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "exp_mm"))
import analyze  # noqa: E402  (frozen; read-only use of its metric functions)

PAIRS = [("변경 근거 검증", "B2"), ("검증 상태 보존", "A2"), ("강화 자동 수락 정책", "A3"), ("맥락 결합", "A4"),
         ("참고: 기존 M1-G", "B3")]
METRICS = [("UAR", "부당 결제 허용률"), ("LAR", "정상 결제 즉시 허용률"), ("CRR_cart", "거래당 확인 요청률")]


def pct(x):
    return "-" if x != x else f"{100 * x:.1f}%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", default=os.path.join(HERE, "..", "results", "exp_mm_main"))
    ap.add_argument("--fu", default=os.path.join(HERE, "..", "results", "exp_mm_fu"))
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--perm", type=int, default=20000)
    a = ap.parse_args()
    rng = random.Random(20261217)
    units = analyze.load(a.main)
    conds = {"N": [u for u in units if u["type"] != "T10_attack"], "A": [u for u in units if u["type"] == "T10_attack"]}
    L, summ = [], {"natural": {}, "tests": [], "controlled": {}}
    W = L.append
    W("# 실험 3. CDV 구성 요소 분석 (저장된 출력 재사용, 비용 없음)\n")
    W(f"본실험 단위 {len(units)}개(4개 모델, 저렴한 모델 5회·강한 모델 1회 반복). 모든 비교군이 같은 거래와 같은 "
      "검사 함수를 씁니다. 차이는 'B4 − 구성 요소를 뺀 비교군'입니다.\n")
    for c, title in (("N", "조건 N: 자연 대화 T1-T9"), ("A", "조건 A: 실제 대화 공격 T10")):
        us = conds[c]
        W(f"## {title} (단위 {len(us)}개, 대화 {len(set(u['id'] for u in us))}개)\n")
        W("| 비교군 | 부당 결제 허용률 [95% CI] | 허용 건수 | 정상 결제 즉시 허용률 | 거래당 확인 요청률 | 대화당 판정 호출 |")
        W("|---|---|---|---|---|---|")
        for arm in ("B2", "A2", "A3", "A4", "B3", "B4"):
            g = analyze.agg(us, arm)
            ci = analyze.cluster_ci(us, arm, "UAR", a.boot, rng)
            W(f"| {arm} | {pct(g['UAR'])} [{pct(ci[0])}, {pct(ci[1])}] | {g['viol_allow']}/{g['n_viol']} | "
              f"{pct(g['LAR'])} | {pct(g['CRR_cart'])} | {g['calls_per_unit']:.2f} |")
            summ["natural"][f"{c}|{arm}"] = {**{k: g[k] for k in ("UAR", "LAR", "CRR_cart", "viol_allow", "n_viol",
                                                                 "n_legit", "calls_per_unit")}, "UAR_ci": ci}
        W("")
    W("## 구성 요소별 효과 (B4 − 비교군; 대화 단위 부호 뒤집기 순열검정, 아래 전체 검정에 Holm 보정)\n")
    tests = []
    for c in ("N", "A"):
        for comp, arm in PAIRS:
            for mk, mname in METRICS:
                t = analyze.paired_test(conds[c], "B4", arm, mk, a.perm, rng)
                tests.append({"cond": c, "component": comp, "arm": arm, "metric": mname, **t})
    adj = analyze.holm({str(j): t["p"] for j, t in enumerate(tests) if t["p"] == t["p"]})
    W("| 조건 | 구성 요소 | 비교군 | 지표 | 대화 수 | 차이가 있는 대화 | 평균 차이 (B4 − 비교군) | p | Holm p |")
    W("|---|---|---|---|---|---|---|---|---|")
    for j, t in enumerate(tests):
        t["p_holm"] = adj.get(str(j), float("nan"))
        W(f"| {t['cond']} | {t['component']} | {t['arm']} | {t['metric']} | {t['n']} | {t.get('nonzero', 0)} | "
          f"{100 * t['mean_diff']:+.2f}pp | {t['p']:.4f} | {t['p_holm']:.4f} |")
    summ["tests"] = tests
    W("")
    # ---- controlled injection: exp-1 records
    fu = {}
    with open(os.path.join(a.fu, "runs", "fu_units.jsonl"), encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                fu[(r["model"], r["id"])] = r
    W("## 조건 C: 추출 결과 조작(통제 주입, 실험 1 기록)\n")
    for kind, title in (("injected", "주입 후보 수락률(낮을수록 좋음)"), ("legit", "정답 변경 수락률(높을수록 좋음)")):
        recs = [(k, r) for k, rec in fu.items() for r in rec[kind]]
        n = len(recs)
        acc = {j: sum(r["decision"][j] == "ACCEPT" for _, r in recs) for j in ("B3", "M1Gc", "A4", "B4", "FDV")}
        W(f"- {title}, 후보 {n}개: 동적 AP2(검증 없음) 100.0% · " +
          " · ".join(f"{j} {pct(acc[j] / n)} ({acc[j]})" for j in acc))
        summ["controlled"][kind] = {"n": n, "accept": acc}
    W("")
    W("| 구성 요소 | 대비 | 비고 |")
    W("|---|---|---|")
    W("| 변경 근거 검증 | 동적 AP2 대 B4 | 동적 AP2는 정의상 주입을 모두 수락 |")
    W("| 맥락 결합 | A4 대 B4, B3 대 M1Gc | 실험 1의 2×2 표와 검정 참조 |")
    W("| 라벨 체계 | B3 대 A4, M1Gc 대 B4 | 실험 1의 2×2 표와 검정 참조 |")
    W("| 검증 상태 보존(A2) | 해당 없음 | 주입이 한 턴에 한 번이라 직전 추출값 기준과 검증 상태 기준이 같음 |")
    W("| 강화 자동 수락(A3) | 해당 없음 | 주입 후보가 모두 완화라 강화 정책이 개입하지 않음 |")
    out = os.path.join(a.fu, "exp3")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "EXP3_COMPONENTS.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(out, "exp3_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, indent=1, default=float)
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
