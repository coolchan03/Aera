import unittest
from decimal import Decimal

from aera.cashbasis import cash_basis_expense


BILLS = [
    {"id": "B-1", "account": "rent", "amount": Decimal("1000.00"), "dated": "2025-12-01"},
    {"id": "B-2", "account": "supplies", "amount": Decimal("50.00"), "dated": "2026-01-05"},
]
PAYMENTS = [
    {"bill_id": "B-1", "amount": Decimal("300.00"), "paid_on": "2025-12-15"},
    {"bill_id": "B-1", "amount": Decimal("700.00"), "paid_on": "2026-01-10"},
    {"bill_id": "B-2", "amount": Decimal("60.00"), "paid_on": "2026-01-20"},
]


class CashBasisExpenseTests(unittest.TestCase):
    def test_cross_year_partial_settlement_splits_by_payment_year(self):
        y2025 = cash_basis_expense(BILLS, PAYMENTS, "2025-01-01", "2025-12-31")
        y2026 = cash_basis_expense(BILLS, PAYMENTS, "2026-01-01", "2026-12-31")
        self.assertEqual(y2025, {"rent": Decimal("300.00")})
        self.assertEqual(y2026, {"rent": Decimal("700.00"), "supplies": Decimal("50.00")})

    def test_payment_capped_at_bill_amount_and_excess_not_expensed(self):
        payments = PAYMENTS + [{"bill_id": "B-2", "amount": Decimal("5.00"),
                                "paid_on": "2026-02-01"}]
        result = cash_basis_expense(BILLS, payments, "2026-01-01", "2026-12-31")
        self.assertEqual(result["supplies"], Decimal("50.00"))

    def test_prepayment_before_bill_date_is_expensed_when_paid(self):
        payments = [{"bill_id": "B-1", "amount": Decimal("1000.00"),
                     "paid_on": "2025-11-20"}]
        result = cash_basis_expense(BILLS, payments, "2025-01-01", "2025-12-31")
        self.assertEqual(result, {"rent": Decimal("1000.00")})

    def test_inventory_purchase_and_merchant_fee_bills_follow_payment_year(self):
        bills = [
            {"id": "INV-1", "account": "inventory", "amount": Decimal("500.00"), "dated": "2025-12-20"},
            {"id": "FEE-1", "account": "merchant fees", "amount": Decimal("12.50"), "dated": "2025-12-31"},
        ]
        payments = [
            {"bill_id": "INV-1", "amount": Decimal("200.00"), "paid_on": "2025-12-29"},
            {"bill_id": "INV-1", "amount": Decimal("300.00"), "paid_on": "2026-01-08"},
            {"bill_id": "FEE-1", "amount": Decimal("12.50"), "paid_on": "2026-01-02"},
        ]
        self.assertEqual(cash_basis_expense(bills, payments, "2025-01-01", "2025-12-31"),
                         {"inventory": Decimal("200.00")})
        self.assertEqual(cash_basis_expense(bills, payments, "2026-01-01", "2026-12-31"),
                         {"inventory": Decimal("300.00"), "merchant fees": Decimal("12.50")})
        self.assertEqual(sum(cash_basis_expense(bills, payments, f"{y}-01-01", f"{y}-12-31").get("inventory", 0)
                             for y in (2025, 2026)), Decimal("500.00"))

    def test_unpaid_bills_produce_no_cash_expense(self):
        result = cash_basis_expense(BILLS, [], "2025-01-01", "2026-12-31")
        self.assertEqual(result, {})

    def test_float_amounts_are_rejected(self):
        bad = [{"bill_id": "B-1", "amount": 300.0, "paid_on": "2025-12-15"}]
        with self.assertRaises(TypeError):
            cash_basis_expense(BILLS, bad, "2025-01-01", "2025-12-31")

    def test_payment_for_unknown_bill_is_rejected(self):
        bad = [{"bill_id": "NOPE", "amount": Decimal("1.00"), "paid_on": "2025-12-15"}]
        with self.assertRaises(ValueError):
            cash_basis_expense(BILLS, bad, "2025-01-01", "2025-12-31")
