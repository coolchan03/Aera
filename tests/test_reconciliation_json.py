import json
import unittest
from decimal import Decimal as D

from aera.reconciliation import (Item, ReconciliationHistory, find_discrepancies,
                                 reconciliation_report, tie_out)


class ReconciliationJsonTests(unittest.TestCase):
    def history(self):
        h = ReconciliationHistory()
        h.record(account_id="bank-1", statement_date="2026-01-31",
                 ending_balance=D("100.10"), difference=D("0.00"), cleared_ids=("t1",))
        h.record(account_id="bank-1", statement_date="2026-02-28",
                 ending_balance=D("140.00"), difference=D("0.00"), cleared_ids=("t2", "t3"))
        return h

    def test_history_json_round_trip_keeps_exact_decimals(self):
        text = self.history().to_json()
        restored = ReconciliationHistory.from_json(text)
        self.assertEqual(restored.records("bank-1"), self.history().records("bank-1"))
        self.assertEqual(restored.latest("bank-1").ending_balance, D("140.00"))
        self.assertIn('"100.10"', text)

    def test_history_json_is_valid_json_with_only_record_data(self):
        data = json.loads(self.history().to_json())
        self.assertEqual(set(data), {"records"})
        self.assertEqual(len(data["records"]), 2)

    def test_report_round_trips_through_json_and_lists_tie_out_and_changes(self):
        tie = tie_out(D("100.00"), D("150.00"), D("100.00"), D("100.00"), [D("50.00")])
        changes = find_discrepancies([Item("t1", D("10.00"))], [Item("t1", D("11.00"))])
        report = reconciliation_report(self.history(), "bank-1", tie, changes)
        text = json.dumps(report, sort_keys=True)
        self.assertEqual(json.loads(text), report)
        self.assertEqual(report["tie_out"]["difference"], "0.00")
        self.assertEqual(report["changes"][0]["kind"], "changed")
        self.assertEqual(len(report["history"]), 2)

    def test_unknown_account_report_is_empty_not_invented(self):
        report = reconciliation_report(self.history(), "missing", None, [])
        self.assertEqual(report["history"], [])
        self.assertIsNone(report["tie_out"])
