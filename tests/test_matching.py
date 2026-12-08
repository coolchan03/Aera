import unittest
from datetime import date

from aera.matching import MatchError, candidate_matches, review_match


class MatchingTests(unittest.TestCase):
    def test_exact_amount_and_date_returns_candidate(self):
        candidates = candidate_matches(
            {"date": "2026-12-01", "amount": "25.00"},
            ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},))
        self.assertEqual(candidates, ("txn-1",))

    def test_ambiguous_matches_are_returned_for_review(self):
        candidates = candidate_matches(
            {"date": "2026-12-01", "amount": "25.00"},
            ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},
             {"id": "txn-2", "date": date(2026, 12, 1), "amount": "25.00"},))
        self.assertEqual(candidates, ("txn-1", "txn-2"))

    def test_invalid_import_row_fails_closed(self):
        with self.assertRaises(MatchError):
            candidate_matches({"date": "not-a-date", "amount": "25"}, ())

    def test_candidate_ids_are_normalized_and_unique(self):
        candidates = candidate_matches(
            {"date": "2026-12-01", "amount": "25.00"},
            ({"id": " txn-1 ", "date": date(2026, 12, 1), "amount": "25.00"},))
        self.assertEqual(candidates, ("txn-1",))
        with self.assertRaises(MatchError):
            candidate_matches(
                {"date": "2026-12-01", "amount": "25.00"},
                ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},
                 {"id": " txn-1 ", "date": date(2026, 12, 1), "amount": "25.00"}))


    def test_imported_date_whitespace_is_normalized(self):
        candidates = candidate_matches(
            {"date": " 2026-12-01 ", "amount": "25.00"},
            ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},))
        self.assertEqual(candidates, ("txn-1",))

    def test_review_match_exposes_confidence_and_manual_review_status(self):
        result = review_match(
            {"date": "2026-12-01", "amount": "25.00"},
            ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},
             {"id": "txn-2", "date": date(2026, 12, 1), "amount": "25.00"}))
        self.assertEqual(result, {"status": "manual_review", "confidence": "0.50",
                                  "candidates": ("txn-1", "txn-2")})
        self.assertEqual(review_match({"date": "2026-12-01", "amount": "1.00"}, ())[
            "status"], "no_match")


if __name__ == "__main__":
    unittest.main()
