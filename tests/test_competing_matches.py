import unittest
from decimal import Decimal

from aera.matching import find_matches


OPEN = [
    {"id": "INV-1", "kind": "invoice", "amount": Decimal("250.00"), "date": "2026-03-01"},
    {"id": "INV-2", "kind": "invoice", "amount": Decimal("250.00"), "date": "2026-03-03"},
    {"id": "INV-3", "kind": "invoice", "amount": Decimal("80.00"), "date": "2026-03-02"},
    {"id": "BILL-9", "kind": "bill", "amount": Decimal("250.00"), "date": "2026-03-02"},
]


class CompetingMatchTests(unittest.TestCase):
    def test_no_candidate_when_amount_differs(self):
        result = find_matches(Decimal("10.00"), "2026-03-02", OPEN, kind="invoice")
        self.assertEqual(result.status, "none")
        self.assertEqual(result.candidates, ())

    def test_unique_match_inside_window(self):
        result = find_matches(Decimal("80.00"), "2026-03-02", OPEN, kind="invoice")
        self.assertEqual(result.status, "unique")
        self.assertEqual([c["id"] for c in result.candidates], ["INV-3"])

    def test_equal_amount_candidates_are_competing(self):
        result = find_matches(Decimal("250.00"), "2026-03-02", OPEN, kind="invoice",
                              window_days=7)
        self.assertEqual(result.status, "competing")
        self.assertEqual([c["id"] for c in result.candidates], ["INV-1", "INV-2"])

    def test_kind_filter_excludes_bills(self):
        result = find_matches(Decimal("250.00"), "2026-03-02", OPEN, kind="bill")
        self.assertEqual(result.status, "unique")
        self.assertEqual(result.candidates[0]["id"], "BILL-9")

    def test_window_excludes_distant_dates(self):
        result = find_matches(Decimal("250.00"), "2026-03-02", OPEN, kind="invoice",
                              window_days=0)
        self.assertEqual(result.status, "none")

    def test_rejects_float_amount(self):
        with self.assertRaises(TypeError):
            find_matches(250.0, "2026-03-02", OPEN, kind="invoice")
