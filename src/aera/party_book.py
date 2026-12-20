"""Customer and vendor contact records, plus invoice, bill, payment and deposit entry.

Records only. Nothing here posts to a ledger: every document, payment and deposit carries
LEDGER_NOTE until native posting exists. Balances come from ReceivablesBook (receivables.py
settlement rules); this module adds no balance arithmetic.

Parties are stored in the "parties" record group; documents and payments in "receivables".
Every refusal raises RecordError with a message the UI shows verbatim, and nothing is saved.
"""
import re
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from aera.ar_ap import BookError, ReceivablesBook
from aera.company_records import load_state, update_group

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
    clean = validate_party(fields)

    def mutate(parties):
        parties = list(parties)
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
        value = Decimal(str(amount).strip())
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
    return Decimal(str(text).strip())


def _next_doc_id(book, kind):
    documents = book.to_dict()["documents"]
    taken = {d["id"] for d in documents}
    number = 1 + sum(1 for d in documents if d["kind"] == kind)
    while True:
        candidate = f"{_DOC_PREFIX[kind]}-{number:04d}"
        if candidate not in taken:
            return candidate
        number += 1


def parse_terms(terms, posted_on):
    """Normalised terms text and the due date they give (YYYY-MM-DD), or (“”, “”) when there are none.
    Understood: Net N (whole days), a plain non-negative whole day count, and Due on receipt."""
    clean = " ".join(str(terms or "").split())
    if not clean:
        return "", ""
    lowered = clean.lower()
    start = date.fromisoformat(str(posted_on).strip())
    if lowered in ("due on receipt", "upon receipt"):
        return clean, start.isoformat()
    match = re.fullmatch(r"net\s+(\d+)", lowered) or re.fullmatch(r"(\d+)", lowered)
    if match:
        return clean, (start + timedelta(days=int(match.group(1)))).isoformat()
    raise RecordError(f"terms {clean!r} are not understood; use Net 30, Due on receipt, or a number of days")


def _clean_lines(total, lines):
    """Validate optional line items. Returns ((description, Decimal amount), ...) or raises RecordError."""
    if not isinstance(lines, (list, tuple)):
        raise RecordError("lines must be a list of description and amount pairs")
    if not lines:
        raise RecordError("lines are empty; give at least one line or leave lines out")
    out = []
    for entry in lines:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise RecordError("each line needs a description and an amount")
        description = str(entry[0] or "").strip()
        if not description or len(description) > 200:
            raise RecordError("each line description must be 1 to 200 characters")
        problem = _amount_problems(entry[1])
        if problem:
            raise RecordError(f"line {description!r}: {problem[0]}")
        out.append((description, _amount(entry[1])))
    total_lines = sum((amount for _description, amount in out), Decimal("0"))
    if total_lines != total:
        raise RecordError(f"lines add up to {total_lines} but the total is {total}; difference {total - total_lines}")
    return tuple(out)


def create_document(store, kind, party_id, amount, posted_on, terms=None, due_on=None, lines=None,
                    tax_rate_id=None, purchase_tax_percent=None, purchase_tax_account_id=None,
                    purchase_tax_source=None):
    """Create an invoice (AR, for a customer) or a bill (AP, for a vendor). Not posted to any ledger.

    terms blank uses the party's default terms. due_on in YYYY-MM-DD must be on or after posted_on;
    when it is blank it is worked out from the terms. lines (description, amount) pairs must add up
    to the total (the subtotal when tax is given). tax_rate_id applies a saved active sales tax rate
    to an invoice only: amount is the subtotal, the saved total is subtotal plus tax. A customer with
    a valid exemption certificate refuses a tax rate. purchase_tax_percent, purchase_tax_account_id
    and purchase_tax_source apply to a bill only: the percent is typed by the user (above 0, at most
    100, at most four decimals), the source note is required, amount is the subtotal and the total is
    subtotal plus tax rounded half-up to cents. Returns the saved document id, which is also its
    number (INV-0001, BILL-0001, ...)."""
    if kind not in _DOC_PREFIX:
        raise RecordError("document kind must be invoice or bill")
    parties = list_parties(store)
    problems = _document_problems(parties, kind, party_id, amount, posted_on)
    if problems:
        raise RecordError("; ".join(problems))
    posted = str(posted_on).strip()
    party = next(p for p in parties if p["id"] == party_id)
    chosen_terms = str(terms or "").strip() or str(party.get("default_terms", "") or "").strip()
    clean_terms, computed_due = parse_terms(chosen_terms, posted)
    chosen_due = str(due_on or "").strip()
    if chosen_due:
        if _date_problems(chosen_due):
            raise RecordError("due date must be YYYY-MM-DD")
        if chosen_due < posted:
            raise RecordError("due date cannot be before the document date")
        final_due = chosen_due
    else:
        final_due = computed_due
    subtotal = _amount(amount)
    total = subtotal
    tax_rate_id = str(tax_rate_id or "").strip()
    tax_rate = None
    tax_amount = None
    if tax_rate_id:
        from aera import sales_tax_store
        if kind != "AR":
            raise RecordError("sales tax applies to invoices only; bills cannot carry a tax rate")
        try:
            tax_rate = sales_tax_store.get_rate(store, tax_rate_id)
        except sales_tax_store.SalesTaxStoreError as error:
            raise RecordError(str(error)) from None
        if not tax_rate["active"]:
            raise RecordError(f"Sales tax rate {tax_rate['name']!r} is not active")
        try:
            exemption = sales_tax_store.customer_exempt_on(store, party_id, posted)
        except sales_tax_store.SalesTaxStoreError as error:
            raise RecordError(str(error)) from None
        if exemption is not None:
            raise RecordError(f"this customer has sales tax exemption certificate {exemption['certificate']!r} "
                              "on file; leave the tax rate blank")
        try:
            _sub, tax_value, total_value = sales_tax_store.tax_for(subtotal, tax_rate["rate_percent"])
        except sales_tax_store.SalesTaxStoreError as error:
            raise RecordError(str(error)) from None
        if tax_value > 0:
            tax_amount = tax_value
            total = total_value
        else:
            tax_rate = None  # a zero tax adds nothing; save the document as no tax
    purchase_percent_text = ""
    purchase_account = ""
    purchase_source = ""
    purchase_amount = None
    raw_purchase = tuple("" if value is None else str(value).strip()
                         for value in (purchase_tax_percent, purchase_tax_account_id, purchase_tax_source))
    if kind == "AR":
        if any(raw_purchase):
            raise RecordError("purchase tax applies to bills only; invoices use a saved sales tax rate")
    else:
        pct_text, acct_text, source_text = raw_purchase
        if pct_text:
            try:
                percent = Decimal(pct_text)
            except (InvalidOperation, ValueError):
                raise RecordError("purchase tax percent must be a number") from None
            if not percent.is_finite() or percent <= 0 or percent > 100:
                raise RecordError("purchase tax percent must be above 0 and at most 100")
            if percent.as_tuple().exponent < -4:
                raise RecordError("purchase tax percent can have at most four decimal places")
            if not source_text:
                raise RecordError("purchase tax needs a source note for the rate")
            if len(source_text) > 200:
                raise RecordError("purchase tax source can be at most 200 characters")
            if not acct_text:
                raise RecordError("purchase tax needs an account")
            if len(acct_text) > 128:
                raise RecordError("purchase tax account is too long")
            tax_value = (subtotal * percent / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if tax_value > 0:
                purchase_amount = tax_value
                total = subtotal + tax_value
                purchase_percent_text = format(percent.normalize(), "f")
                purchase_account = acct_text
                purchase_source = source_text
        elif acct_text or source_text:
            raise RecordError("purchase tax needs a percent with an account and a source")
    clean_lines = _clean_lines(subtotal, lines) if lines is not None else ()

    def mutate(book):
        doc_id = _next_doc_id(book, kind)
        try:
            book.create(kind, doc_id, party_id, total, posted, number=doc_id, terms=clean_terms,
                        due_on=final_due, lines=clean_lines,
                        subtotal=subtotal if (tax_amount is not None or purchase_amount is not None) else None,
                        tax_rate_id=tax_rate["rate_id"] if tax_amount is not None else "",
                        tax_rate_name=tax_rate["name"] if tax_amount is not None else "",
                        tax_rate_percent=str(tax_rate["rate_percent"]) if tax_amount is not None else "",
                        tax_amount=tax_amount,
                        purchase_tax_percent=purchase_percent_text,
                        purchase_tax_account_id=purchase_account,
                        purchase_tax_source=purchase_source,
                        purchase_tax_amount=purchase_amount)
        except BookError as error:
            raise RecordError(str(error)) from None
        return book, doc_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_payment(store, doc_id, amount, posted_on):
    """Apply a payment to one open invoice or bill. Refused when it exceeds the open balance."""
    problems = _amount_problems(amount) + _date_problems(posted_on)
    if problems:
        raise RecordError("; ".join(problems))
    payment_id = f"PAY-{uuid.uuid4().hex[:8]}"

    def mutate(book):
        try:
            book.pay(doc_id, payment_id, _amount(amount), on=str(posted_on).strip())
        except BookError as error:
            raise RecordError(str(error)) from None
        return book, payment_id

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_deposit(store, party_id, gross, merchant_fee, posted_on):
    """Take a customer's deposit and apply it oldest-first. Any excess is reported as unapplied."""
    parties = list_parties(store)
    problems = []
    if not party_id or not any(p["id"] == party_id and p["kind"] == "customer" for p in parties):
        problems.append("a deposit needs a customer that exists in this company")
    problems.extend(_amount_problems(gross))
    try:
        fee = Decimal(str(merchant_fee).strip() or "0")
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
            "id": doc["id"], "number": doc.get("number") or doc["id"], "kind": doc["kind"],
            "label": _KIND_LABEL[doc["kind"]],
            "party_id": doc["party"], "posted_on": doc["posted_on"], "total": doc["total"],
            "terms": doc.get("terms", ""), "due_on": doc.get("due_on", ""),
            "lines": [(line[0], str(line[1])) for line in doc.get("lines", [])],
            "credits": [(credit[0], str(credit[1])) for credit in doc.get("credits", [])],
            "refunds": [(row[0], row[1], str(row[2])) for row in doc.get("refunds", [])],
            "credit_dates": {credit[0]: credit[2] for credit in doc.get("credits", [])
                             if len(credit) > 2 and credit[2]},
            "refund_dates": {row[0]: row[3] for row in doc.get("refunds", [])
                             if len(row) > 3 and row[3]},
            "subtotal": doc.get("subtotal") or doc["total"],
            "tax_rate_id": doc.get("tax_rate_id", ""), "tax_rate_name": doc.get("tax_rate_name", ""),
            "tax_rate_percent": doc.get("tax_rate_percent", ""), "tax_amount": doc.get("tax_amount", "0.00"),
            "purchase_tax_percent": doc.get("purchase_tax_percent", ""),
            "purchase_tax_account_id": doc.get("purchase_tax_account_id", ""),
            "purchase_tax_source": doc.get("purchase_tax_source", ""),
            "purchase_tax_amount": doc.get("purchase_tax_amount", "0.00"),
            "balance": str(book.balance(doc["id"])), "status": book.status(doc["id"]),
            "ledger": ledger_label(link),
            "native_transaction_id": link.native_transaction_id if link else "",
        })
    return sorted(rows, key=lambda r: (r["posted_on"], r["id"]))


def record_credit(store, doc_id, amount, posted_on=None):
    """Apply a credit memo to one open invoice (CM- id) or bill (BC- id), reducing its balance. Refused
    when the amount is not positive with at most two decimal places, the document is unknown, or the
    credit would exceed the open balance. Nothing is saved on refusal."""
    problems = _amount_problems(amount)
    if problems:
        raise RecordError("; ".join(problems))
    value = _amount(amount)
    if value.as_tuple().exponent < -2:
        raise RecordError("amount can have at most two decimal places")
    if posted_on is not None and str(posted_on).strip():
        date_problems = _date_problems(posted_on)
        if date_problems:
            raise RecordError("; ".join(date_problems))

    posted_on_text = str(posted_on).strip() if posted_on is not None and str(posted_on).strip() else ""

    def mutate(book):
        entry = next((d for d in book.to_dict()["documents"] if d["id"] == doc_id), None)
        if entry is None:
            raise RecordError(f"unknown document {doc_id!r}")
        prefix = "CM-" if entry["kind"] == "AR" else "BC-"
        credit_id = f"{prefix}{uuid.uuid4().hex[:8]}"
        try:
            book.credit(doc_id, credit_id, value, on=posted_on_text)
        except (BookError, ValueError) as error:
            raise RecordError(str(error)) from None
        return book, {"credit_id": credit_id, "amount": value, "doc_id": doc_id,
                      "posted_on": posted_on_text}

    return update_group(store, "receivables", ReceivablesBook, mutate)


def record_refund(store, doc_id, payment_id, amount, posted_on, refund_id=None):
    """Record a refund of part or all of a saved payment on one invoice or bill. Refused when the
    payment is unknown, the amount exceeds the unrefunded payment, or the date is invalid. Nothing
    is saved on refusal. A refund of a customer payment reopens the invoice; a refund of a vendor
    bill payment reopens the bill."""
    problems = _amount_problems(amount) + _date_problems(posted_on)
    if not str(payment_id or "").strip():
        problems.append("payment is required")
    if problems:
        raise RecordError("; ".join(problems))
    value = _amount(amount)
    if value.as_tuple().exponent < -2:
        raise RecordError("amount can have at most two decimal places")
    chosen_id = str(refund_id or "").strip() or f"REF-{uuid.uuid4().hex[:8]}"

    def mutate(book):
        try:
            book.refund(doc_id, str(payment_id).strip(), chosen_id, value, on=str(posted_on).strip())
        except (BookError, ValueError) as error:
            raise RecordError(str(error)) from None
        return book, {"refund_id": chosen_id, "payment_id": str(payment_id).strip(),
                      "amount": value, "doc_id": doc_id, "posted_on": str(posted_on).strip()}

    return update_group(store, "receivables", ReceivablesBook, mutate)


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
    credits = [{"doc_id": doc["id"], "credit_id": credit[0], "amount": str(credit[1])}
               for doc in documents for credit in doc.get("credits", [])]
    refunds = []
    for doc in documents:
        for row in doc.get("refunds", []):
            refund_id, payment_id, amount = row[0], row[1], row[2]
            on = row[3] if len(row) > 3 else ""
            link = links.get(f"{doc['id']}/{refund_id}")
            refunds.append({"doc_id": doc["id"], "refund_id": refund_id, "payment_id": payment_id,
                            "amount": str(amount), "posted_on": on, "ledger": ledger_label(link),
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
            {"id": d["id"], "number": d.get("number") or d["id"], "kind": d["kind"],
             "label": _KIND_LABEL[d["kind"]], "posted_on": d["posted_on"], "total": d["total"],
             "terms": d.get("terms", ""), "due_on": d.get("due_on", ""),
             "lines": [(line[0], str(line[1])) for line in d.get("lines", [])],
             "subtotal": d.get("subtotal") or d["total"],
             "tax_rate_id": d.get("tax_rate_id", ""), "tax_rate_name": d.get("tax_rate_name", ""),
             "tax_rate_percent": d.get("tax_rate_percent", ""), "tax_amount": d.get("tax_amount", "0.00"),
             "purchase_tax_percent": d.get("purchase_tax_percent", ""),
             "purchase_tax_account_id": d.get("purchase_tax_account_id", ""),
             "purchase_tax_source": d.get("purchase_tax_source", ""),
             "purchase_tax_amount": d.get("purchase_tax_amount", "0.00"),
             "balance": str(book.balance(d["id"])), "status": book.status(d["id"]),
             "ledger": ledger_label(links.get(d["id"]))}
            for d in documents],
        "payments": sorted(payments, key=lambda p: (p["posted_on"], p["payment_id"])),
        "credits": credits,
        "refunds": sorted(refunds, key=lambda r: (r["posted_on"], r["refund_id"])),
        "deposits": deposit_rows,
        "ledger": LEDGER_NOTE,
    }
