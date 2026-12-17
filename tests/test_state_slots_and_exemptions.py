import unittest
from datetime import date
from decimal import Decimal

from aera.state_slots import (ExemptionRecord, FilingRecord, MISSING, StateSlot, StateSlotError, state_slot)


class StateSlotTests(unittest.TestCase):
    def test_state_withholding_and_unemployment_are_missing_unless_sourced(self):
        slot = state_slot("ZZ", "withholding", 2026)
        self.assertIs(slot.rate, MISSING)
        self.assertIs(slot.wage_base, MISSING)
        self.assertEqual(slot.status, "missing: not sourced")

    def test_unknown_kind_is_rejected(self):
        with self.assertRaises(StateSlotError):
            state_slot("ZZ", "income_tax_brackets", 2026)


class FilingHistoryTests(unittest.TestCase):
    def test_filing_record_keeps_exact_amount_and_period(self):
        rec = FilingRecord("ZZ", "withholding", 2026, 1, Decimal("250.00"), date(2026, 2, 15))
        self.assertEqual(rec.amount, Decimal("250.00"))
        with self.assertRaises(StateSlotError):
            FilingRecord("ZZ", "withholding", 2026, 13, Decimal("1"), date(2026, 2, 15))


class ExemptionTests(unittest.TestCase):
    def test_exemption_requires_a_reason_and_certificate_reference(self):
        rec = ExemptionRecord("CUST-1", "resale", "Synthetic resale certificate 1", date(2026, 1, 1))
        self.assertEqual(rec.reason, "resale")
        with self.assertRaises(StateSlotError):
            ExemptionRecord("CUST-1", "", "ref", date(2026, 1, 1))
        with self.assertRaises(StateSlotError):
            ExemptionRecord("CUST-1", "resale", "", date(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
