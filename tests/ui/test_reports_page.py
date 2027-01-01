import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from uuid import NAMESPACE_URL, uuid5

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QFileDialog

from aera.company import CompanyService
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore
from aera.ui import services
from aera.ui.demo import DEMO_POSTINGS, DemoEngine
from aera.ui.report_view import NO_TYPES_REASON, build_report, export_report
from aera.ui.reports_page import ReportsPage
from aera.ui.shell import MainWindow

APP = QApplication.instance() or QApplication([])
FULL = ("2026-01-01", "2026-12-31")


def _post_synthetic(path):
    """Post the synthetic demo receipts into a company file through the posting path."""
    company_id = CompanyStore(path).read().metadata["company_id"]
    service = CompanyService(DemoEngine())
    for index, (day, amount, memo) in enumerate(DEMO_POSTINGS, start=1):
        command = PostingCommand(str(uuid5(NAMESPACE_URL, f"reports-test-{index}")), company_id, day, "USD",
                                 memo, (SplitInput(DemoEngine.BANK, amount),
                                        SplitInput(DemoEngine.INCOME, "-" + amount)))
        post_and_record(service, path, command, actor="reports-test")


class ReportFigureTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.demo = services.load_demo(self.folder.name)
        self.real_path = Path(self.folder.name) / "Synthetic Real.aera"
        CompanyService(DemoEngine()).create(self.real_path, name="Synthetic Real")
        _post_synthetic(self.real_path)
        self.real = services.open_company(self.real_path, None)

    def run_demo(self, kind, **kwargs):
        return services.run_report(self.demo, kind, *FULL, **kwargs)

    def test_demo_profit_and_loss_matches_the_postings(self):
        result = self.run_demo("profit_and_loss")
        self.assertEqual(result.state, "ok")
        self.assertIn(["Net income", "", "165.25"], [list(r) for r in result.rows])
        self.assertIn("[DEMO]", result.title)

    def test_demo_trial_balance_lists_each_account(self):
        result = self.run_demo("trial_balance")
        rows = [list(r) for r in result.rows]
        self.assertIn(["DEMO bank (synthetic)", "165.25", ""], rows)
        self.assertIn(["DEMO income (synthetic)", "", "165.25"], rows)
        self.assertEqual(rows[-1], ["Total", "165.25", "165.25"])

    def test_demo_balance_sheet_ties_assets_to_liabilities_and_equity(self):
        result = self.run_demo("balance_sheet")
        rows = [list(r) for r in result.rows]
        self.assertIn(["Total assets", "", "165.25"], rows)
        self.assertIn(["Total liabilities and equity", "", "165.25"], rows)

    def test_demo_general_ledger_runs_for_the_chosen_account(self):
        result = self.run_demo("general_ledger", account=DemoEngine.BANK)
        self.assertEqual(list(result.rows[-1]), ["", "Closing balance", "", "", "165.25"])
        self.assertEqual(len(result.rows), 2 + 2 + 1)  # header, opening, two postings, closing

    def test_general_ledger_without_account_says_to_choose_one(self):
        result = self.run_demo("general_ledger")
        self.assertEqual(result.state, "unavailable")
        self.assertIn("Choose an account", result.reason)
        self.assertEqual(result.rows, ())

    def test_demo_cash_flow_is_operating_receipts(self):
        result = self.run_demo("cash_flow")
        rows = [list(r) for r in result.rows]
        self.assertIn(["Operating", "165.25"], rows)
        self.assertIn(["Closing cash", "165.25"], rows)

    def test_real_company_without_account_types_reports_the_reason(self):
        for kind in ("profit_and_loss", "balance_sheet", "cash_flow"):
            result = services.run_report(self.real, kind, *FULL)
            self.assertEqual(result.state, "unavailable", kind)
            self.assertEqual(result.reason, NO_TYPES_REASON)
            self.assertEqual(result.rows, ())

    def test_real_company_trial_balance_needs_no_types_and_is_not_demo(self):
        result = services.run_report(self.real, "trial_balance", *FULL)
        self.assertEqual(result.state, "ok")
        self.assertNotIn("[DEMO]", result.title)
        self.assertEqual(len(result.rows), 4)  # header, the two synthetic accounts and the total

    def test_empty_company_says_no_data_and_shows_no_figures(self):
        path = Path(self.folder.name) / "Synthetic Empty.aera"
        CompanyService(DemoEngine()).create(path, name="Synthetic Empty")
        for kind in ("profit_and_loss", "trial_balance", "balance_sheet"):
            result = services.run_report(services.open_company(path, None), kind, *FULL)
            self.assertEqual(result.state, "no data", kind)
            self.assertEqual(result.rows, ())

    def test_start_after_end_is_refused(self):
        result = services.run_report(self.demo, "profit_and_loss", "2026-12-31", "2026-01-01")
        self.assertEqual(result.state, "unavailable")

    def test_period_without_activity_is_zero_not_missing(self):
        result = services.run_report(self.demo, "profit_and_loss", "2025-01-01", "2025-12-31")
        self.assertEqual(result.state, "ok")
        self.assertIn(["Net income", "", "0.00"], [list(r) for r in result.rows])

    def test_unknown_report_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            build_report("sales_tax", [], start="2026-01-01", end="2026-12-31", types={}, names={}, demo=False)


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.demo = services.load_demo(self.folder.name)
        self.win = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.win.close)

    def test_each_format_is_produced_from_the_same_rows(self):
        result = services.run_report(self.demo, "trial_balance", *FULL)
        csv_text = export_report(result, "csv")
        self.assertIn("DEMO bank (synthetic),165.25", csv_text)
        self.assertIn("<table>", export_report(result, "html"))
        self.assertTrue(export_report(result, "xlsx").startswith(b"PK"))
        self.assertTrue(export_report(result, "pdf").startswith(b"%PDF"))

    def test_unavailable_report_cannot_be_exported(self):
        result = services.run_report(None, "profit_and_loss", *FULL)
        with self.assertRaises(ValueError):
            export_report(result, "csv")

    def test_page_export_writes_the_file_with_the_right_extension(self):
        self.win.workspace = self.demo
        self.win.open_page("reports")
        page = self.win.tabs.currentWidget()
        self.assertIsInstance(page, ReportsPage)
        target = Path(self.folder.name) / "trial"
        with mock.patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
            page.kind.setCurrentIndex(3)  # Trial Balance
            page.run()
            page.export("csv")
        written = Path(str(target) + ".csv")
        self.assertIn("DEMO bank", written.read_text(encoding="utf-8"))

    def test_page_export_is_disabled_for_unavailable_report(self):
        self.win.open_page("reports")
        page = self.win.tabs.currentWidget()
        page.kind.setCurrentIndex(0)  # Profit and Loss with no company
        page.run()
        self.assertFalse(page.exports["csv"].isEnabled())
        self.assertIn("not available", page.notice.text())

    def test_general_ledger_needs_an_account_choice_on_the_page(self):
        self.win.workspace = self.demo
        self.win.open_page("reports")
        page = self.win.tabs.currentWidget()
        page.kind.setCurrentIndex(2)  # General Ledger
        self.assertTrue(page.account.isEnabled())
        page.run()
        self.assertIn("Choose an account", page.notice.text())


class ComparisonColumnScreenTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.window = MainWindow(Path(self.folder.name) / "config")
        self.addCleanup(self.window.deleteLater)
        self.window.workspace = services.load_demo(self.folder.name)
        self.page = ReportsPage(self.window)
        self.page.start.setDate(self.page.start.date().fromString("2026-01-01", "yyyy-MM-dd"))
        self.page.end.setDate(self.page.end.date().fromString("2026-12-31", "yyyy-MM-dd"))

    def choose(self, kind, columns):
        self.page.kind.setCurrentIndex(self.page.kind.findData(kind))
        self.page.columns.setCurrentIndex(self.page.columns.findData(columns))
        self.page.run()

    def headers(self):
        table = self.page.table
        return [table.horizontalHeaderItem(c).text() for c in range(table.columnCount())]

    def test_quarter_columns_are_shown_with_right_aligned_amounts(self):
        self.choose("profit_and_loss", "quarter")
        self.assertEqual(self.headers(),
                         ["Section", "Account", "Q1 2026", "Q2 2026", "Q3 2026", "Q4 2026", "Total"])
        self.assertTrue(self.page.table.item(0, 6).textAlignment() & int(Qt.AlignRight))
        self.assertFalse(self.page.table.item(0, 1).textAlignment() & int(Qt.AlignRight))

    def test_general_ledger_disables_the_column_choice(self):
        self.page.columns.setCurrentIndex(self.page.columns.findData("year"))
        self.page.kind.setCurrentIndex(self.page.kind.findData("general_ledger"))
        self.assertFalse(self.page.columns.isEnabled())
        self.page.account.setCurrentIndex(1)
        self.page.run()
        self.assertEqual(self.headers(), ["Date", "Description", "Other account", "Amount", "Balance"])


class CalculatedRowScreenTests(ComparisonColumnScreenTests):
    def test_add_save_and_reload_a_calculated_row(self):
        self.choose("profit_and_loss", "total")
        self.page.formula_label.setText("Double")
        self.page.formula_text.setText("net_income * 2")
        self.page.add_formula()
        table = self.page.table
        self.assertEqual(table.item(table.rowCount() - 1, 2).text(), "330.50")
        self.page.template_name.setText("Doubled")
        self.page.save_template()
        self.page.clear_formulas()
        self.assertNotEqual(table.item(table.rowCount() - 1, 1).text(), "Double")
        self.page.templates.setCurrentIndex(self.page.templates.findText("Doubled"))
        self.page.load_template()
        self.assertEqual(table.item(table.rowCount() - 1, 1).text(), "Double")


class CalculatedColumnTests(unittest.TestCase):
    def test_columns_use_the_amount_columns(self):
        from aera.ui.report_view import ReportResult, apply_columns
        result = ReportResult("profit_and_loss", "t", (("Type", "Account", "2025", "2026"),
                                                      ("Income", "Sales", "100.00", "150.00"),
                                                      ("Expense", "Rent", "", "30.00"),
                                                      ("Heading", "", "", "")), amount_columns=2)
        out = apply_columns(result, [("Change", "c2 - c1"), ("Growth", "pct_change(c1, c2)")])
        self.assertEqual(out.amount_columns, 4)
        self.assertEqual(out.rows[0][-2:], ("Change", "Growth"))
        self.assertEqual(out.rows[1][-2:], ("50.00", "50.00"))
        self.assertEqual(out.rows[2][-2:], ("30.00", "n/a"))
        self.assertEqual(out.rows[3][-2:], ("", ""))
        self.assertNotEqual(apply_columns(result, [("Bad", "c3")]).state, "ok")


if __name__ == "__main__":
    unittest.main()
