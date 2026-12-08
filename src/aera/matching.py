"""Deterministic review candidates for imported bank activity."""
from datetime import date
from decimal import Decimal, InvalidOperation


class MatchError(ValueError):
    pass


def _amount(value):
    if not isinstance(value, str):
        raise MatchError("Amounts must be exact decimal strings.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise MatchError("Amount is invalid.") from error
    if not result.is_finite():
        raise MatchError("Amount must be finite.")
    return result


def candidate_matches(import_row, records):
    if not isinstance(import_row, dict) or not isinstance(import_row.get("date"), str):
        raise MatchError("Imported row must contain a date string.")
    try:
        imported_date = date.fromisoformat(import_row["date"])
    except ValueError as error:
        raise MatchError("Imported date is invalid.") from error
    imported_amount = _amount(import_row.get("amount"))
    result = []
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not isinstance(record.get("date"), date):
            raise MatchError("Candidate records are malformed.")
        if record["date"] == imported_date and _amount(record.get("amount")) == imported_amount:
            result.append(record["id"])
    return tuple(result)
