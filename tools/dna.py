#!/usr/bin/env python3
"""Read-only AncestryDNA helper for a DNA test you can see in your signed-in Ancestry account.

Uses your signed-in research Chrome over CDP. Never messages, tags, notes, groups or edits anything.
  python3 tools/dna.py list [--min-cm N] [--side LABEL]   cached match list (name, cM, side guess)
  python3 tools/dna.py match "<name or sampleId>"    cM, segments, linked-tree info, surnames, common ancestors (page text)
  python3 tools/dna.py shared "<name or sampleId>"   shared matches (name, cM)
  python3 tools/dna.py thrulines                      saved ThruLines summary ($GENEALOGY_DATA_DIR/dna/summary.txt)

Configuration:
  ANCESTRY_DNA_GUID          GUID of the DNA test (from the URL of its match list), required for match/shared
  GENEALOGY_DATA_DIR         working data directory; expects dna/matches.json, dna/names.json,
                             optionally dna/shared.json, dna/sides.json and dna/summary.txt
  dna/sides.json             {"label": ["Known match name", ...], ...}: a match is guessed to be on a
                             side when it appears among the shared matches of one of that side's known matches.
Exit 3 = Ancestry signed out.
"""
import sys, json, time, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402
from cdp import Tab  # noqa: E402

G = os.environ.get('ANCESTRY_DNA_GUID', '').strip()
D = paths.data_path('dna') + os.sep
BASE = 'https://www.ancestry.com'


def load():
    m = json.load(open(D + 'matches.json'))
    n = json.load(open(D + 'names.json'))
    s = json.load(open(D + 'shared.json')) if os.path.exists(D + 'shared.json') else {}
    return m, n, s


def sides_config():
    p = D + 'sides.json'
    return json.load(open(p)) if os.path.exists(p) else {}


def resolve(q, n):
    if len(q) == 36 and q.count('-') == 4: return q
    hits = [k for k, v in n.items() if v.lower() == q.lower()] or [k for k, v in n.items() if q.lower() in v.lower()]
    if not hits: sys.exit(f'no match named {q!r} in the cached list; pass a sampleId')
    return hits[0]


def side(sid, s):
    S = {k: set(x[0] for x in v) for k, v in s.items()}
    for label, anchors in sides_config().items():
        group = set().union(*[S.get(a, set()) for a in anchors]) if anchors else set()
        if sid in group:
            return label
    return '?'


def need_guid():
    if not G:
        sys.exit('set ANCESTRY_DNA_GUID to the GUID of the DNA test (see the match-list URL)')


def signed_in(t):
    if '/signin' in (t.js('location.href') or ''): sys.exit(3)


def main():
    a = sys.argv[1:]
    if not a: print(__doc__); return
    m, n, s = load()
    if a[0] == 'list':
        mn = int(a[a.index('--min-cm') + 1]) if '--min-cm' in a else 39
        sd = a[a.index('--side') + 1] if '--side' in a else None
        for x in m:
            c = x['relationship']['sharedCentimorgans']
            if c < mn or c > 1000: continue
            g = side(x['sampleId'], s)
            if sd and g != sd: continue
            print(f"{c}\t{g}\t{n.get(x['sampleId'], '?')}\t{x['sampleId']}")
        return
    if a[0] == 'thrulines':
        print(open(D + 'summary.txt').read()); return
    sid = resolve(a[1], n)
    need_guid()
    with Tab() as t:
        if a[0] == 'shared':
            t.goto(f'{BASE}/discoveryui-matches/list/{G}', settle=6); signed_in(t)
            out = []
            for p in range(1, 15):
                r = t.fetch_json(f'{BASE}/api/dna/matches/{G}/matches/with/{sid}/shared?currentPage={p}&sortBy=RELATIONSHIP')
                ml = (r.get('json') or {}).get('matchList', [])
                out += ml
                if len(ml) < 20: break
                time.sleep(1.5)
            for x in out:
                print(f"{x['relationship']['sharedCentimorgans']}\t{n.get(x['sampleId'], '?')}\t{x['sampleId']}")
        elif a[0] == 'match':
            t.goto(f'{BASE}/discoveryui-matches/compare/{G}/with/{sid}', settle=8); signed_in(t)
            dna = t.fetch_json(f'{BASE}/api/dna/matches/{G}/relationships/sharedDna/{sid}').get('json')
            trees = t.fetch_json(f'{BASE}/api/dna/matches/{G}/trees/compare/{sid}').get('json')
            t.js("""(()=>{const b=[...document.querySelectorAll('button,a')].find(e=>/^Trees$/.test(e.innerText.trim()));if(b)b.click();})()""")
            for _ in range(8):
                time.sleep(2)
                txt = t.js('document.body.innerText')
                if 'Surnames' in txt or 'Common Ancestors' in txt and 'Linked Tree' in txt: break
            i = txt.find('Match list'); j = txt.find('Support Center')
            print(json.dumps({'name': n.get(sid), 'sampleId': sid, 'side_guess': side(sid, s), 'sharedDna': dna, 'trees': trees}, indent=1))
            print(txt[i:j])


if __name__ == '__main__':
    main()
