from datetime import date
from pathlib import Path
import sqlite3
import tempfile
import unittest

from aera.reconciliation import ReconciliationError, changes_since_reconciled, finish, prepare
from aera.storage import CompanyStore
from ledger_fixture import Book

META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Recon fixture"}


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".runtime"
        root.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="recon-", dir=root)
        self.addCleanup(self.tmp.cleanup)
        self.store = CompanyStore.create(Path(self.tmp.name) / "r.aera", META, b"opaque")
        self.book = Book()
        self.deposit = self.book.post("2026-01-05", "Deposit", ("1010", 100_000), ("4100", -100_000))
        self.rent = self.book.post("2026-01-10", "Rent", ("6100", 40_000), ("1010", -40_000))
        self.check = self.book.post("2026-01-30", "Check 101", ("6200", 5_000), ("1010", -5_000))
        self.bank = self.book.by_code["1010"]

    def split(self, transaction):
        return next(s["id"] for s in transaction["splits"] if s["account_id"] == self.bank)

    def january(self):
        draft = prepare(self.book.view(), self.store, self.bank, date(2026, 1, 31), "600.00",
                        [self.split(self.deposit), self.split(self.rent)])
        return draft, finish(self.store, draft, actor="t")

    def test_balanced_reconciliation_is_saved_with_outstanding_items(self):
        draft, digest = self.january()
        self.assertEqual(draft["difference"], "0.00")
        self.assertEqual([o["description"] for o in draft["outstanding"]], ["Check 101"])
        stored = self.store.list_reconciliations(self.bank)[0]
        self.assertEqual(stored["content_hash"], digest)

    def test_difference_blocks_finishing(self):
        draft = prepare(self.book.view(), self.store, self.bank, date(2026, 1, 31), "650.00",
                        [self.split(self.deposit), self.split(self.rent)])
        self.assertEqual(draft["difference"], "50.00")
        with self.assertRaises(ReconciliationError):
            finish(self.store, draft, actor="t")

    def test_report_cannot_be_edited(self):
        self.january()
        with sqlite3.connect(self.store.path) as db, self.assertRaises(sqlite3.DatabaseError):
            db.execute("UPDATE reconciliations SET content='{}'")

    def test_changes_after_reconciliation_show_at_next_month(self):
        self.january()
        # Someone edits the reconciled rent amount and back-dates a new charge.
        for split in self.rent["splits"]:
            split["value"]["num"] = 45_000 if split["value"]["num"] > 0 else -45_000
        late = self.book.post("2026-01-20", "Back-dated fee", ("6200", 1_000), ("1010", -1_000))
        self.deposit["description"] = "Deposit (renamed)"
        view = self.book.view()
        codes = {(f.code, f.severity) for f in changes_since_reconciled(view, self.store.list_reconciliations())}
        self.assertEqual(codes, {("reconciled.changed", "error"), ("reconciled.period_added", "error"),
                                 ("reconciled.edited", "warning")})
        feb = self.book.post("2026-02-03", "Deposit", ("1010", 20_000), ("4100", -20_000))
        draft = prepare(view := self.book.view(), self.store, self.bank, date(2026, 2, 28), "750.00",
                        [self.split(self.check), self.split(feb)])
        self.assertEqual(len(draft["findings"]), 3)
        with self.assertRaises(ReconciliationError):
            finish(self.store, draft, actor="t")
        finish(self.store, draft, actor="t", acknowledge_findings=True)
        # Already acknowledged findings are flagged as previously reported next time.
        march = prepare(self.book.view(), self.store, self.bank, date(2026, 3, 31), "750.00", [])
        self.assertTrue(all(f["previously_reported"] for f in march["findings"]))
        self.assertIn(self.split(late), {f["split_id"] for f in march["findings"]})

    def test_deleted_reconciled_item_is_an_error(self):
        self.january()
        self.book.transactions.remove(self.deposit)
        findings = changes_since_reconciled(self.book.view(), self.store.list_reconciliations())
        self.assertEqual([f.code for f in findings], ["reconciled.removed"])

    def test_bad_requests(self):
        view = self.book.view()
        with self.assertRaises(ReconciliationError):
            prepare(view, self.store, self.book.by_code["4100"], date(2026, 1, 31), "0", [])
        with self.assertRaises(ReconciliationError):
            prepare(view, self.store, self.bank, date(2026, 1, 31), "0", ["f" * 32])
        self.january()
        with self.assertRaises(ReconciliationError):
            prepare(self.book.view(), self.store, self.bank, date(2026, 1, 31), "0", [])


if __name__ == "__main__":
    unittest.main()
