#!/usr/bin/env python3
"""Read-only: confirm that people logged deleted/gone since a timestamp now return HTTP 404.

Usage: python3 -I verify_gone.py <since ISO ts>
Written after the person_gone fix (2026-11-01): before it, any read error (also a transient HTTP 500)
counted as "gone", so a delete could pass verification while the person still existed.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
sys.path.insert(0, paths.PRUNE_SCRIPTS_DIR)
import anc  # noqa: E402
import delete_loop as dl  # noqa: E402

since = sys.argv[1]
pids = {}
for line in open(dl.PROGRESS, encoding="utf-8"):
    if line.strip():
        o = json.loads(line)
        if o["ts"] >= since and o.get("status") in ("deleted", "deleted-unverified", "gone-already"):
            pids[o["pid"]] = o["name"]
bad = []
with anc.Ancestry() as a:
    for pid, name in pids.items():
        try:
            gone = anc.person_gone(a, pid)
        except anc.SessionExpired:
            raise
        except anc.AncError as e:
            gone = None
            print(pid, name, "UNKNOWN:", str(e)[:120], flush=True)
        if gone is False:
            print(pid, name, "STILL EXISTS", flush=True)
        if not gone:
            bad.append(pid)
print(f"{len(pids)} checked, {len(pids) - len(bad)} return 404, not confirmed: {bad}")
