"""A backup of each company file before a version of Aera with a different file layout first opens it.

An older Aera refuses a file that holds record groups it does not know, so this copy is the way back.
"""
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from aera.backup import backup_company
from aera.records_store import GROUP_CODECS, SCHEMA_VERSION
from aera.storage import FORMAT_VERSION, CompanyStore, _fsync_dir

SEEN_NAME = "file-layouts.json"


def layout():
    """Changes exactly when this version could write something an earlier version refuses."""
    text = f"{FORMAT_VERSION}/{SCHEMA_VERSION}/" + ",".join(sorted(GROUP_CODECS))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def copy_before_upgrade(company_file, backup_root):
    """Back the file up when this layout has not opened it before. Returns the backup's details or None."""
    root = Path(backup_root)
    seen_file = root / SEEN_NAME
    try:
        seen = json.loads(seen_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if not isinstance(seen, dict):
        seen = {}
    company_id = CompanyStore(company_file).read().metadata["company_id"]
    if seen.get(company_id) == layout():
        return None
    made = backup_company(company_file, root)
    seen[company_id] = layout()
    staged = seen_file.with_suffix(".partial")
    with open(staged, "w", encoding="utf-8") as stream:
        stream.write(json.dumps(seen, sort_keys=True))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staged, seen_file)
    _fsync_dir(root)
    return made


def try_copy(company_file, backup_root):
    """copy_before_upgrade as one sentence for the person, or "" when there is nothing to say."""
    try:
        made = copy_before_upgrade(company_file, backup_root)
    except (OSError, ValueError, sqlite3.Error) as error:
        return f"Aera could not back up this company before opening it in this version: {error}"
    return f"Backed up before first use in this version: {made['folder']}" if made else ""
