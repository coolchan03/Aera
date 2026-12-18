"""M01 real-book evidence. Every test here works on a saved GnuCash book written by the native build.

Skipped unless AERA_RUN_NATIVE=1 (scripts/run-native-gate.sh). Negative states are
created in one of two ways, and each test says which:
- native: the GnuCash bindings mutate a saved book (tests/native_book_mutator.py),
  then save it. Only mutations that GnuCash itself keeps are used this way.
- native + byte edit: GnuCash's CommitEdit balances an unbalanced transaction by
  adding an Imbalance account, so an imbalance can only be stored by editing the
  split amount inside the gzipped XML that the native build saved.
"""
import gzip
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from aera.company import CompanyService
from aera.engine import GnuCashEngine, NativeEngineError
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore
from aera.validation import validate_posting

RUNTIME = Path(__file__).resolve().parents[1] / ".runtime"
MUTATOR = Path(__file__).with_name("native_book_mutator.py")
NATIVE = os.environ.get("AERA_RUN_NATIVE") == "1"


class _InjectedFailure(RuntimeError):
    pass


class _FailBeforeReceipt:
    """Proxy over the open SQLite write transaction. The company-state UPDATE and the
    audit INSERT have already run when the receipt INSERT fails, so the commit that
    would publish them never happens."""

    def __init__(self, connection):
        self._connection = connection

    def execute(self, sql, *args):
        if sql.lstrip().startswith("INSERT INTO receipts"):
            raise _InjectedFailure("injected after the write and before publication")
        return self._connection.execute(sql, *args)


@contextmanager
def _failing_write(store):
    with store._connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield _FailBeforeReceipt(connection)
            connection.commit()
        except BaseException:
            connection.rollback()
            raise


@unittest.skipUnless(NATIVE, "Native GnuCash build/capability gate is not enabled; this is not a passed integration test.")
class RealBookTestCase(unittest.TestCase):
    def setUp(self):
        RUNTIME.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="native-m01-", dir=RUNTIME)
        self.folder = Path(self.tmp.name)
        self.engine = GnuCashEngine(Path(os.environ["AERA_GNUCASH_PYTHON"]), self.folder / "stage")
        self.service = CompanyService(self.engine)
        self.path = self.folder / "Native M01.aera"
        self.service.create(self.path, name="Native M01 synthetic")
        self.store = CompanyStore(self.path)
        self.initial = self.store.read()
        self.metadata = self.initial.metadata
        native = self.engine.inspect(self.initial.native_payload, self.metadata)
        self.cash = next(a for a in native.book.accounts if a.account_type == "BANK" and not a.placeholder)
        self.income = next(a for a in native.book.accounts if a.account_type == "INCOME" and not a.placeholder)
        self.account_ids = {a.account_id for a in native.book.accounts}

    def tearDown(self):
        self.tmp.cleanup()

    def mutate(self, mode, payload):
        """Run one native mutation on a saved book, save it, and return (saved bytes, native verdict)."""
        stage = self.folder / ("mutate-" + mode + "-" + uuid4().hex)
        stage.mkdir(parents=True)
        book = stage / "book.gnucash"
        book.write_bytes(payload)
        request, response = stage / "request.json", stage / "response.json"
        request.write_text(json.dumps({"mode": mode, "book_path": str(book), "metadata": {
            "company_id": self.metadata["company_id"], "currency": "USD", "fraction": 100}}),
            encoding="utf-8")
        completed = subprocess.run(
            [str(self.engine.python_executable), "-B", str(MUTATOR), str(request), str(response)],
            cwd=stage, env=self.engine._environment(stage), capture_output=True, timeout=90, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr.decode("utf-8", "replace")[-800:])
        return book.read_bytes(), json.loads(response.read_text(encoding="utf-8"))

    def command(self, splits=None, description="Native M01 receipt", **changes):
        splits = splits or (SplitInput(self.cash.account_id, "125.25"),
                            SplitInput(self.income.account_id, "-125.25"))
        command = PostingCommand(str(uuid4()), self.metadata["company_id"], "2026-11-30",
                                 "USD", description, tuple(splits))
        return replace(command, **changes) if changes else command

    def assertRefusedNatively(self, payload, reason_fragment):
        """The native worker must refuse the saved bytes, for the stated integrity reason."""
        _, verdict = self.mutate("clean", payload)
        self.assertFalse(verdict["accepted"])
        self.assertIn(reason_fragment, verdict["reason"])
        with self.assertRaises(NativeEngineError) as refused:
            self.engine.inspect(payload, self.metadata)
        self.assertIn("NativeInvariantError", str(refused.exception))


class RealBookNegativeStateTests(RealBookTestCase):
    def test_existing_imbalanced_transaction_is_refused_in_saved_book(self):
        # Control: the same mutation path with a balanced transaction is accepted.
        balanced, control = self.mutate("balanced_control", self.initial.native_payload)
        self.assertEqual(control, {"accepted": True, "reason": None})
        self.engine.inspect(balanced, self.metadata)
        # Native CommitEdit would balance this with an Imbalance account, so the saved
        # split amount is edited by one cent (value and quantity together).
        xml = gzip.decompress(balanced).decode("utf-8")
        needle = ("<split:value>12525/100</split:value>\n      <split:quantity>12525/100</split:quantity>")
        self.assertEqual(xml.count(needle), 1)
        unbalanced = gzip.compress(xml.replace(needle,
            "<split:value>12526/100</split:value>\n      <split:quantity>12526/100</split:quantity>")
            .encode("utf-8"))
        self.assertRefusedNatively(unbalanced, "A native transaction is unbalanced.")

    def test_orphan_split_is_refused_in_saved_book(self):
        # Native: a split is attached to an account that was never placed in the tree.
        saved, verdict = self.mutate("orphan_split", self.initial.native_payload)
        self.assertEqual(verdict["reason"], "A native split refers to an orphan account.")
        self.assertRefusedNatively(saved, "A native split refers to an orphan account.")

    def test_dangling_split_in_saved_book_is_refused_before_gnucash_repairs_it(self):
        # GnuCash's loader repairs a split whose account is missing by creating an
        # Orphan-USD account, so the saved bytes must be refused before they are opened.
        # The dangling reference is a one-line byte edit of a native balanced book.
        balanced, control = self.mutate("balanced_control", self.initial.native_payload)
        self.assertEqual(control, {"accepted": True, "reason": None})
        xml = gzip.decompress(balanced).decode("utf-8")
        needle = f'<split:account type="guid">{self.cash.account_id}</split:account>'
        self.assertEqual(xml.count(needle), 1)
        dangling = gzip.compress(xml.replace(needle,
            '<split:account type="guid">' + "9" * 32 + "</split:account>").encode("utf-8"))
        self.assertRefusedNatively(dangling, "A native split refers to an orphan account.")

    def test_mismatched_transaction_unit_is_refused_in_saved_book(self):
        saved, _ = self.mutate("transaction_unit", self.initial.native_payload)
        self.assertRefusedNatively(saved, "Unsupported native transaction currency or precision.")

    def test_mismatched_account_unit_is_refused_in_saved_book(self):
        saved, _ = self.mutate("account_unit", self.initial.native_payload)
        self.assertRefusedNatively(saved, "Unsupported native account currency or precision.")


class RealBookPublicationTests(RealBookTestCase):
    def test_presave_snapshot_matches_fresh_reopen_before_publication(self):
        calls = []
        original_run = self.engine._run
        original_publish = CompanyStore.publish

        def recording_run(operation, metadata, payload, **arguments):
            result = original_run(operation, metadata, payload, **arguments)
            calls.append((operation, payload, result))
            return result

        def recording_publish(store, **arguments):
            calls.append(("publish", arguments["native_payload"], None))
            return original_publish(store, **arguments)

        with patch.object(self.engine, "_run", recording_run), \
                patch.object(CompanyStore, "publish", recording_publish):
            receipt = self.service.post(self.path, self.command(), expected_generation=0,
                                        actor="synthetic-test", approved=True)
        operations = [operation for operation, _, _ in calls]
        # inspect (existing book), post (staged candidate, pre-save snapshot),
        # inspect (fresh worker on the exact candidate bytes), publish.
        self.assertEqual(operations, ["inspect", "post", "inspect", "publish"])
        _, _, candidate = calls[1]
        _, reopened_input, reopened = calls[2]
        published = calls[3][1]
        self.assertEqual(reopened_input, candidate.native_payload)
        self.assertEqual(reopened.native_payload, candidate.native_payload)
        self.assertEqual(published, candidate.native_payload)
        self.assertEqual(CompanyStore(self.path).read().native_payload, candidate.native_payload)
        # Full logical snapshot: identities, GUIDs, dates, splits, values, amounts, balances, accounts.
        self.assertEqual(reopened.book, candidate.book)
        self.assertEqual(reopened.details, candidate.details)
        self.assertEqual(set(a["id"] for a in candidate.details["accounts"]), self.account_ids)
        self.assertEqual(candidate.transaction_id, receipt.native_transaction_id)
        self.assertEqual([t["id"] for t in candidate.details["transactions"]], [receipt.native_transaction_id])

    def test_saved_bytes_reopen_in_a_fresh_worker_with_the_same_snapshot(self):
        receipt = self.service.post(self.path, self.command(), expected_generation=0,
                                    actor="synthetic-test", approved=True)
        saved = self.store.read()
        first = self.engine.inspect(saved.native_payload, saved.metadata)
        second = self.engine.inspect(saved.native_payload, saved.metadata)
        self.assertEqual(first.details, second.details)
        self.assertEqual(first.native_payload, saved.native_payload)
        self.assertEqual(first.book.accounts, second.book.accounts)
        self.assertEqual(hashlib.sha256(saved.native_payload).hexdigest(),
                         hashlib.sha256(self.store.read().native_payload).hexdigest())
        self.assertIn(receipt.native_transaction_id, {t["id"] for t in first.details["transactions"]})

    def test_invalid_postings_leave_saved_bytes_and_accounts_unchanged(self):
        cases = {
            "imbalance": self.command(splits=(SplitInput(self.cash.account_id, "1"),
                                              SplitInput(self.income.account_id, "-2"))),
            "precision": self.command(splits=(SplitInput(self.cash.account_id, "1.001"),
                                              SplitInput(self.income.account_id, "-1.001"))),
            "unknown_account": self.command(splits=(SplitInput("e" * 32, "5"),
                                                    SplitInput(self.income.account_id, "-5"))),
            "invalid_date": self.command(posted_on="2026-02-30"),
            "other_company": self.command(company_id=str(uuid4())),
        }
        before = self.store.read()
        for name, command in cases.items():
            with self.subTest(case=name), self.assertRaises(ValueError):
                self.service.post(self.path, command, expected_generation=0,
                                  actor="synthetic-test", approved=True)
            after = self.store.read()
            self.assertEqual(after, before)
            details = self.engine.inspect(after.native_payload, after.metadata)
            self.assertEqual({a.account_id for a in details.book.accounts}, self.account_ids)
            self.assertFalse(any("imbalance" in a["name"].lower() for a in details.details["accounts"]))
            self.assertEqual(details.details["transactions"], [])

    def test_locked_period_leaves_saved_bytes_unchanged(self):
        self.store.close_period(date(2026, 11, 30), actor="closer", expected_generation=0)
        before = self.store.read()
        with self.assertRaises(ValueError):
            self.service.post(self.path, self.command(), expected_generation=1,
                              actor="synthetic-test", approved=True)
        self.assertEqual(self.store.read(), before)


class RealBookFailureInjectionTests(RealBookTestCase):
    def setUp(self):
        super().setUp()
        self.command_obj = self.command(description="Reviewed draft receipt")
        self.store.save_draft("reviewed", json.loads(json.dumps(asdict(self.command_obj))), 0)

    def test_failure_after_write_before_publication_keeps_file_and_draft(self):
        before_bytes = self.path.read_bytes()
        before_hash = hashlib.sha256(before_bytes).hexdigest()
        before_state = self.store.read()
        before_draft = self.store.get_draft("reviewed")
        before_events = self.store.audit_events()
        with patch.object(CompanyStore, "_write", lambda store: _failing_write(store)), \
                self.assertRaises(_InjectedFailure):
            self.service.post(self.path, self.command_obj, expected_generation=0, actor="synthetic-test",
                              approved=True, draft_id="reviewed", draft_revision=1)
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before_hash)
        self.assertEqual(self.store.read(), before_state)
        self.assertEqual(self.store.get_draft("reviewed"), before_draft)
        self.assertEqual(self.store.audit_events(), before_events)
        request_hash = validate_posting(self.command_obj, self.engine.inspect(
            before_state.native_payload, before_state.metadata).book).request_hash
        self.assertIsNone(self.store.get_receipt(self.command_obj.command_id, request_hash))

    def test_same_post_without_injection_publishes_and_consumes_draft(self):
        receipt = self.service.post(self.path, self.command_obj, expected_generation=0,
                                    actor="synthetic-test", approved=True, draft_id="reviewed",
                                    draft_revision=1)
        self.assertEqual(self.store.read().generation, 1)
        self.assertIsNone(self.store.get_draft("reviewed"))
        self.assertIn(receipt.native_transaction_id,
                      {t["id"] for t in self.engine.inspect(self.store.read().native_payload,
                                                            self.metadata).details["transactions"]})


if __name__ == "__main__":
    unittest.main()
