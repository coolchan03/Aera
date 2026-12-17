import unittest
from decimal import Decimal

from aera.job_costing import JobCostError, JobLedger, issue_material


class JobLedgerTests(unittest.TestCase):
    def test_costs_accumulate_by_job_and_category_exactly(self):
        ledger = JobLedger().add_cost("J1", "labor", Decimal("120.25")).add_cost("J1", "labor", Decimal("0.75"))
        ledger = ledger.add_cost("J1", "materials", Decimal("50.00"))
        self.assertEqual(ledger.job_total("J1"), Decimal("171.00"))
        self.assertEqual(ledger.by_category("J1"), {"labor": Decimal("121.00"), "materials": Decimal("50.00")})

    def test_ledger_is_immutable(self):
        base = JobLedger()
        base.add_cost("J1", "labor", Decimal("1.00"))
        self.assertEqual(base.job_total("J1"), Decimal("0"))

    def test_float_and_negative_cost_rejected(self):
        with self.assertRaises(JobCostError):
            JobLedger().add_cost("J1", "labor", 1.0)
        with self.assertRaises(JobCostError):
            JobLedger().add_cost("J1", "labor", Decimal("-1"))


class MaterialValuationTests(unittest.TestCase):
    LOTS = ((Decimal("10"), Decimal("2.00")), (Decimal("10"), Decimal("3.00")))

    def test_fifo_consumes_oldest_lot_first_and_labels_method(self):
        result = issue_material(self.LOTS, Decimal("15"), "fifo")
        self.assertEqual(result.method, "FIFO (caller-declared)")
        self.assertEqual(result.cost, Decimal("35.00"))
        self.assertEqual(result.remaining, ((Decimal("5"), Decimal("3.00")),))

    def test_weighted_average_is_exact_to_declared_places(self):
        result = issue_material(self.LOTS, Decimal("15"), "weighted_average")
        self.assertEqual(result.method, "weighted average (caller-declared)")
        self.assertEqual(result.cost, Decimal("37.50"))
        self.assertEqual(result.remaining_cost, Decimal("12.50"))

    def test_issue_beyond_available_quantity_is_rejected(self):
        with self.assertRaises(JobCostError):
            issue_material(self.LOTS, Decimal("21"), "fifo")

    def test_unknown_method_is_rejected(self):
        with self.assertRaises(JobCostError):
            issue_material(self.LOTS, Decimal("1"), "lifo")


if __name__ == "__main__":
    unittest.main()
