import unittest
from types import MappingProxyType

from aera.hoa import HoaBook, HoaError


class HoaTests(unittest.TestCase):
    def test_assessment_payment_and_reserve_transfer_retain_lineage(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        assessment = book.assess("assessment-1", "owner-1", "250.00", "assessment-source")
        self.assertEqual(assessment["balance"], "250.00")
        payment = book.record_payment("assessment-1", "100.00", "payment-source")
        self.assertEqual(payment["balance"], "150.00")
        reserve = book.transfer_to_reserve("reserve-1", "50.00", "reserve-source")
        self.assertEqual(reserve["reserve_balance"], "50.00")
        self.assertEqual(book.assessments[0]["assessment_id"], "assessment-1")
        self.assertEqual(book.payments[0]["source_id"], "payment-source")
        self.assertEqual(book.reserve_transfers[0]["source_id"], "reserve-source")
        self.assertEqual(book.owner_balances()["owner-1"]["balance"], "150.00")
        self.assertEqual(book.owner_balances()["owner-1"]["source_ids"],
                         ("assessment-source", "payment-source"))
        self.assertEqual(book.owner_balances(" owner-1 ")["owner-1"]["balance"], "150.00")
        self.assertEqual(book.reserve_summary(), {"reserve_balance": "50.00", "transfer_count": 1,
                                                  "source_ids": ("reserve-source",)})
        self.assertIsInstance(book.owner_balances(), MappingProxyType)
        with self.assertRaises(TypeError):
            book.reserve_summary()["reserve_balance"] = "tampered"

    def test_overpayment_and_duplicate_sources_fail_closed(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        book.assess("assessment-1", "owner-1", "10.00", "assessment-source")
        with self.assertRaises(HoaError):
            book.record_payment("assessment-1", "11.00", "payment-source")
        book.record_payment("assessment-1", "5.00", "payment-source")
        with self.assertRaises(HoaError):
            book.record_payment("assessment-1", "1.00", "payment-source")

    def test_assessment_and_reserve_identities_are_unique(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        book.assess("assessment-1", "owner-1", "10.00", "source-1")
        with self.assertRaises(HoaError):
            book.assess("assessment-2", "owner-1", "5.00", "source-1")
        book.transfer_to_reserve("reserve-1", "5.00", "source-2")
        with self.assertRaises(HoaError):
            book.transfer_to_reserve(" reserve-1 ", "5.00", "source-3")

    def test_payment_reversal_restores_assessment_balance_and_preserves_payment(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        book.assess("assessment-1", "owner-1", "100.00", "assessment-source")
        book.record_payment("assessment-1", "40.00", "payment-source")
        reversal = book.reverse_payment(" payment-source ", "reversal-source")
        self.assertEqual(reversal["balance"], "100.00")
        self.assertEqual(book.assessments[0]["balance"], "100.00")
        self.assertEqual(len(book.payments), 1)
        self.assertEqual(book.owner_balances()["owner-1"]["source_ids"],
                         ("assessment-source", "payment-source", "reversal-source"))
        with self.assertRaises(HoaError):
            book.reverse_payment("payment-source", "second-reversal")

    def test_payment_batch_is_atomic(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        book.assess("assessment-1", "owner-1", "10.00", "assessment-source")
        with self.assertRaises(HoaError):
            book.record_payment_batch((
                {"assessment_id": "assessment-1", "amount": "5.00", "source_id": "payment-1"},
                {"assessment_id": "assessment-1", "amount": "6.00", "source_id": "payment-2"},
            ))
        self.assertEqual(book.assessments[0]["balance"], "10.00")
        self.assertEqual(book.payments, ())

    def test_payment_batch_returns_recorded_payments(self):
        book = HoaBook()
        book.add_owner("owner-1", "Unit 1")
        book.assess("assessment-1", "owner-1", "10.00", "assessment-source")
        payments = book.record_payment_batch((
            {"assessment_id": "assessment-1", "amount": "3.00", "source_id": "payment-1"},
            {"assessment_id": "assessment-1", "amount": "2.00", "source_id": "payment-2"},
        ))
        self.assertEqual(tuple(payment["amount"] for payment in payments), ("3.00", "2.00"))
        self.assertEqual(book.assessments[0]["balance"], "5.00")


if __name__ == "__main__":
    unittest.main()
