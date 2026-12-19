"""Read-only search across the saved records in a company file.

search_company(store, query, accounts=(), limit=50) looks in saved parties, invoices and bills
with their payments, credits and deposits, purchase orders, vendor credits and expenses,
inventory items, attachment metadata, saved ledger postings and the account list the caller
passes in. It only reads the company file: nothing is written, posted or changed.

A missing or damaged record group is skipped, never raised: the other sources still return
results. An empty or too long query raises SearchError with a message the screen shows.
"""
from aera.attachment_store import list_attachments
from aera.company_records import load_state
from aera.inventory import list_items
from aera.postings import read_postings
from aera.purchases import list_expenses, list_pos, list_vendor_credits

MAX_QUERY = 100
DEFAULT_LIMIT = 50

_KIND_LABELS = {"AR": "Invoice", "AP": "Bill"}


class SearchError(ValueError):
    """Refused with a reason. Nothing was read or changed when this is raised."""


def _query_text(query):
    if not isinstance(query, str):
        raise SearchError("Type something to search for.")
    text = " ".join(query.split())
    if not text:
        raise SearchError("Type something to search for.")
    if len(text) > MAX_QUERY:
        raise SearchError(f"Search text must be at most {MAX_QUERY} characters.")
    return text.casefold()


def _limit(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SearchError("Limit must be a positive whole number.")
    return value


def _item(kind, title, detail, reference, date=""):
    return {"kind": kind, "title": str(title or ""), "detail": str(detail or ""),
            "reference": str(reference or ""), "date": str(date or "")}


def _party_names(parties):
    names = {}
    for party in parties:
        if isinstance(party, dict) and isinstance(party.get("id"), str):
            names[party["id"]] = str(party.get("name", "") or "")
    return names


def _party_items(state):
    parties = state.get("parties", [])
    if not isinstance(parties, list):
        return []
    out = []
    for party in parties:
        if not isinstance(party, dict) or not isinstance(party.get("id"), str):
            raise ValueError("saved party has an unexpected shape")
        kind = {"customer": "Customer", "vendor": "Vendor"}.get(party.get("kind"), "Party")
        parts = [kind]
        for key in ("address", "email", "phone"):
            value = str(party.get(key, "") or "").strip()
            if value:
                parts.append(value)
        out.append(_item("Party", party.get("name", ""), ", ".join(parts), party["id"]))
    return out


def _receivables_items(state, names):
    book = state.get("receivables")
    if not book:
        return []
    data = book.to_dict() if hasattr(book, "to_dict") else book
    if not isinstance(data, dict):
        raise ValueError("saved receivables have an unexpected shape")
    documents = data.get("documents", [])
    if not isinstance(documents, list):
        raise ValueError("saved documents have an unexpected shape")
    deposits = data.get("fees", [])
    if not isinstance(deposits, list):
        raise ValueError("saved deposits have an unexpected shape")
    out = []
    numbers = {}
    for doc in documents:
        if not isinstance(doc, dict) or "id" not in doc or "kind" not in doc:
            raise ValueError("saved document has an unexpected shape")
        doc_id = doc["id"]
        number = doc.get("number") or doc_id
        numbers[doc_id] = number
        label = _KIND_LABELS.get(doc["kind"], "Document")
        party_name = names.get(doc.get("party", ""), "")
        total = str(doc.get("total", ""))
        try:
            balance = str(book.balance(doc_id)) if hasattr(book, "balance") else total
        except Exception:
            balance = total
        title = f"{number} {party_name}".strip()
        out.append(_item(label, title, f"Total {total}, open balance {balance}, {doc.get('kind', '')}",
                         doc_id, doc.get("posted_on", "")))
        for payment in doc.get("payments", []):
            if not isinstance(payment, (list, tuple)) or len(payment) < 2:
                raise ValueError("saved payment has an unexpected shape")
            payment_id, amount = payment[0], payment[1]
            on = payment[2] if len(payment) > 2 else ""
            if str(payment_id).startswith("DEP-"):
                continue  # deposit applications are shown as deposits
            out.append(_item("Payment", f"{payment_id} {party_name}".strip(),
                             f"Amount {amount} on {number}", f"{doc_id}/{payment_id}", on))
        for credit in doc.get("credits", []):
            if not isinstance(credit, (list, tuple)) or len(credit) < 2:
                raise ValueError("saved credit has an unexpected shape")
            credit_id, amount = credit[0], credit[1]
            out.append(_item("Credit memo", f"{credit_id} {party_name}".strip(),
                             f"Amount {amount} on {number}", credit_id, doc.get("posted_on", "")))
    for deposit in deposits:
        if not isinstance(deposit, dict) or "deposit_id" not in deposit:
            raise ValueError("saved deposit has an unexpected shape")
        deposit_id = deposit["deposit_id"]
        party_name = names.get(deposit.get("party", ""), "")
        detail = f"Fee {deposit.get('fee', '0.00')}"
        if "gross" in deposit:
            detail = f"Gross {deposit['gross']}, " + detail
        if "unapplied" in deposit:
            detail += f", unapplied {deposit['unapplied']}"
        out.append(_item("Deposit", f"{deposit_id} {party_name}".strip(), detail, deposit_id,
                         deposit.get("on", "")))
    return out


def _source(function):
    """Run one source; a missing or damaged source yields nothing and never stops the search."""
    try:
        return function()
    except Exception:
        return []


def search_company(store, query, *, accounts=(), limit=DEFAULT_LIMIT):
    """Search the saved company data for query. Returns up to limit result dicts, sorted.

    Each result has kind, title, detail, reference and date. Reading only; nothing is saved.
    Missing or damaged sources are skipped. Raises SearchError for an empty or too long query.
    """
    term = _query_text(query)
    cap = _limit(limit)
    if store is None:
        return []
    try:
        state = load_state(store)
    except Exception:
        return []
    if not isinstance(state, dict):
        return []
    parties = state.get("parties", [])
    names = _party_names(parties if isinstance(parties, list) else [])

    items = []
    items.extend(_source(lambda: _party_items(state)))
    items.extend(_source(lambda: _receivables_items(state, names)))

    def purchase_items():
        out = []
        for po in list_pos(store):
            vendor = names.get(po.get("vendor_id", ""), "")
            out.append(_item("Purchase order", f"{po.get('number') or po.get('po_id')} {vendor}".strip(),
                             f"Total {po.get('total', '')}, {po.get('status', '')}", po.get("po_id", ""),
                             po.get("date", "")))
        for credit in list_vendor_credits(store):
            vendor = names.get(credit.get("vendor_id", ""), "")
            detail = f"Amount {credit.get('amount', '')}"
            if credit.get("bill_id"):
                detail += f" on bill {credit['bill_id']}"
            out.append(_item("Vendor credit", f"{credit.get('credit_id', '')} {vendor}".strip(),
                             detail, credit.get("credit_id", ""), credit.get("date", "")))
        for expense in list_expenses(store):
            memo = f", {expense['memo']}" if expense.get("memo") else ""
            out.append(_item("Expense", f"{expense.get('number') or expense.get('expense_id')} "
                             f"{expense.get('payee', '')}".strip(),
                             f"Total {expense.get('total', '')}{memo}", expense.get("expense_id", ""),
                             expense.get("date", "")))
        return out
    items.extend(_source(purchase_items))

    def inventory_items():
        out = []
        for item in list_items(store):
            parts = []
            if item.get("sku"):
                parts.append(f"SKU {item['sku']}")
            parts.append(f"On hand {item.get('on_hand', '0')}")
            out.append(_item("Inventory item", item.get("name", ""), ", ".join(parts),
                             item.get("item_id", "")))
        return out
    items.extend(_source(inventory_items))

    def attachment_items():
        out = []
        for transaction_id, entries in list_attachments(store).items():
            for entry in entries:
                out.append(_item("Attachment", entry["file_name"],
                                 f"Transaction {transaction_id}, {entry['size']} bytes",
                                 entry["attachment_id"]))
        return out
    items.extend(_source(attachment_items))

    account_names = {}
    for account in accounts:
        try:
            acct_id, name = account[0], account[1]
        except (TypeError, IndexError, KeyError):
            continue
        account_names[str(acct_id)] = str(name)

    def posting_items():
        out = []
        for entry in read_postings(store):
            splits = entry.get("splits", [])
            parts = []
            for split in splits:
                if isinstance(split, (list, tuple)) and len(split) >= 2:
                    parts.append(f"{account_names.get(str(split[0]), str(split[0]))} {split[1]}")
            out.append(_item("Transaction", entry.get("description") or entry.get("command_id", ""),
                             ", ".join(parts), entry.get("command_id", ""), entry.get("posted_on", "")))
        return out
    items.extend(_source(posting_items))

    def account_items():
        out = []
        for index, account in enumerate(accounts):
            acct_id, name = account[0], account[1]
            acct_type = account[2] if len(account) > 2 else ""
            out.append(_item("Account", name, str(acct_type or ""), acct_id))
        return out
    items.extend(_source(account_items))

    found = []
    seen = set()
    for item in items:
        haystack = " ".join((item["kind"], item["title"], item["detail"], item["reference"],
                             item["date"])).casefold()
        if term not in haystack:
            continue
        key = (item["kind"], item["reference"], item["title"], item["date"], item["detail"])
        if key in seen:
            continue
        seen.add(key)
        found.append(item)
    found.sort(key=lambda i: (i["kind"].casefold(), i["title"].casefold(), i["date"], i["reference"]))
    return found[:cap]
