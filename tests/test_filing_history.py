"""Saved payroll and sales-tax filing history records (not an official filing)."""
import csv
import io
from pathlib import Path
import tempfile
import unittest

from aera.filing_history import (DISCLAIMER, FilingHistoryError, add_filing, filing_csv,
                                 get_filing, list_filings, totals_by_jurisdiction, update_filing,
                                 validate_filing)
from aera.records_store import encode_records
from aera.storage import CompanyStore

META = {"company_id": "11111111-1111-4111-8111-111111111111", "name": "Synthetic filing company",
        "currency": "USD", "fraction": 100, "template": "business", "fiscal_year_start_month": 1,
        "security": "plaintext-development", "native_engine": {"name": "test-double-only"}}


def record(**changes):
    base = {"filing_id": "F-1", "kind": "payroll_withholding", "jurisdiction": "IL",
            "period_start": "2026-01-01", "period_end": "2026-03-31", "due_on": "2026-04-30",
            "status": "planned", "amount_due": "125.50", "amount_paid": "0",
            "confirmation": "", "source": "", "notes": "Synthetic quarterly record"}
    base.update(changes)
    return base


class FilingHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "filings.aera"
        self.store = CompanyStore.create(self.path, META, b"controlled fixture")

    def test_add_list_get_update_and_duplicate_refusal(self):
        saved = add_filing(self.store, record())
        self.assertEqual(saved["amount_due"], "125.50")
        self.assertEqual(saved["jurisdiction"], "IL")
        self.assertEqual(get_filing(self.store, "F-1"), saved)
        with self.assertRaises(FilingHistoryError) as raised:
            add_filing(self.store, record())
        self.assertIn("already exists", str(raised.exception))
        paid = update_filing(self.store, "F-1", record(
            status="paid", filed_on="2026-04-15", amount_paid="125.50",
            confirmation="ACK-123", source="Agency portal record"))
        self.assertEqual((paid["status"], paid["amount_paid"]), ("paid", "125.50"))
        self.assertEqual(list_filings(self.store), [paid])
        add_filing(self.store, record(filing_id="F-2", kind="sales_tax", jurisdiction="TX",
                                      period_start="2026-01-01", period_end="2026-01-31",
                                      amount_due="80.00"))
        self.assertEqual(len(list_filings(self.store)), 2)
        totals = totals_by_jurisdiction(self.store, year=2026)
        self.assertEqual(totals[("IL", "payroll_withholding")]["amount_due"], "125.50")
        self.assertEqual(totals[("IL", "payroll_withholding")]["amount_paid"], "125.50")
        self.assertEqual(totals[("TX", "sales_tax")]["filing_count"], 1)

    def test_filed_and_paid_need_filed_on_and_evidence(self):
        bad = [
            record(status="filed"),
            record(status="filed", filed_on="2026-04-15"),
            record(status="paid", filed_on="2026-04-15", confirmation="ACK", amount_paid="0"),
            record(status="paid", filed_on="2026-04-15", amount_paid="10", confirmation=""),
        ]
        for index, item in enumerate(bad):
            with self.subTest(index=index):
                with self.assertRaises(FilingHistoryError):
                    validate_filing(item)
        self.assertEqual(list_filings(self.store), [])

    def test_validation_refuses_bad_fields(self):
        bad = [
            record(kind="property_tax"), record(jurisdiction="Illinois"),
            record(jurisdiction="I1"), record(period_start="2026-04-01", period_end="2026-03-31"),
            record(period_start="bad"), record(amount_due="-1"), record(amount_due="1.005"),
            record(amount_paid="x"), record(status="submitted"), record(due_on="2026-02-30"),
            record(source="x" * 301), record(notes="x" * 501), record(filing_id=" "),
        ]
        for index, item in enumerate(bad):
            with self.subTest(index=index):
                with self.assertRaises(FilingHistoryError):
                    validate_filing(item)
        with self.assertRaises(FilingHistoryError):
            validate_filing([])

    def test_csv_and_disclaimer(self):
        add_filing(self.store, record())
        add_filing(self.store, record(filing_id="F-2", kind="sales_tax", jurisdiction="TX",
                                      period_start="2026-02-01", period_end="2026-02-28",
                                      amount_due="10.00"))
        text = filing_csv(self.store)
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["filing_id"], "F-1")
        self.assertEqual(rows[1]["jurisdiction"], "TX")
        self.assertIn("not file a return", DISCLAIMER)
        self.assertEqual(text, filing_csv(self.store))

    def test_damaged_saved_records_refuse(self):
        self.store.save_records(encode_records({"tax_filings": {"not": "a list"}}))
        with self.assertRaises(FilingHistoryError) as raised:
            list_filings(self.store)
        self.assertIn("unexpected shape", str(raised.exception))
        self.store.save_records(encode_records({"tax_filings": [record(amount_due="-5")]}))
        with self.assertRaises(FilingHistoryError) as raised:
            list_filings(self.store)
        self.assertIn("could not be read", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
