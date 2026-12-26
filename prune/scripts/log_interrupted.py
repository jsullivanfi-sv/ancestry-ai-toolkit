#!/usr/bin/env python3
"""Checkpoint a delete that was interrupted after its request went out (snapshot logged, no result line).

Usage: python3 -I log_interrupted.py <pid>   (only if the person page now returns 404)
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
import delete_loop  # noqa: E402

pid = sys.argv[1]
snap = [json.loads(l) for l in open(anc.CHANGES, encoding="utf-8")
        if l.strip() and f'"{pid}"' in l and '"delete-person:snapshot"' in l]
results = [l for l in open(anc.CHANGES, encoding="utf-8") if f'"pid": "{pid}"' in l and '"op": "delete-person",' in l]
if not snap or results or pid in delete_loop.done_pids():
    sys.exit(f"{pid}: no snapshot, or already has a result/progress line; nothing written")
with anc.Ancestry() as a:
    gone = anc.person_gone(a, pid)
if not gone:
    sys.exit(f"{pid}: person still reads; nothing written")
delete_loop.log({"pid": pid, "name": snap[-1]["name"], "status": "deleted-unverified",
                 "detail": "run stopped by the 600 s command limit after the removePerson request was let "
                           "through; person page now 404; relatives not re-checked"})
print(pid, snap[-1]["name"], "logged deleted-unverified")
