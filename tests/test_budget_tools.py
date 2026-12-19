"""Budget CSV export and version comparison (pure, synthetic)."""
import unittest
from decimal import Decimal as D

from aera.budget_tools import BudgetToolsError, budget_csv, compare_versions, resolve_version
from aera.budgets import BudgetBook


def make_book():
    book, _ = BudgetBook().save("Operating", {("Income", "2026-01"): D("1000.00"),
                                              ("Income", "2026-02"): D("1200.5"),
                                              ("Rent", "2026-01"): D("400.00")}, "synthetic")
    revised = {("Income", "2026-01"): D("1000.00"), ("Rent", "2026-01"): D("450.00"),
               ("Travel", "2026-02"): D("75.00")}
    book, _ = book.save("Operating", revised, "synthetic", reason="plan change")
    return book


class ResolveVersionTests(unittest.TestCase):
    def test_latest_and_named_versions(self):
        book = make_book()
        self.assertEqual(resolve_version(book, "Operating").version, 2)
        self.assertEqual(resolve_version(book, "Operating", 1).version, 1)
        self.assertEqual(resolve_version(book, "Operating", "2").version, 2)

    def test_refusals(self):
        book = make_book()
        for args in ((BudgetBook(), "Operating", None), (book, "", None), (book, "Missing", None),
                     (book, "Operating", 3), (book, "Operating", "x"), (book, "Operating", 0),
                     (book, "Operating", True), (book, "Operating", None) if False else (None, "Operating", None)):
            with self.subTest(args=args), self.assertRaises(BudgetToolsError):
                resolve_version(*args)

    def test_unknown_version_message(self):
        with self.assertRaises(BudgetToolsError) as ctx:
            resolve_version(make_book(), "Operating", 9)
        self.assertIn("Operating", str(ctx.exception))


class BudgetCsvTests(unittest.TestCase):
    def test_header_rows_and_sorting(self):
        text = budget_csv(make_book(), "Operating", 1)
        lines = text.split("\n")
        self.assertEqual(lines[0], "Account,Period,Amount")
        self.assertEqual(lines[1:], ["Income,2026-01,1000.00", "Income,2026-02,1200.50", "Rent,2026-01,400.00", ""])

    def test_latest_version_default_and_rounding(self):
        book = make_book()
        book, _ = book.save("Operating", {("Income", "2026-01"): D("1.005")}, "synthetic", reason="tiny")
        text = budget_csv(book, "Operating")
        self.assertIn("Income,2026-01,1.01", text)

    def test_empty_or_unknown_refused(self):
        with self.assertRaises(BudgetToolsError):
            budget_csv(BudgetBook(), "Operating")
        with self.assertRaises(BudgetToolsError):
            budget_csv(make_book(), "Nope")


class CompareVersionsTests(unittest.TestCase):
    def test_union_rows_and_totals(self):
        result = compare_versions(make_book(), "Operating", 1, 2)
        self.assertEqual((result["name"], result["version_a"], result["version_b"]), ("Operating", 1, 2))
        rows = {(r["account"], r["period"]): r for r in result["rows"]}
        self.assertEqual(set(rows), {("Income", "2026-01"), ("Income", "2026-02"), ("Rent", "2026-01"),
                                     ("Travel", "2026-02")})
        self.assertEqual(rows[("Income", "2026-01")]["difference"], D("0.00"))
        self.assertEqual(rows[("Income", "2026-02")]["amount_b"], D("0.00"))
        self.assertEqual(rows[("Income", "2026-02")]["difference"], D("-1200.5"))
        self.assertEqual(rows[("Rent", "2026-01")]["difference"], D("50.00"))
        self.assertEqual(rows[("Travel", "2026-02")]["amount_a"], D("0.00"))
        self.assertEqual(rows[("Travel", "2026-02")]["difference"], D("75.00"))
        self.assertEqual(result["total_a"], D("2600.50"))
        self.assertEqual(result["total_b"], D("1525.00"))
        self.assertEqual(result["total_difference"], D("-1075.50"))
        self.assertEqual([(r["account"], r["period"]) for r in result["rows"]],
                         [("Income", "2026-01"), ("Income", "2026-02"), ("Rent", "2026-01"), ("Travel", "2026-02")])

    def test_string_versions_and_same_version(self):
        result = compare_versions(make_book(), "Operating", "2", 2)
        self.assertTrue(all(r["difference"] == 0 for r in result["rows"]))
        self.assertEqual(result["total_difference"], D("0"))

    def test_unknown_version_refused(self):
        with self.assertRaises(BudgetToolsError):
            compare_versions(make_book(), "Operating", 1, 5)


if __name__ == "__main__":
    unittest.main()
