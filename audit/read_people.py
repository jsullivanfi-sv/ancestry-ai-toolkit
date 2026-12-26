"""Read-only: fresh person reads for the fix-v3 audit.

Usage: read_people.py OUT.json [PID ...]
With no PIDs: every pid (and spouseId) of the verified:false entries in changes.jsonl, plus
no extra people.
"""
import json
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
import anc  # noqa: E402

EXTRA = []  # optional extra pids: pass them on the command line


def default_pids():
    s = []
    for line in open(paths.changes_file()):
        r = json.loads(line)
        if r.get("verified") is False:
            s.append(r["pid"])
            sp = (r.get("request") or {}).get("spouseId")
            if sp:
                s.append(sp)
    return list(dict.fromkeys(s + EXTRA))


out, pids = sys.argv[1], sys.argv[2:] or default_pids()
print(len(pids), "people", file=sys.stderr)
res = {}
with anc.Ancestry() as a:
    for pid in pids:
        try:
            res[pid] = a.person(pid, with_hints=False)
        except anc.AncError as e:
            res[pid] = {"error": str(e)}
        print(pid, res[pid].get("name") or res[pid].get("error"), file=sys.stderr)
        time.sleep(1)
with open(out, "w") as fh:
    json.dump({"ts": anc._now(), "people": res}, fh, indent=1, ensure_ascii=False, default=str)
