"""Sales receipts (a sale paid on the spot) and late-payment finance charges.

Both are ordinary invoices in the books: a receipt is an invoice paid in full the same day, and a finance
charge is a new invoice to the customer who is late. So they show in statements, aging, sales by customer,
sales tax figures and cash-basis reports without anything special."""
from aera import amounts
import io
import csv
import uuid
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from aera import arap_posting, itemized_documents
from aera.ar_ap import ReceivablesBook
from aera.company_records import load_state, update_group
from aera.storage import CompanyStore
from aera import terms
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
    buyer = next((p for p in services.list_parties(workspace)
                  if p["kind"] == "customer" and p["name"].lower() == str(customer).strip().lower()), None)
    for description, account, quantity, price, item in ((list(line) + [""] * 5)[:5] for line in lines):
        if not any((description, account, quantity, price, item)):
            continue
        known = terms.product(CompanyStore(workspace.path), description or item)
        if known:  # the products list fills in what was left empty
            listed = terms.level_price(CompanyStore(workspace.path), buyer, known[0])
            price, account = str(price).strip() or listed, str(account).strip() or known[1]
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


def cancel_receipt(workspace, number, day):
    """Give a sales receipt's money back and take the sale out of income and sales tax, on one date. The receipt
    stays in the books with its refund and credit note. Returns (document number, total)."""
    _can_post(workspace)
    doc, book = _document(workspace, str(number).strip())
    payments = [payment[0] for payment in doc["payments"]]
    if doc["kind"] != "AR" or not payments or not all(p.startswith("REC-") for p in payments):
        raise ValueError(f"{doc['id']} is not a sales receipt.")
    if doc["credits"] or doc["refunds"]:
        raise ValueError(f"{doc['id']} has already been refunded or credited.")
    if book.balance(doc["id"]):
        raise ValueError(f"{doc['id']} is not fully paid; post its payment first.")
    from aera import inventory_posting
    if inventory_posting.linked_lines(doc):
        raise ValueError(f"{doc['id']} sold stock items. Use Return items, then refund the payment.")
    day = str(date.fromisoformat(str(day).strip()))
    if day < doc["posted_on"]:
        raise ValueError("The refund cannot be dated before the receipt.")
    total = sum((Decimal(payment[1]) for payment in doc["payments"]), Decimal("0"))
    for payment, amount, *_rest in doc["payments"]:
        services.refund_document(workspace, doc["id"], payment, str(amount), day)
    services.credit_document(workspace, doc["id"], f"{total:.2f}", day)
    return doc["id"], total


OPEN_COLUMNS = ("number", "date", "amount")


def is_open_list(text):
    """A CSV of unpaid invoices or bills rather than a list of names."""
    header = [h.strip().lower() for h in next(csv.reader(io.StringIO(str(text).lstrip("\ufeff"))), [])]
    return all(c in header for c in OPEN_COLUMNS) and ("customer" in header or "vendor" in header)


def import_open(workspace, text):
    """Bring over invoices and bills still unpaid at the switch. Columns: Customer or Vendor, Number, Date,
    Amount (what is still owed), optional Due date and Account. Each posts against opening equity, so leave
    receivables and payables out of Opening balances. Returns (added, already there)."""
    _can_post(workspace)
    reader = csv.DictReader(io.StringIO(str(text).lstrip("\ufeff")))
    rows = [{str(k).strip().lower(): str(v or "").strip() for k, v in row.items() if k} for row in reader]
    rows = [r for r in rows if any(r.values())]
    equity = [a for a in entry_service.accounts(workspace) if str(a[2]).upper() == "EQUITY"]
    opening = [a for a in equity if "opening" in a[1].lower()] or equity
    store = CompanyStore(workspace.path)
    book = load_state(store).get("receivables")
    taken = {(d["kind"], str((d.get("details") or {}).get("document_number") or d["id"]).casefold())
             for d in (book.to_dict()["documents"] if book else [])}
    used = {number for _kind, number in taken}  # invoices and bills share one run of numbers
    known = {(p["kind"], p["name"].casefold()): p["id"] for p in services.list_parties(workspace)}
    ready, skipped, problems = [], 0, []
    for line, row in enumerate(rows, start=2):
        try:
            kind, party_kind = ("AR", "customer") if row.get("customer") else ("AP", "vendor")
            name, number = row.get(party_kind, ""), row.get("number", "")
            if not name or not number:
                raise ValueError("give a customer or vendor and a number")
            if (kind, number.casefold()) in taken:
                skipped += 1
                continue
            if number.casefold() in used:
                raise ValueError(f"number {number} is already used by another invoice or bill; give it a different one")
            taken.add((kind, number.casefold()))
            used.add(number.casefold())
            amount = Decimal(amounts.plain(row.get("amount", "")))
            if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")):
                raise ValueError("the amount must be more than zero, in cents")
            day = date.fromisoformat(row.get("date", "")).isoformat()
            due = date.fromisoformat(row.get("due date") or day).isoformat()
            if row.get("account"):
                account = _account(workspace, row["account"], ("EQUITY",), "Account")
            elif len(opening) == 1:
                account = opening[0][0]
            else:
                raise ValueError("add an Account column naming the equity account to use")
            fields = {"kind": kind, "party_id": "", "posted_on": day, "due_date": due, "document_number": number,
                      "terms": "", "tax_rate": "0", "memo": "Brought over unpaid", "opening": True,
                      "lines": [{"description": f"Unpaid balance of {number}", "account_id": account, "quantity": "1",
                                 "unit_price": f"{amount:.2f}", "item_id": "", "taxable": False}]}
            ready.append((party_kind, name, fields))
        except (ValueError, ArithmeticError) as error:
            reason = str(error) if isinstance(error, ValueError) else "the amount is not a number"
            problems.append(f"line {line}: {reason}")
    if problems:
        raise ValueError("Nothing was imported. " + "; ".join(problems[:5]))
    added = 0
    for party_kind, name, fields in ready:
        key = (party_kind, name.casefold())
        if key not in known:
            known[key] = services.save_party(workspace, {"kind": party_kind, "name": name})["id"]
        fields["party_id"] = known[key]
        doc_id = None
        try:
            doc_id = itemized_documents.approve_document(store, fields)
            services.post_document(workspace, doc_id)
        except Exception as error:
            if doc_id:
                itemized_documents.void_document(store, doc_id, "The import could not be posted")
            raise ValueError(f"Imported {added}, then {fields['document_number']} failed: {error} "
                             "Fix it and import the file again; those already in are skipped.") from None
        added += 1
    return added, skipped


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
    book.date_adjustments(links)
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


def _document(workspace, number):
    wanted = str(number).strip().lower()
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    for doc in (book.to_dict()["documents"] if book else []):
        if doc["id"].lower() == wanted:
            return doc, book
    raise ValueError(f"There is no invoice or bill numbered {str(number)!r}.")


def write_off(workspace, number, day, expense_account):
    """Clear what a customer will never pay: a credit on the invoice, charged to a bad debt expense account."""
    _can_post(workspace)
    doc, book = _document(workspace, number)
    if doc["kind"] != "AR":
        raise ValueError("Only an invoice can be written off.")
    balance = book.balance(doc["id"])
    if balance <= 0:
        raise ValueError(f"{doc['id']} has nothing left to write off.")
    account = _account(workspace, expense_account, ("EXPENSE",), "Bad debt account")
    services.write_off_document(workspace, doc["id"], f"{balance:.2f}", str(day).strip(), account)
    return doc["id"], balance


def copy_document(workspace, number, day):
    """A new invoice or bill with the same customer or vendor and lines as an existing one, posted."""
    _can_post(workspace)
    doc, _book = _document(workspace, number)
    new_day = date.fromisoformat(str(day).strip())
    details = doc.get("details") or {}
    store = CompanyStore(workspace.path)
    if not details.get("itemized"):
        made = services.create_document(workspace, doc["kind"], doc["party"], doc["total"], str(new_day))
        made = made["id"] if isinstance(made, dict) else made
    else:
        fields = {"kind": doc["kind"], "party_id": doc["party"], "posted_on": str(new_day),
                  "lines": [{k: line[k] for k in ("description", "quantity", "unit_price", "account_id", "item_id",
                                                  "taxable") if k in line} for line in details["lines"]],
                  "discount": details.get("discount", "0"), "tax_rate": details.get("tax_rate", "0"),
                  "tax_account": details.get("tax_account", ""), "terms": details.get("terms", ""),
                  "memo": details.get("memo", "")}
        if details.get("due_date"):  # keep the same number of days to pay
            gap = date.fromisoformat(details["due_date"]) - date.fromisoformat(doc["posted_on"])
            fields["due_date"] = str(new_day + gap)
        made = itemized_documents.approve_document(store, fields)
    try:
        services.post_document(workspace, made)
    except Exception as error:
        if details.get("itemized"):  # take it back out, so a second try cannot make two
            itemized_documents.void_document(store, made, "The copy could not be posted")
            raise ValueError(f"The copy could not be posted, so it was voided: {error}") from None
        raise ValueError(f"{made} was created but is not in the ledger yet: {error}") from None
    return made


EVERY = {"week": 0, "month": 1, "quarter": 3, "year": 12}


def next_date(day, every, anchor):
    """The following date in a schedule. anchor keeps a month-end schedule on the month end."""
    if every == "week":
        return day + timedelta(days=7)
    month = day.month - 1 + EVERY[every]
    year, month = day.year + month // 12, month % 12 + 1
    last = (date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(anchor, last))


def _reversal_id(command_id):
    try:
        return str(uuid.uuid5(uuid.UUID(command_id), "reversal"))
    except ValueError:
        return ""


def enter_again(workspace, what, day):
    """Enter a memorized transaction dated day: an invoice or bill number, or the description of a journal
    entry (the latest entry with that description is repeated)."""
    wanted = str(what).strip()
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    if any(d["id"].lower() == wanted.lower() for d in (book.to_dict()["documents"] if book else [])):
        return copy_document(workspace, wanted, day)
    postings = entry_service.saved_postings(workspace)
    ids = {p["command_id"] for p in postings}
    found = [p for p in postings if p.get("description", "").strip().lower() == wanted.lower()
             and _reversal_id(p["command_id"]) not in ids]  # never repeat an entry that was voided
    if not found:
        raise ValueError(f"There is no invoice, bill or journal entry called {wanted!r}.")
    last = max(found, key=lambda p: (p["posted_on"], p["command_id"]))
    types = services.read_accounts(workspace)["types"]
    if any(types.get(a) in ("RECEIVABLE", "PAYABLE") for a, _v in last["splits"]):
        raise ValueError(f"{wanted!r} touches receivables or payables. Memorize the invoice or bill number instead.")
    lines = [(account, Decimal(value), "") for account, value in last["splits"]]
    command = entry_service.new_split_command(workspace, str(day), last["description"], lines)
    entry_service.post_command(workspace, command)
    for group in ("entry_tags", "entry_line_tags"):  # the job, project, class and fund go with it
        tags = (load_state(CompanyStore(workspace.path)).get(group) or {}).get(last["command_id"])
        if tags:
            update_group(CompanyStore(workspace.path), group, dict,
                         lambda current, tags=tags: ({**current, command.command_id: dict(tags)}, None))
    return last["description"]


def pay_bills(workspace, chosen, day, pay_from, kind="AP"):
    """Pay several bills from one account. chosen: [(bill number, amount or "" for all that is open)]."""
    _can_post(workspace)
    paid_on = str(date.fromisoformat(str(day).strip()))
    account = _account(workspace, pay_from, ("BANK", "CASH", "CREDIT") if kind == "AP" else ("BANK", "CASH", "ASSET"),
                       "Pay from" if kind == "AP" else "Deposit to")
    store = CompanyStore(workspace.path)
    links = arap_posting.read_links(store)
    ready = []
    for number, amount in chosen:
        doc, book = _document(workspace, number)
        balance = book.balance(doc["id"])
        value = Decimal(amounts.plain(amount)) if str(amount).strip() else balance
        if doc["kind"] != kind:
            raise ValueError(f"{doc['id']} is not {'a bill' if kind == 'AP' else 'an invoice'}.")
        if doc["id"] not in links:
            raise ValueError(f"{doc['id']} is not in the ledger yet. Post it first.")
        if value != round(value, 2):
            raise ValueError(f"{doc['id']}: {amount} has a fraction of a cent.")
        if not 0 < value <= balance:
            raise ValueError(f"{doc['id']}: pay more than zero and no more than the {balance:.2f} open.")
        ready.append((doc["id"], value))
    if len({number for number, _v in ready}) != len(ready):
        raise ValueError("A number is listed twice.")
    for number, value in ready:  # everything was checked first, so a mistake pays nothing
        before = load_state(store)["receivables"]
        book_type, saved = type(before), before.to_dict()
        payment_id = f"PAY-{uuid.uuid4().hex[:8]}"
        services.record_payment_as(workspace, number, f"{value:.2f}", paid_on, payment_id)
        arap_posting.set_deposit_account(store, payment_id, account)
        try:
            services.post_payment(workspace, number, payment_id)
        except Exception:
            update_group(store, "receivables", book_type, lambda _c: (book_type.from_dict(saved), None))
            raise
    return ready


def open_bills(workspace):
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    return [(d["id"], book.balance(d["id"])) for d in (book.to_dict()["documents"] if book else [])
            if d["kind"] == "AP" and book.balance(d["id"]) > 0]


def business_info(workspace):
    """The name and contact line printed on invoices and statements."""
    saved = load_state(CompanyStore(workspace.path)).get("businessinfo") or {}
    row = (list((saved.get("business") or [[]])[0]) + [""] * 4)[:4]
    name, address, phone, email = (str(v).strip() for v in row)
    name = name or CompanyStore(workspace.path).read().metadata.get("name") or workspace.path.stem
    return name, ", ".join(v for v in (name, address, phone, email) if v)


def search(workspace, text):
    """Invoices, bills, customers, vendors and ledger entries that mention text or an amount."""
    wanted = str(text).strip().lower()
    if not wanted:
        raise ValueError("Type a name, a number, an amount or a word to find.")

    def number(value):
        try:
            result = abs(Decimal(amounts.plain(value)))
        except InvalidOperation:
            return None
        return result if result.is_finite() else None

    sought = number(wanted)  # "1,200" and "$1,200" find 1200.00
    parties = services.list_parties(workspace)
    names = {p["id"]: p["name"] for p in parties}
    found = []

    def match(*values):
        return any(wanted in str(v).lower() or (sought is not None and number(v) == sought) for v in values if v)

    for p in parties:
        if match(p["name"], p.get("email"), p.get("phone"), p.get("address")):
            found.append((p["kind"].title(), "", p["name"], ""))
    state = load_state(CompanyStore(workspace.path))
    book, numbers = state.get("receivables"), state.get("bill_references") or {}
    for d in (book.to_dict()["documents"] if book else []):
        details = d.get("details") or {}
        lines = details.get("lines", [])
        name = names.get(d["party"], d["party"])
        if match(d["id"], name, d["total"], details.get("memo"), details.get("document_number"),
                 details.get("vendor_ref"), numbers.get(d["id"]),
                 *[line.get("description") for line in lines]):
            found.append(("Invoice" if d["kind"] == "AR" else "Bill", d["posted_on"], f"{d['id']} {name}",
                          f"{Decimal(d['total']):.2f}"))
    accounts = dict((i, n) for i, n, _t in entry_service.accounts(workspace))
    for p in entry_service.saved_postings(workspace):
        amount = sum((Decimal(v) for _a, v in p["splits"] if Decimal(v) > 0), Decimal("0"))
        if match(p.get("description"), f"{amount:.2f}", *[accounts.get(a) for a, _v in p["splits"]]):
            found.append(("Entry", p["posted_on"], p.get("description", ""), f"{amount:.2f}"))
    return sorted(found, key=lambda f: (f[1], f[0], f[2]))


def open_invoices_for_payment(workspace):
    book = load_state(CompanyStore(workspace.path)).get("receivables")
    return [(d["id"], book.balance(d["id"])) for d in (book.to_dict()["documents"] if book else [])
            if d["kind"] == "AR" and book.balance(d["id"]) > 0]


def opening_balances(workspace, day, equity_account, rows):
    """One journal entry that brings a new company's accounts to where they stand, against an equity account.
    rows: [(account name, balance as it reads on the statement: what you have or what you owe)]."""
    _can_post(workspace)
    types = {i: str(t).upper() for i, _n, t in entry_service.accounts(workspace)}
    equity = _account(workspace, equity_account, ("EQUITY",), "Opening balance equity account")
    lines, total, seen = [], Decimal("0"), set()
    for name, amount in rows:
        account = _account(workspace, name, ("BANK", "CASH", "ASSET", "CREDIT", "LIABILITY"), "Account")
        if account in seen:
            raise ValueError(f"{name} is listed twice.")
        seen.add(account)
        value = Decimal(amounts.plain(amount) or "0")
        if types[account] in ("CREDIT", "LIABILITY"):
            value = -value
        if value:
            lines.append((account, value, ""))
            total += value
    if not lines:
        raise ValueError("Type at least one balance.")
    if total:
        lines.append((equity, -total, ""))
    postings = entry_service.saved_postings(workspace)
    ids = {p["command_id"] for p in postings}
    if any(p.get("description") == "Opening balances" and _reversal_id(p["command_id"]) not in ids
           for p in postings):
        raise ValueError("Opening balances were already entered. Void that entry first to enter them again.")
    entry_service.post_command(workspace, entry_service.new_split_command(workspace, str(date.fromisoformat(
        str(day).strip())), "Opening balances", lines))
    return len(lines)


def take_discount(workspace, number, paid_on, expense_account):
    """An earned early-payment discount, as a credit: given on an invoice (an expense) or taken on a bill
    (income)."""
    _can_post(workspace)
    doc, book = _document(workspace, number)
    day = str(date.fromisoformat(str(paid_on).strip()))
    text = (doc.get("details") or {}).get("terms", "")
    amount = terms.early_discount(text, doc["posted_on"], day, doc["total"])
    if not 0 < amount <= book.balance(doc["id"]):
        raise ValueError(f"{doc['id']} has no discount to take on {day} (terms: {text or 'none'}).")
    if any(Decimal(value) == amount for _identity, value in doc["credits"]):
        raise ValueError(f"{doc['id']} already has a credit of {amount:.2f}.")
    account = _account(workspace, expense_account, ("EXPENSE",) if doc["kind"] == "AR" else ("INCOME",),
                       "Discounts account")
    services.write_off_document(workspace, doc["id"], f"{amount:.2f}", day, account)
    return doc["id"], amount
