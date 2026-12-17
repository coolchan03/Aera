import unittest
from decimal import Decimal as D

from aera.intercompany import IcEntry, match_intercompany, IntercompanyError


def e(entity, counterparty, link, amount, date="2026-01-31", kind=None):
    return IcEntry(entity, counterparty, link, D(amount), date)


class IntercompanyTests(unittest.TestCase):
    def test_reciprocal_entries_with_equal_and_opposite_amounts_match(self):
        r = match_intercompany([e("A", "B", "L1", "100.00"), e("B", "A", "L1", "-100.00")])
        self.assertEqual((r.matched, r.issues), (("L1",), []))

    def test_amount_mismatch_is_reported_with_the_difference(self):
        r = match_intercompany([e("A", "B", "L1", "100.00"), e("B", "A", "L1", "-99.00")])
        self.assertEqual([(i.kind, i.link_id, i.difference) for i in r.issues], [("amount_mismatch", "L1", D("1.00"))])

    def test_one_sided_entry_is_reported_as_unmatched(self):
        r = match_intercompany([e("A", "B", "L1", "100.00")])
        self.assertEqual([(i.kind, i.link_id) for i in r.issues], [("unmatched", "L1")])

    def test_timing_difference_is_flagged_but_amount_still_matches(self):
        r = match_intercompany([e("A", "B", "L1", "100.00", "2026-01-31"), e("B", "A", "L1", "-100.00", "2026-02-02")])
        self.assertEqual(r.matched, ("L1",))
        self.assertEqual([i.kind for i in r.issues], ["timing_difference"])

    def test_wrong_counterparty_pair_is_rejected(self):
        r = match_intercompany([e("A", "B", "L1", "100.00"), e("C", "A", "L1", "-100.00")])
        self.assertEqual([i.kind for i in r.issues], ["entity_mismatch"])

    def test_inputs_are_never_modified(self):
        entries = [e("A", "B", "L1", "100.00"), e("B", "A", "L1", "-99.00")]
        snapshot = list(entries)
        match_intercompany(entries)
        self.assertEqual(entries, snapshot)

    def test_three_entries_for_one_link_is_an_error(self):
        with self.assertRaises(IntercompanyError):
            match_intercompany([e("A", "B", "L1", "1"), e("B", "A", "L1", "-1"), e("A", "B", "L1", "1")])

    def test_float_amounts_are_rejected(self):
        with self.assertRaises(IntercompanyError):
            IcEntry("A", "B", "L1", 1.0, "2026-01-31")


if __name__ == "__main__":
    unittest.main()
