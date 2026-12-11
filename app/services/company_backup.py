# DRAFT (M23.02): snapshot a company SQLite file before an upgrade, restore it on rollback.
# Uses the sqlite3 online backup API so the copy is consistent.

from __future__ import annotations

import sqlite3
from pathlib import Path


def snapshot(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(src)) as s, sqlite3.connect(str(dest)) as d:
        s.backup(d)


def restore(snapshot_path: Path, target: Path) -> None:
    with sqlite3.connect(str(snapshot_path)) as s, sqlite3.connect(str(target)) as d:
        s.backup(d)
