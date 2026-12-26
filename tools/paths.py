"""Shared locations for the toolkit.

Code lives in this repository; your working data (change log, prune lists, DNA caches,
frontier output) lives in a separate data directory so nothing personal ends up in the repo.

Environment variables (a .env file is NOT read automatically; export them or use your shell):
  GENEALOGY_DATA_DIR   working data directory (default: ./genealogy-data under the current directory)
  ANC_CHANGES          change log written by anc.py edits (default: $GENEALOGY_DATA_DIR/changes.jsonl)
  ANC_KEEP_FILE        keep list for delete-person (default: $GENEALOGY_DATA_DIR/prune/keep-list.txt)
  ANC_ROOT_PID         person id of the tree's home person, digits only (used by prune scripts)
"""
import glob
import os

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(TOOLS_DIR)
AUDIT_DIR = os.path.join(REPO_DIR, "audit")
PRUNE_SCRIPTS_DIR = os.path.join(REPO_DIR, "prune", "scripts")


def data_dir():
    return os.path.abspath(os.environ.get("GENEALOGY_DATA_DIR") or os.path.join(os.getcwd(), "genealogy-data"))


def data_path(*parts):
    return os.path.join(data_dir(), *parts)


def changes_file():
    return os.environ.get("ANC_CHANGES") or data_path("changes.jsonl")


def keep_file():
    return os.environ.get("ANC_KEEP_FILE") or data_path("prune", "keep-list.txt")


def prune_dir():
    return data_path("prune")


def hold_files():
    """Optional hold lists: every prune/hold-*.txt in the data directory (one pid per line)."""
    return sorted(glob.glob(os.path.join(prune_dir(), "hold-*.txt")))


def root_pid(required=True):
    pid = (os.environ.get("ANC_ROOT_PID") or "").strip().lstrip("I").strip("@")
    if not pid and required:
        raise SystemExit("set ANC_ROOT_PID to the person id of your tree's home person (digits only)")
    return pid


def read_pid_list(path):
    """Pids from a list file (one per line, '#' comments allowed). Missing file -> empty set."""
    if not os.path.exists(path):
        return set()
    out = set()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line.isdigit():
                out.add(line)
    return out
