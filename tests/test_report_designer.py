"""Report designer: columns, filters, sorting and subtotals of a saved transaction detail report. Synthetic data."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path

from aera.ui import entry_service, report_designer as rd, services
from tests.test_chart_accounts_controlled import ControlledLedgerEngine


class ReportDesignerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.ws = services.create_company(self.folder / "D.aera", "D", ControlledLedgerEngine())
        rows = entry_service.accounts(self.ws)
        self.bank = {n: i for i, n, _k in rows}["Operating bank"]
        self.expense = next(i for i, _n, k in rows if k == "EXPENSE")
        self.income = next(i for i, _n, k in rows if k == "INCOME")
        self.names = {i: n for i, n, _k in rows}
        for day, text, account, amount in (("2026-03-01", "Lumber [Job: Kitchen]", self.expense, "-300.00"),
                                           ("2026-03-05", "Paint", self.expense, "-40.00"),
                                           ("2026-03-09", "Sale [Job: Kitchen]", self.income, "1000.00"),
                                           ("2026-04-02", "Fuel", self.expense, "-25.00")):
            entry_service.post_command(self.ws, entry_service.new_register_command(
                self.ws, self.bank, account, day, text, D(amount), None))

    def test_a_saved_design_filters_sorts_and_subtotals(self):
        design = rd.save(self.ws, {"name": "Kitchen costs", "columns": ["date", "description", "tag:job", "amount"],
                                   "accounts": [self.expense], "minimum": "30", "sort": "amount", "descending": True,
                                   "subtotal": "tag:job"})
        self.assertIn(("design:Kitchen costs", "Kitchen costs"), services.report_choices(self.ws))
        result = services.run_report(self.ws, "design:Kitchen costs", "2026-01-01", "2026-12-31")
        # Expense lines of at least 30 (Fuel 25 is left out): Lumber 300 (Kitchen), Paint 40 (no job).
        # Grouped by job: "(none)" first, then Kitchen; the grand total is 340.00.
        self.assertEqual([list(r) for r in result.rows], [
            ["Date", "Description", "Job", "Amount"],
            ["2026-03-05", "Paint", "", "40.00"], ["Total (none)", "", "", "40.00"],
            ["2026-03-01", "Lumber [Job: Kitchen]", "Kitchen", "300.00"], ["Total Kitchen", "", "", "300.00"],
            ["Total", "", "", "340.00"]])
        self.assertEqual(design["name"], "Kitchen costs")

    def test_debit_and_credit_columns_and_a_text_filter(self):
        result = rd.run(self.ws, {"name": "Kitchen", "columns": ["account", "debit", "credit"], "contains": "kitchen"},
                        "2026-01-01", "2026-12-31")
        # Lumber: expense debit 300, bank credit 300. Sale: bank debit 1,000, income credit 1,000.
        self.assertEqual(result.rows[-1], ["Total", "1300.00", "1300.00"])
        self.assertEqual(len(result.rows), 6)
        self.assertEqual(result.amount_columns, 2)

    def test_refusals(self):
        for design, words in (({"name": "", "columns": ["date"]}, "name"), ({"name": "A", "columns": []}, "at least one"),
                              ({"name": "A", "columns": ["nope"]}, "Unknown column"),
                              ({"name": "A", "columns": ["date"], "accounts": ["x"]}, "not in this company"),
                              ({"name": "A", "columns": ["date"], "minimum": "5", "maximum": "1"}, "more than"),
                              ({"name": "A", "columns": ["date"], "sort": "colour"}, "Sort by")):
            with self.assertRaisesRegex(rd.DesignError, words):
                rd.clean(self.ws, design)
        self.assertEqual(rd.run(self.ws, {"name": "A", "columns": ["date"], "contains": "zzz"}, "2026-01-01",
                                "2026-12-31").state, "no data")

    def test_the_desktop_dialog_saves_and_the_report_runs(self):
        from PySide6.QtWidgets import QApplication
        from aera.ui.report_design_dialog import ReportDesignDialog
        QApplication.instance() or QApplication([])
        dialog = ReportDesignDialog(self.ws)
        dialog.name.setText("All lines")
        dialog.save()
        self.assertEqual(dialog.saved["columns"], ["date", "description", "account", "amount"])
        rows = services.run_report(self.ws, "design:All lines", "2026-01-01", "2026-12-31").rows
        self.assertEqual(rows[-1], ["Total", "", "", "0.00"])  # every entry balances

    def test_the_web_screen_runs_and_saves_by_names(self):
        from aera.web_screens import SCREENS
        screen = SCREENS["reportdesign"]
        values = {"name": "Fuel", "columns": "Date, Account, Amount", "accounts": self.names[self.expense],
                  "contains": "fuel", "start": "2026-01-01", "end": "2026-12-31", "sort": "date"}
        result = screen.run(self.ws, "run", values, {}, "admin")
        self.assertEqual(list(result["results"]["rows"][0]), ["2026-04-02", self.names[self.expense], "25.00"])
        self.assertIn("is now in the Reports list", screen.run(self.ws, "save", values, {}, "admin")["message"])
        with self.assertRaisesRegex(rd.DesignError, "no column called Colour"):
            screen.run(self.ws, "run", dict(values, columns="Colour"), {}, "admin")


if __name__ == "__main__":
    unittest.main()
