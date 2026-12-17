"""Vendor W-9 / 1099 tracking. The reporting threshold is an input with a stated source; never hard-coded."""
from dataclasses import dataclass
from decimal import Decimal


class VendorError(ValueError):
    pass


@dataclass(frozen=True)
class Vendor:
    vendor_id: str
    name: str
    w9_on_file: bool
    eligible_1099: bool
    eligibility_reason: str

    def __post_init__(self):
        if self.eligible_1099 and not self.eligibility_reason:
            raise VendorError("1099 eligibility requires a stated reason")


def vendors_needing_w9(vendors, paid, threshold, threshold_source):
    """Eligible vendors with no W-9 whose paid total exceeds the supplied threshold."""
    if not threshold_source:
        raise VendorError("threshold requires a stated source (rule year/authority)")
    if not isinstance(threshold, Decimal) or not threshold.is_finite() or threshold < 0:
        raise VendorError("threshold must be a non-negative Decimal")
    return [v for v in vendors
            if v.eligible_1099 and not v.w9_on_file and paid.get(v.vendor_id, Decimal("0")) > threshold]
