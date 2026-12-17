"""State withholding/unemployment slots and filing history. Values are MISSING unless sourced.

Only the user-supplied 51-row base sales-tax table is a rate source in this project; no
state withholding or unemployment rate is entered here. Exemptions require a reason.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from aera.tax_rules import MISSING

KINDS = ("withholding", "unemployment")


class StateSlotError(ValueError):
    pass


@dataclass(frozen=True)
class StateSlot:
    jurisdiction: str
    kind: str
    tax_year: int
    rate: object
    wage_base: object
    status: str


def state_slot(jurisdiction, kind, tax_year):
    if kind not in KINDS:
        raise StateSlotError(f"unknown slot kind {kind!r}")
    if not jurisdiction:
        raise StateSlotError("jurisdiction is required")
    return StateSlot(jurisdiction, kind, tax_year, MISSING, MISSING, "missing: not sourced")


@dataclass(frozen=True)
class FilingRecord:
    jurisdiction: str
    kind: str
    tax_year: int
    period: int
    amount: Decimal
    filed_on: date

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0:
            raise StateSlotError("amount must be a non-negative finite Decimal")
        if not 1 <= self.period <= 12:
            raise StateSlotError("period must be 1 to 12")
        if self.kind not in KINDS:
            raise StateSlotError(f"unknown kind {self.kind!r}")


@dataclass(frozen=True)
class ExemptionRecord:
    customer_id: str
    reason: str
    certificate_reference: str
    effective_on: date

    def __post_init__(self):
        if not self.reason or not self.reason.strip():
            raise StateSlotError("an exemption requires a reason")
        if not self.certificate_reference or not self.certificate_reference.strip():
            raise StateSlotError("an exemption requires a certificate reference")


STATE_JURISDICTIONS = (
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA", "KS",
    "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY",
    "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC",
)


def state_research_status():
    """Per-jurisdiction status of the 2026 state withholding and unemployment research. No state
    primary source has been read in full in this project yet, so every value is MISSING."""
    reason = "primary government source not read in full; value not entered"
    return [
        {
            "jurisdiction": code,
            "withholding_rate": MISSING,
            "ui_rate": MISSING,
            "ui_wage_base": MISSING,
            "status": "draft, not verified for filing",
            "reason": reason,
        }
        for code in STATE_JURISDICTIONS
    ]
