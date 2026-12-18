"""Customer deposit posting rules: the pure journal builder and the deposit facts read from the saved book.
Controlled doubles only: these do NOT verify the native ledger (see tests/test_native_arap.py)."""
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from aera import arap_posting as ap
from aera import party_book
from aera.ar_ap import ReceivablesBook
from aera.company_records import update_group
from aera.models import AccountView
from aera.storage import CompanyStore

COMPANY = str(uuid4())


def deposit(gross, fee, applied, unapplied, deposit_id="DEP-00000001"):
    return {"deposit_id": deposit_id, "gross": gross, "fee": fee, "applied": applied,
            "unapplied": unapplied, "on": "2026-04-02"}


def values(command):
    return {s.account_id: s.value for s in command.splits}


class DepositBuilderTests(unittest.TestCase):
    def setUp(self):
        self.accounts = {"receivable": str(uuid4()), "bank": str(uuid4()), "expense": str(uuid4())}

    def test_no_fee_no_excess_is_dr_bank_cr_receivable(self):
        command = ap.deposit_command(deposit("120.00", "0", "120.00", "0"), self.accounts, COMPANY)
        self.assertEqual(values(command), {self.accounts["bank"]: "120.00",
                                           self.accounts["receivable"]: "-120.00"})
        self.assertEqual(command.posted_on, "2026-04-02")
        self.assertEqual(command.kind, "document")

    def test_fee_is_expense_and_bank_receives_gross_less_fee(self):
        command = ap.deposit_command(deposit("100.00", "3.00", "97.00", "0"), self.accounts, COMPANY)
        self.assertEqual(values(command), {self.accounts["bank"]: "97.00",
                                           self.accounts["expense"]: "3.00",
                                           self.accounts["receivable"]: "-100.00"})

    def test_excess_is_a_customer_credit_inside_the_receivable_credit(self):
        command = ap.deposit_command(deposit("150.00", "0", "120.00", "30.00"), self.accounts, COMPANY)
        self.assertEqual(values(command), {self.accounts["bank"]: "150.00",
                                           self.accounts["receivable"]: "-150.00"})

    def test_fee_and_excess_together(self):
        command = ap.deposit_command(deposit("100.00", "3.00", "50.00", "47.00"), self.accounts, COMPANY)
        self.assertEqual(values(command), {self.accounts["bank"]: "97.00",
                                           self.accounts["expense"]: "3.00",
                                           self.accounts["receivable"]: "-100.00"})
        self.assertEqual(sum(Decimal(s.value) for s in command.splits), Decimal("0"))

    def test_fee_equal_to_gross_leaves_no_bank_split(self):
        command = ap.deposit_command(deposit("100.00", "100.00", "0", "0"), self.accounts, COMPANY)
        self.assertEqual(values(command), {self.accounts["expense"]: "100.00",
                                           self.accounts["receivable"]: "-100.00"})

    def test_fee_without_expense_account_is_refused_and_named(self):
        accounts = {"receivable": str(uuid4()), "bank": str(uuid4())}
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.deposit_command(deposit("100.00", "3.00", "97.00", "0"), accounts, COMPANY)
        self.assertIn("Nothing was posted", str(raised.exception))

    def test_no_fee_does_not_need_an_expense_account(self):
        accounts = {"receivable": str(uuid4()), "bank": str(uuid4())}
        command = ap.deposit_command(deposit("10.00", "0", "10.00", "0"), accounts, COMPANY)
        self.assertEqual(len(command.splits), 2)

    def test_applied_plus_unapplied_must_equal_gross_less_fee(self):
        with self.assertRaises(ap.ArapPostingError):
            ap.deposit_command(deposit("100.00", "3.00", "50.00", "40.00"), self.accounts, COMPANY)

    def test_fee_larger_than_gross_is_refused(self):
        with self.assertRaises(ap.ArapPostingError):
            ap.deposit_command(deposit("5.00", "6.00", "0", "0"), self.accounts, COMPANY)

    def test_sub_cent_amount_is_refused(self):
        with self.assertRaises(ap.ArapPostingError):
            ap.deposit_command(deposit("10.005", "0", "10.00", "0"), self.accounts, COMPANY)

    def test_command_id_is_stable_per_deposit_and_differs_between_deposits(self):
        first = ap.deposit_command(deposit("10.00", "0", "10.00", "0", "DEP-A"), self.accounts, COMPANY)
        again = ap.deposit_command(deposit("10.00", "0", "10.00", "0", "DEP-A"), self.accounts, COMPANY)
        other = ap.deposit_command(deposit("10.00", "0", "10.00", "0", "DEP-B"), self.accounts, COMPANY)
        self.assertEqual(first.command_id, again.command_id)
        self.assertNotEqual(first.command_id, other.command_id)

    def test_roles_for_deposit_name_the_missing_type(self):
        no_receivable = (AccountView(str(uuid4()), COMPANY, "USD", 100, "BANK"),)
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.choose_roles(no_receivable, ap.deposit_roles(fee=False))
        self.assertIn("RECEIVABLE", str(raised.exception))
        no_expense = (AccountView(str(uuid4()), COMPANY, "USD", 100, "BANK"),
                      AccountView(str(uuid4()), COMPANY, "USD", 100, "RECEIVABLE"))
        self.assertEqual(set(ap.choose_roles(no_expense, ap.deposit_roles(fee=False))),
                         {"bank", "receivable"})
        with self.assertRaises(ap.ArapPostingError) as raised:
            ap.choose_roles(no_expense, ap.deposit_roles(fee=True))
        self.assertIn("EXPENSE", str(raised.exception))


class DepositFactsTests(unittest.TestCase):
    def company(self, folder):
        path = Path(folder) / "Synthetic.aera"
        CompanyStore.create(path, {"company_id": COMPANY, "name": "Synthetic", "currency": "USD",
                                   "fraction": 100}, b"synthetic-payload")
        store = CompanyStore(path)
        customer = party_book.save_party(store, {"kind": "customer", "name": "Synthetic customer"})
        return path, store, customer["id"]

    def test_book_records_gross_and_excess_and_facts_read_them_back(self):
        with tempfile.TemporaryDirectory(prefix="deposit-facts-") as folder:
            path, store, customer = self.company(folder)
            inv = party_book.create_document(store, "AR", customer, "100.00", "2026-03-01")
            ap._save_link(store, ap.Link(inv, "AR", inv, "", "c", "txn-inv", "2026-03-01"))
            result = party_book.record_deposit(store, customer, "150.00", "3.00", "2026-04-02")
            facts = ap.deposit_facts(store, result["deposit_id"])
            self.assertEqual(facts["gross"], "150.00")
            self.assertEqual(facts["fee"], "3.00")
            self.assertEqual(facts["applied"], "100.00")
            self.assertEqual(facts["unapplied"], "47.00")
            self.assertEqual(facts["documents"], [inv])
            self.assertEqual(facts["on"], "2026-04-02")

    def test_deposit_recorded_without_gross_is_refused(self):
        book = ReceivablesBook.from_dict({"documents": [], "fees": [
            {"deposit_id": "DEP-OLD", "party": "p", "fee": "0", "on": "2025-01-01"}]})
        with tempfile.TemporaryDirectory(prefix="deposit-facts-") as folder:
            path, store, _ = self.company(folder)
            update_group(store, "receivables", ReceivablesBook, lambda b: (book, None))
            with self.assertRaises(ap.ArapPostingError) as raised:
                ap.deposit_facts(store, "DEP-OLD")
            self.assertIn("gross", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
