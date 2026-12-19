"""Fund summary report from saved gifts: rows by fund and restriction, year filter, CSV, read-only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera import nonprofit_store
from aera.company import CompanyService
from aera.company_records import load_state
from aera.fund_report import FundReportError, fund_summary, summary_csv
from aera.records_store import encode_records
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK = DemoEngine.BANK
INCOME = DemoEngine.INCOME


def donor(name="Synthetic Donor", **overrides):
    fields = {"name": name, "address": "1 Synthetic Way", "email": "donor@example.test", "phone": "555-0100"}
    fields.update(overrides)
    return fields


def gift(donor_id, **overrides):
    fields = {"donor_id": donor_id, "date": "2026-03-04", "amount": "125.00", "fund": "General",
              "restriction": "unrestricted", "method": "check", "note": "",
              "deposit_account_id": BANK, "revenue_account_id": INCOME}
    fields.update(overrides)
    return fields


class FundReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "synthetic.aera"
        self.service = CompanyService(DemoEngine())
        self.service.create(self.path, name="Synthetic Fund Report")
        self.store = CompanyStore(self.path)
        self.donor_id = nonprofit_store.save_donor(self.store, donor())["donor_id"]

    def _gift(self, **overrides):
        return nonprofit_store.create_gift(self.store, gift(self.donor_id, **overrides))

    def test_empty_company_gives_zero_totals(self):
        summary = fund_summary(self.store)
        self.assertIsNone(summary["year"])
        self.assertEqual(summary["rows"], [])
        self.assertEqual(summary["totals"]["total"], D("0.00"))
        self.assertEqual(summary["totals"]["gift_count"], 0)
        self.assertEqual(summary["totals"]["unposted_total"], D("0.00"))
        self.assertTrue(summary["limits"])
        self.assertEqual(summary["limits"][0], "Reads saved donation gifts only. Nothing is written to the company file.")

    def test_rows_sorted_with_restriction_breakdown_and_posted_totals(self):
        first = self._gift(fund="General", restriction="unrestricted", amount="12.34", date="2026-01-10")
        nonprofit_store.post_gift(self.store, first["gift_id"], service=self.service)
        self._gift(fund="General", restriction="unrestricted", amount="0.06", date="2026-02-10")
        self._gift(fund="general", restriction="permanently restricted", amount="100.00", date="2026-03-10")
        self._gift(fund="Building", restriction="temporarily restricted", amount="50.00", date="2026-04-10")
        self._gift(fund="Awards", restriction="temporarily restricted", amount="25.00", date="2025-12-31")
        summary = fund_summary(self.store)
        self.assertEqual([row["fund"] for row in summary["rows"]], ["Awards", "Building", "General", "general"])
        general = next(row for row in summary["rows"] if row["fund"] == "General")
        self.assertEqual(general["unrestricted"], D("12.40"))
        self.assertEqual(general["temporarily restricted"], D("0.00"))
        self.assertEqual(general["permanently restricted"], D("0.00"))
        self.assertEqual(general["total"], D("12.40"))
        self.assertEqual(general["gift_count"], 2)
        self.assertEqual(general["posted_count"], 1)
        self.assertEqual(general["posted_total"], D("12.34"))
        awards = next(row for row in summary["rows"] if row["fund"] == "Awards")
        self.assertEqual(awards["temporarily restricted"], D("25.00"))
        building = next(row for row in summary["rows"] if row["fund"] == "Building")
        self.assertEqual((building["temporarily restricted"], building["total"]), (D("50.00"), D("50.00")))
        totals = summary["totals"]
        self.assertEqual(totals["unrestricted"], D("12.40"))
        self.assertEqual(totals["temporarily restricted"], D("75.00"))
        self.assertEqual(totals["permanently restricted"], D("100.00"))
        self.assertEqual(totals["total"], D("187.40"))
        self.assertEqual(totals["gift_count"], 5)
        self.assertEqual(totals["posted_count"], 1)
        self.assertEqual(totals["posted_total"], D("12.34"))
        self.assertEqual(totals["unposted_total"], D("175.06"))

    def test_year_filter_int_and_text_and_all_years(self):
        self._gift(amount="10.00", date="2025-06-01", fund="General")
        self._gift(amount="20.00", date="2026-01-01", fund="General")
        self._gift(amount="30.00", date="2026-12-31", fund="General")
        as_int = fund_summary(self.store, 2026)
        self.assertEqual(as_int["year"], 2026)
        self.assertEqual(as_int["totals"]["total"], D("50.00"))
        self.assertEqual(as_int["totals"]["gift_count"], 2)
        as_text = fund_summary(self.store, " 2025 ")
        self.assertEqual(as_text["year"], 2025)
        self.assertEqual(as_text["totals"]["total"], D("10.00"))
        all_years = fund_summary(self.store, "")
        self.assertIsNone(all_years["year"])
        self.assertEqual(all_years["totals"]["total"], D("60.00"))
        none_year = fund_summary(self.store, 2030)
        self.assertEqual(none_year["rows"], [])
        self.assertEqual(none_year["totals"]["total"], D("0.00"))

    def test_bad_year_refused(self):
        for bad in (True, "26", "abcd", 1899, 2201, "2026.0"):
            with self.assertRaises(FundReportError, msg=bad):
                fund_summary(self.store, bad)

    def test_damaged_saved_data_raises(self):
        self._gift()
        state = load_state(self.store)
        bad = dict(state["nonprofit"]["gifts"][0])
        bad["restriction"] = "unknown"
        self.store.save_records(encode_records({"nonprofit": {"donors": state["nonprofit"]["donors"],
                                                             "gifts": [bad]}}))
        with self.assertRaises(FundReportError):
            fund_summary(self.store)
        bad = dict(state["nonprofit"]["gifts"][0])
        bad["extra"] = "x"
        self.store.save_records(encode_records({"nonprofit": {"donors": state["nonprofit"]["donors"],
                                                             "gifts": [bad]}}))
        with self.assertRaises(FundReportError):
            fund_summary(self.store)

    def test_csv_text(self):
        first = self._gift(fund="General", restriction="unrestricted", amount="12.34")
        nonprofit_store.post_gift(self.store, first["gift_id"], service=self.service)
        self._gift(fund="Building", restriction="temporarily restricted", amount="50.00")
        text = summary_csv(fund_summary(self.store))
        lines = text.split("\n")
        self.assertEqual(lines[0], "Fund,Unrestricted,Temporarily restricted,Permanently restricted,Total,"
                                   "Gifts,Posted gifts,Posted total")
        self.assertEqual(lines[1], "Building,0.00,50.00,0.00,50.00,1,0,0.00")
        self.assertEqual(lines[2], "General,12.34,0.00,0.00,12.34,1,1,12.34")
        self.assertEqual(lines[3], "TOTAL,12.34,50.00,0.00,62.34,2,1,12.34")
        self.assertTrue(text.endswith("\n"))
        self.assertNotIn("\r", text)

    def test_report_is_read_only(self):
        first = self._gift()
        nonprofit_store.post_gift(self.store, first["gift_id"], service=self.service)
        before = load_state(self.store)
        fund_summary(self.store, 2026)
        summary_csv(fund_summary(self.store))
        self.assertEqual(load_state(self.store), before)


if __name__ == "__main__":
    unittest.main()
