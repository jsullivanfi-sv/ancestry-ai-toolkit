#!/usr/bin/env python3
"""Phase 2 delete loop: works down prune/delete-list.csv, resumable.

Usage:
    python3 -I delete_loop.py --limit 30           delete the next 30 not yet done (no new delete after --budget 480 s)
    python3 -I delete_loop.py --check 20           read-only: compare the next 20 with phase 1, print, write nothing
    python3 -I delete_loop.py --notes              add the bridge note to every person in bridges-kept.csv

Before each delete the person is re-read live and compared with phase 1 (live-unproven.jsonl, or the
GEDCOM for people phase 1 did not read live): any new or changed source, sticky, legacy note or media
means skip. Every outcome goes to phase2-progress.jsonl (one line per person); people already there
are not touched again. Stops on a sign-out, a block/challenge page, or 3 failed deletes in a row.
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402
ROOT = paths.data_dir()
sys.path.insert(0, paths.TOOLS_DIR)
sys.path.insert(0, paths.AUDIT_DIR)
import anc  # noqa: E402
import ged_audit as g  # noqa: E402

PRUNE = paths.prune_dir()
DELETE_LIST = os.path.join(PRUNE, "delete-list.csv")
BRIDGES = os.path.join(PRUNE, "bridges-kept.csv")
PROGRESS = os.path.join(PRUNE, "phase2-progress.jsonl")
LIVE = os.path.join(PRUNE, "live-unproven.jsonl")
KEEP = os.path.join(PRUNE, "keep-list.txt")
GED = os.environ.get("PRUNE_GEDCOM") or os.path.join(ROOT, "tree.ged")  # GEDCOM export taken before the prune
PHASE1_END = os.environ.get("PRUNE_BASELINE_TS", "")  # changes.jsonl lines after this ISO timestamp (other than deletes) mean the person changed
BRIDGE_NOTE = "unproven link, kept as a bridge to proven ancestors, needs a record"
BLOCK_RE = re.compile(r"(?i)access denied|error 21|captcha|challenge|verify you are human|unusual activity")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(o):
    with open(PROGRESS, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": now(), **o}, ensure_ascii=False) + "\n")


FINAL = ("deleted", "deleted-unverified", "gone-already", "skipped-changed")


def done_pids():
    """Pids whose latest outcome is final. Refused, failed and read-failed people (and bridge-note lines)
    are retried. The latest line per pid counts, so a later line can correct an earlier one."""
    if not os.path.exists(PROGRESS):
        return set()
    latest = {}
    for o in map(json.loads, filter(str.strip, open(PROGRESS, encoding="utf-8"))):
        if o.get("status") in FINAL + ("failed", "refused", "read-failed", "stopped-session"):
            latest[o["pid"]] = o["status"]
    return {p for p, s in latest.items() if s in FINAL}


def own_bridge_note(x):
    """Our phase 2 bridge sticky (run_notes): not a change by anyone else."""
    return x.get("op") == "add-note" and str(x.get("evidence") or "").startswith("Prune phase 2 skip rule")


def baselines():
    live = {}
    for l in open(LIVE, encoding="utf-8"):
        if l.strip():
            o = json.loads(l)
            live[str(o["pid"])] = o
    tree = g.load(GED)
    ged = {x.strip("@").lstrip("I"): sorted({tree.source_title(s) for s in p.sources}) for x, p in tree.people.items()}
    later = {}
    for l in open(anc.CHANGES, encoding="utf-8"):
        if not l.strip():
            continue
        x = json.loads(l)
        if (x.get("ts") or "") > PHASE1_END and x.get("pid") and not str(x.get("op", "")).startswith("delete-person") \
                and not own_bridge_note(x):
            later.setdefault(str(x["pid"]), []).append(f"{x.get('op')} {x.get('ts')}")
    return live, ged, later


def changes_since(p, pid, live, ged, later):
    """What differs from phase 1 (empty list = unchanged)."""
    out = [f"changes.jsonl: {e}" for e in later.get(pid, [])]
    srcs = sorted((s["title"] or "", str(s.get("collection_id") or ""), str(s.get("record_id") or "")) for s in p["sources"])
    stickies = sorted((s.get("title") or "", s.get("content") or "") for s in p["notes"]["stickies"]
                      if not (s.get("title") == "Unproven bridge" and BRIDGE_NOTE in (s.get("content") or "")))
    if pid in live and "error" not in live[pid]:
        b = live[pid]
        bs = sorted((s["title"] or "", str(s.get("collection_id") or ""), str(s.get("record_id") or ""))
                    for s in b.get("sources") or [])
        if srcs != bs:
            out.append(f"sources {len(bs)} -> {len(srcs)}: new {sorted(set(srcs) - set(bs))[:3]}")
        bst = sorted((s.get("title") or "", s.get("content") or "") for s in b.get("stickies") or [])
        if stickies != bst:
            out.append(f"stickies {len(bst)} -> {len(stickies)}")
        if (p["notes"]["legacy_note"] or None) != (b.get("legacy_note") or None):
            out.append("legacy note changed")
        if p.get("media_count") != b.get("media_count"):
            out.append(f"media {b.get('media_count')} -> {p.get('media_count')}")
    else:  # not read live in phase 1: compare sources with the pre-prune GEDCOM, any sticky is new to us
        titles = sorted({t for t, _, _ in srcs})
        if titles != ged.get(pid, []):
            out.append(f"sources differ from the pre-prune GEDCOM: {ged.get(pid)} -> {titles}")
        if stickies:
            out.append(f"{len(stickies)} sticky note(s), not checked in phase 1: {stickies[0][0][:60]}")
        if p["notes"]["legacy_note"]:
            out.append("has a legacy note")
    return out


def evidence(row):
    return f"Prune: {row['reason']}. Unproven people removed from the tree; backup GEDCOM exported first."[:900]


def run_deletes(limit, check_only, budget=480):
    rows = list(csv.DictReader(open(DELETE_LIST, encoding="utf-8")))
    done = done_pids()
    todo = [r for r in rows if r["pid"] not in done][:limit]
    live, ged, later = baselines()
    print(f"{len(rows)} on the list, {len(done)} done, {len(todo)} this run", flush=True)
    fails = n_del = 0
    t0 = time.time()
    with anc.Ancestry() as a:
        for i, r in enumerate(todo, 1):
            pid = r["pid"]
            if time.time() - t0 > budget:
                print(f"time budget {budget}s used, stopping before {pid}", flush=True)
                break
            try:
                p = a.person(pid, with_hints=False)
            except anc.SessionExpired as e:
                print(f"STOP signed out: {e}", flush=True)
                return 3
            except anc.AncError as e:
                if BLOCK_RE.search(str(e)):
                    print(f"STOP block/challenge: {e}", flush=True)
                    return 3
                try:
                    gone = anc.person_gone(a, pid)
                except anc.SessionExpired:
                    raise
                except anc.AncError:
                    gone = False  # e.g. HTTP 500: retried on the next run
                if not check_only:
                    log({"pid": pid, "name": r["name"], "status": "gone-already" if gone else "read-failed",
                         "detail": str(e)[:300]})
                print(f"{i} {pid} {r['name']}: read failed ({'gone' if gone else e})", flush=True)
                continue
            diff = changes_since(p, pid, live, ged, later)
            if check_only:
                print(f"{i} {pid} {r['name']}: {'CHANGED ' + '; '.join(diff) if diff else 'unchanged'}", flush=True)
                continue
            if diff:
                log({"pid": pid, "name": r["name"], "status": "skipped-changed", "detail": diff})
                print(f"{i} {pid} {r['name']}: SKIP changed: {'; '.join(diff)}", flush=True)
                continue
            try:
                res = anc.op_delete_person(a, pid, apply=True, evidence=evidence(r), confidence="high", keep_file=KEEP)
            except anc.SessionExpired as e:
                log({"pid": pid, "name": r["name"], "status": "stopped-session", "detail": str(e)[:300]})
                print(f"STOP signed out: {e}", flush=True)
                return 3
            except anc.AncError as e:
                msg = str(e)
                if msg.startswith("refusing to delete"):
                    log({"pid": pid, "name": r["name"], "status": "refused", "detail": msg[:300]})
                    print(f"{i} {pid} {r['name']}: REFUSED {msg[:150]}", flush=True)
                    continue
                fails += 1
                log({"pid": pid, "name": r["name"], "status": "failed", "detail": msg[:300]})
                print(f"{i} {pid} {r['name']}: FAILED {msg[:200]}", flush=True)
                if BLOCK_RE.search(msg):
                    print("STOP block/challenge", flush=True)
                    return 3
                if fails >= 3:
                    print("STOP 3 failures in a row", flush=True)
                    return 2
                continue
            ok = res.get("verified")
            # Addendum 2: an unreadable relative (often a transient HTTP 500) is rechecked later with
            # recheck_relatives.py (2 min apart, 3 tries); it is not a failed verification unless that fails.
            unread = sorted(rp for rp, v in (res.get("relatives_after") or {}).items() if v is None)
            only_unread = not ok and unread and all(p.endswith("can no longer be read") for p in res["problems"])
            log({"pid": pid, "name": r["name"], "status": "deleted" if ok else "deleted-unverified",
                 "connected": r["connected"], "problems": res.get("problems"), "notes": res.get("notes"),
                 **({"recheck": unread} if only_unread else {})})
            print(f"{i} {pid} {r['name']}: {'deleted' if ok else 'UNVERIFIED ' + '; '.join(res['problems'])} "
                  f"({int(time.time() - t0)}s)", flush=True)
            if only_unread:
                kept = sorted(set(unread) & anc.read_keep_list(KEEP))
                if kept:
                    print(f"STOP kept relative(s) unreadable {kept}: run recheck_relatives.py {pid}", flush=True)
                    return 4
                n_del += 1
                continue
            if ok:
                fails = 0
                n_del += 1
            else:
                fails += 1
                if fails >= 3:
                    print("STOP 3 failed verifications in a row", flush=True)
                    return 2
    print(f"run done: {n_del} deleted in {int(time.time() - t0)}s", flush=True)
    return 0


def run_notes():
    rows = list(csv.DictReader(open(BRIDGES, encoding="utf-8")))
    done = {json.loads(l)["pid"] for l in open(PROGRESS, encoding="utf-8") if l.strip()
            and json.loads(l).get("status") == "bridge-noted"} if os.path.exists(PROGRESS) else set()
    with anc.Ancestry() as a:
        for r in rows:
            if r["pid"] in done:
                continue
            res = anc.op_add_note(a, r["pid"], f"Prune phase 2: {BRIDGE_NOTE}.", title="Unproven bridge",
                                  apply=True, evidence="Prune phase 2 skip rule: keeps proven ancestors connected "
                                  "to the home person", confidence="high")
            ok = res.get("verified", True) is not False
            log({"pid": r["pid"], "name": r["name"], "status": "bridge-noted" if ok else "bridge-note-failed",
                 "detail": res.get("problems")})
            print(r["pid"], r["name"], "noted" if ok else f"FAILED {res.get('problems')}", flush=True)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--check", type=int, help="read-only comparison of the next N")
    ap.add_argument("--notes", action="store_true")
    ap.add_argument("--budget", type=int, default=480, help="start no new delete after this many seconds")
    a = ap.parse_args()
    if a.notes:
        return run_notes()
    if a.check:
        return run_deletes(a.check, True)
    return run_deletes(a.limit, False, a.budget)


if __name__ == "__main__":
    sys.exit(main())
