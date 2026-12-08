import unittest
from datetime import date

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


if __name__ == "__main__":
    unittest.main()
