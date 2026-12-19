"""Purchases: nonposting purchase orders converted to bills, vendor credits, paid-now expenses posted
through the common boundary and voided by reversal. Synthetic data only; demo engine as stand-in."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import party_book, purchases
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.postings import read_postings
from aera.purchases import PurchaseError
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
UNKNOWN = "f" * 32


class PurchasesBase(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Purchases")
        self.store = CompanyStore(self.path)
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Supplies"})
        self.other_vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Other Vendor"})
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})

    def po_fields(self, **overrides):
        fields = {"vendor_id": self.vendor["id"], "date": "2026-03-01", "terms": "Net 30",
                  "lines": [["Paper", "10.00"], ["Toner", "5.50"]]}
        fields.update(overrides)
        return fields

    def expense_fields(self, **overrides):
        fields = {"date": "2026-03-02", "payee": "Synthetic Cafe", "memo": "Team meeting",
                  "payment_account_id": BANK,
                  "lines": [["Coffee", INCOME, "12.50"], ["Snacks", INCOME, "7.50"]]}
        fields.update(overrides)
        return fields


class PurchaseOrderTests(PurchasesBase):
    def test_create_numbers_po_and_sums_lines(self):
        first = purchases.create_po(self.store, self.po_fields())
        second = purchases.create_po(self.store, self.po_fields())
        self.assertEqual((first["po_id"], second["po_id"]), ("PO-0001", "PO-0002"))
        self.assertEqual(first["total"], "15.50")
        self.assertEqual(first["due_on"], "2026-03-31")
        self.assertEqual(first["status"], "open")
        self.assertEqual(first["bill_id"], "")
        self.assertEqual(len(purchases.list_pos(self.store)), 2)
        self.assertEqual(read_postings(self.store), [])  # never posts

    def test_po_refusals_write_nothing(self):
        for fields in (self.po_fields(vendor_id="missing"),
                       self.po_fields(vendor_id=self.customer["id"]),
                       self.po_fields(lines=[]),
                       self.po_fields(lines=[["Paper", "0"]]),
                       self.po_fields(lines=[["Paper", "-5.00"]]),
                       self.po_fields(terms="whenever"),
                       self.po_fields(due_on="2026-02-01"),
                       self.po_fields(date="bad-date")):
            with self.assertRaises(PurchaseError):
                purchases.create_po(self.store, fields)
        self.assertEqual(purchases.list_pos(self.store), [])

    def test_due_date_can_be_given_and_terms_blank(self):
        record = purchases.create_po(self.store, {"vendor_id": self.vendor["id"], "date": "2026-03-01",
                                                  "due_on": "2026-04-15", "lines": [["Paper", "10.00"]]})
        self.assertEqual((record["terms"], record["due_on"], record["total"]),
                         ("", "2026-04-15", "10.00"))

    def test_convert_creates_real_bill_once(self):
        po = purchases.create_po(self.store, self.po_fields())
        bill_id = purchases.convert_po_to_bill(self.store, po["po_id"])
        self.assertEqual(bill_id, "BILL-0001")
        bills = party_book.list_documents(self.store, "AP")
        self.assertEqual(len(bills), 1)
        bill = bills[0]
        self.assertEqual((bill["id"], bill["party_id"], bill["total"], bill["terms"], bill["due_on"]),
                         ("BILL-0001", self.vendor["id"], "15.50", "Net 30", "2026-03-31"))
        self.assertEqual(bill["lines"], [("Paper", "10.00"), ("Toner", "5.50")])
        self.assertEqual(bill["balance"], "15.50")
        saved = purchases.list_pos(self.store)[0]
        self.assertEqual((saved["status"], saved["bill_id"]), ("converted", "BILL-0001"))
        with self.assertRaises(PurchaseError):
            purchases.convert_po_to_bill(self.store, po["po_id"])
        self.assertEqual(len(party_book.list_documents(self.store, "AP")), 1)
        with self.assertRaises(PurchaseError):
            purchases.convert_po_to_bill(self.store, "PO-9999")
        self.assertEqual(read_postings(self.store), [])

    def test_damaged_saved_records_are_refused(self):
        update_group(self.store, "purchases", dict, lambda _old: ({"purchase_orders": "broken"}, None))
        with self.assertRaises(PurchaseError):
            purchases.list_pos(self.store)
        update_group(self.store, "purchases", dict,
                     lambda _old: ({"purchase_orders": [{"po_id": "PO-0001"}], "vendor_credits": [],
                                    "expenses": []}, None))
        with self.assertRaises(PurchaseError):
            purchases.list_pos(self.store)


class VendorCreditTests(PurchasesBase):
    def _bill(self, amount="50.00"):
        return party_book.create_document(self.store, "AP", self.vendor["id"], amount, "2026-03-01")

    def test_credit_applied_reduces_bill_balance(self):
        bill_id = self._bill()
        credit = purchases.create_vendor_credit(self.store, {"vendor_id": self.vendor["id"], "date": "2026-03-05",
                                                              "amount": "20.00", "bill_id": bill_id})
        self.assertEqual(credit["credit_id"], "VC-0001")
        self.assertEqual(party_book.list_documents(self.store, "AP")[0]["balance"], "30.00")
        self.assertEqual(purchases.list_vendor_credits(self.store)[0]["bill_id"], bill_id)

    def test_unapplied_credit_saved_without_touching_bills(self):
        bill_id = self._bill()
        credit = purchases.create_vendor_credit(self.store, {"vendor_id": self.vendor["id"],
                                                              "date": "2026-03-05", "amount": "20.00"})
        self.assertEqual(credit["bill_id"], "")
        self.assertEqual(party_book.list_documents(self.store, "AP")[0]["balance"], "50.00")

    def test_refusals_write_nothing(self):
        bill_id = self._bill()
        invoice_id = party_book.create_document(self.store, "AR", self.customer["id"], "50.00", "2026-03-01")
        for fields in (
                {"vendor_id": self.vendor["id"], "date": "2026-03-05", "amount": "60.00", "bill_id": bill_id},
                {"vendor_id": self.other_vendor["id"], "date": "2026-03-05", "amount": "10.00", "bill_id": bill_id},
                {"vendor_id": self.vendor["id"], "date": "2026-03-05", "amount": "10.00", "bill_id": invoice_id},
                {"vendor_id": self.vendor["id"], "date": "2026-03-05", "amount": "10.00", "bill_id": "missing"},
                {"vendor_id": self.vendor["id"], "date": "2026-03-05", "amount": "0", "bill_id": bill_id},
                {"vendor_id": self.customer["id"], "date": "2026-03-05", "amount": "10.00"},
                {"vendor_id": self.vendor["id"], "date": "bad", "amount": "10.00"}):
            with self.assertRaises(PurchaseError):
                purchases.create_vendor_credit(self.store, fields)
        self.assertEqual(purchases.list_vendor_credits(self.store), [])
        self.assertEqual(party_book.list_documents(self.store, "AP")[0]["balance"], "50.00")


class ExpenseTests(PurchasesBase):
    def test_expense_posts_balanced_journal_and_is_saved(self):
        record = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        self.assertEqual((record["expense_id"], record["total"], record["status"]),
                         ("EXP-0001", "20.00", "posted"))
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 1)
        entry = postings[0]
        self.assertEqual(entry["command_id"], record["command_id"])
        self.assertEqual(entry["posted_on"], "2026-03-02")
        self.assertIn("Synthetic Cafe", entry["description"])
        self.assertEqual(entry["splits"], [[INCOME, "12.50"], [INCOME, "7.50"], [BANK, "-20.00"]])
        self.assertEqual(purchases.list_expenses(self.store)[0]["status"], "posted")
        self.assertTrue(record["native_transaction_id"])

    def test_retry_with_the_same_expense_id_adds_nothing(self):
        first = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test",
                                         expense_id="EXP-0001")
        second = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test",
                                          expense_id="EXP-0001")
        self.assertEqual(first["command_id"], second["command_id"])
        self.assertEqual(len(read_postings(self.store)), 1)
        self.assertEqual(len(purchases.list_expenses(self.store)), 1)

    def test_no_engine_refuses_and_saves_nothing(self):
        with self.assertRaises(PurchaseError) as ctx:
            purchases.create_expense(self.store, None, self.expense_fields(), actor="test")
        self.assertIn("native GnuCash engine", str(ctx.exception))
        self.assertEqual(purchases.list_expenses(self.store), [])
        self.assertEqual(read_postings(self.store), [])

    def test_unknown_account_is_refused_by_the_common_validator(self):
        with self.assertRaises(PurchaseError):
            purchases.create_expense(self.store, self.service,
                                     self.expense_fields(lines=[["Coffee", UNKNOWN, "5.00"]]), actor="test")
        self.assertEqual(purchases.list_expenses(self.store), [])
        self.assertEqual(read_postings(self.store), [])

    def test_bad_fields_are_refused(self):
        for fields in (self.expense_fields(lines=[]),
                       self.expense_fields(lines=[["Coffee", INCOME, "-1.00"]]),
                       self.expense_fields(lines=[["Coffee", "", "5.00"]]),
                       self.expense_fields(payment_account_id=""),
                       self.expense_fields(payee="")):
            with self.assertRaises(PurchaseError):
                purchases.create_expense(self.store, self.service, fields, actor="test")
        self.assertEqual(purchases.list_expenses(self.store), [])

    def test_void_posts_reversal_and_refuses_a_second_void(self):
        record = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        voided = purchases.void_expense(self.store, self.service, record["expense_id"], actor="test",
                                        reason="entered twice")
        self.assertEqual(voided["status"], "voided")
        self.assertEqual(voided["void_reason"], "entered twice")
        self.assertTrue(voided["reversal_command_id"])
        postings = read_postings(self.store)
        self.assertEqual(len(postings), 2)
        self.assertEqual(postings[1]["command_id"], voided["reversal_command_id"])
        self.assertEqual(postings[1]["splits"], [[INCOME, "-12.50"], [INCOME, "-7.50"], [BANK, "20.00"]])
        self.assertIn("Void expense EXP-0001: entered twice", postings[1]["description"])
        with self.assertRaises(PurchaseError):
            purchases.void_expense(self.store, self.service, record["expense_id"], actor="test", reason="again")
        self.assertEqual(len(read_postings(self.store)), 2)

    def test_void_needs_a_reason_and_an_engine(self):
        record = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        with self.assertRaises(PurchaseError):
            purchases.void_expense(self.store, self.service, record["expense_id"], actor="test", reason="  ")
        with self.assertRaises(PurchaseError) as ctx:
            purchases.void_expense(self.store, None, record["expense_id"], actor="test", reason="wrong")
        self.assertIn("native GnuCash engine", str(ctx.exception))
        self.assertEqual(purchases.list_expenses(self.store)[0]["status"], "posted")
        with self.assertRaises(PurchaseError):
            purchases.void_expense(self.store, self.service, "EXP-9999", actor="test", reason="wrong")

    def test_purchases_group_round_trips_in_saved_records(self):
        purchases.create_po(self.store, self.po_fields())
        purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        state = load_state(CompanyStore(self.path))
        self.assertIn("purchases", state)
        self.assertEqual(len(state["purchases"]["purchase_orders"]), 1)
        self.assertEqual(len(state["purchases"]["expenses"]), 1)
        reopened = CompanyStore(self.path)
        self.assertEqual(purchases.list_pos(reopened)[0]["total"], "15.50")
        self.assertEqual(purchases.list_expenses(reopened)[0]["status"], "posted")


if __name__ == "__main__":
    unittest.main()
