#!/usr/bin/env python3
"""Read-only: for each pid given, print the delete-person log line's relatives before/after (changes.jsonl)."""
import json
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
CHANGES = paths.changes_file()
want = set(sys.argv[1:])
for line in open(CHANGES, encoding="utf-8"):
    if not line.strip():
        continue
    x = json.loads(line)
    if x.get("op") != "delete-person" or x.get("pid") not in want:
        continue
    print("==", x["pid"], x["name"], x["ts"], "verified", x["verified"])
    print("   deleted person family:", x["before"]["family"])
    for rp, fam in x["before"]["relatives"].items():
        aft = (x["after"]["relatives"] or {}).get(rp)
        print("  ", rp, "before", fam)
        print("  ", " " * len(rp), "after ", aft)
