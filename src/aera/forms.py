"""Structural validation of payee (1099-style) records. This checks form only: it does NOT claim
IRS acceptance, form-version correctness or filing readiness (see MILESTONES M17)."""
import re
from dataclasses import dataclass
from decimal import Decimal

REQUIRED = ("payee_name", "tin", "address_line", "city", "state", "zip_code")
TIN = re.compile(r"^(\d{3}-\d{2}-\d{4}|\d{2}-\d{7}|\d{9})$")
ZIP = re.compile(r"^\d{5}(-\d{4})?$")
STATE = re.compile(r"^[A-Z]{2}$")


@dataclass(frozen=True)
class Issue:
    code: str
    detail: str


def validate_payee_record(record):
    issues = []
    for name in REQUIRED:
        if not str(record.get(name, "")).strip():
            issues.append(Issue("missing_field", name))
    tin = str(record.get("tin", ""))
    if tin.strip() and not TIN.match(tin):
        issues.append(Issue("tin_format", "TIN must be 9 digits as SSN (###-##-####), EIN (##-#######) or plain"))
    elif "tin" in record and not tin.strip():
        issues.append(Issue("tin_format", "TIN is empty"))
    state, zip_code = str(record.get("state", "")), str(record.get("zip_code", ""))
    if state and not STATE.match(state):
        issues.append(Issue("state_format", "state must be a two-letter code"))
    if zip_code and not ZIP.match(zip_code):
        issues.append(Issue("zip_format", "ZIP must be 5 digits or ZIP+4"))
    year = record.get("tax_year")
    if not isinstance(year, int) or isinstance(year, bool) or not 2000 <= year <= 2100:
        issues.append(Issue("tax_year", "tax year must be an integer between 2000 and 2100"))
    amounts = record.get("box_amounts") or {}
    if not amounts:
        issues.append(Issue("no_amounts", "no reportable amounts"))
    for box, amount in amounts.items():
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
            issues.append(Issue("amount_invalid", f"box {box}: amount must be a non-negative Decimal"))
    return issues
