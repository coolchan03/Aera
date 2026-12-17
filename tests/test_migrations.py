"""Format upgrade tests on synthetic company files (controlled envelope, opaque payload)."""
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


if __name__ == "__main__":
    unittest.main()
