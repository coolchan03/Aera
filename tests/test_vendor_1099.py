import unittest
from decimal import Decimal as D

from aera.vendors import Vendor, vendors_needing_w9, VendorError


def v(vendor_id, w9=False, eligible=True, reason="independent contractor"):
    return Vendor(vendor_id, "Synthetic " + vendor_id, w9_on_file=w9, eligible_1099=eligible,
                  eligibility_reason=reason if eligible is not None else None)


class Vendor1099Tests(unittest.TestCase):
    def test_vendor_over_threshold_without_w9_is_flagged(self):
        flagged = vendors_needing_w9([v("A"), v("B", w9=True)],
                                     paid={"A": D("900.00"), "B": D("900.00")},
                                     threshold=D("600.00"), threshold_source="user-supplied for tax year 2026")
        self.assertEqual([x.vendor_id for x in flagged], ["A"])

    def test_vendor_at_or_below_threshold_is_not_flagged(self):
        flagged = vendors_needing_w9([v("A")], paid={"A": D("599.99")},
                                     threshold=D("600.00"), threshold_source="s")
        self.assertEqual(flagged, [])

    def test_ineligible_vendor_is_never_flagged(self):
        flagged = vendors_needing_w9([v("A", eligible=False, reason="corporation")], paid={"A": D("5000")},
                                     threshold=D("600"), threshold_source="s")
        self.assertEqual(flagged, [])

    def test_threshold_requires_a_stated_source(self):
        with self.assertRaises(VendorError):
            vendors_needing_w9([v("A")], paid={"A": D("1")}, threshold=D("600"), threshold_source="")

    def test_eligible_flag_requires_a_reason(self):
        with self.assertRaises(VendorError):
            Vendor("X", "Synthetic X", w9_on_file=False, eligible_1099=True, eligibility_reason="")


if __name__ == "__main__":
    unittest.main()
