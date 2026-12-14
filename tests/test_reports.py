from datetime import date
from fractions import Fraction
import unittest

from aera.ledger import LedgerError, LedgerView, money, parse_money
from aera.reports import balance_sheet, profit_and_loss
from aera.templates import TEMPLATES
from ledger_fixture import Book

START, END = date(2026, 1, 1), date(2026, 12, 31)


def sample(template="sole_proprietorship"):
    book = Book(template)
    contribution = next(a.code for a in TEMPLATES[template] if a.role == "owner_contribution")
    book.post("2026-01-02", "Owner start-up money", ("1010", 5_000_000), (contribution, -5_000_000))
    book.post("2026-02-01", "Sales", ("1010", 1_200_000), ("4100", -1_200_000))
    book.post("2026-02-05", "Rent", ("6100", 300_000), ("1010", -300_000))
    book.post("2026-03-01", "Roof patch", ("6300", 50_000), ("1010", -50_000))
    book.post("2026-04-15", "Federal estimated tax", ("6900", 200_000), ("1010", -200_000))
    book.post("2026-12-31", "Book depreciation", ("6400", 100_000), ("1590", -100_000))
    book.post("2026-06-01", "Truck", ("1530", 3_000_000), ("1010", -3_000_000))
    return book


class LedgerTests(unittest.TestCase):
    def test_roles_come_from_the_chart(self):
        view = sample().view()
        self.assertEqual(len(view.with_role("land")), 1)
        self.assertEqual(view.accounts[next(iter(view.role_ids("owner_distribution")))].name, "Owner's draw")

    def test_roles_need_code_type_and_name_to_match(self):
        book = sample()
        for account in book.accounts:
            if account["code"] == "6400":
                account["name"] = "Landscaping"
        view = book.view()
        self.assertEqual(view.with_role("depreciation_expense"), [])
        override = {book.by_code["6400"]: ["depreciation_expense"]}
        view = LedgerView.from_native(book.details(), template=book.template, role_overrides=override)
        self.assertEqual(len(view.with_role("depreciation_expense")), 1)

    def test_money_is_exact(self):
        self.assertEqual(money(Fraction(12525, 100)), "125.25")
        self.assertEqual(parse_money("10.10"), Fraction(1010, 100))
        with self.assertRaises(LedgerError):
            money(Fraction(1, 3))
        with self.assertRaises(ValueError):
            parse_money(1.5)

    def test_unbalanced_native_data_is_refused(self):
        book = sample()
        book.transactions[0]["splits"][0]["value"]["num"] += 1
        with self.assertRaises(LedgerError):
            book.view()


class ReportTests(unittest.TestCase):
    def test_management_pl_counts_federal_tax_as_expense(self):
        report = profit_and_loss(sample().view(), START, END)
        totals = report.totals
        self.assertEqual(money(totals["income"]), "12000.00")
        self.assertEqual(money(totals["expenses"]), "6500.00")
        self.assertEqual(money(totals["net_income"]), "5500.00")
        self.assertEqual(report.adjustments, [])

    def test_tax_pl_moves_federal_tax_to_equity_for_pass_through(self):
        report = profit_and_loss(sample().view(), START, END, basis="tax",
                                 entity_type="sole_proprietorship", tax_depreciation="2500.00")
        self.assertEqual(money(report.totals["expenses"]), "6000.00")  # 3000+500+2500
        self.assertEqual(money(report.totals["net_income"]), "6000.00")
        codes = {a.code for a in report.adjustments}
        self.assertEqual(codes, {"federal_tax.to_equity", "depreciation.tax_schedule"})
        labels = [line.label for line in report.sections["expenses"]]
        self.assertNotIn("Expenses:Federal income tax", labels)
        self.assertEqual(report.issues, [])

    def test_tax_pl_for_c_corporation_shows_nondeductible_tax(self):
        report = profit_and_loss(sample("c_corporation").view(), START, END, basis="tax",
                                 entity_type="c_corporation", tax_depreciation="1000.00")
        self.assertEqual(money(report.totals["taxable_income"]), "7500.00")
        self.assertEqual(money(report.totals["nondeductible"]), "2000.00")
        self.assertEqual(money(report.totals["net_income"]), "5500.00")

    def test_missing_tax_depreciation_is_reported_not_invented(self):
        report = profit_and_loss(sample().view(), START, END, basis="tax", entity_type="sole_proprietorship")
        self.assertEqual(len(report.issues), 1)
        self.assertTrue(report.issues[0].startswith("tax_depreciation.missing"))

    def test_lines_keep_native_split_identities(self):
        view = sample().view()
        report = profit_and_loss(view, START, END)
        for line in report.sections["expenses"]:
            for split_id in line.split_ids:
                self.assertIsNotNone(view.split(split_id))

    def test_balance_sheet_balances_on_both_bases(self):
        view = sample().view()
        management = balance_sheet(view, END)
        self.assertEqual(management.totals["assets"], management.totals["liabilities_and_equity"])
        self.assertEqual(money(management.totals["assets"]), "55500.00")
        tax = balance_sheet(view, END, basis="tax", entity_type="sole_proprietorship",
                            tax_accumulated_depreciation="2500.00")
        self.assertEqual(tax.totals["assets"], tax.totals["liabilities_and_equity"])
        self.assertEqual(money(tax.totals["assets"]), "54000.00")
        labels = [line.label for line in tax.sections["equity"]]
        self.assertTrue(any(label.startswith("Federal income tax paid for owners (Owner's draw)")
                            for label in labels))
        self.assertIn("federal_tax.to_equity", {a.code for a in tax.adjustments})

    def test_business_without_tax_type_keeps_federal_tax_and_says_so(self):
        book = sample("business")
        report = profit_and_loss(book.view(), date(2026, 1, 1), date(2026, 12, 31), basis="tax",
                                 entity_type="business", tax_depreciation="1000.00")
        self.assertTrue(any(i.startswith("tax_type.missing") for i in report.issues))
        self.assertFalse(any(a.code.startswith("federal_tax") for a in report.adjustments))
        sheet = balance_sheet(book.view(), date(2026, 12, 31), basis="tax", entity_type="business")
        self.assertTrue(any(i.startswith("tax_type.missing") for i in sheet.issues))

    def test_tax_figures_must_be_whole_cents_on_the_tax_basis(self):
        view = sample().view()
        for basis, figure in (("tax", "-5000"), ("tax", "12.345"), ("management", "100.00")):
            with self.subTest(basis=basis, figure=figure), self.assertRaises(ValueError):
                balance_sheet(view, date(2026, 12, 31), basis=basis, entity_type="sole_proprietorship",
                              tax_accumulated_depreciation=figure)

    def test_bad_inputs(self):
        view = sample().view()
        with self.assertRaises(ValueError):
            profit_and_loss(view, END, START)
        with self.assertRaises(ValueError):
            profit_and_loss(view, START, END, basis="cash")
        with self.assertRaises(ValueError):
            profit_and_loss(view, START, END, basis="tax", tax_depreciation=12.5)

    def test_report_serializes(self):
        data = profit_and_loss(sample().view(), START, END, basis="tax", entity_type="partnership",
                               tax_depreciation="1000.00").as_dict()
        self.assertEqual(data["basis"], "tax")
        self.assertIsInstance(data["totals"]["net_income"], str)


if __name__ == "__main__":
    unittest.main()
