from datetime import date, timedelta
from fractions import Fraction
import unittest

from aera.categorize import Categorizer
from aera.rules import BankLine

START = date(2026, 1, 5)


def past(n, description, amount, category, vendor=""):
    return BankLine(f"h{n:03d}", START + timedelta(days=n), description, Fraction(amount),
                    vendor=vendor, category_account_id=category)


def new(description, amount):
    return BankLine("new", date(2026, 6, 1), description, Fraction(amount))


class CategorizerTests(unittest.TestCase):
    def test_exact_description_match(self):
        model = Categorizer()
        model.learn([past(i, f"POS DEBIT STARBUCKS #{1200 + i} AUSTIN TX 0{i % 9 + 1}/12", "-5.75", "6210",
                          "Starbucks") for i in range(4)])
        suggestion = model.suggest(new("POS DEBIT STARBUCKS #9999 AUSTIN TX 06/01", "-6.25"))
        self.assertEqual((suggestion.category_account_id, suggestion.vendor, suggestion.evidence_count),
                         ("6210", "Starbucks", 4))
        self.assertIn("same description", suggestion.reason)
        self.assertGreater(suggestion.confidence, 0.85)
        self.assertLessEqual(suggestion.confidence, 1.0)

    def test_agreement_lowers_confidence(self):
        unanimous, split = Categorizer(), Categorizer()
        netflix = "ACH NETFLIX.COM"
        unanimous.learn([past(i, netflix, "-15.49", "6400-subs") for i in range(4)])
        split.learn([past(i, netflix, "-15.49", "6400-subs") for i in range(3)]
                    + [past(3, netflix, "-15.49", "6500-entertainment")])
        a, b = unanimous.suggest(new(netflix, "-15.49")), split.suggest(new(netflix, "-15.49"))
        self.assertEqual(a.category_account_id, b.category_account_id)
        self.assertGreater(a.confidence, b.confidence)
        self.assertEqual([alt.category_account_id for alt in b.alternatives], ["6500-entertainment"])
        self.assertIn("3 of 4", b.reason)

    def test_more_evidence_raises_confidence(self):
        one, many = Categorizer(), Categorizer()
        one.learn([past(0, "ACH NETFLIX.COM", "-15.49", "6400")])
        many.learn([past(i, "ACH NETFLIX.COM", "-15.49", "6400") for i in range(6)])
        self.assertGreater(many.suggest(new("ACH NETFLIX.COM", "-15.49")).confidence,
                           one.suggest(new("ACH NETFLIX.COM", "-15.49")).confidence)

    def test_word_overlap_match(self):
        model = Categorizer()
        model.learn([past(0, "CHECKCARD 1104 HOME DEPOT #0581 ROUND ROCK TX", "-84.12", "6300-repairs", "Home Depot"),
                     past(1, "CHECKCARD 0212 HOME DEPOT #0422 AUSTIN TX", "-19.99", "6300-repairs", "Home Depot"),
                     past(2, "ACH NETFLIX.COM", "-15.49", "6400")])
        suggestion = model.suggest(new("THE HOME DEPOT 6611 CEDAR PARK", "-42.00"))
        self.assertEqual((suggestion.category_account_id, suggestion.vendor), ("6300-repairs", "Home Depot"))
        self.assertIn("similar description", suggestion.reason)
        self.assertLess(suggestion.confidence, 0.9)

    def test_same_direction_is_preferred(self):
        model = Categorizer()
        model.learn([past(0, "AMAZON MARKETPLACE", "-30.00", "6100-supplies"),
                     past(1, "AMAZON MARKETPLACE", "-12.00", "6100-supplies"),
                     past(2, "AMAZON MARKETPLACE", "30.00", "4900-refunds"),
                     past(3, "AMAZON MARKETPLACE", "12.00", "4900-refunds")])
        self.assertEqual(model.suggest(new("AMAZON MARKETPLACE", "18.00")).category_account_id, "4900-refunds")
        self.assertEqual(model.suggest(new("AMAZON MARKETPLACE", "-18.00")).category_account_id, "6100-supplies")

    def test_amount_breaks_ties(self):
        model = Categorizer(threshold=0.3)
        model.learn([past(0, "VENMO PAYMENT", "-1500.00", "6100-rent"),
                     past(1, "VENMO PAYMENT", "-20.00", "6200-meals")])
        self.assertEqual(model.suggest(new("VENMO PAYMENT", "-1500.00")).category_account_id, "6100-rent")
        tied = model.suggest(new("VENMO PAYMENT", "-22.00"))
        self.assertEqual(tied.category_account_id, "6200-meals")
        self.assertEqual(tied.confidence, tied.alternatives[0].confidence)
        self.assertIsNone(Categorizer().suggest(new("VENMO PAYMENT", "-22.00")))

    def test_none_below_threshold_or_without_history(self):
        self.assertIsNone(Categorizer().suggest(new("ACH NETFLIX.COM", "-15.49")))
        model = Categorizer()
        model.learn([past(0, "CHECKCARD HOME DEPOT ROUND ROCK", "-84.12", "6300")])
        self.assertIsNone(model.suggest(new("SHELL OIL HOUSTON", "-40.00")))
        weak = new("ROUND ROCK DONUTS", "-6.00")
        self.assertIsNone(model.suggest(weak))
        lenient = Categorizer(threshold=0.1)
        lenient.learn([past(0, "CHECKCARD HOME DEPOT ROUND ROCK", "-84.12", "6300")])
        self.assertLess(lenient.suggest(weak).confidence, 0.5)

    def test_uncategorized_history_is_skipped(self):
        model = Categorizer()
        learned = model.learn([past(0, "ACH NETFLIX.COM", "-15.49", ""), past(1, "ACH NETFLIX.COM", "-15.49", "6400")])
        self.assertEqual(learned, 1)
        self.assertEqual(model.suggest(new("ACH NETFLIX.COM", "-15.49")).evidence_count, 1)

    def test_output_is_deterministic(self):
        history = [past(i, d, a, c) for i, (d, a, c) in enumerate([
            ("SQ *BLUE BOTTLE COFFEE", "-4.50", "6210"), ("BLUE BOTTLE COFFEE OAKLAND", "-5.00", "6200"),
            ("SQ *BLUE BOTTLE", "-4.75", "6210"), ("COFFEE BEAN SUPPLY CO", "-80.00", "5000")])]
        first, second = Categorizer(), Categorizer()
        first.learn(history)
        second.learn(list(reversed(history)))
        line = new("BLUE BOTTLE COFFEE SF", "-4.60")
        self.assertEqual(first.suggest(line), second.suggest(line))

    def test_bad_threshold(self):
        for value in (0, -0.1, 1.5, True, "0.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Categorizer(threshold=value)


if __name__ == "__main__":
    unittest.main()
