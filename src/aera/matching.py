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
        imported_date = date.fromisoformat(import_row["date"].strip())
    except ValueError as error:
        raise MatchError("Imported date is invalid.") from error
    imported_amount = _amount(import_row.get("amount"))
    result = []
    seen_ids = set()
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not isinstance(record.get("date"), date):
            raise MatchError("Candidate records are malformed.")
        candidate_id = record["id"].strip()
        if not candidate_id:
            raise MatchError("Candidate ID is required.")
        if candidate_id in seen_ids:
            raise MatchError("Candidate IDs must be unique.")
        seen_ids.add(candidate_id)
        if record["date"] == imported_date and _amount(record.get("amount")) == imported_amount:
            result.append(candidate_id)
    return tuple(result)


def review_match(import_row, records):
    """Return exact candidates with an explicit review status and confidence."""
    candidates = candidate_matches(import_row, records)
    if not candidates:
        status, confidence = "no_match", "0.00"
    elif len(candidates) == 1:
        status, confidence = "exact", "1.00"
    else:
        status, confidence = "manual_review", "0.50"
    return {"status": status, "confidence": confidence, "candidates": candidates}
