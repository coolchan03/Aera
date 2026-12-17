import unittest
from decimal import Decimal

from aera.leases import LeaseError, LeaseInputs, LeaseRules, classify_lease

RULES = LeaseRules(
    rule_reference="Caller-supplied policy memo 2026-01 (synthetic)",
    term_fraction_threshold=Decimal("0.75"),
    pv_fraction_threshold=Decimal("0.90"),
)


def inputs(**changes):
    base = dict(lease_id="L1", term_months=60, economic_life_months=100,
                pv_of_payments=Decimal("500"), fair_value=Decimal("1000"),
                transfers_ownership=False, purchase_option_reasonably_certain=False)
    base.update(changes)
    return LeaseInputs(**base)


class LeaseClassificationTests(unittest.TestCase):
    def test_no_criterion_met_is_operating_with_rule_reference(self):
        result = classify_lease(inputs(), RULES)
        self.assertEqual(result.classification, "operating")
        self.assertEqual(result.criteria_met, ())
        self.assertEqual(result.rule_reference, RULES.rule_reference)

    def test_term_criterion_uses_caller_threshold(self):
        result = classify_lease(inputs(term_months=80), RULES)  # 0.80 >= 0.75
        self.assertEqual(result.classification, "finance")
        self.assertEqual(result.criteria_met, ("term",))

    def test_present_value_criterion_is_exact(self):
        result = classify_lease(inputs(pv_of_payments=Decimal("900.00")), RULES)  # equals 0.90
        self.assertEqual(result.criteria_met, ("present_value",))

    def test_ownership_transfer_or_certain_purchase_option_is_finance(self):
        self.assertEqual(classify_lease(inputs(transfers_ownership=True), RULES).criteria_met, ("ownership_transfer",))
        self.assertEqual(classify_lease(inputs(purchase_option_reasonably_certain=True), RULES).criteria_met,
                         ("purchase_option",))

    def test_missing_rule_reference_is_rejected(self):
        with self.assertRaises(LeaseError):
            LeaseRules("", Decimal("0.75"), Decimal("0.90"))

    def test_float_inputs_and_zero_economic_life_are_rejected(self):
        with self.assertRaises(LeaseError):
            classify_lease(inputs(pv_of_payments=500.0), RULES)
        with self.assertRaises(LeaseError):
            classify_lease(inputs(economic_life_months=0), RULES)


if __name__ == "__main__":
    unittest.main()
