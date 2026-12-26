#!/usr/bin/env python3
"""Recheck the former relatives of deleted people, from the delete-person snapshots in changes.jsonl.

Usage: python3 -I recheck_relatives.py [--write] [--wait 120] [--tries 3] <pid> [<pid> ...]
       python3 -I recheck_relatives.py --write --pending     every progress line with a "recheck" list,
                                                             or deleted-unverified with no result line

Addendum 2: a relative whose page fails with HTTP 5xx is read again after --wait seconds, up to --tries
more times. Each readable relative is compared with its snapshot: family lists may lose only the deleted
person and people this run deleted since (siblings may also go when a shared parent was deleted); facts
(other than ones shared with a deleted person) and sources must be unchanged.
--write appends a "deleted" progress line (status of record: the latest line per pid) when every relative
passes. Exit 4 if a KEPT relative still fails after the retries.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
sys.path.insert(0, paths.PRUNE_SCRIPTS_DIR)
import anc  # noqa: E402
import delete_loop as dl  # noqa: E402

args = sys.argv[1:]
write = "--write" in args
wait = int(args[args.index("--wait") + 1]) if "--wait" in args else 120
tries = int(args[args.index("--tries") + 1]) if "--tries" in args else 3
skip = {args.index(o) + 1 for o in ("--wait", "--tries") if o in args}
pids = [x for i, x in enumerate(args) if not x.startswith("--") and i not in skip]

snaps, results = {}, set()
for line in open(anc.CHANGES, encoding="utf-8"):
    if line.strip():
        x = json.loads(line)
        if x.get("op") == "delete-person:snapshot":
            snaps[str(x["pid"])] = x
        elif x.get("op") == "delete-person":
            results.add(str(x["pid"]))
latest = {}
for line in open(dl.PROGRESS, encoding="utf-8"):
    if line.strip():
        o = json.loads(line)
        latest[o["pid"]] = o
deleted = set(snaps)  # everyone whose removePerson request was let through
if "--pending" in args:
    pids += [p for p, o in latest.items() if o.get("status") == "deleted-unverified"
             and (o.get("recheck") or p not in results) and p not in pids]
keep = anc.read_keep_list(dl.KEEP)


def compare(pid, snap, now):
    """Problems and notes for one relative, allowing for everything the run deleted."""
    probs, notes = [], []
    gone = deleted | {pid}
    lost_parent = bool(set(snap["family"]["parents"]) & gone)
    for k in ("parents", "spouses", "children", "siblings"):
        b = set(snap["family"][k]) - {"0", pid}
        a = set(now["family"][k]) - {"0"}
        if a - b:
            probs.append(f"{k} gained {sorted(a - b)}")
        lost = b - a
        bad = lost - gone if not (k == "siblings" and lost_parent) else set()
        if bad:
            probs.append(f"{k} lost {sorted(bad)}, not deleted by this run")
        elif lost:
            notes.append(f"{k} lost {sorted(lost)} (deleted, or a deleted shared parent)")
    shared = lambda f: f.get("with") in gone
    if [f for f in snap["facts"] if not shared(f)] != [f for f in now["facts"] if not shared(f)]:
        probs.append("facts changed")
    # a citation may drop facts shared with a deleted person (they went too), as in anc.relative_check
    gone_ids = {f["fact_id"] for f in snap["facts"] if shared(f)} - {f["fact_id"] for f in now["facts"]}
    strip = lambda s: {**s, "fact_ids": [x for x in s.get("fact_ids") or [] if x not in gone_ids]}
    now_cits = {s.get("citation_id") for s in now["sources"]}
    b_src = [strip(s) for s in snap["sources"]
             if not (s.get("fact_ids") and not strip(s)["fact_ids"] and s.get("citation_id") not in now_cits)]
    if b_src != [strip(s) for s in now["sources"]]:
        probs.append("sources changed")
    elif snap["sources"] != now["sources"]:
        notes.append(f"citations no longer list the shared fact(s) {sorted(gone_ids)}")
    return probs, notes


def read(a, rp):
    """(snapshot, None) or (None, error text); error text starts with 'HTTP 5' for a server error."""
    try:
        return anc._rel_snap(anc._person_light(a, rp)), None
    except anc.SessionExpired:
        raise
    except anc.AncError as e:
        msg = str(e)
        if "HTTP 5" in msg:
            return None, msg[:160]
        try:
            return None, ("gone (404)" if anc.person_gone(a, rp) else msg[:160])
        except anc.SessionExpired:
            raise
        except anc.AncError as e2:
            return None, str(e2)[:160]


code = 0
with anc.Ancestry() as a:
    for pid in pids:
        if pid not in snaps:
            print(f"{pid}: no delete-person snapshot, skipped")
            continue
        s = snaps[pid]
        rels = s["before"]["relatives"]
        try:
            still = not anc.person_gone(a, pid)
        except anc.SessionExpired:
            raise
        except anc.AncError as e:
            print(f"{pid} {s['name']}: {e}; not rechecked")
            code = max(code, 2)
            continue
        if still:
            print(f"{pid} {s['name']}: PERSON STILL EXISTS")
            code = max(code, 2)
            continue
        out, errs = {}, {}
        for rp in rels:
            if rp in deleted:
                out[rp] = ([], ["deleted by this run"])
                continue
            now, err = read(a, rp)
            if now:
                out[rp] = compare(pid, rels[rp], now)
            else:
                errs[rp] = err
        for n in range(1, tries + 1):
            retry = [rp for rp, e in errs.items() if e.startswith("HTTP 5")]
            if not retry:
                break
            print(f"{pid}: HTTP 5xx on {retry}, retry {n}/{tries} in {wait}s", flush=True)
            time.sleep(wait)
            for rp in retry:
                now, err = read(a, rp)
                if now:
                    del errs[rp]
                    out[rp] = compare(pid, rels[rp], now)
                else:
                    errs[rp] = err
        probs = [f"{rels[rp]['name']} ({rp}): {p}" for rp, (ps, _) in out.items() for p in ps]
        probs += [f"{rels[rp]['name']} ({rp}): unreadable: {e}" for rp, e in errs.items()]
        notes = [f"{rels[rp]['name']} ({rp}): {x}" for rp, (_, ns) in out.items() for x in ns]
        ok = not probs
        print(f"{pid} {s['name']}: {'VERIFIED' if ok else 'PROBLEMS'} ({len(rels)} relatives)")
        for x in probs:
            print("   problem:", x)
        for x in notes:
            print("   note:", x)
        kept_bad = sorted(rp for rp in errs if rp in keep)
        if kept_bad:
            print(f"STOP kept relative(s) still unreadable: {kept_bad}")
            code = 4
        elif not ok:
            code = max(code, 2)
        if write and ok:
            dl.log({"pid": pid, "name": s["name"], "status": "deleted", "connected": latest.get(pid, {}).get("connected"),
                    "detail": f"rechecked live: all {len(rels)} relatives pass", "notes": notes})
sys.exit(code)
