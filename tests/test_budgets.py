import unittest
from types import MappingProxyType
from datetime import date
from types import MappingProxyType

from aera.budgets import BudgetBook, BudgetError, BudgetVersion


class BudgetTests(unittest.TestCase):
    def test_budget_calculation_outputs_are_immutable(self):
        book = BudgetBook()
        book.save("2026", date(2026, 1, 1), date(2026, 12, 31),
                  {"sales": "100.00"}, "source-1")
        result = book.variance("2026", {"sales": "125.00"})
        self.assertIsInstance(result, MappingProxyType)
        with self.assertRaises(TypeError):
            result["accounts"]["sales"]["actual"] = "tampered"

    def test_direct_budget_version_freezes_amounts(self):
        amounts = {"sales": "100.00"}
        version = BudgetVersion("2026", 1, date(2026, 1, 1), date(2026, 12, 31), amounts, "source")
        amounts["sales"] = "0"
        self.assertEqual(version.amounts["sales"], "100.00")
        with self.assertRaises(TypeError):
            version.amounts["sales"] = "0"
    def test_versions_are_immutable_and_variance_is_exact(self):
        book = BudgetBook()
        first = book.save("2026", date(2026, 1, 1), date(2026, 12, 31),
                          {"sales": "100.00"}, "budget-source-1")
        second = book.save("2026", date(2026, 1, 1), date(2026, 12, 31),
                           {"sales": "120.00"}, "budget-source-2")
        self.assertEqual(first.version, 1)
        self.assertEqual(second.version, 2)
        result = book.variance("2026", {"sales": "130.25"})
        self.assertEqual(result["version"], 2)
        self.assertEqual(result["accounts"]["sales"]["variance"], "10.25")
        self.assertEqual(tuple(version.version for version in book.versions(" 2026 ")), (1, 2))
        self.assertEqual(book.budgets, (second,))
        comparison = book.compare_versions("2026", 1, 2)
        self.assertEqual(comparison["accounts"]["sales"]["change"], "20.00")
        self.assertIsInstance(second.amounts, MappingProxyType)
        with self.assertRaises(TypeError):
            second.amounts["sales"] = "0"

    def test_invalid_budget_fails_closed(self):
        with self.assertRaises(BudgetError):
            BudgetBook().save("2026", date(2026, 1, 1), date(2025, 1, 1), {"sales": "1"}, "source")

    def test_forecast_projects_actuals_through_remaining_period(self):
        book = BudgetBook()
        book.save("2026", date(2026, 1, 1), date(2026, 1, 10), {"sales": "100.00"}, "source")
        forecast = book.forecast("2026", date(2026, 1, 5), {"sales": "50.00", "fees": "5.00"})
        self.assertEqual(forecast["accounts"]["sales"]["projected"], "100.00")
        self.assertEqual(forecast["accounts"]["fees"]["projected"], "10.00")

    def test_forecast_date_must_be_inside_budget_period(self):
        book = BudgetBook()
        book.save("2026", date(2026, 1, 1), date(2026, 1, 10), {"sales": "100.00"}, "source")
        with self.assertRaises(BudgetError):
            book.forecast("2026", date(2026, 1, 11), {"sales": "100.00"})

    def test_budget_rejects_source_reuse_and_account_collisions(self):
        book = BudgetBook()
        book.save("2026", date(2026, 1, 1), date(2026, 12, 31),
                  {"sales": "100.00"}, "source-1")
        with self.assertRaises(BudgetError):
            book.save("2027", date(2027, 1, 1), date(2027, 12, 31),
                      {"sales": "100.00"}, "source-1")
        with self.assertRaises(BudgetError):
            book.save("2027", date(2027, 1, 1), date(2027, 12, 31),
                      {" sales ": "100.00", "sales": "120.00"}, "source-2")

    def test_malformed_budget_ids_fail_with_domain_errors(self):
        book = BudgetBook()
        with self.assertRaises(BudgetError):
            book.latest(None)
        with self.assertRaises(BudgetError):
            book.versions([])
        with self.assertRaises(BudgetError):
            book.variance(" ", {})
        with self.assertRaises(BudgetError):
            book.forecast(None, date(2026, 1, 1), {})

    def test_actual_accounts_are_normalized_and_collisions_rejected(self):
        book = BudgetBook()
        book.save("2026", date(2026, 1, 1), date(2026, 12, 31), {"sales": "100"}, "source")
        result = book.variance("2026", {" sales ": "110"})
        self.assertEqual(result["accounts"]["sales"]["actual"], "110")
        with self.assertRaises(BudgetError):
            book.variance("2026", {"sales": "110", " sales ": "120"})

    def test_budget_batch_is_atomic(self):
        book = BudgetBook()
        with self.assertRaises(BudgetError):
            book.save_batch((
                {"budget_id": "2026", "period_start": date(2026, 1, 1),
                 "period_end": date(2026, 12, 31), "amounts": {"sales": "100"},
                 "source_id": "source-1"},
                {"budget_id": "2027", "period_start": date(2027, 1, 1),
                 "period_end": date(2027, 12, 31), "amounts": {"sales": "bad"},
                 "source_id": "source-2"},
            ))
        with self.assertRaises(BudgetError):
            book.latest("2026")

    def test_budget_batch_returns_saved_versions(self):
        book = BudgetBook()
        versions = book.save_batch((
            {"budget_id": "2026", "period_start": date(2026, 1, 1),
             "period_end": date(2026, 12, 31), "amounts": {"sales": "100"},
             "source_id": "source-1"},))
        self.assertEqual(versions[0].version, 1)


if __name__ == "__main__":
    unittest.main()
