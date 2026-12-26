#!/usr/bin/env python3
"""Classify every person in a GEDCOM export for the "only proven stuff" prune.

Usage:
    python3 -I classify.py <tree.ged> <changes.jsonl> <out.csv> [--live live.jsonl]

Reads the GEDCOM with the audit's parser, our evidence/labels from changes.jsonl,
and (optionally) live reads of stickies, legacy notes and the living flag
(live.jsonl, one {"pid", ...} object per line, from live_read.py). Writes the CSV
and prints counts. Never writes to the inputs.

Classes, first match wins: close-family, living-or-post-1925, family-story, proven,
very likely, unproven. Flags: check (proven, but on a source we are not sure is a
primary record), bridge (unproven, but joins people we keep).
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict, deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "audit"))
import ged_audit as g  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402

ROOT = None  # xref of the home person, set by main() from --root or ANC_ROOT_PID
STORY_NAME = None  # optional regex: people whose name matches are kept as "family-story"

# Never proof, and never an independent second source.
TREE_RE = re.compile(
    r"(?i)ancestry family trees|public member trees|member trees|genealogieonline|wikitree|\bgeni\b|"
    r"one ?world ?tree|world family tree|ancestrydna matches|familysearch family tree")
# Compiled indexes treated as not proof on their own (two different ones that agree count).
WEAK_RE = re.compile(
    r"(?i)millennium file|u\.s\. and international marriage records|family data collection|"
    r"american genealogical-biographical index|\bagbi\b|biography & genealogy master index|"
    r"passenger and immigration lists index|canadian genealogy index|irish records extraction")
# Not sure these are primary records: kept as proven, flagged check.
CHECK_RE = re.compile(
    r"(?i)find ?a ?grave|findagrave|compiled|public records index|index to public records|peerage|"
    r"dictionary of national biography|battle abbey|ancestral roots|english origins|genealog|"
    r"history and genealogy|from whence|historical & genealogical register|family history books|"
    r"tanguay|alumni|chancery|casey collection|phone and address|cemetery and funeral home")
PRIMARY_RE = re.compile(
    r"(?i)census|vital|birth|death|marriage|baptism|christening|burial|parish|church|drouin|"
    r"naturali[sz]ation|draft|passenger|crew lists|border crossing|wills|probate|land|military|"
    r"\bwar\b|veteran|social security|obituar|newspaper|director(y|ies)|yearbook|birls|headstone|"
    r"gravesites|panb|civil|cruise book|service records|pay vouchers|registration|sacramental|banns|"
    r"slave schedules|mortality schedules|non-population|soldiers")
# Media attached to the person that is itself a record or a gravestone photo.
MEDIA_RE = re.compile(
    r"(?i)census|certificate|naturali|obit|baptism|birth record|death|marriage|newspapers\.com|"
    r"selective service|service card|grave|headstone|monument|epitaph|registration")
RECORD_URL_RE = re.compile(r"(?i)ancestry\.com/(search/collections|discoveryui)|familysearch\.org/ark|"
                           r"newspapers\.com|irishgenealogy|census\.nationalarchives|findagrave|"
                           r"archives|registry|\bpanb\b")


def tier(title):
    if TREE_RE.search(title):
        return "tree"
    if WEAK_RE.search(title):
        return "weak"
    if CHECK_RE.search(title):
        return "check"
    if PRIMARY_RE.search(title):
        return "primary"
    return "check"  # unknown kind of source: keep it, flag it


def pid_of(xref):
    return xref.strip("@").lstrip("I")


def load_changes(path):
    by_pid, created = defaultdict(list), {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            x = json.loads(line)
            if x.get("pid"):
                by_pid[str(x["pid"])].append(x)
            new = (x.get("after") or {}).get("new_pid") if isinstance(x.get("after"), dict) else None
            if new and x.get("op", "").startswith("add-") and not x["op"].endswith("note"):
                created[str(new)] = x
                by_pid[str(new)].append(x)
    return by_pid, created


def media_titles(records):
    """INDI xref -> [media title] (OBJE pointers resolved to their TITL / _MTYPE)."""
    objs = {}
    for r in records:
        if r.tag == "OBJE" and r.xref:
            t = [n.value for n in r.walk() if n.tag in ("TITL", "_MTYPE")]
            objs[r.xref] = " / ".join(x.strip() for x in t if x.strip())
    out = defaultdict(list)
    for r in records:
        if r.tag == "INDI":
            for n in r.walk():
                if n.tag == "OBJE" and n.value.strip() in objs:
                    out[r.xref].append(objs[n.value.strip()])
    return out


def close_family(tree, root):
    keep = {root}
    spouses = tree.spouses(root)
    keep |= set(spouses)
    for core in [root] + spouses:
        parents = tree.parents(core)
        keep |= set(parents)
        for par in parents:  # siblings and half-siblings
            keep |= set(tree.children(par))
    keep |= set(tree.children(root))
    return keep


def kept_components(tree, kept):
    comp, n = {}, 0
    for x in kept:
        if x in comp:
            continue
        n += 1
        comp[x] = n
        q = deque([x])
        while q:
            y = q.popleft()
            for z in tree.neighbours(y):
                if z in kept and z not in comp:
                    comp[z] = n
                    q.append(z)
    return comp


def find_bridges(tree, kept):
    """Unproven people on the shortest unproven-only paths that join two separate groups of kept people."""
    comp = kept_components(tree, kept)
    unproven = set(tree.people) - kept
    seen, bridges = set(), {}
    for start in unproven:
        if start in seen:
            continue
        group, q = {start}, deque([start])
        while q:
            y = q.popleft()
            for z in tree.neighbours(y):
                if z in unproven and z not in group:
                    group.add(z)
                    q.append(z)
        seen |= group
        touch = defaultdict(set)  # kept component -> unproven people adjacent to it
        for y in group:
            for z in tree.neighbours(y):
                if z in comp:
                    touch[comp[z]].add(y)
        if len(touch) < 2:
            continue
        comps = sorted(touch)
        for i, ca in enumerate(comps):
            for cb in comps[i + 1:]:
                path = _path_within(tree, group, touch[ca], touch[cb])
                for y in path:
                    bridges.setdefault(y, set()).update({ca, cb})
    return bridges, comp


def _path_within(tree, group, starts, goals):
    prev = {s: None for s in starts}
    q = deque(starts)
    while q:
        y = q.popleft()
        if y in goals:
            out = []
            while y is not None:
                out.append(y)
                y = prev[y]
            return out
        for z in tree.neighbours(y):
            if z in group and z not in prev:
                prev[z] = y
                q.append(z)
    return []


RESEARCH_OPS = ("add-note", "set-fact", "attach-hint", "add-father", "add-mother", "add-spouse", "add-son",
                "add-daughter", "link-existing")
# A record named in our evidence text (census, register, will...), as opposed to "b03 verification".
RECORD_WORDS_RE = re.compile(
    r"(?i)census|baptis|bapt\.|christen|marriage|married|burial|buried|death record|death register|"
    r"deaths \d{4}|births \d{4}|parish|register|naturali|\bwill\b|probate|drouin|archives|"
    r"irishgenealogy|familysearch\.org/ark|ancestry\.com/search/collections|bishop's transcripts|\bbible\b")
NOT_PROOF_RE = re.compile(r"(?i)tree-only|tree only|impossible|junk|duplicate|disproven|different (people|family)|"
                          r"no record|not found|nothing found|no facts|geocoded")
UNVERIFIED_RE = re.compile(r"(?i)unverified")
# A note body that opens with the proof (after the title, which ends in ": ").
PROOF_NOTE_RE = re.compile(r"(?i)(?:^|:\s)(proven|records?|census(es)?|census citations|baptism|marriage|burial)\b")
# "Very likely" used as a label (sentence start / title), not "very likely wrong", "very likely died".
VL_LABEL_RE = re.compile(r"(?:^|[.;:(\"]\s*)Very likely\b(?![ ,]+(wrong|died|but))")


def note_texts(lines, live):
    """Our sticky notes (from changes.jsonl) plus live stickies and the legacy note, as 'title: content'."""
    out = []
    for x in lines:
        if x.get("op") == "add-note":
            for s in (x.get("after") or {}).get("stickies") or []:
                out.append(f"{s.get('title') or ''}: {s.get('content') or ''}")
    for s in (live or {}).get("stickies") or []:
        out.append(f"{s.get('title') or ''}: {s.get('content') or ''}")
    if (live or {}).get("legacy_note"):
        out.append(live["legacy_note"])
    return list(dict.fromkeys(out))


def research_proof(lines, notes):
    """Evidence text if our research cited a record for this person (confidence high, or a note
    that opens with 'Proven' / 'Records:'), else None."""
    for x in lines:
        e = x.get("evidence") or ""
        if x.get("op") in RESEARCH_OPS and x.get("confidence") == "high" and \
                (RECORD_WORDS_RE.search(e) or RECORD_URL_RE.search(e)) and not NOT_PROOF_RE.search(e) \
                and not UNVERIFIED_RE.search(e) and not VL_LABEL_RE.search(e):
            return f"{x['op']} {x.get('ts', '')[:10]}, confidence high: {e[:170]}"
    for t in notes:
        if PROOF_NOTE_RE.search(t) and RECORD_WORDS_RE.search(t) and not re.search(r"(?i):\s*unverified", t):
            return "note: " + t[:170]
    return None


def note_mentions_record(notes):
    """A note that names a record but does not call it proof (e.g. 'Unverified: named in the 1727 baptism')."""
    for t in notes:
        if RECORD_WORDS_RE.search(t) and not NOT_PROOF_RE.search(t):
            return t
    return None


def person_vl_label(lines, notes):
    texts = list(notes) + [x.get("evidence") or "" for x in lines if x.get("op") in RESEARCH_OPS]
    return [t for t in texts if VL_LABEL_RE.search(t)]


def classify(ged, changes, live_path=None):
    with open(ged, encoding="utf-8-sig", errors="replace") as fh:
        records = g.parse_gedcom(fh.read())
    tree = g.Tree(records)
    media = media_titles(records)
    by_pid, created = load_changes(changes)
    live = {}
    if live_path and os.path.exists(live_path):
        with open(live_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    o = json.loads(line)
                    live[str(o["pid"])] = o
    rels = g.compute_relationships(tree, ROOT)
    dist = g.hop_distances(tree, ROOT)
    est = g.estimate_birth_years(tree)
    family = close_family(tree, ROOT)

    rows = {}
    for x, p in tree.people.items():
        pid = pid_of(x)
        lv = live.get(pid) or {}
        lines = by_pid.get(pid, [])
        tiers = defaultdict(set)
        for title in [tree.source_title(sx) for sx in p.sources] + [s["title"] for s in lv.get("sources") or []
                                                                     if s.get("title")]:
            tiers[tier(title)].add(title)
        flags, cls, reason = [], None, ""
        by, dy = p.by, p.dy
        eb = est.get(x)
        if x in family:
            cls, reason = "close-family", "the home person, their spouse, parents, siblings or children"
        elif lv.get("living"):
            cls, reason = "living-or-post-1925", "Ancestry marks this person living"
        elif by and by > 1925:
            cls, reason = "living-or-post-1925", f"born {by}"
        elif not by and not p.has_death_event and eb and eb > 1925:
            cls, reason = "living-or-post-1925", f"no birth date or death; estimated birth about {eb} from relatives"
        elif STORY_NAME and re.search(STORY_NAME, p.name):
            cls, reason = "family-story", "matches --story-name; kept as a labelled family story"
        if cls is None and tiers["primary"]:
            cls = "proven"
            reason = "primary record: " + "; ".join(sorted(tiers["primary"])[:3])
        if cls is None and tiers["check"]:
            cls = "proven"
            flags.append("check")
            reason = "source may not be a primary record: " + "; ".join(sorted(tiers["check"])[:3])
        if cls is None and len(tiers["weak"]) >= 2:
            cls = "proven"
            flags.append("check")
            reason = "two compiled indexes agree (not member trees): " + "; ".join(sorted(tiers["weak"]))
        rec_media = [m for m in media.get(x, []) if MEDIA_RE.search(m)]
        if cls is None and rec_media:
            cls = "proven"
            flags.append("check")
            reason = "attached media looks like a record or gravestone: " + "; ".join(rec_media[:3])
        notes = note_texts(lines, lv)
        vl_texts = person_vl_label(lines, notes)
        if cls is None and pid in created and created[pid].get("confidence") == "high" and not vl_texts:
            c = created[pid]
            cls = "proven"
            reason = f"added by us from a record ({c['op']} on {c.get('name')}): {(c.get('evidence') or '')[:160]}"
        research = research_proof(lines, notes) if cls is None else None
        if research:
            cls = "proven"
            flags.append("check")
            reason = "record cited in our research, not attached as a source: " + research
        if cls is None and vl_texts:
            cls, reason = "very likely", "labelled very likely: " + vl_texts[0][:170]
        if cls is None and pid in created:
            cls = "very likely"
            flags.append("check")
            c = created[pid]
            reason = f"added by us, confidence {c.get('confidence')}, no very likely label: " \
                     f"{(c.get('evidence') or '')[:150]}"
        live_ev = [t for t in notes if RECORD_URL_RE.search(t) and not NOT_PROOF_RE.search(t)]
        if cls is None and live_ev:
            cls = "proven"
            flags.append("check")
            reason = "a note cites a record: " + live_ev[0][:170]
        mention = note_mentions_record(notes) if cls is None else None
        if mention:
            cls = "proven"
            flags.append("check")
            reason = "a note names a record but does not call it proof: " + mention[:170]
        if cls is None:
            cls = "unproven"
            if not p.sources:
                reason = "no sources"
            else:
                bits = []
                if tiers["tree"]:
                    bits.append("member trees only: " + "; ".join(sorted(tiers["tree"])))
                if tiers["weak"]:
                    bits.append("one compiled index: " + "; ".join(sorted(tiers["weak"])))
                reason = " + ".join(bits)
            if media.get(x):
                reason += " (media: " + "; ".join(media[x][:2]) + ")"
        rows[x] = dict(pid=pid, xref=x.strip("@"), name=p.name, birth=p.birth_date or (
            "bapt " + p.bapt_date if p.bapt_date else ""), death=p.death_date or (
            "bur " + p.buri_date if p.buri_date else ""), connected="yes" if x in dist else "no",
            hops=dist.get(x, ""), relationship=rels[x]["label"], cls=cls, flags=flags, reason=reason,
            live_read="yes" if lv else "")

    kept = {x for x, r in rows.items() if r["cls"] != "unproven"}
    bridges, comp = find_bridges(tree, kept)
    rep = {}  # kept group -> its member closest to the home person (or any member if the group floats)
    for k, c in comp.items():
        if c not in rep or dist.get(k, 1e9) < dist.get(rep[c], 1e9):
            rep[c] = k
    size = defaultdict(int)
    for c in comp.values():
        size[c] += 1
    for x, cs in bridges.items():
        rows[x]["flags"].append("bridge")
        rows[x]["bridge_between"] = "; ".join(
            f"{tree.people[rep[c]].name} ({pid_of(rep[c])}, group of {size[c]})" for c in sorted(cs))
    return tree, rows


FIELDS = ["pid", "xref", "name", "birth", "death", "connected", "hops", "relationship", "cls", "flags", "reason",
          "bridge_between", "live_read"]


def write_csv(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writerow({**{f: f for f in FIELDS}, "cls": "class"})
        for r in sorted(rows.values(), key=lambda r: (r["connected"] != "yes", r["cls"], r["name"])):
            w.writerow({**{f: r.get(f, "") for f in FIELDS}, "flags": ";".join(r["flags"])})


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("ged")
    ap.add_argument("changes")
    ap.add_argument("out")
    ap.add_argument("--live")
    ap.add_argument("--root", help="xref of the home person, e.g. @I1@ (or person id); default ANC_ROOT_PID")
    ap.add_argument("--story-name", help="regex: keep people whose name matches, classed family-story")
    ap.add_argument("--keep-out", help="write every pid that must not be deleted (all but plain unproven)")
    a = ap.parse_args(argv)
    global ROOT, STORY_NAME
    pid = (a.root or paths.root_pid()).strip("@")
    ROOT = pid if pid.startswith("I") else "I" + pid
    ROOT = "@" + ROOT + "@"
    STORY_NAME = a.story_name
    tree, rows = classify(a.ged, a.changes, a.live)
    write_csv(rows, a.out)
    if a.keep_out:
        with open(a.keep_out, "w", encoding="utf-8") as fh:
            fh.write("# delete-person keep list: every person not classed plain unproven, plus bridges.\n"
                     f"# Written by prune/scripts/classify.py from {os.path.basename(a.ged)}.\n")
            for r in sorted(rows.values(), key=lambda r: r["pid"]):
                if r["cls"] != "unproven" or "bridge" in r["flags"]:
                    fh.write(f"{r['pid']}  # {r['cls']}{' bridge' if 'bridge' in r['flags'] else ''}: {r['name']}\n")
    from collections import Counter
    c = Counter((r["connected"], r["cls"]) for r in rows.values())
    for k in sorted(c):
        print(k, c[k])
    print("check", sum("check" in r["flags"] for r in rows.values()),
          "bridge", sum("bridge" in r["flags"] for r in rows.values()), "total", len(rows))


if __name__ == "__main__":
    main()
