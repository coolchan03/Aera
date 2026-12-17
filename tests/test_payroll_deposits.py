import unittest
from datetime import date
from decimal import Decimal

from aera.payroll import (LiabilityPayment, PayrollError, validate_deposit_splits)

CHECKING = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
SAVINGS = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


class DepositSplitTests(unittest.TestCase):
    def test_splits_must_sum_exactly_to_caller_supplied_net_pay(self):
        splits = validate_deposit_splits(Decimal("1000.00"), [
            (CHECKING, Decimal("700.00")),
            (SAVINGS, Decimal("300.00")),
        ])
        self.assertEqual([s.amount for s in splits], [Decimal("700.00"), Decimal("300.00")])

    def test_one_cent_difference_is_rejected_not_repaired(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("1000.00"), [(CHECKING, Decimal("999.99"))])

    def test_over_allocation_is_rejected(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [
                (CHECKING, Decimal("80.00")), (SAVINGS, Decimal("30.00"))])

    def test_zero_or_negative_split_is_rejected(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [(CHECKING, Decimal("100.00")), (SAVINGS, Decimal("0"))])
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [(CHECKING, Decimal("110.00")), (SAVINGS, Decimal("-10.00"))])

    def test_duplicate_destination_account_is_rejected(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [(CHECKING, Decimal("50.00")), (CHECKING, Decimal("50.00"))])

    def test_float_and_nan_inputs_are_rejected(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(100.0, [(CHECKING, Decimal("100.00"))])
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [(CHECKING, 100.0)])
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("NaN"), [(CHECKING, Decimal("1"))])

    def test_empty_split_list_is_rejected(self):
        with self.assertRaises(PayrollError):
            validate_deposit_splits(Decimal("100.00"), [])


class LiabilityPaymentTests(unittest.TestCase):
    def test_payment_record_keeps_exact_amount_and_reference(self):
        payment = LiabilityPayment("liab-1", date(2026, 12, 15), Decimal("125.50"), "EFT-0001")
        self.assertEqual(payment.amount, Decimal("125.50"))
        self.assertEqual(payment.reference, "EFT-0001")

    def test_payment_must_be_positive_exact_decimal(self):
        with self.assertRaises(PayrollError):
            LiabilityPayment("liab-1", date(2026, 12, 15), Decimal("0"), "EFT-0002")
        with self.assertRaises(PayrollError):
            LiabilityPayment("liab-1", date(2026, 12, 15), 10.5, "EFT-0003")

    def test_payment_requires_reference(self):
        with self.assertRaises(PayrollError):
            LiabilityPayment("liab-1", date(2026, 12, 15), Decimal("10.00"), "")
