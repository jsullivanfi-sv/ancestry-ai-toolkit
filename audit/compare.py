"""Offline: compare each verified:false entry with a live read (read_people.py output).

Usage: compare.py LIVE.json
For each entry: the intended fact (from the request) found live or not; the live facts of
that type; and every fact of the nearest earlier full snapshot in the log that is gone or
changed now, with the later log entries on that person that could explain it.
"""
import json
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
rows = [json.loads(l) for l in open(paths.changes_file())]
live = json.load(open(sys.argv[1]))["people"]


def place(loc):
    return loc.get("placeName") if isinstance(loc, dict) else loc


def snapshot_facts(r, pid):
    for side in ("after", "before"):
        o = r.get(side)
        if isinstance(o, dict):
            if isinstance(o.get("facts"), list):
                return o["facts"]
            if isinstance(o.get(pid), dict) and isinstance(o[pid].get("facts"), list):
                return o[pid]["facts"]
    return None


def nearest_snapshot(i, pid):
    for j in range(i - 1, -1, -1):
        if rows[j]["pid"] == pid:
            fs = snapshot_facts(rows[j], pid)
            if fs:
                return j, fs
    return None, None


def key(f):
    return (f.get("type"), f.get("date"), f.get("place"), f.get("desc"), f.get("value"))


for i, r in enumerate(rows):
    if r.get("verified") is not False:
        continue
    pid = r["pid"]
    p = live.get(pid) or {}
    print(f"=== [{i}] {r['ts']} {pid} {r['name']} {r['op']} {r.get('fact_type') or ''}")
    print("   problems:", r.get("problems"))
    if r["op"] == "set-fact":
        q = r["request"]
        hits = [f for f in p["facts"] if (f["type"] or "").lower() == r["fact_type"].lower()]
        for f in hits:
            mark = "INTENDED" if (f["date"] or "") == q["date"] and (f["place"] or "") == (place(q["location"]) or "") \
                and (f["desc"] or "") == q["description"] and (not q.get("spouseId") or (f.get("with") or {}).get("pid") == q["spouseId"]) else ""
            print(f"   live {f['type']} {f['fact_id']} {f['date']} | {f['place']} | {(f['desc'] or '')[:50]} | with={(f.get('with') or {}).get('name')} cites={len(f['citation_ids'])} {mark}")
        sp = q.get("spouseId")
        if sp and sp in live:
            sh = [f for f in live[sp]["facts"] if f["type"] == "Marriage"]
            print(f"   spouse {live[sp]['name']} marriages:", [(f['fact_id'], f['date'], (f.get('with') or {}).get('name')) for f in sh])
    j, snap = nearest_snapshot(i, pid)
    if snap is None:
        print("   no earlier full snapshot in the log")
        continue
    now = {f["fact_id"]: f for f in p.get("facts", [])}
    print(f"   snapshot from [{j}] {rows[j]['op']} ({len(snap)} facts) vs live ({len(now)} facts)")
    for f in snap:
        g = now.get(f["fact_id"])
        if not g:
            print(f"     GONE   {f['type']} {f['fact_id']} {f.get('date')} | {f.get('place')} | {(f.get('desc') or '')[:50]}")
        elif key(g) != key(f):
            print(f"     CHANGED {f['type']} {f['fact_id']} {key(f)[1:]} -> {key(g)[1:]}")
    snap_ids = {f["fact_id"] for f in snap}
    for fid, g in now.items():
        if fid not in snap_ids:
            print(f"     NEW    {g['type']} {fid} {g['date']} | {g['place']} | {(g['desc'] or '')[:40]}")
    later = [(k, rows[k]["op"], rows[k].get("fact_type"), rows[k].get("fact_id"))
             for k in range(j + 1, len(rows)) if rows[k]["pid"] == pid and not rows[k]["op"].endswith("snapshot")]
    print("   later log entries on this person:", later)
