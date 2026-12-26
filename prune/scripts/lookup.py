#!/usr/bin/env python3
"""Read-only: where each pid stands (classified row, delete list, keep list, holds, progress, snapshots).

Usage: python3 -I lookup.py <pid> [<pid> ...] [--live]   (--live re-reads each pid and the home person (ANC_ROOT_PID) as a control)
"""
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
pids = [a for a in sys.argv[1:] if not a.startswith("--")]
rows = {r["pid"]: r for r in csv.DictReader(open(os.path.join(P, "people-classified.csv"), encoding="utf-8"))}
dl = {r["pid"]: r for r in csv.DictReader(open(os.path.join(P, "delete-list.csv"), encoding="utf-8"))}
keep = anc.read_keep_list(os.path.join(P, "keep-list.txt"))
holds = {os.path.basename(f): anc.read_keep_list(f) for f in paths.hold_files()}
prog = {}
for l in open(os.path.join(P, "phase2-progress.jsonl"), encoding="utf-8"):
    if l.strip():
        o = json.loads(l)
        prog.setdefault(o["pid"], []).append(o["status"])
mentions = {}
for l in open(anc.CHANGES, encoding="utf-8"):
    if not l.strip():
        continue
    x = json.loads(l)
    for p in pids:
        if p in l and x.get("pid") != p:
            mentions.setdefault(p, []).append(f"{x.get('op')} on {x.get('pid')} {x.get('name')} {x.get('ts')}")
for p in pids:
    r = rows.get(p, {})
    print(p, r.get("name"), r.get("birth"), r.get("class"), "conn", r.get("connected"), r.get("relationship"),
          "| delete-list", p in dl, "| keep", p in keep, [f for f, s in holds.items() if p in s],
          "| progress", prog.get(p))
    for m in mentions.get(p, [])[-4:]:
        print("     in log:", m)
if "--live" in sys.argv:
    with anc.Ancestry() as a:
        for p in ([paths.root_pid(required=False)] if paths.root_pid(required=False) else []) + pids:
            try:
                x = a.person(p, with_hints=False)
                print("LIVE", p, "reads:", x["name"])
            except anc.SessionExpired:
                raise
            except anc.AncError as e:
                print("LIVE", p, "fails:", str(e)[:60])
