"""Reviewed statement corrections and diagnostics. Synthetic company and bank lines only."""
import tempfile
import unittest
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

from aera import bank_review, ocr, security, statement_review
from aera.bank_lines import empty_book
from aera.company import CompanyService
from aera.company_records import load_state, update_group
from aera.feeds import FeedTransaction
from aera.postings import read_postings
from aera.storage import CompanyStore
from aera.ui.demo import DemoEngine

BANK, INCOME = DemoEngine.BANK, DemoEngine.INCOME


def tx(provider_id, day, amount, description):
    return FeedTransaction(provider_id, day, D(amount), description)


class StatementReviewTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "Review.aera"
        CompanyService(DemoEngine()).create(self.path, name="Synthetic Statement Review")
        self.store = CompanyStore(self.path)
        book = empty_book().with_bank_account(BANK)
        book, _added = book.add_new([
            tx("pdf:1:aaa:1", "2026-01-05", "-10.00", "COFFEE SHOP"),
            tx("pdf:1:bbb:1", "2026-01-06", "-40.00", "Fuel original"),
            tx("pdf:1:ccc:1", "2026-01-10", "-1.00", "Extra saved line"),
            tx("pdf:2:ddd:1", "2026-01-09", "-2.00", "OTHER"),
        ])
        update_group(self.store, "bank_lines", empty_book, lambda _old: (book, None))

    def test_correction_updates_line_preserves_category_and_saves_audit_record(self):
        bank_review.categorise(self.store, "pdf:1:aaa:1", INCOME, {INCOME})
        history_before = statement_review.review_history(self.store)
        self.assertEqual(history_before, [])
        result = statement_review.apply_reviewed_correction(
            self.store, "pdf:1:aaa:1", date="2026-01-07", amount="-12.50",
            description="Corrected coffee", actor="Alex", reason="Checked statement page 1",
            page=1, confidence=0.72,
            statement_line={"date": "2026-01-07", "description": "Corrected coffee", "amount": "-12.50",
                            "page": 1, "flags": ["low_confidence"], "confidence": 0.72,
                            "text": "01/07/2026 Corrected coffee 12.50-"})
        line, review = result["line"], result["review"]
        self.assertEqual((line["date"], line["amount"], line["description"], line["status"]),
                         ("2026-01-07", "-12.50", "Corrected coffee", "categorised"))
        self.assertEqual(line["category_account_id"], INCOME)
        self.assertEqual(line["command_id"], None)
        self.assertEqual(line["fingerprint"],
                         tx("pdf:1:aaa:1", "2026-01-07", "-12.50", "Corrected coffee").fingerprint)
        self.assertEqual(read_postings(self.store), [])
        self.assertEqual((review["actor"], review["reason"], review["page"], review["provider_id"]),
                         ("Alex", "Checked statement page 1", 1, "pdf:1:aaa:1"))
        self.assertFalse(review["ledger_changed"])
        self.assertEqual(review["before"]["amount"], "-10.00")
        self.assertEqual(review["after"]["amount"], "-12.50")
        self.assertEqual(review["statement"]["text"], "01/07/2026 Corrected coffee 12.50-")
        self.assertEqual(review["flags"], ["low_confidence"])
        self.assertEqual(review["confidence"], 0.72)
        saved = load_state(self.store)
        self.assertEqual(saved["bank_lines"].line("pdf:1:aaa:1").amount, D("-12.50"))
        self.assertEqual(len(saved["statement_reviews"]), 1)
        self.assertEqual(statement_review.review_history(self.store, "pdf:1:aaa:1"), [review])
        self.assertEqual(statement_review.review_history(self.store, "pdf:1:bbb:1"), [])
        # A copy is returned: changing it does not change the saved record.
        copy = statement_review.review_history(self.store)
        copy[0]["reason"] = "changed in memory only"
        self.assertEqual(statement_review.review_history(self.store)[0]["reason"],
                         "Checked statement page 1")

    def test_correction_refuses_posted_and_matched_lines_and_keeps_everything(self):
        book = load_state(self.store)["bank_lines"]
        book = book.categorise("pdf:1:aaa:1", INCOME).mark_posted("pdf:1:aaa:1", "command-posted")
        book = book.match("pdf:1:bbb:1", "command-matched")
        update_group(self.store, "bank_lines", empty_book, lambda _old: (book, None))
        before = load_state(self.store)["bank_lines"].digest()
        for provider_id, word in (("pdf:1:aaa:1", "posted"), ("pdf:1:bbb:1", "matched")):
            with self.subTest(provider_id=provider_id):
                with self.assertRaises(statement_review.StatementReviewError) as raised:
                    statement_review.apply_reviewed_correction(
                        self.store, provider_id, amount="-99.00", actor="Alex", reason="Wrong")
                self.assertIn(word, str(raised.exception))
                self.assertIn("Nothing was changed", str(raised.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(statement_review.review_history(self.store), [])

    def test_invalid_corrections_write_nothing(self):
        before = load_state(self.store)["bank_lines"].digest()
        cases = (
            ({"date": "not-a-date"}, "Alex", "Checked"),
            ({"amount": "0.00"}, "Alex", "Checked"),
            ({"amount": "ten"}, "Alex", "Checked"),
            ({}, "Alex", "Checked"),
            ({"description": "New"}, "", "Checked"),
            ({"description": "New"}, "Alex", ""),
            ({"description": "COFFEE SHOP"}, "Alex", "Checked"),
        )
        for fields, actor, reason in cases:
            with self.subTest(fields=fields, actor=actor, reason=reason):
                with self.assertRaises(statement_review.StatementReviewError) as raised:
                    statement_review.apply_reviewed_correction(
                        self.store, "pdf:1:aaa:1", actor=actor, reason=reason, **fields)
                self.assertIn("Nothing was changed", str(raised.exception))
        with self.assertRaises(statement_review.StatementReviewError) as raised:
            statement_review.apply_reviewed_correction(
                self.store, "missing", description="New", actor="Alex", reason="Checked")
        self.assertIn("no saved bank line", str(raised.exception))
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(statement_review.review_history(self.store), [])

    def test_permission_check_and_single_save(self):
        before = load_state(self.store)["bank_lines"].digest()
        with mock.patch.object(statement_review.security, "permit",
                               side_effect=security.AccessDenied("Role 'viewer' may not records.")) as permit:
            with self.assertRaises(security.AccessDenied):
                statement_review.apply_reviewed_correction(
                    self.store, "pdf:1:aaa:1", description="New", actor="Alex", reason="Checked")
        permit.assert_called_once_with(self.path, "records")
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(statement_review.review_history(self.store), [])
        with mock.patch.object(self.store, "save_records", side_effect=OSError("synthetic disk failure")):
            with self.assertRaises(OSError):
                statement_review.apply_reviewed_correction(
                    self.store, "pdf:1:aaa:1", description="New", actor="Alex", reason="Checked")
        self.assertEqual(load_state(self.store)["bank_lines"].digest(), before)
        self.assertEqual(statement_review.review_history(self.store), [])

    def test_diagnostics_show_mismatches_flags_unresolved_and_missing_rows(self):
        report = ocr.statement_lines_report([
            {"page": 1, "method": "text", "confidence": 1.0,
             "text": "01/05/2026 COFFEE SHOP 10.00-\n"
                     "01/06/2026 FUEL STOP 40.00-\n"
                     "01/07/2026 MISSING 5.00-\n"
                     "01/08/2026 UNRESOLVED"},
            {"page": 2, "method": "ocr", "confidence": 0.61, "text": "01/09/2026 OTHER 2.00-"},
        ], 2026)
        result = statement_review.diagnose_saved(self.store, report)
        by_status = {}
        for row in result["rows"]:
            by_status.setdefault(row["status"], []).append(row)
        self.assertEqual([r["matched_provider_id"] for r in by_status["match"]], ["pdf:1:aaa:1"])
        self.assertEqual([r["matched_provider_id"] for r in by_status["mismatch"]], ["pdf:1:bbb:1"])
        self.assertEqual(by_status["mismatch"][0]["differences"], ["description"])
        self.assertEqual(by_status["mismatch"][0]["saved"]["description"], "Fuel original")
        self.assertEqual(by_status["mismatch"][0]["statement"]["description"], "FUEL STOP")
        self.assertEqual([r["statement"]["description"] for r in by_status["missing_in_books"]], ["MISSING"])
        self.assertEqual([r["matched_provider_id"] for r in by_status["needs_review"]], ["pdf:2:ddd:1"])
        self.assertIn("low_confidence", by_status["needs_review"][0]["unresolved"])
        self.assertEqual([r["provider_id"] for r in result["missing_from_statement"]], ["pdf:1:ccc:1"])
        self.assertEqual(len(result["unresolved_rows"]), 1)
        self.assertIn("no amount", result["unresolved_rows"][0]["reason"])
        self.assertEqual(result["counts"], {"rows": 4, "match": 1, "mismatch": 1, "needs_review": 1,
                                            "missing_in_books": 1, "missing_from_statement": 1,
                                            "unresolved_rows": 1})
        # Page filter excludes the other page's rows, saved lines and unresolved rows.
        page_one = statement_review.diagnose_saved(self.store, report, page=1)
        self.assertEqual(page_one["counts"], {"rows": 3, "match": 1, "mismatch": 1, "needs_review": 0,
                                              "missing_in_books": 1, "missing_from_statement": 1,
                                              "unresolved_rows": 1})
        page_two = statement_review.diagnose_saved(self.store, report, page=2)
        self.assertEqual(page_two["counts"], {"rows": 1, "match": 0, "mismatch": 0, "needs_review": 1,
                                              "missing_in_books": 0, "missing_from_statement": 0,
                                              "unresolved_rows": 0})
        self.assertEqual(statement_review.review_history(self.store), [])


if __name__ == "__main__":
    unittest.main()
