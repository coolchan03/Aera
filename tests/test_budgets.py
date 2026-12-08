import unittest
from datetime import date
from types import MappingProxyType

from aera.budgets import BudgetBook, BudgetError


class BudgetTests(unittest.TestCase):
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
        self.assertIsInstance(second.amounts, MappingProxyType)
        with self.assertRaises(TypeError):
            second.amounts["sales"] = "0"

    def test_invalid_budget_fails_closed(self):
        with self.assertRaises(BudgetError):
            BudgetBook().save("2026", date(2026, 1, 1), date(2025, 1, 1), {"sales": "1"}, "source")


if __name__ == "__main__":
    unittest.main()
