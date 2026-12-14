"""Automatic hidden backup copies of a company file.

Every change to a company is already saved the moment it is made: postings,
drafts and records each commit in one SQLite transaction. On top of that,
``BackupManager.autosave_tick`` keeps a few hidden, verified copies of the
whole file so a bad day can be undone:

- the newest copy (``keep_recent``, default 1), and
- the last copy made on each of the previous four days (``days``), so there
  is always a copy from 1, 2, 3 and 4 days ago once the company is that old.

That is at most five copies. Days are counted in UTC. They live in a hidden ``.aera-backups`` folder
beside the company file. Backups are plaintext like the development company
file itself; encrypted backups remain a separate release gate.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from .storage import APPLICATION_ID, CompanyStore

STAMP = "%Y%m%dT%H%M%S%fZ"
SUFFIX = ".aera-backup"
FILE_ATTRIBUTE_HIDDEN = 0x2


class BackupError(RuntimeError):
    pass


def _hide(path):
    if os.name == "nt":  # pragma: no cover - exercised on Windows only
        import ctypes
        ctypes.windll.kernel32.SetFileAttributesW(str(path), FILE_ATTRIBUTE_HIDDEN)


def _utc(now):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Use a timezone-aware time.")
    return now.astimezone(timezone.utc)


def _copy_database(source, destination):
    """Consistent copy through SQLite's online backup, never a raw file copy."""
    uri = Path(source).resolve().as_uri() + "?mode=ro"
    src = sqlite3.connect(uri, uri=True, timeout=10)
    dst = sqlite3.connect(destination)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise BackupError("Backup copy failed its integrity check.")
        if dst.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise BackupError("Backup copy is not an Aera company file.")
        row = dst.execute("SELECT native_payload,payload_hash FROM company_state WHERE singleton=1").fetchone()
        if row is None or hashlib.sha256(bytes(row[0])).hexdigest() != row[1]:
            raise BackupError("Backup copy failed its native book checksum.")
    finally:
        dst.close()
        src.close()


class BackupManager:
    def __init__(self, company_path, backup_root=None, *, keep_recent=1, days=4,
                 min_interval=timedelta(hours=1)):
        self.company_path = Path(company_path).absolute()
        if self.company_path.suffix.lower() != ".aera":
            raise ValueError("Backups are made of .aera company files.")
        if type(keep_recent) is not int or not 1 <= keep_recent <= 5:
            raise ValueError("Keep between one and five recent copies.")
        if type(days) is not int or not 1 <= days <= 7:
            raise ValueError("Keep daily copies for one to seven days.")
        if not isinstance(min_interval, timedelta) or min_interval <= timedelta(0):
            raise ValueError("Backup interval must be positive.")
        self.keep_recent, self.days, self.min_interval = keep_recent, days, min_interval
        root = Path(backup_root) if backup_root else self.company_path.parent / ".aera-backups"
        # One folder per company file, named so two companies never collide.
        tag = hashlib.sha256(str(self.company_path).encode("utf-8")).hexdigest()[:10]
        self.folder = root.absolute() / f"{self.company_path.stem}-{tag}"

    def _ensure_folder(self):
        root = self.folder.parent
        new_root = not root.exists()
        self.folder.mkdir(parents=True, exist_ok=True)
        if new_root:
            _hide(root)

    def backups(self):
        """(created_at, path) pairs, newest first."""
        if not self.folder.is_dir():
            return []
        result = []
        for path in self.folder.iterdir():
            if not path.name.endswith(SUFFIX) or not path.is_file():
                continue
            stamp = path.name[:-len(SUFFIX)].rsplit(".", 1)[-1]
            try:
                created = datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
            result.append((created, path))
        return sorted(result, reverse=True)

    def create(self, now=None):
        now = _utc(now)
        if not self.company_path.is_file():
            raise FileNotFoundError(self.company_path)
        self._ensure_folder()
        final = self.folder / f"{self.company_path.stem}.{now.strftime(STAMP)}{SUFFIX}"
        if final.exists():
            raise BackupError("A backup with this time already exists.")
        staged = self.folder / f".{uuid4().hex}.partial"
        try:
            _copy_database(self.company_path, staged)
            os.replace(staged, final)
        finally:
            if staged.exists():
                staged.unlink()
        return final

    def keep_set(self, now=None):
        now = _utc(now)
        copies = self.backups()
        keep = {path for _, path in copies[:self.keep_recent]}
        # Keeping the last copy of each earlier day means yesterday's copy is
        # still there tomorrow to become the two-day-old copy, and so on.
        for back in range(1, self.days + 1):
            day = now.date() - timedelta(days=back)
            same_day = [path for created, path in copies if created.date() == day]
            if same_day:
                keep.add(same_day[0])
        return keep

    def prune(self, now=None):
        keep = self.keep_set(now)
        removed = []
        for _, path in self.backups():
            if path not in keep:
                path.unlink()
                removed.append(path)
        return removed

    def autosave_tick(self, now=None):
        """Make a backup if the newest is older than the interval, then prune."""
        now = _utc(now)
        copies = self.backups()
        made = None
        if not copies or now - copies[0][0] >= self.min_interval:
            made = self.create(now)
        self.prune(now)
        return made

    def restore(self, backup_path, destination):
        """Restore a copy to a new company file. Never overwrites a file."""
        backup_path, destination = Path(backup_path), Path(destination).absolute()
        if destination.suffix.lower() != ".aera":
            raise ValueError("Restore to a file with the .aera extension.")
        if destination.exists():
            raise FileExistsError(destination)
        staged = destination.with_name(f".{destination.name}.{uuid4().hex}.restore")
        try:
            _copy_database(backup_path, staged)
            os.link(staged, destination) if os.name != "nt" else os.rename(staged, destination)
        finally:
            if staged.exists():
                staged.unlink()
        CompanyStore(destination).read()
        return destination
