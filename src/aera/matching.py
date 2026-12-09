"""Deterministic review candidates for imported bank activity."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation


class MatchError(ValueError):
    pass


class MatchReviewBook:
    """Retain explicit human decisions over deterministic match candidates."""

    def __init__(self):
        self._reviews = {}
        self._selected = {}

    @property
    def reviews(self):
        return tuple(deepcopy(self._reviews[key]) for key in sorted(self._reviews))

    def review(self, review_id, import_row, records, actor, *, selected_id=None):
        if not isinstance(review_id, str) or not review_id.strip():
            raise MatchError("A match review ID is required.")
        if not isinstance(actor, str) or not actor.strip():
            raise MatchError("A match reviewer is required.")
        result = review_match(import_row, records)
        if len(result["candidates"]) > 1 and selected_id is None:
            raise MatchError("Ambiguous matches require an explicit candidate selection.")
        if selected_id is not None:
            if not isinstance(selected_id, str) or selected_id.strip() not in result["candidates"]:
                raise MatchError("Selected match is not a candidate.")
            selected_id = selected_id.strip()
        key = review_id.strip()
        record = {"review_id": key, "actor": actor.strip(),
                  "status": result["status"], "confidence": result["confidence"],
                  "candidates": result["candidates"], "selected_id": selected_id}
        prior = self._reviews.get(key)
        if prior is not None and prior != record:
            raise MatchError("Match review ID was already recorded with different content.")
        if selected_id is not None:
            owner = self._selected.get(selected_id)
            if owner is not None and owner != key:
                raise MatchError("Candidate is already selected by another match review.")
            self._selected[selected_id] = key
        self._reviews[key] = record
        return deepcopy(record)

    def review_batch(self, reviews):
        """Record multiple match reviews atomically."""
        if not isinstance(reviews, (tuple, list)) or not reviews:
            raise MatchError("A nonempty match review batch is required.")
        allowed = {"review_id", "import_row", "records", "actor", "selected_id"}
        original_reviews = deepcopy(self._reviews)
        original_selected = dict(self._selected)
        try:
            recorded = []
            for values in reviews:
                if not isinstance(values, dict) or set(values) - allowed:
                    raise MatchError("Match review batch fields are invalid.")
                recorded.append(self.review(values.get("review_id"), values.get("import_row"),
                                           values.get("records"), values.get("actor"),
                                           selected_id=values.get("selected_id")))
        except Exception:
            self._reviews = original_reviews
            self._selected = original_selected
            raise
        return tuple(recorded)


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
    if not isinstance(records, (tuple, list)):
        raise MatchError("Candidate records must be a sequence.")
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
