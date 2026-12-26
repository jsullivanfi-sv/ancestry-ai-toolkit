#!/usr/bin/env python3
"""Scan text sources for living-person details, contact details and private markers. Read-only.

Usage:
    python3 sanitize/scan.py --rules sanitize/privacy_rules.example.json [FILE ...]
    python3 sanitize/scan.py --rules my_rules.json --sources sources.json

Prints one line per file with the number of matches for each pattern in the rules file's "scan" object.
"""
import argparse
import json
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
    pats = rules.get('scan', {})
    if a.files:
        paths = [os.path.abspath(p) for p in a.files]
    else:
        paths = [p for _, p in sz.load_sources(a.sources, rules)]
    for p in paths:
        if not p.endswith(sz.TEXT_EXT):
            continue
        s = open(p, encoding='utf-8', errors='replace').read()
        r = {k: len(re.findall(v, s)) for k, v in pats.items()}
        print(os.path.basename(p)[:45].ljust(46), str(len(s) // 1000).rjust(4), 'k', {k: v for k, v in r.items() if v})


if __name__ == '__main__':
    main()
