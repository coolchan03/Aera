"""Sales tax rates, customer exemptions and tax rounding (records group sales_tax). Synthetic data only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import party_book, sales_tax_store
from aera.company_records import update_group
from aera.sales_tax_store import SalesTaxStoreError
from aera.storage import CompanyStore


def new_store(folder):
    path = Path(folder) / "synthetic.aera"
    CompanyStore.create(path, {"company_id": str(uuid4())}, b"synthetic bytes")
    return CompanyStore(path)


RATE = {"name": "Synthetic City", "rate_percent": "8.25", "payable_account_id": "tax-payable",
        "source_note": "Synthetic test rate, not a real jurisdiction"}


class TaxForTests(unittest.TestCase):
    def test_exact_rounding_half_up(self):
        self.assertEqual(sales_tax_store.tax_for("100.00", "8.25"), (D("100.00"), D("8.25"), D("108.25")))
        self.assertEqual(sales_tax_store.tax_for("0.10", "5"), (D("0.10"), D("0.01"), D("0.11")))
        self.assertEqual(sales_tax_store.tax_for("33.33", "8.25"), (D("33.33"), D("2.75"), D("36.08")))
        self.assertEqual(sales_tax_store.tax_for(D("1.00"), D("0.0001")), (D("1.00"), D("0.00"), D("1.00")))

    def test_bad_inputs_are_refused(self):
        for subtotal, rate in (("0", "5"), ("-1.00", "5"), ("1.234", "5"), ("ten", "5"),
                               ("10.00", "0"), ("10.00", "30.01"), ("10.00", "5.12345"), ("10.00", "x")):
            with self.subTest(subtotal=subtotal, rate=rate):
                with self.assertRaises(SalesTaxStoreError):
                    sales_tax_store.tax_for(subtotal, rate)


class RateStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)

    def test_no_saved_rates_is_empty(self):
        self.assertEqual(sales_tax_store.list_rates(self.store), [])
        self.assertEqual(sales_tax_store.list_exemptions(self.store), [])

    def test_save_list_update_and_active_flag(self):
        rate = sales_tax_store.save_rate(self.store, RATE)
        self.assertEqual(rate["rate_percent"], D("8.25"))
        self.assertTrue(rate["active"])
        second = sales_tax_store.save_rate(self.store, dict(RATE, name="Synthetic County", rate_percent="1.5"))
        self.assertEqual([r["name"] for r in sales_tax_store.list_rates(self.store)],
                         ["Synthetic City", "Synthetic County"])
        updated = sales_tax_store.save_rate(self.store, dict(RATE, rate_percent="9"), rate_id=rate["rate_id"])
        self.assertEqual(updated["rate_percent"], D("9"))
        self.assertEqual(len(sales_tax_store.list_rates(self.store)), 2)
        sales_tax_store.set_rate_active(self.store, second["rate_id"], False)
        self.assertEqual([r["name"] for r in sales_tax_store.list_rates(self.store, active_only=True)],
                         ["Synthetic City"])
        self.assertEqual(sales_tax_store.get_rate(self.store, second["rate_id"])["name"], "Synthetic County")
        self.assertEqual(sales_tax_store.remove_rate(self.store, second["rate_id"]), None)
        self.assertEqual(len(sales_tax_store.list_rates(self.store)), 1)

    def test_bad_rate_fields_are_refused_and_save_nothing(self):
        cases = [
            dict(RATE, source_note=""),
            dict(RATE, name=""),
            dict(RATE, payable_account_id=""),
            dict(RATE, rate_percent="0"),
            dict(RATE, rate_percent="-1"),
            dict(RATE, rate_percent="30.0001"),
            dict(RATE, rate_percent="1.23456"),
            dict(RATE, rate_percent="abc"),
            dict(RATE, active="yes"),
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                with self.assertRaises(SalesTaxStoreError):
                    sales_tax_store.save_rate(self.store, fields)
        sales_tax_store.save_rate(self.store, RATE)
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.save_rate(self.store, dict(RATE, name="synthetic city"))
        self.assertEqual(len(sales_tax_store.list_rates(self.store)), 1)

    def test_rate_used_by_an_invoice_cannot_be_removed(self):
        customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        rate = sales_tax_store.save_rate(self.store, RATE)
        party_book.create_document(self.store, "AR", customer, "100.00", "2026-02-01",
                                   tax_rate_id=rate["rate_id"])
        with self.assertRaises(SalesTaxStoreError) as raised:
            sales_tax_store.remove_rate(self.store, rate["rate_id"])
        self.assertIn("deactivate it instead", str(raised.exception))
        sales_tax_store.set_rate_active(self.store, rate["rate_id"], False)
        self.assertEqual(len(sales_tax_store.list_rates(self.store)), 1)

    def test_damaged_saved_data_is_refused(self):
        update_group(self.store, "sales_tax", dict, lambda _old: (
            {"rates": [{"rate_id": "r1", "name": "Bad", "rate_percent": "200",
                        "payable_account_id": "a", "source_note": "x", "active": True}], "exemptions": []}, None))
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.list_rates(self.store)
        update_group(self.store, "sales_tax", dict, lambda _old: ({"rates": [], "unknown": []}, None))
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.list_exemptions(self.store)


class ExemptionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = new_store(self.folder.name)
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic Customer"})["id"]
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic Vendor"})["id"]

    def test_exemption_dates_and_validation(self):
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.save_exemption(self.store, {"customer_id": self.vendor, "certificate": "C1", "reason": "x"})
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.save_exemption(self.store, {"customer_id": self.customer, "certificate": "", "reason": "x"})
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.save_exemption(self.store, {"customer_id": self.customer, "certificate": "C1",
                                                        "reason": "x", "expires_on": "2026-02-30"})
        exemption = sales_tax_store.save_exemption(self.store, {
            "customer_id": self.customer, "certificate": "CERT-1", "reason": "Synthetic exemption",
            "expires_on": "2026-12-31"})
        self.assertEqual(sales_tax_store.customer_exempt_on(self.store, self.customer, "2026-12-31")["certificate"],
                         "CERT-1")
        self.assertIsNone(sales_tax_store.customer_exempt_on(self.store, self.customer, "2027-01-01"))
        self.assertIsNone(sales_tax_store.customer_exempt_on(self.store, self.vendor, "2026-06-01"))
        open_ended = sales_tax_store.save_exemption(self.store, {
            "customer_id": self.customer, "certificate": "CERT-2", "reason": "Synthetic exemption"})
        self.assertEqual(sales_tax_store.customer_exempt_on(self.store, self.customer, "2099-01-01")["certificate"],
                         "CERT-2")
        sales_tax_store.remove_exemption(self.store, exemption["exemption_id"])
        # An open-ended certificate for the same customer still applies after the dated one is removed.
        self.assertEqual(sales_tax_store.customer_exempt_on(self.store, self.customer, "2026-06-01")["certificate"],
                         "CERT-2")
        sales_tax_store.remove_exemption(self.store, open_ended["exemption_id"])
        self.assertIsNone(sales_tax_store.customer_exempt_on(self.store, self.customer, "2026-06-01"))
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.remove_exemption(self.store, open_ended["exemption_id"])
        self.assertEqual(len(sales_tax_store.list_exemptions(self.store)), 0)

    def test_bad_date_in_lookup_is_refused(self):
        with self.assertRaises(SalesTaxStoreError):
            sales_tax_store.customer_exempt_on(self.store, self.customer, "not-a-date")


if __name__ == "__main__":
    unittest.main()
