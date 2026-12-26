#!/usr/bin/env python3
"""Audit an Ancestry GEDCOM export for gaps and red flags, and write a work queue.

Usage:
    python3 ged_audit.py <file.ged> <outdir> (--root-name "Jane Doe" | --root XREF)

Writes people.csv, queue.md and summary.md into <outdir>. Never writes to the input.
Stdlib only.
"""
import argparse
import csv
import datetime
import html
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict, deque

# ---------------------------------------------------------------- parsing

LINE_RE = re.compile(r'^\s*(\d+)\s+(?:(@[^@]+@)\s+)?(\S+)(?: (.*))?$')


class Node:
    __slots__ = ('level', 'tag', 'value', 'xref', 'children')

    def __init__(self, level, tag, value='', xref=None):
        self.level, self.tag, self.value, self.xref = level, tag, value, xref
        self.children = []

    def all(self, tag):
        return [c for c in self.children if c.tag == tag]

    def first(self, tag):
        for c in self.children:
            if c.tag == tag:
                return c
        return None

    def val(self, tag):
        c = self.first(tag)
        return c.value.strip() if c else ''

    def walk(self):
        for c in self.children:
            yield c
            yield from c.walk()


def parse_gedcom(text):
    """Return the list of level-0 records. CONC/CONT are folded into the parent value."""
    text = text.lstrip('﻿')
    records, stack = [], []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        m = LINE_RE.match(raw)
        if not m:
            # A line with no level number: treat as a continuation of the last value.
            if stack:
                stack[-1].value += '\n' + raw
            continue
        level, xref, tag, value = int(m.group(1)), m.group(2), m.group(3), m.group(4) or ''
        while stack and stack[-1].level >= level:
            stack.pop()
        if tag in ('CONC', 'CONT'):
            if stack:
                stack[-1].value += ('' if tag == 'CONC' else '\n') + value
            continue
        node = Node(level, tag, value, xref)
        (stack[-1].children if stack else records).append(node)
        stack.append(node)
    return records


def clean(s):
    return re.sub(r'\s+', ' ', html.unescape(s or '')).strip()


def fold(s):
    s = unicodedata.normalize('NFKD', s or '')
    return ''.join(c for c in s if not unicodedata.combining(c)).lower()


APPROX_RE = re.compile(r'(?i)\b(abt|about|bef|before|aft|after|est|cal|circa|ca|bet|between|from|to|or)\b|\?|^c\.?\s')


def parse_year(s):
    """(year, approximate) from a free-text date, or (None, False)."""
    if not s:
        return None, False
    toks = re.findall(r'(?<!\d)(\d{3,4})(?!\d)', s)
    four = [int(t) for t in toks if len(t) == 4 and 400 <= int(t) <= 2100]
    three = [int(t) for t in toks if len(t) == 3 and int(t) >= 400]
    years = four or three
    if not years:
        return None, False
    approx = bool(APPROX_RE.search(s)) or len(years) > 1
    return years[0], approx


# ---------------------------------------------------------------- model

RECORD_APID_RE = re.compile(r'^\d+,\d+::\d+$')


class Person:
    def __init__(self, xref):
        self.xref = xref
        self.name = self.given = self.surname = self.suffix = ''
        self.sex = ''
        self.birth_date = self.birth_place = self.bapt_date = ''
        self.death_date = self.death_place = self.buri_date = self.buri_place = ''
        self.has_death_event = False
        self.indi_marr_date = self.indi_marr_place = ''
        self.famc, self.fams = [], []
        self.cites, self.sources, self.apids, self.tree_apids = set(), set(), set(), set()
        self.places = []
        self.flags = []          # (code, detail)

    @property
    def by(self):
        return parse_year(self.birth_date)[0] or parse_year(self.bapt_date)[0]

    @property
    def by_approx(self):
        return parse_year(self.birth_date)[1] if self.birth_date else True

    @property
    def dy(self):
        return parse_year(self.death_date)[0] or parse_year(self.buri_date)[0]

    def add(self, code, detail=''):
        if (code, detail) not in self.flags:
            self.flags.append((code, detail))

    def codes(self):
        return {c for c, _ in self.flags}

    def short(self):
        b = self.birth_date or (('bapt ' + self.bapt_date) if self.bapt_date else '?')
        d = self.death_date or ''
        return f"{self.name or '(no name)'} ({self.xref.strip('@')}, b. {b}{', d. ' + d if d else ''})"


class Family:
    def __init__(self, xref):
        self.xref = xref
        self.husb = self.wife = None
        self.children = []
        self.marr_date = self.marr_place = ''
        self.places = []


def split_name(v):
    v = clean(v)
    m = re.match(r'^(.*?)/(.*?)/(.*)$', v)
    if m:
        given, surname, suffix = (clean(x) for x in m.groups())
    else:
        given, surname, suffix = v, '', ''
    full = clean(' '.join(x for x in (given, surname, suffix) if x))
    return full, given, surname, suffix


def first_event(node, tags):
    date = place = ''
    found = False
    for t in tags:
        for ev in node.all(t):
            found = True
            date = date or clean(ev.val('DATE'))
            place = place or clean(ev.val('PLAC'))
    return date, place, found


class Tree:
    def __init__(self, records):
        self.people, self.fams, self.source_titles = {}, {}, {}
        for r in records:
            if r.tag == 'SOUR' and r.xref:
                self.source_titles[r.xref] = clean(r.val('TITL')) or r.xref
        for r in records:
            if r.tag == 'INDI' and r.xref:
                self._indi(r)
            elif r.tag == 'FAM' and r.xref:
                self._fam(r)
        # FAM records are authoritative for links; merge with INDI pointers.
        for f in self.fams.values():
            for c in f.children:
                if c in self.people and f.xref not in self.people[c].famc:
                    self.people[c].famc.append(f.xref)
            for s in (f.husb, f.wife):
                if s in self.people and f.xref not in self.people[s].fams:
                    self.people[s].fams.append(f.xref)

    def _indi(self, r):
        p = Person(r.xref)
        name = r.first('NAME')
        if name is not None:
            p.name, p.given, p.surname, p.suffix = split_name(name.value)
            nsfx = clean(name.val('NSFX'))
            if nsfx and nsfx not in p.name:
                p.suffix = clean(p.suffix + ' ' + nsfx)
                p.name = clean(p.name + ' ' + nsfx)
        p.sex = r.val('SEX').upper()[:1]
        p.birth_date, p.birth_place, _ = first_event(r, ['BIRT'])
        p.bapt_date, _, _ = first_event(r, ['BAPM', 'CHR'])
        p.death_date, p.death_place, p.has_death_event = first_event(r, ['DEAT'])
        p.buri_date, p.buri_place, has_buri = first_event(r, ['BURI', 'CREM'])
        p.has_death_event = p.has_death_event or has_buri
        p.indi_marr_date, p.indi_marr_place, _ = first_event(r, ['MARR'])
        p.famc = [c.value.strip() for c in r.all('FAMC')]
        p.fams = [c.value.strip() for c in r.all('FAMS')]
        for n in r.walk():
            if n.tag == 'SOUR':
                sx = n.value.strip()
                p.sources.add(sx)
                p.cites.add((sx, n.val('_APID') or n.val('PAGE')))
            elif n.tag == '_APID' and n.value.strip():
                # "1,7602::111" = an Ancestry record; "n:1030:n" = a link to another member's tree.
                a = n.value.strip()
                (p.apids if RECORD_APID_RE.match(a) else p.tree_apids).add(a)
            elif n.tag == 'PLAC' and n.value.strip():
                p.places.append(clean(n.value))
        self.people[p.xref] = p

    def _fam(self, r):
        f = Family(r.xref)
        f.husb = r.val('HUSB') or None
        f.wife = r.val('WIFE') or None
        f.children = [c.value.strip() for c in r.all('CHIL')]
        f.marr_date, f.marr_place, _ = first_event(r, ['MARR'])
        f.places = [clean(n.value) for n in r.walk() if n.tag == 'PLAC' and n.value.strip()]
        self.fams[f.xref] = f

    def parents(self, x):
        out = []
        for fx in self.people[x].famc:
            f = self.fams.get(fx)
            if f:
                out += [s for s in (f.husb, f.wife) if s in self.people and s not in out]
        return out

    def father(self, x):
        for fx in self.people[x].famc:
            f = self.fams.get(fx)
            if f and f.husb in self.people:
                return f.husb
        return None

    def mother(self, x):
        for fx in self.people[x].famc:
            f = self.fams.get(fx)
            if f and f.wife in self.people:
                return f.wife
        return None

    def children(self, x):
        out = []
        for fx in self.people[x].fams:
            f = self.fams.get(fx)
            if f:
                out += [c for c in f.children if c in self.people and c not in out]
        return out

    def spouses(self, x):
        out = []
        for fx in self.people[x].fams:
            f = self.fams.get(fx)
            if f:
                out += [s for s in (f.husb, f.wife) if s and s != x and s in self.people and s not in out]
        return out

    def neighbours(self, x):
        return self.parents(x) + self.children(x) + self.spouses(x)

    def source_title(self, sx):
        return self.source_titles.get(sx, sx)


def load(path):
    with open(path, encoding='utf-8-sig', errors='replace') as fh:
        return Tree(parse_gedcom(fh.read()))


# ---------------------------------------------------------------- relationships

def ancestors(tree, x):
    """{ancestor: generation}, including x at 0. BFS so each gets its nearest generation."""
    gen, q = {x: 0}, deque([x])
    while q:
        y = q.popleft()
        for p in tree.parents(y):
            if p not in gen:
                gen[p] = gen[y] + 1
                q.append(p)
    return gen


def ordinal(n):
    suf = 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f'{n}{suf}'


def _g(sex, m, f, n):
    return m if sex == 'M' else f if sex == 'F' else n


def kin_term(a, b, sex, half=False):
    """a = generations from root up to the common ancestor, b = from the person up to it."""
    if a == 0 and b == 0:
        return 'self'
    if b == 0:
        base = _g(sex, 'father', 'mother', 'parent')
        if a == 1:
            return base
        if a == 2:
            return 'grand' + base
        if a == 3:
            return 'great-grand' + base
        return f'{ordinal(a - 2)} great-grand{base}'
    if a == 0:
        if b == 1:
            return _g(sex, 'son', 'daughter', 'child')
        base = _g(sex, 'grandson', 'granddaughter', 'grandchild')
        if b == 2:
            return base
        if b == 3:
            return 'great-' + base
        return f'{ordinal(b - 2)} great-{base}'
    if a == 1 and b == 1:
        return ('half-' if half else '') + _g(sex, 'brother', 'sister', 'sibling')
    if b == 1 or a == 1:
        if b == 1:
            base, k = _g(sex, 'uncle', 'aunt', 'aunt/uncle'), a - 1
        else:
            base, k = _g(sex, 'nephew', 'niece', 'nephew/niece'), b - 1
        if k == 1:
            return base
        if k == 2:
            return 'great-' + base
        return f'{ordinal(k - 1)} great-{base}'
    n, r = min(a, b) - 1, abs(a - b)
    t = f'{ordinal(n)} cousin'
    if r:
        t += ' ' + {1: 'once', 2: 'twice'}.get(r, f'{r} times') + ' removed'
    return t


def closest_common(ra, xa):
    common = ra.keys() & xa.keys()
    if not common:
        return None
    best = min(common, key=lambda c: (ra[c] + xa[c], ra[c]))
    a, b = ra[best], xa[best]
    return a, b, [c for c in common if ra[c] == a and xa[c] == b]


def compute_relationships(tree, root):
    """xref -> dict(label, line, gen, direct, a, b, blood)."""
    ra = ancestors(tree, root)
    fa = set(ancestors(tree, tree.father(root))) if tree.father(root) else set()
    ma = set(ancestors(tree, tree.mother(root))) if tree.mother(root) else set()
    root_parents = set(tree.parents(root))
    root_spouses = tree.spouses(root)
    spouse_anc = {s: ancestors(tree, s) for s in root_spouses}
    anc_cache = {}

    def anc(x):
        if x not in anc_cache:
            anc_cache[x] = ancestors(tree, x)
        return anc_cache[x]

    def blood(x):
        cc = closest_common(ra, anc(x))
        if not cc:
            return None
        a, b, cands = cc
        half = (a == 1 and b == 1 and len(cands) == 1
                and len(root_parents) == 2 and len(set(tree.parents(x))) == 2)
        if a == 0:
            line = 'self/descendant'
        else:
            f, m = any(c in fa for c in cands), any(c in ma for c in cands)
            line = 'both parents' if f and m else "father's side" if f else "mother's side" if m else 'other'
        return dict(label=kin_term(a, b, tree.people[x].sex, half), line=line, gen=a - b,
                    direct=(b == 0 and a > 0), a=a, b=b, blood=True)

    def spouse_side(x):
        for s in root_spouses:
            cc = closest_common(spouse_anc[s], anc(x))
            if cc:
                a, b, _ = cc
                word = _g(tree.people[s].sex, 'husband', 'wife', 'spouse')
                term = 'self' if (a, b) == (0, 0) else kin_term(a, b, tree.people[x].sex)
                label = word if term == 'self' else f"{word}'s {term}"
                return dict(label=label, line='spouse side', gen=a - b, direct=False, a=a, b=b,
                            blood=False, spouse_line_direct=(b == 0))
        return None

    dist = hop_distances(tree, root)
    rels = {}
    first = {}
    for x in tree.people:
        first[x] = blood(x) or spouse_side(x)
    for x in tree.people:
        r = first[x]
        if r is None:
            best = None
            for s in tree.spouses(x):
                rs = first.get(s)
                if rs and (best is None or rs['a'] + rs['b'] < best['a'] + best['b']):
                    best = rs
            if best:
                r = dict(best, label='spouse of ' + best['label'], direct=False, blood=False,
                         spouse_line_direct=False)
            elif x in dist:
                r = dict(label=f'connected by marriage ({dist[x]} links)', line='other', gen=None,
                         direct=False, a=None, b=None, blood=False)
            else:
                r = dict(label='not connected', line='other', gen=None, direct=False,
                         a=None, b=None, blood=False)
        rels[x] = r
    return rels


def hop_distances(tree, root, removed=frozenset()):
    """Undirected BFS hop count from root over parent/child/spouse links, skipping removed people."""
    dist, q = {root: 0}, deque([root])
    while q:
        y = q.popleft()
        for n in tree.neighbours(y):
            if n not in dist and n not in removed:
                dist[n] = dist[y] + 1
                q.append(n)
    return dist


def bfs_path(tree, root, target):
    prev, q = {root: None}, deque([root])
    while q:
        y = q.popleft()
        if y == target:
            break
        for n in tree.parents(y) + tree.children(y) + tree.spouses(y):
            if n not in prev:
                prev[n] = y
                q.append(n)
    if target not in prev:
        return []
    path, y = [], target
    while y is not None:
        path.append(y)
        y = prev[y]
    return path[::-1]


# ---------------------------------------------------------------- flags

TREE_SOURCE_RE = re.compile(
    r'(?i)ancestry family trees|public member trees|member trees|millennium file|one ?world ?tree|'
    r'wikitree|\bgeni\b|genealogieonline|family data collection|ancestrydna matches|world family tree')
COMPILED_RE = re.compile(
    r'(?i)peerage|battle abbey|ancestral roots|dictionary of national biography|alumni|english origins|'
    r'genealogical notes|history and genealogy|chancery|genealogical-biographical|from whence')
TITLE_RE = re.compile(
    r'(?i)\b(sir|lord|lady|king|queen|prince|princess|duke|duchess|dutchess|count|countess|comte|comtesse|'
    r'earl|baron|baroness|viscount|marquis|marquess|seigneur|jarl|empress|emperor|knight|chamberlain|'
    r'sheriff|sherrif|crusader|dame)\b')
POSTNOM_RE = re.compile(r'\b(KG|MP)\b')
LEGEND_RE = re.compile(r'(?i)\b(indian|maiden|choctaw|cherokee|princess|chief)\b')
MONTH_RE = (r'(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|janv|f[eé]vr|avr|mai|juin|juil|ao[uû]t|'
            r'd[eé]c)[a-zéû]*\.?')
JUNK_WORDS_RE = re.compile(r'(?i)\b(years?|cert|certificate|registers?|records|freemen|lord|powdered|unknown)\b')

US_STATES = {
    'alabama', 'alaska', 'arizona', 'arkansas', 'california', 'colorado', 'connecticut', 'delaware',
    'florida', 'georgia', 'hawaii', 'idaho', 'illinois', 'indiana', 'iowa', 'kansas', 'kentucky',
    'louisiana', 'maine', 'maryland', 'massachusetts', 'michigan', 'minnesota', 'mississippi',
    'missouri', 'montana', 'nebraska', 'nevada', 'new hampshire', 'new jersey', 'new mexico',
    'new york', 'north carolina', 'north dakota', 'ohio', 'oklahoma', 'oregon', 'pennsylvania',
    'rhode island', 'south carolina', 'south dakota', 'tennessee', 'texas', 'utah', 'vermont',
    'virginia', 'washington', 'west virginia', 'wisconsin', 'wyoming', 'dakota territory',
    'district of columbia', 'ma', 'fl', 'ny', 'nh', 'ri', 'ct', 'me', 'vt', 'tx', 'ca', 'nj', 'pa'}
CANADA = {'canada', 'nova scotia', 'new brunswick', 'quebec', 'québec', 'ontario', 'acadia', 'acadie',
          'prince edward island', 'newfoundland', 'manitoba', 'nouvelle-france', 'new france'}
IRISH = {'antrim', 'armagh', 'carlow', 'cavan', 'clare', 'cork', 'donegal', 'down', 'dublin',
         'fermanagh', 'galway', 'kerry', 'kildare', 'kilkenny', 'laois', 'leitrim', 'limerick',
         'londonderry', 'longford', 'louth', 'mayo', 'meath', 'monaghan', 'offaly', 'roscommon', 'sligo',
         'tipperary', 'tyrone', 'waterford', 'westmeath', 'wexford', 'wicklow', 'munster', 'leinster',
         'connacht', 'ulster', 'killarney', 'tralee', 'bantry', 'beara'}
COUNTRIES = {'ireland': 'Ireland', 'eire': 'Ireland', 'northern ireland': 'Ireland', 'england': 'England',
             'wales': 'Wales', 'scotland': 'Scotland', 'france': 'France', 'germany': 'Germany',
             'norway': 'Norway', 'sweden': 'Sweden', 'denmark': 'Denmark', 'italy': 'Italy',
             'spain': 'Spain', 'netherlands': 'Netherlands', 'belgium': 'Belgium', 'portugal': 'Portugal',
             'united kingdom': 'United Kingdom', 'uk': 'United Kingdom', 'usa': 'USA',
             'united states': 'USA', 'united states of america': 'USA', 'us': 'USA', 'america': 'USA'}
NORTH_AMERICA = {'USA', 'Canada'}
BRITAIN = {'England', 'Wales', 'Scotland', 'United Kingdom'}


def country_of(place):
    if not place:
        return None
    comps = [fold(c).strip(' .') for c in place.split(',') if c.strip()]
    for c in reversed(comps):
        c = re.sub(r'^(co\.?|county)\s+', '', c)
        if c in COUNTRIES:
            return COUNTRIES[c]
        if c in US_STATES:
            return 'USA'
        if c in CANADA:
            return 'Canada'
        if c in IRISH:
            return 'Ireland'
    return None


def place_issues(place):
    out = []
    comps = [c.strip() for c in place.split(',')]
    nums = [c for c in comps if re.fullmatch(r'\d+', c)]
    if nums:
        out.append(('place_numeric_id', f'"{place}" has bare number(s) {", ".join(nums)}'))
    if re.search(r'(?i)\b\d{1,2}\s+' + MONTH_RE + r'\s+\d{3,4}\b', place):
        out.append(('place_junk', f'"{place}" has a date in the place'))
    if ':' in place or re.search(r'\b1\d{3}\s*-\s*1\d{3}\b', place):
        out.append(('place_junk', f'"{place}" looks like a record collection title'))
    if JUNK_WORDS_RE.search(place):
        out.append(('place_junk', f'"{place}" has non-place words'))
    words = set(re.findall(r'[a-z]+', fold(place)))
    c = country_of(place)
    if c and c != 'Ireland' and words & {'munster', 'leinster', 'connacht', 'kerry', 'cork', 'dunboy', 'beara'}:
        out.append(('place_junk', f'"{place}" puts an Irish place in {c}'))
    return out


def title_hits(p):
    text = f'{p.given} {p.suffix}'
    if len(p.surname.split()) > 1 or ',' in p.surname:
        text += ' ' + p.surname
    return sorted({h.lower() for h in TITLE_RE.findall(text)} | set(POSTNOM_RE.findall(text)))


FEMALE_NAMES = set('mary margaret marie marguerite marguerette anne ann anna catherine elizabeth jeanne francoise '
                   'johanna joanna bridget ellen julia joan sarah jane hannah helen honora honor nora abigail '
                   'agnes alice eleanor isabel isabelle madeleine madeline magdelaine louise judith cecile '
                   'barbe frances kathleen jennifer susan martha nancy polly priscilla rose'.split())
MALE_NAMES = set('john william thomas james patrick michel michael pierre francois joseph robert richard charles '
                 'george cornelius denis dennis daniel jeremiah timothy edward edmund henry hugh walter peter '
                 'jacques guillaume rene etienne abraham isaac samuel benjamin jeremy maurice eugene '
                 'david donal dermod dermot owen'.split())
NAME_STOP = set('sir lord lady king queen prince princess duke count countess comte earl baron baroness '
                'viscount seigneur jarl knight jr sr ii iii iv de du la le of the'.split())


def name_key(p):
    g = [t for t in re.findall(r'[a-z]+', fold(p.given)) if t not in NAME_STOP]
    s = [t for t in re.findall(r'[a-z]+', fold(p.surname)) if t not in NAME_STOP]
    return f'{g[0]} {s[-1]}' if g and s else None


def first_comp(place):
    return fold(place.split(',')[0]).strip() if place else ''


def estimate_birth_years(tree):
    est = {x: p.by for x, p in tree.people.items() if p.by}
    for _ in range(6):
        changed = False
        for x in tree.people:
            if x in est:
                continue
            ps = [est[p] for p in tree.parents(x) if p in est]
            cs = [est[c] for c in tree.children(x) if c in est]
            ss = [est[s] for s in tree.spouses(x) if s in est]
            if ps:
                est[x] = max(ps) + 25
            elif cs:
                est[x] = min(cs) - 28
            elif ss:
                est[x] = ss[0]
            else:
                continue
            changed = True
        if not changed:
            break
    return est


def is_tree_only(tree, p):
    titles = [tree.source_title(s) for s in p.sources]
    return bool(titles) and all(TREE_SOURCE_RE.search(t) for t in titles)


def compute_flags(tree, est):
    """Fill Person.flags. Returns the set of plausibly living xrefs."""
    P = tree.people
    living = set()
    for x, p in P.items():
        if not p.has_death_event and est.get(x) and est[x] > 1930:
            living.add(x)
    for x, p in P.items():
        # gaps
        if not p.birth_date:
            p.add('missing_birth_date', 'baptism date only: ' + p.bapt_date if p.bapt_date else '')
        if not p.birth_place:
            p.add('missing_birth_place')
        if x not in living:
            if not p.death_date:
                p.add('missing_death_date', 'burial date only: ' + p.buri_date if p.buri_date else '')
            if not p.death_place:
                p.add('missing_death_place', 'burial place only: ' + p.buri_place if p.buri_place else '')
        fa, mo = tree.father(x), tree.mother(x)
        par_fams = [f for f in p.famc if f in tree.fams]
        if len(par_fams) > 1:
            sets = [' + '.join(P[s].name for s in (tree.fams[f].husb, tree.fams[f].wife) if s in P) or f
                    for f in par_fams]
            p.add('multiple_parent_sets', ' / '.join(sets))
        if not fa and not mo:
            p.add('end_of_line', 'no parents in tree')
        elif not fa:
            p.add('missing_father')
        elif not mo:
            p.add('missing_mother')
        if p.sex not in ('M', 'F'):
            p.add('missing_sex')
        if not p.cites:
            p.add('no_sources')
        elif is_tree_only(tree, p):
            p.add('tree_only_sources', '; '.join(sorted({tree.source_title(s) for s in p.sources})))
        # red flags on the person
        by, dy = p.by, p.dy
        if by and dy and dy < by:
            p.add('death_before_birth', f'born {by}, died {dy}')
        if by and dy and dy - by > 105:
            p.add('lifespan_over_105', f'{by} to {dy} = {dy - by} years')
        for place in p.places:
            for code, detail in place_issues(place):
                p.add(code, detail)
        hits = title_hits(p)
        if hits:
            p.add('title_or_nobility', ', '.join(hits))
        legend = sorted({h.lower() for h in LEGEND_RE.findall(p.name)})
        if legend:
            p.add('legend_tradition', ', '.join(legend))
        if est.get(x) and est[x] < 1600:
            p.add('pre_1600', f'born {"about " if not p.by else ""}{est[x]}')

    for p in P.values():
        tok = (re.findall(r'[a-z]+', fold(p.given)) or [''])[0]
        if p.sex == 'M' and tok in FEMALE_NAMES or p.sex == 'F' and tok in MALE_NAMES:
            p.add('sex_role_mismatch', f'given name {tok.title()} but sex {p.sex}')

    for f in tree.fams.values():
        h, w = P.get(f.husb), P.get(f.wife)
        if h and h.sex == 'F':
            h.add('sex_role_mismatch', f'listed as husband in {f.xref} but sex F')
        if w and w.sex == 'M':
            w.add('sex_role_mismatch', f'listed as wife in {f.xref} but sex M')
        if h and w:
            for a, b in ((h, w), (w, h)):
                one_fam = len(a.fams) == 1
                if not (f.marr_date or (one_fam and a.indi_marr_date)):
                    a.add('missing_marriage_date', f'with {b.name} ({b.xref.strip("@")})')
                if not (f.marr_place or (one_fam and a.indi_marr_place)):
                    a.add('missing_marriage_place', f'with {b.name} ({b.xref.strip("@")})')
        for place in f.places:
            for code, detail in place_issues(place):
                for s in (h, w):
                    if s:
                        s.add(code, detail)
        for cx in f.children:
            c = P.get(cx)
            if not c or not c.by:
                continue
            for role, par in (('father', h), ('mother', w)):
                if not par:
                    continue
                approx = ' (approximate dates)' if (c.by_approx or par.by_approx) else ''
                who = f'{role} {par.name} ({par.xref.strip("@")})'
                if par.by:
                    gap = c.by - par.by
                    if gap < 0:
                        c.add('parent_born_after_child', f'{who} born {par.by}, child born {c.by}{approx}')
                    elif gap < 14:
                        c.add('parent_under_14', f'{who} aged {gap} at birth{approx}')
                    elif role == 'mother' and gap > 50:
                        c.add('mother_over_50', f'{who} aged {gap} at birth{approx}')
                    elif role == 'father' and gap > 75:
                        c.add('father_over_75', f'{who} aged {gap} at birth{approx}')
                if par.dy and par.by != par.dy:
                    limit = par.dy + (1 if role == 'father' else 0)
                    if c.by > limit:
                        c.add(f'born_after_{role}_death', f'{who} died {par.dy}, child born {c.by}{approx}')
            for par in (h, w):
                if not par:
                    continue
                cc, pc = country_of(c.birth_place), country_of(par.birth_place)
                if cc and pc and cc != pc and not ({cc, pc} & NORTH_AMERICA) and not {cc, pc} <= BRITAIN:
                    c.add('country_jump', f'born {cc}, parent {par.name} ({par.xref.strip("@")}) born {pc}')

    # duplicates
    groups = defaultdict(list)
    for x, p in P.items():
        k = name_key(p)
        if k:
            groups[k].append(p)
    for k, ps in groups.items():
        for i, a in enumerate(ps):
            for b in ps[i + 1:]:
                same_parents = bool(set(tree.parents(a.xref)) & set(tree.parents(b.xref))) or \
                    bool(set(a.famc) & set(b.famc))
                same_place = first_comp(a.birth_place) and first_comp(a.birth_place) == first_comp(b.birth_place)
                same_spouse = bool(set(tree.spouses(a.xref)) & set(tree.spouses(b.xref)))
                if a.by and b.by:
                    hit = abs(a.by - b.by) <= 2 and (same_parents or same_place or same_spouse)
                else:
                    hit = not a.by and not b.by and (same_parents or same_spouse)
                if hit:
                    why = 'same parents' if same_parents else 'same spouse' if same_spouse else 'same birth place'
                    a.add('possible_duplicate', f'{b.short()}, {why}')
                    b.add('possible_duplicate', f'{a.short()}, {why}')
    return living


GAP_CODES = ['missing_birth_date', 'missing_birth_place', 'missing_death_date', 'missing_death_place',
             'end_of_line', 'missing_father', 'missing_mother', 'missing_marriage_date',
             'missing_marriage_place', 'no_sources', 'missing_sex']
SEVERITY = {'death_before_birth': 10, 'parent_born_after_child': 10, 'parent_under_14': 9,
            'born_after_mother_death': 9, 'mother_over_50': 8, 'father_over_75': 7,
            'born_after_father_death': 7, 'lifespan_over_105': 7, 'sex_role_mismatch': 6,
            'possible_duplicate': 6, 'multiple_parent_sets': 6, 'legend_tradition': 6, 'country_jump': 5, 'title_or_nobility': 4,
            'place_junk': 3, 'tree_only_sources': 3, 'place_numeric_id': 2, 'pre_1600': 2}
SUSPECT_CODES = {'title_or_nobility', 'legend_tradition', 'pre_1600'}


def weakness(p):
    c = p.codes()
    if 'no_sources' in c:
        return 3
    if 'tree_only_sources' in c:
        return 2
    return 1 if len(p.sources) < 2 else 0


# ---------------------------------------------------------------- suspicious links

def find_suspicious_links(tree, root, rels):
    P = tree.people
    base = hop_distances(tree, root)
    found = []
    for cx, c in P.items():
        if cx not in base or c.codes() & SUSPECT_CODES:
            continue
        for px in tree.parents(cx):
            p = P[px]
            reasons = []
            pc = p.codes() & SUSPECT_CODES
            for code, detail in p.flags:
                if code in pc:
                    reasons.append(f'parent {code.replace("_", " ")}: {detail}')
            for code, detail in c.flags:
                if code == 'country_jump' and px.strip('@') in detail:
                    reasons.append(f'country jump: child {detail}')
            if not reasons:
                continue
            # "above" = the parent and all their ancestors; "detached" = everyone who loses their
            # connection to the root person if that whole upper branch goes (the branch plus its other descendants).
            above = set(ancestors(tree, px))
            detached = set(base) - set(hop_distances(tree, root, removed=above))
            titled = [y for y in detached | above if P[y].codes() & {'title_or_nobility', 'legend_tradition'}]
            if pc & {'title_or_nobility', 'legend_tradition'} or titled:
                sev = 'high'
            elif any(r.startswith('country jump') for r in reasons):
                sev = 'medium'
            else:
                sev = 'low'
            years = [P[y].by for y in detached | above if P[y].by]
            found.append(dict(child=cx, parent=px, reasons=reasons, severity=sev, detached=detached,
                              above=above, titled=titled, earliest=min(years) if years else None,
                              dist=base[cx], direct=rels[cx]['direct'] or cx == root))
    rank = {'high': 0, 'medium': 1, 'low': 2}
    found.sort(key=lambda b: (not b['direct'], rank[b['severity']], b['dist'], P[b['child']].name))
    top, covered = [], {}
    for b in found:
        owner = next((t for t in top if b['child'] in t['detached']), None)
        if owner:
            owner.setdefault('nested', []).append(b)
        else:
            top.append(b)
    for i, b in enumerate(top, 1):
        b['n'] = i
        for y in b['detached'] | b['above']:
            covered.setdefault(y, b)
    return top, covered


def disconnected_clusters(tree, root):
    """Connected groups of people with no parent/child/spouse path to root, largest first."""
    seen = set(hop_distances(tree, root))
    clusters = []
    for x in tree.people:
        if x in seen:
            continue
        comp = set(hop_distances(tree, x))
        seen |= comp
        clusters.append(comp)
    clusters.sort(key=len, reverse=True)
    return clusters


# ---------------------------------------------------------------- output

LABELS = {'missing_birth_date': 'birth date', 'missing_birth_place': 'birth place',
          'missing_death_date': 'death date', 'missing_death_place': 'death place',
          'end_of_line': 'both parents', 'missing_father': 'father', 'missing_mother': 'mother',
          'missing_marriage_date': 'marriage date', 'missing_marriage_place': 'marriage place',
          'no_sources': 'any source', 'missing_sex': 'sex'}


def person_line(p, rel, extra=''):
    gaps = [LABELS[c] for c in GAP_CODES if c in p.codes()]
    reds = sorted({c for c in p.codes() if c in SEVERITY}, key=lambda c: -SEVERITY[c])
    bits = [f'{len(p.cites)} cites / {len(p.sources)} sources / {len(p.apids)} records']
    if gaps:
        bits.append('needs: ' + ', '.join(gaps))
    if reds:
        bits.append('flags: ' + ', '.join(r.replace('_', ' ') for r in reds))
    return f'- {p.short()}, {rel["label"]}{extra}. ' + '; '.join(bits)


def cluster_lines(tree, clusters):
    P = tree.people
    singles = sum(1 for c in clusters if len(c) == 1)
    big = [c for c in clusters if len(c) > 1]
    out = [f'{sum(len(c) for c in clusters)} people in {len(clusters)} groups have no parent, child or spouse '
           f'path to the root person ({len(big)} groups of 2+, {singles} single people). These are the tree\'s floating '
           'branches: either a link to the root person is missing, or they were attached and later cut. Verify the '
           'intended link before adding it back, or prune.', '']
    for i, c in enumerate(big, 1):
        titled = [y for y in c if P[y].codes() & {'title_or_nobility', 'legend_tradition'}]
        bad = [y for y in c if P[y].codes() & {'parent_born_after_child', 'death_before_birth'}]
        years = [P[y].by for y in c if P[y].by]
        surnames = Counter(fold(P[y].surname).title() for y in c if P[y].surname).most_common(4)
        sample = sorted(c, key=lambda y: (y not in titled, P[y].by or 9999))[:4]
        out.append(f'- Group {i}: {len(c)} people, {len(titled)} titled/legend, {len(bad)} with impossible '
                   f'dates' + (f', born {min(years)} to {max(years)}' if years else '')
                   + '; surnames ' + ', '.join(f'{s} {n}' for s, n in surnames)
                   + '; e.g. ' + '; '.join(P[y].short() for y in sample))
    return out


def write_csv(tree, rels, living, path):
    cols = ['xref', 'name', 'sex', 'birth_date', 'birth_place', 'death_date', 'death_place',
            'father_xref', 'father_name', 'mother_xref', 'mother_name', 'spouses', 'children_count',
            'generation', 'direct_ancestor', 'relationship', 'line', 'source_citations',
            'distinct_sources', 'apid_records', 'member_tree_links', 'plausibly_living', 'flags',
            'flag_details']
    P = tree.people
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for x, p in P.items():
            fa, mo, r = tree.father(x), tree.mother(x), rels[x]
            w.writerow([x.strip('@'), p.name, p.sex, p.birth_date, p.birth_place, p.death_date,
                        p.death_place, (fa or '').strip('@'), P[fa].name if fa else '',
                        (mo or '').strip('@'), P[mo].name if mo else '',
                        '; '.join(f'{P[s].name} [{s.strip("@")}]' for s in tree.spouses(x)),
                        len(tree.children(x)), '' if r['gen'] is None else r['gen'],
                        'yes' if r['direct'] else 'no', r['label'], r['line'], len(p.cites),
                        len(p.sources), len(p.apids), len(p.tree_apids), 'yes' if x in living else 'no',
                        ';'.join(c for c, _ in p.flags),
                        ' | '.join(f'{c}: {d}' if d else c for c, d in p.flags)])


def write_queue(tree, root, rels, living, top, covered, clusters, path):
    P = tree.people
    out = ['# Ancestry tree work queue', '',
           f'Root: {P[root].short()}. Generated {datetime.date.today()} by ged_audit.py.',
           'Plausibly living people (no death, born or estimated after 1930) are left out of (a), (c) and (d).',
           'Each line: name (xref, dates), relationship. cites / distinct sources / attached Ancestry records '
           '(record _APIDs, not member-tree links); what is missing; red flags.', '']

    def high_branch(x):
        b = covered.get(x)
        return b if b and b['severity'] == 'high' else None

    direct = [x for x, r in rels.items() if r['direct'] and x not in living]
    in_high = [x for x in direct if high_branch(x)]
    a_list = [x for x in direct if not high_branch(x) and (P[x].codes() & (set(GAP_CODES) | set(SEVERITY)))]
    a_list.sort(key=lambda x: (rels[x]['a'], -weakness(P[x]), -len(P[x].flags), P[x].name))
    out += [f'## (a) Direct ancestors with gaps ({len(a_list)})', '',
            f'Ordered by generation, weakest evidence first. {len(in_high)} direct ancestors above a '
            'high-severity suspicious link are left out here and covered in (b).', '']
    gen = None
    for x in a_list:
        g = rels[x]['a']
        if g != gen:
            out += ['', f'### Generation {g}', '']
            gen = g
        b = covered.get(x)
        extra = f', {rels[x]["line"]}' + (f' [above suspicious link #{b["n"]}]' if b else '')
        out.append(person_line(P[x], rels[x], extra))

    out += ['', f'## (b) Suspicious branches to verify or prune ({len(top)} links)', '',
            'Each entry names the parent-child link where the line first reaches titled, legendary, '
            'pre-1600 or cross-country ancestry. "Detach" = people who lose their connection to the root person if the upper '
            'branch is removed (the parent, their ancestors, and those ancestors\' other descendants and spouses); '
            '"above" = the parent plus all of the parent\'s ancestors.', '']
    for b in top:
        c, p = P[b['child']], P[b['parent']]
        out.append(f'### #{b["n"]} [{b["severity"]}] {c.short()} -> {p.short()}')
        out.append(f'- Child is {rels[b["child"]]["label"]} ({rels[b["child"]]["line"]}); parent is '
                   f'{rels[b["parent"]]["label"]}.')
        out.append('- Why: ' + '; '.join(b['reasons']))
        out.append(f'- Hanging off this link: {len(b["detached"])} detach with the branch, {len(b["above"])} above, '
                   f'{len(b["titled"])} titled/legend names among them'
                   + (f', earliest birth year {b["earliest"]}' if b['earliest'] else '') + '.')
        if b['titled']:
            names = sorted(b['titled'], key=lambda y: rels[y]['a'] if rels[y]['a'] is not None else 99)[:4]
            out.append('- Titled/legend examples: ' + '; '.join(P[y].name for y in names))
        for who, q in (('child', c), ('parent', p)):
            titles = sorted({tree.source_title(s) for s in q.sources})
            kind = 'no sources' if not titles else 'member trees only' if is_tree_only(tree, q) else \
                'compiled/peerage only' if all(COMPILED_RE.search(t) or TREE_SOURCE_RE.search(t) for t in titles) \
                else 'has record sources'
            out.append(f'- Evidence, {who}: {len(q.cites)} cites, {len(q.apids)} records, {kind}'
                       + (': ' + '; '.join(titles[:4]) + (' ...' if len(titles) > 4 else '') if titles else ''))
        chain = bfs_path(tree, root, b['child'])
        if len(chain) > 1:
            below = chain[-4:]
            out.append('- Line below (evidence thins where cites drop): ' +
                       ' -> '.join(f'{P[y].name} [{len(P[y].cites)}]' for y in below))
        nested = b.get('nested', [])
        if nested:
            out.append(f'- Further suspicious links inside this branch ({len(nested)}): ' + '; '.join(
                f'{P[n["child"]].name} -> {P[n["parent"]].name} ({n["severity"]})' for n in nested[:8])
                + (' ...' if len(nested) > 8 else ''))
        out.append('')

    out += ['### Floating branches (not connected to the root person)', ''] + cluster_lines(tree, clusters) + ['']

    coll = [x for x, r in rels.items() if r['blood'] and not r['direct'] and x != root and x not in living
            and not high_branch(x) and P[x].codes() & set(GAP_CODES)]
    coll.sort(key=lambda x: (rels[x]['b'], rels[x]['a'], -weakness(P[x]), P[x].name))
    out += [f'## (c) Siblings and collateral relatives with gaps ({len(coll)})', '',
            'Siblings of direct ancestors first (nearest generation first), then their descendants.', '']
    for x in coll:
        out.append(person_line(P[x], rels[x], f', {rels[x]["line"]}'))

    spouse_side = [x for x, r in rels.items() if r['line'] == 'spouse side' and r.get('spouse_line_direct')
           and x not in living and not high_branch(x) and P[x].codes() & (set(GAP_CODES) | set(SEVERITY))]
    spouse_side.sort(key=lambda x: (rels[x]['a'], -weakness(P[x]), P[x].name))
    out += ['', f'## (d) Spouse side: the spouse and their direct ancestors with gaps ({len(spouse_side)})', '']
    for x in spouse_side:
        out.append(person_line(P[x], rels[x], f', generation {rels[x]["a"]} from the spouse'))
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(out) + '\n')


def write_summary(tree, root, rels, living, top, covered, clusters, path, ged_path):
    P = tree.people
    flag_counts = Counter(c for p in P.values() for c in p.codes())
    lines = Counter(r['line'] for r in rels.values())
    direct = {x: r['a'] for x, r in rels.items() if r['direct']}
    out = ['# Family tree gap audit: summary', '',
           f'Input: `{ged_path}` (read only). Generated {datetime.date.today()} by ged_audit.py.',
           f'Relationships are to {P[root].short()}.', '',
           '## Counts', '',
           f'- People: {len(P)}; families: {len(tree.fams)}; source records: {len(tree.source_titles)}',
           f'- Sex: {sum(p.sex == "M" for p in P.values())} M, {sum(p.sex == "F" for p in P.values())} F, '
           f'{sum(p.sex not in ("M", "F") for p in P.values())} unknown',
           f'- Plausibly living (no death, born or estimated after 1930): {len(living)}',
           f'- Blood relatives of the root person: {sum(r["blood"] for r in rels.values())}',
           '- By line: ' + ', '.join(f'{k} {v}' for k, v in lines.most_common()),
           f'- Direct ancestors: {len(direct)} unique people, generations 1 to {max(direct.values()) if direct else 0}',
           f'- People with no sources: {flag_counts["no_sources"]}; member-tree-only sources: '
           f'{flag_counts["tree_only_sources"]}', '',
           '## Direct ancestors by generation', '',
           '| gen | people | of slots | birth date | birth place | death date | death place | 1+ source | record sources | above high-severity link |',
           '|---|---|---|---|---|---|---|---|---|---|']
    by_gen = defaultdict(list)
    for x, g in direct.items():
        by_gen[g].append(P[x])
    for g in sorted(by_gen):
        ps = by_gen[g]
        rec = sum(1 for p in ps if p.cites and not is_tree_only(tree, p))
        hi = sum(1 for p in ps if covered.get(p.xref) and covered[p.xref]['severity'] == 'high')
        out.append(f'| {g} | {len(ps)} | {2 ** g} | {sum(bool(p.birth_date) for p in ps)} | '
                   f'{sum(bool(p.birth_place) for p in ps)} | {sum(bool(p.death_date) for p in ps)} | '
                   f'{sum(bool(p.death_place) for p in ps)} | {sum(bool(p.cites) for p in ps)} | {rec} | {hi} |')

    out += ['', '## Flag counts (people carrying each flag)', '', '| flag | people |', '|---|---|']
    for c, n in sorted(flag_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f'| {c} | {n} |')

    eol = sorted((x for x in direct if P[x].codes() & {'end_of_line', 'missing_father', 'missing_mother'}),
                 key=lambda x: (direct[x], P[x].name))
    eol_ok = [x for x in eol if not (covered.get(x) and covered[x]['severity'] == 'high')]
    out += ['', f'## End-of-line direct ancestors ({len(eol)} total; {len(eol) - len(eol_ok)} sit above a '
            'high-severity suspicious link and are not listed)', '']
    for x in eol_ok:
        p = P[x]
        miss = 'both parents' if 'end_of_line' in p.codes() else 'father' if 'missing_father' in p.codes() else 'mother'
        b = covered.get(x)
        out.append(f'- gen {direct[x]}: {p.short()}, {rels[x]["line"]}, missing {miss}; {len(p.cites)} cites'
                   + (f' [above suspicious link #{b["n"]}, {b["severity"]}]' if b else ''))

    def well_sourced(x):
        p = P[x]
        rec = [s for s in p.sources if not TREE_SOURCE_RE.search(tree.source_title(s))]
        b = covered.get(x)
        return p.by and len(rec) >= 2 and len(p.apids) >= 2 and not (b and b['severity'] in ('high', 'medium'))

    out += ['', '## Earliest well-sourced ancestor per line', '',
            'Well-sourced = birth year known, 2+ distinct non-member-tree sources, 2+ attached Ancestry records, '
            'and not above a high or medium suspicious link.', '']
    lines_to_check = []
    fa, mo = tree.father(root), tree.mother(root)
    for label, start in (("father's side", fa), ("mother's side", mo)):
        if start:
            lines_to_check.append((label, start))
    for par_label, par in (('father', fa), ('mother', mo)):
        if not par:
            continue
        for gp_label, gp in ((f"{par_label}'s father", tree.father(par)), (f"{par_label}'s mother", tree.mother(par))):
            if gp:
                lines_to_check.append((f'{gp_label} ({P[gp].surname or P[gp].name})', gp))
    for s in tree.spouses(root):
        lines_to_check.append((f'Spouse side ({P[s].name})', s))
    for label, start in lines_to_check:
        cands = [x for x in ancestors(tree, start) if well_sourced(x)]
        if cands:
            x = min(cands, key=lambda y: (P[y].by, P[y].name))
            g = rels[x]['a'] if rels[x]['direct'] else rels[x]['gen']
            out.append(f'- {label}: {P[x].short()}, {rels[x]["label"]} (generation {g}), '
                       f'{len(P[x].sources)} sources, {len(P[x].apids)} records')
        else:
            out.append(f'- {label}: none meets the bar')

    reds = []
    for x, p in P.items():
        for c, d in p.flags:
            if c in SEVERITY and c not in ('pre_1600', 'tree_only_sources', 'title_or_nobility'):
                r = rels[x]
                close = (r['a'] + r['b']) if r['a'] is not None else 99
                reds.append((r['line'] == 'other' and r['a'] is None, -SEVERITY[c], not r['direct'], close,
                             p.name, x, c, d))
    reds.sort()
    out += ['', '## Top 25 red flags', '',
            'People connected to the root person first, then by severity, direct ancestors before collateral, then '
            'closeness. Title, pre-1600 and member-tree-only flags are left to the branch lists below.', '']
    for i, (_, _, _, _, _, x, c, d) in enumerate(reds[:25], 1):
        out.append(f'{i}. **{c.replace("_", " ")}**: {P[x].short()}, {rels[x]["label"]}. {d}')

    out += ['', f'## Suspicious upper branches ({len(top)} links)', '',
            '| # | severity | link (child -> parent) | child is | detach with branch | above | titled/legend | earliest year |',
            '|---|---|---|---|---|---|---|---|']
    for b in top:
        out.append(f'| {b["n"]} | {b["severity"]} | {P[b["child"]].name} ({b["child"].strip("@")}) -> '
                   f'{P[b["parent"]].name} ({b["parent"].strip("@")}) | {rels[b["child"]]["label"]} | '
                   f'{len(b["detached"])} | {len(b["above"])} | {len(b["titled"])} | {b["earliest"] or ""} |')
    out += ['', 'Full reasons and evidence per link: queue.md section (b).', '',
            '## Floating branches', ''] + cluster_lines(tree, clusters)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(out) + '\n')


def find_root(tree, name):
    want = fold(clean(name))
    hits = [x for x, p in tree.people.items() if fold(p.name) == want]
    if not hits:
        raise SystemExit(f'root person "{name}" not found')
    return max(hits, key=lambda x: len(tree.people[x].fams) + len(tree.people[x].famc))


def run(ged_path, outdir, root_name=None, root_xref=None):
    tree = load(ged_path)
    if not root_xref and not root_name:
        raise SystemExit('choose the root person: --root-name "Jane Doe" or --root @I1@')
    root = root_xref or find_root(tree, root_name)
    rels = compute_relationships(tree, root)
    est = estimate_birth_years(tree)
    living = compute_flags(tree, est)
    top, covered = find_suspicious_links(tree, root, rels)
    os.makedirs(outdir, exist_ok=True)
    write_csv(tree, rels, living, os.path.join(outdir, 'people.csv'))
    clusters = disconnected_clusters(tree, root)
    write_queue(tree, root, rels, living, top, covered, clusters, os.path.join(outdir, 'queue.md'))
    write_summary(tree, root, rels, living, top, covered, clusters, os.path.join(outdir, 'summary.md'), ged_path)
    return tree, rels, living, top


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('ged')
    ap.add_argument('outdir')
    ap.add_argument('--root-name', help='name of the root (home) person, e.g. "Jane Doe"')
    ap.add_argument('--root', help='root xref, e.g. @I123@ (overrides --root-name)')
    a = ap.parse_args(argv)
    if os.path.abspath(a.outdir) == os.path.dirname(os.path.abspath(a.ged)):
        raise SystemExit('refusing to write next to the input; pick another outdir')
    tree, rels, living, top = run(a.ged, a.outdir, a.root_name, a.root)
    direct = sum(r['direct'] for r in rels.values())
    print(f'{len(tree.people)} people, {len(tree.fams)} families, {len(tree.source_titles)} sources; '
          f'{direct} direct ancestors; {len(living)} plausibly living; {len(top)} suspicious links. '
          f'Wrote people.csv, queue.md, summary.md to {a.outdir}')


if __name__ == '__main__':
    main()
