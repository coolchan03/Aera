"""Report customisation options for the financial reporting workspace (Section 17).

Rough draft. It checks a customisation payload before it reaches the report
endpoints and separates what the endpoints already honour from what the spec
asks for but nothing reads yet. It computes no figures.
"""

from __future__ import annotations

from datetime import date

BASES = ("", "cash", "accrual")
COLUMNS = (None, "month", "quarter", "year")
COMPARE = (None, "prior_year")
MAX_ACCOUNTS = 500

# Options the existing report endpoints already take (P&L and Balance Sheet).
SUPPORTED = {
    "start_date", "end_date", "as_of_date", "basis", "class_id", "job_id",
    "columns", "compare", "hide_zero", "accounts",
}
# Spec options with no backend filter yet: accepted, reported back, not applied.
PLANNED = {"customer_id", "vendor_id", "location_id", "department_id", "formulas", "notes"}


def _id(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive whole number")
    return value


def _day(name: str, value) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError:
        raise ValueError(f"{name} must be a YYYY-MM-DD date") from None


def normalize(options: dict) -> dict:
    """Check and tidy the options. Returns {"applied": {...}, "planned": [...]}.

    Raises ValueError for an unknown key, a bad value, or an end date before
    the start date. Planned options are listed, not applied."""
    if not isinstance(options, dict):
        raise ValueError("options must be an object")
    unknown = set(options) - SUPPORTED - PLANNED
    if unknown:
        raise ValueError(f"unknown option(s): {', '.join(sorted(unknown))}")

    applied: dict = {}
    if "start_date" in options or "end_date" in options:
        start = _day("start_date", options.get("start_date"))
        end = _day("end_date", options.get("end_date"))
        if end < start:
            raise ValueError("end_date is before start_date")
        applied["start_date"], applied["end_date"] = start, end
    if "as_of_date" in options:
        applied["as_of_date"] = _day("as_of_date", options["as_of_date"])
    if "basis" in options:
        if options["basis"] not in BASES:
            raise ValueError("basis must be cash, accrual, or the company default")
        applied["basis"] = options["basis"]
    for key in ("class_id", "job_id"):
        if options.get(key) is not None:
            applied[key] = _id(key, options[key])
    if "columns" in options:
        if options["columns"] not in COLUMNS:
            raise ValueError("columns must be month, quarter, or year")
        applied["columns"] = options["columns"]
    if "compare" in options:
        if options["compare"] not in COMPARE:
            raise ValueError("compare must be prior_year or omitted")
        applied["compare"] = options["compare"]
    if "hide_zero" in options:
        applied["hide_zero"] = bool(options["hide_zero"])
    if options.get("accounts") is not None:
        accounts = options["accounts"]
        if not isinstance(accounts, list) or len(accounts) > MAX_ACCOUNTS:
            raise ValueError(f"accounts must be a list of up to {MAX_ACCOUNTS} ids")
        applied["accounts"] = [_id("accounts", a) for a in accounts]

    planned = sorted(k for k in options if k in PLANNED)
    return {"applied": applied, "planned": planned}


# Dimensions the ledger can already filter on, and the transaction-line
# column each uses. Location and department have no model yet.
DIMENSION_COLUMNS = {
    "class_id": "class_id",
    "job_id": "job_id",
    "customer_id": "customer_id",
    "vendor_id": "vendor_id",
}
NOT_MODELLED = {"location_id", "department_id"}


def dimension_status(options: dict) -> dict:
    """For each dimension the caller named: "column" (a ledger column exists,
    a future filter can read it), "missing" (no model yet), or "unknown"."""
    out = {}
    for key in ("class_id", "job_id", "customer_id", "vendor_id", "location_id", "department_id"):
        if key not in options:
            continue
        if key in DIMENSION_COLUMNS:
            out[key] = "column"
        elif key in NOT_MODELLED:
            out[key] = "missing"
        else:
            out[key] = "unknown"
    return out


def to_query(applied: dict) -> dict:
    """The applied options as endpoint query parameters, as the report
    endpoints read them. Lists are comma-separated; booleans are "true"."""
    params = {}
    for key, value in applied.items():
        if value is None or value == "":
            continue
        if key == "accounts":
            params[key] = ",".join(str(a) for a in value)
        elif key == "hide_zero":
            if value:
                params[key] = "true"
        else:
            params[key] = str(value)
    return params
