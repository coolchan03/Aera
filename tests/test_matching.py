import unittest
from datetime import date

from aera.matching import MatchError, MatchReviewBook, candidate_matches, review_match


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

    def test_same_amount_nearby_posting_date_is_flagged_as_manual_review_candidate(self):
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = ({"id": "txn-posted-next-day", "date": date(2026, 12, 2),
                    "amount": "25.00"},)
        self.assertEqual(candidate_matches(row, records), ("txn-posted-next-day",))
        result = review_match(row, records)
        self.assertEqual(result["status"], "manual_review")
        self.assertEqual(result["confidence"], "0.50")

    def test_near_date_candidate_outside_default_tolerance_is_not_returned(self):
        candidates = candidate_matches(
            {"date": "2026-12-01", "amount": "25.00"},
            ({"id": "txn-1", "date": date(2026, 12, 5), "amount": "25.00"},))
        self.assertEqual(candidates, ())

    def test_near_date_review_requires_explicit_candidate_selection(self):
        book = MatchReviewBook()
        with self.assertRaises(MatchError):
            book.review("near-review", {"date": "2026-12-01", "amount": "25.00"},
                        ({"id": "txn-1", "date": date(2026, 12, 2), "amount": "25.00"},),
                        "reviewer")

    def test_invalid_import_row_fails_closed(self):
        with self.assertRaises(MatchError):
            candidate_matches({"date": "not-a-date", "amount": "25"}, ())

    def test_invalid_candidate_container_fails_closed(self):
        with self.assertRaises(MatchError):
            candidate_matches({"date": "2026-12-01", "amount": "25"}, None)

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

    def test_match_review_book_retains_explicit_decision_and_conflicts(self):
        book = MatchReviewBook()
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},)
        review = book.review("review-1", row, records, " reviewer ", selected_id=" txn-1 ")
        self.assertEqual(review["selected_id"], "txn-1")
        self.assertEqual(book.review("review-1", row, records, "reviewer", selected_id="txn-1"), review)
        with self.assertRaises(MatchError):
            book.review("review-1", row, records, "other", selected_id="txn-1")
        reviews = list(book.reviews)
        reviews[0]["selected_id"] = "tampered"
        self.assertEqual(book.reviews[0]["selected_id"], "txn-1")

    def test_ambiguous_match_review_requires_candidate_selection(self):
        book = MatchReviewBook()
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = ({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"},
                   {"id": "txn-2", "date": date(2026, 12, 1), "amount": "25.00"})
        with self.assertRaises(MatchError):
            book.review("review-ambiguous", row, records, "reviewer")

    def test_selected_candidates_cannot_be_competing_matches(self):
        book = MatchReviewBook()
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = (({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"}),)
        book.review("review-1", row, records, "reviewer", selected_id="txn-1")
        with self.assertRaises(MatchError):
            book.review("review-2", row, records, "reviewer", selected_id="txn-1")

    def test_review_batch_is_atomic(self):
        book = MatchReviewBook()
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = (({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"}),)
        with self.assertRaises(MatchError):
            book.review_batch((
                {"review_id": "review-1", "import_row": row, "records": records,
                 "actor": "reviewer", "selected_id": "txn-1"},
                {"review_id": "review-2", "import_row": row, "records": records,
                 "actor": "reviewer", "selected_id": "txn-1"},
            ))
        self.assertEqual(book.reviews, ())

    def test_review_batch_returns_recorded_reviews(self):
        book = MatchReviewBook()
        row = {"date": "2026-12-01", "amount": "25.00"}
        records = (({"id": "txn-1", "date": date(2026, 12, 1), "amount": "25.00"}),)
        reviews = book.review_batch((
            {"review_id": "review-1", "import_row": row, "records": records,
             "actor": "reviewer", "selected_id": "txn-1"},))
        self.assertEqual(reviews[0]["review_id"], "review-1")


if __name__ == "__main__":
    unittest.main()
