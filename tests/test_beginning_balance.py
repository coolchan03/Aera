"""Adjusted beginning balance: previous statement ending plus changes that touched reconciled splits.
Synthetic audit entries only."""
import unittest
from decimal import Decimal as D

from aera.reconciliation_changes import ChangeError, beginning_balance, reconciliation_changes
from tests.test_reconciliation_changes import BANK, INCOME, chain, entry, side


def changes_for(*entries, last="2026-03-31", statement="2026-04-30"):
    return reconciliation_changes(chain(*entries), last, statement)


class BeginningBalanceTests(unittest.TestCase):
    def test_no_changes_is_stated_explicitly_with_an_exact_zero_adjustment(self):
        result = beginning_balance("1000.00", changes_for(), BANK)
        self.assertTrue(result.no_changes)
        self.assertEqual(result.adjustment, D("0"))
        self.assertEqual(result.adjusted, D("1000.00"))
        self.assertEqual(result.changes, ())

    def test_deleting_a_reconciled_deposit_lowers_the_beginning_balance(self):
        # Reconciled deposit of 100.00 is deleted: the book no longer contains it, so the opening figure drops.
        changes = changes_for(entry("2026-04-02", "delete", side("100.00", "-100.00"), None, touched=True))
        result = beginning_balance("1000.00", changes, BANK)
        self.assertFalse(result.no_changes)
        self.assertEqual(result.adjustment, D("-100.00"))
        self.assertEqual(result.adjusted, D("900.00"))

    def test_editing_a_reconciled_amount_moves_the_beginning_by_the_difference(self):
        # 100.00 edited to 120.00 on a reconciled split: beginning rises by 20.00.
        changes = changes_for(entry("2026-04-02", "edit", side("100.00", "-100.00"), side("120.00", "-120.00"),
                                    touched=True))
        result = beginning_balance("1000.00", changes, BANK)
        self.assertEqual(result.adjustment, D("20.00"))
        self.assertEqual(result.adjusted, D("1020.00"))

    def test_changes_to_unreconciled_splits_are_listed_but_do_not_adjust_the_beginning(self):
        changes = changes_for(
            entry("2026-04-02", "edit", side("5.00"), side("7.00"), touched=False, transaction="txn-a"),
            entry("2026-04-03", "delete", side("40.00"), None, touched=True, transaction="txn-b"),
        )
        result = beginning_balance("1000.00", changes, BANK)
        self.assertEqual(len(result.changes), 2)
        self.assertEqual([c.transaction_id for c in result.reconciled_changes], ["txn-b"])
        self.assertEqual(result.adjusted, D("960.00"))

    def test_several_reconciled_changes_sum_exactly_without_float_error(self):
        changes = changes_for(
            entry("2026-04-02", "edit", side("0.10"), side("0.30"), touched=True, transaction="txn-a"),
            entry("2026-04-03", "edit", side("0.20"), side("0.05"), touched=True, transaction="txn-b"),
        )
        result = beginning_balance("0.00", changes, BANK)
        # balance change: (0.30-0.10) + (0.05-0.20) = 0.20 - 0.15 = 0.05
        self.assertEqual(result.adjustment, D("0.05"))
        self.assertEqual(result.adjusted, D("0.05"))

    def test_entries_touching_only_other_accounts_have_no_effect_on_this_account(self):
        changes = changes_for(entry("2026-04-02", "delete", side("9.00", "-9.00"), None, touched=True))
        result = beginning_balance("100.00", changes, "acct-other")
        self.assertEqual(result.adjustment, D("0"))
        self.assertEqual(result.adjusted, D("100.00"))

    def test_bad_previous_ending_is_refused_not_zeroed(self):
        for bad in (1000.0, "abc", "", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ChangeError):
                    beginning_balance(bad, changes_for(), BANK)

    def test_broken_history_never_reaches_a_balance(self):
        entries = chain(entry("2026-04-02", "delete", side("1.00"), None, touched=True))
        entries[0]["previous_hash"] = None
        with self.assertRaises(ChangeError):
            reconciliation_changes(entries, "2026-03-31", "2026-04-30")


if __name__ == "__main__":
    unittest.main()
