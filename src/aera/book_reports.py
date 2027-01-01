"""Bookkeeping reports built from the saved postings and the receivables book: aging, open invoices and
bills, customer statements, the journal, a comparison with the previous year and a cash-basis profit and loss."""
from collections import defaultdict
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from aera.ar_ap import APPLIED

ZERO = Decimal("0")
CENT = Decimal("0.01")
BUCKETS = (30, 60, 90)
PROFIT_TYPES = ("INCOME", "EXPENSE")


def _money(value):
    return f"{Decimal(value):.2f}"


def aging(book, kind, as_of, names):
    """Rows of name, one column per age band, and the total still open on as_of."""
    summary = book.summary(kind, as_of, BUCKETS)
    labels = list(next(iter(summary.values()))["buckets"]) if summary else []
    rows = [["Customer" if kind == "AR" else "Vendor", *[f"{label} days" for label in labels], "Total"]]
    totals = defaultdict(lambda: ZERO)
    for party in sorted(summary, key=lambda p: names.get(p, p).casefold()):
        center = summary[party]
        for label in labels:
            totals[label] += center["buckets"][label]
        totals["total"] += center["total"]
        rows.append([names.get(party, party), *[_money(center["buckets"][label]) for label in labels],
                     _money(center["total"])])
    if summary:
        rows.append(["Total", *[_money(totals[label]) for label in labels], _money(totals["total"])])
    else:
        rows.append(["Nothing is open.", _money(0)])
    return rows, len(rows[0]) - 1


def open_documents(book, kind, as_of, names):
    """Each invoice (AR) or bill (AP) dated on or before as_of that still has a balance."""
    rows = [["Customer" if kind == "AR" else "Vendor", "Number", "Date", "Days old", "Total", "Open"]]
    found, total_open = [], ZERO
    for doc in book.to_dict()["documents"]:
        if doc["kind"] != kind or doc["posted_on"] > as_of:
            continue
        balance = book.balance_as_of(doc["id"], as_of)
        if balance:
            age = (date.fromisoformat(as_of) - date.fromisoformat(doc["posted_on"])).days
            found.append((names.get(doc["party"], doc["party"]), doc["posted_on"], doc["id"], age,
                          Decimal(doc["total"]), balance))
    for credit in book.credit_sources(kind):
        unused = book.credit_open(credit["id"], as_of)
        if unused:
            age = (date.fromisoformat(as_of) - date.fromisoformat(credit["on"] or as_of)).days
            found.append((names.get(credit["party"], credit["party"]), credit["on"], f"Credit {credit['id']}", age,
                          -credit["amount"], -unused))
    for name, posted, number, age, total, balance in sorted(found, key=lambda f: (f[0].casefold(), f[1], f[2])):
        rows.append([name, number, posted, str(age), _money(total), _money(balance)])
        total_open += balance
    rows.append(["Total", "", "", "", "", _money(total_open)])
    return rows, 2


def statements(book, start, end, names, links):
    """A statement for every customer with a balance or activity: balance brought forward, each invoice,
    payment, credit and refund dated start..end, and the balance due. Credits and refunds take the date of
    their ledger entry, or of their invoice when they were never posted."""
    events = defaultdict(list)
    used = {u["id"] for u in book.credit_uses() if u["doc_id"]}  # the credit itself is listed, not each use
    for credit in book.credit_sources("AR"):
        lines = events[credit["party"]]
        word = "Deposit not applied" if credit["deposit"] else "Credit"
        lines.append((credit["on"], 2, f"{word} {credit['id']}", -credit["amount"]))
        lines += [(u["on"], 3, f"Credit {credit['id']} paid out", u["amount"])
                  for u in book.credit_uses(credit["id"]) if not u["doc_id"]]
        if credit["cancelled_on"]:
            lines.append((credit["cancelled_on"], 3, f"Credit {credit['id']} cancelled", credit["amount"]))
    for doc in book.to_dict()["documents"]:
        if doc["kind"] != "AR":
            continue

        def dated(entry_id, doc=doc):
            link = links.get(f"{doc['id']}/{entry_id}")
            return link.posted_on if link else doc["posted_on"]

        lines = events[doc["party"]]
        lines.append((doc["posted_on"], 0, f"Invoice {doc['id']}", Decimal(doc["total"])))
        lines += [(on or doc["posted_on"], 1, f"Payment {pid} on {doc['id']}", -Decimal(amount))
                  for pid, amount, on in doc["payments"] if pid not in used]
        lines += [(dated(cid), 2, f"Credit {cid} on {doc['id']}", -Decimal(amount))
                  for cid, amount in doc["credits"] if cid not in used]
        lines += [(dated(rid), 3, f"Refund {rid} on {doc['id']}", Decimal(amount))
                  for rid, _payment, amount in doc["refunds"]]
    rows = [["Customer", "Date", "Item", "Amount", "Balance"]]
    for party in sorted(events, key=lambda p: names.get(p, p).casefold()):
        lines = sorted(events[party])
        running = sum((amount for on, _o, _t, amount in lines if on < start), ZERO)
        inside = [line for line in lines if start <= line[0] <= end]
        if not inside and not running:
            continue
        name = names.get(party, party)
        rows.append([name, start, "Balance brought forward", "", _money(running)])
        for on, _order, text, amount in inside:
            running += amount
            rows.append([name, on, text, _money(amount), _money(running)])
        rows.append([name, end, "Balance due", "", _money(running)])
    if len(rows) == 1:
        rows.append(["", "", "No customer had a balance or activity in this period.", "", _money(0)])
    return rows, 2


def journal(postings, start, end, names):
    """Every saved entry dated start..end with its lines, debits and credits."""
    rows = [["Date", "Entry", "Account", "Debit", "Credit"]]
    debit_total = credit_total = ZERO
    for posting in sorted(postings, key=lambda p: (p["posted_on"], p["command_id"])):
        if not start <= posting["posted_on"] <= end:
            continue
        for account, value in posting["splits"]:
            amount = Decimal(value)
            debit, credit = (amount, ZERO) if amount > 0 else (ZERO, -amount)
            debit_total += debit
            credit_total += credit
            rows.append([posting["posted_on"], posting.get("description", ""), names.get(account, account),
                         _money(debit) if debit else "", _money(credit) if credit else ""])
    rows.append(["Total", "", "", _money(debit_total), _money(credit_total)])
    return rows, 2


def year_before(day):
    on = date.fromisoformat(day)
    return on.replace(year=on.year - 1, day=28 if (on.month, on.day) == (2, 29) else on.day).isoformat()


def against_previous_year(current, previous, labels):
    """current and previous are single-period report rows (header first) with `labels` text columns."""
    now = {tuple(row[:labels]): Decimal(row[labels]) for row in current[1:]}
    then = {tuple(row[:labels]): Decimal(row[labels]) for row in previous[1:]}
    keys = [tuple(row[:labels]) for row in current[1:]]
    for index, row in enumerate(previous[1:]):
        key = tuple(row[:labels])
        if key not in now:  # an account used only last year sits with its section
            same = [i for i, k in enumerate(keys) if k[0] == key[0]]
            keys.insert(same[-1] + 1 if same else min(index, len(keys)), key)
    rows = [[*current[0][:labels], "This period", "Year before", "Change", "Change %"]]
    for key in keys:
        a, b = now.get(key, ZERO), then.get(key, ZERO)
        percent = f"{((a - b) / abs(b) * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}" if b else ""
        rows.append([*key, _money(a), _money(b), _money(a - b), percent])
    return rows, 4


def cash_basis_entries(postings, book, links, types):
    """(entries, number of paid documents left out because they are not in the books).

    The entries turn the ledger into cash basis when added to it: each takes the income and expense of an
    invoice, bill, credit note or write-off back out on its own date, and puts the paid part of an invoice or
    bill in on the day it was paid. A part payment counts the same part of every line. Every entry balances:
    the other side is the receivable or payable, or the stock account for the cost of goods sold."""
    by_id = {p["command_id"]: p for p in postings}
    entries, missing, taken_out = [], 0, set()

    def control(posting, kind):
        wanted = "RECEIVABLE" if kind == "AR" else "PAYABLE"
        other = [(a, Decimal(v)) for a, v in posting["splits"] if types.get(a) not in PROFIT_TYPES]
        named = [a for a, _v in other if types.get(a) == wanted]
        sign = 1 if kind == "AR" else -1
        return named[0] if named else max(other, key=lambda s: sign * s[1])[0] if other else None

    def lines_of(posting, owed):
        """[(profit account, value, account on the other side)]"""
        stock = [(a, Decimal(v)) for a, v in posting["splits"] if types.get(a) == "ASSET" and a != owed]
        out = []
        for account, text in posting["splits"]:
            value = Decimal(text)
            if types.get(account) in PROFIT_TYPES:
                held = next((a for a, v in stock if types[account] == "EXPENSE" and v * value < 0), owed)
                out.append((account, value, held))
        return out

    def add(posting, name, on, parts):
        splits = [[a, str(v)] for account, value, held in parts if value
                  for a, v in ((account, value), (held, -value))]
        if splits:
            entries.append({"command_id": f"{posting['command_id']}:cash-{name}", "posted_on": on,
                            "description": "Cash basis", "splits": splits})

    def take_out(command_id, owed, kind):
        posting = by_id.get(command_id)
        if posting is None or command_id in taken_out:
            return
        taken_out.add(command_id)
        owed = owed or control(posting, kind)
        add(posting, "out", posting["posted_on"], [(a, -v, held) for a, v, held in lines_of(posting, owed)])

    for credit in book.credit_sources():
        posting = by_id.get(getattr(links.get(f"credit:{credit['id']}"), "command_id", None))
        if credit["deposit"] or posting is None:
            continue
        owed = control(posting, credit["kind"])
        take_out(posting["command_id"], owed, credit["kind"])
        cancelled = links.get(f"credit:{credit['id']}/cancelled")
        if cancelled:
            take_out(cancelled.command_id, owed, credit["kind"])
        lines, out = lines_of(posting, owed), ZERO
        done = [ZERO] * len(lines)
        for index, use in enumerate(u for u in book.credit_uses(credit["id"]) if not u["doc_id"]):
            out += use["amount"]  # money that changed hands on the credit counts when it did
            due = [(v * out / credit["amount"]).quantize(CENT, rounding=ROUND_HALF_UP) for _a, v, _held in lines]
            add(posting, f"credit-{index + 1}", use["on"],
                [(a, now - before, held) for (a, _v, held), now, before in zip(lines, due, done)])
            done = due
    for doc in book.to_dict()["documents"]:
        link = links.get(doc["id"])
        posting = by_id.get(link.command_id) if link else None
        owed = control(posting, doc["kind"]) if posting else None
        adjustments = [links.get(f"{doc['id']}/{cid}") for cid, _amount in doc["credits"]]
        for entry in [link, *adjustments]:
            if entry:
                take_out(entry.command_id, owed, doc["kind"])
                if entry.broken_by:
                    take_out(entry.broken_by, owed, doc["kind"])
        money = [(on, Decimal(amount)) for _pid, amount, on in doc["payments"] if on]
        for rid, _payment, amount in doc["refunds"]:
            refund = links.get(f"{doc['id']}/{rid}")
            money.append((refund.posted_on if refund else doc["posted_on"], -Decimal(amount)))
        if posting is None or link.broken_by:
            missing += bool(money)
            continue
        total, lines = Decimal(doc["total"]), lines_of(posting, owed)
        paid, done = ZERO, [ZERO] * len(lines)
        for index, (on, amount) in enumerate(sorted(money)):
            paid += amount
            # Rounded on the running total, so the parts always add back to the line.
            due = [(value * paid / total).quantize(CENT, rounding=ROUND_HALF_UP) for _a, value, _held in lines]
            add(posting, f"paid-{index + 1}", on,
                [(a, now - before, held) for (a, _v, held), now, before in zip(lines, due, done)])
            done = due
    return entries, missing


def cash_basis_profit_and_loss(postings, book, links, types, start, end, names):
    """Profit and loss where invoices and bills count when paid. Entries that are not invoices, bills or
    credit notes (bank, payroll, journal entries) count on their own date. Returns (rows, number of paid
    documents left out because they are not in the books)."""
    entries, missing = cash_basis_entries(postings, book, links, types)
    earned = [(account, Decimal(value)) for posting in [*postings, *entries] if start <= posting["posted_on"] <= end
              for account, value in posting["splits"] if types.get(account) in PROFIT_TYPES]
    totals = defaultdict(lambda: ZERO)
    for account, value in earned:
        totals[account] += value
    rows = [["Section", "Account", "Amount"]]
    net = ZERO
    for section, kind, sign in (("Income", "INCOME", -1), ("Expense", "EXPENSE", 1)):
        subtotal = ZERO
        for account in sorted(a for a in totals if types[a] == kind):
            if totals[account]:
                rows.append([section, names.get(account, account), _money(sign * totals[account])])
                net -= totals[account]
                subtotal += sign * totals[account]
        rows.append(["Total income" if kind == "INCOME" else "Total expenses", "", _money(subtotal)])
    rows.append(["Net income", "", _money(net)])
    return rows, missing


def printed_document(document, payments_total, credits_total, business, contact):
    """One invoice (or bill) laid out to print or send: who, what was sold, and what is still owed."""
    details = document.get("details") or {}
    word = "Invoice" if document["kind"] == "AR" else "Bill"
    number = details.get("document_number") or document["id"]
    rows = [["Description", "Quantity", "Unit price", "Amount"]]

    def note(text, amount=""):
        rows.append([text, "", "", amount])

    note(f"From: {business}" if document["kind"] == "AR" else f"To: {business}")
    who = [contact.get("name", ""), contact.get("address", ""), contact.get("email", ""), contact.get("phone", "")]
    note(("Bill to: " if document["kind"] == "AR" else "From: ") + ", ".join(v for v in who if v))
    note(f"{word} {number}, dated {document['posted_on']}"
         + (f", due {details['due_date']}" if details.get("due_date") else "")
         + (f", terms {details['terms']}" if details.get("terms") else ""))
    if document["kind"] == "AP" and details.get("vendor_ref"):
        note(f"Vendor's bill number: {details['vendor_ref']}")
    total = Decimal(document["total"])
    if details.get("lines"):
        for line in details["lines"]:
            rows.append([line["description"], str(line["quantity"]), _money(line["unit_price"]),
                         _money(Decimal(str(line["quantity"])) * Decimal(str(line["unit_price"])))])
        if Decimal(details.get("discount") or "0"):
            note("Discount", _money(-Decimal(details["discount"])))
        note("Subtotal", _money(Decimal(details["subtotal"]) - Decimal(details.get("discount") or "0")))
        note(f"Tax ({details.get('tax_rate', '0')}%)", _money(details.get("tax") or "0"))
    note("Total", _money(total))
    if credits_total:
        note("Credits", _money(-credits_total))
    if payments_total:
        note("Payments received" if document["kind"] == "AR" else "Payments made", _money(-payments_total))
    note("Balance due", _money(total - credits_total - payments_total))
    if details.get("memo"):
        note(details["memo"])
    return rows, 3


def printed_order(order, lines, business, contact):
    """An estimate or purchase order to print or send. order: the saved order row; lines: its line rows."""
    number, kind, party, total = (str(v).strip() for v in list(order)[:4])
    rate = str((list(order) + [""] * 9)[7]).strip()
    rows = [["Description", "Quantity", "Unit price", "Amount"]]

    def note(text, amount=""):
        rows.append([text, "", "", amount])

    note(f"From: {business}")
    who = [contact.get("name", party), contact.get("address", ""), contact.get("email", ""), contact.get("phone", "")]
    note(("Prepared for: " if kind == "estimate" else "To: ") + ", ".join(v for v in who if v))
    note(f"{'Estimate' if kind == 'estimate' else 'Purchase order'} {number}")
    if lines:
        subtotal = ZERO
        for line in lines:
            _number, item, description, _account, quantity, price = (str(v).strip() for v in list(line)[:6])
            amount = (Decimal(quantity) * Decimal(price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            subtotal += amount
            rows.append([description or item, quantity, _money(price), _money(amount)])
    else:
        subtotal = Decimal(total.replace(",", ""))
    if kind == "estimate" and rate and Decimal(rate):
        tax = (subtotal * Decimal(rate) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        note("Subtotal", _money(subtotal))
        note(f"Tax ({rate}%)", _money(tax))
        subtotal += tax
    note("Total", _money(subtotal))
    return rows, 3


def sales_credits(doc, write_offs=(), dates=None, start="", end="9999-99-99"):
    """Credit notes and returns on a document dated start..end. Bad debt write-offs and early-payment discounts
    are left out: they are booked to their own account and the sale or purchase still happened. Credits on
    account used on a document are left out too: they were counted when given.

    dates: "document/credit id" -> date on the ledger. A credit with no ledger date counts with its document."""
    dates = dates or {}
    return sum((Decimal(amount) for credit_id, amount in doc["credits"]
                if credit_id not in write_offs and not credit_id.startswith(APPLIED)
                and start <= dates.get(f"{doc['id']}/{credit_id}", doc["posted_on"]) <= end), ZERO)


def account_credits(book, kind, start, end):
    """{party: credits on account given start..end, less those cancelled then}. Unapplied deposits are money
    received, not a reduction of sales."""
    out = defaultdict(lambda: ZERO)
    for credit in book.credit_sources(kind):
        if credit["deposit"]:
            continue
        if start <= credit["on"] <= end:
            out[credit["party"]] += credit["amount"]
        if start <= (credit["cancelled_on"] or "") <= end:
            out[credit["party"]] -= credit["amount"]
    return out


def _before_tax(doc):
    details = doc.get("details") or {}
    return (Decimal(details["subtotal"]) - Decimal(details.get("discount") or "0") if details.get("lines")
            else Decimal(doc["total"]))


def _credited_before_tax(doc, write_offs, dates, start, end):
    """The before-tax part of the credit notes dated start..end. Taken as the difference of running totals, so
    credits split across periods add up to the whole."""
    def share(credited):
        return (_before_tax(doc) * credited / Decimal(doc["total"])).quantize(CENT, rounding=ROUND_HALF_UP)

    inside = sales_credits(doc, write_offs, dates, start, end)
    if not inside:
        return ZERO
    upto = sales_credits(doc, write_offs, dates, "", end)
    return share(upto) - share(upto - inside)


def by_item(book, kind, start, end, write_offs=(), dates=None):
    """What was sold (AR) or bought (AP), by product or description, before discounts and tax. Credit notes
    and returns dated in the period are taken off in one line."""
    totals, names, credited = {}, {}, sum(account_credits(book, kind, start, end).values(), ZERO)
    for doc in book.to_dict()["documents"]:
        details = doc.get("details") or {}
        if doc["kind"] != kind or details.get("opening") or not details.get("lines"):
            continue
        credited += _credited_before_tax(doc, write_offs, dates, start, end)
        if not start <= doc["posted_on"] <= end:
            continue
        for line in details["lines"]:
            label = str(line.get("item_id") or line.get("description") or "(no description)").strip()
            key = names.setdefault(label.casefold(), label)
            quantity, amount = totals.get(key, (ZERO, ZERO))
            sold = Decimal(str(line["quantity"]))
            totals[key] = quantity + sold, amount + sold * Decimal(str(line["unit_price"]))
    rows = [["Item", "Quantity", "Amount"]]
    for key in sorted(totals, key=str.casefold):
        quantity, amount = totals[key]
        rows.append([key, f"{quantity.normalize():f}", _money(amount)])
    if credited:
        rows.append(["Less credit notes and returns", "", _money(-credited)])
    rows.append(["Total", "", _money(sum((a for _q, a in totals.values()), ZERO) - credited)])
    return rows, 2


def by_rep(book, reps, start, end, write_offs=(), dates=None):
    """Invoices before tax, less credit notes and returns, by the customer's sales rep. None when there is nothing."""
    totals = {}
    for doc in book.to_dict()["documents"]:
        details = doc.get("details") or {}
        if doc["kind"] != "AR" or details.get("opening"):
            continue
        invoiced = start <= doc["posted_on"] <= end
        credited = _credited_before_tax(doc, write_offs, dates, start, end)
        if not invoiced and not credited:
            continue
        rep = reps.get(doc["party"]) or "(no sales rep)"
        totals[rep] = totals.get(rep, ZERO) + (_before_tax(doc) if invoiced else ZERO) - credited
    for party, amount in account_credits(book, "AR", start, end).items():  # credits on account, not yet used
        rep = reps.get(party) or "(no sales rep)"
        totals[rep] = totals.get(rep, ZERO) - amount
    if not totals:
        return None
    return ([["Sales rep", "Invoiced before tax"]] + [[r, _money(totals[r])] for r in sorted(totals, key=str.casefold)]
            + [["Total", _money(sum(totals.values(), ZERO))]])


def packing_slip(document, business, contact):
    """What to put in the box: descriptions and quantities, no prices."""
    details = document.get("details") or {}
    rows = [["Description", "Quantity"], [f"From: {business}", ""],
            ["Ship to: " + ", ".join(v for v in (contact.get("name", ""),
                                               contact.get("ship_to") or contact.get("address", "")) if v), ""],
            [f"Invoice {details.get('document_number') or document['id']}, dated {document['posted_on']}", ""]]
    rows += [[line["description"], str(line["quantity"])] for line in details.get("lines", [])]
    return rows, 1


def reconciliation(history, lines, account, end):
    """The last reconciliation of the bank account on or before end: what it cleared, and the lines dated up
    to the statement that were still not cleared. Returns (rows, amount columns, statement date) or None."""
    records = [r for r in history.records(account) if r.statement_date <= end] if history else []
    if not records:
        return None
    last = records[-1]
    now = set(last.cleared_ids)
    ever = {i for r in history.records(account) if r.sequence <= last.sequence for i in r.cleared_ids}
    rows = [["Date", "Description", "Amount"]]
    start = last.beginning if last.beginning is not None else last.adjusted_beginning
    rows.append(["", "Beginning balance", _money(start) if start is not None else ""])
    rows.append(["", "Cleared on this statement", ""])
    for line in sorted((l for l in lines if l.provider_id in now), key=lambda l: (l.date, l.provider_id)):
        rows.append([line.date, line.description, _money(line.amount)])
    rows.append([last.statement_date, "Statement ending balance", _money(last.ending_balance)])
    open_lines = sorted((l for l in lines if l.provider_id not in ever and l.date <= last.statement_date),
                        key=lambda l: (l.date, l.provider_id))
    if open_lines:
        rows.append(["", "Not cleared", ""])
        rows += [[line.date, line.description, _money(line.amount)] for line in open_lines]
    return rows, 1, last.statement_date
