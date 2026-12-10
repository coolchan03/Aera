"""M04.01: professional file, staging, attachment and backup encryption.

Synthetic company file with a marker attachment blob. Expected values are
literal constants written here, not read back from the code under test:

- the marker bytes never appear in any file under the company folder once the
  file is encrypted (live file, sidecars, staged .converting copy, backup);
- the encrypted file is not an SQLite plain file;
- the right key reads the marker back; the wrong key and no key are refused;
- an encrypted backup restores the marker under the same key.
"""

import sqlite3
from pathlib import Path

import pytest

from app.services import backup_service as bs
from app.services import company_file

KEY = bytes(range(32))
WRONG = bytes(range(32, 64))
MARKER = b"SYNTH-ATTACHMENT-MARKER-7f3a9c"
ROW_COUNT = 3


def _make_plain_company(path: Path) -> None:
    conn = company_file.connect_raw(path, None)
    conn.execute("CREATE TABLE stored_file (id INTEGER PRIMARY KEY, data BLOB)")
    conn.executemany(
        "INSERT INTO stored_file (id, data) VALUES (?, ?)",
        [(i, MARKER + bytes([i])) for i in range(ROW_COUNT)],
    )
    conn.commit()
    conn.close()


def _read_marker_rows(path: Path, key: bytes | None) -> list[bytes]:
    conn = company_file.connect_raw(path, key)
    try:
        return [r[0] for r in conn.execute("SELECT data FROM stored_file ORDER BY id")]
    finally:
        conn.close()


def _files_under(folder: Path) -> list[Path]:
    return [p for p in folder.rglob("*") if p.is_file()]


def _contains_marker(folder: Path) -> list[str]:
    return [str(p.name) for p in _files_under(folder) if MARKER in p.read_bytes()]


def test_converting_a_plain_file_leaves_no_plaintext_anywhere(tmp_path):
    live = tmp_path / "books.db"
    _make_plain_company(live)
    assert MARKER in live.read_bytes()  # the premise: plaintext before

    company_file.convert(live, KEY, encrypt=True)

    assert company_file.is_encrypted_file(live)
    assert not live.read_bytes().startswith(company_file.SQLITE_HEADER)
    assert _contains_marker(tmp_path) == []
    assert not (tmp_path / "books.db.converting").exists()
    assert _read_marker_rows(live, KEY) == [MARKER + bytes([i]) for i in range(ROW_COUNT)]


def test_encrypted_file_refuses_wrong_and_missing_keys(tmp_path):
    live = tmp_path / "books.db"
    _make_plain_company(live)
    company_file.convert(live, KEY, encrypt=True)

    with pytest.raises(company_file.CompanyFileLocked):
        company_file.connect_raw(live, None)
    with pytest.raises(company_file.CompanyFileLocked):
        company_file.connect_raw(live, WRONG)
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(live).execute("SELECT data FROM stored_file")


def test_turning_encryption_off_removes_ciphertext_staging_and_round_trips(tmp_path):
    live = tmp_path / "books.db"
    _make_plain_company(live)
    company_file.convert(live, KEY, encrypt=True)
    company_file.convert(live, KEY, encrypt=False)

    assert not company_file.is_encrypted_file(live)
    assert MARKER in live.read_bytes()
    assert not (tmp_path / "books.db.converting").exists()
    assert _read_marker_rows(live, None) == [MARKER + bytes([i]) for i in range(ROW_COUNT)]


def test_a_stale_staged_copy_is_swept_on_start(tmp_path):
    live = tmp_path / "books.db"
    _make_plain_company(live)
    company_file.convert(live, KEY, encrypt=True)
    staged = tmp_path / "books.db.converting"
    staged.write_bytes(MARKER)  # a crash left a plaintext staged copy behind

    swept = company_file.sweep_stale_conversions(live)

    assert swept, "a stale staged copy must be reported"
    assert not staged.exists()
    assert _contains_marker(tmp_path) == []


def test_encrypted_backup_holds_no_plaintext_and_restores_under_the_key(
    tmp_path, monkeypatch, db_session
):
    live = tmp_path / "books.db"
    _make_plain_company(live)
    company_file.convert(live, KEY, encrypt=True)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    monkeypatch.setattr(bs, "BACKUP_DIR", backup_dir)
    monkeypatch.setattr(bs, "_sqlite_db_path", lambda: live)
    monkeypatch.setenv(company_file.KEY_ENV, KEY.hex())

    result = bs._create_sqlite_backup(db_session, "m04-01 check", "manual")
    assert result["success"], result
    backup = backup_dir / result["filename"]

    assert company_file.is_encrypted_file(backup)
    assert MARKER not in backup.read_bytes()
    assert _read_marker_rows(backup, KEY) == [
        MARKER + bytes([i]) for i in range(ROW_COUNT)
    ]
    assert _contains_marker(tmp_path) == []
