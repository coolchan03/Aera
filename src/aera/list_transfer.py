"""CSV export and import for the customer and vendor lists (saved in the company file's parties group).

The CSV has one header row: kind,name,address,email,phone,default_terms. Export writes parties in the
same sorted order as party_book.list_parties. Import validates every row and refuses any duplicate
name (existing party or earlier row of the same kind) before saving anything, so a failed import adds
no records. Nothing is uploaded.
"""
import csv
import io

from aera import party_book
from aera.party_book import RecordError, party_problems, validate_party

HEADER = ("kind", "name", "address", "email", "phone", "default_terms")
ROW_LIMIT = 1000
_KIND = {"customers": "customer", "vendors": "vendor", "customer": "customer", "vendor": "vendor"}


class TransferError(ValueError):
    """Refused with a reason. Nothing was saved when this is raised."""


def _csv(store, kind):
    parties = [p for p in party_book.list_parties(store) if p["kind"] == kind]
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(HEADER)
    for party in parties:
        writer.writerow([party["kind"], party.get("name", ""), party.get("address", ""),
                         party.get("email", ""), party.get("phone", ""), party.get("default_terms", "")])
    return out.getvalue()


def customers_csv(store):
    """Customer list as CSV text."""
    return _csv(store, "customer")


def vendors_csv(store):
    """Vendor list as CSV text."""
    return _csv(store, "vendor")


def _expected(expected_kind):
    if expected_kind is None:
        return None
    if expected_kind not in ("customer", "vendor", "customers", "vendors"):
        raise TransferError("kind must be customers or vendors. Nothing was imported.")
    return _KIND[expected_kind]


def parse_parties_csv(text, expected_kind=None, limit=ROW_LIMIT):
    """Validate CSV text into clean party dicts (no ids). Every row is checked before any save."""
    wanted = _expected(expected_kind)
    if isinstance(text, bytes):
        try:
            text = text.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise TransferError(f"the file is not UTF-8 text: {error}. Nothing was imported.") from None
    if not isinstance(text, str) or not text.strip():
        raise TransferError("the file is empty. Nothing was imported.")
    if type(limit) is not int or limit < 1:
        raise TransferError("row limit must be a whole number of at least 1.")
    try:
        rows = list(csv.reader(io.StringIO(text, newline="")))
    except csv.Error as error:
        raise TransferError(f"the file could not be read: {error}. Nothing was imported.") from None
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise TransferError("the file is empty. Nothing was imported.")
    header = tuple(cell.strip().lower() for cell in rows[0])
    if header != HEADER:
        raise TransferError("the header must be: " + ",".join(HEADER) + ". Nothing was imported.")
    data = rows[1:]
    if not data:
        raise TransferError("the file has no rows. Nothing was imported.")
    if len(data) > limit:
        raise TransferError(f"the file has {len(data)} rows; at most {limit} can be imported.")
    parsed = []
    for number, row in enumerate(data, start=2):
        if len(row) != len(HEADER):
            raise TransferError(f"row {number}: expected {len(HEADER)} columns. Nothing was imported.")
        fields = {key: (value.strip() if key != "address" else value.strip()) for key, value in zip(HEADER, row)}
        if fields["kind"] not in ("customer", "vendor"):
            raise TransferError(f"row {number}: kind must be customer or vendor. Nothing was imported.")
        if wanted is not None and fields["kind"] != wanted:
            raise TransferError(f"row {number}: this file imports {wanted} records only. Nothing was imported.")
        problems = party_problems(fields)
        if problems:
            raise TransferError(f"row {number}: {'; '.join(problems)}. Nothing was imported.")
        parsed.append(validate_party(fields))
    return parsed


def import_parties_csv(store, text, expected_kind=None):
    """Add parties from CSV text. Duplicates by name (existing or in the file) refuse the whole import."""
    wanted = _expected(expected_kind)
    rows = parse_parties_csv(text, expected_kind=wanted)
    existing = {(p["kind"], p["name"].strip().lower()) for p in party_book.list_parties(store)}
    seen = set()
    for number, row in enumerate(rows, start=2):
        key = (row["kind"], row["name"].strip().lower())
        if key in existing:
            raise TransferError(f"row {number}: a {row['kind']} named {row['name']!r} already exists. "
                                "Nothing was imported.")
        if key in seen:
            raise TransferError(f"row {number}: {row['name']!r} appears twice in the file. Nothing was imported.")
        seen.add(key)
    saved = []
    try:
        for row in rows:
            saved.append(party_book.save_party(store, row))
    except RecordError as error:
        raise TransferError(f"not saved: {error}") from None
    return saved
