import unittest
from datetime import date, datetime
from types import MappingProxyType

from aera.loans import LoanSchedule, LoanError


class LoanTests(unittest.TestCase):
    def test_payment_batch_is_atomic_and_returns_applied_records(self):
        loan = LoanSchedule("loan-batch", "200.00", "0.00", 12)
        payments = loan.apply_payment_batch([
            {"payment_date": date(2026, 12, 1), "amount": "50.00",
             "payment_id": "batch-1", "source_id": "source-1"},
            {"payment_date": date(2026, 12, 2), "amount": "50.00",
             "payment_id": "batch-2", "source_id": "source-2"},
        ])
        self.assertEqual(len(payments), 2)
        self.assertEqual(loan.principal, "100.00")
        self.assertEqual(loan.payments, payments)

        fresh = LoanSchedule("loan-batch", "100.00", "0.00", 12)
        with self.assertRaises(LoanError):
            fresh.apply_payment_batch([
                {"payment_date": date(2026, 12, 1), "amount": "50.00",
                 "payment_id": "batch-1", "source_id": "source-1"},
                {"payment_date": date(2026, 12, 2), "amount": "60.00",
                 "payment_id": "batch-2", "source_id": "source-2"},
            ])
        self.assertEqual(fresh.principal, "100.00")
        self.assertEqual(fresh.payments, ())
        with self.assertRaises(LoanError):
            fresh.apply_payment_batch([])

    def test_suggested_allocation_is_non_mutating(self):
        loan = LoanSchedule("loan-1", "1000.00", "012.00", 12)
        suggestion = loan.suggest_allocation(date(2026, 12, 1), "100.00")
        self.assertEqual(suggestion, {
            "amount": "100.00", "interest": "10.00", "principal": "90.00",
            "fee": "0", "escrow": "0", "extra_principal": "0",
            "rate_source_id": None})
        self.assertEqual(loan.principal, "1000.00")
        self.assertIsInstance(suggestion, MappingProxyType)
        with self.assertRaises(TypeError):
            suggestion["principal"] = "0"
        self.assertEqual(loan.assumptions["annual_rate_percent"], "12.00")

    def test_approved_manual_allocation_requires_exact_balance(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        with self.assertRaises(LoanError):
            loan.apply_allocated_payment(date(2026, 12, 1), "0.00", "payment-zero",
                                         interest="0.00", principal="0.00",
                                         approved_by="reviewer")
        with self.assertRaises(LoanError):
            loan.apply_allocated_payment(date(2026, 12, 1), "115.00", "payment-1",
                                         interest="10.00", principal="95.00", fee="5.00",
                                         escrow="5.00", approved_by=" ")
        with self.assertRaises(LoanError):
            loan.apply_allocated_payment(date(2026, 12, 1), "115.00", "payment-1",
                                         interest="10.00", principal="90.00", fee="5.00",
                                         escrow="5.00", approved_by="reviewer")
        payment = loan.apply_allocated_payment(
            date(2026, 12, 1), "115.00", "payment-1", interest="10.00",
            principal="95.00", fee="5.00", escrow="5.00", approved_by="reviewer")
        self.assertEqual(payment.principal, "95.00")
        self.assertEqual(loan.principal, "905.00")

    def test_projected_schedule_uses_declared_quarterly_frequency(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 4)
        projection = loan.projected_schedule("250.00", date(2026, 1, 31), 2)
        self.assertEqual([item["payment_date"] for item in projection],
                         [date(2026, 1, 31), date(2026, 4, 30)])

    def test_payment_allocates_interest_then_principal_and_retains_assumptions(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        payment = loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1")
        self.assertEqual(payment.interest, "10.00")
        self.assertEqual(payment.principal, "90.00")
        self.assertEqual(loan.principal, "910.00")
        self.assertEqual(loan.assumptions["annual_rate_percent"], "12.00")
        with self.assertRaises(TypeError):
            loan.assumptions["annual_rate_percent"] = "0.00"
        self.assertIsInstance(loan.payments, tuple)
        with self.assertRaises(AttributeError):
            loan.payments.append(payment)

    def test_later_payment_interest_uses_reduced_outstanding_principal(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1")
        suggestion = loan.suggest_allocation(date(2027, 1, 1), "100.00")
        self.assertEqual(suggestion["interest"], "9.10")
        payment = loan.apply_payment(date(2027, 1, 1), "100.00", "payment-2")
        self.assertEqual(payment.interest, "9.10")

    def test_payment_can_retain_unique_source_evidence(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        payment = loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1",
                                     source_id="statement-source-1")
        self.assertEqual(payment.source_id, "statement-source-1")
        with self.assertRaises(LoanError):
            loan.apply_payment(date(2026, 12, 2), "100.00", "payment-2",
                               source_id="statement-source-1")

    def test_payment_reversal_restores_principal_and_retains_correction_history(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        payment = loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1")
        reversal = loan.reverse_payment("payment-1", "reversal-1", "reversal-source-1")
        self.assertEqual(loan.principal, "1000.00")
        self.assertEqual(reversal["payment_id"], "payment-1")
        self.assertEqual(loan.reversals, (reversal,))
        with self.assertRaises(LoanError):
            loan.reverse_payment("payment-1", "reversal-2", "reversal-source-2")

    def test_reversal_source_cannot_reuse_payment_or_rate_evidence(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        loan.set_rate(date(2026, 1, 1), "1.00", "rate-source")
        payment = loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1",
                                     source_id="payment-source")
        for source in ("rate-source", "payment-source"):
            with self.subTest(source=source), self.assertRaises(LoanError):
                loan.reverse_payment(payment.payment_id, "reversal-" + source, source)

    def test_payment_and_rate_sources_share_one_schedule_namespace(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        loan.set_rate(date(2026, 1, 1), "1.00", "rate-source")
        with self.assertRaises(LoanError):
            loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1",
                               source_id="rate-source")
        payment = loan.apply_payment(date(2026, 12, 1), "100.00", "payment-1",
                                     source_id="payment-source")
        with self.assertRaises(LoanError):
            loan.set_rate(date(2027, 1, 1), "2.00", "payment-source")
        self.assertEqual(payment.source_id, "payment-source")

    def test_extra_principal_is_explicit_and_cannot_exceed_balance(self):
        loan = LoanSchedule("loan-1", "100.00", "0.00", 12)
        payment = loan.apply_payment(date(2026, 12, 1), "25.00", "payment-1", extra_principal="5.00")
        self.assertEqual(payment.principal, "30.00")
        with self.assertRaises(LoanError):
            loan.apply_payment(date(2026, 12, 2), "80.00", "payment-2")

    def test_payment_retains_fee_and_escrow_and_rejects_duplicate_id(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        payment = loan.apply_payment(date(2026, 12, 1), "115.00", "payment-1",
                                     fee="5.00", escrow="10.00")
        self.assertEqual(payment.interest, "10.00")
        self.assertEqual(payment.principal, "90.00")
        self.assertEqual(payment.fee, "5.00")
        self.assertEqual(payment.escrow, "10.00")
        with self.assertRaises(LoanError):
            loan.apply_payment(date(2026, 12, 2), "10.00", "payment-1")

    def test_dated_variable_rate_assumption_applies_to_later_payment(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        loan.set_rate(date(2026, 12, 1), "24.00", "rate-source-1")
        payment = loan.apply_payment(date(2026, 12, 2), "100.00", "payment-1")
        self.assertEqual(payment.interest, "20.00")
        self.assertEqual(loan.rate_history[-1]["source_id"], "rate-source-1")

    def test_suggestions_and_projections_retain_effective_rate_source(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        loan.set_rate(date(2026, 2, 1), "24.00", "rate-source-1")
        self.assertEqual(loan.suggest_allocation(date(2026, 2, 15), "100.00")["rate_source_id"],
                         "rate-source-1")
        self.assertEqual(loan.projected_schedule("100.00", date(2026, 2, 15), 1)[0]["rate_source_id"],
                         "rate-source-1")

    def test_zero_payment_is_rejected(self):
        with self.assertRaises(LoanError):
            LoanSchedule("loan-1", "100.00", "0.00", 12).apply_payment(
                date(2026, 12, 1), "0.00", "payment-1")

    def test_duplicate_rate_effective_date_is_rejected(self):
        loan = LoanSchedule("loan-1", "100.00", "12.00", 12)
        loan.set_rate(date(2026, 12, 1), "24.00", "rate-1")
        with self.assertRaises(LoanError):
            loan.set_rate(date(2026, 12, 1), "30.00", "rate-2")

    def test_rate_dates_require_calendar_dates_not_datetimes(self):
        loan = LoanSchedule("loan-1", "100.00", "12.00", 12)
        with self.assertRaises(LoanError):
            loan.set_rate(datetime(2026, 12, 1, 12), "24.00", "rate-1")
        with self.assertRaises(LoanError):
            loan.suggest_allocation(datetime(2026, 12, 1, 12), "10.00")
        with self.assertRaises(LoanError):
            loan.projected_schedule("10.00", datetime(2026, 12, 1, 12), 1)

    def test_duplicate_rate_source_is_rejected(self):
        loan = LoanSchedule("loan-1", "100.00", "12.00", 12)
        loan.set_rate(date(2026, 12, 1), "24.00", "rate-1")
        with self.assertRaises(LoanError):
            loan.set_rate(date(2027, 1, 1), "30.00", "rate-1")

    def test_payments_must_be_applied_in_chronological_order(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        loan.apply_payment(date(2026, 12, 15), "100.00", "payment-1")
        with self.assertRaises(LoanError):
            loan.apply_payment(date(2026, 12, 14), "100.00", "payment-2")

    def test_rate_cannot_be_backdated_after_payment_is_applied(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        loan.apply_payment(date(2026, 12, 15), "100.00", "payment-1")
        with self.assertRaises(LoanError):
            loan.set_rate(date(2026, 12, 15), "24.00", "rate-1")

    def test_projected_schedule_uses_dated_rates_and_does_not_mutate_loan(self):
        loan = LoanSchedule("loan-1", "1000.00", "12.00", 12)
        loan.set_rate(date(2026, 2, 1), "24.00", "rate-1")
        projection = loan.projected_schedule("100.00", date(2026, 1, 31), 20)
        self.assertEqual(projection[0]["payment_date"], date(2026, 1, 31))
        self.assertEqual(projection[0]["interest"], "10.00")
        self.assertEqual(projection[1]["payment_date"], date(2026, 2, 28))
        self.assertEqual(projection[1]["interest"], "18.20")
        self.assertEqual(loan.principal, "1000.00")
        self.assertEqual(loan.payments, ())

    def test_projected_schedule_rejects_interest_only_payment(self):
        with self.assertRaises(LoanError):
            LoanSchedule("loan-1", "1000.00", "12.00", 12).projected_schedule(
                "10.00", date(2026, 1, 1), 1)

    def test_rate_and_reversal_histories_are_immutable(self):
        loan = LoanSchedule("loan-1", "1000.00", "0.00", 12)
        loan.set_rate(date(2026, 1, 1), "1.00", "rate-source")
        loan.apply_payment(date(2026, 1, 2), "100.00", "payment-1")
        loan.reverse_payment("payment-1", "reversal-1", "reversal-source")
        with self.assertRaises(TypeError):
            loan.rate_history[0]["source_id"] = "tampered"
        with self.assertRaises(TypeError):
            loan.reversals[0]["source_id"] = "tampered"
        self.assertEqual(loan.rate_history[0]["source_id"], "rate-source")
        self.assertEqual(loan.reversals[0]["source_id"], "reversal-source")


if __name__ == "__main__":
    unittest.main()
