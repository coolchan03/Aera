import unittest
from decimal import Decimal as D

from aera.assets import Asset, add_improvement, AssetError


def asset(**kw):
    base = dict(asset_id="A1", description="Synthetic laptop", acquisition_date="2026-01-10",
                placed_in_service="2026-01-15", cost=D("1000.00"), depreciable=True,
                depreciable_reason="Equipment with a useful life over one year", business_use_pct=D("100"))
    base.update(kw)
    return Asset(**base)


class AssetRegisterTests(unittest.TestCase):
    def test_valid_asset_is_created(self):
        self.assertEqual(asset().cost_basis, D("1000.00"))

    def test_depreciable_flag_requires_a_reason_either_way(self):
        with self.assertRaises(AssetError):
            asset(depreciable_reason="")
        land = asset(asset_id="L1", depreciable=False, depreciable_reason="Land is not depreciable")
        self.assertFalse(land.depreciable)

    def test_placed_in_service_cannot_precede_acquisition(self):
        with self.assertRaises(AssetError):
            asset(placed_in_service="2026-01-01")

    def test_business_use_must_be_between_zero_and_one_hundred(self):
        for bad in (D("-1"), D("100.01")):
            with self.subTest(pct=bad), self.assertRaises(AssetError):
                asset(business_use_pct=bad)

    def test_improvement_adds_to_cost_basis_and_keeps_history(self):
        improved = add_improvement(asset(), improvement_id="I1", date="2026-03-01", amount="250.00")
        self.assertEqual(improved.cost_basis, D("1250.00"))
        self.assertEqual(improved.cost, D("1000.00"))
        self.assertEqual([i.improvement_id for i in improved.improvements], ["I1"])

    def test_improvement_before_placed_in_service_or_duplicate_is_rejected(self):
        with self.assertRaises(AssetError):
            add_improvement(asset(), "I1", "2026-01-12", "10.00")
        once = add_improvement(asset(), "I1", "2026-03-01", "10.00")
        with self.assertRaises(AssetError):
            add_improvement(once, "I1", "2026-04-01", "10.00")

    def test_float_cost_is_rejected(self):
        with self.assertRaises(AssetError):
            asset(cost=1000.0)

    def test_business_basis_scales_by_business_use(self):
        self.assertEqual(asset(business_use_pct=D("60")).business_basis, D("600.00"))


if __name__ == "__main__":
    unittest.main()
