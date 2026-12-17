import unittest
from decimal import Decimal as D

from aera.budgets import BudgetBook, BudgetError, variance_report


def lines():
    return {("Income", "2026-01"): D("1000.00"), ("Income", "2026-02"): D("1200.00"),
            ("Rent", "2026-01"): D("400.00"), ("Rent", "2026-02"): D("400.00")}


class BudgetVersionTests(unittest.TestCase):
    def test_first_save_is_version_one_and_lines_are_kept(self):
        book, v = BudgetBook().save("FY2026 operating", lines(), created_by="synthetic")
        self.assertEqual((v.name, v.version), ("FY2026 operating", 1))
        self.assertEqual(book.get("FY2026 operating", 1).lines[("Rent", "2026-01")], D("400.00"))

    def test_a_changed_budget_becomes_a_new_version_and_the_old_one_is_unchanged(self):
        book, v1 = BudgetBook().save("B", lines(), "u")
        revised = {**lines(), ("Rent", "2026-02"): D("450.00")}
        book, v2 = book.save("B", revised, "u", reason="rent increase")
        self.assertEqual((v2.version, v2.reason), (2, "rent increase"))
        self.assertEqual(book.get("B", 1).lines[("Rent", "2026-02")], D("400.00"))
        self.assertEqual(book.latest("B").lines[("Rent", "2026-02")], D("450.00"))

    def test_resaving_identical_lines_does_not_create_a_version(self):
        book, v1 = BudgetBook().save("B", lines(), "u")
        book, again = book.save("B", lines(), "u")
        self.assertEqual(again.version, 1)

    def test_a_revision_requires_a_reason(self):
        book, _ = BudgetBook().save("B", lines(), "u")
        with self.assertRaises(BudgetError):
            book.save("B", {**lines(), ("Rent", "2026-02"): D("1.00")}, "u")

    def test_bad_lines_are_rejected(self):
        for bad in ({("A", "2026-13"): D("1")}, {("A", "2026-01"): 5.0}, {("A", "2026-01"): D("NaN")}, {}):
            with self.subTest(lines=bad), self.assertRaises(BudgetError):
                BudgetBook().save("B", bad, "u")


class VarianceTests(unittest.TestCase):
    def test_variance_is_actual_minus_budget_per_line_with_flags(self):
        _, v = BudgetBook().save("B", lines(), "u")
        actual = {("Income", "2026-01"): D("1100.00"), ("Income", "2026-02"): D("900.00"),
                  ("Rent", "2026-01"): D("400.00")}
        rows = {(r.account, r.period): r for r in variance_report(v, actual)}
        self.assertEqual(rows[("Income", "2026-01")].variance, D("100.00"))
        self.assertEqual(rows[("Income", "2026-02")].variance, D("-300.00"))
        self.assertEqual(rows[("Rent", "2026-01")].variance, D("0.00"))
        self.assertEqual(rows[("Rent", "2026-02")].actual, D("0"))

    def test_actuals_with_no_budget_line_are_reported_as_unbudgeted_not_dropped(self):
        _, v = BudgetBook().save("B", lines(), "u")
        rows = variance_report(v, {("Travel", "2026-01"): D("75.00")})
        extra = [r for r in rows if r.account == "Travel"]
        self.assertEqual((len(extra), extra[0].budget, extra[0].variance), (1, D("0"), D("75.00")))

    def test_variance_percent_is_none_when_the_budget_is_zero(self):
        _, v = BudgetBook().save("B", lines(), "u")
        rows = variance_report(v, {("Travel", "2026-01"): D("75.00")})
        self.assertIsNone([r for r in rows if r.account == "Travel"][0].percent)
        self.assertEqual([r for r in rows if r.account == "Income" and r.period == "2026-01"][0].percent, D("-100.00"))

    def test_report_records_which_budget_version_it_used(self):
        _, v = BudgetBook().save("B", lines(), "u")
        self.assertTrue(all(r.budget_version == 1 for r in variance_report(v, {})))


if __name__ == "__main__":
    unittest.main()
