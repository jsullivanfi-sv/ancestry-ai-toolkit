#!/usr/bin/env python3
"""Print lines in text sources that match the drop rules in a privacy rules file. Read-only.

Usage:
    python3 sanitize/probe.py --rules sanitize/privacy_rules.example.json [FILE ...]
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sanitize as sz  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rules', required=True)
    ap.add_argument('--sources')
    ap.add_argument('files', nargs='*')
    a = ap.parse_args(argv)
    rules = sz.load_rules(a.rules)
    if a.files:
        paths = [os.path.abspath(p) for p in a.files]
    else:
        paths = [p for _, p in sz.load_sources(a.sources, rules)]
    for p in paths:
        if not p.endswith(sz.TEXT_EXT):
            continue
        per_file = rules.get('files', {}).get(os.path.basename(p), [])
        drop = {r.get('name', r['pattern'][:30]): r['pattern'] for r in per_file + rules.get('global', [])
                if r['action'] in ('line', 'block', 'section')}
        for i, line in enumerate(open(p, encoding='utf-8', errors='replace'), 1):
            hits = [k for k, rx in drop.items() if re.search(rx, line)]
            if hits:
                print(f"{os.path.basename(p)}:{i} [{','.join(hits)}] {line.strip()[:220]}")


if __name__ == '__main__':
    main()
