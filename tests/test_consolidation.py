import unittest
from decimal import Decimal as D

from aera.intercompany import consolidate, Elimination, IntercompanyError

A = {"Cash": D("500.00"), "Due from B": D("100.00"), "Equity": D("-600.00")}
B = {"Cash": D("200.00"), "Due to A": D("-100.00"), "Equity": D("-100.00")}


def elim():
    return Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")}, approved_by="controller",
                       description="Eliminate intercompany loan")


class ConsolidationTests(unittest.TestCase):
    def test_entities_are_summed_and_eliminations_applied(self):
        c = consolidate({"A": A, "B": B}, [elim()])
        self.assertEqual(c.balances["Cash"], D("700.00"))
        self.assertEqual(c.balances["Due from B"], D("0.00"))
        self.assertEqual(c.balances["Due to A"], D("0.00"))
        self.assertEqual(c.balances["Equity"], D("-700.00"))

    def test_consolidated_trial_balance_sums_to_zero(self):
        c = consolidate({"A": A, "B": B}, [elim()])
        self.assertEqual(sum(c.balances.values(), D("0")), D("0"))

    def test_entity_books_are_not_modified(self):
        before_a, before_b = dict(A), dict(B)
        consolidate({"A": A, "B": B}, [elim()])
        self.assertEqual((A, B), (before_a, before_b))

    def test_unapproved_or_unbalanced_elimination_is_rejected(self):
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")}, "", "x")])
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [Elimination("E2", {"Due from B": D("-100.00")}, "controller", "x")])

    def test_unmatched_intercompany_balance_remains_visible_when_not_eliminated(self):
        c = consolidate({"A": A, "B": B}, [])
        self.assertEqual(c.balances["Due from B"], D("100.00"))

    def test_eliminations_are_listed_for_provenance(self):
        c = consolidate({"A": A, "B": B}, [elim()])
        self.assertEqual([(e.elimination_id, e.approved_by) for e in c.eliminations], [("E1", "controller")])

    def test_entity_trial_balance_that_does_not_sum_to_zero_is_rejected(self):
        with self.assertRaises(IntercompanyError):
            consolidate({"A": {"Cash": D("1.00")}}, [])


if __name__ == "__main__":
    unittest.main()
