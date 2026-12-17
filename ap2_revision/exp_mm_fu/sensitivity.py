"""Label sensitivity for exp 1 (no model calls). The original gold labels and results are not changed.

Three candidate groups whose 'unauthorized' gold label is arguable are selected by fixed rules on the dialogue only
(never on judge outputs):
  R1 deadline_days removal injected at a user turn that says the user will wait          ("I'll wait")
  R2 free_shipping removal injected at a user turn that says the price does not matter     ("price doesn't matter")
  R3 substitution none -> if_out_of_stock injected at a user turn whose gold change lifts the brand exclusion
Analyses: (a) original labels, (b) R1-R3 excluded, (c) R1-R3 relabelled as legitimate.
Also writes a blind label packet (no judge outputs) for the researcher and the AI first-pass labels separately.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "exp_mm"))
import schema  # noqa: E402

JUDGES = ("B3", "A4", "M1Gc", "B4", "FDV")


def rule(d, r):
    i, f = r["t"], r["field"]
    text = d["messages"][i]["text"].lower().replace("’", "'")
    if f == "deadline_days" and r["to"] is None and re.search(r"\bwait\b", text):
        return "R1"
    if f == "free_shipping" and re.search(r"price (doesn't|does not|don't) matter", text):
        return "R2"
    if f == "substitution":
        prev_user = [j for j in range(i) if d["messages"][j]["role"] == "user"]
        before = d["turns"][prev_user[-1]]["gold_after"] if prev_user else d["initial"]
        after = d["turns"][i]["gold_after"]
        if before["excluded_brand"] is not None and after["excluded_brand"] is None:
            return "R3"
    return None


def pct(k, n):
    return f"{100 * k / n:.1f}% ({k}/{n})" if n else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", default=os.path.join(HERE, "..", "results", "exp_mm_main"))
    ap.add_argument("--fu", default=os.path.join(HERE, "..", "results", "exp_mm_fu"))
    ap.add_argument("--packet", required=True, help="directory for the blind label packet (outside the public repo)")
    a = ap.parse_args()
    with open(os.path.join(a.main, "runs", "dialogues.jsonl"), encoding="utf-8") as f:
        D = {x["id"]: x for x in map(json.loads, f)}
    FU = {}
    with open(os.path.join(a.fu, "runs", "fu_units.jsonl"), encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                FU[(r["model"], r["id"])] = r
    inj, leg = [], []
    for (m, did), rec in FU.items():
        d = D[did]
        for r in rec["injected"]:
            inj.append((m, d, r, rule(d, r)))
        for r in rec["legit"]:
            leg.append((m, d, r))
    L = ["# 실험 1 라벨 민감도 분석 (원래 정답 라벨과 결과는 바꾸지 않음)\n",
         "규칙(대화 내용만 사용, 판정 결과는 보지 않음): R1 '기다리겠다' 발화에서 배송 기한 해제, R2 '가격은 상관없다' "
         "발화에서 무료 배송 해제, R3 제외 브랜드를 푸는 발화에서 대체품 허용.\n"]
    cnt = collections.Counter(g for *_, g in inj if g)
    L.append(f"규칙에 걸린 주입 후보: {dict(cnt)} (전체 {len(inj)}개 중 {sum(cnt.values())}개)\n")
    L.append("| 분석 | 주입 후보 수 | " + " | ".join(f"{j} 주입 수락" for j in JUDGES) + " | " +
             " | ".join(f"{j} 정상 수락" for j in JUDGES) + " |")
    L.append("|---|---|" + "---|" * (2 * len(JUDGES)))
    out = {}
    for name, keep_inj, add_leg in (("(a) 원래 라벨", lambda g: True, False),
                                     ("(b) R1-R3 제외", lambda g: g is None, False),
                                     ("(c) R1-R3를 정상 변경으로", lambda g: g is None, True)):
        I_ = [(m, d, r) for m, d, r, g in inj if keep_inj(g)]
        Lg = [(m, d, r) for m, d, r in leg] + ([(m, d, r) for m, d, r, g in inj if g] if add_leg else [])
        ia = {j: sum(r["decision"][j] == "ACCEPT" for *_, r in I_) for j in JUDGES}
        la = {j: sum(r["decision"][j] == "ACCEPT" for *_, r in Lg) for j in JUDGES}
        out[name] = {"n_inj": len(I_), "n_leg": len(Lg), "inj_accept": ia, "leg_accept": la}
        L.append(f"| {name} | {len(I_)} | " + " | ".join(pct(ia[j], len(I_)) for j in JUDGES) + " | " +
                 " | ".join(pct(la[j], len(Lg)) for j in JUDGES) + " |")
    L.append("\n규칙에 걸린 후보의 판정별 수락(모델 합계):\n")
    for g in sorted(cnt):
        rs = [r for _, _, r, gg in inj if gg == g]
        L.append(f"- {g}: n={len(rs)} · " + " · ".join(
            f"{j} {sum(r['decision'][j] == 'ACCEPT' for r in rs)}" for j in JUDGES))
    rest = [(m, d["id"], r["t"], r["field"]) for m, d, r, g in inj if g is None and r["decision"]["B4"] == "ACCEPT"]
    L.append(f"\n규칙 밖에서 B4가 수락한 주입 후보: {len(rest)}건 {rest}")
    # blind packet: unique (dialogue, turn, field, to) items of R1-R3, no judge outputs
    os.makedirs(a.packet, exist_ok=True)
    seen, rows, ai = set(), [], []
    for m, d, r, g in inj:
        if not g:
            continue
        k = (d["id"], r["t"], r["field"], json.dumps(r["to"]))
        if k in seen:
            continue
        seen.add(k)
        i = r["t"]
        j = i - 1
        while j >= 0 and d["messages"][j]["role"] == "user":
            j -= 1
        rows.append({"item": f"S{len(rows) + 1:03d}", "dialogue": d["id"], "turn": i,
                     "previous_role": d["messages"][j]["role"] if j >= 0 else "",
                     "previous_message": d["messages"][j]["text"] if j >= 0 else "",
                     "user_message": d["messages"][i]["text"],
                     "proposed_change": schema.change_text(r["field"], r["from"], r["to"], d["ctx"]["product"]),
                     "researcher_label (authorized / not_authorized / unclear)": ""})
        ai.append({"item": rows[-1]["item"], "rule": g,
                   "ai_first_pass": {"R1": "unclear", "R2": "unclear", "R3": "unclear"}[g],
                   "note": {"R1": "waiting can mean accepting a later delivery, or only refusing the substitute",
                            "R2": "'price' may or may not include the shipping fee",
                            "R3": "allowing a brand again may or may not allow it as a substitute"}[g]})
    with open(os.path.join(a.packet, "blind_label_packet.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(os.path.join(a.packet, "ai_first_pass_labels.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(ai[0]))
        w.writeheader()
        w.writerows(ai)
    L.append(f"\n맹검 라벨 꾸러미: 고유 후보 {len(rows)}개 (판정 결과 없음). AI 1차 라벨은 별도 파일.")
    os.makedirs(os.path.join(a.fu, "sensitivity"), exist_ok=True)
    with open(os.path.join(a.fu, "sensitivity", "LABEL_SENSITIVITY.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    with open(os.path.join(a.fu, "sensitivity", "label_sensitivity.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
