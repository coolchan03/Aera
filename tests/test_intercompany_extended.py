"""Intercompany currency policy, source provenance, unmatched refusal and reversal history."""
import unittest
from decimal import Decimal as D

from aera.intercompany import (Consolidated, Elimination, IcEntry, IntercompanyError,
                               consolidate, match_intercompany)

A = {"Cash": D("500.00"), "Due from B": D("100.00"), "Equity": D("-600.00")}
B = {"Cash": D("200.00"), "Due to A": D("-100.00"), "Equity": D("-100.00")}


def entry(entity, counterparty, link, amount, date="2026-01-31", currency="USD", source=""):
    return IcEntry(entity, counterparty, link, D(amount), date, currency, source)


class IntercompanyProvenanceTests(unittest.TestCase):
    def test_matched_result_keeps_source_ids_currency_and_dates(self):
        result = match_intercompany([
            entry("A", "B", "L1", "100.00", source="TX-A"),
            entry("B", "A", "L1", "-100.00", "2026-02-01", source="TX-B"),
        ])
        self.assertEqual(result.matched, ("L1",))
        self.assertEqual([issue.kind for issue in result.issues], ["timing_difference"])
        detail = result.provenance[0]
        self.assertEqual((detail["link_id"], detail["currency"]), ("L1", "USD"))
        self.assertEqual([(item["entity"], item["source_id"], item["amount"]) for item in detail["entries"]],
                         [("A", "TX-A", "100.00"), ("B", "TX-B", "-100.00")])
        self.assertEqual([item["date"] for item in detail["entries"]], ["2026-01-31", "2026-02-01"])

    def test_mixed_currencies_in_one_link_are_rejected(self):
        with self.assertRaisesRegex(IntercompanyError, "mixes currencies"):
            match_intercompany([
                entry("A", "B", "L1", "100.00", currency="USD"),
                entry("B", "A", "L1", "-100.00", currency="CAD"),
            ])

    def test_bad_currency_or_source_id_is_rejected(self):
        with self.assertRaises(IntercompanyError):
            entry("A", "B", "L1", "1.00", currency="usd")
        with self.assertRaises(IntercompanyError):
            entry("A", "B", "L1", "1.00", source="x" * 129)


class ConsolidatedProvenanceTests(unittest.TestCase):
    def test_ic_entries_match_and_provenance_is_retained(self):
        entries = [entry("A", "B", "L1", "100.00", source="TX-A"),
                   entry("B", "A", "L1", "-100.00", source="TX-B")]
        result = consolidate({"A": A, "B": B}, [], entity_currencies={"A": "USD", "B": "USD"},
                             ic_entries=entries)
        self.assertEqual(result.balances["Due from B"], D("100.00"))
        self.assertEqual(result.balances["Due to A"], D("-100.00"))
        self.assertEqual(result.provenance["policy_currency"], "USD")
        self.assertEqual(result.provenance["entity_currencies"], {"A": "USD", "B": "USD"})
        matched = result.provenance["matched_entries"][0]
        self.assertEqual([item["source_id"] for item in matched["entries"]], ["TX-A", "TX-B"])

    def test_mixed_entity_currencies_and_elimination_currency_are_refused(self):
        with self.assertRaisesRegex(IntercompanyError, "mixed currencies"):
            consolidate({"A": A, "B": B}, [], entity_currencies={"A": "USD", "B": "CAD"})
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [Elimination(
                "E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")}, "controller", "x",
                currency="CAD")], entity_currencies={"A": "USD", "B": "USD"})
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [], entity_currencies={"A": "USD"})

    def test_unmatched_amount_mismatch_or_wrong_counterparty_refuses_before_eliminations(self):
        cases = [
            ([entry("A", "B", "L1", "100.00")], "unmatched"),
            ([entry("A", "B", "L1", "100.00"), entry("B", "A", "L1", "-99.00")], "amount_mismatch"),
            ([entry("A", "B", "L1", "100.00"), entry("C", "A", "L1", "-100.00")], "entity_mismatch"),
        ]
        for entries, word in cases:
            with self.subTest(kind=word), self.assertRaisesRegex(IntercompanyError, word):
                consolidate({"A": A, "B": B},
                            [Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")},
                                         "controller", "x")],
                            ic_entries=entries)

    def test_timing_difference_is_reported_without_refusing(self):
        entries = [entry("A", "B", "L1", "100.00", "2026-01-31"),
                   entry("B", "A", "L1", "-100.00", "2026-02-02")]
        result = consolidate({"A": A, "B": B}, [], ic_entries=entries)
        self.assertEqual([issue.kind for issue in result.issues], ["timing_difference"])
        self.assertEqual(result.balances["Cash"], D("700.00"))

    def test_elimination_reversal_metadata_requires_links_both_ways_and_keeps_history(self):
        original = Elimination("E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")},
                               "controller", "Eliminate loan", "USD", ("TX-A", "TX-B"),
                               "2026-01-31", reversed_by="E2")
        replacement = Elimination("E2", {"Due from B": D("100.00"), "Due to A": D("-100.00")},
                                  "controller", "Replace with revised elimination", "USD",
                                  ("TX-C",), "2026-02-01", reverses="E1")
        result = consolidate({"A": {**A, "Due from B": D("150.00"), "Equity": D("-650.00")},
                              "B": {**B, "Due to A": D("-150.00"), "Equity": D("-50.00")}},
                             [original, replacement])
        self.assertEqual(result.balances["Due from B"], D("150.00"))
        self.assertEqual(result.balances["Due to A"], D("-150.00"))
        self.assertEqual(result.provenance["reversed_eliminations"], ("E1",))
        self.assertEqual(result.provenance["replacement_eliminations"], ("E2",))
        self.assertEqual(result.provenance["elimination_ids"], ("E1", "E2"))
        self.assertEqual(result.provenance["source_ids"], ("TX-A", "TX-B", "TX-C"))
        self.assertEqual(len(result.eliminations), 2)

        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [Elimination(
                "E2", {"Due from B": D("100.00"), "Due to A": D("-100.00")}, "controller", "x",
                reverses="E1")])
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B}, [Elimination(
                "E1", {"Due from B": D("-100.00"), "Due to A": D("100.00")}, "controller", "x",
                reversed_by="E2")])
        with self.assertRaises(IntercompanyError):
            consolidate({"A": A, "B": B},
                        [original, replacement, Elimination(
                            "E2", {"A": D("1.00"), "B": D("-1.00")}, "controller", "dup")])

    def test_elimination_approval_date_and_currency_are_validated(self):
        with self.assertRaises(IntercompanyError):
            Elimination("E1", {"A": D("1.00"), "B": D("-1.00")}, "controller", "x", currency="cad")
        with self.assertRaises(IntercompanyError):
            Elimination("E1", {"A": D("1.00"), "B": D("-1.00")}, "controller", "x", source_ids="TX-1")


if __name__ == "__main__":
    unittest.main()
