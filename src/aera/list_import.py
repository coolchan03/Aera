"""Customers and vendors from a spreadsheet (CSV) or a QuickBooks list export (IIF).

CSV needs a header row. The name column may be called Name, Customer or Vendor; with "Name", a Kind column
(customer or vendor) is needed as well. IIF rows are read from the !CUST and !VEND lists. Contacts that
already exist are left as they are.
"""
import csv
import io

from aera import party_book

HEADERS = {"name": "name", "customer": "name", "vendor": "name", "kind": "kind", "type": "kind",
           "email": "email", "e-mail": "email", "phone": "phone", "phone number": "phone", "address": "address",
           "billing address": "address", "bill to": "address", "terms": "default_terms"}


class ListImportError(ValueError):
    """The file cannot be read as a list of customers and vendors. Nothing was imported."""


def _iif(lines):
    headers, out = {}, []
    for values in csv.reader(lines, delimiter="\t"):
        if not values:
            continue
        tag = values[0].strip().upper()
        if tag.startswith("!"):
            headers[tag[1:]] = [v.strip().upper() for v in values]
        elif tag in ("CUST", "VEND") and tag in headers:
            row = dict(zip(headers[tag], (v.strip() for v in values)))
            address = ", ".join(v for v in (row.get(f"BADDR{n}") or row.get(f"ADDR{n}") or ""
                                            for n in range(1, 6)) if v)
            out.append({"kind": "customer" if tag == "CUST" else "vendor", "name": row.get("NAME", ""),
                        "email": row.get("EMAIL", ""), "phone": row.get("PHONE1", ""), "address": address,
                        "default_terms": row.get("TERMS", "")})
    return out


def _csv(text):
    reader = csv.reader(io.StringIO(text))
    header = [h.strip().lower() for h in next(reader, [])]
    columns = {}
    for index, name in enumerate(header):
        if name in HEADERS:
            columns.setdefault(HEADERS[name], index)
    if "name" not in columns:
        raise ListImportError("The file needs a column called Name, Customer or Vendor. Nothing was imported.")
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
        raise ListImportError("No customers or vendors were found in the file. Nothing was imported.")
    return rows


def import_parties(store, text):
    """(added, skipped). Every row is checked before any is saved."""
    rows, problems = [], []
    for number, row in enumerate(parse(text), start=1):
        try:
            rows.append(party_book.validate_party(row))
        except party_book.RecordError as error:
            problems.append(f"{row.get('name') or f'entry {number}'}: {error}")
    if problems:
        raise ListImportError("Nothing was imported. " + "; ".join(problems[:5]))
    have = {(p["kind"], p["name"].strip().casefold()) for p in party_book.list_parties(store)}
    added = skipped = 0
    for row in rows:
        key = (row["kind"], row["name"].strip().casefold())
        if key in have:
            skipped += 1
            continue
        party_book.save_party(store, row)
        have.add(key)
        added += 1
    return added, skipped
