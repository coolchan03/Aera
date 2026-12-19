"""Forecast report from saved documents: monthly history and mean of past months."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch

from aera import party_book
from aera.company import CompanyService
from aera.company_records import load_state
from aera.forecast_report import (ForecastReportError, forecast, forecast_csv, monthly_history)
from aera.records_store import encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine


class ForecastReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Forecast")
        self.store = CompanyStore(self.path)
        self.customer = party_book.save_party(self.store, {"kind": "customer", "name": "Synthetic customer"})
        self.vendor = party_book.save_party(self.store, {"kind": "vendor", "name": "Synthetic vendor"})

    def _invoice(self, amount, day):
        return party_book.create_document(self.store, "AR", self.customer["id"], amount, day)

    def _bill(self, amount, day):
        return party_book.create_document(self.store, "AP", self.vendor["id"], amount, day)

    def test_monthly_history_buckets_and_empty_months(self):
        self._invoice("100.00", "2026-01-10")
        self._invoice("50.00", "2026-01-20")
        self._invoice("80.00", "2026-03-05")
        self._invoice("999.00", "2025-12-31")  # outside window
        self._bill("400.00", "2026-02-01")  # AP, not AR
        rows = monthly_history(self.store, "AR", 3, "2026-03-15")
        self.assertEqual([r["month"] for r in rows], ["2026-01", "2026-02", "2026-03"])
        self.assertEqual([r["total"] for r in rows], [D("150.00"), D("0.00"), D("80.00")])
        bills = monthly_history(self.store, "AP", 3, "2026-03-15")
        self.assertEqual([r["total"] for r in bills], [D("0.00"), D("400.00"), D("0.00")])

    def test_history_window_crosses_year_and_as_of_month_included(self):
        self._invoice("10.00", "2025-11-01")
        self._invoice("20.00", "2025-12-01")
        self._invoice("30.00", "2026-01-01")
        rows = monthly_history(self.store, "AR", 3, "2026-01-31")
        self.assertEqual([r["month"] for r in rows], ["2025-11", "2025-12", "2026-01"])
        self.assertEqual([r["total"] for r in rows], [D("10.00"), D("20.00"), D("30.00")])

    def test_forecast_is_mean_with_no_growth(self):
        self._invoice("100.00", "2026-01-05")
        self._invoice("200.00", "2026-02-05")
        result = forecast(self.store, "AR", 3, 2, "2026-03-31")
        # history 100 + 200 + 0 => mean 100.00
        self.assertEqual(result["basis"], "mean of past months")
        self.assertEqual(result["monthly_forecast"], D("100.00"))
        self.assertEqual(result["forecast_total"], D("200.00"))
        self.assertEqual([r["month"] for r in result["forecast_rows"]], ["2026-04", "2026-05"])
        self.assertEqual([r["amount"] for r in result["forecast_rows"]], [D("100.00"), D("100.00")])
        self.assertEqual(result["horizon"], 2)
        self.assertTrue(result["limits"])

    def test_forecast_rounds_mean_half_up(self):
        self._invoice("100.00", "2026-01-05")
        self._invoice("100.00", "2026-02-05")
        result = forecast(self.store, "AR", 3, 1, "2026-03-31")
        self.assertEqual(result["monthly_forecast"], D("66.67"))

    def test_no_documents_gives_zero_forecast(self):
        result = forecast(self.store, "AP", 2, 3, "2026-03-31")
        self.assertEqual(result["monthly_forecast"], D("0.00"))
        self.assertEqual(result["forecast_total"], D("0.00"))
        self.assertEqual([r["month"] for r in result["forecast_rows"]], ["2026-04", "2026-05", "2026-06"])

    def test_refusals(self):
        for args in (("XX", 3, 1, "2026-03-31"), ("AR", 0, 1, "2026-03-31"), ("AR", 61, 1, "2026-03-31"),
                     ("AR", 3, 0, "2026-03-31"), ("AR", 3, 61, "2026-03-31"), ("AR", 3, 1, "03/31/2026"),
                     ("AR", "abc", 1, "2026-03-31"), ("AR", True, 1, "2026-03-31")):
            with self.assertRaises(ForecastReportError, msg=args):
                forecast(self.store, *args)

    def test_damaged_saved_data_is_refused(self):
        for documents in ([{"kind": "AR", "posted_on": "bad", "total": "1.00"}],
                          [{"kind": "AR", "posted_on": "2026-01-05", "total": "abc"}],
                          "not-a-list"):
            fake = {"receivables": {"documents": documents}}
            with patch("aera.forecast_report.load_state", return_value=fake):
                with self.assertRaises(ForecastReportError):
                    monthly_history(self.store, "AR", 3, "2026-03-31")

    def test_csv_and_read_only(self):
        self._invoice("120.00", "2026-01-15")
        before = self.store.load_records()
        result = forecast(self.store, "AR", 1, 1, "2026-01-31")
        self.assertEqual(self.store.load_records(), before)
        text = forecast_csv(result)
        self.assertEqual(text.splitlines()[0], "Section,Month,Amount")
        self.assertIn("History,2026-01,120.00", text.splitlines())
        self.assertIn("Forecast,2026-02,120.00", text.splitlines())


if __name__ == "__main__":
    unittest.main()
