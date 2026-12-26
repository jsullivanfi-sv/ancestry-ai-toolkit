#!/usr/bin/env python3
"""Read-only: before/after counts from two GEDCOM exports (.zip or .ged), checked against the prune lists.

Usage: python3 -I ged_counts.py <before.zip|.ged> <after.zip|.ged>
Counts INDI / FAM / SOUR records. Then: phase 2 deleted pids still in the after file, keep-list pids
missing from it, and people in after but not in before.
"""
import collections
import json
import os
import re
import sys
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
P = paths.prune_dir()


def text(path):
    if path.endswith(".zip"):
        with zipfile.ZipFile(path) as z:
            name = next(n for n in z.namelist() if n.lower().endswith(".ged"))
            return z.read(name).decode("utf-8-sig", "replace")
    return open(path, encoding="utf-8-sig", errors="replace").read()


def counts(t):
    recs = collections.Counter(m.group(2) for m in re.finditer(r"(?m)^0 @([^@]+)@ (\w+)", t))
    people = set(re.findall(r"(?m)^0 @I(\d+)@ INDI", t))
    return recs, people


b_recs, b_people = counts(text(sys.argv[1]))
a_recs, a_people = counts(text(sys.argv[2]))
for k in ("INDI", "FAM", "SOUR"):
    print(f"{k}: before {b_recs[k]}, after {a_recs[k]}, change {a_recs[k] - b_recs[k]}")
latest = {}
for l in open(os.path.join(P, "phase2-progress.jsonl"), encoding="utf-8"):
    if l.strip():
        o = json.loads(l)
        latest[o["pid"]] = o["status"]
gone = {p for p, s in latest.items() if s in ("deleted", "deleted-unverified", "gone-already")}
keep = {l.strip() for l in open(os.path.join(P, "keep-list.txt"), encoding="utf-8") if l.strip().isdigit()}
print("phase 2 deleted:", len(gone), "| in before file:", len(gone & b_people),
      "| still in after file:", sorted(gone & a_people))
print("people removed between the files:", len(b_people - a_people),
      "| removed but not phase 2 deleted:", sorted((b_people - a_people) - gone))
print("in after but not in before:", sorted(a_people - b_people))
print("keep list:", len(keep), "| in before:", len(keep & b_people), "| missing from after:",
      sorted((keep & b_people) - a_people))
