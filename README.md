# Ancestry AI Toolkit

Python tools for researching and maintaining an Ancestry family tree with an AI agent, plus offline GEDCOM auditing, tree pruning, GEDCOM updating, and privacy sanitizing for shareable copies.

These are the scripts behind the article [How to do professional genealogy research with AI](https://x.com/jsully75/status/2136584684280730101). They have been cleaned for sharing: personal names, tree ids, person ids and local paths were replaced with configuration and invented examples.

The toolkit is standard-library Python only. There is nothing to install beyond Python itself.

## How it connects

`tools/anc.py` and the other browser tools do not log in and never read cookies. They attach to a Chrome window that **you** already signed in to, through Chrome's DevTools protocol (CDP). Each command opens its own background tab, does its work inside that tab, and closes it. Requests are paced at about one per second.

## Scripts

| Script | Purpose | Example |
|---|---|---|
| `tools/anc.py` | Main toolkit. Read a person, hints, records; search Ancestry, FamilySearch and Newspapers.com; guarded edits (dry run unless `--apply`), each logged to `changes.jsonl` and re-read afterwards. | `python3 tools/anc.py person 100000000001` |
| `tools/cdp.py` | Small CDP client used by the browser tools. Opens only tabs it creates. | imported by the other tools |
| `tools/paths.py` | Shared data-directory and file locations (`GENEALOGY_DATA_DIR`). | imported |
| `tools/dna.py` | Read-only AncestryDNA match list, match detail, shared matches and saved ThruLines summary. | `python3 tools/dna.py list --min-cm 40` |
| `tools/frontier.py` | Lists direct ancestors of chosen roots who are missing a parent, from the audit output and the change log. | `FRONTIER_ROOTS="100000000001=Paternal" python3 tools/frontier.py` |
| `tools/frontier_live.py` | Read-only walk of the live tree upward from the same roots, saved for `frontier.py`. | `FRONTIER_ROOTS="100000000001" python3 tools/frontier_live.py 500` |
| `tools/pplx.py` | Asks Perplexity a question in the signed-in Chrome and prints the answer and sources, with a gap and a daily cap. | `python3 tools/pplx.py "Who were the parents of Jane Doe born 1883?"` |
| `audit/ged_audit.py` | Audits a GEDCOM export for gaps and red flags and writes `people.csv`, `queue.md`, `summary.md`. | `python3 audit/ged_audit.py tree.ged audit-out --root-name "Jane Doe"` |
| `audit/read_people.py` | Read-only fresh reads of people whose logged edits were not verified. | `python3 audit/read_people.py live.json 100000000001` |
| `audit/compare.py` | Offline: compares unverified log entries with a live read. | `python3 audit/compare.py live.json` |
| `audit/diff_people.py` | Offline: diffs two `read_people.py` outputs. | `python3 audit/diff_people.py old.json new.json` |
| `prune/scripts/classify.py` | Classifies every person in a GEDCOM as close family, living/recent, proven, very likely or unproven. | `python3 prune/scripts/classify.py tree.ged changes.jsonl prune/people-classified.csv --root 100000000001` |
| `prune/scripts/live_read.py` | Live read of notes, living flag and sources for people classed unproven. | `python3 prune/scripts/live_read.py prune/people-classified.csv prune/live.jsonl` |
| `prune/scripts/build_delete_list.py` | Builds a delete list and bridge list from the classification, keeping bridges that connect proven people. Optional `prune/decisions.json`. | `python3 prune/scripts/build_delete_list.py --dry` |
| `prune/scripts/delete_loop.py` | Resumable loop that deletes people on the delete list, re-checking each one live first. | `python3 prune/scripts/delete_loop.py --check 20` |
| `prune/scripts/export_gedcom.py` | Exports the tree's GEDCOM through Ancestry's own export page. | `python3 prune/scripts/export_gedcom.py backup.zip` |
| `prune/scripts/ged_counts.py` | Before/after record counts from two GEDCOM exports, checked against the prune lists. | `python3 prune/scripts/ged_counts.py before.zip after.zip` |
| `prune/scripts/check_lists.py` | Checks the delete list against the keep list and hold files. | `python3 prune/scripts/check_lists.py` |
| `prune/scripts/lookup.py` | Shows where a person stands across the classification, lists and progress log. | `python3 prune/scripts/lookup.py 100000000001` |
| `prune/scripts/audit_run.py` | Read-only audit of logged deletes since a timestamp. | `python3 prune/scripts/audit_run.py 2026-01-01T00:00` |
| `prune/scripts/verify_gone.py` | Confirms people logged as deleted now return HTTP 404. | `python3 prune/scripts/verify_gone.py 2026-01-01T00:00` |
| `prune/scripts/recheck_relatives.py` | Rechecks former relatives of deleted people against the delete snapshots. | `python3 prune/scripts/recheck_relatives.py 100000000001` |
| `prune/scripts/diff_relative.py` | Compares one former relative's live page with the delete snapshot. | `python3 prune/scripts/diff_relative.py <deleted pid> <relative pid>` |
| `prune/scripts/show_delete.py` | Prints the logged relatives before/after a delete. | `python3 prune/scripts/show_delete.py 100000000001` |
| `prune/scripts/log_interrupted.py` | Checkpoints a delete that was interrupted after its request went out. | `python3 prune/scripts/log_interrupted.py 100000000001` |
| `prune/scripts/tally.py` | Outcome counts from the prune progress log. | `python3 prune/scripts/tally.py` |
| `prune/scripts/report_tables.py` | Markdown tables summarising a classification CSV. | `python3 prune/scripts/report_tables.py prune/people-classified.csv tables.md` |
| `prune/scripts/capture_delete.py` | Captures (and blocks) the request the Delete person dialog sends. Nothing is deleted. | `python3 prune/scripts/capture_delete.py 100000000001` |
| `prune/scripts/explore_delete.py` | Finds the Delete person flow on a person page, with writes blocked. | `python3 prune/scripts/explore_delete.py 100000000001` |
| `prune/scripts/explore_export.py` | Looks at the tree settings page for the export control, read only. | `python3 prune/scripts/explore_export.py` |
| `prune/scripts/backup_tools.py` | Copies `tools/` to a new backup directory; refuses to overwrite. | `python3 prune/scripts/backup_tools.py tools-backup-1` |
| `gedcom/apply_updates.py` | Applies an approved change list to a GEDCOM, leaving untouched records byte-identical. | `python3 gedcom/apply_updates.py --base base.ged --log changes.jsonl --spec approved.json --out updated.ged --report report.json` |
| `sanitize/sanitize.py` | Builds shareable copies of notes, dropping or rewriting lines, blocks and sections listed in a rules file, with a line-by-line report. | `python3 sanitize/sanitize.py --rules sanitize/privacy_rules.example.json --out sanitized/` |
| `sanitize/scan.py` | Counts privacy-pattern matches per file (emails, phones, addresses, living-person markers). Read-only. | `python3 sanitize/scan.py --rules sanitize/privacy_rules.example.json` |
| `sanitize/probe.py` | Prints the lines that the drop rules would match. Read-only. | `python3 sanitize/probe.py --rules sanitize/privacy_rules.example.json` |

`anc.py` commands: `person`, `hints`, `search`, `record`, `fs-search`, `fs-record`, `np-search`, `np-clip`, and the edits `set-fact`, `delete-fact`, `detach-source`, `reject-hint`, `merge`, `unlink-parent`, `unlink-spouse`, `delete-person`, `attach-hint`, `add-note`, `add-parent`, `add-spouse`, `add-child`, `link-existing`. Edits are dry runs unless you add `--apply`. Structural edits (merge, unlink, delete) describe both people before anything is sent. Run `python3 tools/anc.py --help` for the flags.

## Setup

1. Python 3.10 or newer (`python3 --version`). No third-party packages are required; `requirements.txt` is intentionally empty.
2. Start a dedicated Chrome window with remote debugging, using a separate profile so it does not touch your normal browser:

   ```bash
   # macOS
   "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
     --remote-debugging-port=9222 --user-data-dir="$HOME/.chrome-genealogy"
   # Linux
   google-chrome --remote-debugging-port=9222 --user-data-dir="$HOME/.chrome-genealogy"
   ```

   Sign in to Ancestry (and FamilySearch or Newspapers.com if you use those commands) in that window.
3. Configure. Copy `.env.example` and export the values in your shell (the scripts do not read a `.env` file themselves):

   ```bash
   export CHROME_CDP_URL=http://localhost:9222
   export ANC_TREE_ID=000000000            # your tree id, from the tree URL
   export GENEALOGY_DATA_DIR="$HOME/genealogy-data"
   export ANC_ROOT_PID=100000000001        # person id of your tree's home person
   mkdir -p "$GENEALOGY_DATA_DIR"
   ```

   `ANC_TREE_ID` has no default: tree commands stop with a clear error until it is set.
4. Try a read:

   ```bash
   python3 tools/anc.py person 100000000001
   ```

## Tests

The tests are offline: no browser and no network. Fixtures use invented people and placeholder ids.

```bash
python3 -m unittest discover -s tools -p 'test_*.py' -v
python3 -m unittest discover -s audit -p 'test_*.py' -v
python3 -m unittest discover -s gedcom -p 'test_*.py' -v
python3 -m unittest discover -s sanitize -p 'test_*.py' -v
```

## Privacy rules for sanitize.py

Copy `sanitize/privacy_rules.example.json` to your own `privacy_rules.json` (ignored by git) and replace the invented examples with your patterns. Rules are per file name or global, and each is a `line`, `block`, `section` or `sub` action. Review `sanitize-report.txt` and run `scan.py` on the output before sharing anything.

## Data directory

Working files stay outside the repository, in `GENEALOGY_DATA_DIR` (default `./genealogy-data`):

- `changes.jsonl`: one line per applied edit
- `tree.ged` or `PRUNE_GEDCOM`: the GEDCOM export used as the prune baseline
- `audit/`: audit outputs and `live-pedigree.json`
- `prune/`: classification, keep list, optional `hold-*.txt` files, `decisions.json`, progress log
- `dna/`: cached DNA match files
- `frontier.md`

## Disclaimer

`anc.py` and the other browser tools talk to Ancestry's internal web endpoints through your own signed-in Chrome session. Those endpoints are not a public API and can change without notice, which can make commands fail or, worse, misread a response. Always export a GEDCOM backup of your tree before any edit, keep edits as dry runs until you have read the description, and re-read the profile after every write. Use this toolkit on your own account and tree, follow Ancestry's terms, and run it at your own risk.

## License

MIT. See [LICENSE](LICENSE).
