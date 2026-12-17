import unittest
from decimal import Decimal

from aera.job_costing import JobCostError, UNSUPPORTED_METHODS, issue_material


class UnsupportedInventoryMethodTests(unittest.TestCase):
    def test_lifo_and_specific_identification_are_explicitly_unsupported(self):
        self.assertIn("lifo", UNSUPPORTED_METHODS)
        self.assertIn("specific_identification", UNSUPPORTED_METHODS)
        lots = ((Decimal("1"), Decimal("1.00")),)
        for method in ("lifo", "specific_identification"):
            with self.assertRaises(JobCostError) as cm:
                issue_material(lots, Decimal("1"), method)
            self.assertIn("unsupported", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
