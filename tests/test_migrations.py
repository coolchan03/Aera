"""Format upgrade tests on synthetic company files (controlled envelope, opaque payload)."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aera import migrations
from aera.migrations import UnsupportedFormatError, open_company
from aera.storage import CompanyFormatError, CompanyStore, FORMAT_VERSION

COMPANY = "11111111-1111-4111-8111-111111111111"
META = {"company_id": COMPANY, "name": "Synthetic migration company", "currency": "USD",
        "fraction": 100, "template": "business", "fiscal_year_start_month": 1,
        "protection": "plaintext-development", "engine": "test-double-only"}
PAYLOAD = b"TEST-ONLY-OPAQUE-NATIVE-BYTES"


def logical_records(store):
    snapshot = store.read()
    return {
        "metadata": snapshot.metadata,
        "generation": snapshot.generation,
        "payload_hash": snapshot.payload_hash,
        "native_payload": bytes(snapshot.native_payload),
        "records": store.load_records(),
        "draft": store.get_draft("draft-1"),
        "audit": store.audit_events(),
    }


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="migration-tests-")
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def make_version_1(self, name="Synthetic.aera"):
        """Version 1 is the version-2 layout without retired_draft_ids (see migrations.py)."""
        path = self.folder / name
        store = CompanyStore.create(path, META, PAYLOAD)
        store.save_records('{"pay_runs": [], "note": "synthetic v1 records"}')
        store.save_draft("draft-1", {"memo": "synthetic draft"}, expected_revision=0)
        connection = sqlite3.connect(path, isolation_level=None)
        connection.execute("DROP TABLE retired_draft_ids")
        connection.execute("PRAGMA user_version=1")
        connection.close()
        return path

    def test_version_1_file_opens_and_is_upgraded_to_current_format(self):
        path = self.make_version_1()
        store = open_company(path)
        connection = sqlite3.connect(path)
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], FORMAT_VERSION)
        self.assertIsNotNone(connection.execute(
            "SELECT name FROM sqlite_master WHERE name='retired_draft_ids'").fetchone())
        connection.close()
        self.assertEqual(store.read().generation, 0)
        self.assertEqual(store.load_records(), '{"pay_runs": [], "note": "synthetic v1 records"}')

    def test_migrated_file_reloads_identical_records(self):
        path = self.make_version_1()
        # Fingerprint the version-1 logical content with the same function the migration uses.
        raw = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        before_fingerprint = migrations._fingerprint(raw)
        raw.close()
        open_company(path)
        after = sqlite3.connect(path)
        self.assertEqual(migrations._fingerprint(after), before_fingerprint)
        after.close()
        reloaded = logical_records(CompanyStore(path))
        self.assertEqual(reloaded["records"], '{"pay_runs": [], "note": "synthetic v1 records"}')
        self.assertEqual(reloaded["draft"]["payload"], {"memo": "synthetic draft"})
        self.assertEqual(reloaded["native_payload"], PAYLOAD)
        self.assertEqual(reloaded["metadata"]["company_id"], COMPANY)

    def test_unknown_future_version_is_refused_and_bytes_are_unchanged(self):
        path = self.folder / "Future.aera"
        CompanyStore.create(path, META, PAYLOAD)
        connection = sqlite3.connect(path, isolation_level=None)
        connection.execute(f"PRAGMA user_version={FORMAT_VERSION + 1}")
        connection.close()
        before = path.read_bytes()
        with self.assertRaisesRegex(UnsupportedFormatError, "supports up to"):
            open_company(path)
        self.assertEqual(path.read_bytes(), before)
        with self.assertRaises(CompanyFormatError):
            CompanyStore(path).read()

    def test_file_with_foreign_application_id_is_refused(self):
        path = self.folder / "Foreign.aera"
        CompanyStore.create(path, META, PAYLOAD)
        connection = sqlite3.connect(path, isolation_level=None)
        connection.execute("PRAGMA application_id=12345")
        connection.close()
        before = path.read_bytes()
        with self.assertRaises(CompanyFormatError):
            open_company(path)
        self.assertEqual(path.read_bytes(), before)

    def test_failed_migration_keeps_original_and_leaves_no_staged_file(self):
        path = self.make_version_1()
        before = path.read_bytes()

        def broken(connection):
            connection.execute("CREATE TABLE retired_draft_ids (draft_id TEXT PRIMARY KEY, command_id TEXT NOT NULL)")
            raise RuntimeError("injected migration failure")

        with patch.dict(migrations.MIGRATIONS, {1: broken}):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                open_company(path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["Synthetic.aera"])

    def test_migration_chain_runs_each_step_once_in_order(self):
        steps = []

        def step_1(connection):
            steps.append(1)
            connection.execute("CREATE TABLE step_one (x INTEGER)")

        def step_2(connection):
            steps.append(2)
            connection.execute("CREATE TABLE step_two (x INTEGER)")

        connection = sqlite3.connect(":memory:", isolation_level=None)
        connection.execute("PRAGMA user_version=1")
        with patch.object(migrations, "FORMAT_VERSION", 3), \
                patch.dict(migrations.MIGRATIONS, {1: step_1, 2: step_2}):
            self.assertEqual(migrations._run_chain(connection, 1), 3)
        self.assertEqual(steps, [1, 2])
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 3)
        connection.close()

    def test_current_version_file_is_opened_without_change(self):
        path = self.folder / "Current.aera"
        CompanyStore.create(path, META, PAYLOAD)
        before = path.read_bytes()
        open_company(path)
        self.assertEqual(path.read_bytes(), before)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_migration_preserves_private_file_permissions(self):
        path = self.make_version_1()
        os.chmod(path, 0o600)
        open_company(path)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_replace_failure_keeps_original_and_leaves_no_staged_file(self):
        path = self.make_version_1()
        before = path.read_bytes()
        with patch.object(migrations.os, "replace", side_effect=OSError("synthetic replace failure")):
            with self.assertRaises(OSError):
                open_company(path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["Synthetic.aera"])
        # A later open still succeeds and upgrades the same untouched file.
        open_company(path)
        self.assertEqual(CompanyStore(path).read().native_payload, PAYLOAD)

    def test_fingerprint_includes_retired_draft_ids(self):
        path = self.folder / "Retired.aera"
        store = CompanyStore.create(path, META, PAYLOAD)
        store.save_draft("draft-1", {"memo": "synthetic"}, 0)
        from datetime import date
        store.publish(expected_generation=0, command_id="22222222-2222-4222-8222-222222222222",
                      request_hash="a" * 64, native_payload=b"updated opaque native bytes",
                      native_transaction_id="33333333-3333-4333-8333-333333333333", actor="tester",
                      posted_on=date(2026, 12, 1), draft_id="draft-1", draft_revision=1)
        connection = sqlite3.connect(path)
        before = migrations._fingerprint(connection)
        connection.execute("UPDATE retired_draft_ids SET command_id='changed' WHERE draft_id='draft-1'")
        connection.commit()
        after = migrations._fingerprint(connection)
        connection.close()
        self.assertNotEqual(before, after)

    def test_source_change_during_migration_is_not_overwritten(self):
        path = self.make_version_1()
        real_run_chain = migrations._run_chain

        def run_and_change_original(connection, version):
            result = real_run_chain(connection, version)
            # A concurrent writer changes the authoritative file after staging started.
            live = sqlite3.connect(path, isolation_level=None)
            live.execute("INSERT INTO audit_events(action,actor,occurred_at,generation,before_hash,"
                         "after_hash,details) VALUES('test.concurrent','tester','2026-12-28T00:00:00+00:00',0,"
                         "NULL,'x','{}')")
            live.close()
            return result

        with patch.object(migrations, "_run_chain", side_effect=run_and_change_original):
            with self.assertRaisesRegex(CompanyFormatError, "changed during migration"):
                open_company(path)
        raw = sqlite3.connect(path)
        try:
            self.assertEqual(raw.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertTrue(raw.execute("SELECT 1 FROM audit_events WHERE action='test.concurrent'").fetchone())
        finally:
            raw.close()
        self.assertEqual([p.name for p in self.folder.iterdir() if ".migrate" in p.name], [])


if __name__ == "__main__":
    unittest.main()
