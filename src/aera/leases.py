"""Lease classification helper with caller-supplied inputs and caller-supplied rules.

No threshold or rule text is built in. The caller supplies the thresholds and a rule
reference; the output names that reference so the result can be audited. This is not an
accounting-standard determination and it does not create journal entries.
"""
from dataclasses import dataclass
from decimal import Decimal


class LeaseError(ValueError):
    pass


def _fraction(value, name):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
        raise LeaseError(f"{name} must be a non-negative finite Decimal")
    return value


@dataclass(frozen=True)
class LeaseRules:
    rule_reference: str
    term_fraction_threshold: Decimal
    pv_fraction_threshold: Decimal

    def __post_init__(self):
        if not self.rule_reference or not self.rule_reference.strip():
            raise LeaseError("a rule reference is required")
        _fraction(self.term_fraction_threshold, "term_fraction_threshold")
        _fraction(self.pv_fraction_threshold, "pv_fraction_threshold")


@dataclass(frozen=True)
class LeaseInputs:
    lease_id: str
    term_months: int
    economic_life_months: int
    pv_of_payments: Decimal
    fair_value: Decimal
    transfers_ownership: bool
    purchase_option_reasonably_certain: bool


@dataclass(frozen=True)
class LeaseClassification:
    lease_id: str
    classification: str
    criteria_met: tuple
    rule_reference: str


def classify_lease(lease, rules):
    if not isinstance(lease.term_months, int) or isinstance(lease.term_months, bool) or lease.term_months <= 0:
        raise LeaseError("term_months must be a positive integer")
    if not isinstance(lease.economic_life_months, int) or isinstance(lease.economic_life_months, bool) \
            or lease.economic_life_months <= 0:
        raise LeaseError("economic_life_months must be a positive integer")
    pv = _fraction(lease.pv_of_payments, "pv_of_payments")
    fair = _fraction(lease.fair_value, "fair_value")
    if fair == 0:
        raise LeaseError("fair_value must be positive")
    met = []
    if Decimal(lease.term_months) / Decimal(lease.economic_life_months) >= rules.term_fraction_threshold:
        met.append("term")
    if pv / fair >= rules.pv_fraction_threshold:
        met.append("present_value")
    if lease.transfers_ownership:
        met.append("ownership_transfer")
    if lease.purchase_option_reasonably_certain:
        met.append("purchase_option")
    return LeaseClassification(lease.lease_id, "finance" if met else "operating", tuple(met),
                               rules.rule_reference)
