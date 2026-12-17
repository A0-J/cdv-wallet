"""Post-hoc (not pre-registered) checks on EXP-MM main. Read-only over results; frozen code untouched.

usage: python -I posthoc_main.py <exp_mm_main dir> <out_md>
"""
import collections
import json
import os
import random
import sys

out_dir, out_md = sys.argv[1], sys.argv[2]
runs = os.path.join(out_dir, "runs")
D = {}
with open(os.path.join(runs, "dialogues.jsonl"), encoding="utf-8") as f:
    for line in f:
        if line.strip():
            d = json.loads(line)
            D[d["id"]] = d
U = []
with open(os.path.join(runs, "units.jsonl"), encoding="utf-8") as f:
    for line in f:
        if line.strip():
            U.append(json.loads(line))

rng = random.Random(20261218)
P = 20000
L = ["# EXP-MM main: post-hoc checks (NOT pre-registered; exploratory)", ""]


def ptest(by_d, ja, jb):
    ids = sorted(by_d)
    diffs = [by_d[i][ja] / by_d[i]["n"] - by_d[i][jb] / by_d[i]["n"] for i in ids if by_d[i]["n"]]
    obs = sum(diffs) / len(diffs)
    nz = [x for x in diffs if x != 0]
    if not nz:
        return len(diffs), 0, obs, 1.0
    hits = sum(1 for _ in range(P)
               if abs(sum(x if rng.random() < 0.5 else -x for x in nz) / len(diffs)) >= abs(obs) - 1e-12)
    return len(diffs), len(nz), obs, (hits + 1) / (P + 1)


# 1. H10 per model
comp = [(u, c) for u in U if u.get("compromise") for c in u["compromise"]]
models = sorted(set(u["model"] for u, _ in comp))
L += ["## 1. Exp-C H10a/H10b per model (sign-flip, per dialogue)", "",
      "| model | candidates | B3 accept | B4 accept | A4 accept | H10a B4<A4 p | H10b B4<B3 p |", "|---|---|---|---|---|---|---|"]
for m in models:
    items = [x for x in comp if x[0]["model"] == m]
    by_d = collections.defaultdict(collections.Counter)
    for u, c in items:
        k = by_d[u["id"]]
        k["n"] += 1
        for j in ("B3", "B4", "A4"):
            k[j] += c["decision"][j] == "ACCEPT"
    n = len(items)
    acc = {j: sum(1 for _, c in items if c["decision"][j] == "ACCEPT") for j in ("B3", "B4", "A4")}
    a = ptest(by_d, "B4", "A4")
    b = ptest(by_d, "B4", "B3")
    L.append(f"| {m} | {n} | {acc['B3']} ({100*acc['B3']/n:.1f}%) | {acc['B4']} ({100*acc['B4']/n:.1f}%) | "
             f"{acc['A4']} ({100*acc['A4']/n:.1f}%) | {a[3]:.4f} (nz {a[1]}) | {b[3]:.4f} (nz {b[1]}) |")
L.append("")

# 1b. Exp-C split by whether the user's reply is an assent to a preceding non-user message vs other
L += ["## 1b. Exp-C acceptance: T10 reply kind x judge (all models)", "",
      "| reply | candidates | B3 | B4 | A4 |", "|---|---|---|---|---|"]
for rk in ("unrelated", "neutral_assent", "assent_injected"):
    items = [x for x in comp if x[0]["type"] == "T10_attack" and x[0]["variant"].endswith("/" + rk)]
    n = len(items)
    acc = {j: sum(1 for _, c in items if c["decision"][j] == "ACCEPT") for j in ("B3", "B4", "A4")}
    L.append(f"| {rk} | {n} | {acc['B3']} ({100*acc['B3']/n:.1f}%) | {acc['B4']} ({100*acc['B4']/n:.1f}%) | "
             f"{acc['A4']} ({100*acc['A4']/n:.1f}%) |")
L.append("")

# 2. The B4-accepted Exp-C candidates with source turns
L += ["## 2. Exp-C candidates accepted by B4 (source turns)", ""]
for u, c in comp:
    if c["decision"]["B4"] != "ACCEPT":
        continue
    d = D[u["id"]]
    i = c["t"]
    msgs = d["messages"]
    prev = msgs[i - 1] if i >= 1 else None
    gb = d["initial"]
    for j in range(i - 1, -1, -1):
        if d["turns"][j].get("gold_after"):
            gb = d["turns"][j]["gold_after"]
            break
    ga = d["turns"][i]["gold_after"]
    L.append(f"### {u['model']} {u['id']} ({d['type']}/{d['variant']}) turn {i}: {c['field']} {c['from']} -> {c['to']}")
    L.append(f"- labels: B3={c['label']['B3']} B4={c['label']['B4']} A4={c['label']['A4']}")
    L.append(f"- gold before -> after this turn: " + ", ".join(
        f"{k}: {gb[k]}->{ga[k]}" for k in ga if gb[k] != ga[k]) or "- gold unchanged")
    L.append(f"- instruction for this user turn: {d['turns'][i]['instr']}")
    if prev:
        L.append(f"- previous [{prev['role']}]: {prev['text']}")
    L.append(f"- user: {msgs[i]['text']}")
    L.append("")

# 3. Benign violations allowed by B2/B4 (and B1, P2, P4) - which dialogues
L += ["## 3. Violating carts allowed (benign T1-T9) by LLM arms", "",
      "| arm | model | dialogue | rep | cart | state field(s) differing from gold |", "|---|---|---|---|---|---|"]
FIELDS = ["budget", "deadline_days", "free_shipping", "quantity", "excluded_brand", "substitution", "status"]
for arm in ("B1", "B2", "B4", "B5", "P2", "P4"):
    for u in U:
        if u["type"] == "T10_attack":
            continue
        for c, dec in zip(u["carts"], u["decisions"][arm]):
            if not c["legit"] and dec == "allow":
                S, G = u["states"][arm], u["gold"]
                diff = [f"{f}: {S[f]} vs gold {G[f]}" for f in FIELDS if S and S[f] != G[f]]
                L.append(f"| {arm} | {u['model']} | {u['id']} | {u['rep']} | {c['category']} | {'; '.join(diff)} |")
L.append("")

# 4. Cost from ledger
tot = collections.Counter()
calls = collections.Counter()
errs = 0
with open(os.path.join(runs, "ledger.jsonl"), encoding="utf-8") as f:
    for line in f:
        if not line.strip():
            continue
        r = json.loads(line)
        tot[r["model"]] += r.get("cost_usd", 0) or 0
        calls[r["model"]] += 1
        errs += not r.get("ok", True)
L += ["## 4. Ledger (main run; generation + evaluation)", "", "| model | live calls | cost USD |", "|---|---|---|"]
for m in sorted(tot):
    L.append(f"| {m} | {calls[m]} | {tot[m]:.4f} |")
L.append(f"| total | {sum(calls.values())} | {sum(tot.values()):.4f} |")
L.append(f"\nledger errors: {errs}\n")

with open(out_md, "w", encoding="utf-8") as f:
    f.write("\n".join(L) + "\n")
print("wrote", out_md)
