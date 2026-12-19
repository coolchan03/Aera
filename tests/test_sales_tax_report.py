"""Sales tax period report worksheet: read-only summary of saved invoices and payable postings."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

from aera import party_book, sales_tax_report, sales_tax_store
from aera.company_records import load_state, update_group
from aera.records_store import encode_records
from aera.sales_tax_report import SalesTaxReportError
from aera.storage import CompanyStore

COMPANY = str(uuid4())
CUSTOMER = {"kind": "customer", "name": "Synthetic Customer", "address": "", "email": "", "phone": "",
            "default_terms": ""}
CITY_ACCOUNT = "c1" * 16
COUNTY_ACCOUNT = "c2" * 16


def rate_fields(name, percent, account):
    return {"name": name, "rate_percent": percent, "payable_account_id": account,
            "source_note": "Synthetic test rate, not a real jurisdiction"}


def add_posting(store, command_id, posted_on, splits):
    entry = {"command_id": command_id, "posted_on": posted_on, "description": "Synthetic posting",
             "splits": [[account, value] for account, value in splits]}
    update_group(store, "postings", list, lambda old: (list(old) + [entry], None))


class SalesTaxReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyStore.create(self.path, {"company_id": COMPANY, "name": "Synthetic Company", "currency": "USD",
                                        "fraction": 100}, b"synthetic bytes")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, CUSTOMER)["id"]
        self.city = sales_tax_store.save_rate(self.store, rate_fields("Synthetic City", "8.25", CITY_ACCOUNT))
        self.county = sales_tax_store.save_rate(self.store, rate_fields("Synthetic County", "2.00", COUNTY_ACCOUNT))

    def _invoice(self, amount, day, rate_id=None):
        return party_book.create_document(self.store, "AR", self.customer, amount, day, tax_rate_id=rate_id)

    def test_period_refusals(self):
        for start, end in (("2026-02-01", "2026-01-01"), ("bad", "2026-01-01"), ("2026-01-01", "")):
            with self.assertRaises(SalesTaxReportError):
                sales_tax_report.check_period(start, end)
            with self.assertRaises(SalesTaxReportError):
                sales_tax_report.period_summary(self.store, start, end)

    def test_summary_math_two_rates_untaxed_and_outside_period(self):
        self._invoice("100.00", "2026-02-01", self.city["rate_id"])      # tax 8.25
        self._invoice("200.00", "2026-02-10", self.city["rate_id"])      # tax 16.50
        self._invoice("50.00", "2026-02-15", self.county["rate_id"])     # tax 1.00
        self._invoice("70.00", "2026-02-20")                             # untaxed
        self._invoice("40.00", "2026-03-01", self.city["rate_id"])       # outside period
        add_posting(self.store, "p1", "2026-02-02", [("ar", "108.25"), ("inc", "-100.00"), (CITY_ACCOUNT, "-8.25")])
        add_posting(self.store, "p2", "2026-02-11", [("ar", "216.50"), ("inc", "-200.00"), (CITY_ACCOUNT, "-16.50")])
        add_posting(self.store, "p3", "2026-03-02", [("inc", "-40.00"), (CITY_ACCOUNT, "-3.30")])  # outside period
        summary = sales_tax_report.period_summary(self.store, "2026-02-01", "2026-02-28")
        self.assertEqual(summary["period"], {"start": "2026-02-01", "end": "2026-02-28"})
        self.assertEqual([r["rate_id"] for r in summary["rows"]], [self.city["rate_id"], self.county["rate_id"]])
        city, county = summary["rows"]
        self.assertEqual((city["rate_name"], city["rate_percent"]), ("Synthetic City", "8.25"))
        self.assertEqual((city["invoice_count"], city["taxable_sales"], city["tax_collected"]),
                         (2, D("300.00"), D("24.75")))
        self.assertEqual((city["posted_to_account"], city["difference"]), (D("24.75"), D("0.00")))
        self.assertEqual((county["invoice_count"], county["taxable_sales"], county["tax_collected"]),
                         (1, D("50.00"), D("1.00")))
        self.assertEqual((county["posted_to_account"], county["difference"]), (D("0.00"), D("1.00")))
        self.assertEqual(summary["exempt_invoice_count"], 1)
        self.assertEqual([r["exempt_invoice_count"] for r in summary["rows"]], [1, 1])
        self.assertEqual(summary["totals"], {"taxable_sales": D("350.00"), "tax_collected": D("25.75"),
                                             "posted_to_account": D("24.75"), "difference": D("1.00")})
        self.assertNotIn("payable_account_id", city)
        self.assertTrue(any("no tax return" in note for note in summary["limits"]))
        self.assertTrue(any("not netted" in note for note in summary["limits"]))

    def test_positive_payable_splits_and_other_accounts_do_not_count_as_posted(self):
        self._invoice("100.00", "2026-02-01", self.city["rate_id"])
        add_posting(self.store, "p1", "2026-02-02", [(CITY_ACCOUNT, "-8.25")])
        add_posting(self.store, "p2", "2026-02-03", [(CITY_ACCOUNT, "8.25")])  # a debit, not a credit
        add_posting(self.store, "p3", "2026-02-04", [("other-account", "-99.00")])
        summary = sales_tax_report.period_summary(self.store, "2026-02-01", "2026-02-28")
        city = summary["rows"][0]
        self.assertEqual((city["posted_to_account"], city["difference"]), (D("8.25"), D("0.00")))

    def test_rate_with_postings_only_and_negative_difference(self):
        add_posting(self.store, "p1", "2026-04-05", [(COUNTY_ACCOUNT, "-5.00")])
        summary = sales_tax_report.period_summary(self.store, "2026-04-01", "2026-04-30")
        self.assertEqual(len(summary["rows"]), 1)
        row = summary["rows"][0]
        self.assertEqual((row["rate_id"], row["invoice_count"], row["tax_collected"]), (self.county["rate_id"], 0, D("0.00")))
        self.assertEqual((row["posted_to_account"], row["difference"]), (D("5.00"), D("-5.00")))
        self.assertEqual(summary["totals"]["difference"], D("-5.00"))

    def test_unknown_or_missing_groups_give_empty_or_damaged_errors(self):
        empty_path = Path(self.folder.name) / "empty.aera"
        CompanyStore.create(empty_path, {"company_id": str(uuid4()), "name": "Empty"}, b"bytes")
        summary = sales_tax_report.period_summary(CompanyStore(empty_path), "2026-01-01", "2026-12-31")
        self.assertEqual(summary["rows"], [])
        self.assertEqual(summary["totals"], {"taxable_sales": D("0.00"), "tax_collected": D("0.00"),
                                             "posted_to_account": D("0.00"), "difference": D("0.00")})
        update_group(self.store, "sales_tax", dict, lambda _old: ({"rates": [{"bad": 1}], "exemptions": []}, None))
        with self.assertRaises(SalesTaxReportError) as raised:
            sales_tax_report.period_summary(self.store, "2026-01-01", "2026-12-31")
        self.assertIn("could not read saved data", str(raised.exception))

    def test_csv_text(self):
        self._invoice("100.00", "2026-02-01", self.city["rate_id"])
        summary = sales_tax_report.period_summary(self.store, "2026-02-01", "2026-02-28")
        text = sales_tax_report.rows_csv(summary["rows"])
        self.assertEqual(text, "Rate,Percent,Invoice count,Taxable sales,Tax collected,Posted to account,Difference\n"
                               "Synthetic City,8.25,1,100.00,8.25,0.00,8.25\n")
        self.assertEqual(sales_tax_report.rows_csv([]),
                         "Rate,Percent,Invoice count,Taxable sales,Tax collected,Posted to account,Difference\n")

    def test_report_is_read_only(self):
        self._invoice("100.00", "2026-02-01", self.city["rate_id"])
        before = self.path.read_bytes()
        summary = sales_tax_report.period_summary(self.store, "2026-02-01", "2026-02-28")
        sales_tax_report.rows_csv(summary["rows"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(encode_records(load_state(self.store)), encode_records(load_state(self.store)))


if __name__ == "__main__":
    unittest.main()
