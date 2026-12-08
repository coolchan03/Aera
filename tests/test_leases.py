import unittest
from datetime import date
from types import MappingProxyType

from aera.leases import LeaseBook, LeaseError


class LeaseTests(unittest.TestCase):
    def test_unsupported_lease_treatment_is_explicit(self):
        record = LeaseBook().record(
            lease_id="lease-1", commencement=date(2026, 1, 1), source_id="lease-source",
            reason="No approved lease policy fixture")
        self.assertEqual(record.status, "unavailable")
        self.assertIsNone(record.policy_id)

    def test_supported_lease_requires_policy_id(self):
        with self.assertRaises(LeaseError):
            LeaseBook().record(lease_id="lease-1", commencement=date(2026, 1, 1),
                               source_id="lease-source", supported=True)

    def test_lease_support_status_requires_a_boolean(self):
        with self.assertRaises(LeaseError):
            LeaseBook().record(lease_id="lease-1", commencement=date(2026, 1, 1),
                               source_id="lease-source", supported="yes",
                               policy_id="policy-1")

    def test_payment_modification_and_termination_retain_source_evidence(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1),
                    source_id="lease-source", reason="No approved lease policy fixture")
        self.assertEqual(book.leases[0].lease_id, "lease-1")
        payment = book.add_payment("lease-1", date(2026, 2, 1), "500.00", "payment-source")
        self.assertEqual(payment["amount"], "500.00")
        change = book.modify("lease-1", date(2026, 3, 1), "change-source", "Rent reset")
        self.assertEqual(change["reason"], "Rent reset")
        termination = book.terminate("lease-1", date(2026, 12, 31), "termination-source", "End of term")
        self.assertEqual(termination["reason"], "End of term")
        self.assertEqual(book.termination("lease-1"), termination)
        self.assertEqual(len(book.lifecycle("lease-1")["payments"]), 1)
        summary = book.payment_summary("lease-1")
        self.assertEqual(summary["total_paid"], "500.00")
        self.assertIsInstance(summary, MappingProxyType)
        with self.assertRaises(TypeError):
            summary["total_paid"] = "tampered"
        self.assertEqual(book.payments(" lease-1 "), (payment,))
        with self.assertRaises(LeaseError):
            book.add_payment("lease-1", date(2026, 2, 1), "500.00", "payment-source")
        with self.assertRaises(LeaseError):
            book.terminate("lease-1", date(2027, 1, 1), "other-source", "Repeat")
        with self.assertRaises(LeaseError):
            book.add_payment("lease-1", date(2026, 11, 1), "10.00", "late-payment")
        with self.assertRaises(LeaseError):
            book.modify("lease-1", date(2026, 11, 1), "late-change", "After termination")

    def test_lifecycle_source_ids_and_modification_dates_are_unique(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1), source_id="lease-source",
                    reason="No approved lease policy fixture")
        book.modify("lease-1", date(2026, 3, 1), "change-source", "Rent reset")
        with self.assertRaises(LeaseError):
            book.modify("lease-1", date(2026, 3, 1), "other-source", "Second reset")
        with self.assertRaises(LeaseError):
            book.terminate("lease-1", date(2026, 12, 31), "change-source", "Reuse rejected")

    def test_source_ids_are_unique_across_leases(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1),
                    source_id="lease-source", reason="unsupported")
        with self.assertRaises(LeaseError):
            book.record(lease_id="lease-2", commencement=date(2026, 1, 1),
                        source_id="lease-source", reason="unsupported")

    def test_lease_lifecycle_dates_are_chronological(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1),
                    source_id="lease-source", reason="unsupported")
        book.modify("lease-1", date(2026, 3, 1), "change-1", "Rent reset")
        with self.assertRaises(LeaseError):
            book.modify("lease-1", date(2026, 2, 1), "change-2", "Backdated change")
        book.add_payment("lease-1", date(2026, 4, 1), "100.00", "payment-1")
        with self.assertRaises(LeaseError):
            book.terminate("lease-1", date(2026, 3, 15), "termination-1", "Too early")

    def test_lease_payments_must_be_chronological(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1),
                    source_id="lease-source", reason="unsupported")
        book.add_payment("lease-1", date(2026, 4, 1), "100.00", "payment-1")
        with self.assertRaises(LeaseError):
            book.add_payment("lease-1", date(2026, 3, 1), "100.00", "payment-2")

    def test_modifications_cannot_precede_existing_payments(self):
        book = LeaseBook()
        book.record(lease_id="lease-1", commencement=date(2026, 1, 1),
                    source_id="lease-source", reason="unsupported")
        book.add_payment("lease-1", date(2026, 4, 1), "100.00", "payment-1")
        with self.assertRaises(LeaseError):
            book.modify("lease-1", date(2026, 3, 1), "change-1", "Backdated change")


if __name__ == "__main__":
    unittest.main()
