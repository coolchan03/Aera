"""Vendor 1099 paid totals include paid-now purchase expenses with a saved vendor link.
Synthetic data only; the demo engine stands in for the native engine."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import purchases, vendor_tax_store
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.party_book import create_document, record_payment, save_party
from aera.purchases import PurchaseError
from aera.records_store import decode_records, encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine
from aera.vendor_tax_store import VendorTaxError

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME
VENDOR = {"kind": "vendor", "name": "Synthetic Supplies"}
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer"}


class VendorTaxExpenseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Vendor Tax")
        self.store = CompanyStore(self.path)
        self.vend = save_party(self.store, VENDOR)["id"]
        self.vend2 = save_party(self.store, dict(VENDOR, name="Synthetic Two"))["id"]
        self.cust = save_party(self.store, CUSTOMER)["id"]

    def expense_fields(self, **overrides):
        fields = {"date": "2026-03-02", "payee": "Synthetic Cafe", "memo": "Team meeting",
                  "payment_account_id": BANK, "vendor_id": self.vend,
                  "lines": [["Coffee", INCOME, "12.50"], ["Snacks", INCOME, "7.50"]]}
        fields.update(overrides)
        return fields

    def test_expense_saves_and_validates_vendor_link(self):
        record = purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        self.assertEqual(record["vendor_id"], self.vend)
        self.assertEqual(purchases.list_expenses(self.store)[0]["vendor_id"], self.vend)
        plain = purchases.create_expense(self.store, self.service,
                                         self.expense_fields(), actor="test")
        self.assertEqual(plain["vendor_id"], self.vend)
        unlinked = purchases.create_expense(self.store, self.service,
                                            self.expense_fields(vendor_id=""), actor="test")
        self.assertEqual(unlinked["vendor_id"], "")
        omitted = {k: v for k, v in self.expense_fields().items() if k != "vendor_id"}
        self.assertEqual(purchases.create_expense(self.store, self.service, omitted, actor="test")["vendor_id"], "")
        count = len(purchases.list_expenses(self.store))
        postings = len(load_state(self.store).get("postings", []))
        for bad in ("missing", self.cust, 5):
            with self.assertRaises(PurchaseError):
                purchases.create_expense(self.store, self.service,
                                         self.expense_fields(vendor_id=bad), actor="test")
        with self.assertRaises(PurchaseError):
            purchases.create_expense(self.store, self.service,
                                     self.expense_fields(vendor_id="v" * 129), actor="test")
        self.assertEqual(len(purchases.list_expenses(self.store)), count)
        self.assertEqual(len(load_state(self.store).get("postings", [])), postings)

    def test_old_expense_without_vendor_id_loads(self):
        legacy = {"expense_id": "EXP-0001", "number": "EXP-0001", "date": "2026-03-02",
                  "payee": "Synthetic Cafe", "memo": "", "payment_account_id": BANK,
                  "lines": [["Coffee", INCOME, "5.00"]], "total": "5.00", "status": "posted",
                  "command_id": "cmd-1", "native_transaction_id": "", "void_reason": "",
                  "reversal_command_id": "", "voided_on": ""}
        update_group(self.store, "purchases", purchases._empty,
                     lambda _old: ({"purchase_orders": [], "vendor_credits": [], "expenses": [legacy]}, None))
        loaded = purchases.list_expenses(self.store)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["vendor_id"], "")
        self.assertEqual(loaded[0]["total"], "5.00")

    def test_paid_totals_add_posted_expenses_only(self):
        bill = create_document(self.store, "AP", self.vend, "500.00", "2026-01-05")
        record_payment(self.store, bill, "200.00", "2026-03-10")
        # two posted expenses for the first vendor, one in 2025
        purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        purchases.create_expense(self.store, self.service,
                                 self.expense_fields(date="2025-12-15"), actor="test")
        # an expense for the second vendor, and one voided
        purchases.create_expense(self.store, self.service,
                                 self.expense_fields(vendor_id=self.vend2, lines=[["Paper", INCOME, "30.00"]]),
                                 actor="test")
        void_me = purchases.create_expense(self.store, self.service,
                                           self.expense_fields(lines=[["Snack", INCOME, "9.00"]]), actor="test")
        purchases.void_expense(self.store, self.service, void_me["expense_id"], actor="test", reason="wrong")
        # an unlinked expense and an expense for a customer party are never counted
        purchases.create_expense(self.store, self.service, self.expense_fields(vendor_id=""), actor="test")
        paid = vendor_tax_store.paid_by_vendor(self.store, 2026)
        self.assertEqual(paid[self.vend], D("220.00"))   # 200 payment + 20 expense; voided 9 not counted
        self.assertEqual(paid[self.vend2], D("30.00"))
        self.assertEqual(vendor_tax_store.total_paid(self.store, 2026), D("250.00"))
        self.assertEqual(vendor_tax_store.paid_by_vendor(self.store, 2025)[self.vend], D("20.00"))
        self.assertNotIn(self.cust, paid)

    def test_damaged_purchases_data_is_refused(self):
        for group in ({"expenses": "bad"}, {"purchase_orders": [], "vendor_credits": []},
                      {"expenses": [{"status": "weird"}]},
                      {"expenses": [{"status": "posted", "vendor_id": self.vend, "date": "2026-01-01",
                                     "total": "abc"}]},
                      {"expenses": [{"status": "posted", "vendor_id": self.vend, "date": "2026-01-01",
                                     "total": "-5.00"}]},
                      {"expenses": [{"status": "posted", "vendor_id": 7, "date": "2026-01-01",
                                     "total": "5.00"}]}):
            update_group(self.store, "purchases", dict, lambda _old, g=group: (g, None))
            with self.assertRaises(VendorTaxError, msg=group):
                vendor_tax_store.paid_by_vendor(self.store, 2026)

    def test_summary_and_round_trip_include_expenses(self):
        vendor_tax_store.set_eligibility(self.store, self.vend, True, "contractor")
        purchases.create_expense(self.store, self.service, self.expense_fields(), actor="test")
        summary = vendor_tax_store.w9_summary(self.store, 2026, "10.00", "user rule 2026")
        rows = {row["party_id"]: row for row in summary["rows"]}
        self.assertEqual(rows[self.vend]["paid_total"], D("20.00"))
        self.assertTrue(rows[self.vend]["needs_w9"])
        state = load_state(self.store)
        text = encode_records(state)
        self.assertEqual(decode_records(text)["purchases"], state["purchases"])
        self.assertEqual(encode_records(decode_records(text)), text)
        self.assertEqual(decode_records(text)["purchases"]["expenses"][0]["vendor_id"], self.vend)


if __name__ == "__main__":
    unittest.main()
