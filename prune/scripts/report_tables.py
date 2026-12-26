"""Markdown tables for PHASE1-REPORT.md from people-classified.csv. Usage: report_tables.py <csv> <out.md> [seed]"""
import csv
import random
import sys
from collections import Counter, defaultdict

rows = list(csv.DictReader(open(sys.argv[1], encoding="utf-8")))
sys.stdout = open(sys.argv[2], "w", encoding="utf-8")
seed = int(sys.argv[3]) if len(sys.argv) > 3 else 20261102
CLASSES = ["close-family", "living-or-post-1925", "family-story", "proven", "very likely", "unproven"]

c = Counter((r["class"], r["connected"]) for r in rows)
print("| class | connected to the home person | floating | total |\n|---|---|---|---|")
for k in CLASSES:
    print(f"| {k} | {c[(k, 'yes')]} | {c[(k, 'no')]} | {c[(k, 'yes')] + c[(k, 'no')]} |")
ty, tn = sum(v for (k, s), v in c.items() if s == "yes"), sum(v for (k, s), v in c.items() if s == "no")
print(f"| **total** | **{ty}** | **{tn}** | **{ty + tn}** |\n")
chk = [r for r in rows if "check" in r["flags"].split(";")]
br = [r for r in rows if "bridge" in r["flags"].split(";")]
up = [r for r in rows if r["class"] == "unproven" and "bridge" not in r["flags"]]
print(f"check: {len(chk)} (connected {sum(r['connected'] == 'yes' for r in chk)}); "
      f"bridge: {len(br)} (connected {sum(r['connected'] == 'yes' for r in br)}); "
      f"unproven, not bridge (phase 2 candidates): {len(up)} (connected {sum(r['connected'] == 'yes' for r in up)})\n")

print("### Bridges\n\n| pid | name | born | connected | relationship | joins |\n|---|---|---|---|---|---|")
for r in sorted(br, key=lambda r: (r["connected"] != "yes", r["bridge_between"], r["birth"])):
    print(f"| {r['pid']} | {r['name']} | {r['birth']} | {r['connected']} | {r['relationship']} | {r['bridge_between']} |")

groups = defaultdict(list)
for r in chk:
    key = r["reason"].split(":")[0]
    groups[key].append(r)
print("\n### Check list, by reason\n")
for key, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
    print(f"**{key}** ({len(rs)})\n\n| pid | name | born | connected | relationship | detail |\n|---|---|---|---|---|---|")
    for r in sorted(rs, key=lambda r: (r["connected"] != "yes", r["name"])):
        detail = r["reason"].split(":", 1)[1].strip() if ":" in r["reason"] else ""
        print(f"| {r['pid']} | {r['name']} | {r['birth']} | {r['connected']} | {r['relationship']} | "
              f"{detail[:140].replace('|', '/')} |")
    print()

print("### 15 random unproven people (seed %d)\n" % seed)
print("| pid | name | born | died | connected | relationship | why unproven |\n|---|---|---|---|---|---|---|")
for r in random.Random(seed).sample(up, 15):
    print(f"| {r['pid']} | {r['name']} | {r['birth']} | {r['death']} | {r['connected']} | {r['relationship']} | "
          f"{r['reason'][:140].replace('|', '/')} |")
