"""Offline: diff two read_people.py outputs. Usage: diff_people.py OLD.json NEW.json"""
import json
import sys

old, new = (json.load(open(p))["people"] for p in sys.argv[1:3])


def view(f):
    return (f["type"], f["date"], f["place"], f["desc"], f["value"], (f.get("with") or {}).get("pid"),
            tuple(sorted(f.get("citation_ids") or [])))


for pid, n in new.items():
    o = old.get(pid)
    if not o:
        continue
    print(f"{pid} {n['name']}")
    of, nf = {f["fact_id"]: f for f in o["facts"]}, {f["fact_id"]: f for f in n["facts"]}
    for fid in of.keys() - nf.keys():
        print("   GONE   ", view(of[fid]))
    for fid in nf.keys() - of.keys():
        print("   NEW    ", fid, view(nf[fid]))
    for fid in of.keys() & nf.keys():
        if view(of[fid]) != view(nf[fid]):
            print("   CHANGED", fid, view(of[fid]), "->", view(nf[fid]))
    for k in ("parents", "spouses", "children", "siblings"):
        a, b = sorted(x["pid"] for x in o[k]), sorted(x["pid"] for x in n[k])
        if a != b:
            print(f"   {k}: {a} -> {b}")
    if [s["citation_id"] for s in o["sources"]] != [s["citation_id"] for s in n["sources"]]:
        print("   sources changed")
