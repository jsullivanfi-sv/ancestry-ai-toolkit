#!/usr/bin/env python3
"""Build the phase 2 delete list from people-classified.csv using the prune decisions.

Usage: python3 -I build_delete_list.py            (writes prune/delete-list.csv, bridges-kept.csv,
                                                    reclass.csv, held.csv and appends to keep-list.txt)
       python3 -I build_delete_list.py --dry      (prints counts only, writes nothing)

General rules:
1. Born before 1700, kept only on Find A Grave index entries or published peerages/genealogies:
   re-classed unproven. Born before 1200 with a royal/noble/Viking title: never proven by compiled sources.
2. Bridges born before 1880 are deleted like other unproven people.
3. Anyone in a prune/hold-*.txt file is never deleted.
Skip rule: if deleting unproven people would cut a kept person born 1200 or later (or with no
birth year) off from the home person, the fewest unproven people that reconnect them are kept as bridges.
Pre-1200 titled people are deleted regardless.

Additional rules:
- keep-list.txt is the protected list; nobody on a prune/hold-*.txt file is deleted.
  Decision 1 re-classes and the old bridges come off it unless they are on a hold file.
- Optional prune/decisions.json can re-class named people as unproven and protect a line
  (see prune/decisions.example.json). Without it, only the general rules apply.
"""
import csv
import json
import os
import re
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.AUDIT_DIR)
import ged_audit as g  # noqa: E402

GED = os.environ.get("PRUNE_GEDCOM") or os.path.join(ROOT, "tree.ged")  # GEDCOM export taken before the prune
CSV_IN = os.path.join(ROOT, "prune/people-classified.csv")
KEEP = os.path.join(ROOT, "prune/keep-list.txt")
OUT = paths.prune_dir()
JOHN = paths.root_pid(required=False)  # home person; checked in main()
TEST_DELETED = set()  # pids already gone before this run, if any (list them in decisions.json "already_gone")
HOLDS = paths.hold_files()
PROGRESS = os.path.join(ROOT, "prune/phase2-progress.jsonl")
GONE = ("deleted", "deleted-unverified", "gone-already")
OLD_BRIDGES = os.path.join(ROOT, "prune/bridges-kept.csv")
DECISIONS_FILE = os.path.join(ROOT, "prune", "decisions.json")


def load_decisions():
    """Optional prune/decisions.json:
    {"already_gone": [pid, ...],
     "reclass_unproven": {pid: "why this person's only record cannot be theirs"},
     "protected_line": [pid, ...],          # always kept
     "drop_above": pid | null}              # ancestors of this pid (and their spouses) are never kept as bridges
    """
    if not os.path.exists(DECISIONS_FILE):
        return {}
    import json as _json
    with open(DECISIONS_FILE, encoding="utf-8") as fh:
        return _json.load(fh)


_DEC = load_decisions()
TEST_DELETED |= {str(x) for x in _DEC.get("already_gone", [])}
MAX_UNPROVEN = {str(k): str(v) for k, v in (_DEC.get("reclass_unproven") or {}).items()}
PROTECTED_LINE = {str(x) for x in _DEC.get("protected_line", [])}
DROP_ABOVE = str(_DEC["drop_above"]) if _DEC.get("drop_above") else None

# Compiled sources that are no proof before 1700 (decision 1).
COMPILED_RE = re.compile(
    r"(?i)find ?a ?grave|findagrave|peerage|dictionary of national biography|battle abbey|ancestral roots|"
    r"english origins|genealog|from whence|historical & genealogical register|family history books")
TREE_OR_WEAK_RE = re.compile(
    r"(?i)ancestry family trees|public member trees|member trees|genealogieonline|wikitree|\bgeni\b|"
    r"one ?world ?tree|world family tree|ancestrydna matches|familysearch family tree|millennium file|"
    r"u\.s\. and international marriage records|family data collection|"
    r"american genealogical-biographical index|\bagbi\b|biography & genealogy master index|"
    r"passenger and immigration lists index|canadian genealogy index|irish records extraction")
TITLE_RE = re.compile(
    r"(?i)\b(king|queen|prince|princess|duke|duchess|count|countess|comte|comtesse|earl|jarl|baron|"
    r"lord|lady|sir|knight|viking|seigneur|vicomte|viscount|margrave|emperor|empress|royal|of denmark|"
    r"of norway|of normandy|of anjou|de vermandois|grimaldi)\b")


def year_of(row, est):
    y = g.parse_year(row["birth"].replace("bapt ", ""))[0]
    if y:
        return y, False
    e = est.get("@I" + row["pid"] + "@")
    return (e, True) if e else (None, False)


def read_keep(path):
    """One pid per line; anything that is not all digits is ignored (same rule as anc.read_keep_list)."""
    return {l.strip() for l in open(path, encoding="utf-8") if re.fullmatch(r"[0-9]+", l.strip())}


def above(tree, pid):
    """Ancestors of pid and their spouses (the chain to drop above drop_above)."""
    out, todo = set(), [f"@I{pid}@"]
    while todo:
        x = todo.pop()
        for y in tree.parents(x):
            if y not in out:
                out.add(y)
                todo.append(y)
    out |= {s for y in out for s in tree.spouses(y)}
    return {y.strip("@").lstrip("I") for y in out}


def components(adj, nodes):
    comp, n = {}, 0
    for x in nodes:
        if x in comp:
            continue
        n += 1
        comp[x] = n
        q = deque([x])
        while q:
            y = q.popleft()
            for z in adj[y]:
                if z in nodes and z not in comp:
                    comp[z] = n
                    q.append(z)
    return comp


REASONS = {}  # protected person -> the unproven people kept to reconnect them


def reconnect(adj, kept, deletable, protected):
    """Fewest deletable people to keep so every protected person stays connected to the home person.
    0-1 BFS from the home person's kept group: a kept person costs 0, a deletable one 1."""
    keep_extra, unreachable = set(), set()
    while True:
        nodes = kept | keep_extra
        comp = components(adj, nodes)
        jc = comp[JOHN]
        cut = [p for p in protected if comp.get(p) != jc and p not in unreachable]
        if not cut:
            return keep_extra, unreachable
        dist, prev = {}, {}
        dq = deque()
        for x in nodes:
            if comp[x] == jc:
                dist[x] = 0
                dq.append(x)
        allowed = nodes | deletable
        while dq:
            y = dq.popleft()
            for z in adj[y]:
                if z not in allowed:
                    continue
                w = 0 if z in nodes else 1
                if z not in dist or dist[y] + w < dist[z]:
                    dist[z], prev[z] = dist[y] + w, y
                    (dq.appendleft if w == 0 else dq.append)(z)
        target = min(cut, key=lambda p: (dist.get(p, 1e9), p))
        if target not in dist:
            unreachable.add(target)
            continue
        y, path = target, []
        while y in prev:
            if y in deletable:
                keep_extra.add(y)
                path.append(y)
            y = prev[y]
        REASONS[target] = path


def main():
    dry = "--dry" in sys.argv
    global JOHN
    JOHN = paths.root_pid()
    tree = g.load(GED)
    est = g.estimate_birth_years(tree)
    rows = {r["pid"]: r for r in csv.DictReader(open(CSV_IN, encoding="utf-8"))}
    gone = set(TEST_DELETED)
    if os.path.exists(PROGRESS):
        gone |= {o["pid"] for o in map(json.loads, filter(str.strip, open(PROGRESS, encoding="utf-8")))
                 if o.get("status") in GONE}
    for pid in gone:
        rows.pop(pid, None)
    keep = read_keep(KEEP)
    holds = set().union(*(read_keep(h) for h in HOLDS))
    old_bridges = {r["pid"] for r in csv.DictReader(open(OLD_BRIDGES, encoding="utf-8"))}
    keep -= old_bridges - holds  # bridges are recomputed below
    chain = (above(tree, DROP_ABOVE) & set(rows)) if DROP_ABOVE else set()
    pids = set(rows)
    adj = {p: [] for p in pids}
    for x in tree.people:
        p = x.strip("@").lstrip("I")
        if p in pids:
            adj[p] = [z.strip("@").lstrip("I") for z in tree.neighbours(x) if z.strip("@").lstrip("I") in pids]

    # Decision 1: re-class.
    reclass, kept_checked = [], []
    for pid, r in rows.items():
        if r["class"] in ("unproven", "close-family", "living-or-post-1925", "family-story"):
            continue
        y, approx = year_of(r, est)
        if y is None:
            continue
        titles = sorted({tree.source_title(sx) for sx in tree.people["@I" + pid + "@"].sources})
        strong = [t for t in titles if not COMPILED_RE.search(t) and not TREE_OR_WEAK_RE.search(t)]
        flags = r["flags"].split(";")
        titled = y < 1200 and TITLE_RE.search(r["name"])
        if titled:
            reclass.append((pid, y, "born before 1200 with a royal/noble/Viking title; compiled sources are not "
                            "proof: " + "; ".join(titles)[:200]))
        elif y < 1700 and "check" in flags and r["reason"].startswith(
                ("source may not be a primary record", "two compiled indexes agree")):
            if not strong and titles:
                reclass.append((pid, y, "born before 1700, only compiled sources (Find A Grave index / published "
                                "genealogy or peerage): " + "; ".join(titles)[:200]))
            else:
                kept_checked.append((pid, y, "kept: a source not covered by decision 1: " + "; ".join(strong)[:200]))
    for pid, why_ in MAX_UNPROVEN.items():
        if pid in rows and pid not in {p for p, _, _ in reclass}:
            kept_checked = [k for k in kept_checked if k[0] != pid]
            reclass.append((pid, year_of(rows[pid], est)[0] or 9999, "manual decision: the only record cannot be theirs: "
                            + why_))
    reclassed = {p for p, _, _ in reclass}

    unproven = {p for p, r in rows.items() if r["class"] == "unproven"} | reclassed
    keep -= reclassed - holds  # re-classed people come off the keep list unless a hold file has them
    keep |= PROTECTED_LINE
    deletable = unproven - keep - {JOHN}
    held = unproven & keep  # hold files, protected line
    # Floating bridges born 1880 or later are not covered by the decisions: hold them for review.
    float_hold = {p for p in deletable if "bridge" in rows[p]["flags"] and rows[p]["connected"] == "no"
                  and (year_of(rows[p], est)[0] or 0) >= 1880}
    deletable -= float_hold
    kept = pids - deletable
    connected = {p for p, r in rows.items() if r["connected"] == "yes"}
    titled_old = {p for p in deletable if (year_of(rows[p], est)[0] or 9999) < 1200 and TITLE_RE.search(rows[p]["name"])}
    protected = {p for p in kept & connected if (year_of(rows[p], est)[0] or 9999) >= 1200} - chain
    bridges, unreachable = reconnect(adj, kept, deletable - titled_old - chain, protected)
    deletable -= bridges

    def sort_key(p):
        r = rows[p]
        y = year_of(r, est)[0]
        return (r["connected"] == "yes", y if y is not None else 9999, int(r["hops"] or 0) * -1, p)

    order = sorted(deletable, key=sort_key)
    reason_of = {p: why for p, _, why in reclass}
    print(f"rows {len(rows)} keep-list {len(keep)} reclassed {len(reclass)} kept-checked {len(kept_checked)}")
    print(f"unproven after reclass {len(unproven)} held(keep-list) {len(held)} float-hold {len(float_hold)} "
          f"bridges-kept {len(bridges)} unreachable-protected {len(unreachable)}")
    print(f"delete {len(order)}: floating {sum(rows[p]['connected'] == 'no' for p in order)} "
          f"connected {sum(rows[p]['connected'] == 'yes' for p in order)}")
    print(f"already gone {len(gone)}; holds {len(holds)}; re-classed back on the delete list "
          f"{len(reclassed & deletable)}, held by a hold file {len(reclassed & holds)}")
    print(f"above drop_above: {len(chain)}, to delete {len(chain & deletable)}, held "
          f"{sorted(chain & holds)}")
    if dry:
        for p in sorted(chain, key=lambda p: year_of(rows[p], est)[0] or 9999):
            print("CHAIN", p, rows[p]["name"], rows[p]["birth"], rows[p]["class"],
                  "DELETE" if p in deletable else ("HOLD" if p in holds else "KEEP"))
        for p in sorted(reclassed & holds):
            print("RECLASS-HELD", p, rows[p]["name"], rows[p]["birth"])
        for t, path in REASONS.items():
            print("PROTECTS", t, rows[t]["name"], rows[t]["birth"], rows[t]["class"], "via", len(path),
                  [rows[p]["name"] for p in path])
        for p, y, why in sorted(reclass, key=lambda x: x[1]):
            print("RECLASS", p, rows[p]["name"], y, rows[p]["connected"], why[:110])
        for p, y, why in kept_checked:
            print("KEPTCHK", p, rows[p]["name"], y, why[:110])
        for p in float_hold:
            print("FLOATHOLD", p, rows[p]["name"], rows[p]["birth"])
        for p in unreachable:
            print("UNREACH", p, rows[p]["name"], rows[p]["birth"])
        return

    def w(name, fields, items):
        with open(os.path.join(OUT, name), "w", newline="", encoding="utf-8") as fh:
            cw = csv.writer(fh)
            cw.writerow(fields)
            cw.writerows(items)

    def why(p):
        r = rows[p]
        if p in reason_of:
            return "re-classed unproven: " + reason_of[p]
        base = "unproven: " + (r["reason"] or "no sources")
        return base + (" (bridge, born before 1880)" if "bridge" in r["flags"] else "")

    w("delete-list.csv", ["order", "pid", "name", "birth", "connected", "reason"],
      [(i, p, rows[p]["name"], rows[p]["birth"], rows[p]["connected"], why(p)) for i, p in enumerate(order, 1)])
    w("bridges-kept.csv", ["pid", "name", "birth", "connected", "relationship", "reason"],
      [(p, rows[p]["name"], rows[p]["birth"], rows[p]["connected"], rows[p]["relationship"], why(p))
       for p in sorted(bridges, key=sort_key)])
    w("reclass.csv", ["pid", "name", "birth_year", "connected", "old_class", "decision"],
      [(p, rows[p]["name"], y, rows[p]["connected"], rows[p]["class"] + ("+check" if "check" in rows[p]["flags"] else ""),
        d) for p, y, d in sorted(reclass + kept_checked, key=lambda x: x[1])])
    w("held.csv", ["pid", "name", "birth", "connected", "why"],
      [(p, rows[p]["name"], rows[p]["birth"], rows[p]["connected"], "on the keep list") for p in sorted(held)]
      + [(p, rows[p]["name"], rows[p]["birth"], rows[p]["connected"],
          "floating bridge born 1880 or later, not covered by the decisions") for p in sorted(float_hold)]
      + [(p, rows[p]["name"], rows[p]["birth"], rows[p]["connected"],
          "kept person that no unproven chain reconnects to the home person") for p in sorted(unreachable)])
    text = open(KEEP, encoding="utf-8").read()
    backup = KEEP + ".pre-resume"
    if not os.path.exists(backup):
        with open(backup, "w", encoding="utf-8") as fh:
            fh.write(text)
    new_keep = keep | bridges | float_hold
    assert not new_keep & set(order) and holds <= new_keep | gone, "keep list and delete list overlap"
    with open(KEEP, "w", encoding="utf-8") as fh:
        fh.write("# keep list: one pid per line. Rebuilt by build_delete_list.py (phase 2 resume): every hold file,\n"
                 "# every kept class, bridges, the protected line. Old copy: keep-list.txt.pre-resume\n")
        fh.write("".join(p + "\n" for p in sorted(new_keep, key=int)))


if __name__ == "__main__":
    main()
