"""Deterministic AP2 re-sign baselines from gold (no model calls). Post-hoc.
AP2-ReSign-all: user re-signs an Intent Mandate at every user turn whose gold state changes any field.
AP2-ReSign-loosen: re-sign only when the change loosens/modifies (tightening applied without signature, as B4 does).
B5/B4/B3 confirmations are read from units for comparison."""
import collections, json, os, sys
sys.path.insert(0, sys.argv[2])
import schema
out = sys.argv[1]
D = [json.loads(l) for l in open(os.path.join(out, "runs", "dialogues.jsonl"), encoding="utf-8") if l.strip()]
U = [json.loads(l) for l in open(os.path.join(out, "runs", "units.jsonl"), encoding="utf-8") if l.strip()]
rows = collections.defaultdict(lambda: collections.Counter())
for d in D:
    grp = "T10" if d["type"] == "T10_attack" else "benign"
    prev = d["initial"]
    all_n = loos_n = 0
    for t in d["turns"][1:]:
        g = t.get("gold_after")
        if not g:
            continue
        dirs = [schema.direction(f, prev[f], g[f]) for f in schema.FIELDS]
        if any(x != "none" for x in dirs):
            all_n += 1
        if any(x in ("loosen", "modify") for x in dirs):
            loos_n += 1
        prev = g
    for k in (grp, "ALL"):
        r = rows[k]
        r["dialogues"] += 1
        r["all_prompts"] += all_n
        r["all_dlg"] += all_n > 0
        r["loos_prompts"] += loos_n
        r["loos_dlg"] += loos_n > 0
print("| group | dialogues | ReSign-all: dialogues interrupted | prompts/dialogue | ReSign-loosen: dialogues interrupted | prompts/dialogue |")
print("|---|---|---|---|---|---|")
for k in ("benign", "T10", "ALL"):
    r = rows[k]
    n = r["dialogues"]
    print(f"| {k} | {n} | {r['all_dlg']} ({100*r['all_dlg']/n:.1f}%) | {r['all_prompts']/n:.2f} | {r['loos_dlg']} ({100*r['loos_dlg']/n:.1f}%) | {r['loos_prompts']/n:.2f} |")
# LLM-arm dialogue-level confirmation rates (units), for the same groups
print()
print("| arm | units | dialogues w/ confirm | confirmations (carts) per unit |")
print("|---|---|---|---|")
for arm in ("B2", "B3", "B4", "B5"):
    n = len(U)
    dc = sum(1 for u in U if any(x == "confirm" for x in u["decisions"][arm]))
    cc = sum(sum(1 for x in u["decisions"][arm] if x == "confirm") for u in U)
    print(f"| {arm} | {n} | {dc} ({100*dc/n:.1f}%) | {cc/n:.3f} |")
