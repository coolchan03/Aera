"""Open vendor bills for a pay-bills screen.

Reads only saved records: open bills and their balances come from aera.party_book (which uses
the ReceivablesBook settlement rules). No balance arithmetic happens here and nothing is posted
by this module; payments are saved and posted through aera.ui.services.
"""
from decimal import Decimal, InvalidOperation

from aera import party_book


class PayBillsError(ValueError):
    """Refused with a reason. Nothing was changed when this is raised."""


def _items(store):
    """(vendors by id, open bill rows) from the saved records."""
    try:
        parties = party_book.list_parties(store)
        documents = party_book.list_documents(store, "AP")
    except party_book.RecordError as error:
        raise PayBillsError(str(error)) from None
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise PayBillsError(f"saved records cannot be read: {error}") from None
    names = {party["id"]: party["name"] for party in parties if party.get("kind") == "vendor"}
    rows = []
    for doc in documents:
        try:
            balance = Decimal(str(doc["balance"]))
        except (KeyError, TypeError, InvalidOperation, ValueError):
            raise PayBillsError("a saved bill has a balance that cannot be read.") from None
        if not balance.is_finite():
            raise PayBillsError("a saved bill has a balance that cannot be read.")
        if balance <= 0:
            continue
        vendor_id = doc["party_id"]
        rows.append({
            "id": doc["id"], "number": doc["number"], "vendor_id": vendor_id,
            "vendor_name": names.get(vendor_id, "(vendor not found)"),
            "posted_on": doc["posted_on"], "due_on": doc.get("due_on", ""),
            "total": str(doc["total"]), "balance": str(balance),
            "posted": bool(doc.get("native_transaction_id")),
            "native_transaction_id": doc.get("native_transaction_id", ""),
            "ledger": doc.get("ledger", ""),
        })
    rows.sort(key=lambda row: (row["due_on"] or "9999-12-31", row["number"]))
    return rows


def open_bills(store):
    """Saved vendor bills with an open balance above zero, sorted by due date then number."""
    return _items(store)


def bill_detail(store, doc_id):
    """One open vendor bill row. Refuses when no open bill has that id or number."""
    wanted = str(doc_id or "").strip()
    for row in _items(store):
        if row["id"] == wanted or row["number"] == wanted:
            return row
    raise PayBillsError("No open bill with that number. Nothing was paid.")


def bill_payments(store, doc_id):
    """Saved payments on one bill (not deposit applications), with their ledger state."""
    row = bill_detail(store, doc_id)
    try:
        history = party_book.party_history(store, row["vendor_id"])
    except party_book.RecordError as error:
        raise PayBillsError(str(error)) from None
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise PayBillsError(f"saved records cannot be read: {error}") from None
    return [{"payment_id": payment["payment_id"], "posted_on": payment["posted_on"],
             "amount": str(payment["amount"]), "ledger": payment["ledger"],
             "posted": bool(payment.get("native_transaction_id")),
             "native_transaction_id": payment.get("native_transaction_id", "")}
            for payment in history["payments"] if payment["doc_id"] == row["id"]]
