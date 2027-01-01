"""Stock returned on a posted itemized invoice or bill (manual section 8).

A customer return is one native entry reversing that part of the sale: income and sales tax against the
receivable, and inventory against cost of goods sold at the cost the invoice took.

A return to a vendor takes the billed price and tax off what is owed, and takes the goods out of stock at the
cost the costing method gives them now. Any difference between that cost and the billed price goes to cost of
goods sold.

Only the open balance can be credited: refund a paid invoice or bill first.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction

from aera import arap_posting, inventory, inventory_posting, itemized_documents, security
from aera.company_records import load_state, update_group
from aera.models import PostingCommand, SplitInput
from aera.storage import CompanyStore

PREFIX = "RET:"  # from a customer
VENDOR_PREFIX = "VRET:"  # to a vendor
_CENT = Decimal("0.01")


class StockReturnError(ValueError):
    pass


def _part(total, taken, of):
    """Share of total for `taken` of `of` units; cumulative differences leave the residual on the last return."""
    return (total * taken / of).quantize(_CENT, ROUND_HALF_UP)


def _returned(movements, doc_id, line_index, skip, prefix=PREFIX):
    """Quantity of one invoice line already returned, leaving out the return being retried."""
    head = f"{prefix}{doc_id}:L{line_index:03d}:"
    return sum((m.quantity for m in movements if m.movement_id.startswith(head) and m.movement_id != head + skip),
               Fraction(0))


def next_return_id(store, doc_id):
    """The same id again until the return is fully recorded, so a retry cannot post twice."""
    doc = arap_posting._document(store, doc_id)
    return f"return-{1 + sum(c[0].startswith('return-') for c in doc.get('credits', []))}"


def post_return(service, path, doc_id, return_id, quantities, on, *, actor):
    """quantities: {invoice line number (1 is the first line): quantity returned}. Returns the saved link."""
    security.permit(path, "records")
    store = CompanyStore(path)
    doc = arap_posting._document(store, doc_id)
    details = doc.get("details") or {}
    refuse = lambda text: StockReturnError(f"{text} Nothing was posted.")
    if doc["kind"] not in ("AR", "AP") or not details.get("itemized"):
        raise refuse("Stock returns are recorded against itemized invoices and bills only.")
    vendor = doc["kind"] == "AP"
    prefix = VENDOR_PREFIX if vendor else PREFIX
    document_link = arap_posting.read_links(store).get(doc_id)
    if document_link is None or not document_link.native_transaction_id:
        raise refuse(f"Post {doc_id} to the ledger first.")
    try:
        day = date.fromisoformat(str(on).strip())
    except ValueError:
        raise refuse("The return date must be YYYY-MM-DD.") from None
    if day < date.fromisoformat(doc["posted_on"]):
        raise refuse("The return date cannot be before the invoice or bill date.")
    if not quantities:
        raise refuse("Enter at least one line and quantity.")
    numbers = itemized_documents._compute({"kind": doc["kind"], "lines": details["lines"],
                                           "discount": details.get("discount", "0"),
                                           "tax_rate": details.get("tax_rate", "0")})
    items, saved = inventory_posting.load_records(store)
    active = inventory_posting.active_records(store)[1]
    links = inventory_posting.read_links(store)
    method = inventory_posting.read_method(store)
    new, net_by_account, tax, inventory_total = [], {}, Decimal("0.00"), Decimal("0.00")
    inventory_account = cogs_account = None
    # This return's own movements, left out when it is retried. Return numbers repeat from one document to the
    # next, so the document has to be matched as well.
    own = lambda m: m.movement_id.startswith(f"{prefix}{doc_id}:") and m.movement_id.endswith(":" + return_id)
    for index, quantity in sorted(quantities.items()):
        line = numbers["lines"][index - 1] if 1 <= index <= len(numbers["lines"]) else None
        sale = links.get(inventory_posting.document_movement_id(doc_id, index)) if line else None
        if not line or not line["item_id"] or not sale or not sale.get("native_transaction_id"):
            raise refuse(f"Line {index} of {doc_id} has no posted stock movement.")
        quantity = Fraction(str(quantity))
        sold = Fraction(line["quantity"])
        before = _returned(saved, doc_id, index, return_id, prefix)
        if quantity <= 0 or before + quantity > sold:
            raise refuse(f"Line {index}: {inventory.decimal_text(sold - before)} is left to return.")
        taken, earlier = before + quantity, before
        share = lambda total, n: _part(total, Decimal(n.numerator) / Decimal(n.denominator), line["quantity"])
        net = share(line["net_amount"], taken) - share(line["net_amount"], earlier)
        if line["taxable"] and numbers["tax_rate"]:
            of_tax = lambda n: (share(line["net_amount"], n) * numbers["tax_rate"] / 100).quantize(_CENT, ROUND_HALF_UP)
            tax += of_tax(taken) - of_tax(earlier)
        if not vendor:
            net_by_account[line["account_id"]] = net_by_account.get(line["account_id"], Decimal("0.00")) + net
            sold_cost = Decimal(sale["cogs"])
            cost = share(sold_cost, taken) - share(sold_cost, earlier)
            if cost <= 0:
                raise refuse(f"Line {index}: the cost returned rounds to zero.")
        item_id = line["item_id"]
        for move in active:
            if move.item_id != item_id or own(move):
                continue
            posted = (links.get(move.movement_id) or {}).get("native_transaction_id")
            if move.on > day or (move.on == day and not move.inbound and not vendor):
                raise refuse(f"Date the return after {move.movement_id} ({move.on.isoformat()}).")
            if not posted and move.on <= day:
                raise refuse(f"Post the earlier movement {move.movement_id} first.")
        movement_id = f"{prefix}{doc_id}:L{index:03d}:{return_id}"
        if vendor:
            movement = inventory.Movement(movement_id, item_id, day, "adjustment_out", quantity, None,
                                          f"Returned to vendor on bill {doc_id} line {index}")
        else:
            unit = (cost / (Decimal(quantity.numerator) / Decimal(quantity.denominator))).quantize(
                Decimal("0.00000001"))
            movement = inventory.Movement(movement_id, item_id, day, "adjustment_in", quantity, str(unit),
                                          f"Returned on invoice {doc_id} line {index}")
        item = next(i for i in items if i.item_id == item_id)
        history = inventory_posting._ordered(
            [m for m in active if m.item_id == item_id and not own(m)]
            + [m for m, *_ in new if m.item_id == item_id])
        try:
            delta = (inventory.round_cents(inventory_posting._ending(item, history + [movement], method))
                     - inventory.round_cents(inventory_posting._ending(item, history, method)))
        except ValueError as error:
            raise refuse(f"Line {index}: {error}.") from None
        delta = Decimal(inventory_posting._cents_text(delta))
        inventory_total += delta
        inventory_account = sale["accounts"]["inventory"]
        cogs_account = sale["accounts"].get("cogs") or inventory_posting.saved_accounts(store).get("cogs")
        if not cogs_account:
            raise refuse("Choose the cost of goods sold account under Inventory accounts first.")
        new.append((movement, sale, delta, net))

    net_total = sum((net for *_rest, net in new), Decimal("0.00"))
    credit = net_total + tax
    existing = dict((c[0], Decimal(c[1])) for c in doc.get("credits", []))
    if return_id in existing:
        link = arap_posting.read_links(store).get(f"{doc_id}/{return_id}")
        if link is not None:
            return link
    book = load_state(store)["receivables"]
    balance = book.balance(doc_id) + existing.get(return_id, Decimal("0"))
    if credit > balance:
        if credit - balance > Decimal("0.05") or not tax:  # only the tax rounding of a full return is absorbed
            raise refuse(f"This return is worth {credit:.2f} but only {balance:.2f} is open. Refund the payment first.")
        tax, credit = tax - (credit - balance), balance

    def make(accounts, company):
        memo = f"Return {return_id} on {doc_id}"
        if vendor:  # debit what is owed, credit stock and tax; cost less billed price goes to cost of goods sold
            splits = [(accounts["payable"], credit), (inventory_account, inventory_total),
                      (cogs_account, -(net_total + inventory_total))]
            if tax:
                splits.append((details["tax_account"], -tax))
        else:
            splits = [(accounts["receivable"], -credit)] + list(net_by_account.items())
            if tax:
                splits.append((details["tax_account"], tax))
            splits += [(inventory_account, inventory_total), (cogs_account, -inventory_total)]
        return PostingCommand(arap_posting.command_id_for(company, f"credit:{doc_id}/{return_id}"), company,
                              day.isoformat(), "USD", memo,
                              tuple(SplitInput(a, f"{v:.2f}", memo) for a, v in splits if v), kind="document")

    def publish(command, receipt, accounts):
        def add_movements(current):
            data = dict(current or {})
            rows = list(data.get("movements") or [])
            have = {row.get("movement_id") for row in rows}
            rows += [m.as_dict() for m, *_ in new if m.movement_id not in have]
            data["movements"] = rows
            return data, None

        update_group(CompanyStore(path), inventory_posting.GROUP, dict, add_movements)
        inventory_posting._save_links(CompanyStore(path), [
            {"movement_id": m.movement_id, "item_id": m.item_id, "kind": m.kind, "posted_on": m.on.isoformat(),
             "command_id": command.command_id, "native_transaction_id": receipt.native_transaction_id,
             "method": method, "settlement": "", "unit_price": "", "inventory_change": f"{delta:.2f}",
             "cogs": f"{-(net + delta) if vendor else -delta:.2f}", "revenue": "0.00" if vendor else f"{-net:.2f}",
             "document_id": doc_id, "accounts": {"inventory": inventory_account, "cogs": cogs_account}}
            for m, sale, delta, net in new])

        def add_credit(current):
            if return_id not in {c[0] for c in arap_posting._document(CompanyStore(path), doc_id).get("credits", [])}:
                current.credit(doc_id, return_id, credit)
            return current, None

        update_group(CompanyStore(path), "receivables", type(book), add_credit)

    return arap_posting._post(service, path, key=f"{doc_id}/{return_id}", kind=doc["kind"], doc_id=doc_id,
                              payment_id=return_id, label=f"return {return_id}", make_command=make, actor=actor,
                              publish_extra=publish)
