#!/usr/bin/env python3
"""Apply an approved change list to a GEDCOM, leaving untouched records byte-identical."""

import argparse
import collections
import json
import os
import re
import sys

HEAD_DATE = "25 DEC 2026"
HEAD_NOTE = "Base export 22 Nov 2026 plus approved logged updates to 25 Dec 2026; not an Ancestry export."

TAGS = {
    "Birth": ("BIRT", None), "Baptism": ("BAPM", None), "Death": ("DEAT", None),
    "Burial": ("BURI", None), "Residence": ("RESI", None), "Occupation": ("OCCU", None),
    "Naturalization": ("NATU", None), "Probate": ("PROB", None),
    "Arrival": ("EVEN", "Arrival"), "Departure": ("EVEN", "Departure"),
}
NEW_PERSON_TYPES = ("Birth", "Baptism", "Death", "Burial", "Residence", "Occupation")
SINGLE = ("BIRT", "DEAT")

LINE = re.compile(r"^\s*(\d+)\s+(?:(@[^@]+@)\s+)?(\S+)(?:\s(.*))?$")

MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
FULL = ("JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST",
        "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER")
MONTH_NAMES = dict(zip(MONTHS, MONTHS))
MONTH_NAMES.update(zip(FULL, MONTHS))
MONTH_NAMES["SEPT"] = "SEP"


class ApplyError(Exception):
    def __init__(self, reason, pid=None):
        super().__init__(reason)
        self.pid = pid


# ---- dates and places -------------------------------------------------------

def _simple_date(s):
    day = month = year = None
    m = re.match(r"^([A-Z]+)\.? (\d{1,2}), ?(\d{3,4})$", s)
    if m:
        month, day, year = m.groups()
    else:
        m = re.match(r"^(?:(?:(\d{1,2}) )?([A-Z]+)\.? )?(\d{3,4})$", s)
        if not m:
            return None
        day, month, year = m.groups()
    if month is not None:
        month = MONTH_NAMES.get(month)
        if month is None:
            return None
    if day is not None and not 1 <= int(day) <= 31:
        return None
    return " ".join(x for x in (str(int(day)) if day else None, month, year) if x)


def gedcom_date(raw):
    """Return the GEDCOM form of a date, None for no date; raise on anything else."""
    if raw is None or not str(raw).strip():
        return None
    s = " ".join(str(raw).upper().split())
    out = _simple_date(s)
    if out:
        return out
    m = re.match(r"^(\d{4}) ?- ?(\d{4})$", s)
    if m and int(m.group(1)) <= int(m.group(2)):
        return "FROM %s TO %s" % m.groups()
    for first, joiner in (("BET", "AND"), ("FROM", "TO")):
        m = re.match(r"^%s\.? (.+?) %s (.+)$" % (first, joiner), s)
        if m:
            a, b = _simple_date(m.group(1)), _simple_date(m.group(2))
            if a and b:
                return "%s %s %s %s" % (first, a, joiner, b)
    m = re.match(r"^(ABT|ABOUT|BEF|BEFORE|AFT|AFTER|CAL|EST|FROM|TO)\.? (.+)$", s)
    if m:
        word = {"ABOUT": "ABT", "BEFORE": "BEF", "AFTER": "AFT"}.get(m.group(1), m.group(1))
        a = _simple_date(m.group(2))
        if a:
            return "%s %s" % (word, a)
    raise ApplyError("unrecognised date")


def date_key(raw):
    try:
        return gedcom_date(raw) or ""
    except ApplyError:
        return " ".join(str(raw).upper().split())


def place_key(raw):
    s = " ".join(str(raw or "").casefold().split())
    return re.sub(r"\s*,\s*", ",", s).strip(",")


def clean(value):
    """A value that is safe to put on one GEDCOM line."""
    if value is None:
        return None
    value = str(value).strip()
    if "\n" in value or "\r" in value or "@" in value:
        raise ApplyError("value holds a line break or @")
    return value or None


# ---- records ----------------------------------------------------------------

def parse_line(line):
    m = LINE.match(line.rstrip("\r\n").lstrip("﻿"))
    if not m:
        return None
    return int(m.group(1)), m.group(2), m.group(3), m.group(4) or ""


def level_of(line):
    p = parse_line(line)
    return p[0] if p else None


class Gedcom:
    def __init__(self, data):
        text = data.decode("utf-8", "surrogateescape")
        lines = [x + "\n" for x in text.split("\n")]
        lines[-1] = lines[-1][:-1]
        if not lines[-1]:
            lines.pop()
        self.records = []
        for line in lines:
            if level_of(line) == 0 or not self.records:
                self.records.append([])
            self.records[-1].append(line)
        self.index = {}
        for rec in self.records:
            p = parse_line(rec[0])
            if p and p[1]:
                if p[1] in self.index:
                    raise ApplyError("duplicate xref")
                self.index[p[1]] = rec
        numbers = [int(m.group(1)) for m in (re.match(r"^@F(\d+)@$", x) for x in self.index) if m]
        self.next_fam = max(numbers, default=0) + 1

    def dump(self):
        return "".join(x for rec in self.records for x in rec).encode("utf-8", "surrogateescape")

    def kind(self, rec):
        p = parse_line(rec[0])
        return p[2] if p else None

    def of_kind(self, kind):
        return [(x, r) for x, r in self.index.items() if self.kind(r) == kind]

    def person(self, pid):
        xref = "@I%s@" % pid
        rec = self.index.get(xref)
        if rec is None or self.kind(rec) != "INDI":
            raise ApplyError("person not in tree", pid)
        return xref, rec

    def insert_record(self, xref, kind):
        rec = ["0 %s %s\n" % (xref, kind)]
        same = [i for i, r in enumerate(self.records) if self.kind(r) == kind]
        at = same[-1] + 1 if same else len(self.records) - 1
        self.records.insert(at, rec)
        self.index[xref] = rec
        return rec

    def new_family(self):
        xref = "@F%d@" % self.next_fam
        self.next_fam += 1
        self.insert_record(xref, "FAM")
        return xref


def blocks(rec):
    """(start, end, tag, value) for each level 1 line and its sub-lines."""
    out = []
    starts = [i for i in range(1, len(rec)) if level_of(rec[i]) == 1]
    for n, i in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(rec)
        p = parse_line(rec[i])
        out.append((i, end, p[2], p[3]))
    return out


def values(rec, tag):
    return [v.strip() for _, _, t, v in blocks(rec) if t == tag]


def remove_blocks(rec, wanted):
    found = [(s, e) for s, e, t, v in blocks(rec) if wanted(t, v.strip())]
    for start, end in reversed(found):
        del rec[start:end]
    return len(found)


def append(rec, *lines):
    if rec and not rec[-1].endswith("\n"):
        rec[-1] += "\n"
    rec.extend(x + "\n" for x in lines)


def sub_value(rec, start, end, tag):
    for i in range(start + 1, end):
        p = parse_line(rec[i])
        if p and p[0] == 2 and p[2] == tag:
            return p[3].strip()
    return None


def events(rec, tag, etype=None):
    out = []
    for start, end, t, _ in blocks(rec):
        if t != tag:
            continue
        if etype and (sub_value(rec, start, end, "TYPE") or "").casefold() != etype.casefold():
            continue
        out.append((start, end, sub_value(rec, start, end, "DATE"), sub_value(rec, start, end, "PLAC")))
    return out


def same(event, date, place):
    return date_key(event[2]) == date_key(date) and place_key(event[3]) == place_key(place)


def set_sub(rec, start, tag, value):
    """Set or (value None) remove the level 2 `tag` of the block at `start`."""
    end = next((e for s, e, _, _ in blocks(rec) if s == start))
    at = None
    for i in range(start + 1, end):
        p = parse_line(rec[i])
        if p and p[0] == 2 and p[2] == tag:
            at = i
            break
    if at is None:
        if value is None:
            return
        at = start + 1
        if tag == "PLAC":
            for i in range(start + 1, end):
                p = parse_line(rec[i])
                if p and p[0] == 2 and p[2] in ("TYPE", "DATE"):
                    at = i + 1
                    while at < end and (level_of(rec[at]) or 0) > 2:
                        at += 1
        if not rec[at - 1].endswith("\n"):
            rec[at - 1] += "\n"
        rec.insert(at, "2 %s %s\n" % (tag, value))
        return
    current = parse_line(rec[at])[3].strip()
    if value is not None and (current == value or (tag == "DATE" and date_key(current) == value)):
        return
    stop = at + 1
    while stop < end and (level_of(rec[stop]) or 0) > 2:
        stop += 1
    rec[at:stop] = [] if value is None else ["2 %s %s\n" % (tag, value)]


def write_event(rec, start, date, place):
    set_sub(rec, start, "DATE", date)
    set_sub(rec, start, "PLAC", place)
    head = parse_line(rec[start])
    if head[3].strip() == "Y" and (date or place):
        rec[start] = "1 %s\n" % head[2]


def new_event(rec, tag, etype, date, place):
    lines = ["1 " + tag]
    if etype:
        lines.append("2 TYPE " + etype)
    if date:
        lines.append("2 DATE " + date)
    if place:
        lines.append("2 PLAC " + place)
    append(rec, *lines)


def add_event(rec, tag, etype, date, place):
    """Returns 'added', 'present' or 'updated' (BIRT/DEAT already there)."""
    found = events(rec, tag, etype)
    if any(same(e, date, place) for e in found):
        return "present"
    if tag in SINGLE and found:
        target = next((e for e in found if date and date_key(e[2]) == date_key(date)), found[0])
        write_event(rec, target[0], date or target[2], place or target[3])
        return "updated"
    new_event(rec, tag, etype, date, place)
    return "added"


# ---- links ------------------------------------------------------------------

def has_line(rec, tag, xref):
    return xref in values(rec, tag)


def set_partner(ged, fam, slot, xref):
    rec = ged.index[fam]
    current = values(rec, slot)
    if current and current != [xref]:
        raise ApplyError("%s slot already occupied" % slot)
    if not current:
        append(rec, "1 %s %s" % (slot, xref))
    person = ged.index[xref]
    if not has_line(person, "FAMS", fam):
        append(person, "1 FAMS " + fam)


def add_child(ged, fam, xref):
    if not has_line(ged.index[fam], "CHIL", xref):
        append(ged.index[fam], "1 CHIL " + xref)
    if not has_line(ged.index[xref], "FAMC", fam):
        append(ged.index[xref], "1 FAMC " + fam)


def sex_of(ged, xref):
    v = values(ged.index[xref], "SEX")
    return v[0].upper() if v and v[0].upper() in ("M", "F") else "U"


def pair_families(ged, a, b):
    out = []
    for fam, rec in ged.of_kind("FAM"):
        partners = sorted(values(rec, "HUSB") + values(rec, "WIFE"))
        if partners == sorted([a, b]):
            out.append(fam)
    return out


def couple(ged, a, b):
    """Make a FAM for two people, husband and wife by sex."""
    sa, sb = sex_of(ged, a), sex_of(ged, b)
    if sa == sb:
        raise ApplyError("cannot tell husband from wife by sex")
    husb, wife = (a, b) if sa == "M" or sb == "F" else (b, a)
    fam = ged.new_family()
    set_partner(ged, fam, "HUSB", husb)
    set_partner(ged, fam, "WIFE", wife)
    return fam


def own_families(ged, xref):
    return values(ged.index[xref], "FAMS")


def link(ged, entry, new, report):
    op = entry["op"]
    to, rec = ged.person(entry["to_pid"])
    counts = report["counts"]
    if op in ("add-father", "add-mother"):
        slot = "HUSB" if op == "add-father" else "WIFE"
        famc = values(rec, "FAMC")
        if len(famc) > 1:
            raise ApplyError("child has more than one parent family", entry["to_pid"])
        if famc:
            fam = famc[0]
        else:
            fam = ged.new_family()
            add_child(ged, fam, to)
            counts["families_created"] += 1
        if values(ged.index[fam], slot):
            raise ApplyError("%s slot already occupied" % slot, entry["to_pid"])
        set_partner(ged, fam, slot, new)
    elif op == "add-spouse":
        if not pair_families(ged, to, new):
            couple(ged, to, new)
            counts["families_created"] += 1
    elif op in ("add-son", "add-daughter"):
        other = entry.get("other_parent_pid")
        if other:
            other_xref = ged.person(other)[0]
            fams = pair_families(ged, to, other_xref)
            if len(fams) > 1:
                raise ApplyError("more than one family for the parents", entry["pid"])
            if fams:
                fam = fams[0]
            else:
                fam = couple(ged, to, other_xref)
                counts["families_created"] += 1
        else:
            fams = own_families(ged, to)
            with_children = [f for f in fams if values(ged.index[f], "CHIL")]
            if len(with_children) == 1:
                fam = with_children[0]
            elif len(fams) == 1:
                fam = fams[0]
            elif not fams:
                fam = ged.new_family()
                sex = sex_of(ged, to)
                if sex == "U":
                    raise ApplyError("parent sex unknown", entry["to_pid"])
                set_partner(ged, fam, "HUSB" if sex == "M" else "WIFE", to)
                counts["families_created"] += 1
                report["notes"].append({"pid": entry["to_pid"], "reason": "had no family; made a one-parent family for the child"})
            else:
                raise ApplyError("ambiguous family for child", entry["pid"])
        add_child(ged, fam, new)
    else:
        raise ApplyError("unknown link op", entry["pid"])
    counts["link_" + op] += 1


# ---- steps ------------------------------------------------------------------

def read_log(path, spec):
    people = {(x["ts"], x["pid"], x["op"]) for x in spec.get("people", [])}
    facts = {(x["ts"], x["pid"], x["type"]) for x in spec.get("facts", [])}
    found = {}
    with open(path, "rb") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            op = row.get("op") or ""
            after = row.get("after") or {}
            if op.startswith("add-"):
                key, wanted = (row.get("ts"), str(after.get("new_pid")), op), people
            elif op == "set-fact":
                key, wanted = (row.get("ts"), str(row.get("pid")), after.get("type")), facts
            else:
                continue
            if key in wanted:
                if key in found and found[key] != row:
                    raise ApplyError("two different log rows for one item", key[1])
                found[key] = row
    for key in sorted(people | facts):
        if key not in found:
            raise ApplyError("no log row for approved item", key[1])
    return found


def name_parts(row):
    request = row.get("request") or {}
    if all(k in request for k in ("fname", "lname")):
        return [" ".join(str(request.get(k) or "").split()) for k in ("fname", "lname", "sufname")]
    words = str(row["after"]["new_person"].get("name") or "").split()
    if len(words) < 2:
        return [" ".join(words), "", ""]
    return [" ".join(words[:-1]), words[-1], ""]


def create_person(ged, entry, row, report):
    pid = entry["pid"]
    xref = "@I%s@" % pid
    if xref in ged.index:
        raise ApplyError("new person already in tree", pid)
    person = row["after"]["new_person"]
    given, surname, suffix = (clean(x) or "" for x in name_parts(row))
    if "/" in given + surname + suffix:
        raise ApplyError("name holds a slash", pid)
    rec = ged.insert_record(xref, "INDI")
    append(rec, "1 NAME " + " ".join(x for x in (given, "/%s/" % surname, suffix) if x))
    for tag, value in (("GIVN", given), ("SURN", surname), ("NSFX", suffix)):
        if value:
            append(rec, "2 %s %s" % (tag, value))
    sex = {"Male": "M", "Female": "F"}.get(person.get("sex"), "U")
    append(rec, "1 SEX " + sex)
    for fact in person.get("facts") or []:
        if fact.get("type") not in NEW_PERSON_TYPES:
            continue
        date, place = gedcom_date(fact.get("date")), clean(fact.get("place"))
        if not date and not place:
            report["skipped"].append({"pid": pid, "reason": "new person's %s has no date or place" % fact["type"]})
            continue
        tag, etype = TAGS[fact["type"]]
        result = add_event(rec, tag, etype, date, place)
        report["counts"]["new_person_events_" + result] += 1
    report["counts"]["people_added"] += 1
    return xref


def apply_fact(ged, item, row, report):
    pid = item["pid"]
    rec = ged.person(pid)[1]
    if item["type"] not in TAGS:
        raise ApplyError("unknown fact type", pid)
    tag, etype = TAGS[item["type"]]
    after = row.get("after") or {}
    if date_key(after.get("date")) != date_key(item.get("date")) or place_key(after.get("place")) != place_key(item.get("place")):
        report["notes"].append({"pid": pid, "reason": "%s: approved list differs from log; approved used" % item["type"]})
    date = gedcom_date(item.get("date"))
    place = clean(item.get("place_override") or item.get("place"))
    counts = report["counts"]

    def note(reason):
        report["notes"].append({"pid": pid, "reason": "%s: %s" % (item["type"], reason)})

    if not date and not place:
        report["skipped"].append({"pid": pid, "reason": "%s has no date or place" % item["type"]})
        return
    mode = row.get("mode")
    if mode == "edit":
        before = row.get("before") or {}
        matches = [e for e in events(rec, tag, etype) if same(e, before.get("date"), before.get("place"))]
        if matches:
            write_event(rec, matches[0][0], date, place)
            counts["facts_edited"] += 1
            return
        result = add_event(rec, tag, etype, date, place)
        note({"added": "edit target not found; added as new",
              "present": "edit target not found; new value already present",
              "updated": "edit target not found; updated the existing event"}[result])
    elif mode == "add":
        result = add_event(rec, tag, etype, date, place)
        if result == "updated":
            note("add met an existing event; updated it")
        elif result == "present":
            note("already present; nothing added")
    else:
        raise ApplyError("unknown fact mode", pid)
    counts["facts_" + result] += 1


def apply_marriage(ged, item, report):
    pid = item["a"]
    a, b = ged.person(item["a"])[0], ged.person(item["b"])[0]
    date, place = gedcom_date(item.get("date")), clean(item.get("place"))
    counts = report["counts"]

    def note(reason):
        report["notes"].append({"pid": pid, "reason": "marriage: " + reason})

    fams = pair_families(ged, a, b)
    if not fams:
        fams = [couple(ged, a, b)]
        counts["families_created"] += 1
        note("no family for the pair; created one")
    elif len(fams) > 1:
        note("more than one family for the pair; used the one with a marriage, else the first")
    fam = next((f for f in fams if events(ged.index[f], "MARR")), fams[0])
    rec = ged.index[fam]
    found = events(rec, "MARR")
    replaces = item.get("replaces_date")
    if replaces:
        target = next((e for e in found if date_key(e[2]) == date_key(replaces)), None)
        if target is None:
            note("date to replace not found; " + ("edited the existing marriage" if found else "added a marriage"))
            target = found[0] if found else None
        if target is None:
            new_event(rec, "MARR", None, date, place)
            counts["marriages_added"] += 1
            return
        if place and target[3] and place_key(target[3]) != place_key(place):
            note("kept the existing place, which differs from the approved one")
        write_event(rec, target[0], date or target[2], target[3] or place)
        counts["marriages_date_replaced"] += 1
    elif not found:
        new_event(rec, "MARR", None, date, place)
        counts["marriages_added"] += 1
    elif any(same(e, date, place) for e in found):
        note("already present")
        counts["marriages_present"] += 1
    else:
        target = found[0]
        if (target[2] and date and date_key(target[2]) != date_key(date)) or (
                target[3] and place and place_key(target[3]) != place_key(place)):
            note("overwrote a different existing date or place")
        write_event(rec, target[0], date or target[2], place or target[3])
        counts["marriages_updated"] += 1


def apply_removal(ged, item, report):
    counts = report["counts"]
    if item["kind"] == "unlink-father":
        child, rec = ged.person(item["child"])
        father = "@I%s@" % item["parent"]
        fams = [f for f in values(rec, "FAMC")
                if father in values(ged.index[f], "HUSB") and child in values(ged.index[f], "CHIL")]
        if not fams:
            report["skipped"].append({"pid": item["child"], "reason": "unlink-father: no such link"})
            return
        for fam in fams:
            remove_blocks(ged.index[fam], lambda t, v: t == "CHIL" and v == child)
            remove_blocks(rec, lambda t, v: t == "FAMC" and v == fam)
            counts["fathers_unlinked"] += 1
            if values(ged.index[fam], "WIFE"):
                report["notes"].append({"pid": item["child"], "reason": "unlink-father: the family also held a mother, so that link is gone too"})
    elif item["kind"] == "delete-event":
        rec = ged.person(item["pid"])[1]
        tags = set(item["tags"])
        removed = remove_blocks(rec, lambda t, v: t in tags)
        counts["events_removed"] += removed
        if not removed:
            report["skipped"].append({"pid": item["pid"], "reason": "delete-event: no such event"})
    else:
        raise ApplyError("unknown removal kind")


def update_head(ged):
    head = ged.records[0]
    if ged.kind(head) != "HEAD":
        raise ApplyError("no HEAD record")
    dates = [(s, e) for s, e, t, _ in blocks(head) if t == "DATE"]
    if len(dates) != 1:
        raise ApplyError("HEAD does not have exactly one DATE")
    start, end = dates[0]
    ending = "\r\n" if head[start].endswith("\r\n") else "\n"
    head[start] = "1 DATE " + HEAD_DATE + ending
    head.insert(end, "1 NOTE " + HEAD_NOTE + ending)


# ---- self check -------------------------------------------------------------

def problems(ged):
    """Unresolved pointers and one-sided links, as comparable tuples."""
    out = set()
    links = {"HUSB": "FAMS", "WIFE": "FAMS", "CHIL": "FAMC"}
    for n, rec in enumerate(ged.records):
        for line in rec:
            p = parse_line(line)
            if p is None:
                if line.strip():
                    out.add(("unreadable line", n))
                continue
            value = p[3].strip()
            if p[0] and re.match(r"^@[^@#][^@]*@$", value) and value not in ged.index:
                out.add(("pointer", value))
    for xref, rec in ged.index.items():
        kind = ged.kind(rec)
        if kind == "FAM":
            for tag, back in links.items():
                for v in values(rec, tag):
                    if v not in ged.index or xref not in values(ged.index[v], back):
                        out.add(("fam", xref, tag, v))
        elif kind == "INDI":
            for tag, backs in (("FAMS", ("HUSB", "WIFE")), ("FAMC", ("CHIL",))):
                for v in values(rec, tag):
                    if v not in ged.index or not any(xref in values(ged.index[v], b) for b in backs):
                        out.add(("indi", xref, tag, v))
    return out


def single_counts(ged):
    return {(x, t): sum(1 for _, _, tag, _ in blocks(r) if tag == t)
            for x, r in ged.of_kind("INDI") for t in SINGLE}


def self_check(base, data, added):
    out = Gedcom(data)
    new = problems(out) - problems(base)
    if new:
        raise ApplyError("self-check: %d new pointer or link problems" % len(new))
    if len(out.of_kind("INDI")) != len(base.of_kind("INDI")) + added:
        raise ApplyError("self-check: people count is wrong")
    before = single_counts(base)
    for key, n in single_counts(out).items():
        if n > max(1, before.get(key, 0)):
            raise ApplyError("self-check: second birth or death", key[0].strip("@I"))
    return out


def apply(base_bytes, log_path, spec):
    report = {"counts": collections.Counter(), "skipped": [], "notes": []}
    base = Gedcom(base_bytes)
    ged = Gedcom(base_bytes)
    rows = read_log(log_path, spec)
    for key, row in sorted(rows.items()):
        if row.get("reverted") or row.get("verified") is False:
            report["notes"].append({"pid": key[1], "reason": "log row is marked reverted or unverified"})

    def run(pid, step, *args):
        try:
            return step(ged, *args, report)
        except ApplyError as error:
            error.pid = error.pid or pid
            raise

    for item in spec.get("removals", []):
        run(item.get("child") or item.get("pid"), apply_removal, item)
    for entry in sorted(spec.get("people", []), key=lambda x: x["ts"]):
        row = rows[(entry["ts"], entry["pid"], entry["op"])]
        if str(row.get("pid")) != str(entry["to_pid"]):
            raise ApplyError("log row was added to a different person", entry["pid"])
        new = run(entry["pid"], create_person, entry, row)
        run(entry["pid"], link, entry, new)
    for item in sorted(spec.get("facts", []), key=lambda x: x["ts"]):
        run(item["pid"], apply_fact, item, rows[(item["ts"], item["pid"], item["type"])])
    for item in spec.get("marriages", []):
        run(item["a"], apply_marriage, item)
    update_head(ged)
    data = ged.dump()
    out = self_check(base, data, len(spec.get("people", [])))

    for (xref, tag), n in single_counts(out).items():
        pid = xref[2:-1]
        touched = any(pid == x["pid"] for x in spec.get("facts", []))
        if n > 1 and touched:
            report["notes"].append({"pid": pid, "reason": "base already had more than one %s" % tag})
    report["counts"].update({
        "base_people": len(base.of_kind("INDI")), "out_people": len(out.of_kind("INDI")),
        "base_families": len(base.of_kind("FAM")), "out_families": len(out.of_kind("FAM")),
        "preexisting_link_problems": len(problems(base)),
        "approved_people": len(spec.get("people", [])), "approved_facts": len(spec.get("facts", [])),
        "approved_marriages": len(spec.get("marriages", [])), "approved_removals": len(spec.get("removals", [])),
    })
    return data, report


def main(argv=None):
    parser = argparse.ArgumentParser()
    for name in ("base", "log", "spec", "out", "report"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    inputs = {os.path.realpath(x) for x in (args.base, args.log, args.spec)}
    if {os.path.realpath(args.out), os.path.realpath(args.report)} & inputs:
        print("refusing to write over an input", file=sys.stderr)
        return 2
    try:
        with open(args.base, "rb") as handle:
            base = handle.read()
        with open(args.spec, encoding="utf-8") as handle:
            spec = json.load(handle)
        data, report = apply(base, args.log, spec)
        temp = args.out + ".tmp"
        with open(temp, "wb") as handle:
            handle.write(data)
        os.replace(temp, args.out)
        code = 0
    except Exception as error:
        if os.path.exists(args.out):
            os.remove(args.out)
        # Messages from other exceptions can quote record text, so name the type only.
        reason = str(error) if isinstance(error, ApplyError) else type(error).__name__
        report = {"failed": {"pid": getattr(error, "pid", None), "reason": reason}}
        print("FAILED pid=%s: %s" % (report["failed"]["pid"], reason), file=sys.stderr)
        code = 1
    with open(args.report, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
