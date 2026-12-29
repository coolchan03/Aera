import unittest
from decimal import Decimal as D

from aera.cashbasis import SettlementEvent, cash_basis_revenue, CashBasisError


def ev(event_id, kind, date, amount, cleared=None, invoice="INV-1"):
    return SettlementEvent(event_id, invoice, kind, date, D(amount), cleared_date=cleared)


EVENTS = [
    ev("P1", "payment", "2025-12-20", "40.00"),
    ev("P2", "payment", "2026-01-10", "60.00"),
    ev("R1", "refund", "2026-02-01", "10.00"),
]


class CashBasisTests(unittest.TestCase):
    def test_partial_payment_is_recognized_in_the_year_received(self):
        self.assertEqual(cash_basis_revenue(EVENTS, "2025-01-01", "2025-12-31").amount, D("40.00"))

    def test_remaining_payment_and_refund_land_in_the_next_year(self):
        r = cash_basis_revenue(EVENTS, "2026-01-01", "2026-12-31")
        self.assertEqual(r.amount, D("50.00"))  # 60.00 payment - 10.00 refund
        self.assertEqual(sorted(r.event_ids), ["P2", "R1"])

    def test_bank_clearing_date_does_not_change_recognition(self):
        cleared_later = [ev("P1", "payment", "2025-12-30", "100.00", cleared="2026-01-03")]
        self.assertEqual(cash_basis_revenue(cleared_later, "2025-01-01", "2025-12-31").amount, D("100.00"))
        self.assertEqual(cash_basis_revenue(cleared_later, "2026-01-01", "2026-12-31").amount, D("0"))

    def test_prepayment_is_recognized_in_the_year_received_not_the_invoice_year(self):
        prepayment = [ev("PP1", "payment", "2025-12-28", "250.00", invoice="INV-2026")]
        self.assertEqual(cash_basis_revenue(prepayment, "2025-01-01", "2025-12-31").amount, D("250.00"))
        self.assertEqual(cash_basis_revenue(prepayment, "2026-01-01", "2026-12-31").amount, D("0"))

    def test_years_sum_to_total_net_received(self):
        total = sum((cash_basis_revenue(EVENTS, f"{y}-01-01", f"{y}-12-31").amount for y in (2025, 2026)), D("0"))
        self.assertEqual(total, D("90.00"))

    def test_unknown_event_kind_is_rejected_not_ignored(self):
        with self.assertRaises(CashBasisError):
            SettlementEvent("X", "INV-1", "credit_memo", "2026-01-01", D("1.00"))

    def test_float_amount_is_rejected(self):
        with self.assertRaises(CashBasisError):
            SettlementEvent("X", "INV-1", "payment", "2026-01-01", 1.0)


if __name__ == "__main__":
    unittest.main()
