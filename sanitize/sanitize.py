#!/usr/bin/env python3
"""Build sanitized, shareable copies of research notes and other text sources (originals untouched).

For every text source (.md, .txt) the rules file can drop whole lines, drop a paragraph or bullet
block, drop a whole section (from a heading to the next heading of the same or higher level), or
substitute text. Non-text sources (PDF, images) are copied through unless excluded.
Every removal or change is written, line by line, to sanitize-report.txt.

Usage:
    python3 sanitize/sanitize.py --rules sanitize/privacy_rules.example.json --out clean/
    python3 sanitize/sanitize.py --rules my_rules.json --sources sources.json --out clean/

--sources is a JSON file listing the inputs: either a list of paths, or an object mapping
category names to lists of paths (the category letter becomes part of the display name).
Without --sources, the "sources" list in the rules file is used. Relative paths are resolved
against the rules file's directory.
"""
import argparse
import json
import os
import re

TEXT_EXT = ('.md', '.txt')
MIME = {'.md': 'text/markdown', '.txt': 'text/plain', '.pdf': 'application/pdf',
        '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png'}
GENERIC = ('check.md', 'verdict.md', 'transcriptions.md', 'findings.md', 'report.md')


def load_rules(path):
    with open(path, encoding='utf-8') as fh:
        rules = json.load(fh)
    rules['_base'] = os.path.dirname(os.path.abspath(path))
    return rules


def resolve(p, base):
    p = os.path.expanduser(p)
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(base, p))


def load_sources(sources_path, rules):
    """Return [(category, absolute path)]."""
    base = rules['_base']
    if sources_path:
        with open(sources_path, encoding='utf-8') as fh:
            d = json.load(fh)
        base = os.path.dirname(os.path.abspath(sources_path))
    else:
        d = rules.get('sources', [])
    if isinstance(d, dict):
        return [(cat, resolve(p, base)) for cat, v in d.items() for p in v]
    return [('', resolve(p, base)) for p in d]


def _rule(r):
    """Rules are objects {"action": ..., "pattern": ..., "repl": ...}."""
    return r['action'], r['pattern'], r.get('repl', '')


def is_break(line, kind):
    s = line.rstrip('\n')
    if s.startswith('#'):
        return True
    if kind == 'bullet':
        return bool(re.match(r'^(- |\* |\d+\. )', s)) or (s and not s.startswith((' ', '\t')))
    return s.startswith('**New') or s.startswith('### ') or s.startswith('## ')


def sanitize_text(path, rules, report):
    lines = open(path, encoding='utf-8', errors='replace').readlines()
    per_file = rules.get('files', {}).get(os.path.basename(path), [])
    todo = [_rule(r) for r in per_file] + [_rule(r) for r in rules.get('global', [])]
    out = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        dropped = False
        for action, pattern, _ in todo:
            if action in ('block', 'section') and re.search(pattern, ln):
                if action == 'section':
                    lvl = len(ln) - len(ln.lstrip('#'))
                    j = i + 1
                    while j < len(lines) and not (lines[j].startswith('#') and len(lines[j]) - len(lines[j].lstrip('#')) <= lvl):
                        j += 1
                else:
                    kind = 'bullet' if re.match(r'^(- |\* )', ln) else 'para'
                    j = i + 1
                    while j < len(lines) and not is_break(lines[j], kind):
                        j += 1
                report.append(f'{path}:{i + 1}-{j} DROP {action} ({j - i} lines): {ln.strip()[:160]}')
                i = j
                dropped = True
                break
            if action == 'line' and re.search(pattern, ln):
                report.append(f'{path}:{i + 1} DROP line: {ln.strip()[:160]}')
                i += 1
                dropped = True
                break
        if dropped:
            continue
        for action, pattern, repl in todo:
            if action == 'sub' and re.search(pattern, ln):
                new = re.sub(pattern, repl, ln)
                if new != ln:
                    report.append(f'{path}:{i + 1} SUB {pattern!r}')
                ln = new
        out.append(ln)
        i += 1
    return ''.join(out)


def run(rules_path, sources_path, out_dir):
    rules = load_rules(rules_path)
    base = rules['_base']
    clean = os.path.join(out_dir, 'clean')
    os.makedirs(clean, exist_ok=True)
    exclude = {resolve(p, base): why for p, why in rules.get('exclude', {}).items()}
    swap = {resolve(a, base): resolve(b, base) for a, b in rules.get('swap', {}).items()}
    report, manifest, excluded = [], [], []
    for n, (cat, p) in enumerate(load_sources(sources_path, rules), 1):
        if p in exclude:
            excluded.append((p, exclude[p]))
            continue
        p = swap.get(p, p)
        base_name = os.path.basename(p)
        if base_name in GENERIC:
            base_name = os.path.basename(os.path.dirname(p)) + '--' + base_name
        src = p
        if p.endswith(TEXT_EXT):
            src = os.path.join(clean, f'{n:03d}-{base_name}')
            with open(src, 'w', encoding='utf-8') as fh:
                fh.write(sanitize_text(p, rules, report))
        letter = cat.split('.')[0].strip()
        display = f'{letter} | {base_name}' if letter else base_name
        manifest.append([display, src, MIME.get(os.path.splitext(p)[1].lower(), 'application/octet-stream'), p])
    with open(os.path.join(out_dir, 'manifest.json'), 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, indent=1)
    with open(os.path.join(out_dir, 'sanitize-report.txt'), 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(report) + '\n\nEXCLUDED:\n' + '\n'.join(f'{p}: {why}' for p, why in excluded) + '\n')
    print(f'manifest {len(manifest)} sources; excluded {len(excluded)}; {len(report)} edits')
    names = [m[0] for m in manifest]
    dups = sorted({x for x in names if names.count(x) > 1})
    print('duplicate display names:', dups or 'none')
    return manifest, report, excluded


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rules', required=True, help='privacy rules JSON (see privacy_rules.example.json)')
    ap.add_argument('--sources', help='JSON list or {category: [paths]} of input files')
    ap.add_argument('--out', default='sanitized', help='output directory (default: sanitized)')
    a = ap.parse_args(argv)
    run(a.rules, a.sources, a.out)


if __name__ == '__main__':
    main()
