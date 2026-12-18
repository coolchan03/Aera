"""Correcting a legacy net-basis deposit: reverse the saved application and re-record it on the gross basis.

Controlled doubles and synthetic data only. The native round trip is in tests/test_native_deposit_correction.py.
"""
from decimal import Decimal as D
from types import SimpleNamespace
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting as ap
from aera import deposit_correction as dc
from aera import party_book
from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state, update_group
from aera.models import AccountView
from aera.storage import CompanyStore
from tests.test_deposit_posting import COMPANY, _FakeService, synthetic_company

CMD = str(uuid4())
LEGACY_FEE = {"deposit_id": "DEP-OLD", "fee": "3.00", "on": "2026-04-02", "gross": "150.00",
              "unapplied": "24.80"}


def legacy_book(customer, extra_payments=()):
    payments = [["DEP-OLD", "122.20", "2026-04-02"], *extra_payments]
    return ReceivablesBook.from_dict({
        "documents": [{"id": "INV-1", "kind": "AR", "party": customer, "posted_on": "2026-03-01",
                       "total": "125.20", "payments": payments, "credits": [], "refunds": []}],
        "fees": [dict(LEGACY_FEE, party=customer)]})


def accounts():
    return (AccountView(str(uuid4()), COMPANY, "USD", 100, "RECEIVABLE"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "BANK"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "EXPENSE"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "INCOME"),
            AccountView(str(uuid4()), COMPANY, "USD", 100, "PAYABLE"))


class CorrectionTests(unittest.TestCase):
    def _setup(self, folder, extra_payments=()):
        path, store, customer = synthetic_company(folder)
        book = legacy_book(customer, extra_payments)
        update_group(store, "receivables", ReceivablesBook, lambda b: (book, None))
        ap._save_link(store, ap.Link("INV-1", "AR", "INV-1", "", "c-inv", "txn-inv", "2026-03-01"))
        return path, store, customer

    def test_old_deposit_is_reversed_and_gross_deposit_recorded_with_link(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            before = load_state(store)
            service = _FakeService(accounts())
            row = dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=service)
            after = load_state(store)
            book = after["receivables"]
            data = book.to_dict()
            self.assertEqual(row["replaces_deposit_id"], "DEP-OLD")
            new_id = row["replaced_by_deposit_id"]
            self.assertNotEqual(new_id, "DEP-OLD")
            self.assertEqual(row["reason"], dc.REASON)
            self.assertEqual(book.balance("INV-1"), D("0.00"))
            new_fee = next(f for f in data["fees"] if f["deposit_id"] == new_id)
            self.assertEqual((new_fee["gross"], new_fee["fee"], new_fee["unapplied"], new_fee["basis"]),
                             ("150.00", "3.00", "24.80", "gross"))
            # Old record unchanged: same fee row, same saved application.
            old_before = next(f for f in before["receivables"].to_dict()["fees"] if f["deposit_id"] == "DEP-OLD")
            old_after = next(f for f in data["fees"] if f["deposit_id"] == "DEP-OLD")
            self.assertEqual(old_before, old_after)
            doc = next(d for d in data["documents"] if d["id"] == "INV-1")
            self.assertIn(["DEP-OLD", "122.20", "2026-04-02"], doc["payments"])
            # The gross deposit gets its own native posting through the deposit path.
            self.assertEqual(len(service.posts), 1)
            self.assertEqual(service.posts[0].description, f"Deposit {new_id}")
            # The correction record links old and new.
            rows = after[dc.GROUP]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["replaced_by_deposit_id"], new_id)
            self.assertEqual(rows[0]["command_id"], CMD)

    def test_retry_with_same_command_adds_nothing(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            service = _FakeService(accounts())
            first = dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=service)
            state_after_first = load_state(store)
            posts = len(service.posts)
            again = dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=service)
            self.assertEqual(first, again)
            self.assertEqual(len(service.posts), posts)
            self.assertEqual(load_state(store)[dc.GROUP], state_after_first[dc.GROUP])
            self.assertEqual(load_state(store)["receivables"].to_dict(),
                             state_after_first["receivables"].to_dict())

    def test_second_correction_of_same_deposit_with_new_command_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True)
            with self.assertRaises(dc.CorrectionRefused) as raised:
                dc.correct_legacy_deposit(path, "DEP-OLD", str(uuid4()), "again", True)
            self.assertIn("already", str(raised.exception))

    def test_refused_when_reapplication_would_go_negative_and_nothing_changes(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            # A later payment of 130.00 already exceeds the invoice total without the old deposit.
            path, store, customer = self._setup(folder, extra_payments=[["PAY-LATE", "130.00", "2026-04-05"]])
            before = load_state(store)
            service = _FakeService(accounts())
            with self.assertRaises(dc.CorrectionRefused) as raised:
                dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=service)
            self.assertIn("negative", str(raised.exception))
            self.assertIn("INV-1", str(raised.exception))
            self.assertEqual(service.posts, [])
            after = load_state(store)
            self.assertEqual(after["receivables"].to_dict(), before["receivables"].to_dict())
            self.assertFalse(after.get(dc.GROUP))

    def test_only_legacy_net_deposits_can_be_corrected(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            party_book.record_deposit(store, customer, "10.00", "0", "2026-04-06")
            with self.assertRaises(dc.CorrectionRefused):
                dc.correct_legacy_deposit(path, "DEP-NOPE", CMD, "x", True)

    def test_approval_and_reason_are_required(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            with self.assertRaises(PermissionError):
                dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", False)
            with self.assertRaises(ValueError):
                dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "   ", True)
            self.assertFalse(load_state(store).get(dc.GROUP))

    def test_history_marks_old_deposit_reversed_and_new_one_linked(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            self.assertTrue(party_book.party_history(store, customer)["deposits"][0]["needs_review"])
            row = dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True)
            rows = {r["deposit_id"]: r for r in party_book.party_history(store, customer)["deposits"]}
            old, new = rows["DEP-OLD"], rows[row["replaced_by_deposit_id"]]
            self.assertEqual(old["ledger"], f"reversed and replaced by {row['replaced_by_deposit_id']}")
            self.assertFalse(old["needs_review"])
            self.assertEqual(new["replaces_deposit_id"], "DEP-OLD")
            self.assertFalse(new["needs_review"])
            with self.assertRaises(ap.ArapPostingError) as raised:
                ap.deposit_facts(store, "DEP-OLD")
            self.assertIn("reversed and replaced", str(raised.exception))

    def test_native_journal_is_reversed_with_the_reason_and_command(self):
        class JournalService(_FakeService):
            def __init__(self, accounts, txn_splits):
                super().__init__(accounts)
                self.txn_splits = txn_splits

            def inspect(self, path):
                snapshot, native = super().inspect(path)
                txn = {"id": "txn-old", "posted_on": "2026-04-02", "splits": self.txn_splits}
                native.details = {"transactions": [txn]}
                return snapshot, native

        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            accts = accounts()
            bank, expense, receivable = accts[1].account_id, accts[2].account_id, accts[0].account_id
            splits = [{"account_id": bank, "value": {"num": 14700, "denom": 100}, "memo": ""},
                      {"account_id": expense, "value": {"num": 300, "denom": 100}, "memo": ""},
                      {"account_id": receivable, "value": {"num": -15000, "denom": 100}, "memo": ""}]
            update_group(store, "arap_links", list, lambda rows: (rows + [
                {"key": "deposit:DEP-OLD", "kind": "deposit", "doc_id": "", "payment_id": "DEP-OLD",
                 "command_id": "c-dep", "native_transaction_id": "txn-old", "posted_on": "2026-04-02",
                 "broken_by": ""}], None))
            service = JournalService(accts, splits)
            row = dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=service)
            reversal = service.posts[0]
            self.assertEqual(reversal.command_id, CMD)
            self.assertIn(dc.REASON, reversal.description)
            self.assertIn("DEP-OLD", reversal.description)
            self.assertEqual({s.account_id: str(s.value) for s in reversal.splits},
                             {bank: "-147.00", expense: "-3.00", receivable: "150.00"})
            self.assertEqual(row["native_reversal_transaction_id"], service.receipts[CMD].native_transaction_id)

    def test_journal_present_without_service_is_refused(self):
        with tempfile.TemporaryDirectory(prefix="deposit-correct-") as folder:
            path, store, customer = self._setup(folder)
            update_group(store, "arap_links", list, lambda rows: (rows + [
                {"key": "deposit:DEP-OLD", "kind": "deposit", "doc_id": "", "payment_id": "DEP-OLD",
                 "command_id": "c-dep", "native_transaction_id": "txn-old", "posted_on": "2026-04-02",
                 "broken_by": ""}], None))
            with self.assertRaises(dc.CorrectionRefused):
                dc.correct_legacy_deposit(path, "DEP-OLD", CMD, "entered net", True, service=None)
            self.assertFalse(load_state(store).get(dc.GROUP))


if __name__ == "__main__":
    unittest.main()
