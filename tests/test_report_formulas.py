"""Calculated rows over report figures, and saved report templates."""
import tempfile
import unittest
from pathlib import Path

from aera.company import CompanyService
from aera.ui import report_templates
from aera.ui.report_view import apply_formulas, build_report, formula_names
from aera.storage import CompanyStore
from tests.test_company import WorkflowOnlyEngine

TYPES = {"b": "BANK", "s": "INCOME", "r": "EXPENSE"}
NAMES = {"b": "Bank", "s": "Sales", "r": "Office rent"}


def entry(n, day, debit, credit, value):
    return {"command_id": f"c{n}", "posted_on": day, "splits": [(debit, value), (credit, "-" + value)]}


POSTINGS = [entry(1, "2024-03-01", "b", "s", "200.00"), entry(2, "2024-04-01", "r", "b", "50.00"),
            entry(3, "2025-03-01", "r", "b", "10.00")]


def pnl(columns="total", start="2024-01-01", end="2025-12-31"):
    return build_report("profit_and_loss", POSTINGS, start=start, end=end, types=TYPES, names=NAMES,
                        demo=False, columns=columns)


class FormulaRowTests(unittest.TestCase):
    def test_names_come_from_accounts_and_section_totals(self):
        names = formula_names(pnl())
        for name in ("sales", "office_rent", "net_income", "total_income", "total_expense"):
            self.assertIn(name, names)

    def test_a_calculated_row_is_worked_out_for_every_column(self):
        result = apply_formulas(pnl("year"), [("Rent share %", "ratio(office_rent, total_income) * 100")])
        self.assertEqual(result.rows[-1], ("Calculated", "Rent share %", "25.00", "n/a", "30.00"))
        self.assertEqual(result.amount_columns, 3)

    def test_a_single_label_column_report(self):
        report = build_report("cash_flow", POSTINGS, start="2024-01-01", end="2024-12-31", types=TYPES,
                              names=NAMES, demo=False, cash_accounts=("b",))
        result = apply_formulas(report, [("Twice", "net_change_in_cash * 2")])
        self.assertEqual(result.rows[-1], ("Twice", "300.00"))

    def test_a_bad_formula_makes_the_report_unavailable_with_the_reason(self):
        for expression in ("no_such_row + 1", "__import__('os')", "sales +"):
            result = apply_formulas(pnl(), [("Bad", expression)])
            self.assertEqual(result.state, "unavailable", expression)
            self.assertIn("Bad", result.reason)
            self.assertEqual(result.rows, ())

    def test_two_accounts_with_one_name_cannot_be_referenced(self):
        report = build_report("profit_and_loss", POSTINGS, start="2024-01-01", end="2024-12-31",
                              types={"b": "BANK", "s": "INCOME", "r": "EXPENSE"},
                              names={"s": "Same", "r": "Same"}, demo=False)
        self.assertNotIn("same", formula_names(report))


class TemplateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "T.aera"
        CompanyService(WorkflowOnlyEngine()).create(path, name="Synthetic")
        self.store = CompanyStore(path)

    def test_a_saved_template_round_trips_and_resaving_adds_a_version(self):
        report_templates.save(self.store, "Margins", "profit_and_loss", "year", [("A", "1 + 1")])
        report_templates.save(self.store, "Margins", "profit_and_loss", "month", [("A", "2 + 2")])
        saved = report_templates.saved(self.store)
        self.assertEqual([(t.name, t.kind, t.columns, t.formulas, t.version) for t in saved],
                         [("Margins", "profit_and_loss", "month", (("A", "2 + 2"),), 2)])

    def test_a_template_needs_a_name_and_well_formed_formulas(self):
        for name, formulas in (("", [("A", "1")]), ("X", [("A", "1 +")]), ("X", [("A", "1"), ("A", "2")])):
            with self.assertRaises(ValueError):
                report_templates.save(self.store, name, "profit_and_loss", "total", formulas)

    def test_calculated_columns_are_saved_apart_from_rows(self):
        report_templates.save(self.store, "Change", "profit_and_loss", "year", [("A", "1 + 1")], [("C", "c2 - c1")])
        saved = report_templates.saved(self.store)[0]
        self.assertEqual((saved.formulas, saved.column_formulas), ((("A", "1 + 1"),), (("C", "c2 - c1"),)))


if __name__ == "__main__":
    unittest.main()
