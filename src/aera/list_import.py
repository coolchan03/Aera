"""Customers, vendors and items from a spreadsheet (CSV) or a QuickBooks list export (IIF).

CSV needs a header row. The name column may be called Name, Customer or Vendor; with "Name", a Kind column
(customer or vendor) is needed as well. A CSV with an Item or Product column is a list of what you sell,
with optional Price and Income account columns. IIF rows are read from the !CUST, !VEND and !INVITEM lists.
Contacts and items that already exist are left as they are.
"""
import csv
import io
from decimal import Decimal, InvalidOperation

from aera import party_book
from aera.company_records import load_state, update_group

HEADERS = {"name": "name", "customer": "name", "vendor": "name", "kind": "kind", "type": "kind",
           "email": "email", "e-mail": "email", "phone": "phone", "phone number": "phone", "address": "address",
           "billing address": "address", "bill to": "address", "terms": "default_terms"}


class ListImportError(ValueError):
    """The file cannot be read as a list of contacts or items. Nothing was imported."""


def _iif(lines):
    headers, out = {}, []
    for values in csv.reader(lines, delimiter="\t"):
        if not values:
            continue
        tag = values[0].strip().upper()
        if tag.startswith("!"):
            headers[tag[1:]] = [v.strip().upper() for v in values]
        elif tag in ("CUST", "VEND", "INVITEM") and tag in headers:
            row = dict(zip(headers[tag], (v.strip() for v in values)))
            if tag == "INVITEM":
                out.append({"kind": "item", "name": row.get("NAME", ""), "price": row.get("PRICE", ""),
                            "account": row.get("ACCNT", "")})
                continue
            address = ", ".join(v for v in (row.get(f"BADDR{n}") or row.get(f"ADDR{n}") or ""
                                            for n in range(1, 6)) if v)
            out.append({"kind": "customer" if tag == "CUST" else "vendor", "name": row.get("NAME", ""),
                        "email": row.get("EMAIL", ""), "phone": row.get("PHONE1", ""), "address": address,
                        "default_terms": row.get("TERMS", "")})
    return out


def _csv(text):
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().lower() for h in next(reader, [])]
    named = next((h for h in ("item", "product") if h in header), "")
    if named:
        at = {key: header.index(h) for key, h in (("name", named), ("price", "price"), ("account", "income account"))
              if h in header}
        rows = ({key: values[i].strip() for key, i in at.items() if i < len(values)} for values in reader)
        return [{"price": "", "account": "", **row, "kind": "item"} for row in rows if row.get("name")]
    columns = {}
    for index, name in enumerate(header):
        if name in HEADERS:
            columns.setdefault(HEADERS[name], index)
    if "name" not in columns:
        raise ListImportError("The file needs a column called Name, Customer, Vendor or Item. Nothing was imported.")
    implied = next((h for h in header if h in ("customer", "vendor")), "")
    if "kind" not in columns and not implied:
        raise ListImportError("Add a Kind column saying customer or vendor. Nothing was imported.")
    out = []
    for values in reader:
        row = {key: values[i].strip() for key, i in columns.items() if i < len(values)}
        if row.get("name"):
            kind = (row.get("kind") or implied).lower()
            out.append({"email": "", "phone": "", "address": "", "default_terms": "", **row, "kind": kind})
    return out


def parse(text):
    text = str(text or "").lstrip("\ufeff")
    rows = _iif(io.StringIO(text)) if text.lstrip().startswith("!") else _csv(text)
    if not rows:
        raise ListImportError("No customers, vendors or items were found in the file. Nothing was imported.")
    return rows


def _price(text):
    """A price as saved on the Products screen; "" when none. QuickBooks writes percentages with a % sign."""
    text = str(text).strip().replace(",", "").lstrip("$")
    if not text or text.endswith("%"):
        return ""
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError("the price is not a number") from None
    if not value.is_finite() or value < 0:
        raise ValueError("the price must be zero or more")
    return f"{value:.2f}"


def import_lists(store, text, income_accounts=()):
    """(added, skipped). Every row is checked before any is saved. An item's income account is kept only
    when the books have an income account of that name."""
    contacts, items, problems = [], [], []
    known = {name.casefold(): name for name in income_accounts}
    for number, row in enumerate(parse(text), start=1):
        try:
            if row["kind"] == "item":
                if not row["name"]:
                    raise ValueError("the item has no name")
                account = str(row["account"]).split(":")[-1].strip()  # QuickBooks writes Parent:Child
                items.append([row["name"], _price(row["price"]), known.get(account.casefold(), "")])
            else:
                contacts.append(party_book.validate_party(row))
        except ValueError as error:
            problems.append(f"{row.get('name') or f'entry {number}'}: {error}")
    if problems:
        raise ListImportError("Nothing was imported. " + "; ".join(problems[:5]))
    have = {(p["kind"], p["name"].strip().casefold()) for p in party_book.list_parties(store)}
    added = skipped = 0
    for row in contacts:
        key = (row["kind"], row["name"].strip().casefold())
        if key in have:
            skipped += 1
            continue
        party_book.save_party(store, row)
        have.add(key)
        added += 1
    if items:
        party_book.security.permit(store.path, "records")
        products = list((load_state(store).get("products") or {}).get("products", []))
        names = {str(r[0]).strip().casefold() for r in products if r}
        for item in items:
            if item[0].casefold() in names:
                skipped += 1
                continue
            products.append(item)
            names.add(item[0].casefold())
            added += 1
        data = {"products": products}
        update_group(store, "products", dict, lambda _current: (data, data))
    return added, skipped
