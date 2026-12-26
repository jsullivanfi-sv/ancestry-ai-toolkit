#!/usr/bin/env python3
"""Read-only audit of phase 2 deletes in changes.jsonl since a timestamp.

Usage: python3 -I audit_run.py <since ISO ts> [--live]
Prints: snapshots with no delete-person result line (an interrupted delete), unreadable relatives,
and for every unverified delete whether all its problems are the expected sibling pattern.
--live re-reads every unreadable relative now (and each interrupted pid) through the toolkit.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

since = sys.argv[1]
snaps, results = {}, {}
for line in open(anc.CHANGES, encoding="utf-8"):
    if not line.strip():
        continue
    x = json.loads(line)
    if (x.get("ts") or "") < since:
        continue
    if x.get("op") == "delete-person:snapshot":
        snaps[x["pid"]] = x
    elif x.get("op") == "delete-person":
        results[x["pid"]] = x

interrupted = [p for p in snaps if p not in results]
print(f"since {since}: {len(snaps)} snapshots, {len(results)} results, interrupted {interrupted}")
unreadable = {}
for pid, r in results.items():
    if r["verified"]:
        continue
    kids = set(r["before"]["family"]["children"])
    rel = snaps[pid]["before"]["relatives"] if pid in snaps else {}
    other = []
    for prob in r["problems"]:
        m = re.match(r"relative (.*) can no longer be read", prob)
        if m:
            for rp, s in rel.items():
                if s["name"] == m.group(1):
                    unreadable[rp] = (s["name"], pid, r["name"])
            other.append(prob)
            continue
        m = re.match(r"(.*): siblings changed beyond the deletion: (\[.*\]) -> (\[.*\])", prob)
        if m:
            b, a = set(eval(m.group(2))), set(eval(m.group(3)))  # lists of pid strings written by anc
            who = next((rp for rp, s in rel.items() if s["name"] == m.group(1)), None)
            if who in kids and a <= b and (b - a) <= kids:
                continue
        other.append(prob)
    print(f"{pid} {r['name']}: {'only the expected sibling pattern' if not other else 'OTHER: ' + '; '.join(other)}")

print("unreadable relatives:", {k: v[0] for k, v in unreadable.items()})
if "--live" in sys.argv:
    with anc.Ancestry() as a:
        for rp in list(unreadable) + interrupted:
            try:
                p = a.person(rp, with_hints=False)
                print("LIVE", rp, "reads:", p["name"], {k: len(p[k]) for k in ("parents", "spouses", "children")})
            except anc.SessionExpired:
                raise
            except anc.AncError as e:
                print("LIVE", rp, "fails:", str(e)[:200], "| gone:", anc.person_gone(a, rp))
