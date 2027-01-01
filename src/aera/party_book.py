"""Customer and vendor contact records, plus invoice, bill, payment and deposit entry.

Records only. Nothing here posts to a ledger: every document, payment and deposit carries
LEDGER_NOTE until native posting exists. Balances come from ReceivablesBook (receivables.py
settlement rules); this module adds no balance arithmetic.

Parties are stored in the "parties" record group; documents and payments in "receivables".
Every refusal raises RecordError with a message the UI shows verbatim, and nothing is saved.
"""
from aera import amounts
import json
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from aera import list_history, list_status, security
from aera.account_merge import HISTORY, swap
from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import load_state, update_group
from aera.records_store import decode_records, encode_records

from aera.arap_posting import (DEPOSIT_PREFIX, PENDING as LEDGER_NOTE, ArapPostingError, DepositNeedsReview,
                               deposit_facts, ledger_label, links_from_state, read_links)


PARTY_KINDS = {"customer": "AR", "vendor": "AP"}
_DOC_PREFIX = {"AR": "INV", "AP": "BILL"}
_KIND_LABEL = {"AR": "Invoice", "AP": "Bill"}
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE = re.compile(r"^[0-9+()\-. ]{7,30}$")
_OPEN_UNTIL = "9999-12-31"  # balances are independent of the as-of date; only totals are read


class RecordError(ValueError):
    pass


def _text(fields, key, limit):
    value = str(fields.get(key, "") or "").strip()
    if len(value) > limit:
        raise RecordError(f"{key} is longer than {limit} characters")
    return value


def _yes_no(fields):
    text = str(fields.get("form_1099", "") or "").strip().lower()
    if text not in ("", "yes", "no"):
        raise RecordError("1099 vendor must be yes, no or empty")
    return "yes" if text == "yes" else ""


def _w9_date(fields):
    text = str(fields.get("w9_received", "") or "").strip()
    if text:
        try:
            text = date.fromisoformat(text).isoformat()
        except ValueError:
            raise RecordError("give the W-9 date as YYYY-MM-DD") from None
    return text


def party_problems(fields):
    """Every problem with a contact record, as readable sentences. Empty when it is valid."""
    problems = []
    if fields.get("kind") not in PARTY_KINDS:
        problems.append("kind must be customer or vendor")
    name = str(fields.get("name", "") or "").strip()
    if not name:
        problems.append("name is required")
    email = str(fields.get("email", "") or "").strip()
    if email and not _EMAIL.match(email):
        problems.append("email does not look like an address")
    phone = str(fields.get("phone", "") or "").strip()
    if phone and not _PHONE.match(phone):
        problems.append("phone may contain only digits and + ( ) - . and spaces")
    return problems


def validate_party(fields):
    problems = party_problems(fields)
    if problems:
        raise RecordError("; ".join(problems))
    return {
        "kind": fields["kind"],
        "name": _text(fields, "name", 200),
        "address": _text(fields, "address", 300),
        "email": _text(fields, "email", 200),
        "phone": _text(fields, "phone", 30),
        "default_terms": _text(fields, "default_terms", 100),
        "ship_to": _text(fields, "ship_to", 300),
        "price_level": _text(fields, "price_level", 50),
        "sales_rep": _text(fields, "sales_rep", 100),
        "form_1099": _yes_no(fields),
        "w9_received": _w9_date(fields),
    }


def list_parties(store):
    parties = list(load_state(store).get("parties", []))
    return sorted(parties, key=lambda p: (p["kind"], p["name"].lower(), p["id"]))


def _party(parties, party_id):
    for party in parties:
        if party["id"] == party_id:
            return party
    raise RecordError("choose a customer or vendor that exists in this company")


def save_party(store, fields, party_id=None):
    """Create (party_id None) or edit a contact. A party's kind cannot change once saved."""
    security.permit(store.path, "records")
    clean = validate_party(fields)

    def mutate(parties):
        parties = list(parties)
        wanted = clean["name"].strip().casefold()
        before = next((p for p in parties if p["id"] == party_id), None)
        renamed = before is None or before["name"].strip().casefold() != wanted
        if renamed and any(p["id"] != party_id and p["kind"] == clean["kind"] and p["name"].strip().casefold() == wanted
                           for p in parties):
            raise RecordError(f"there is already a {clean['kind']} called {clean['name']!r}; "
                              "use that one or give this one a different name")
        if party_id is None:
            record = dict(clean, id=str(uuid.uuid4()))
            parties.append(record)
            return parties, record
        index = next((i for i, p in enumerate(parties) if p["id"] == party_id), None)
        if index is None:
            raise RecordError("that customer or vendor no longer exists")
        if parties[index]["kind"] != clean["kind"]:
            raise RecordError("a customer cannot become a vendor or the reverse; create a new record")
        parties[index] = dict(clean, id=party_id)
        return parties, parties[index]

    return update_group(store, "parties", list, mutate)


def merge_parties(store, source, target):
    """Move every document, payment, deposit and estimate from source to target, then remove source."""
    security.permit(store.path, "records")
    parties = {p["id"]: p for p in list_parties(store)}
    if source == target or source not in parties or target not in parties:
        raise RecordError("choose two different contacts of this company to merge")
    if parties[source]["kind"] != parties[target]["kind"]:
        raise RecordError("a customer and a vendor cannot be merged")
    if target in list_status.inactive(store, "parties"):
        raise RecordError("the contact to keep is inactive; make it active first")
    data = json.loads(encode_records(load_state(store)))
    data["parties"] = [p for p in data["parties"] if p["id"] != source]
    data.get("list_status", {}).get("parties", {}).pop(source, None)
    for group in data:
        if group not in HISTORY:
            data[group] = swap(data[group], source, target)
    data["list_history"] = list_history.extended(data.get("list_history"), store.path, "contact", [(parties[source]["name"], f"merged into {parties[target]['name']}")])
    store.save_records(encode_records(decode_records(json.dumps(data))))


def _document_problems(parties, kind, party_id, amount, posted_on):
    problems = []
    if not party_id:
        problems.append("party is required")
    elif not any(p["id"] == party_id for p in parties):
        problems.append("party does not exist in this company")
    else:
        party = next(p for p in parties if p["id"] == party_id)
        if PARTY_KINDS.get(party["kind"]) != kind:
            problems.append("an invoice needs a customer and a bill needs a vendor")
    problems.extend(_amount_problems(amount))
    problems.extend(_date_problems(posted_on))
    return problems


def _amount_problems(amount):
    if not str(amount or "").strip():
        return ["amount is missing"]
    try:
        value = Decimal(amounts.plain(amount))
    except (InvalidOperation, ValueError):
        return ["amount must be a number"]
    if not value.is_finite():
        return ["amount must be a finite number"]
    if value == 0:
        return ["amount must not be zero"]
    if value < 0:
        return ["amount must not be negative"]
    return []


def _date_problems(value):
    text = str(value or "").strip()
    if not text:
        return ["date is missing"]
    try:
        date.fromisoformat(text)
    except ValueError:
        return ["date must be YYYY-MM-DD"]
    return []


def _amount(text):
    return Decimal(amounts.plain(text))


def _next_doc_id(book, kind):
    documents = book.to_dict()["documents"]
    taken = {d["id"] for d in documents}
    number = 1 + sum(1 for d in documents if d["kind"] == kind)
    while True:
        candidate = f"{_DOC_PREFIX[kind]}-{number:04d}"
        if candidate not in taken:
            return candidate
        number += 1


def refuse_closed(store, posted_on):
    """A record dated in a closed period could never reach the ledger, so it is not saved at all."""
    closed = store.read().closed_through
    try:
        day = date.fromisoformat(str(posted_on).strip())
    except ValueError:
        return  # the date checks report a bad date
    if closed is not None and day <= closed:
        raise RecordError(f"{day} is in a closed period (closed through {closed}). Nothing was saved.")


def create_document(store, kind, party_id, amount, posted_on):
    """Create an invoice (AR, for a customer) or a bill (AP, for a vendor). Not posted to any ledger."""
    security.permit(store.path, "records")
    if kind not in _DOC_PREFIX:
        raise RecordError("document kind must be invoice or bill")
    parties = list_parties(store)
    problems = _document_problems(parties, kind, party_id, amount, posted_on)
    if party_id in list_status.inactive(store, "parties"):
        problems.append("that contact is inactive; make it active first")
    if problems:
        raise RecordError("; ".join(problems))
    refuse_closed(store, posted_on)

    def mutate(book):
        doc_id = _next_doc_id(book, kind)
        try:
            book.create(kind, doc_id, party_id, _amount(amount), str(posted_on).strip())
        except BookError as error:
            raise RecordError(str(error)) from None
        return book, doc_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_payment(store, doc_id, amount, posted_on, *, payment_id=""):
    """Apply a payment to one open invoice or bill. Refused when it exceeds the open balance."""
    security.permit(store.path, "records")
    problems = _amount_problems(amount) + _date_problems(posted_on)
    if problems:
        raise RecordError("; ".join(problems))
    refuse_closed(store, posted_on)
    payment_id = payment_id or f"PAY-{uuid.uuid4().hex[:8]}"

    def mutate(book):
        try:
            book.pay(doc_id, payment_id, _amount(amount), on=str(posted_on).strip())
        except BookError as error:
            raise RecordError(str(error)) from None
        return book, payment_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_adjustment(store, kind, doc_id, amount, posted_on, payment_id=""):
    """A credit note (kind "credit") or a refund of one payment (kind "refund"). Returns its id."""
    security.permit(store.path, "records")
    problems = _amount_problems(amount) + _date_problems(posted_on)
    if problems:
        raise RecordError("; ".join(problems))
    refuse_closed(store, posted_on)
    identity = f"{'CRD' if kind == 'credit' else 'RFD'}-{uuid.uuid4().hex[:8]}"

    def mutate(book):
        try:
            if kind == "credit":
                book.credit(doc_id, identity, _amount(amount))
            else:
                book.refund(doc_id, payment_id, identity, _amount(amount))
        except BookError as error:
            raise RecordError(str(error)) from None
        return book, identity

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_deposit(store, party_id, gross, merchant_fee, posted_on):
    """Take a customer's deposit and apply it oldest-first. Any excess is reported as unapplied."""
    security.permit(store.path, "records")
    parties = list_parties(store)
    problems = []
    if not party_id or not any(p["id"] == party_id and p["kind"] == "customer" for p in parties):
        problems.append("a deposit needs a customer that exists in this company")
    problems.extend(_amount_problems(gross))
    try:
        fee = Decimal(amounts.plain(merchant_fee) or "0")
        if not fee.is_finite() or fee < 0:
            problems.append("merchant fee must be zero or positive")
        elif problems == [] and fee > _amount(gross):
            problems.append("merchant fee cannot exceed the gross deposit")
    except (InvalidOperation, ValueError):
        problems.append("merchant fee must be a number")
    problems.extend(_date_problems(posted_on))
    if problems:
        raise RecordError("; ".join(problems))
    deposit_id = f"DEP-{uuid.uuid4().hex[:8]}"

    def mutate(book):
        try:
            result = book.deposit(party_id, _amount(gross), fee, deposit_id, on=str(posted_on).strip())
        except (BookError, ValueError) as error:
            raise RecordError(str(error)) from None
        return book, {"deposit_id": deposit_id, "fee": result["fee"],
                      "applied": [(a, str(v)) for a, v in result["allocations"]],
                      "unapplied": result["unapplied"]}

    return update_group(store, "receivables", ReceivablesBook, mutate)


def list_documents(store, kind=None):
    """Invoices and bills from the saved book, with live balances. Each row says it is not posted."""
    book = load_state(store).get("receivables") or ReceivablesBook()
    links = read_links(store)
    rows = []
    for doc in book.to_dict()["documents"]:
        if kind is not None and doc["kind"] != kind:
            continue
        link = links.get(doc["id"])
        rows.append({
            "id": doc["id"], "kind": doc["kind"], "label": _KIND_LABEL[doc["kind"]],
            "party_id": doc["party"], "posted_on": doc["posted_on"], "total": doc["total"],
            "balance": str(book.balance(doc["id"])), "status": book.status(doc["id"]),
            "ledger": ledger_label(link),
            "native_transaction_id": link.native_transaction_id if link else "",
        })
    return sorted(rows, key=lambda r: (r["posted_on"], r["id"]))


def party_history(store, party_id):
    """One party's documents, payments and deposits, with the open balance from the saved book."""
    state = load_state(store)
    parties = list(state.get("parties", []))
    party = next((p for p in parties if p["id"] == party_id), None)
    if party is None:
        raise RecordError("that customer or vendor does not exist")
    book = state.get("receivables") or ReceivablesBook()
    kind = PARTY_KINDS[party["kind"]]
    data = book.to_dict()
    documents = [d for d in data["documents"] if d["party"] == party_id]
    links = links_from_state(state)
    payments = []
    for doc in documents:
        for payment_id, amount, on in doc["payments"]:
            if payment_id.startswith(DEPOSIT_PREFIX):
                continue  # deposit applications are shown and posted as deposits
            link = links.get(f"{doc['id']}/{payment_id}")
            payments.append({"doc_id": doc["id"], "payment_id": payment_id, "posted_on": on,
                             "amount": amount, "ledger": ledger_label(link),
                             "native_transaction_id": link.native_transaction_id if link else ""})
    deposits = [f for f in data["fees"] if f["party"] == party_id]
    deposit_rows = []
    corrections = list(state.get("deposit_corrections") or [])
    replaced = {r["replaces_deposit_id"]: r["replaced_by_deposit_id"] for r in corrections}
    replaces = {r["replaced_by_deposit_id"]: r["replaces_deposit_id"] for r in corrections}
    for f in deposits:
        link = links.get(f"deposit:{f['deposit_id']}")
        reason = ""
        review = False
        if f["deposit_id"] in replaced:
            # The saved deposit is left as it was; its history says it was reversed and by which deposit.
            deposit_rows.append({"deposit_id": f["deposit_id"], "fee": f["fee"], "posted_on": f["on"],
                                 "ledger": f"reversed and replaced by {replaced[f['deposit_id']]}",
                                 "reason": "", "needs_review": False, "correctable": False,
                                 "replaces_deposit_id": "",
                                 "native_transaction_id": link.native_transaction_id if link else ""})
            continue
        if link is None or not link.native_transaction_id:
            try:
                deposit_facts(store, f["deposit_id"])
            except ArapPostingError as error:
                reason = str(error).replace(" Nothing was posted.", "")
                review = isinstance(error, DepositNeedsReview)
        label = ledger_label(link)
        if reason:
            label = f"{'needs review' if review else LEDGER_NOTE}: {reason}"
        deposit_rows.append({"deposit_id": f["deposit_id"], "fee": f["fee"], "posted_on": f["on"],
                             "ledger": label, "reason": reason, "needs_review": review,
                             "correctable": review, "replaces_deposit_id": replaces.get(f["deposit_id"], ""),
                             "native_transaction_id": link.native_transaction_id if link else ""})
    open_items = book.summary(kind, _OPEN_UNTIL).get(party_id)
    return {
        "party": party,
        "open_balance": open_items["total"] if open_items else Decimal("0"),
        "documents": [
            {"id": d["id"], "label": _KIND_LABEL[d["kind"]], "posted_on": d["posted_on"], "total": d["total"],
             "balance": str(book.balance(d["id"])), "status": book.status(d["id"]),
             "ledger": ledger_label(links.get(d["id"]))}
            for d in documents],
        "payments": sorted(payments, key=lambda p: (p["posted_on"], p["payment_id"])),
        "deposits": deposit_rows,
        "ledger": LEDGER_NOTE,
    }
