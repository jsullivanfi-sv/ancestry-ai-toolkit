#!/usr/bin/env python3
"""Read-only walk of your LIVE Ancestry tree upward from chosen root people.
Writes audit/live-pedigree.json {ts, people:{pid:{name,life,f,m}}} in the data directory; frontier.py prefers it.
Uses tools/anc.py person (read-only). Spaced 2 s per call; capped at MAXCALLS.

Usage: python3 tools/frontier_live.py [MAXCALLS]
  FRONTIER_ROOTS     comma-separated root person ids (PID or PID=Label), required
  ANC_TREE_ID        your tree id (required by anc.py)
"""
import json, subprocess, time, datetime, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
T = paths.data_dir() + os.sep
OUT = T + 'audit/live-pedigree.json'
ROOTS = [x.strip().partition('=')[0].strip().lstrip('I').strip('@')
         for x in os.environ.get('FRONTIER_ROOTS', '').split(',') if x.strip()]
if not ROOTS:
    sys.exit('set FRONTIER_ROOTS to one or more person ids')
MAXCALLS = int(sys.argv[1]) if len(sys.argv) > 1 else 1500
people, queue, calls = {}, list(ROOTS), 0
while queue and calls < MAXCALLS:
    pid = queue.pop(0)
    if pid in people: continue
    calls += 1
    try:
        r = subprocess.run(['python3', os.path.join(HERE, 'anc.py'), 'person', pid], capture_output=True, text=True, timeout=90)
        j = json.loads(r.stdout)
    except Exception as e:
        print('fail', pid, e, file=sys.stderr); time.sleep(5); continue
    rec = {'name': j.get('name'), 'life': '', 'f': None, 'm': None}
    for p in j.get('parents') or []:
        if p.get('rel') in ('father', 'mother'):
            rec['f' if p['rel'] == 'father' else 'm'] = p['pid']
            queue.append(p['pid'])
    b = next((f for f in j.get('facts', []) if f.get('type') == 'Birth' and not f.get('alternate')), {})
    d = next((f for f in j.get('facts', []) if f.get('type') == 'Death' and not f.get('alternate')), {})
    rec['life'] = f"b {b.get('date') or ''} {b.get('place') or ''} | d {d.get('date') or ''} {d.get('place') or ''}"
    people[pid] = rec
    time.sleep(2)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
tmp = OUT + '.tmp'
json.dump({'ts': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'complete': not queue,
           'calls': calls, 'people': people}, open(tmp, 'w'))
os.replace(tmp, OUT)
print(f'{len(people)} people, {calls} calls, complete={not queue}')
