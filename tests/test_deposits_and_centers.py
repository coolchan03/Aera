import unittest
from decimal import Decimal

from aera.receivables import allocate_deposit, party_center


OPEN = [
    {"id": "INV-2", "party": "cust-1", "balance": Decimal("40.00"), "date": "2026-02-10"},
    {"id": "INV-1", "party": "cust-1", "balance": Decimal("100.00"), "date": "2026-01-05"},
    {"id": "INV-9", "party": "cust-2", "balance": Decimal("30.00"), "date": "2026-01-20"},
]


class DepositTests(unittest.TestCase):
    def test_deposit_applies_oldest_first_with_partial_last_item(self):
        result = allocate_deposit(Decimal("120.00"), OPEN, party="cust-1")
        applied = {a.item_id: a.amount for a in result.allocations}
        self.assertEqual(applied, {"INV-1": Decimal("100.00"), "INV-2": Decimal("20.00")})
        self.assertEqual(result.unapplied, Decimal("0.00"))

    def test_merchant_fee_does_not_reduce_applied_amount(self):
        result = allocate_deposit(Decimal("100.00"), OPEN, party="cust-1",
                               merchant_fee=Decimal("3.00"))
        self.assertEqual(result.fee, Decimal("3.00"))
        self.assertEqual(sum(a.amount for a in result.allocations), Decimal("100.00"))
        self.assertEqual(result.unapplied, Decimal("0.00"))

    def test_overpayment_is_held_as_unapplied_credit(self):
        result = allocate_deposit(Decimal("200.00"), OPEN, party="cust-1")
        total = sum((a.amount for a in result.allocations), Decimal("0"))
        self.assertEqual(total, Decimal("140.00"))
        self.assertEqual(result.unapplied, Decimal("60.00"))

    def test_only_matching_party_items_are_used(self):
        result = allocate_deposit(Decimal("30.00"), OPEN, party="cust-2")
        self.assertEqual([a.item_id for a in result.allocations], ["INV-9"])

    def test_fee_larger_than_gross_is_rejected(self):
        with self.assertRaises(ValueError):
            allocate_deposit(Decimal("5.00"), OPEN, party="cust-1",
                          merchant_fee=Decimal("6.00"))

    def test_float_amount_is_rejected(self):
        with self.assertRaises(TypeError):
            allocate_deposit(120.0, OPEN, party="cust-1")


class PartyCenterTests(unittest.TestCase):
    def test_summary_totals_and_aging_buckets(self):
        as_of = "2026-03-31"
        summary = party_center("cust-1", OPEN, as_of=as_of, buckets=(30, 60))
        self.assertEqual(summary.total, Decimal("140.00"))
        self.assertEqual(summary.buckets["0-30"], Decimal("0.00"))
        self.assertEqual(summary.buckets["31-60"], Decimal("40.00"))
        self.assertEqual(summary.buckets["61+"], Decimal("100.00"))

    def test_credits_reduce_totals(self):
        items = OPEN + [{"id": "CR-1", "party": "cust-1",
                         "balance": Decimal("-15.00"), "date": "2026-03-01"}]
        summary = party_center("cust-1", items, as_of="2026-03-31", buckets=(30, 60))
        self.assertEqual(summary.total, Decimal("125.00"))

    def test_items_after_as_of_are_excluded(self):
        summary = party_center("cust-1", OPEN, as_of="2026-01-31", buckets=(30,))
        self.assertEqual(summary.total, Decimal("100.00"))
