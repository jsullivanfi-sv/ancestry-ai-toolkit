#!/usr/bin/env python3
"""Read-only: compare one former relative's live page with the delete-person snapshot.

Usage: python3 -I diff_relative.py <deleted pid> <relative pid>
Prints the sources and facts that differ (snapshot only / live only).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

dpid, rpid = sys.argv[1], sys.argv[2]
snap = None
for line in open(anc.CHANGES, encoding="utf-8"):
    if line.strip():
        x = json.loads(line)
        if x.get("op") == "delete-person:snapshot" and str(x["pid"]) == dpid:
            snap = x
before = snap["before"]["relatives"][rpid]
with anc.Ancestry() as a:
    now = anc._rel_snap(anc._person_light(a, rpid))
key = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False)
for part in ("sources", "facts"):
    b, n = {key(v) for v in before[part]}, {key(v) for v in now[part]}
    print(f"{part}: snapshot {len(before[part])}, live {len(now[part])}")
    for v in sorted(b - n):
        print("   snapshot only:", v[:400])
    for v in sorted(n - b):
        print("   live only:    ", v[:400])
