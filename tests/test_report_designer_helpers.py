"""Report designer dated columns, filters, drill metadata and verified snapshots."""
import tempfile
import unittest
from pathlib import Path

from aera import report_designer as rd
from aera.company_records import load_state
from aera.storage import CompanyStore
from aera.ui import services

INCOME = "b" * 32


class DesignerHelperTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.ws = services.load_demo(self.folder.name)
        self.store = CompanyStore(self.ws.path)
        self.pnl_day = services.run_report(self.ws, "profit_and_loss", "2026-03-01", "2026-03-01")
        self.pnl_year = services.run_report(self.ws, "profit_and_loss", "2026-01-01", "2026-12-31")
        self.tb = services.run_report(self.ws, "trial_balance", "2026-01-01", "2026-12-31")
        self.design = rd.save_design(
            self.store, "Income by date", "profit_and_loss", ["DEMO income (synthetic)"],
            [("Double", "DEMO_income__synthetic * 2")])

    def test_dated_columns_align_rows_and_carry_validated_filters(self):
        dated = rd.dated_columns(self.design, [("Mar 1", self.pnl_day), ("Year", self.pnl_year)],
                                 filters={"customer": "Acme"})
        self.assertTrue(dated.exportable)
        self.assertEqual(dated.filters, {"customer": "Acme"})
        self.assertEqual(dated.table(), (
            ("Line", "Mar 1", "Year"),
            ("DEMO income (synthetic)", "125.25", "165.25"),
            ("Double", "250.50", "330.50")))
        mapping = rd.dated_columns(self.design, {"Mar 1": self.pnl_day, "Year": self.pnl_year})
        self.assertEqual(mapping.table(), dated.table())

    def test_dated_columns_validate_labels_reports_and_filters(self):
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [])
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [("A", self.pnl_day), ("A", self.pnl_year)])
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [("", self.pnl_day)])
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [("A\nB", self.pnl_day)])
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [("Trial balance", self.tb)])
        with self.assertRaises(rd.DesignerError):
            rd.dated_columns(self.design, [("A", None)])
        self.assertEqual(rd.parse_filters(None), {})
        for bad in ({"mystery": "x"}, {"customer": ""}, {"customer": "a\nb"}, "customer=x"):
            with self.subTest(bad=bad):
                with self.assertRaises(rd.DesignerError):
                    rd.parse_filters(bad)

    def test_drill_metadata_names_ledger_accounts_only_for_account_rows(self):
        metadata = rd.drill_metadata(self.design, self.pnl_year)
        self.assertEqual([m["kind"] for m in metadata], ["header", "account", "formula"])
        self.assertIsNone(metadata[0]["account"])
        self.assertEqual(metadata[1]["account"], INCOME)
        self.assertEqual(metadata[1]["accounts"], (INCOME,))
        self.assertIsNone(metadata[2]["account"])
        self.assertEqual(metadata[2]["accounts"], ())
        result = rd.run_design(self.design, self.pnl_year)
        self.assertEqual(result.drill_accounts, (None, INCOME, None))
        self.assertEqual(result.drill_targets, (None, (INCOME,), None))

    def test_snapshot_from_design_requires_saved_design_and_valid_metadata(self):
        unsaved = rd.validate(rd.Design("Unsaved", "profit_and_loss", ("DEMO income (synthetic)",)))
        with self.assertRaises(rd.DesignerError) as raised:
            rd.snapshot_from_design(unsaved, self.pnl_year, 1)
        self.assertIn("Save the report design", str(raised.exception))
        with self.assertRaises(rd.DesignerError):
            rd.snapshot_from_design(self.design, self.pnl_year, 1, basis="made-up")
        with self.assertRaises(rd.DesignerError):
            rd.snapshot_from_design(self.design, self.pnl_year, -1)
        with self.assertRaises(rd.DesignerError):
            rd.snapshot_from_design(self.design, self.tb, 1)

    def test_design_and_dated_snapshots_verify_and_persist_without_duplicates(self):
        snapshot = rd.snapshot_from_design(
            self.design, self.pnl_year, 9, basis="accrual", company_id="company-x",
            period="2026", notes=("Synthetic designer note",))
        self.assertTrue(snapshot.verify())
        self.assertEqual(snapshot.definition_id, self.design.definition_id)
        self.assertEqual(snapshot.definition_version, self.design.version)
        self.assertEqual(snapshot.definition_hash, self.design.content_hash())
        self.assertEqual(snapshot.rows, (("DEMO income (synthetic)", "165.25"),
                                         ("Double", "330.50")))
        self.assertEqual((snapshot.source_revision, snapshot.company_id, snapshot.period,
                          snapshot.basis, snapshot.notes),
                         (9, "company-x", "2026", "accrual", ("Synthetic designer note",)))
        saved = rd.save_design_snapshot(
            self.store, self.design, self.pnl_year, 9, company_id="company-x", period="2026",
            notes=("Synthetic designer note",))
        from aera.records_store import decode_records
        reopened = CompanyStore(self.ws.path)
        first = load_state(reopened)["snapshots"]
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].snapshot_hash, saved.snapshot_hash)
        self.assertTrue(first[0].verify())
        rd.save_design_snapshot(self.store, self.design, self.pnl_year, 9, company_id="company-x",
                                period="2026", notes=("Synthetic designer note",))
        self.assertEqual(len(load_state(CompanyStore(self.ws.path))["snapshots"]), 1)
        dated = rd.dated_columns(self.design, [("Mar 1", self.pnl_day), ("Year", self.pnl_year)],
                                 filters={"customer": "Acme"})
        dated_snapshot = rd.snapshot_from_columns(
            self.design, dated, 9, company_id="company-x", period="2026", notes=("Two columns",))
        self.assertTrue(dated_snapshot.verify())
        self.assertEqual(dated_snapshot.basis, "accrual")
        self.assertEqual(dated_snapshot.rows, dated.table()[1:])
        self.assertEqual(dated.filters, {"customer": "Acme"})


if __name__ == "__main__":
    unittest.main()
