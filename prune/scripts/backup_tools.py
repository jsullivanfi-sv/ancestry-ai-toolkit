#!/usr/bin/env python3
"""Copy tools/ to a new backup directory (no __pycache__). Refuses if the target exists.

Usage: python3 -I backup_tools.py <name>      e.g. tools-v5-backup
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tools"))
import paths  # noqa: E402

ROOT = paths.REPO_DIR  # backups are copies of this repo's tools/ directory
dst = os.path.join(ROOT, sys.argv[1])
if os.path.exists(dst):
    sys.exit(f"{dst} exists")
shutil.copytree(os.path.join(ROOT, "tools"), dst, ignore=shutil.ignore_patterns("__pycache__"))
print(sorted(os.listdir(dst)))
