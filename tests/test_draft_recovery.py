"""Discover and recover incomplete drafts; native accounting is tested separately."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from aera.cli import main
from aera.storage import CompanyStore, RevisionConflict
from aera.permissions import PermissionDenied, Role, UserPermissions
from test_storage_memory import COMPANY, COMMAND, REQUEST_HASH, NATIVE_ID, MemoryEnvelope


class DraftDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.store = MemoryEnvelope()
        self.addCleanup(self.store.db.close)

    def seed(self):
        for draft_id, when in (
            ("older", "2026-12-01T08:00:00+00:00"),
            ("z-newer", "2026-12-01T09:00:00+00:00"),
            ("a-newer", "2026-12-01T09:00:00+00:00"),
        ):
            with patch("aera.storage._now", return_value=when):
                self.store.save_draft(draft_id, {"description": "private unfinished work"}, 0)

    def test_empty_and_beyond_last_page_return_empty_lists(self):
        self.assertEqual(self.store.list_drafts(), [])
        self.seed()
        self.assertEqual(self.store.list_drafts(offset=3), [])
        self.assertEqual(self.store.list_drafts(limit=1000, offset=9223372036854775807), [])

    def test_draft_access_enforces_company_scoped_role(self):
        viewer = UserPermissions("viewer", Role.VIEWER, (COMPANY,))
        with self.assertRaises(PermissionDenied):
            self.store.list_drafts(permissions=viewer, company_id=COMPANY)
        bookkeeper = UserPermissions("bookkeeper", Role.BOOKKEEPER, (COMPANY,))
        self.assertEqual(self.store.save_draft(
            "scoped", {}, 0, permissions=bookkeeper, company_id=COMPANY), 1)
        self.assertEqual(self.store.get_draft(
            "scoped", permissions=bookkeeper, company_id=COMPANY)["revision"], 1)

    def test_metadata_orders_newest_first_with_deterministic_ties(self):
        self.seed()
        self.assertEqual(self.store.list_drafts(), [
            {"draft_id": "a-newer", "revision": 1, "updated_at": "2026-12-01T09:00:00+00:00"},
            {"draft_id": "z-newer", "revision": 1, "updated_at": "2026-12-01T09:00:00+00:00"},
            {"draft_id": "older", "revision": 1, "updated_at": "2026-12-01T08:00:00+00:00"},
        ])
        self.assertEqual(self.store.list_drafts(limit=1, offset=1), [
            {"draft_id": "z-newer", "revision": 1, "updated_at": "2026-12-01T09:00:00+00:00"}
        ])

    def test_default_page_is_bounded_and_next_page_is_reachable(self):
        with patch("aera.storage._now", return_value="2026-12-01T09:00:00+00:00"):
            for number in range(101):
                self.store.save_draft(f"draft-{number:03d}", {}, 0)
        first = self.store.list_drafts()
        self.assertEqual(len(first), 100)
        self.assertEqual(first[0]["draft_id"], "draft-000")
        self.assertEqual(first[-1]["draft_id"], "draft-099")
        self.assertEqual([row["draft_id"] for row in self.store.list_drafts(offset=100)], ["draft-100"])

    def test_invalid_pagination_is_rejected_before_opening_a_company(self):
        invalid = [
            {"limit": value} for value in (True, False, 0, -1, 1001, 1.0, "1", None)
        ] + [
            {"offset": value} for value in (True, False, -1, 1.0, "0", None, 9223372036854775808)
        ]
        with patch.object(self.store, "_connection", side_effect=AssertionError("opened invalid request")):
            for kwargs in invalid:
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    self.store.list_drafts(**kwargs)

    def test_listing_preserves_ledger_drafts_receipts_and_audit(self):
        self.seed()
        before = self.store.read()
        drafts_before = [self.store.get_draft(key) for key in ("older", "z-newer", "a-newer")]
        audit_before = self.store.audit_events()
        changes_before = self.store.db.total_changes
        self.store.list_drafts(limit=2)
        self.assertEqual(self.store.read(), before)
        self.assertEqual([self.store.get_draft(key) for key in ("older", "z-newer", "a-newer")], drafts_before)
        self.assertEqual(self.store.audit_events(), audit_before)
        self.assertIsNone(self.store.get_receipt(COMMAND, REQUEST_HASH))
        self.assertEqual(self.store.db.total_changes, changes_before)

    def test_consumed_draft_is_not_offered_for_recovery(self):
        self.store.save_draft("draft-1", {"description": "ready"}, 0)
        self.store.save_draft("remaining", {"splits": []}, 0)
        self.store.publish(expected_generation=0, command_id=COMMAND, request_hash=REQUEST_HASH,
            native_payload=b"TEST-ONLY-POSTED-OPAQUE-BYTES", native_transaction_id=NATIVE_ID,
            actor="synthetic-test", posted_on=date(2026, 12, 1),
            draft_id="draft-1", draft_revision=1)
        self.assertEqual([row["draft_id"] for row in self.store.list_drafts()], ["remaining"])
        with self.assertRaises(RevisionConflict):
            self.store.save_draft("draft-1", {}, 0)

    def cli(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch("aera.cli.CompanyStore", return_value=self.store), \
                patch("aera.cli._engine", side_effect=AssertionError("native runtime used")), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                code = main(argv)
            except SystemExit as error:
                code = error.code
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_lists_then_shows_incomplete_work_without_native_runtime(self):
        self.seed()
        code, output, error = self.cli(["draft-list", "P:/synthetic-memory-only.aera", "--limit", "1", "--offset", "1"])
        self.assertEqual(code, 0, error)
        listed = json.loads(output)
        self.assertEqual([row["draft_id"] for row in listed], ["z-newer"])
        self.assertNotIn("payload", listed[0])
        code, output, error = self.cli(["draft-show", "P:/synthetic-memory-only.aera", listed[0]["draft_id"]])
        self.assertEqual(code, 0, error)
        recovered = json.loads(output)
        self.assertEqual(recovered["payload"], {"description": "private unfinished work"})
        self.assertEqual(recovered["revision"], listed[0]["revision"])

    def test_cli_invalid_page_has_structured_error_and_no_success_output(self):
        for arguments in (["--limit", "0"], ["--offset", "-1"]):
            with self.subTest(arguments=arguments):
                code, output, error = self.cli(["draft-list", "P:/synthetic-memory-only.aera", *arguments])
                self.assertEqual(code, 2)
                self.assertEqual(output, "")
                self.assertEqual(json.loads(error)["error"], "ValueError")


class DraftRecoveryDiskTests(unittest.TestCase):
    def test_fresh_process_discovers_reopens_and_continues_incomplete_draft(self):
        """A real SQLite envelope restart, using bytes that are NOT a native book."""
        root = Path(__file__).resolve().parents[1]
        runtime = root / ".runtime"
        runtime.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="draft-recovery-", dir=runtime) as directory:
            path = Path(directory) / "recovery.aera"
            store = CompanyStore.create(path, {"company_id": COMPANY}, b"TEST-ONLY-NOT-GNUCASH")
            original = store.read()
            store.save_draft("forgotten-id", {"description": "", "splits": []}, 0)
            audit = store.audit_events()
            child_env = {key: value for key, value in os.environ.items()
                         if key.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATH", "PATHEXT"}}
            child_env.update(TEMP=directory, TMP=directory, TMPDIR=directory,
                             PYTHONDONTWRITEBYTECODE="1")
            entry = "import sys;sys.path.insert(0,sys.argv.pop(1));from aera.cli import main;raise SystemExit(main())"

            def cli(*arguments):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", "-X", "utf8", "-c", entry, str(root / "src"), *arguments],
                    cwd=root, env=child_env, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            listed = cli("draft-list", str(path))
            self.assertEqual([row["draft_id"] for row in listed], ["forgotten-id"])
            recovered = cli("draft-show", str(path), listed[0]["draft_id"])
            self.assertEqual(recovered["payload"], {"description": "", "splits": []})
            self.assertEqual(recovered["revision"], 1)
            resumed = CompanyStore(path)
            self.assertEqual(resumed.save_draft(recovered["draft_id"],
                {"description": "continued", "splits": []}, recovered["revision"]), 2)
            with self.assertRaises(RevisionConflict):
                resumed.save_draft(recovered["draft_id"], {"description": "stale"}, recovered["revision"])
            self.assertEqual(cli("draft-list", str(path))[0]["revision"], 2)
            self.assertEqual(resumed.read(), original)
            self.assertEqual(resumed.audit_events(), audit)


if __name__ == "__main__":
    unittest.main()
