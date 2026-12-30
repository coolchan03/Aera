"""Sales receipts (a sale paid on the spot) and late-payment finance charges.

Both are ordinary invoices in the books: a receipt is an invoice paid in full the same day, and a finance
charge is a new invoice to the customer who is late. So they show in statements, aging, sales by customer,
sales tax figures and cash-basis reports without anything special."""
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from aera import arap_posting, itemized_documents
from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera.ui import entry_service, services

CENT = Decimal("0.01")
CHARGES = "finance_charges"


def _account(workspace, text, types, what):
    wanted = str(text).strip().lower()
    found = [a for a in entry_service.accounts(workspace)
             if wanted and wanted in (a[0].lower(), a[1].lower()) and str(a[2]).upper() in types]
    if len(found) != 1:
        choices = sorted(name for _i, name, kind in entry_service.accounts(workspace) if str(kind).upper() in types)
        raise ValueError(f"{what}: type one of these account names: {', '.join(choices) or 'none yet'}.")
    return found[0][0]


def _customer(workspace, name):
    wanted = str(name).strip().lower()
    for party in services.list_parties(workspace):
        if party["kind"] == "customer" and party["name"].lower() == wanted:
            return party["id"]
    raise ValueError(f"There is no customer called {name!r}. Add them under Customers and vendors first "
                     "(a customer called Cash sales works for walk-ins).")


def _can_post(workspace):
    services._post_refusal_guard(workspace)
    services.require(workspace, "records")
    services.require(workspace, "post")


def receipt_fields(workspace, header, lines):
    """The invoice a receipt makes. header: customer, date, deposit account, tax rate, tax account."""
    customer, day, deposit_to, rate, tax_account = (list(header) + [""] * 5)[:5]
    out = []
    for description, account, quantity, price, item in ((list(line) + [""] * 5)[:5] for line in lines):
        if not any((description, account, quantity, price, item)):
            continue
        out.append({"description": description or item,
                    "account_id": _account(workspace, account, ("INCOME",), "Income account"),
                    "quantity": quantity or "1", "unit_price": price, "item_id": item.strip(),
                    "taxable": bool(Decimal(str(rate).strip() or "0"))})
    if not out:
        raise ValueError("Enter at least one item sold.")
    fields = {"kind": "AR", "party_id": _customer(workspace, customer), "posted_on": str(day).strip(),
              "due_date": str(day).strip(), "terms": "Paid at sale", "lines": out,
              "tax_rate": str(rate).strip() or "0", "memo": "Sales receipt"}
    if Decimal(fields["tax_rate"] or "0"):
        fields["tax_account"] = _account(workspace, tax_account, ("LIABILITY",), "Sales tax account")
    return fields, _account(workspace, deposit_to, ("BANK", "CASH", "ASSET"), "Deposit to")


def record_receipt(workspace, header, lines):
    """Invoice, post, record payment in full and post it. Returns (document number, total)."""
    _can_post(workspace)
    fields, deposit = receipt_fields(workspace, header, lines)
    store = CompanyStore(workspace.path)
    total = Decimal(itemized_documents.preview(fields)["total"])
    if total <= 0:
        raise ValueError("The receipt total must be more than zero.")
    doc_id = itemized_documents.approve_document(store, fields)
    try:
        services.post_document(workspace, doc_id)
    except Exception:
        # Nothing reached the books, so take the invoice back out and leave no trace of a half sale.
        itemized_documents.void_document(store, doc_id, "The sales receipt could not be posted")
        raise
    payment_id = f"REC-{uuid.uuid4().hex[:8]}"
    services.record_payment_as(workspace, doc_id, f"{total:.2f}", fields["posted_on"], payment_id)
    arap_posting.set_deposit_account(store, payment_id, deposit)
    try:
        services.post_payment(workspace, doc_id, payment_id)
    except Exception as error:
        raise ValueError(f"The sale was recorded as {doc_id} but its payment is not in the ledger yet: {error} "
                         f"Post payment {payment_id} from Invoices and bills.") from None
    return doc_id, total


def late_charges(workspace, terms):
    """[(customer id, invoice id, days, open balance, charge)] for posted invoices past due by more than the
    grace days. terms: as of date, annual rate %, grace days, minimum charge per customer, income account."""
    as_of, rate, grace, _minimum, _account_name = (list(terms) + [""] * 5)[:5]
    day = date.fromisoformat(str(as_of).strip())
    rate, grace = Decimal(str(rate).strip() or "0"), int(str(grace).strip() or "0")
    if not 0 < rate <= 100 or grace < 0:
        raise ValueError("Give a yearly rate above 0 (in percent) and zero or more grace days.")
    store = CompanyStore(workspace.path)
    state = load_state(store)
    book = state.get("receivables") or ReceivablesBook()
    links = arap_posting.links_from_state(state)
    documents = {d["id"]: d for d in book.to_dict()["documents"]}
    through, charge_documents = {}, set()
    for record in state.get(CHARGES, []):
        if record["document"] in documents:  # a voided charge can be made again
            charge_documents.add(record["document"])
            for invoice, until in record["through"].items():
                through[invoice] = max(until, through.get(invoice, ""))
    out = []
    for doc_id, doc in documents.items():
        link = links.get(doc_id)
        if doc["kind"] != "AR" or doc_id in charge_documents or link is None or doc["posted_on"] > str(day):
            continue  # no charge on a charge, and only on invoices that are in the books
        due = date.fromisoformat((doc.get("details") or {}).get("due_date") or doc["posted_on"])
        balance = book.balance_as_of(doc_id, day.isoformat())
        if balance <= 0 or day <= due + timedelta(days=grace):
            continue
        since = max(due, date.fromisoformat(through[doc_id])) if doc_id in through else due
        days = (day - since).days
        charge = (balance * rate / 100 * days / 365).quantize(CENT, rounding=ROUND_HALF_UP)
        if days > 0 and charge > 0:
            out.append((doc["party"], doc_id, days, balance, charge))
    return sorted(out)


def apply_late_charges(workspace, terms):
    """One finance charge invoice per late customer, posted. Returns the document numbers."""
    _can_post(workspace)
    found = late_charges(workspace, terms)
    as_of, _rate, _grace, minimum, account_name = (list(terms) + [""] * 5)[:5]
    account = _account(workspace, account_name, ("INCOME",), "Finance charge income account")
    minimum = Decimal(str(minimum).strip() or "0")
    store = CompanyStore(workspace.path)
    made = []
    for party in dict.fromkeys(row[0] for row in found):
        mine = [row for row in found if row[0] == party]
        lines = [{"description": f"Finance charge on {invoice}, {days} days", "account_id": account,
                  "quantity": "1", "unit_price": f"{charge:.2f}"} for _p, invoice, days, _b, charge in mine]
        short = minimum - sum(row[4] for row in mine)
        if short > 0:
            lines.append({"description": "Minimum finance charge", "account_id": account, "quantity": "1",
                          "unit_price": f"{short:.2f}"})
        doc_id = itemized_documents.approve_document(store, {
            "kind": "AR", "party_id": party, "posted_on": str(as_of).strip(), "due_date": str(as_of).strip(),
            "lines": lines, "tax_rate": "0", "memo": "Finance charge"})
        try:
            services.post_document(workspace, doc_id)
        except Exception:
            itemized_documents.void_document(store, doc_id, "The finance charge could not be posted")
            raise
        record = {"document": doc_id, "through": {row[1]: str(as_of).strip() for row in mine}}
        update_group(store, CHARGES, list, lambda rows, r=record: (rows + [r], None))
        made.append(doc_id)
    return made
