import unittest
from decimal import Decimal as D

from aera.feeds import FeedTransaction
from aera.import_posting import build_commands, ReviewedRow
from aera.imports import classify_against_existing, parse_csv, apply_mapping, ColumnMapping
from aera.feed_import import feed_to_rows, find_cross_source_duplicates
from aera.models import AccountView, BookView
from aera.validation import validate_posting

COMPANY = "11111111-1111-4111-8111-111111111111"
BATCH = "44444444-4444-4444-8444-444444444444"
BANK, INCOME = "a" * 32, "b" * 32
BOOK = BookView(COMPANY, "USD", 100, (AccountView(BANK, COMPANY, "USD", 100, "BANK"),
                                      AccountView(INCOME, COMPANY, "USD", 100, "INCOME")))


def feed():
    return [FeedTransaction("p1", "2026-01-05", D("125.25"), "Synthetic deposit"),
            FeedTransaction("p2", "2026-01-06", D("-40.00"), "Synthetic refund")]


class FeedImportTests(unittest.TestCase):
    def test_feed_rows_have_import_shape_and_provider_traceability(self):
        rows = feed_to_rows(feed())
        self.assertEqual(rows[0].fields, {"date": "2026-01-05", "payee": "Synthetic deposit", "amount": "125.25",
                                          "provider_id": "p1"})
        self.assertEqual([r.source_row for r in rows], [1, 2])

    def test_row_hash_is_the_feed_fingerprint_so_resyncs_classify_as_duplicates(self):
        rows = feed_to_rows(feed())
        known = {r.content_hash for r in feed_to_rows(feed())}
        self.assertEqual({c.status for c in classify_against_existing(rows, known)}, {"duplicate"})

    def test_feed_rows_build_commands_that_pass_the_real_validator(self):
        rows = feed_to_rows(feed())
        reviewed = [ReviewedRow(r, c.status, INCOME) for r, c in zip(rows, classify_against_existing(rows, set()))]
        commands = build_commands(reviewed, COMPANY, "USD", BANK, BATCH)
        self.assertEqual(len(commands), 2)
        for c in commands:
            validate_posting(c, BOOK)

    def test_same_transaction_from_a_file_and_a_feed_is_flagged_as_a_cross_source_duplicate(self):
        file_rows = apply_mapping(parse_csv(b"Date,Payee,Amount\n2026-01-05,DEPOSIT SYNTHETIC,125.25\n"),
                                  ColumnMapping("b", {"date": "Date", "payee": "Payee", "amount": "Amount"}))
        pairs = find_cross_source_duplicates(feed_to_rows(feed()), file_rows)
        self.assertEqual([(a.fields["provider_id"], b.source_row) for a, b in pairs], [("p1", 2)])

    def test_different_amounts_or_dates_are_not_flagged(self):
        other = apply_mapping(parse_csv(b"Date,Payee,Amount\n2026-01-05,x,125.26\n2026-01-07,x,125.25\n"),
                              ColumnMapping("b", {"date": "Date", "payee": "Payee", "amount": "Amount"}))
        self.assertEqual(find_cross_source_duplicates(feed_to_rows(feed()), other), [])

    def test_amount_text_differences_still_match_numerically(self):
        other = apply_mapping(parse_csv(b"Date,Payee,Amount\n2026-01-05,x,+125.250\n"),
                              ColumnMapping("b", {"date": "Date", "payee": "Payee", "amount": "Amount"}))
        self.assertEqual(len(find_cross_source_duplicates(feed_to_rows(feed()), other)), 1)

    def test_an_unparseable_amount_is_skipped_rather_than_crashing_the_comparison(self):
        other = apply_mapping(parse_csv(b"Date,Payee,Amount\n2026-01-05,x,abc\n"),
                              ColumnMapping("b", {"date": "Date", "payee": "Payee", "amount": "Amount"}))
        self.assertEqual(find_cross_source_duplicates(feed_to_rows(feed()), other), [])


if __name__ == "__main__":
    unittest.main()
