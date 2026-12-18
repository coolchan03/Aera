import unittest
from decimal import Decimal

from aera.reconciliation import ReconciliationError, ReconciliationHistory, tie_out


class TieOutTests(unittest.TestCase):
    def test_balanced_statement_has_no_discrepancy(self):
        result = tie_out(statement_beginning=Decimal("100.00"),
                         statement_ending=Decimal("150.00"),
                         prior_reconciled_ending=Decimal("100.00"),
                         book_beginning=Decimal("100.00"),
                         cleared_amounts=[Decimal("60.00"), Decimal("-10.00")])
        self.assertEqual(result.difference, Decimal("0.00"))
        self.assertEqual(result.issues, ())

    def test_beginning_must_match_prior_reconciled_ending(self):
        result = tie_out(Decimal("105.00"), Decimal("150.00"), Decimal("100.00"),
                         Decimal("100.00"), [Decimal("45.00")])
        codes = [d.code for d in result.issues]
        self.assertIn("beginning.mismatch", codes)

    def test_ending_difference_is_exact_decimal(self):
        result = tie_out(Decimal("0.10"), Decimal("0.30"), Decimal("0.10"),
                         Decimal("0.10"), [Decimal("0.19")])
        self.assertEqual(result.difference, Decimal("0.01"))
        self.assertEqual([d.code for d in result.issues], ["ending.mismatch"])

    def test_rejects_float_inputs(self):
        with self.assertRaises(ReconciliationError):
            tie_out(100.0, Decimal("150"), Decimal("100"), Decimal("100"), [])


class HistoryTests(unittest.TestCase):
    def test_records_are_append_only_and_sequenced(self):
        history = ReconciliationHistory()
        first = history.record(account_id="a1", statement_date="2026-01-31",
                               ending_balance=Decimal("100.00"),
                               difference=Decimal("0.00"), cleared_ids=("t1",))
        second = history.record(account_id="a1", statement_date="2026-02-28",
                                ending_balance=Decimal("140.00"),
                                difference=Decimal("0.00"), cleared_ids=("t2",))
        self.assertEqual((first.sequence, second.sequence), (1, 2))
        self.assertEqual(len(history.records("a1")), 2)
        self.assertEqual(history.latest("a1").ending_balance, Decimal("140.00"))
        self.assertIsNone(history.latest("missing"))

    def test_records_are_immutable(self):
        history = ReconciliationHistory()
        rec = history.record(account_id="a1", statement_date="2026-01-31",
                             ending_balance=Decimal("1.00"),
                             difference=Decimal("0.00"), cleared_ids=())
        with self.assertRaises(Exception):
            rec.ending_balance = Decimal("2.00")

    def test_history_rejects_non_decimal_balances(self):
        history = ReconciliationHistory()
        with self.assertRaises(ReconciliationError):
            history.record(account_id="a1", statement_date="2026-01-31",
                               ending_balance=100.0, difference=Decimal("0"),
                               cleared_ids=())


class ReconciledAtRecordTests(unittest.TestCase):
    def test_reconciled_time_and_beginning_are_stored_and_round_trip(self):
        history = ReconciliationHistory()
        history.record("acct", "2026-04-30", "90.00", "0.00", ("p1",), adjusted_beginning="100.00", changes=(),
                       reconciled_at="2026-04-30T12:00:00.000001+00:00", beginning="100.00")
        restored = ReconciliationHistory.from_json(history.to_json())
        latest = restored.latest("acct")
        self.assertEqual(latest.reconciled_at, "2026-04-30T12:00:00.000001+00:00")
        self.assertEqual(latest.beginning, Decimal("100.00"))
        self.assertEqual(restored.to_json(), history.to_json())

    def test_records_written_before_the_time_was_stored_have_none(self):
        data = {"records": [{"sequence": 1, "account_id": "acct", "statement_date": "2026-03-31",
                             "ending_balance": "90.00", "difference": "0.00", "cleared_ids": ["p1"]}]}
        latest = ReconciliationHistory.from_dict(data).latest("acct")
        self.assertIsNone(latest.reconciled_at)
        self.assertIsNone(latest.beginning)

    def test_naive_reconciled_time_is_refused(self):
        with self.assertRaises(ReconciliationError):
            ReconciliationHistory().record("acct", "2026-04-30", "90.00", "0.00", (),
                                           reconciled_at="2026-04-30T12:00:00")
