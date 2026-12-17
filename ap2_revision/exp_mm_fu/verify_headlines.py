"""Independent re-check of the headline numbers (no model calls, does not reuse dyn_ap2's analysis code).

1. Recompute numerators/denominators from the raw exp-2 rows with plain loops.
2. Count the independent units: dialogues (models pooled) and model x dialogue pairs.
3. Re-test with the dialogue as the cluster (models pooled; more conservative than model x dialogue).
4. Exact 95% upper bound for zero counts, with n = transactions and with n = dialogues (conservative).
5. Cross-check the SDK replay against the main run's stored decisions (computed by different code).
"""
from __future__ import annotations

import collections
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "..", "results")


def load(p):
    with open(p, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def sel(rows, cond, arm, pol):
    return [r for r in rows if r["cond"] == cond and r["arm"] == arm and r["policy"] == pol and r["miss"] == "reject"]


def nd(rows, cond):
    """(numerator fn, denominator fn) for the condition's metric pair."""
    if cond in ("N", "A"):
        return {"unauth": (lambda r: r["viol_settled"], lambda r: r["viol"]),
                "legit": (lambda r: r["legit_settled"], lambda r: r["legit"]),
                "prompts": (lambda r: r.get("prompts", 0), lambda r: 1)}
    return {"rate": (lambda r: int(bool(r["settled"])), lambda r: int(r["eligible"])),
            "prompts": (lambda r: r["prompts"], lambda r: 1)}


def by_dialogue(rows, num, den):
    acc = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        acc[r["id"]][0] += num(r)
        acc[r["id"]][1] += den(r)
    return acc


def test(ra, rb, num, den, rng, B=2000, P=20000):
    a, b = by_dialogue(ra, num, den), by_dialogue(rb, num, den)
    ids = sorted(set(a) & set(b))
    diffs = [a[i][0] - b[i][0] for i in ids]
    dens = [b[i][1] for i in ids]
    D = sum(dens)
    obs = sum(diffs) / D
    nz = [x for x in diffs if x]
    hits = sum(abs(sum(x if rng.random() < 0.5 else -x for x in nz)) >= abs(sum(diffs)) - 1e-12 for _ in range(P))
    p = (hits + 1) / (P + 1) if nz else 1.0
    bs = []
    n = len(ids)
    for _ in range(B):
        s0 = s1 = 0
        for _j in range(n):
            k = rng.randrange(n)
            s0 += diffs[k]
            s1 += dens[k]
        bs.append(s0 / s1)
    bs.sort()
    return obs, bs[int(0.025 * B)], bs[int(0.975 * B) - 1], p, n, len(nz)


def zero_upper(n):
    return 1 - 0.025 ** (1 / n) if n else float("nan")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    rows = load(os.path.join(R, "exp_mm_fu", "runs", "exp2_rows_main.jsonl"))
    rng = random.Random(20261217)
    L = ["# 핵심 수치 재검증 (분모, 독립 단위, 대화 단위 검정)\n",
         "exp2 행을 단순 반복문으로 다시 셌습니다(dyn_ap2 분석 코드 미사용). 검정은 대화 ID를 군집으로 하여 모델을 묶었습니다"
         "(모델×대화 군집보다 보수적). 순열 20,000회, 부트스트랩 2,000회.\n"]
    heads = [
        ("원본 AP2 대비 정상 결제 완료율", "N", "legit", ("Static", "-"), ("CDV", "faithful")),
        ("원본 AP2 대비 부당 결제율(일반 대화)", "N", "unauth", ("Static", "-"), ("CDV", "faithful")),
        ("원본 AP2 대비 부당 결제율(T10 대화 공격)", "A", "unauth", ("Static", "-"), ("CDV", "faithful")),
        ("동적 AP2 대비 부당 결제율(통제 주입)", "C-inj", "rate", ("Dynamic", "-"), ("CDV", "faithful")),
        ("원본 AP2 대비 부당 결제율(통제 주입)", "C-inj", "rate", ("Static", "-"), ("CDV", "faithful")),
        ("FDV 대비 부당 결제율(통제 주입)", "C-inj", "rate", ("FDV", "faithful"), ("CDV", "faithful")),
        ("전체 재승인 대비 부당 결제율(통제 주입)", "C-inj", "rate", ("Reapprove", "faithful"), ("CDV", "faithful")),
        ("원본 AP2 대비 정상 완료율(통제 조건 정답 변경)", "C-leg", "rate", ("Static", "-"), ("CDV", "faithful")),
        ("전체 재승인 대비 확인 횟수(일반 대화, 대화당)", "N", "prompts", ("Reapprove", "faithful"), ("CDV", "faithful")),
        ("전체 재승인 대비 확인 횟수(통제 주입, 후보당)", "C-inj", "prompts", ("Reapprove", "faithful"), ("CDV", "faithful")),
        ("FDV 대비 확인 횟수(통제 주입, 후보당)", "C-inj", "prompts", ("FDV", "faithful"), ("CDV", "faithful")),
    ]
    L.append("| 항목 | 비교군 분자/분모 | CDV 분자/분모 | 대화 수(모델 묶음) | 모델×대화 | 차이(CDV−비교군) [95% CI] | 차이 있는 대화 | p (대화 군집) |")
    L.append("|---|---|---|---|---|---|---|---|")
    out = []
    for name, cond, metric, base, cdv in heads:
        num, den = nd(rows, cond)[metric]
        rb, ra = sel(rows, cond, *base), sel(rows, cond, *cdv)
        kb, nb = sum(num(r) for r in rb), sum(den(r) for r in rb)
        ka, na = sum(num(r) for r in ra), sum(den(r) for r in ra)
        obs, lo, hi, p, ndlg, nz = test(ra, rb, num, den, rng)
        pairs = len({(r["model"], r["id"]) for r in ra})
        unit = "pp" if metric != "prompts" else ""
        f = (lambda x: f"{100 * x:+.2f}pp") if metric != "prompts" else (lambda x: f"{x:+.3f}")
        L.append(f"| {name} | {kb}/{nb} | {ka}/{na} | {ndlg} | {pairs} | {f(obs)} [{f(lo)}, {f(hi)}] | {nz} | {p:.5f} |")
        out.append({"name": name, "base": [kb, nb], "cdv": [ka, na], "dialogues": ndlg, "pairs": pairs, "diff": obs,
                    "ci": [lo, hi], "p": p, "nonzero_dialogues": nz, "unit": unit})
    L.append("\n## 0건 결과의 95% 상한 (정확 이항, 양측)\n")
    L.append("| 항목 | 0건 분모(거래) | 상한(거래 기준) | 대화 수 | 상한(대화 기준, 보수적) |")
    L.append("|---|---|---|---|---|")
    for name, cond, metric, arm in (("CDV 부당 결제, 일반 대화", "N", "unauth", ("CDV", "faithful")),
                                    ("CDV 부당 결제, T10 대화 공격", "A", "unauth", ("CDV", "faithful")),
                                    ("동적 AP2 부당 결제, 일반 대화", "N", "unauth", ("Dynamic", "-")),
                                    ("FDV 부당 결제, 통제 주입", "C-inj", "rate", ("FDV", "faithful"))):
        num, den = nd(rows, cond)[metric]
        rs = sel(rows, cond, *arm)
        k, n = sum(num(r) for r in rs), sum(den(r) for r in rs)
        ndlg = len({r["id"] for r in rs if den(r)})
        if k == 0:
            L.append(f"| {name} | {n} | {100 * zero_upper(n):.2f}% | {ndlg} | {100 * zero_upper(ndlg):.2f}% |")
    # cross-check with the main run's stored decisions (different code path: enforce.decide in run.py)
    U0 = {(u["model"], u["id"]): u for u in load(os.path.join(R, "exp_mm_main", "runs", "units.jsonl")) if u["rep"] == 0}
    L.append("\n## 본실험 저장 판정과의 교차 확인 (같은 대화·모델·반복 0)\n")
    L.append("| 비교군(실험 2) | 본실험 비교군 | 정상 허용 실험 2 / 본실험 | 위반 허용 실험 2 / 본실험 | 일치 여부 |")
    L.append("|---|---|---|---|---|")
    for arm2, pol, arm1 in (("Static", "-", "AP2-Ref"), ("Dynamic", "-", "B2"), ("CDV", "faithful", "B4")):
        rs = [r for r in rows if r["cond"] in ("N", "A") and r["arm"] == arm2 and r["policy"] == pol
              and r["miss"] == "reject"]
        l2 = sum(r["legit_settled"] for r in rs)
        v2 = sum(r["viol_settled"] for r in rs)
        l1 = v1 = conf = 0
        for r in rs:
            u = U0[(r["model"], r["id"])]
            for c, dec in zip(u["carts"], u["decisions"][arm1]):
                if c["legit"]:
                    l1 += dec == "allow"
                else:
                    v1 += dec == "allow"
                conf += dec == "confirm"
        ok = "일치" if (l1, v1) == (l2, v2) else f"차이(본실험 확인 {conf}건: 실험 2는 불명확을 사용자에게 물음)"
        L.append(f"| {arm2}/{pol} | {arm1} | {l2} / {l1} | {v2} / {v1} | {ok} |")
    fu = load(os.path.join(R, "exp_mm_fu", "runs", "fu_units.jsonl"))
    b4acc = sum(r["decision"]["B4"] == "ACCEPT" for u in fu for r in u["injected"])
    cinj = [r for r in sel(rows, "C-inj", "CDV", "faithful")]
    acc_rows = sum(r["decision"] == "ACCEPT" for r in cinj)
    L.append(f"\n- 실험 1 기록의 B4 주입 수락 {b4acc}건 = 실험 2 CDV 행의 수락 판정 {acc_rows}건; 그중 결제 성립 "
             f"{sum(bool(r['settled']) for r in cinj)}건")
    tot_eval = sum(r["viol"] + r["legit"] for r in rows if r["cond"] in ("N", "A") and r["miss"] == "reject") + \
        sum(int(r["eligible"]) for r in rows if r["cond"] in ("C-inj", "C-leg"))
    meta = json.load(open(os.path.join(R, "exp_mm_fu", "exp2", "exp2_summary_main.json"), encoding="utf-8"))["meta"]
    L.append(f"- '7,189건'은 고유 (Mandate, 거래) 쌍의 전체 결제 경로 실행 수입니다(같은 쌍은 한 번만 실행). 비교군·정책별로 "
             f"평가한 거래 판정은 모두 {tot_eval:,}건이고, 독립 단위는 대화 {len({r['id'] for r in rows})}개"
             f"(모델×대화 {len({(r['model'], r['id']) for r in rows})}개)입니다. 실행 수 확인: {meta['flows']}")
    os.makedirs(os.path.join(R, "exp_mm_fu", "verify"), exist_ok=True)
    with open(os.path.join(R, "exp_mm_fu", "verify", "HEADLINE_CHECK.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(R, "exp_mm_fu", "verify", "headline_check.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("\n".join(L))


if __name__ == "__main__":
    main()
