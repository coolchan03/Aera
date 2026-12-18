"""Payroll journal validation shares the common posting rule. The same synthetic lines must be
accepted or rejected identically by validate_posting (PostingCommand path), validate_split_values
(common line rule) and validate_payroll_journal (payroll path)."""
from dataclasses import replace
from decimal import Decimal
import unittest

from aera.models import AccountView, BookView, PostingCommand, SplitInput
from aera.payroll_records import PayrollRecordError, validate_payroll_journal
from aera.validation import ValidationError, validate_posting, validate_split_values

COMPANY = "11111111-1111-4111-8111-111111111111"
COMMAND = "33333333-3333-4333-8333-333333333333"
CASH = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
SALES = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
HUGE = "92233720368547758.08"  # just above the native numerator bound at scale 100

# (name, first split value, second split value, accepted by every path)
CASES = (
    ("balanced", "100.00", "-100.00", True),
    ("balanced_with_cents", "125.25", "-125.25", True),
    ("one_cent_imbalance", "100.00", "-99.99", False),
    ("both_zero", "0", "0", False),
    ("zero_and_negative_zero", "0", "-0.00", False),
    ("sub_cent_precision", "100.001", "-100.001", False),
    ("aggregate_overflow", HUGE, "-" + HUGE, False),
)


def book():
    return BookView(COMPANY, "USD", 100, (
        AccountView(CASH, COMPANY, "USD", 100, "BANK"),
        AccountView(SALES, COMPANY, "USD", 100, "INCOME"),
    ))


def posting(first, second):
    return PostingCommand(COMMAND, COMPANY, "2026-11-30", "USD", "Synthetic payroll parity",
                          (SplitInput(CASH, first), SplitInput(SALES, second)))


def codes_of(callable_, *args):
    try:
        callable_(*args)
    except ValidationError as error:
        return {issue.code for issue in error.issues}
    return set()


class PayrollCommonRuleTests(unittest.TestCase):
    def test_same_lines_are_accepted_or_rejected_by_both_paths(self):
        for name, first, second, accepted in CASES:
            with self.subTest(case=name):
                posting_codes = codes_of(validate_posting, posting(first, second), book())
                common_codes = codes_of(validate_split_values, [first, second], 100)
                self.assertEqual(posting_codes, common_codes)
                lines = (("6000", Decimal(first)), ("2100", Decimal(second)))
                if accepted:
                    self.assertEqual(posting_codes, set())
                    self.assertTrue(validate_payroll_journal(lines).balanced)
                else:
                    self.assertTrue(posting_codes)
                    with self.assertRaises(PayrollRecordError):
                        validate_payroll_journal(lines)

    def test_single_line_journal_is_rejected_by_common_rule_and_payroll(self):
        self.assertEqual(codes_of(validate_split_values, ["100.00"], 100), {"entry.splits"})
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", Decimal("100.00")),))

    def test_payroll_rejects_float_and_nonfinite_inputs_before_the_common_rule(self):
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", 100.0), ("2100", -100.0)))
        with self.assertRaises(PayrollRecordError):
            validate_payroll_journal((("6000", Decimal("NaN")), ("2100", Decimal("-1"))))

    def test_payroll_journal_is_checked_by_the_common_split_rule(self):
        from unittest import mock
        import aera.payroll_records as records
        with mock.patch.object(records, "validate_split_values", wraps=validate_split_values) as spy:
            validate_payroll_journal((("6000", Decimal("10.00")), ("2100", Decimal("-10.00"))))
        spy.assert_called_once()
        self.assertEqual(spy.call_args.args[0], ["10.00", "-10.00"])
        self.assertEqual(spy.call_args.args[1], 100)


if __name__ == "__main__":
    unittest.main()
