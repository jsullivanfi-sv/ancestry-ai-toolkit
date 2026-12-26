#!/usr/bin/env python3
"""Read-only: phase 2 outcome counts from phase2-progress.jsonl (latest line per pid) and changes.jsonl.

Usage: python3 -I tally.py [<since ISO ts>]     with a ts, also counts progress lines and deletes since then
"""
import collections
import csv
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

P = paths.prune_dir()
since = sys.argv[1] if len(sys.argv) > 1 else None
dl = {r["pid"]: r for r in csv.DictReader(open(os.path.join(P, "delete-list.csv"), encoding="utf-8"))}
latest, first_final = {}, {}
for l in open(os.path.join(P, "phase2-progress.jsonl"), encoding="utf-8"):
    if l.strip():
        o = json.loads(l)
        if o["status"] in ("bridge-noted", "bridge-note-failed"):
            continue
        latest[o["pid"]] = o
        if o["status"] in ("deleted", "deleted-unverified", "gone-already") and o["pid"] not in first_final:
            first_final[o["pid"]] = o["ts"]
deleted = {x.get("pid") for x in map(json.loads, filter(str.strip, open(anc.CHANGES, encoding="utf-8")))
           if x.get("op") == "delete-person"}
print("latest status, all phase 2 pids:", dict(collections.Counter(o["status"] for o in latest.values())))
print("latest status, current delete list:", dict(collections.Counter(
    latest[p]["status"] if p in latest else "not reached" for p in dl)))
print("delete-person results in changes.jsonl (phase 1 tests included):", len(deleted))
gone = [p for p, o in latest.items() if o["status"] in ("deleted", "deleted-unverified", "gone-already")]
print("phase 2 people gone:", len(gone), "| floating", sum(1 for p in gone if latest[p].get("connected") == "no"),
      "| connected", sum(1 for p in gone if latest[p].get("connected") == "yes"),
      "| unknown", sum(1 for p in gone if latest[p].get("connected") not in ("yes", "no")))
print("not gone, by status:", {p: (latest[p]["name"], latest[p]["status"]) for p in latest if p not in gone})
if since:
    s = [p for p, t in first_final.items() if t >= since]
    print(f"first logged gone since {since}:", len(s))
