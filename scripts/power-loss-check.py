#!/usr/bin/env python3
"""Reproducible process-kill checks for Aera's company envelope, migration, backup and restore.

Each check starts a real child Python process and kills it at a chosen write boundary. The company
file must hold either the whole old state or the whole new state. These are software fault injections,
not a substitute for a power cut on real hardware.

Run:  PYTHONPATH=src .runtime/venv/bin/python scripts/power-loss-check.py
Output is one JSON object per scenario, followed by a summary line.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import textwrap

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aera.backup import BackupError, backup_company, restore_backup, verify_backup  # noqa: E402
from aera.migrations import open_company  # noqa: E402
from aera.storage import CompanyStore, FORMAT_VERSION  # noqa: E402

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic power loss check", "currency": "USD"}
WHEN = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
COMMAND = "22222222-2222-4222-8222-222222222222"
NATIVE = "33333333-3333-4333-8333-333333333333"


def die(arguments, body):
    script = "import os, sys\n" + textwrap.dedent(body)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, "-c", script, *map(str, arguments)], env=env,
                          capture_output=True, text=True)


def legacy_file(folder):
    path = folder / "Legacy.aera"
    store = CompanyStore.create(path, META, b"SYNTHETIC-LEGACY-BYTES")
    store.save_records('{"schema_version":1,"collections":{"case":"legacy"}}')
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("DROP TABLE retired_draft_ids")
    connection.execute("PRAGMA user_version=1")
    connection.close()
    return path


def live_file(folder, name="Live.aera"):
    path = folder / name
    store = CompanyStore.create(path, META, b"SYNTHETIC-LIVE-BYTES")
    store.save_records('{"schema_version":1,"collections":{"case":"live"}}')
    return path


def scenario_publish_killed(folder):
    path = live_file(folder)
    before = CompanyStore(path).read()
    done = die([path], f'''
        from datetime import date
        from aera import storage
        storage._now = lambda: os._exit(9)
        storage.CompanyStore(sys.argv[1]).publish(
            expected_generation=0, command_id="{COMMAND}", request_hash="{'a' * 64}",
            native_payload=b"SYNTHETIC-NEW-BYTES", native_transaction_id="{NATIVE}",
            actor="check", posted_on=date(2026, 12, 28))
    ''')
    after = CompanyStore(path).read()
    ok = done.returncode == 9 and after.generation == before.generation and after.native_payload == before.native_payload
    return {"scenario": "publish killed before commit", "ok": ok, "returncode": done.returncode,
            "state": "whole old state" if ok else "unexpected"}


def scenario_migration_before_replace(folder):
    path = legacy_file(folder)
    before = path.read_bytes()
    done = die([path], '''
        from aera import migrations
        migrations.os.replace = lambda *args, **kwargs: os._exit(9)
        migrations.open_company(sys.argv[1])
    ''')
    ok = done.returncode == 9 and path.read_bytes() == before
    if ok:
        opened = open_company(path)
        raw = sqlite3.connect(path)
        version = raw.execute("PRAGMA user_version").fetchone()[0]
        raw.close()
        ok = version == FORMAT_VERSION and opened.read().native_payload == b"SYNTHETIC-LEGACY-BYTES"
    return {"scenario": "migration killed before replace", "ok": ok, "returncode": done.returncode,
            "state": "whole old state, retry upgrades it" if ok else "unexpected"}


def scenario_migration_after_replace(folder):
    path = legacy_file(folder)
    done = die([path], '''
        from aera import migrations
        migrations._fsync_dir = lambda *args, **kwargs: os._exit(9)
        migrations.open_company(sys.argv[1])
    ''')
    raw = sqlite3.connect(path)
    version = raw.execute("PRAGMA user_version").fetchone()[0]
    raw.close()
    store = open_company(path)
    ok = (done.returncode == 9 and version == FORMAT_VERSION
          and store.read().native_payload == b"SYNTHETIC-LEGACY-BYTES")
    return {"scenario": "migration killed after replace before directory sync", "ok": ok,
            "returncode": done.returncode, "state": "whole new format" if ok else "unexpected"}


def scenario_backup_before_manifest(folder):
    path = live_file(folder)
    before = path.read_bytes()
    root = folder / "backups"
    done = die([path, root], '''
        from datetime import datetime, timezone
        from aera import backup
        backup._write_manifest = lambda *args, **kwargs: os._exit(9)
        backup.backup_company(sys.argv[1], sys.argv[2],
                              now=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc))
    ''')
    ok = done.returncode == 9 and path.read_bytes() == before
    if ok:
        folders = list(root.iterdir())
        ok = len(folders) == 1
        if ok:
            try:
                verify_backup(folders[0])
                ok = False
            except BackupError:
                pass
        if ok:
            later = backup_company(path, root, now=datetime(2026, 12, 28, 12, 1, tzinfo=timezone.utc))
            ok = later["company_id"] == COMPANY
    return {"scenario": "backup killed before manifest", "ok": ok, "returncode": done.returncode,
            "state": "live file unchanged; incomplete backup ignored" if ok else "unexpected"}


def scenario_restore_before_replace(folder):
    source = live_file(folder)
    folder_backup = Path(backup_company(source, folder / "backups", now=WHEN)["folder"])
    target = folder / "target" / "Target.aera"
    target.parent.mkdir()
    other_meta = {**META, "company_id": "22222222-2222-4222-8222-222222222222"}
    CompanyStore.create(target, other_meta, b"SYNTHETIC-OTHER")
    before = target.read_bytes()
    done = die([folder_backup, target], '''
        from aera import backup
        backup.os.replace = lambda *args, **kwargs: os._exit(9)
        backup.restore_backup(sys.argv[1], sys.argv[2], confirm_overwrite=True)
    ''')
    ok = done.returncode == 9 and target.read_bytes() == before
    if ok:
        restored = restore_backup(folder_backup, target, confirm_overwrite=True)
        ok = restored["company_id"] == COMPANY and CompanyStore(target).read().native_payload == b"SYNTHETIC-LIVE-BYTES"
    return {"scenario": "restore killed before replace", "ok": ok, "returncode": done.returncode,
            "state": "target unchanged, retry restores whole copy" if ok else "unexpected"}


def scenario_restore_after_replace(folder):
    source = live_file(folder)
    folder_backup = Path(backup_company(source, folder / "backups", now=WHEN)["folder"])
    target = folder / "target" / "Target.aera"
    target.parent.mkdir()
    other_meta = {**META, "company_id": "22222222-2222-4222-8222-222222222222"}
    CompanyStore.create(target, other_meta, b"SYNTHETIC-OTHER")
    done = die([folder_backup, target], '''
        from aera import backup
        backup._fsync_dir = lambda *args, **kwargs: os._exit(9)
        backup.restore_backup(sys.argv[1], sys.argv[2], confirm_overwrite=True)
    ''')
    ok = done.returncode == 9 and CompanyStore(target).read().metadata["company_id"] == COMPANY
    if ok:
        ok = (hashlib.sha256(target.read_bytes()).hexdigest()
              == hashlib.sha256((folder_backup / source.name).read_bytes()).hexdigest())
    return {"scenario": "restore killed after replace before directory sync", "ok": ok,
            "returncode": done.returncode, "state": "whole restored copy" if ok else "unexpected"}


SCENARIOS = (
    scenario_publish_killed,
    scenario_migration_before_replace,
    scenario_migration_after_replace,
    scenario_backup_before_manifest,
    scenario_restore_before_replace,
    scenario_restore_after_replace,
)


def main():
    results = []
    with tempfile.TemporaryDirectory(prefix="aera-power-loss-") as temp:
        root = Path(temp)
        for index, scenario in enumerate(SCENARIOS):
            folder = root / f"{index:02d}-{scenario.__name__}"
            folder.mkdir()
            results.append(scenario(folder))
    for result in results:
        print(json.dumps(result, sort_keys=True))
    passed = sum(1 for result in results if result["ok"])
    print(f"power-loss checks: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
