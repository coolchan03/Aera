import json
import unittest
from decimal import Decimal

from aera.reconciliation import ReconciliationHistory, tie_out, tie_out_rows


class PersistenceTests(unittest.TestCase):
    def test_history_round_trips_through_json(self):
        history = ReconciliationHistory()
        history.record(account_id="a1", statement_date="2026-01-31",
                       ending_balance=Decimal("100.10"), difference=Decimal("0.00"),
                       cleared_ids=("t1", "t2"))
        text = json.dumps(history.to_dict(), sort_keys=True)
        restored = ReconciliationHistory.from_dict(json.loads(text))
        self.assertEqual(restored.records("a1"), history.records("a1"))
        self.assertIsInstance(restored.latest("a1").ending_balance, Decimal)

    def test_serialized_form_holds_no_extra_keys_beyond_records(self):
        data = ReconciliationHistory().to_dict()
        self.assertEqual(set(data), {"records"})


class TieOutRowsTests(unittest.TestCase):
    def test_tie_out_is_rendered_as_labelled_rows(self):
        result = tie_out(Decimal("100.00"), Decimal("150.00"), Decimal("100.00"),
                         Decimal("100.00"), [Decimal("40.00")])
        rows = tie_out_rows(result, statement_ending=Decimal("150.00"))
        labels = [r["label"] for r in rows]
        self.assertEqual(labels, ["Statement ending balance", "Book balance after cleared items",
                                  "Difference", "Issues"])
        self.assertEqual(rows[2]["amount"], "10.00")
        self.assertEqual(rows[3]["amount"], "1")
