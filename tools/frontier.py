#!/usr/bin/env python3
"""Frontier: direct ancestors of chosen root people who are missing a parent.

Built from audit/people.csv (the ged_audit.py output) plus parent adds/unlinks in changes.jsonl.
If audit/live-pedigree.json exists and is complete (from frontier_live.py), it is used instead.
Writes frontier.md in the data directory (read by a research planner). Read-only on its inputs.

Configuration (see tools/paths.py):
  GENEALOGY_DATA_DIR   holds audit/people.csv, audit/live-pedigree.json, changes.jsonl
  FRONTIER_ROOTS       comma-separated roots as PID or PID=Label, e.g. "100000000001=Paternal,100000000002=Maternal"
  FRONTIER_OUT         output file (default $GENEALOGY_DATA_DIR/frontier.md)
"""
import csv, json, collections, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

T = paths.data_dir() + os.sep
OUT = os.environ.get('FRONTIER_OUT') or paths.data_path('frontier.md')


def roots_from_env():
    roots = []
    for item in os.environ.get('FRONTIER_ROOTS', '').split(','):
        item = item.strip()
        if not item:
            continue
        pid, _, label = item.partition('=')
        pid = pid.strip().lstrip('I').strip('@')
        roots.append((pid, label.strip() or f'ROOT {pid}'))
    if not roots:
        sys.exit('set FRONTIER_ROOTS to one or more person ids, e.g. FRONTIER_ROOTS="100000000001=Paternal"')
    return roots


par = collections.defaultdict(dict); names = {}; info = {}
LIVE_TS = None
try:
    LV = json.load(open(T + 'audit/live-pedigree.json'))
    if LV.get('complete'):
        LIVE_TS = LV['ts']
        for k, r in LV['people'].items():
            names[k] = r['name']; info[k] = (r['life'], '', '', '')
            if r['f']: par[k]['f'] = r['f']
            if r['m']: par[k]['m'] = r['m']
except Exception:
    LIVE_TS = None
for r in ([] if LIVE_TS else csv.DictReader(open(T + 'audit/people.csv', newline=''))):
    k = r['xref'].lstrip('I'); names[k] = r['name']
    info[k] = (r['birth_date'], r['birth_place'], r['death_date'], r['death_place'])
    if r['father_xref']: par[k]['f'] = r['father_xref'].lstrip('I')
    if r['mother_xref']: par[k]['m'] = r['mother_xref'].lstrip('I')
if os.path.exists(T + 'changes.jsonl'):
    for l in open(T + 'changes.jsonl'):
        try: j = json.loads(l)
        except Exception: continue
        if LIVE_TS and str(j.get('ts', '')) <= LIVE_TS: continue
        op = j.get('op'); a = j.get('after') or {}
        if op in ('add-father', 'add-mother') and a.get('new_pid'):
            par[j['pid']]['f' if op == 'add-father' else 'm'] = a['new_pid']
            names[a['new_pid']] = (a.get('new_person') or {}).get('name', '?')
        if op == 'unlink-parent':
            pass  # unlink details vary; an audit refresh resolves these


def walk(root):
    out, st, seen = [], [(root, 0, '')], set()
    while st:
        p, g, path = st.pop()
        if p in seen: continue
        seen.add(p); f = par[p].get('f'); m = par[p].get('m')
        if g >= 1 and (not f or not m):
            out.append((g, p, ('father' if not f else '') + (' mother' if not m else ''), path))
        for x, lab in ((f, 'F'), (m, 'M')):
            if x: st.append((x, g + 1, path + lab))
    return sorted(out)


def main():
    roots = roots_from_env()
    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    with open(OUT, 'w') as o:
        o.write("# Frontier: oldest known ancestors with a missing parent\n")
        o.write("Auto-built by tools/frontier.py. g = generations above the root; path F/M from the root.\n")
        o.write("Tree adds since the audit are included; check newer research reports before tasking a person.\n\n")
        for root, side in roots:
            o.write(f"## {side}\n")
            for g, p, miss, path in walk(root):
                b = info.get(p, ('', '', '', ''))
                o.write(f"- g{g} {path} | {names.get(p, '?')} | pid {p} | {b[0]} | missing:{miss}\n" if LIVE_TS else
                        f"- g{g} {path} | {names.get(p, '?')} | pid {p} | b {b[0]} {b[1]} | d {d_or(b)} | missing:{miss}\n")
            o.write("\n")
    print(OUT)


def d_or(b):
    return f"{b[2]} {b[3]}"


if __name__ == '__main__':
    main()
