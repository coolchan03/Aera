"""Sales tax from the user-supplied base state rate table only.
Local rates, nexus, product taxability and filing are NOT modelled; results say so explicitly."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

from aera.state_rates import base_state_rate, StateRateError

CENT = Decimal("0.01")


class SalesTaxError(ValueError):
    pass


@dataclass(frozen=True)
class SalesTax:
    jurisdiction: str
    rate_percent: Decimal
    taxable_amount: Decimal
    tax: Decimal
    total: Decimal
    exemption_reason: str
    local_tax_applied: bool
    basis: str


def calculate_sales_tax(amount, jurisdiction, exempt=False, exemption_reason=""):
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise SalesTaxError("amount must be a decimal string or Decimal")
    value = Decimal(amount)
    if not value.is_finite() or value <= 0:
        raise SalesTaxError("amount must be positive and finite")
    if exempt and not exemption_reason.strip():
        raise SalesTaxError("an exemption requires a stated reason")
    try:
        rate = base_state_rate(jurisdiction)
    except StateRateError as error:
        raise SalesTaxError(str(error)) from None
    tax = Decimal("0.00") if exempt else (value * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return SalesTax(jurisdiction, rate, value, tax, value + tax, exemption_reason if exempt else "",
                    False, "base state rate only")
