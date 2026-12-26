#!/usr/bin/env python3
"""Read and (carefully) edit your Ancestry tree through your own signed-in Chrome over CDP.

Library + CLI. Every network call happens inside a tab this process opens itself
(cdp.Tab), so the page's own session cookies are used and never leave the browser.
Parsers are pure functions over HTML/JSON and are unit-tested in test_anc.py.

    export ANC_TREE_ID=000000000          # your tree id, from the tree URL
    python3 anc.py person 100000000001
    python3 anc.py set-fact 100000000002 Death --fact-id 700000000001 \
        --place "Springfield, Sangamon, Illinois, USA" \
        --evidence "..." --confidence high            # dry run; add --apply to save
    python3 anc.py set-fact <pid> Marriage --new --date "..." --spouse <pid>   # add a second Marriage

See README.md for commands, endpoints and failure modes.
"""

import argparse
import base64
import datetime as dt
import html as htmlmod
import json
import os
import re
import sys
import time
import urllib.parse
import zlib
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import paths  # noqa: E402

# Your Ancestry tree id (the number in https://www.ancestry.com/family-tree/tree/<id>/...).
TREE_ID = (os.environ.get("ANC_TREE_ID") or os.environ.get("ANCESTRY_TREE_ID") or "").strip()
ANC = "https://www.ancestry.com"
FS = "https://www.familysearch.org"
NP = "https://www.newspapers.com"
CHANGES = paths.changes_file()


class AncError(RuntimeError):
    pass


class SessionExpired(AncError):
    pass


# --------------------------------------------------------------------------- mini DOM

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}


class Node:
    def __init__(self, tag, attrs=None, parent=None):
        self.tag, self.attrs, self.parent, self.children = tag, dict(attrs or {}), parent, []

    def get(self, name, default=None):
        v = self.attrs.get(name)
        return default if v is None else v

    @property
    def classes(self):
        return (self.attrs.get("class") or "").split()

    def text(self, sep=" "):
        parts = []

        def walk(n):
            for c in n.children:
                if isinstance(c, str):
                    parts.append(c)
                elif c.tag not in ("script", "style", "svg"):
                    walk(c)
        walk(self)
        return re.sub(r"\s+", " ", sep.join(parts)).strip()

    def iter(self):
        for c in self.children:
            if isinstance(c, Node):
                yield c
                yield from c.iter()

    def find_all(self, tag=None, cls=None, id=None, attr=None, pred=None):
        out = []
        for n in self.iter():
            if tag and n.tag != tag:
                continue
            if cls and cls not in n.classes:
                continue
            if id and n.get("id") != id:
                continue
            if attr and (n.get(attr[0]) is None or (len(attr) > 1 and n.get(attr[0]) != attr[1])):
                continue
            if pred and not pred(n):
                continue
            out.append(n)
        return out

    def find(self, **kw):
        r = self.find_all(**kw)
        return r[0] if r else None


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.children.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not None and n.tag != tag:
            n = n.parent
        if n is not None and n.parent is not None:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(s):
    b = _Builder()
    b.feed(s or "")
    b.close()
    return b.root


# --------------------------------------------------------------------------- small helpers

def clean(s):
    if s is None:
        return None
    return re.sub(r"\s+", " ", htmlmod.unescape(str(s))).strip()


def absurl(u, base=ANC):
    if not u:
        return u
    return urllib.parse.urljoin(base + "/", u)


def strip_secrets(o):
    """Drop any key that looks like a credential before printing or logging."""
    if isinstance(o, dict):
        return {k: strip_secrets(v) for k, v in o.items()
                if not re.search(r"token|cookie|session|secret|password|csrf|auth", k, re.I)}
    if isinstance(o, list):
        return [strip_secrets(v) for v in o]
    return o


def no_angle(s):
    """Mirror Ancestry's client sanitize(): strip < and > from strings."""
    return s.replace("<", "").replace(">", "") if isinstance(s, str) else s


def id_list(s):
    return [x for x in re.split(r"[,\s]+", s or "") if x]


def record_ids(url):
    m = re.search(r"/collections/(\d+)/records/(\d+)", url or "")
    return (m.group(1), m.group(2)) if m else (None, None)


# --------------------------------------------------------------------------- Ancestry parsers

def extract_person_data(page_html):
    """The person page embeds its whole model in <script id="person-data" type="application/json">."""
    m = re.search(r'<script[^>]*id="person-data"[^>]*>(.*?)</script>', page_html or "", re.S)
    if not m:
        raise AncError("person-data block not found (signed out, or the page layout changed)")
    raw = m.group(1).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(htmlmod.unescape(raw))


def _rel_person(p, rel=None):
    out = {"pid": str(p.get("Id")), "name": clean(p.get("FullName")),
           "life": clean(p.get("LifeRange")), "living": p.get("IsLiving")}
    if rel:
        out["rel"] = rel
    return out


def summarize_person(pd):
    """Turn the person-data model into the `person` command's output (no hints/notes yet)."""
    person = pd.get("person") or {}
    pc, pr = person.get("PersonCard") or {}, person.get("PersonResearch") or {}
    facts, family_events, sex = [], 0, None
    for f in pr.get("PersonFacts") or []:
        t = f.get("TypeString")
        if t == "Family Event":
            family_events += 1
            continue
        if not f.get("AssertionId"):  # UI-only rows such as BbogDismissal
            continue
        if t == "Gender":
            sex = f.get("Value")
        tgt = f.get("FactTargetPerson") or None
        facts.append({
            "type": t, "fact_id": f.get("AssertionId"),
            "date": clean(f.get("Date")), "place": clean(f.get("Place")),
            "desc": clean(f.get("Description")), "value": clean(f.get("Value")),
            "place_gpids": f.get("PlaceGpids"),
            "sources": f.get("SourceCitationCount"),
            "citation_ids": id_list(f.get("SourceCitationIDs")),
            "with": ({"pid": str(tgt.get("Id") or tgt.get("PersonId") or ""), "name": clean(tgt.get("FullName"))}
                     if isinstance(tgt, dict) else None),
            "alternate": f.get("IsAlternate"), "can_edit": f.get("CanEdit"),
        })
    fam = pr.get("PersonFamily") or {}
    children = []
    for grp in fam.get("Children") or []:
        for c in (grp if isinstance(grp, list) else [grp]):
            children.append(_rel_person(c))
    sources = []
    for s in (pr.get("PersonSources") or []) + (pr.get("UGCPersonSources") or []):
        sources.append({
            "title": clean(s.get("Title")), "citation_id": s.get("CitationId"),
            "record_url": absurl(s.get("ViewRecordUrl")),
            "collection_id": s.get("DatabaseId") or s.get("SourceId"), "record_id": s.get("RecordId") or None,
            "detail": clean(s.get("Detail")),
            "fact_ids": id_list(s.get("AssertionIds")),
            "kind": {0: "record", 1: "tree"}.get(s.get("SourceType"), s.get("SourceType")),
        })
    return {
        "pid": str(pd.get("personId") or ""), "tree_id": str(pd.get("treeId") or TREE_ID),
        "name": clean(pc.get("FullName") or pr.get("PersonFullName")),
        "given": clean(pc.get("Given")), "surname": clean(pc.get("Surname")),
        "sex": sex, "living": pc.get("IsLiving"),
        "facts": facts, "family_event_rows_hidden": family_events,
        "parents": [_rel_person(p, "father") for p in fam.get("Fathers") or []]
                   + [_rel_person(p, "mother") for p in fam.get("Mothers") or []],
        "spouses": [_rel_person(p) for p in fam.get("Spouses") or []],
        "children": children,
        "siblings": [_rel_person(p) for p in fam.get("Siblings") or []],
        "sources": sources,
        "web_links": len(pr.get("PersonWebLinks") or []),
        "media_count": pc.get("MediaItemsCount") or pr.get("MediaItemsCount") or 0,
        "gallery_count": pc.get("GalleryCount") or 0,
        "legacy_note": clean(pc.get("Notes")) or None,
        "comment_count": pc.get("CommentCount") or 0,
        "hint_count": pc.get("HintsCount"),
        "url": f"{ANC}/family-tree/person/tree/{pd.get('treeId') or TREE_ID}/person/{pd.get('personId')}/facts",
    }


def parse_hints_html(body_html):
    """Hint cards from /hintsui-personhints/api/PersonHintsList (pending hints)."""
    root = parse_html(body_html)
    out = []
    for card in root.find_all(tag="section", cls="hintCard"):
        a = card.find(tag="a", cls="hintViewDetails")
        title_el = card.find(tag="h2")
        typ = {"4": "record", "2": "tree", "3": "media"}.get(card.get("data-hinttype"), card.get("data-hinttype"))
        h = {
            "hint_id": card.get("data-hintid"), "kind": typ,
            "title": clean(title_el.text()) if title_el else None,
            "category": (card.find(cls="hintCategory").text() if card.find(cls="hintCategory") else None),
            "collection_id": card.get("data-dbid"), "record_id": card.get("data-objectid"),
            "image_id": card.get("data-recordimage"), "source_gid": card.get("data-sourcegid"),
            "url": absurl(htmlmod.unescape(a.get("href"))) if a and a.get("href") else None,
            "has_access": card.get("data-hasaccess"),
            "fields": [],
        }
        ign = card.find(tag="button", cls="ignoreButton")
        if ign is not None:
            h["ignore_url"] = absurl(htmlmod.unescape(ign.get("data-ignoreurl") or "")) or None
            h["defer_url"] = absurl(htmlmod.unescape(ign.get("data-deferurl") or "")) or None
        if typ == "tree":
            tn = card.find(cls="treeName")
            h["tree_name"] = tn.text() if tn else None
            nm = card.find(tag="a", cls="singleMemberTreeHintTitle")
            h["person_name"] = nm.text() if nm else None
            h["title"] = h["title"] or h["tree_name"]
        for row in card.find_all(tag="tr", cls="quickCompareRow"):
            key = row.find(tag="th")
            vals = [v.text() for v in row.find_all(tag="span", cls="hintRecordValue")]
            tree = row.find(tag="td", cls="hintTreeData")
            st = row.find(cls="hintStatusText")
            h["fields"].append({"field": key.text() if key else None, "record": vals,
                                "tree": tree.text() if tree else None,
                                "status": (st.text() or None) if st else None})
        out.append(h)
    return out


def parse_hint_record_json(j):
    """GET /api/hintsui-api/collection/<db>/record/<rid>: indexed fields of a hinted record."""
    rights = next((f for f in j.get("Features") or [] if f.get("FeatureName") == "ContentRights"), {})
    return {
        "gid": (j.get("Gid") or {}).get("Value"), "image_ids": j.get("ImageIds") or [],
        "fields": [{"label": f.get("Label"), "field": f.get("FieldName"), "value": clean(f.get("Value")),
                    **({"url": absurl(f["Url"])} if f.get("Url") else {})} for f in j.get("Fields") or []],
        "can_view_record": rights.get("HasRecordViewRights"), "can_view_image": rights.get("HasImageViewRights"),
    }


def build_search_url(q):
    """Turn a query dict into an Ancestry search URL.

    Raw Ancestry params (name, birth, death, residence, keyword, gender, ...) pass straight
    through. Convenience keys: first, last, birth_year, birth_place, death_year, death_place,
    residence_place, collection (id), count.
    """
    q = dict(q)
    coll = q.pop("collection", None)
    params = {}
    first, last = q.pop("first", None), q.pop("last", None)
    if first or last:
        params["name"] = f"{first or ''}_{last or ''}"
    for ev in ("birth", "death", "residence", "marriage", "arrival"):
        y, p = q.pop(f"{ev}_year", None), q.pop(f"{ev}_place", None)
        if y or p:
            params[ev] = f"{y or ''}_{(p or '').strip()}"
    params.update({k: v for k, v in q.items() if k not in ("count", "max") and v is not None})
    params["count"] = str(q.get("count") or 20)
    path = f"/search/collections/{coll}/" if coll else "/search/"
    return ANC + path + "?" + urllib.parse.urlencode(params, safe="_,")


def parse_search_html(page_html):
    root = parse_html(page_html)
    rows = []
    lis = root.find_all(tag="li", cls="searchResultRow")
    if any(li.get("data-view") == "desktopResult" for li in lis):  # page renders each row twice
        lis = [li for li in lis if li.get("data-view") == "desktopResult"]
    for li in lis:
        a =li.find(tag="a", cls="global-results-title-link") or li.find(tag="a")
        href = htmlmod.unescape(a.get("href") or "") if a else ""
        href = href.split("#", 1)[0]
        coll, rid = record_ids(href)
        fields = {}
        for tr in li.find_all(tag="tr"):
            th, td = tr.find(tag="th"), tr.find(tag="td")
            if th and td:
                fields[th.text()] = td.text()
        img = li.find(tag="a", cls="view-image-thumbnail")
        cat = li.find(cls="resultCategory")
        badges = [b.text() for b in li.find_all(cls="searchBadge")]
        locked = bool(li.find(pred=lambda n: any("Lock" in c for c in n.classes)))
        rows.append({
            "title": a.text() if a else None, "url": absurl(href),
            "link_type": a.get("data-title-link-type") if a else None,
            "collection_id": coll, "record_id": rid, "category": cat.text() if cat else None,
            "fields": fields, "image_url": absurl(htmlmod.unescape(img.get("href")).split("#", 1)[0]) if img else None,
            "badges": badges, "locked": locked,
            "free": True if any("free" in b.lower() for b in badges) else None,
        })
    return rows


def parse_record_html(page_html):
    root = parse_html(page_html)
    title = root.find(tag="title")
    h1 = root.find(tag="h1")
    fields = []
    cont = root.find(id="recordFieldsContainer")
    if cont:
        dl = cont.find(tag="dl")
        cur = None
        for n in (dl.children if dl else []):
            if not isinstance(n, Node):
                continue
            if n.tag == "dt":
                cur = n.text()
            elif n.tag == "dd" and cur is not None:
                alts = [a.text().strip("[]") for a in n.find_all(cls="altValue")]
                main = n.text()
                for a in n.find_all(cls="altValue"):
                    main = main.replace(a.text(), "").strip()
                fields.append({"label": cur, "field": n.get("data-field-name"), "value": main,
                               **({"alternates": alts} if alts else {})})
                cur = None
    household = []
    tbl = root.find(tag="table", cls="tableHorizontalRuled")
    if tbl:
        heads = [th.text() for th in tbl.find_all(tag="th")]
        for tr in tbl.find_all(tag="tr")[1:]:
            cells = [c.text() for c in tr.children if isinstance(c, Node) and c.tag in ("td", "th")]
            if cells and cells != heads[:len(cells)]:
                household.append(dict(zip(heads, cells)))
    citation = None
    for h in root.find_all(pred=lambda n: n.tag in ("h3", "h4", "h2") and n.text() == "Citation"):
        sec = h.parent.parent if h.parent is not None and h.parent.tag == "header" else h.parent
        body = sec.find(cls="sourceText") if sec else None
        citation = (body.text() if body else "") or None
        break
    img = root.find(tag="a", pred=lambda n: "/imageviewer/collections/" in (n.get("href") or ""))
    img_url = absurl(htmlmod.unescape(img.get("href"))) if img else None
    img_id = re.search(r"/images/([^?/#]+)", img_url).group(1) if img_url else None
    text = root.text()
    locked = not fields and bool(re.search(r"(upgrade|subscribe|join now|start free trial)", text, re.I))
    return {"title": clean(title.text()).replace(" - Ancestry.com", "") if title else None,
            "name": h1.text() if h1 else None, "fields": fields, "household": household,
            "citation": citation, "image_url": img_url, "image_id": img_id, "locked": locked}


def parse_factedit(resp):
    """GET .../factedit/.../assertion/<id> -> the window.getFactEditData object."""
    h = resp.get("html") if isinstance(resp, dict) else resp
    key = "window.getFactEditData = "
    i = (h or "").find(key)
    if i < 0:
        raise AncError("fact edit data not found")
    data, _ = json.JSONDecoder().raw_decode(h[i + len(key):])
    return data


def event_type_id(data, type_name):
    """Map 'Burial' etc. to the add-mode option id ('burial'), as the fact editor does."""
    opts = data.get("newEventOptionsList") or {}
    for lst in ("commonFactsList", "otherFactsList"):
        for o in opts.get(lst) or []:
            if (o.get("value") or "").lower() == type_name.lower():
                return o["key"].replace("event_", "").replace("_", "", 1), o["value"]
    raise AncError(f"unknown fact type {type_name!r} for this person")


def build_fact_payload(data, date=None, place=None, desc=None, place_match=None, add_type=None):
    """Body for POST .../assertion/<id>/save, mirroring factedit.bundle.js handleSave.

    data: parse_factedit() output. place_match: a suggest/v2/place hit whose placeName equals
    `place` (the UI sends {placeName, GPID} when the typed text matches a suggestion exactly).
    add_type: (type_id, display) for a new fact (data must be from assertion 0).
    """
    edit = add_type is None
    orig_loc = data.get("place") or ""
    if edit and data.get("canEdit") and data.get("GPID"):
        orig_loc = {"placeName": orig_loc, "GPID": data["GPID"]}
    if place is None:
        location = orig_loc
    elif place_match and place_match.get("placeName") == place and place_match.get("GPID"):
        location = {"placeName": place, "GPID": place_match["GPID"]}
    else:
        location = place
    et = data.get("eventType") or {}
    preferred = data.get("preferred")
    if not edit:
        tid, display = add_type
        if preferred is None and ((tid == "birth" and data.get("hasBirthEvent"))
                                  or (tid == "death" and data.get("hasDeathEvent")) or tid == "name"):
            preferred = False
    payload = {
        "assertionId": str(data.get("assertionId") or "0"),
        "date": (data.get("date") or "") if date is None else date,
        "description": (data.get("description") or "") if desc is None else desc,
        "eventType": et.get("type") if edit else add_type[0],
        "gender": data.get("gender"),
        "location": location,
        "name": {"givenName": data.get("givenName", "") if edit else "",
                 "surname": data.get("surname", ""), "suffix": data.get("suffix", "")},
        "preferred": preferred,
        "showMap": bool(data.get("showMap", False)),
        "showOnLifeStory": bool(data.get("showOnLifeStory", True)),
        "title": data.get("title", "") if edit else add_type[1],
    }
    if et.get("isRelationship") and edit:
        attached = [s["id"] for s in data.get("spouses") or [] if s.get("attached")]
        payload.update({"isRelationship": True, "originalDate": data.get("date") or "",
                        "originalDescription": data.get("description") or "",
                        "originalLocation": orig_loc,
                        "originalSpouseId": attached[0] if len(attached) == 1 else None,
                        "spouseId": attached[0] if len(attached) == 1 else None})

    def deep(o):
        if isinstance(o, dict):
            return {k: deep(v) for k, v in o.items()}
        return no_angle(o)
    return deep(payload)


def place_text(loc):
    return loc.get("placeName") if isinstance(loc, dict) else loc


def set_marriage_spouse(payload, data, spouse_pid):
    """Point a Marriage save payload at an existing spouse, as the fact editor's spouse picker does.

    data: parse_factedit() output (its `spouses` list holds the people Ancestry offers). The
    original spouse is the one attached when the editor opened, like handleSave's originalSpouseId.
    """
    offered = {str(s.get("id")): s for s in data.get("spouses") or []}
    if str(spouse_pid) not in offered:
        raise AncError(f"{spouse_pid} is not offered as a spouse for this fact; offered: "
                       + (", ".join(f"{k} ({v.get('name')})" for k, v in offered.items()) or "none"))
    attached = [str(s["id"]) for s in data.get("spouses") or [] if s.get("attached")]
    out = dict(payload)
    out.update({"isRelationship": True, "originalDate": data.get("date") or "",
                "originalDescription": data.get("description") or "",
                "originalSpouseId": attached[0] if len(attached) == 1 else None,
                "spouseId": str(spouse_pid)})
    out.setdefault("originalLocation", payload.get("location"))
    return out


def fact_snapshot(f, data=None):
    """Everything needed to re-create a fact by hand: the person-page view plus the editor's citations."""
    snap = dict(f or {})
    if data:
        snap["editor"] = {"date": data.get("date"), "place": data.get("place"), "GPID": data.get("GPID"),
                          "description": data.get("description"), "type": data.get("type"),
                          "preferred": data.get("preferred"),
                          "citations_attached": [{"id": c.get("id"), "title": c.get("title"),
                                                  "databaseId": c.get("databaseId"), "recordId": c.get("recordId")}
                                                 for c in data.get("citations") or [] if c.get("attached")]}
    return snap


UNDELETABLE = ("name", "gender")


def check_deletable(f):
    if not f:
        raise AncError("fact not found")
    if (f.get("type") or "").lower() in UNDELETABLE:
        raise AncError(f"refusing to delete a {f['type']} fact")
    if f.get("can_edit") is False:
        raise AncError(f"fact {f.get('fact_id')} is not editable here")


def facts_except(p, fact_ids=(), drop_citation=None):
    """fact_view list for comparisons, without the given facts; optionally ignoring one citation id."""
    out = []
    for f in p["facts"]:
        if f["fact_id"] in fact_ids:
            continue
        v = fact_view(f)
        v["citation_ids"] = [c for c in f.get("citation_ids") or [] if c != drop_citation]
        out.append(v)
    return out


def sources_view(p, drop=None):
    return [{k: s.get(k) for k in ("citation_id", "title", "collection_id", "record_id", "fact_ids")}
            for s in p["sources"] if s.get("citation_id") != drop]


def family_view(p):
    return {k: sorted(x["pid"] for x in p[k]) for k in ("parents", "spouses", "children", "siblings")}


def find_source(p, citation_id=None, record=None):
    """One source of a person by citation id, or by record id ('rid' or 'db:rid')."""
    if citation_id:
        hits = [s for s in p["sources"] if str(s.get("citation_id")) == str(citation_id)]
    elif record:
        db, _, rid = str(record).rpartition(":")
        hits = [s for s in p["sources"] if str(s.get("record_id")) == rid and (not db or str(s.get("collection_id")) == db)]
    else:
        raise AncError("give --citation-id or --record")
    if len(hits) != 1:
        raise AncError(f"{len(hits)} sources match on {p['pid']}: "
                       + ", ".join(f"{s['citation_id']} {s['title']}" for s in hits))
    return hits[0]


def surname_root(s):
    s = re.sub(r"[^a-z]", "", (s or "").lower())
    for pre in ("mac", "mc", "fitz", "o"):
        if s.startswith(pre) and len(s) - len(pre) >= 4:
            s = s[len(pre):]
            break
    return s


def birth_year(p):
    for f in p["facts"]:
        if f["type"] == "Birth" and not f.get("alternate"):
            m = re.search(r"\b(\d{4})\b", f.get("date") or "")
            if m:
                return int(m.group(1))
    return None


def merge_guard(keep, drop):
    """Reasons two people should not be merged without --force (empty list = looks fine)."""
    out = []
    if keep["pid"] == drop["pid"]:
        out.append("same person")
    a, b = surname_root(keep.get("surname")), surname_root(drop.get("surname"))
    if not a or not b or not (a.startswith(b[:4]) or b.startswith(a[:4])):
        out.append(f"surnames differ ({keep.get('surname')!r} / {drop.get('surname')!r})")
    ya, yb = birth_year(keep), birth_year(drop)
    if ya is None or yb is None:
        out.append(f"birth year missing ({ya} / {yb})")
    elif abs(ya - yb) > 2:
        out.append(f"birth years {ya} and {yb} are more than 2 apart")
    if (keep.get("sex") and drop.get("sex") and keep["sex"] != drop["sex"]):
        out.append(f"sex differs ({keep['sex']} / {drop['sex']})")
    return out


def pick_unlink_card(cards, other_pid, kinds):
    """Edit relationships cards carry data-data {relationshipId, type, parentType, ...}.
    Return the one card for other_pid whose type is in kinds (F/M for parents, H/W for spouses)."""
    hits = [c for c in cards if str(c.get("relationshipId")) == str(other_pid) and c.get("type") in kinds]
    if len(hits) != 1:
        raise AncError(f"{len(hits)} relationship cards for {other_pid} of type {'/'.join(kinds)}; "
                       f"cards: {[(c.get('relationshipId'), c.get('type'), c.get('fullName')) for c in cards]}")
    return hits[0]


def unlink_body(card):
    """POST body of removerelationship, as the Edit relationships Remove button sends it."""
    return {"type": card["type"], "parentType": card["parentType"]}


# -- hint save payload (POST /api/hintsui-api/trees/<tid>/merge/job/upload), read before it is sent

def _tree_pid(node, tree_id):
    for ptr in node.get("EvidencePointers") or []:
        parts = str(ptr).split(":")
        if len(parts) == 3 and parts[1] == "1030" and parts[2] == str(tree_id):
            return parts[0]
    return None


def analyze_hint_upload(payload, pid, tree_id=TREE_ID):
    """Describe what a hint save would write. Pure; see test_anc for the shapes.

    Returns {target, nodes: {node_id: {...}}, new_people, new_facts, fact_updates, cites, new_links}.
    An event/name with an AssertionId and no Date/Place/Description only cites that fact; with
    values it overwrites them; without an AssertionId it is a new fact. A node without a tree
    pointer is a new person. Family links between two tree people already in
    TreeRelationshipsMap are not new.
    """
    nodes = payload.get("Nodes") or {}
    rel = payload.get("TreeRelationshipsMap") or {}
    key = lambda p: f"{p}:1030:{tree_id}"
    ids = {nid: _tree_pid(n, tree_id) for nid, n in nodes.items()}
    target = next((nid for nid, p in ids.items() if p == str(pid)), None) \
        or next((nid for nid, n in nodes.items() if n.get("HintId")), None)
    out = {"target": target, "nodes": {}, "new_people": [], "new_facts": [], "fact_updates": [],
           "cites": [], "new_links": []}
    for nid, n in nodes.items():
        tp = ids[nid]
        names = [" ".join(x for x in (nm.get("Given"), nm.get("Surname")) if x) for nm in n.get("Names") or []]
        out["nodes"][nid] = {"tree_pid": tp, "name": names[0] if names else None, "is_target": nid == target}
        if not tp:
            out["new_people"].append({"node": nid, "name": names[0] if names else None})
        for nm in n.get("Names") or []:
            item = {"node": nid, "tree_pid": tp, "type": "Name", "fact_id": nm.get("AssertionId"),
                    "value": " ".join(x for x in (nm.get("Given"), nm.get("Surname"), nm.get("Suffix")) if x)}
            if not nm.get("AssertionId"):
                out["new_facts"].append(item)
            elif nm.get("CiteSource"):
                out["cites"].append(item)  # upload_problems() checks the value against the tree
        for ev in n.get("Events") or []:
            vals = {k: ev[k] for k in ("Date", "Place", "Description") if ev.get(k)}
            item = {"node": nid, "tree_pid": tp, "type": ev.get("Type"), "fact_id": ev.get("AssertionId"),
                    **{k.lower(): v for k, v in vals.items()}, "cite": bool(ev.get("CiteSource"))}
            if ev.get("Relationship"):
                item["with_node"] = (ev["Relationship"] or {}).get("NodeId")
            if not ev.get("AssertionId"):
                out["new_facts"].append(item)
            elif vals:
                out["fact_updates"].append(item)
            elif ev.get("CiteSource"):
                out["cites"].append(item)
        fam = n.get("Family") or {}
        links = [("father", fam.get("Father")), ("mother", fam.get("Mother"))]
        links += [("sibling", s) for s in fam.get("Siblings") or []]
        for fu in fam.get("FamilyUnits") or []:
            links += [("spouse", fu.get("Wife")), ("spouse", fu.get("Husband"))]
            links += [("child", c) for c in fu.get("Children") or []]
        for kind, other in links:
            if not other:
                continue
            a, b = tp, ids.get(other)
            exists = bool(a and b and (key(b) in (rel.get(key(a)) or {}) or key(a) in (rel.get(key(b)) or {})))
            if not exists:
                link = {"from": nid, "to": other, "kind": kind, "from_pid": a, "to_pid": b}
                rev = {"from": other, "to": nid}
                if not any(x["from"] == rev["from"] and x["to"] == rev["to"] for x in out["new_links"]):
                    out["new_links"].append(link)
    return out


def accept_parts(accept):
    """--accept items -> {'merge': {types}, 'cite': {types}, 'alternate': {types}, 'include': {names}}."""
    out = {"merge": set(), "cite": set(), "alternate": set(), "include": set()}
    for a in accept:
        a = a.strip()
        if not a:
            continue
        pref, _, name = a.partition(":") if ":" in a else ("", "", a)
        pref = pref.lower()
        if pref == "":
            out["merge"].add(name.lower())
            out["cite"].add(name.lower())
        elif pref in out:
            out[pref].add(name.lower())
    return out


def upload_problems(an, accept, include_nodes=(), before=None):
    """Why a hint save payload goes beyond --accept (empty list = allowed).

    include_nodes: node ids the caller matched to `include:` items (row id checkbox-<node>).
    before: the target person's `person` output, to tell a real value change from a re-send.
    """
    acc = accept_parts(accept)
    allowed_nodes = {an["target"], *include_nodes}
    probs = []
    for nid, n in an["nodes"].items():
        if nid not in allowed_nodes:
            probs.append(f"would touch {n['name'] or nid} (node {nid}, pid {n['tree_pid'] or 'NEW'}) "
                         "without include:")
    for p in an["new_people"]:
        if p["node"] not in include_nodes:
            probs.append(f"would add a new person {p['name']!r}")
    for f in an["new_facts"]:
        t = (f["type"] or "").lower()
        if f["node"] != an["target"] and f["node"] in include_nodes:
            continue
        if not any(t.startswith(x) for x in acc["merge"] | acc["alternate"]):
            probs.append(f"would add a new {f['type']} fact ({f.get('date') or ''} {f.get('place') or ''})".rstrip())
    old = {x["fact_id"]: x for x in (before or {}).get("facts") or []}
    for f in an["fact_updates"]:
        t = (f["type"] or "").lower()
        if f["node"] != an["target"]:
            continue  # included people: their changes come with the include
        cur = old.get(f["fact_id"])
        changed = cur is None or any(f.get(k) is not None and (cur.get(ck) or "") != f[k]
                                     for k, ck in (("date", "date"), ("place", "place"), ("description", "desc")))
        if changed and not any(t.startswith(x) for x in acc["merge"]):
            probs.append(f"would change {f['type']} fact {f['fact_id']} to {f.get('date')!r} {f.get('place')!r}")
    if before:
        for c in an["cites"]:
            if c["node"] == an["target"] and c["type"] == "Name" and "name" not in acc["merge"] \
                    and clean(c.get("value")) != clean(before.get("name")):
                probs.append(f"would rename {before.get('name')!r} to {c.get('value')!r}")
    for l in an["new_links"]:
        if not ({l["from"], l["to"]} - {an["target"]}) <= set(include_nodes):
            probs.append(f"would link {l['from']} and {l['to']} as {l['kind']}")
    return probs


def describe_upload(an):
    """Plain-words summary of analyze_hint_upload() output."""
    nm = lambda nid: (an["nodes"].get(nid) or {}).get("name") or nid
    lines = []
    for c in an["cites"]:
        lines.append(f"cite the record on {nm(c['node'])}'s {c['type']} (fact {c['fact_id']})")
    for f in an["new_facts"]:
        lines.append(f"ADD {f['type']} on {nm(f['node'])}: {f.get('date') or ''} {f.get('place') or ''} "
                     f"{f.get('description') or f.get('value') or ''}".rstrip())
    for f in an["fact_updates"]:
        lines.append(f"CHANGE {nm(f['node'])}'s {f['type']} (fact {f['fact_id']}) to "
                     f"{f.get('date') or ''} {f.get('place') or ''}".rstrip())
    for p in an["new_people"]:
        lines.append(f"ADD NEW PERSON {p['name']}")
    for l in an["new_links"]:
        lines.append(f"LINK {nm(l['from'])} and {nm(l['to'])} ({l['kind']})")
    return lines


# --------------------------------------------------------------------------- FamilySearch / Newspapers parsers

def build_fs_search_url(q, count=10):
    params = {"count": str(q.pop("count", count)), "offset": "0", "m.queryRequireDefault": "on"}
    alias = {"first": "q.givenName", "last": "q.surname", "birth_place": "q.birthLikePlace",
             "death_place": "q.deathLikePlace", "residence_place": "q.residencePlace",
             "collection": "f.collectionId", "spouse_first": "q.spouseGivenName",
             "spouse_last": "q.spouseSurname", "father_first": "q.fatherGivenName",
             "mother_first": "q.motherGivenName"}
    for k, v in q.items():
        if v is None:
            continue
        if k in ("birth_year", "death_year", "residence_year", "marriage_year"):
            ev = {"birth_year": "birthLikeDate", "death_year": "deathLikeDate",
                  "residence_year": "residenceDate", "marriage_year": "marriageLikeDate"}[k]
            y = str(v)
            lo, hi = (y.split("-", 1) + [y])[:2] if "-" in y else (y, y)
            params[f"q.{ev}.from"], params[f"q.{ev}.to"] = lo, hi
        else:
            params[alias.get(k, k)] = str(v)
    return "/service/search/hr/v2/personas?" + urllib.parse.urlencode(params)


def _fs_fact_text(f):
    d = ((f.get("date") or {}).get("original")) or ""
    p = ((f.get("place") or {}).get("original")) or ""
    return {"type": (f.get("type") or "").rsplit("/", 1)[-1], "date": d or None, "place": p or None,
            **({"value": f["value"]} if f.get("value") else {})}


def parse_fs_search_json(j):
    rows = []
    for e in j.get("entries") or []:
        g = (e.get("content") or {}).get("gedcomx") or {}
        persons = g.get("persons") or []
        pid = e.get("id")
        principal = next((p for p in persons
                          if any(str(a).endswith(":" + str(pid))
                                 for a in (p.get("identifiers") or {}).get("http://gedcomx.org/Persistent", []))),
                         persons[0] if persons else {})
        disp = principal.get("display") or {}
        title = None
        for sd in g.get("sourceDescriptions") or []:
            for t in sd.get("titles") or []:
                m = re.search(r'"(.+?)"', t.get("value") or "")
                title = m.group(1) if m else t.get("value")
                break
            if title:
                break
        others = [{"name": (p.get("display") or {}).get("name"),
                   "role": (p.get("display") or {}).get("role"),
                   "relationship": next((v.get("text") for f in p.get("fields") or []
                                         if f.get("type", "").endswith("RelationshipToHead")
                                         for v in f.get("values") or []), None)}
                  for p in persons if p is not principal]
        rows.append({
            "ark": f"{FS}/ark:/61903/1:1:{pid}", "persona_id": pid, "score": e.get("score"),
            "collection": title, "name": disp.get("name"), "role": disp.get("role"),
            "birth": " ".join(x for x in (disp.get("birthDate"), disp.get("birthPlace")) if x) or None,
            "death": " ".join(x for x in (disp.get("deathDate"), disp.get("deathPlace")) if x) or None,
            "facts": [_fs_fact_text(f) for f in principal.get("facts") or []],
            "others": others[:12],
        })
    return {"total": j.get("results"), "rows": rows}


def parse_fs_record_html(page_html):
    root = parse_html(page_html)
    tables = []
    for t in root.find_all(tag="table"):
        pairs = []
        for tr in t.find_all(tag="tr"):
            th = tr.find(tag="th")
            tds = [c for c in tr.children if isinstance(c, Node) and c.tag == "td"]
            if th and len(tds) == 1 and not tr.find(tag="table"):
                pairs.append((th.text(), tds[0].text()))
        if pairs:
            tables.append(pairs)
    person = next((dict(p) for p in tables if p and p[0][0] == "Name"), {})
    document = next((dict(p) for p in tables if p and p[0][0] != "Name"), {})
    h1 = root.find(tag="h1")
    img = root.find(tag="a", pred=lambda n: "/ark:/61903/3:" in (n.get("href") or ""))
    cite = None
    for n in root.find_all(pred=lambda n: n.text().startswith("Cite This Record") and len(n.text()) < 1500):
        c = n.text().replace("Cite This Record", "", 1).replace("Copy Citation", "").strip()
        if len(c) > len(cite or ""):
            cite = c
    return {"name": h1.text() if h1 else None, "person": person, "document": document,
            "image_url": absurl(img.get("href"), FS) if img else None, "citation": cite}


def build_np_search_url(keyword, year_from=None, year_to=None, count=10, location=None):
    params = {"keyword": keyword, "entity-types": "page", "product": "1",
              "sort": "score-desc", "start": "*", "count": str(count)}
    if year_from:
        params["date-start"] = str(year_from)
    if year_to or year_from:
        params["date-end"] = str(year_to or year_from)
    if location:
        params["region"] = location
    return "/api/search/query?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


def parse_np_search_json(j):
    rows = []
    for r in j.get("records") or []:
        pub, pg = r.get("publication") or {}, r.get("page") or {}
        rows.append({"publication": pub.get("name"), "location": pub.get("location"),
                     "date": pg.get("date"), "page": pg.get("pageNumber"), "image_id": pg.get("id"),
                     "url": pg.get("viewerUrl") or f"{NP}/image/{pg.get('id')}/"})
    return {"total": j.get("recordCount"), "rows": rows}


def decode_np_paragraphs(compressed):
    """compressedParagraphs from /api/search/hits is base64 raw-DEFLATE JSON."""
    if not compressed:
        return []
    return json.loads(zlib.decompress(base64.b64decode(compressed), -15).decode("utf-8"))


def np_terms(keyword):
    quoted = re.findall(r'"([^"]+)"', keyword)
    rest = re.sub(r'"[^"]+"', " ", keyword).split()
    return [t for t in quoted + rest if t.upper() not in ("AND", "OR", "NOT")]


def np_snippets(paragraphs, terms, width=160, limit=4):
    out = []
    pat = re.compile("|".join(re.escape(t) for t in terms), re.I) if terms else None
    for p in paragraphs:
        txt = p.get("text") or ""
        hits = list(pat.finditer(txt)) if pat else []
        if not hits:
            continue
        found = {h.group(0).lower() for h in hits}
        a = max(0, hits[0].start() - width // 2)
        out.append({"text": ("..." if a else "") + txt[a:a + width].strip() + "...",
                    "terms_in_paragraph": sorted(found), "rect": p.get("rectangle")})
    out.sort(key=lambda s: -len(s["terms_in_paragraph"]))
    return out[:limit]


# --------------------------------------------------------------------------- live session

class Ancestry:
    """One own tab on ancestry.com. All requests go through the page (its cookies), ~1/s."""

    def __init__(self, tab=None):
        import cdp
        self._cdp = cdp
        self.tab = tab or cdp.Tab()
        self.user_id = None
        self._on_ancestry = False
        if not TREE_ID:
            self.close()
            raise AncError("no tree id: set ANC_TREE_ID to your Ancestry tree id")

    def close(self):
        self.tab.close()

    def __enter__(self):
        return self

    def __exit__(self, *e):
        self.close()

    # -- plumbing
    def ensure(self, url=None):
        if url or not self._on_ancestry:
            self.tab.goto(url or f"{ANC}/family-tree/tree/{TREE_ID}/family", settle=1.5)
            self._on_ancestry = True
            self.check_session()
        if not self.user_id:
            self.user_id = self.tab.js("(window.ancestry && window.ancestry.userId) || ''") or None

    def check_session(self):
        href = self.tab.js("location.href") or ""
        title = self.tab.js("document.title") or ""
        if re.search(r"/account/signin|/secure/login|signin", href, re.I) or "Sign In" in title:
            raise SessionExpired("Ancestry session is signed out; sign in again in that Chrome")
        if re.search(r"access denied|error 21", title, re.I):
            raise AncError("Ancestry blocked the request (Access denied)")

    def get(self, path, as_json=True):
        self.ensure()
        r = self.tab.fetch_json(absurl(path)) if as_json else self._get_text(absurl(path))
        if r["status"] in (401, 403):
            raise SessionExpired(f"HTTP {r['status']} for {path}")
        if r["status"] == 429:
            raise AncError("rate limited by Ancestry (HTTP 429); wait and retry")
        if r["status"] >= 400:
            raise AncError(f"HTTP {r['status']} for {path}: {(r.get('text') or '')[:200]}")
        return r["json"] if as_json else r["text"]

    def _get_text(self, url):
        self.tab.throttle()
        return self.tab.js(f"fetch({json.dumps(url)}, {{credentials:'include'}}).then(async r => "
                           "({status: r.status, text: await r.text()}))")

    def post(self, path, body, method="POST"):
        self.ensure()
        r = self.tab.fetch_json(absurl(path), method=method, body=body)
        if r["status"] in (401, 403):
            raise SessionExpired(f"HTTP {r['status']} for {path}")
        return r

    # -- reads
    def person_model(self, pid):
        return extract_person_data(self.get(f"/family-tree/person/tree/{TREE_ID}/person/{pid}/facts", as_json=False))

    def annotations(self, pid):
        j = self.get(f"/api/treesui-list/trees/{TREE_ID}/persons/{pid}/annotations")
        return j if isinstance(j, list) else (j or {}).get("Annotations") or []

    def hints(self, pid):
        j = self.get(f"/hintsui-personhints/api/PersonHintsList?treeId={TREE_ID}&personId={pid}"
                     "&pagename=PersonHints&pubHistoryId=")
        body = ((j or {}).get("html") or {}).get("body") or ""
        return parse_hints_html(body)

    def person(self, pid, with_hints=True):
        pd = self.person_model(pid)
        if not self.user_id:
            self.user_id = pd.get("userId")
        p = summarize_person(pd)
        ann = self.annotations(pid)
        p["notes"] = {"stickies": [{"id": a.get("id"), "title": clean(a.get("title")),
                                    "content": clean(a.get("content"))} for a in ann],
                      "legacy_note": p.pop("legacy_note")}
        p["notes_count"] = len(ann) + (1 if p["notes"]["legacy_note"] else 0)
        if with_hints:
            hs = self.hints(pid)
            p["hints_unreviewed"] = [{k: h[k] for k in ("hint_id", "kind", "title", "category", "url")} for h in hs]
            p["hint_count"] = len(hs)
        return p

    def hint_details(self, pid, max_records=10):
        hs = self.hints(pid)
        n = 0
        for h in hs:
            if h["kind"] == "record" and h["collection_id"] and h["record_id"] and n < max_records:
                n += 1
                try:
                    h["record"] = parse_hint_record_json(
                        self.get(f"/api/hintsui-api/collection/{h['collection_id']}/record/{h['record_id']}"))
                except AncError as e:
                    h["record"] = {"error": str(e)}
        return hs

    def search(self, q):
        q = dict(q)
        n = int(q.get("max") or q.get("count") or 10)
        records_only = q.pop("records_only", False)
        url = build_search_url(q)
        rows = parse_search_html(self.get(url, as_json=False))
        if records_only:
            rows = [r for r in rows if r["record_id"]]
        return {"url": url, "rows": rows[:n]}

    def record(self, url, shot=None):
        self.ensure(absurl(url))
        page = self.tab.js("document.documentElement.outerHTML")
        rec = parse_record_html(page)
        rec["url"] = absurl(url)
        rec["collection_id"], rec["record_id"] = record_ids(url)
        if rec["collection_id"] and rec["record_id"]:
            try:
                j = self.get(f"/api/hintsui-api/collection/{rec['collection_id']}/record/{rec['record_id']}")
                r2 = parse_hint_record_json(j)
                rec["can_view_record"], rec["can_view_image"] = r2["can_view_record"], r2["can_view_image"]
                if not rec["fields"]:
                    rec["fields"] = r2["fields"]
            except AncError:
                pass
        if shot:
            if rec["image_url"]:
                self.tab.goto(rec["image_url"], settle=2)
                self.check_session()
                rec["image_loaded"] = wait_image(self.tab)
            self.tab.screenshot(shot)
            rec["screenshot"] = shot
        return rec

    # -- edits
    def factedit(self, pid, assertion_id):
        self.ensure()
        uid = self.user_id
        return parse_factedit(self.get(f"/family-tree/person/factedit/user/{uid}/tree/{TREE_ID}"
                                       f"/person/{pid}/assertion/{assertion_id}" + ("?" if str(assertion_id) == "0" else "")))

    def place_suggest(self, text):
        uid = self.user_id
        r = self.get(f"/family-tree/person/suggest/v2/place?treeId={TREE_ID}&tad=none&userId={uid}"
                     f"&term={urllib.parse.quote(text)}")
        return next((x for x in r or [] if x.get("placeName") == text), None)


IMG_READY_JS = ("[...document.querySelectorAll('img,canvas')].some(e => e.offsetParent && "
                "(e.tagName==='CANVAS' ? e.width>800 : (e.complete && e.naturalWidth>800)) && "
                "e.getBoundingClientRect().width>500)")


def wait_image(tab, timeout=25):
    """Viewers draw the scan after load; poll until a large image/canvas is visible."""
    ok = tab.wait_for(IMG_READY_JS, timeout=timeout)
    time.sleep(2)  # let tiles finish painting
    return ok


def fact_view(f):
    if not f:
        return None
    return {k: f.get(k) for k in ("type", "fact_id", "date", "place", "desc", "value")}


def log_change(entry):
    """Append one JSON line with a single write() on an O_APPEND fd (other processes append too)."""
    line = (json.dumps(strip_secrets(entry), ensure_ascii=False, default=str) + "\n").encode("utf-8")
    fd = os.open(CHANGES, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------- edit operations

def _fact_line(f):
    return f"{f['fact_id']} ({f.get('date')} / {f.get('place')}" + (
        f" / with {f['with'].get('name')}" if f.get("with") else "") + ")"


def pick_set_fact_target(facts, ftype, fact_id=None, new=False):
    """The fact set-fact edits, or None to add one.

    --fact-id edits exactly that fact; --new always adds; with neither it adds only when the
    person has no fact of that type, and otherwise refuses (it used to edit the existing one,
    which silently overwrote marriages and residences).
    """
    if fact_id and new:
        raise AncError("pass --fact-id (edit) or --new (add), not both")
    same = [f for f in facts if (f["type"] or "").lower() == ftype.lower()]
    if fact_id:
        target = next((f for f in facts if f["fact_id"] == str(fact_id)), None)
        if not target:
            raise AncError(f"fact {fact_id} not found")
        if (target["type"] or "").lower() != ftype.lower():
            raise AncError(f"fact {fact_id} is a {target['type']} fact, not {ftype}")
        return target
    if new or not same:
        return None
    raise AncError(f"{len(same)} existing {ftype} fact(s): " + ", ".join(_fact_line(f) for f in same)
                   + f". Pass --fact-id <id> to edit one, or --new to add another {ftype}")


def new_fact_id(resp, before_ids, after_facts, ftype):
    """Id of the fact an add created. AttributeIds is ['id'] for most types but [['id']] for
    a Marriage with a spouse (seen 2026-11-01), so flatten it; fall back to the one new fact of
    that type in the re-read."""
    ids, stack = [], [resp.get("AttributeIds") or []]
    while stack:
        x = stack.pop(0)
        if isinstance(x, list):
            stack[:0] = x
        elif x not in (None, ""):
            ids.append(str(x))
    after_ids = {f["fact_id"] for f in after_facts}
    for i in ids:
        if i in after_ids:
            return i
    fresh = [f["fact_id"] for f in after_facts if f["fact_id"] not in before_ids
             and (f["type"] or "").lower() == ftype.lower()]
    return fresh[0] if len(fresh) == 1 else (ids[0] if ids else None)


def _fact_key(f):
    return (fact_view(f), (f.get("with") or {}).get("pid"), sorted(f.get("citation_ids") or []))


def set_fact_problems(before_facts, after_facts, new_id, want, adding, spouse=None,
                      before_family=None, after_family=None):
    """Everything wrong after a set-fact save. Any other fact that changed or vanished, or an
    unexpected extra fact, is a problem."""
    problems = []
    after = next((f for f in after_facts if f["fact_id"] == new_id), None) if new_id else None
    if not after:
        problems.append("fact not found after save")
    else:
        for k in ("date", "place", "desc"):
            if (after[k] or "") != (want[k] or ""):
                problems.append(f"{k} {after[k]!r} != {want[k]!r}")
        if spouse and str((after.get("with") or {}).get("pid") or "") != str(spouse):
            problems.append(f"fact is linked to {after.get('with')}, not {spouse}")
        if adding and new_id in {f["fact_id"] for f in before_facts}:
            problems.append(f"add returned the existing fact {new_id}: an existing fact was overwritten")
    before_ids = {f["fact_id"] for f in before_facts}
    skip = {new_id} if not adding or new_id not in before_ids else set()  # an add must leave every old fact alone
    before_by = {f["fact_id"]: f for f in before_facts if f["fact_id"] not in skip}
    after_by = {f["fact_id"]: f for f in after_facts if f["fact_id"] not in skip}
    for fid, f in before_by.items():
        if fid not in after_by:
            problems.append(f"other fact vanished: {f['type']} {_fact_line(f)}")
        elif _fact_key(after_by[fid]) != _fact_key(f):
            problems.append(f"other fact changed: {f['type']} {_fact_line(f)} -> {_fact_line(after_by[fid])}")
    for fid, f in after_by.items():
        if fid not in before_by:
            problems.append(f"unexpected extra fact: {f['type']} {_fact_line(f)}")
    if before_family is not None and after_family is not None and before_family != after_family:
        problems.append(f"family links changed: {before_family} -> {after_family}")
    return problems


def op_set_fact(a, pid, ftype, date=None, place=None, desc=None, fact_id=None, apply=False,
                evidence=None, confidence=None, autorevert=True, spouse=None, new=False):
    before_p = a.person(pid, with_hints=False)
    try:
        target = pick_set_fact_target(before_p["facts"], ftype, fact_id, new)
    except AncError as e:
        raise AncError(f"{pid} {before_p['name']}: {e}")
    same_before = [{**fact_view(f), "with": f.get("with")} for f in before_p["facts"]
                   if (f["type"] or "").lower() == ftype.lower()]
    if target and target.get("can_edit") is False:
        raise AncError(f"fact {target['fact_id']} is not editable here")
    data = a.factedit(pid, target["fact_id"] if target else 0)
    add_type = None if target else event_type_id(data, ftype)
    match = a.place_suggest(place) if place else None
    payload = build_fact_payload(data, date=date, place=place, desc=desc, place_match=match, add_type=add_type)
    if spouse:
        if not ((data.get("eventType") or {}).get("isRelationship") or (add_type and add_type[0] == "marriage")):
            raise AncError(f"--spouse only applies to Marriage-type facts, not {ftype}")
        payload = set_marriage_spouse(payload, data, spouse)
    want = {"date": payload["date"], "place": place_text(payload["location"]), "desc": payload["description"]}
    plan = {"op": "set-fact", "pid": pid, "name": before_p["name"], "mode": "edit" if target else "add",
            "before": {**(fact_view(target) or {}), "with": (target or {}).get("with")} if target else None,
            "same_type_before": same_before,
            "will_send": payload, "place_matched_suggestion": bool(match)}
    if not apply:
        plan["dry_run"] = True
        return plan
    r = a.post(data["saveAssertionUrl"], payload)
    resp = r.get("json") or {}
    if r["status"] >= 400 or resp.get("ErrorCode"):
        raise AncError(f"save failed: HTTP {r['status']} {strip_secrets(resp) or r.get('text')}")
    time.sleep(1.5)
    after_p = a.person(pid, with_hints=False)
    new_id = target["fact_id"] if target else new_fact_id(
        resp, {f["fact_id"] for f in before_p["facts"]}, after_p["facts"], ftype)
    after = next((f for f in after_p["facts"] if f["fact_id"] == new_id), None)
    problems = set_fact_problems(before_p["facts"], after_p["facts"], new_id, want, adding=not target,
                                 spouse=spouse, before_family=family_view(before_p),
                                 after_family=family_view(after_p))
    result = {**plan, "after": fact_view(after), "verified": not problems, "problems": problems}
    result.pop("dry_run", None)
    if problems and target and autorevert:
        rv = build_fact_payload(data)  # the exact original values
        a.post(data["saveAssertionUrl"], rv)
        time.sleep(1.5)
        back = next((f for f in a.person(pid, with_hints=False)["facts"] if f["fact_id"] == new_id), None)
        result["reverted"] = True
        result["after_revert"] = fact_view(back)
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before_p["name"], "op": "set-fact",
                "fact_type": ftype, "mode": plan["mode"], "fact_id": new_id, "before": fact_view(target),
                "same_type_before": same_before, "after": fact_view(after),
                "verified": not problems, "problems": problems, "reverted": result.get("reverted", False),
                "evidence": evidence, "confidence": confidence, "request": payload})
    return result


def op_add_note(a, pid, text, title=None, apply=False, evidence=None, confidence=None):
    p = a.person(pid, with_hints=False)
    body = {"title": no_angle(title or text.split(":", 1)[0][:60] or "Research note"),
            "content": no_angle(text).replace("\n", "<br>")}
    plan = {"op": "add-note", "pid": pid, "name": p["name"], "kind": "stickie (person annotation)",
            "before": p["notes"], "will_send": body}
    if not apply:
        return {**plan, "dry_run": True}
    r = a.post(f"/api/treesui-list/trees/{TREE_ID}/person/{pid}/create/annotation", body)
    j = r.get("json") or {}
    if r["status"] >= 400 or j.get("statusCode") not in (200, None):
        raise AncError(f"create annotation failed: HTTP {r['status']} {strip_secrets(j)}")
    time.sleep(1)
    after = a.person(pid, with_hints=False)["notes"]
    ok = any((n.get("content") or "").startswith(clean(text)[:40]) for n in after["stickies"])
    res = {**plan, "after": after, "verified": ok, "id": (j.get("data") or {}).get("id")}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": p["name"], "op": "add-note",
                "before": plan["before"], "after": after, "verified": ok, "evidence": evidence,
                "confidence": confidence, "request": body})
    return res


REL_BUTTON = {"father": "addFatherCalloutBtn", "mother": "addMotherCalloutBtn", "spouse": "addSpouseCalloutBtn",
              "son": "addSonCalloutBtn", "daughter": "addDaughterCalloutBtn",
              "brother": "addBrotherCalloutBtn", "sister": "addSisterCalloutBtn"}


def op_add_person(a, pid, rel, first, last, sex=None, living=False, bdate=None, bplace=None,
                  ddate=None, dplace=None, other_parent=None, apply=False, evidence=None, confidence=None):
    """Drive Ancestry's own Add person form (so parent sets, places and ids match the app)."""
    before = a.person(pid, with_hints=False)
    t = a.tab
    a.ensure(f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{pid}/facts")
    t.conn.call("Network.enable")
    t.js("document.querySelector('#addFamilyBtn').click()")
    btn = REL_BUTTON[rel]
    if not t.wait_for(f"!!document.getElementById('{btn}')", timeout=10):
        raise AncError(f"no '{rel}' option in Add family for {pid} (e.g. that parent already exists)")
    t.js(f"document.getElementById('{btn}').click()")
    if not t.wait_for("!!document.getElementById('fname')", timeout=15):
        raise AncError("Add person form did not open")
    time.sleep(1)

    def type_into(el_id, text):
        if text is None:
            return
        t.js(f"(()=>{{const e=document.getElementById('{el_id}'); e.focus(); e.select && e.select();}})()")
        t.conn.call("Input.insertText", {"text": text})
        t.js(f"document.getElementById('{el_id}').blur()")
        time.sleep(0.3)

    type_into("fname", first)
    type_into("lname", last)
    if sex:
        gid = {"m": "m_genderMale", "f": "m_genderFemale", "u": "m_genderPerson"}[sex[0].lower()]
        t.js(f"document.getElementById('{gid}') && document.getElementById('{gid}').click()")
    t.js(f"document.getElementById('{'livingRadio' if living else 'deceasedRadio'}')?.click()")
    type_into("bdate", bdate)
    type_into("bplace", bplace)
    if not living:
        type_into("ddate", ddate)
        type_into("dplace", dplace)
    if other_parent:
        op = int(other_parent)
        ok = t.js("(()=>{const rs=[...document.querySelectorAll('input[name=parentSet]')]; if(!rs.length) return 'none';"
                  f"const r=rs.find(r=>r.value.includes('Id\":\"{op}\"')); if(!r) return 'nomatch';"
                  "r.click(); return (r.labels&&r.labels[0]) ? r.labels[0].innerText : r.id})()")
        if ok in ("none", "nomatch"):
            raise AncError(f"could not select other parent {other_parent} in the form ({ok})")
    form = t.js("(()=>{const f=document.getElementById('addNewForm')||document.querySelector('form');"
                "const o={}; for (const e of f.elements){ if(!e.name) continue;"
                " if((e.type==='radio'||e.type==='checkbox') && !e.checked) continue;"
                " o[e.name]= e.tagName==='SELECT' ? (e.options[e.selectedIndex]||{}).text"
                "  : (e.name==='parentSet' && e.labels && e.labels[0]) ? e.labels[0].innerText : e.value } return o})()")
    plan = {"op": f"add-{rel}", "pid": pid, "name": before["name"], "form_values": form}
    if not apply:
        t.js("document.getElementById('cancelAddNew') && document.getElementById('cancelAddNew').click()")
        return {**plan, "dry_run": True}
    t.conn.events.clear()
    t.js("document.getElementById('saveAddNew').click()")
    new_pid, end = None, time.time() + 25
    while time.time() < end and not new_pid:
        t.conn.pump(0.5)
        for e in t.conn.events:
            if e["method"] == "Network.responseReceived" and "/addperson" in e["params"]["response"]["url"]:
                try:
                    body = t.conn.call("Network.getResponseBody", {"requestId": e["params"]["requestId"]})
                    new_pid = str(json.loads(body.get("body") or "{}").get("newPid") or "") or None
                except Exception:
                    pass
    time.sleep(2)
    after = a.person(pid, with_hints=False)
    fam = after["parents"] + after["spouses"] + after["children"] + after["siblings"]
    ok = bool(new_pid) and any(x["pid"] == new_pid for x in fam)
    newp = a.person(new_pid, with_hints=False) if new_pid else None
    res = {**plan, "new_pid": new_pid, "verified": ok,
           "new_person": {k: newp[k] for k in ("name", "sex", "facts")} if newp else None}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": f"add-{rel}",
                "before": {"family_pids": [x["pid"] for x in before["parents"] + before["spouses"]
                                           + before["children"] + before["siblings"]]},
                "after": {"new_pid": new_pid, "new_person": res["new_person"]}, "verified": ok,
                "evidence": evidence, "confidence": confidence, "request": form})
    return res


def op_link_existing(a, pid, rel, existing_pid, apply=False, evidence=None, confidence=None):
    """Link someone already in the tree as father/mother/spouse ('From your tree' in the form)."""
    if rel not in ("father", "mother", "spouse"):
        raise AncError("link-existing supports father, mother, spouse (child needs the parent-set UI)")
    before = a.person(pid, with_hints=False)
    other = a.person(existing_pid, with_hints=False)
    code = {"father": "f", "mother": "m", "spouse": "h"}[rel]
    uid = a.user_id
    store = a.get(f"/family-tree/person/addedit/user/{uid}/tree/{TREE_ID}/person/{pid}/add?rel={code}")
    data = json.loads(store["data"]) if isinstance(store.get("data"), str) else store.get("data")
    sug = a.get(absurl(data["chooseExistingUrl"]) + "&term=" + urllib.parse.quote(other["name"] or ""))
    item = next((s for s in sug or [] if str(s.get("PID")) == str(existing_pid)), None)
    if not item:
        raise AncError(f"{existing_pid} ({other['name']}) not offered by Ancestry's picker for {pid}")
    body = {"person": {"personId": str(pid), "treeId": TREE_ID, "userId": uid},
            "type": {"father": "Father", "mother": "Mother", "spouse": "Spouse"}[rel],
            "values": {"apmFindExistingPerson": item}}
    plan = {"op": "link-existing", "rel": rel, "pid": pid, "name": before["name"],
            "existing": {"pid": existing_pid, "name": other["name"]}, "will_send": body}
    if not apply:
        return {**plan, "dry_run": True}
    r = a.post(data["addPersonUrl"], body)
    if r["status"] >= 400:
        raise AncError(f"link failed: HTTP {r['status']}")
    time.sleep(1.5)
    after = a.person(pid, with_hints=False)
    ok = any(x["pid"] == str(existing_pid) for x in after["parents"] + after["spouses"])
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "link-existing",
                "before": {"parents": before["parents"], "spouses": before["spouses"]},
                "after": {"parents": after["parents"], "spouses": after["spouses"]}, "verified": ok,
                "evidence": evidence, "confidence": confidence, "request": body})
    return {**plan, "verified": ok, "after": {"parents": after["parents"], "spouses": after["spouses"]}}


EVAL_JS_ROWS = r"""(()=>{
 const p=[...document.querySelectorAll('.sidebarResizable')].find(x=>x.offsetParent);
 if(!p) return null;
 const rows=[...p.querySelectorAll('input[type=checkbox]')].filter(c=>!/switch/.test(c.className)).map(c=>{
   let r=c.closest('tr,li,[class*=Row],[class*=row]')||c.parentElement;
   return {id:c.id, checked:c.checked, disabled:c.disabled, label:(r.innerText||'').replace(/\s+/g,' ').trim().slice(0,200)}});
 const buttons=[...p.querySelectorAll('button')].map(b=>(b.innerText||'').trim()).filter(Boolean);
 return {text:p.innerText.slice(0,4000), rows, buttons};
})()"""


def hint_row_kind(row_id):
    """Compare-screen checkbox ids: checkbox-<Fact>-<n> (merge fact), cite-<..> (cite source),
    alternate-<..> (save as alternate), checkbox-<n>:<n> (include a related person)."""
    if row_id.startswith("cite-"):
        return "cite"
    if row_id.startswith("alternate-"):
        return "alternate"
    if re.match(r"checkbox-\d+:\d+", row_id):
        return "include"
    return "merge"


def hint_row_fact(label):
    s = re.sub(r"^\s*Merge this fact\s+", "", label or "")
    m = re.match(r"Include\s+(.*?)\s+Add:", s)
    if m:
        return m.group(1)
    m = re.match(r"(.*?)\s+(?:Different\b|Same\b|New\b|DIFFERENT\b|SAME\b|NEW\b|Date:|Place:|Description:)", s)
    return m.group(1) if m else s[:60].strip()


def next_hint_click(rows, accept, seen_states=None):
    """One step of setting the compare screen: the id of the first enabled row whose checked
    state differs from hint_row_keep(), or None when settled. Ancestry re-renders the panel
    after a click (ids change, rows appear and vanish, an unticked cite can tick a spouse
    include), so callers re-read rows after every click. A repeated state means it cycles:
    returns None and the caller relies on the save-payload check instead."""
    state = tuple((r["id"], r["checked"]) for r in rows)
    if seen_states is not None:
        if state in seen_states:
            return None
        seen_states.add(state)
    for r in rows:
        if r.get("id") and not r.get("disabled") and r["checked"] != hint_row_want(r, rows, accept):
            return r["id"]
    return None


def row_node(row_id):
    """Upload node a cite-/alternate- row belongs to ('cite-4:99person-name' -> '4:99')."""
    m = re.match(r"(?:cite|alternate)-(\d+:\d+)", row_id or "")
    return m.group(1) if m else None


def hint_row_want(row, rows, accept):
    """hint_row_keep(), except that cite/alternate rows of a related person (they appear once
    that person's include box is ticked) stay unticked unless that person was include:d."""
    nodes = [row_node(r["id"]) for r in rows if row_node(r["id"])]
    node = row_node(row["id"])
    if node and nodes and node != nodes[0] and node not in include_nodes_for(rows, accept):
        return False
    return hint_row_keep(row["id"], row["label"], accept)


def include_nodes_for(rows, accept):
    """Upload node ids ('4:99') of the include rows the caller asked for (row id checkbox-<node>)."""
    out = []
    for r in rows:
        m = re.match(r"checkbox-(\d+:\d+)$", r.get("id") or "")
        if m and hint_row_keep(r["id"], r["label"], accept):
            out.append(m.group(1))
    return out


def hint_row_keep(row_id, label, accept):
    """True if this checkbox should end up checked.

    accept items: 'Birth' keeps the merge + cite boxes of facts whose name starts with Birth;
    'cite:Name' keeps only the citation; 'alternate:Name' saves as alternate;
    'include:Charles DOIRON' adds that related person. Everything else is unchecked.
    """
    kind, fact = hint_row_kind(row_id), hint_row_fact(label).lower()
    for a in accept:
        a = a.strip().lower()
        pref, _, name = a.partition(":") if ":" in a else ("", "", a)
        if not fact.startswith(name):
            continue
        if pref == "" and kind in ("merge", "cite"):
            return True
        if pref == kind:
            return True
    return False


def op_attach_hint(a, pid, hint_id, accept=(), apply=False, evidence=None, confidence=None):
    """Accept a record hint through Ancestry's own Evaluate -> Yes -> compare/save screen.

    The checkboxes are moved one click at a time towards hint_row_keep(accept), re-reading the
    panel after each click (Ancestry re-renders it and can tick other boxes). Then "Save to
    tree" is clicked with the tab's requests paused: the upload body is read and checked by
    upload_problems(). Dry run (or any problem): the request is failed, nothing is saved, and
    `would_save` says in words what Ancestry would have written. --apply: it is sent only if
    it stays inside --accept, then the person is re-read and compared.
    """
    before = a.person(pid, with_hints=False)
    t = a.tab
    a.ensure(f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{pid}/hints")
    if not t.wait_for(f"!!document.querySelector('.hintCard[data-hintid=\"{hint_id}\"]')", timeout=20):
        raise AncError(f"hint {hint_id} not in the pending list for {pid}")
    t.js(f"[...document.querySelector('.hintCard[data-hintid=\"{hint_id}\"]').querySelectorAll('a,button')]"
         ".find(b=>/^Review$/i.test(b.innerText.trim())).click()")
    if not t.wait_for("[...document.querySelectorAll('.sidebarResizable button')].some(b=>b.innerText.trim()==='Yes')",
                      timeout=25):
        raise AncError("Evaluate panel did not open")
    t.js("[...document.querySelectorAll('.sidebarResizable button')].find(b=>b.innerText.trim()==='Yes').click()")
    t.wait_for("[...document.querySelectorAll('.sidebarResizable input[type=checkbox]')].filter(c=>!/switch/.test(c.className)).length>0",
               timeout=25)
    time.sleep(1.5)
    close = "document.querySelector('.sidebarResizable .sidebarCloseBtn')?.click()"
    rows0 = (t.js(EVAL_JS_ROWS) or {}).get("rows", [])
    seen, clicks = set(), []
    for _ in range(30):
        rows = (t.js(EVAL_JS_ROWS) or {}).get("rows", [])
        cid = next_hint_click(rows, accept, seen)
        if not cid:
            break
        hit = t.js(f"(()=>{{const p=[...document.querySelectorAll('.sidebarResizable')].find(x=>x.offsetParent);"
                   f"const c=[...p.querySelectorAll('input[type=checkbox]')].find(c=>c.id==={json.dumps(cid)});"
                   "if(!c) return false; c.click(); return true})()")
        clicks.append({"id": cid, "clicked": bool(hit)})
        time.sleep(0.8)
    rows = (t.js(EVAL_JS_ROWS) or {}).get("rows", [])
    view = lambda rs: [{"id": r["id"], "kind": hint_row_kind(r["id"]), "fact": hint_row_fact(r["label"]),
                        "checked": r["checked"], "want": hint_row_want(r, rs, accept)} for r in rs]
    unsettled = [r for r in view(rows) if r["checked"] != r["want"]]
    inc = include_nodes_for(rows, accept)
    verdict = {}

    def decide(url, body):
        try:
            payload = json.loads(body or "")
        except ValueError:
            verdict["problems"] = ["upload body unreadable"]
            return False
        an = analyze_hint_upload(payload, pid)
        verdict.update(analysis=an, would_save=describe_upload(an),
                       problems=upload_problems(an, accept, inc, before))
        return apply and not verdict["problems"]

    save_js = ("[...[...document.querySelectorAll('.sidebarResizable')].find(x=>x.offsetParent)"
               ".querySelectorAll('button')].find(b=>/^Save to tree$/i.test(b.innerText.trim())).click()")
    try:
        caught = t.intercept(save_js, "/merge/job/upload", decide, timeout=30, abort_others=not apply)
    except RuntimeError as e:
        t.js(close)
        raise AncError(f"{e}; nothing saved")
    plan = {"op": "attach-hint", "pid": pid, "name": before["name"], "hint_id": hint_id,
            "compare_rows_initial": view(rows0), "clicks": clicks, "compare_rows_final": view(rows),
            "unsettled_rows": unsettled, "include_nodes": inc,
            "would_save": verdict.get("would_save"), "problems": verdict.get("problems")}
    if not caught:
        t.js(close)
        raise AncError("Save to tree sent no upload request; nothing saved")
    if not apply or verdict.get("problems"):
        time.sleep(1)
        t.js(close)
        if apply:
            raise AncError("refused, nothing saved: " + "; ".join(verdict["problems"]))
        return {**plan, "dry_run": True, "note": "upload captured and blocked; nothing saved"}
    time.sleep(6)
    after = a.person(pid, with_hints=False)
    still = any(h["hint_id"] == str(hint_id) for h in a.hints(pid))
    an = verdict["analysis"]
    probs = []
    if still:
        probs.append("hint still pending")
    bf = {f["fact_id"]: fact_view(f) for f in before["facts"]}
    af = {f["fact_id"]: fact_view(f) for f in after["facts"]}
    new_ids = [i for i in af if i not in bf]
    want_new = [f for f in an["new_facts"] if f["node"] == an["target"]]
    if len(new_ids) != len(want_new):
        probs.append(f"{len(new_ids)} new facts, expected {len(want_new)}")
    allowed = {f["fact_id"] for f in an["fact_updates"] if f["node"] == an["target"]}
    changed = [i for i in bf if i in af and af[i] != bf[i] and i not in allowed]
    if changed or any(i not in af for i in bf):
        probs.append(f"other facts changed or vanished: {changed + [i for i in bf if i not in af]}")
    if family_view(before) != family_view(after) and not an["new_links"]:
        probs.append("family links changed")
    res = {**plan, "verified": not probs, "after_problems": probs,
           "new_facts": [af[i] for i in new_ids], "sources_before": len(before["sources"]),
           "sources_after": len(after["sources"])}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "attach-hint",
                "hint_id": hint_id, "accepted_fields": list(accept), "would_save": verdict.get("would_save"),
                "before": {"facts": list(bf.values()), "sources": sources_view(before), "family": family_view(before)},
                "after": {"facts": list(af.values()), "sources": sources_view(after), "family": family_view(after)},
                "verified": not probs, "problems": probs, "evidence": evidence, "confidence": confidence,
                "request": strip_secrets(json.loads(caught[0]["body"]).get("Nodes"))})
    return res


# -- structural edits

def _failed(r):
    """True if a write response is an HTTP error or carries {errors}/{err} (bodies may also be lists)."""
    j = r.get("json")
    return r["status"] >= 400 or (isinstance(j, dict) and bool(j.get("errors") or j.get("err")))


def _person_light(a, pid):
    """Person read without notes/hints (one request)."""
    return summarize_person(a.person_model(pid))


def op_delete_fact(a, pid, fact_id, apply=False, evidence=None, confidence=None):
    """Delete one fact with the fact editor's deleteAssertionUrl (GET, as factedit.bundle.js does).
    Refuses Name and Gender. The full fact (with its citations) is logged first."""
    before = a.person(pid, with_hints=False)
    f = next((x for x in before["facts"] if x["fact_id"] == str(fact_id)), None)
    check_deletable(f)
    data = a.factedit(pid, fact_id)
    snap = fact_snapshot(f, data)
    same_type = [fact_view(x) for x in before["facts"] if x["type"] == f["type"] and x["fact_id"] != f["fact_id"]]
    plan = {"op": "delete-fact", "pid": pid, "name": before["name"], "fact": snap,
            "other_facts_of_this_type": same_type, "will_call": "GET " + data["deleteAssertionUrl"]}
    if not apply:
        return {**plan, "dry_run": True}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "delete-fact:snapshot",
                "fact_id": str(fact_id), "before": snap, "evidence": evidence, "confidence": confidence})
    r = a.tab.fetch_json(data["deleteAssertionUrl"])
    if r["status"] in (401, 403):
        raise SessionExpired(f"HTTP {r['status']} on delete")
    if _failed(r):
        raise AncError(f"delete failed: HTTP {r['status']} {strip_secrets(r.get('json')) or r.get('text')}")
    time.sleep(1.5)
    after = a.person(pid, with_hints=False)
    probs = []
    if any(x["fact_id"] == str(fact_id) for x in after["facts"]):
        probs.append("fact still there")
    if facts_except(before, [str(fact_id)]) != facts_except(after, [str(fact_id)]):
        probs.append("other facts changed")
    want_src = [{**s, "fact_ids": [x for x in s["fact_ids"] if x != str(fact_id)]} for s in sources_view(before)]
    if sources_view(after) != want_src:
        probs.append("sources changed beyond dropping this fact")
    if family_view(before) != family_view(after):
        probs.append("family links changed")
    res = {**plan, "verified": not probs, "problems": probs,
           "after_same_type": [fact_view(x) for x in after["facts"] if x["type"] == f["type"]]}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "delete-fact",
                "fact_id": str(fact_id), "before": snap, "after": None if not probs else res["after_same_type"],
                "verified": not probs, "problems": probs, "evidence": evidence, "confidence": confidence,
                "request": {"GET": data["deleteAssertionUrl"]}})
    return res


def op_detach_source(a, pid, citation_id=None, record=None, fact_ids=(), apply=False, evidence=None,
                     confidence=None):
    """Remove one source citation from one person (Sources tab -> Remove, POST .../citation/<id>/removecitation).

    Ancestry: "Media items and facts associated with this citation will not be deleted." The
    source record stays attached to everyone else. With fact_ids, it is only detached from
    those facts (POST .../citation/<id>/detachFromFact {assertionId}) and stays on the person.
    """
    before = a.person(pid, with_hints=False)
    src = find_source(before, citation_id, record)
    cid = str(src["citation_id"])
    for fid in fact_ids:
        if fid not in src["fact_ids"]:
            raise AncError(f"citation {cid} does not support fact {fid} (it supports {src['fact_ids']})")
    uid = a.user_id
    base = f"/family-tree/person/factedit/user/{uid}/tree/{TREE_ID}/person/{pid}/citation/{cid}/"
    supported = [fact_view(f) for f in before["facts"] if cid in (f.get("citation_ids") or [])]
    # pid "0" is Ancestry's placeholder for an unknown spouse/parent; there is no person to read
    rel_pids = sorted({x["pid"] for k in ("parents", "spouses", "children") for x in before[k]} - {"0"})
    relatives = {}
    for rp in rel_pids:
        rel = _person_light(a, rp)
        relatives[rp] = {"name": rel["name"], "sources": sources_view(rel), "facts": facts_except(rel),
                         "shares_citation": any(s["citation_id"] == cid for s in rel["sources"]),
                         "same_record": [s["citation_id"] for s in rel["sources"]
                                         if src.get("record_id") and s.get("record_id") == src["record_id"]]}
    reqs = ([{"POST": base + "detachFromFact", "body": {"assertionId": f}} for f in fact_ids] if fact_ids
            else [{"POST": base + "removecitation", "body": None}])
    plan = {"op": "detach-source", "pid": pid, "name": before["name"], "source": src,
            "facts_it_supports": supported, "mode": "from facts only" if fact_ids else "remove from person",
            "relatives_checked": {k: {x: v[x] for x in ("name", "shares_citation", "same_record")}
                                  for k, v in relatives.items()},
            "will_send": reqs}
    if not apply:
        return {**plan, "dry_run": True}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "detach-source:snapshot",
                "citation_id": cid, "before": {"source": src, "facts_it_supports": supported},
                "evidence": evidence, "confidence": confidence})
    for rq in reqs:
        r = a.post(rq["POST"], rq["body"])
        if _failed(r):
            raise AncError(f"detach failed: HTTP {r['status']} {strip_secrets(r.get('json')) or r.get('text')}")
    time.sleep(1.5)
    after = a.person(pid, with_hints=False)
    probs = []
    if fact_ids:
        still = [f["fact_id"] for f in after["facts"] if f["fact_id"] in fact_ids and cid in f["citation_ids"]]
        if still:
            probs.append(f"still cited on {still}")
        keep_b = [v for v in facts_except(before) if v["fact_id"] not in fact_ids]
        keep_a = [v for v in facts_except(after) if v["fact_id"] not in fact_ids]
        if keep_b != keep_a:
            probs.append("other facts changed")
        if not any(s["citation_id"] == cid for s in after["sources"]):
            probs.append("citation left the person entirely")
    else:
        if any(s["citation_id"] == cid for s in after["sources"]):
            probs.append("citation still on the person")
        if any(cid in f["citation_ids"] for f in after["facts"]):
            probs.append("a fact still lists the citation")
        if sources_view(before, drop=cid) != sources_view(after):
            probs.append("other sources changed")
        if facts_except(before, drop_citation=cid) != facts_except(after, drop_citation=cid):
            probs.append("facts changed")
    if family_view(before) != family_view(after):
        probs.append("family links changed")
    for rp, snap in relatives.items():
        now = _person_light(a, rp)
        if sources_view(now) != snap["sources"] or facts_except(now) != snap["facts"]:
            probs.append(f"relative {rp} ({snap['name']}) changed")
    res = {**plan, "verified": not probs, "problems": probs, "sources_after": len(after["sources"]),
           "sources_before": len(before["sources"])}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "detach-source",
                "citation_id": cid, "before": {"source": src, "facts_it_supports": supported,
                                               "sources": len(before["sources"])},
                "after": {"sources": len(after["sources"]),
                          "facts_it_supported": [fact_view(f) for f in after["facts"]
                                                 if f["fact_id"] in src["fact_ids"]]},
                "verified": not probs, "problems": probs, "evidence": evidence, "confidence": confidence,
                "request": reqs})
    return res


def op_reject_hint(a, pid, hint_id, apply=False, evidence=None, confidence=None):
    """Ignore one pending hint: the hint card's Ignore button (POST its data-ignoreurl).
    Undo: POST the logged defer_url (the card's "Undo"), which puts it back to pending."""
    before = a.person(pid, with_hints=False)
    hs = a.hints(pid)
    h = next((x for x in hs if x["hint_id"] == str(hint_id)), None)
    if not h:
        raise AncError(f"hint {hint_id} not in the pending list for {pid}")
    if not h.get("ignore_url"):
        raise AncError(f"hint {hint_id} card has no Ignore button")
    url = h["ignore_url"] + ("&" if "?" in h["ignore_url"] else "?") + "bePage=" + urllib.parse.quote("www.ancestry.com")
    info = {k: h.get(k) for k in ("hint_id", "kind", "title", "category", "collection_id", "record_id", "url")}
    info["fields"] = h.get("fields")
    plan = {"op": "reject-hint", "pid": pid, "name": before["name"], "hint": info, "will_send": {"POST": url},
            "undo": {"POST": h.get("defer_url")}}
    if not apply:
        return {**plan, "dry_run": True}
    r = a.post(url, None)
    if r["status"] >= 400:
        raise AncError(f"ignore failed: HTTP {r['status']} {(r.get('text') or '')[:200]}")
    time.sleep(1.5)
    after = a.person(pid, with_hints=False)
    pending = [x["hint_id"] for x in a.hints(pid)]
    probs = []
    if str(hint_id) in pending:
        probs.append("hint still pending")
    others_before = sorted(x["hint_id"] for x in hs if x["hint_id"] != str(hint_id))
    if sorted(pending) != others_before:
        probs.append(f"other hints changed: before {len(others_before)}, after {len(pending)}")
    if facts_except(before) != facts_except(after) or sources_view(before) != sources_view(after):
        probs.append("facts or sources changed")
    res = {**plan, "verified": not probs, "problems": probs, "pending_before": len(hs), "pending_after": len(pending)}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "reject-hint",
                "hint_id": str(hint_id), "before": {"hint": info, "pending": len(hs)},
                "after": {"pending": len(pending)}, "verified": not probs, "problems": probs,
                "undo": plan["undo"], "evidence": evidence, "confidence": confidence, "request": {"POST": url}})
    return res


ER_CARDS_JS = """(()=>{const out=[]; for (const e of document.querySelectorAll('[data-data]')) {
  if (!e.offsetParent) continue; try { const d=JSON.parse(e.getAttribute('data-data'));
  if (d && d.relationshipId) out.push(d) } catch(x) {} } return out})()"""


def op_unlink(a, pid, other_pid, kind, apply=False, evidence=None, confidence=None):
    """Remove one parent or spouse link with Edit -> Edit relationships -> Unlink.

    The card's own data-data gives {relationshipId, type, parentType}; the app POSTs
    {type, parentType} to removeRelationshipUrl. Both people are snapshotted and re-read."""
    kinds = ("F", "M") if kind == "parent" else ("H", "W")
    b_a, b_b = a.person(pid, with_hints=False), a.person(other_pid, with_hints=False)
    links = b_a["parents"] if kind == "parent" else b_a["spouses"]
    if not any(x["pid"] == str(other_pid) for x in links):
        raise AncError(f"{other_pid} ({b_b['name']}) is not a {kind} of {pid} ({b_a['name']})")
    t = a.tab
    a.ensure(f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{pid}/facts")
    t.js("document.getElementById('treeEditButton').click()")
    if not t.wait_for("!!document.getElementById('editRelationships')", timeout=10):
        raise AncError("Edit menu has no Edit Relationships")
    t.js("document.getElementById('editRelationships').click()")
    if not t.wait_for(f"({ER_CARDS_JS}).length>0", timeout=20):
        raise AncError("Edit relationships did not open")
    time.sleep(1)
    cards = t.js(ER_CARDS_JS)
    t.js("window.ui && window.ui.modal && window.ui.modal.close()")
    card = pick_unlink_card(cards, other_pid, kinds)
    store = a.get(f"/family-tree/person/addedit/user/{a.user_id}/tree/{TREE_ID}/person/{pid}/editrelationships")
    data = json.loads(store["data"]) if isinstance(store.get("data"), str) else store.get("data")
    url = data["urls"]["removeRelationshipUrl"].replace("{relationshipId}", str(card["relationshipId"]))
    body = unlink_body(card)
    snap = lambda p: {"name": p["name"], "family": family_view(p), "facts": [fact_view(f) for f in p["facts"]]}
    plan = {"op": f"unlink-{kind}", "pid": pid, "name": b_a["name"],
            "other": {"pid": str(other_pid), "name": b_b["name"]}, "card": card,
            "will_send": {"POST": url, "body": body},
            "family_before": {pid: family_view(b_a), str(other_pid): family_view(b_b)}}
    if not apply:
        return {**plan, "dry_run": True}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": b_a["name"], "op": f"unlink-{kind}:snapshot",
                "other_pid": str(other_pid), "before": {pid: snap(b_a), str(other_pid): snap(b_b)},
                "evidence": evidence, "confidence": confidence})
    r = a.post(url, body)
    if _failed(r):
        raise AncError(f"unlink failed: HTTP {r['status']} {strip_secrets(r.get('json')) or r.get('text')}")
    time.sleep(1.5)
    a_a, a_b = a.person(pid, with_hints=False), a.person(other_pid, with_hints=False)
    probs = []
    fa, fb = family_view(a_a), family_view(a_b)
    side_a, side_b = ("parents", "children") if kind == "parent" else ("spouses", "spouses")
    if str(other_pid) in fa[side_a]:
        probs.append(f"{other_pid} still in {pid}'s {side_a}")
    if str(pid) in fb[side_b]:
        probs.append(f"{pid} still in {other_pid}'s {side_b}")
    exp_a = {**family_view(b_a), side_a: [x for x in family_view(b_a)[side_a] if x != str(other_pid)]}
    exp_b = {**family_view(b_b), side_b: [x for x in family_view(b_b)[side_b] if x != str(pid)]}
    for k in ("parents", "spouses", "children"):
        if fa[k] != exp_a[k]:
            probs.append(f"{pid} {k} changed beyond the unlink")
        if fb[k] != exp_b[k]:
            probs.append(f"{other_pid} {k} changed beyond the unlink")
    if [fact_view(f) for f in a_a["facts"]] != [fact_view(f) for f in b_a["facts"]] or \
            [fact_view(f) for f in a_b["facts"]] != [fact_view(f) for f in b_b["facts"]]:
        probs.append("facts changed")
    res = {**plan, "verified": not probs, "problems": probs,
           "family_after": {pid: fa, str(other_pid): fb}}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": b_a["name"], "op": f"unlink-{kind}",
                "other_pid": str(other_pid), "before": plan["family_before"], "after": res["family_after"],
                "verified": not probs, "problems": probs, "evidence": evidence, "confidence": confidence,
                "request": plan["will_send"]})
    return res


KEEP_FILE = paths.keep_file()
# Person ids that must never be deleted, whatever the keep list says (comma-separated),
# e.g. ANC_NEVER_DELETE=<your own person id>. Empty by default.
NEVER_DELETE = {x.strip() for x in os.environ.get("ANC_NEVER_DELETE", "").split(",") if x.strip()}
LATEST_DELETABLE_BIRTH = 1925
DELETE_MODAL = ("[...document.querySelectorAll('#modalFixed')].find(e=>e.getClientRects().length && "
                "/delete person/i.test(e.innerText))")


def read_keep_list(path):
    """Pids that must never be deleted: one pid per line. Blank lines, lines starting with '#' and any
    line that is not all digits are ignored. A missing file is an error."""
    if not path or not os.path.exists(path):
        raise AncError(f"keep list {path!r} not found; refusing to delete without one (--keep-file)")
    out = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if re.fullmatch(r"[0-9]+", line):
                out.add(line)
    return out


def delete_guard(p, keep):
    """Reasons a person must not be deleted (empty list = may be deleted)."""
    out = []
    pid = str(p.get("pid") or "")
    if pid in ("", "0"):
        out.append("no person id (or Ancestry's Unknown placeholder)")
    if pid in NEVER_DELETE or pid in keep:
        out.append("on the keep list")
    if p.get("living"):
        out.append("marked living")
    for f in p.get("facts") or []:
        if f.get("type") in ("Birth", "Baptism", "Christening"):
            for y in re.findall(r"(?<!\d)(\d{4})(?!\d)", f.get("date") or ""):
                if int(y) > LATEST_DELETABLE_BIRTH:
                    out.append(f"{f['type']} {f.get('date')} is after {LATEST_DELETABLE_BIRTH}")
    return out


QUOTES = str.maketrans({"‘": "'", "’": "'", "‚": "'", "′": "'",
                        "“": '"', "”": '"', "„": '"', "″": '"'})


def norm_name(s):
    """A name as compared by the delete check: HTML entities decoded, curly quotes straightened,
    runs of whitespace (incl. non-breaking) made one space, ends trimmed. Case is kept."""
    return " ".join(htmlmod.unescape(s).translate(QUOTES).split())


def removeperson_problem(url, body, pid, name):
    """None if a captured request is exactly Ancestry's removePerson for this person, else why not.
    The name is compared after norm_name, since the modal sends it as stored (e.g. '&amp;')."""
    want = f"/family-tree/person/tree/{TREE_ID}/person/{pid}/removePerson"
    if urllib.parse.urlparse(url or "").path != want:
        return f"request {url} is not {want}"
    try:
        sent = json.loads(body or "")
    except ValueError:
        return f"body is not JSON: {str(body)[:100]}"
    got = sent.get("name") if isinstance(sent, dict) else None
    if not isinstance(got, str) or not isinstance(name, str) or not norm_name(name) \
            or norm_name(got) != norm_name(name):
        return f"body {sent} does not name {name!r}"
    return None


def _rel_snap(p):
    facts = [{**v, "with": (f.get("with") or {}).get("pid")} for v, f in zip(facts_except(p), p["facts"])]
    return {"name": p["name"], "family": family_view(p), "facts": facts, "sources": sources_view(p)}


def relative_check(pid, before, after, children=()):
    """(problems, notes) for one former relative of a deleted person.

    Expected: still there, every family list as before minus the deleted pid, the same sources,
    and the same facts apart from family facts (Marriage) shared with the deleted person.
    Ancestry's "0" (Unknown parent/spouse) placeholder may appear or vanish: a note, not a problem.
    `children` are the deleted person's children. If this relative was one of them, a sibling who was
    also one of them may vanish: a note, not a problem. Ancestry builds siblings from the parent couple,
    so they go even when the two still share the other parent (seen live 2026-11-01, Robert Ogle)."""
    probs, notes = [], []
    who = f"{before['name']}"
    if after is None:
        return [f"relative {who} can no longer be read"], notes
    kids = {str(c) for c in children}
    was_child = str(pid) in before["family"]["parents"]
    for k in ("parents", "spouses", "children", "siblings"):
        b = [x for x in before["family"][k] if x != str(pid)]
        a = after["family"][k]
        if str(pid) in a:
            probs.append(f"{who}: deleted person still in {k}")
        if k == "siblings" and was_child:
            for s in sorted(set(b) & kids - set(a)):
                notes.append(f"{who}: no longer listed as a sibling of {s}; the deleted person was their shared parent")
                b.remove(s)
        if set(b) - {"0"} != set(a) - {"0", str(pid)}:
            probs.append(f"{who}: {k} changed beyond the deletion: {sorted(set(b) - {'0'})} -> {sorted(set(a) - {'0'})}")
        elif ("0" in b) != ("0" in a):
            notes.append(f"{who}: Unknown placeholder in {k} {'removed' if '0' in b else 'added'}")
    shared = lambda f: f.get("with") == str(pid)
    keep_b = [f for f in before["facts"] if not shared(f)]
    keep_a = [f for f in after["facts"] if not shared(f)]
    if keep_b != keep_a:
        probs.append(f"{who}: facts changed")
    for f in before["facts"]:
        if shared(f):
            now = next((x for x in after["facts"] if x["fact_id"] == f["fact_id"]), None)
            notes.append(f"{who}: {f['type']} {f['fact_id']} shared with the deleted person "
                         + ("removed" if now is None else "kept"))
    # a citation may lose the shared facts from its fact list (they went with the deleted person), and a
    # citation that backed only shared facts may go; nothing else about the sources may change
    gone_ids = {f["fact_id"] for f in before["facts"] if shared(f)} \
        - {f["fact_id"] for f in after["facts"]}
    strip = lambda s: {**s, "fact_ids": [x for x in s.get("fact_ids") or [] if x not in gone_ids]}
    only_shared = lambda s: s.get("fact_ids") and not strip(s)["fact_ids"]
    b_src = [strip(s) for s in before["sources"]
             if not (only_shared(s) and s["citation_id"] not in {x.get("citation_id") for x in after["sources"]})]
    if b_src != [strip(s) for s in after["sources"]]:
        probs.append(f"{who}: sources changed")
    else:
        a_ids = {s.get("citation_id"): s.get("fact_ids") or [] for s in after["sources"]}
        for s in before["sources"]:
            for x in s.get("fact_ids") or []:
                if x in gone_ids and x not in a_ids.get(s["citation_id"], []):
                    f = next(f for f in before["facts"] if f["fact_id"] == x)
                    notes.append(f"{who}: citation {s['citation_id']} no longer lists the shared {f['type']} {x}")
    return probs, notes


def person_gone(a, pid):
    """True if the person page no longer has this person (HTTP 404, or another person's page).
    Any other read error (e.g. a transient HTTP 500) raises AncError: it does not show the person is gone."""
    try:
        pd = a.person_model(pid)
    except SessionExpired:
        raise
    except AncError as e:
        if re.match(r"HTTP 404\b", str(e)):
            return True
        raise AncError(f"cannot tell if {pid} is gone: {e}")
    return str(pd.get("personId") or "") != str(pid)


def click_delete_person(a, pid, decide):
    """Person page -> Edit -> Delete Person -> Delete, with the tab's requests paused.
    decide(url, body) sees the removePerson POST and returns True to send it. Other writes are
    failed. Returns the caught requests. On a blocked request the modal is cancelled."""
    t = a.tab
    a.ensure(f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{pid}/facts")
    t.js("document.getElementById('treeEditButton').click()")
    if not t.wait_for("!!document.getElementById('deletePerson')", timeout=10):
        raise AncError("Edit menu has no Delete Person")
    t.js("document.getElementById('deletePerson').click()")
    if not t.wait_for(f"!!({DELETE_MODAL})", timeout=15):
        raise AncError("Delete person confirmation did not open")
    time.sleep(0.5)
    click = (f"[...({DELETE_MODAL}).querySelectorAll('button')].find(b=>/^delete$/i.test(b.innerText.trim())).click()")
    try:
        caught = t.intercept(click, "/removePerson", decide, timeout=20, abort_others=True)
    except RuntimeError as e:
        raise AncError(f"{e}; nothing deleted")
    if not any(c["sent"] for c in caught):
        time.sleep(1)
        t.js(f"({DELETE_MODAL}) && [...({DELETE_MODAL}).querySelectorAll('button')]"
             ".find(b=>/cancel/i.test(b.innerText))?.click()")
    return caught


def op_delete_person(a, pid, apply=False, evidence=None, confidence=None, keep_file=KEEP_FILE):
    """Delete one person with Ancestry's own Delete person flow (POST .../person/<pid>/removePerson
    {name}, sent by the modal's Delete button). Refuses living people, anyone born or baptised
    after 1925, and anyone on the keep list. The full person and every relative are snapshotted
    into changes.jsonl before the request is let through. Verify: the person page is gone, and
    each former relative still exists with every other link, fact and source unchanged."""
    pid = str(pid)
    keep = read_keep_list(keep_file)
    before = a.person(pid, with_hints=False)
    if str(before.get("pid") or pid) != pid:
        raise AncError(f"person page for {pid} returned {before.get('pid')}")
    guard = delete_guard({**before, "pid": pid}, keep)
    if guard:
        raise AncError(f"refusing to delete {pid} ({before['name']}): " + "; ".join(guard))
    rel_pids = sorted({x["pid"] for k in ("parents", "spouses", "children", "siblings") for x in before[k]} - {"0"})
    relatives = {rp: _rel_snap(_person_light(a, rp)) for rp in rel_pids}
    url = f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{pid}/removePerson"
    plan = {"op": "delete-person", "pid": pid, "name": before["name"], "living": before.get("living"),
            "facts": [fact_view(f) for f in before["facts"]], "sources": len(before["sources"]),
            "notes_count": before.get("notes_count"), "media_count": before.get("media_count"),
            "family": {k: [f"{x['name']} ({x['pid']})" for x in before[k]]
                       for k in ("parents", "spouses", "children", "siblings")},
            "will_send": {"POST": url, "body": {"name": before["name"]}}}
    cap = {}

    def decide(u, body):
        cap.update(url=u, body=body, problem=removeperson_problem(u, body, pid, before["name"]))
        if cap["problem"] or not apply:
            return False
        log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"],
                    "op": "delete-person:snapshot", "before": {"person": before, "relatives": relatives},
                    "evidence": evidence, "confidence": confidence})
        return True

    caught = click_delete_person(a, pid, decide)
    if cap.get("problem"):
        raise AncError(f"unexpected delete request, blocked, nothing deleted: {cap['problem']}")
    if not caught:
        raise AncError("the Delete button sent no removePerson request; nothing deleted")
    captured = {"url": cap.get("url"), "body": cap.get("body")}
    if not apply:
        return {**plan, "dry_run": True, "captured": captured,
                "note": "removePerson request captured and blocked; nothing deleted"}
    time.sleep(2)
    probs, notes = [], []
    try:
        if not person_gone(a, pid):
            probs.append("person still exists")
    except SessionExpired:
        raise
    except AncError as e:
        probs.append(f"cannot tell if the person is gone: {str(e)[:200]}")
    rel_after = {}
    children = {x["pid"] for x in before["children"]}
    for rp, snap in relatives.items():
        try:
            now = _rel_snap(_person_light(a, rp))
        except SessionExpired:
            raise
        except AncError:
            now = None
        rel_after[rp] = now and now["family"]
        p, n = relative_check(pid, snap, now, children)
        probs += p
        notes += n
    res = {**plan, "verified": not probs, "problems": probs, "notes": notes, "captured": captured,
           "relatives_after": rel_after}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": pid, "name": before["name"], "op": "delete-person",
                "before": {"family": family_view(before),
                           "relatives": {rp: s["family"] for rp, s in relatives.items()}},
                "after": {"gone": "person still exists" not in probs, "relatives": rel_after},
                "verified": not probs, "problems": probs, "notes": notes, "evidence": evidence,
                "confidence": confidence, "request": captured})
    return res


MERGE_SB = "[...document.querySelectorAll('.sidebarResizable')].find(x=>x.offsetParent)"


def merge_diff(keep, drop):
    """What the dropped person brings that the kept one lacks (facts by type/date/place, family, sources)."""
    key = lambda f: (f["type"], f.get("date") or "", f.get("place") or "")
    kf = {key(f) for f in keep["facts"]}
    kfam, dfam = family_view(keep), family_view(drop)
    ksrc = {(s.get("collection_id"), s.get("record_id"), s.get("title")) for s in keep["sources"]}
    return {"facts_only_on_drop": [fact_view(f) for f in drop["facts"] if key(f) not in kf and f["type"] != "Gender"],
            "family_only_on_drop": {k: [x for x in dfam[k] if x not in kfam[k] and x != keep["pid"]] for k in dfam},
            "drop_listed_as_sibling_of_keep": drop["pid"] in kfam["siblings"],
            "sources_only_on_drop": [s["title"] for s in drop["sources"]
                                     if (s.get("collection_id"), s.get("record_id"), s.get("title")) not in ksrc]}


def op_merge(a, keep_pid, drop_pid, apply=False, force=False, evidence=None, confidence=None):
    """Tools -> Merge with duplicate. Dry run: picks the duplicate, reads Ancestry's compare
    screen, clicks Merge with requests paused, and blocks the mergeDuplicates POST, so the
    exact request is reported and nothing is merged. --apply sends it (not live-tested)."""
    keep, drop = a.person(keep_pid, with_hints=False), a.person(drop_pid, with_hints=False)
    guard = merge_guard(keep, drop)
    if guard and not force:
        raise AncError("refusing to merge (use --force to override): " + "; ".join(guard))
    t = a.tab
    sugg = [str(x) for x in a.get(f"/api/treesui-list/tree/{TREE_ID}/person/{keep_pid}/duplicateSuggestions") or []]
    if str(drop_pid) not in sugg:
        raise AncError(f"{drop_pid} is not in Ancestry's duplicate suggestions for {keep_pid} ({sugg}); "
                       "merge it by hand from the Merge with duplicate search box")
    a.ensure(f"{ANC}/family-tree/person/tree/{TREE_ID}/person/{keep_pid}/facts")
    t.js("document.getElementById('treeToolsButton').click()")
    if not t.wait_for("!!document.getElementById('mergeWithDuplicatesToolsMenuButton')", timeout=10):
        raise AncError("Tools menu has no Merge with duplicate")
    t.js("document.getElementById('mergeWithDuplicatesToolsMenuButton').click()")
    if not t.wait_for(f"({MERGE_SB}) && ({MERGE_SB}).querySelectorAll('button.selectButton').length=={len(sugg)}",
                      timeout=25):
        raise AncError("merge panel did not list the suggestions")
    t.js(f"[...({MERGE_SB}).querySelectorAll('button.selectButton')][{sugg.index(str(drop_pid))}].click()")
    if not t.wait_for(f"/Sources and media/.test(({MERGE_SB}).innerText)", timeout=25):
        raise AncError("merge compare screen did not load")
    time.sleep(2)
    text = t.js(f"({MERGE_SB}).innerText") or ""
    choices = t.js(f"[...({MERGE_SB}).querySelectorAll('input')].map(i=>({{id:i.id,name:i.name,type:i.type,"
                   "value:i.value,checked:i.checked}))")
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    alternates = [lines[i - 3:i] for i, l in enumerate(lines) if l.startswith("Will be saved as an alternate")]
    caught = []
    cap = {}

    def decide(url, body):
        cap["body"] = body
        return apply

    try:
        caught = t.intercept("document.getElementById('saveMergeDuplicate').click()", "/mergeDuplicates",
                             decide, timeout=20, abort_others=not apply)
    except RuntimeError as e:
        t.js(f"({MERGE_SB}).querySelector('#cancelMergeDuplicate')?.click()")
        raise AncError(f"{e}; nothing merged")
    try:
        req = json.loads(cap.get("body") or "{}")
    except ValueError:
        req = cap.get("body")
    diff = merge_diff(keep, drop)
    words = [f"Keep {keep['name']} ({keep_pid}) and fold {drop['name']} ({drop_pid}) into it.",
             f"Facts only on the duplicate (added to the kept person, as alternates where they clash): "
             f"{[(f['type'], f['date'], f['place']) for f in diff['facts_only_on_drop']] or 'none'}.",
             f"Family only on the duplicate: {diff['family_only_on_drop']}.",
             f"Sources only on the duplicate: {diff['sources_only_on_drop'] or 'none'}."]
    if diff["drop_listed_as_sibling_of_keep"]:
        words.append("The duplicate is listed as a sibling of the kept person; after merging that self-sibling link goes away.")
    if alternates:
        words.append(f"Ancestry marks as alternate: {alternates}.")
    plan = {"op": "merge", "keep": {"pid": keep_pid, "name": keep["name"]}, "drop": {"pid": drop_pid, "name": drop["name"]},
            "guard": guard, "forced": bool(guard and force), "description": words, "compare_screen": lines[:200],
            "choices": choices, "request": {"url": (caught[0]["url"] if caught else None), "body": req}}
    if not apply:
        time.sleep(1)
        t.js(f"({MERGE_SB}) && ({MERGE_SB}).querySelector('#cancelMergeDuplicate')?.click()")
        return {**plan, "dry_run": True,
                "note": "Merge request captured and blocked; nothing merged" if caught else
                        "Merge click sent no request (a confirmation step?); nothing merged"}
    if not caught:
        raise AncError("Merge sent no request; nothing merged")
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": keep_pid, "name": keep["name"], "op": "merge:snapshot",
                "before": {"keep": keep, "drop": drop}, "evidence": evidence, "confidence": confidence})
    time.sleep(6)
    after = a.person(keep_pid, with_hints=False)
    try:
        gone = not _person_light(a, drop_pid).get("name")
    except AncError:
        gone = True
    probs = [] if gone else ["duplicate still exists"]
    res = {**plan, "verified": not probs, "problems": probs, "after": {"facts": [fact_view(f) for f in after["facts"]],
                                                                         "family": family_view(after)}}
    log_change({"ts": _now(), "tree_id": TREE_ID, "pid": keep_pid, "name": keep["name"], "op": "merge",
                "drop_pid": drop_pid, "before": {"keep_family": family_view(keep), "drop_family": family_view(drop)},
                "after": res["after"], "verified": not probs, "problems": probs, "evidence": evidence,
                "confidence": confidence, "request": plan["request"]})
    return res


# --------------------------------------------------------------------------- FS / NP sessions

def fs_search(tab, q):
    import cdp  # noqa: F401
    tab.goto(f"{FS}/search/", settle=1.5)
    url = build_fs_search_url(dict(q))
    r = tab.fetch_json(url)
    if r["status"] == 401:
        raise SessionExpired("FamilySearch session is signed out")
    if r["status"] >= 400:
        raise AncError(f"FamilySearch HTTP {r['status']}")
    out = parse_fs_search_json(r["json"])
    out["url"] = FS + url
    return out


def fs_record(tab, url, shot=None):
    tab.goto(url, settle=5)
    if "ident.familysearch.org" in (tab.js("location.href") or ""):
        raise SessionExpired("FamilySearch session is signed out")
    tab.wait_for("document.querySelectorAll('table').length>0", timeout=15)
    rec = parse_fs_record_html(tab.js("document.documentElement.outerHTML"))
    rec["url"] = url
    if shot:
        if rec["image_url"]:
            tab.goto(rec["image_url"], settle=2)
            rec["image_loaded"] = wait_image(tab)
        tab.screenshot(shot)
        rec["screenshot"] = shot
    return rec


def np_search(tab, keyword, year_from=None, year_to=None, count=10, snippets=5):
    tab.goto(f"{NP}/search/", settle=1.5)
    r = tab.fetch_json(build_np_search_url(keyword, year_from, year_to, count))
    if r["status"] in (401, 403):
        raise SessionExpired("Newspapers.com session problem")
    out = parse_np_search_json(r["json"] or {})
    terms = np_terms(keyword)
    ids = [str(x["image_id"]) for x in out["rows"][:snippets]]
    if ids:
        h = tab.fetch_json("/api/search/hits?" + urllib.parse.urlencode(
            {"images": ",".join(ids), "terms": "|".join(f'"{t}"' for t in terms),
             "ocr": "true"}))
        by_id = {str(x.get("imageId")): x for x in (h.get("json") or [])}
        for row in out["rows"]:
            hit = by_id.get(str(row["image_id"]))
            if hit:
                row["match_count"] = len(hit.get("hits") or [])
                row["snippets"] = np_snippets(decode_np_paragraphs(hit.get("compressedParagraphs")), terms)
    out["terms"] = terms
    return out


def np_clip(tab, url, out_png, clip=None, settle=8):
    tab.goto(url, settle=2)
    loaded = wait_image(tab, timeout=settle + 20)
    tab.screenshot(out_png, clip=clip)
    return {"url": url, "screenshot": out_png, "clip": clip, "image_loaded": loaded}


# --------------------------------------------------------------------------- CLI

OUT = None


def _emit(o):
    s = json.dumps(strip_secrets(o), indent=1, ensure_ascii=False, default=str)
    if OUT:
        with open(OUT, "w") as fh:
            fh.write(s + "\n")
        print(f"wrote {OUT} ({len(s)} bytes)")
    else:
        print(s)


def _clip(s):
    if not s:
        return None
    x, y, w, h = (float(v) for v in s.split(","))
    return {"x": x, "y": y, "width": w, "height": h}


def main(argv=None):
    global OUT
    ap = argparse.ArgumentParser(prog="anc.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", help="write the JSON result to this file instead of stdout")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def edit_flags(p):
        p.add_argument("--apply", action="store_true", help="actually save (default is a dry run)")
        p.add_argument("--evidence", help="evidence text/URLs for changes.jsonl")
        p.add_argument("--confidence", help="e.g. high / medium / low")

    sub.add_parser("person").add_argument("pid")
    p = sub.add_parser("hints")
    p.add_argument("pid")
    p.add_argument("--max-records", type=int, default=10)
    p = sub.add_parser("search")
    p.add_argument("query", help='JSON, e.g. {"first":"Jane","last":"Doe","birth_year":1883,...}')
    p = sub.add_parser("record")
    p.add_argument("url")
    p.add_argument("--screenshot")
    p = sub.add_parser("fs-search")
    p.add_argument("query", help='JSON, e.g. {"first":"Jane","last":"Doe","birth_year":"1882-1884"}')
    p = sub.add_parser("fs-record")
    p.add_argument("url")
    p.add_argument("--screenshot")
    p = sub.add_parser("np-search")
    p.add_argument("keyword", help='e.g. \'"Doe" "Springfield"\'')
    p.add_argument("--year", help="1955 or 1950-1956")
    p.add_argument("--count", type=int, default=10)
    p = sub.add_parser("np-clip")
    p.add_argument("url")
    p.add_argument("png", help="output PNG path")
    p.add_argument("--clip", help="x,y,w,h in CSS px of the viewer viewport")

    p = sub.add_parser("set-fact")
    p.add_argument("pid")
    p.add_argument("type")
    p.add_argument("--date")
    p.add_argument("--place")
    p.add_argument("--desc")
    p.add_argument("--fact-id", help="edit exactly this fact")
    p.add_argument("--new", action="store_true", help="always add a new fact, even if one of this type exists")
    p.add_argument("--spouse", help="Marriage facts: link the fact to this existing spouse pid")
    p.add_argument("--no-autorevert", action="store_true")
    edit_flags(p)
    p = sub.add_parser("delete-fact")
    p.add_argument("pid")
    p.add_argument("--fact-id", required=True)
    edit_flags(p)
    p = sub.add_parser("detach-source")
    p.add_argument("pid")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--citation-id")
    g.add_argument("--record", help="record id, or <collection>:<record>")
    p.add_argument("--fact-id", action="append", default=[],
                   help="only detach from this fact (repeatable); default removes the citation from the person")
    edit_flags(p)
    p = sub.add_parser("reject-hint")
    p.add_argument("pid")
    p.add_argument("hint_id")
    edit_flags(p)
    p = sub.add_parser("merge")
    p.add_argument("keep_pid")
    p.add_argument("drop_pid")
    p.add_argument("--force", action="store_true", help="skip the surname / birth-year check")
    edit_flags(p)
    p = sub.add_parser("unlink-parent")
    p.add_argument("pid", help="the child")
    p.add_argument("other_pid", help="the parent to unlink")
    edit_flags(p)
    p = sub.add_parser("unlink-spouse")
    p.add_argument("pid")
    p.add_argument("other_pid", help="the spouse to unlink")
    edit_flags(p)
    p = sub.add_parser("delete-person")
    p.add_argument("pid")
    p.add_argument("--keep-file", default=KEEP_FILE, help="pids that must never be deleted (one per line)")
    edit_flags(p)
    p = sub.add_parser("attach-hint")
    p.add_argument("pid")
    p.add_argument("hint_id")
    p.add_argument("--accept", default="", help="comma list of compare-row labels to keep, e.g. 'Birth,Death'")
    edit_flags(p)
    p = sub.add_parser("add-note")
    p.add_argument("pid")
    p.add_argument("text")
    p.add_argument("--title")
    edit_flags(p)
    for rel in ("parent", "spouse", "child"):
        p = sub.add_parser(f"add-{rel}")
        p.add_argument("pid")
        if rel == "parent":
            p.add_argument("--rel", choices=["father", "mother"], required=True)
        if rel == "child":
            p.add_argument("--rel", choices=["son", "daughter"], required=True)
            p.add_argument("--other-parent", help="pid of the other parent (selects the parent set)")
        p.add_argument("--first", required=True)
        p.add_argument("--last", required=True)
        p.add_argument("--sex", choices=["m", "f", "u"])
        p.add_argument("--living", action="store_true")
        p.add_argument("--bdate")
        p.add_argument("--bplace")
        p.add_argument("--ddate")
        p.add_argument("--dplace")
        edit_flags(p)
    p = sub.add_parser("link-existing")
    p.add_argument("pid")
    p.add_argument("rel", choices=["father", "mother", "spouse"])
    p.add_argument("existing_pid")
    edit_flags(p)

    args = ap.parse_args(argv)
    OUT = args.out
    import cdp
    try:
        if args.cmd in ("fs-search", "fs-record", "np-search", "np-clip"):
            with cdp.Tab() as tab:
                if args.cmd == "fs-search":
                    return _emit(fs_search(tab, json.loads(args.query)))
                if args.cmd == "fs-record":
                    return _emit(fs_record(tab, args.url, args.screenshot))
                if args.cmd == "np-search":
                    yf, yt = (args.year.split("-") + [None])[:2] if args.year else (None, None)
                    return _emit(np_search(tab, args.keyword, yf, yt or yf, args.count))
                return _emit(np_clip(tab, args.url, args.png, _clip(args.clip)))
        with Ancestry() as a:
            if args.cmd == "person":
                return _emit(a.person(args.pid))
            if args.cmd == "hints":
                return _emit(a.hint_details(args.pid, args.max_records))
            if args.cmd == "search":
                return _emit(a.search(json.loads(args.query)))
            if args.cmd == "record":
                return _emit(a.record(args.url, args.screenshot))
            ev = dict(apply=args.apply, evidence=args.evidence, confidence=args.confidence)
            if args.cmd == "set-fact":
                r = op_set_fact(a, args.pid, args.type, args.date, args.place, args.desc, args.fact_id,
                                autorevert=not args.no_autorevert, spouse=args.spouse, new=args.new, **ev)
                _emit(r)
                if r.get("verified") is False:
                    print(json.dumps({"error": "not verified", "problems": r["problems"]}), file=sys.stderr)
                    return 2
                return
            if args.cmd == "delete-fact":
                return _emit(op_delete_fact(a, args.pid, args.fact_id, **ev))
            if args.cmd == "detach-source":
                return _emit(op_detach_source(a, args.pid, args.citation_id, args.record, args.fact_id, **ev))
            if args.cmd == "reject-hint":
                return _emit(op_reject_hint(a, args.pid, args.hint_id, **ev))
            if args.cmd == "merge":
                return _emit(op_merge(a, args.keep_pid, args.drop_pid, force=args.force, **ev))
            if args.cmd in ("unlink-parent", "unlink-spouse"):
                return _emit(op_unlink(a, args.pid, args.other_pid, args.cmd.split("-")[1], **ev))
            if args.cmd == "delete-person":
                r = op_delete_person(a, args.pid, keep_file=args.keep_file, **ev)
                _emit(r)
                if r.get("verified") is False:
                    print(json.dumps({"error": "not verified", "problems": r["problems"]}), file=sys.stderr)
                    return 2
                return
            if args.cmd == "attach-hint":
                acc = [x.strip() for x in args.accept.split(",") if x.strip()]
                return _emit(op_attach_hint(a, args.pid, args.hint_id, acc, **ev))
            if args.cmd == "add-note":
                return _emit(op_add_note(a, args.pid, args.text, args.title, **ev))
            if args.cmd in ("add-parent", "add-spouse", "add-child"):
                rel = "spouse" if args.cmd == "add-spouse" else args.rel
                return _emit(op_add_person(a, args.pid, rel, args.first, args.last, args.sex, args.living,
                                           args.bdate, args.bplace, args.ddate, args.dplace,
                                           getattr(args, "other_parent", None), **ev))
            if args.cmd == "link-existing":
                return _emit(op_link_existing(a, args.pid, args.rel, args.existing_pid, **ev))
    except SessionExpired as e:
        print(json.dumps({"error": "session", "detail": str(e)}), file=sys.stderr)
        return 3
    except AncError as e:
        print(json.dumps({"error": "failed", "detail": str(e)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main() or 0)
