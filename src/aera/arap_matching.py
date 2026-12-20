"""Service-level matching of a bank payment to open saved invoices or bills.

Uses aera.matching.find_matches. Matching never changes a balance or posts to the ledger;
the caller records the chosen payment through party_book after review.
"""
from decimal import Decimal, InvalidOperation

from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state
from aera.matching import find_matches


class MatchingError(ValueError):
    pass


def open_documents(store, kind=None):
    """Saved open documents as matching items with the live balance as amount."""
    if kind not in (None, "AR", "AP"):
        raise MatchingError("kind must be AR, AP or blank.")
    book = load_state(store).get("receivables") or ReceivablesBook()
    rows = []
    for doc in book.to_dict()["documents"]:
        if kind is not None and doc["kind"] != kind:
            continue
        balance = book.balance(doc["id"])
        if balance <= 0:
            continue
        rows.append({"id": doc["id"], "kind": doc["kind"], "amount": balance,
                     "date": doc.get("due_on") or doc["posted_on"],
                     "posted_on": doc["posted_on"], "party": doc["party"]})
    return tuple(rows)


def match_open_items(store, amount, posted_on, kind, window_days=7):
    """MatchResult (none, unique or competing) for an exact payment amount and kind."""
    try:
        value = Decimal(str(amount).strip())
    except (InvalidOperation, ValueError):
        raise MatchingError("amount must be a number.") from None
    if not value.is_finite() or value <= 0:
        raise MatchingError("amount must be positive.")
    try:
        return find_matches(value, posted_on, open_documents(store, kind), kind, window_days)
    except (TypeError, ValueError) as error:
        raise MatchingError(str(error)) from None


def match_candidates(store, amount, posted_on, window_days=7):
    """Rows for a review screen: one match attempt for customer receipts (AR) and one for
    vendor payments (AP). Each row carries status and candidate ids; no candidate is chosen."""
    return {"AR": match_open_items(store, amount, posted_on, "AR", window_days),
            "AP": match_open_items(store, amount, posted_on, "AP", window_days)}
