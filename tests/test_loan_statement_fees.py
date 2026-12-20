"""M13 fee/escrow schedule rows, wider statement reconciliation and saved assumption history."""
import datetime
import unittest
from decimal import Decimal as D

from aera.loans import (AssumptionHistory, LoanError, amortization_schedule, reconcile_statement)


class LoanFeeEscrowTests(unittest.TestCase):
    def test_schedule_carries_fees_and_escrow_without_changing_principal(self):
        plain = amortization_schedule("1200.00", "0.12", 12)
        charged = amortization_schedule("1200.00", "0.12", 12, fees="5.00", escrow="50.00")
        self.assertEqual([r.closing_balance for r in charged], [r.closing_balance for r in plain])
        self.assertEqual([r.principal for r in charged], [r.principal for r in plain])
        self.assertEqual(charged[0].fees, D("5.00"))
        self.assertEqual(charged[-1].escrow, D("50.00"))
        self.assertEqual(charged[0].total_payment, charged[0].payment + D("5.00") + D("50.00"))
        with self.assertRaises(LoanError):
            amortization_schedule("1200.00", "0.12", 12, fees="-1.00")
        with self.assertRaises(LoanError):
            amortization_schedule("1200.00", "0.12", 12, escrow="1.005")

    def test_reconciliation_compares_optional_payment_closing_fees_and_escrow(self):
        rows = amortization_schedule("1200.00", "0.12", 12, fees="5.00", escrow="50.00")
        row = rows[0]
        result = reconcile_statement(rows, 1, interest=row.interest, principal=row.principal,
                                     payment=row.total_payment, closing_balance=row.closing_balance,
                                     fees=row.fees, escrow=row.escrow)
        self.assertTrue(result.matched)
        mismatched = reconcile_statement(rows, 1, interest=row.interest, principal=row.principal,
                                         payment=row.total_payment + D("0.01"), closing_balance=row.closing_balance - D("1.00"),
                                         fees=row.fees + D("1.00"), escrow=row.escrow - D("1.00"))
        self.assertFalse(mismatched.matched)
        self.assertEqual(mismatched.differences, {"payment": D("0.01"), "closing_balance": D("-1.00"),
                                                  "fees": D("1.00"), "escrow": D("-1.00")})

    def test_optional_checks_do_not_change_old_two_value_result(self):
        rows = amortization_schedule("1000.00", "0.12", 3)
        result = reconcile_statement(rows, 1, interest=rows[0].interest, principal=rows[0].principal)
        self.assertEqual(result.differences, {})
        with self.assertRaises(LoanError):
            reconcile_statement(rows, 1, interest=rows[0].interest, principal=rows[0].principal,
                                closing_balance=-D("1.00"))


class SavedAssumptionHistoryTests(unittest.TestCase):
    def test_payload_round_trip_and_csv(self):
        history = (AssumptionHistory()
                   .record(datetime.date(2026, 1, 1), D("0.05"), "Synthetic note, section 1")
                   .record(datetime.date(2026, 7, 1), D("0.06"), "Synthetic reset notice"))
        payload = history.to_payload()
        self.assertEqual(payload[0], {"effective_on": "2026-01-01", "annual_rate": "0.05",
                                      "source": "Synthetic note, section 1"})
        restored = AssumptionHistory.from_payload(payload)
        self.assertEqual(restored, history)
        self.assertEqual(restored.rate_on(datetime.date(2026, 3, 1)), D("0.05"))
        text = restored.csv()
        self.assertEqual(text.splitlines()[0], "Effective on,Annual rate,Source")
        self.assertIn("2026-07-01,0.06,Synthetic reset notice", text)
        self.assertEqual(AssumptionHistory.from_payload(None), AssumptionHistory())

    def test_damaged_history_is_refused(self):
        for bad in ("not-a-list", [{"effective_on": "bad", "annual_rate": "0.05", "source": "s"}],
                    [{"effective_on": "2026-01-01"}],
                    [{"effective_on": "2026-07-01", "annual_rate": "0.06", "source": "s"},
                     {"effective_on": "2026-01-01", "annual_rate": "0.05", "source": "s"}]):
            with self.subTest(bad=bad), self.assertRaises(LoanError):
                AssumptionHistory.from_payload(bad)


if __name__ == "__main__":
    unittest.main()
