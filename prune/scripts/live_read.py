"""Live read of notes, living flag and sources for the people a classification marks unproven.

Usage: python3 live_read.py <people-classified.csv> <live.jsonl> [--all-classes]
Appends one JSON line per person to live.jsonl and skips pids already there, so it can be
re-run after an interruption. Read only. About 2 requests per person (person page + stickies).
"""
import csv
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

src, out = sys.argv[1], sys.argv[2]
everyone = "--all-classes" in sys.argv
rows = [r for r in csv.DictReader(open(src, encoding="utf-8")) if everyone or r["class"] == "unproven"]
done = set()
if os.path.exists(out):
    done = {json.loads(l)["pid"] for l in open(out, encoding="utf-8") if l.strip()}
todo = [r for r in rows if r["pid"] not in done]
print(f"{len(rows)} selected, {len(done)} already read, {len(todo)} to read", flush=True)

t0 = time.time()
with anc.Ancestry() as a:
    for i, r in enumerate(todo, 1):
        pid = r["pid"]
        try:
            p = a.person(pid, with_hints=False)
            o = {"pid": pid, "name": p["name"], "living": p["living"],
                 "legacy_note": p["notes"]["legacy_note"], "stickies": p["notes"]["stickies"],
                 "sources": [{"title": s["title"], "kind": s["kind"], "collection_id": s["collection_id"],
                              "record_id": s["record_id"]} for s in p["sources"]],
                 "facts": len(p["facts"]), "media_count": p["media_count"],
                 "family": anc.family_view(p)}
        except anc.SessionExpired:
            raise
        except anc.AncError as e:
            o = {"pid": pid, "name": r["name"], "error": str(e)[:300]}
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(o, ensure_ascii=False) + "\n")
        if i % 50 == 0:
            print(f"{i}/{len(todo)} in {int(time.time() - t0)}s", flush=True)
print("done", flush=True)
