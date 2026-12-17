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


_HEX64 = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class W9Record:
    """W-9 document status for one vendor. Stores no tax id; at most a masked last four digits."""
    vendor_id: str
    status: str  # "requested", "received" or "missing"
    requested_on: str
    received_on: str = ""
    document_sha256: str = ""
    last_four: str = ""


def _iso(value, label):
    from datetime import date
    try:
        date.fromisoformat(value)
    except (TypeError, ValueError):
        raise VendorError(f"{label} must be an ISO date") from None


def w9_request(vendor_id, requested_on, previous=None):
    if previous is not None and previous.status != "missing":
        raise VendorError(f"cannot request a W-9 while it is {previous.status!r}")
    _iso(requested_on, "requested_on")
    return W9Record(vendor_id=vendor_id, status="requested", requested_on=requested_on)


def w9_receive(record, received_on, document_sha256, last_four=None):
    if record.status != "requested":
        raise VendorError(f"a W-9 can only be received after it is requested, not {record.status!r}")
    _iso(received_on, "received_on")
    if (not isinstance(document_sha256, str) or len(document_sha256) != 64
            or not set(document_sha256) <= _HEX64):
        raise VendorError("document_sha256 must be a 64-character lowercase hex digest")
    if last_four is not None and (len(last_four) != 4 or not last_four.isdigit()):
        raise VendorError("only a masked last four digits may be stored, never a full tax id")
    return W9Record(vendor_id=record.vendor_id, status="received",
                    requested_on=record.requested_on, received_on=received_on,
                    document_sha256=document_sha256, last_four=last_four or "")


def w9_mark_missing(record, on):
    if record.status != "requested":
        raise VendorError(f"only a requested W-9 can be marked missing, not {record.status!r}")
    _iso(on, "on")
    return W9Record(vendor_id=record.vendor_id, status="missing",
                    requested_on=record.requested_on)
