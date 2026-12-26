#!/usr/bin/env python3
"""Read-only: check delete-list.csv against keep-list.txt and the three hold files (anc's own reader)."""
import csv
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

P = paths.prune_dir()
keep = anc.read_keep_list(os.path.join(P, "keep-list.txt"))
dl = [r["pid"] for r in csv.DictReader(open(os.path.join(P, "delete-list.csv"), encoding="utf-8"))]
holds = set()
for f in paths.hold_files():
    holds |= anc.read_keep_list(os.path.join(P, f))
protected = paths.read_pid_list(os.path.join(P, "protected-line.txt"))  # optional extra protected line
stray = [l for l in open(os.path.join(P, "keep-list.txt"), encoding="utf-8")
         if l.strip() and not l.startswith("#") and not re.fullmatch(r"[0-9]+", l.strip())]
print(f"keep {len(keep)}, delete {len(dl)} ({len(set(dl))} unique), holds {len(holds)}")
print(f"delete & keep {len(set(dl) & keep)}, delete & holds {len(set(dl) & holds)}, "
      f"holds not in keep {len(holds - keep)}, protected line on delete {sorted(set(dl) & protected)}, "
      f"stray keep lines {len(stray)}")
