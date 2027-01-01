"""Bank statement files (OFX/QFX, QIF, CSV) brought into the saved bank lines.

Parsing and validation are pure. Every row of a file is validated before anything is written: one bad row
refuses the whole file, with the line number and reason, so a partial file is never imported silently.
The accepted rows go through aera.bank_review.sync_into_company, the same path as a SimpleFIN sync, so
re-importing the same file adds nothing and a changed line under a known ID is counted for review only.

Stable IDs (provider IDs) come from the file contents:
- OFX/QFX: "ofx:" + the bank's FITID (the statement's own transaction ID).
- QIF: "qif:" + the record's content hash + its occurrence number within the file.
- CSV: "csv:" + the row's content hash + its occurrence number within the file.
- PDF statement: "pdf:" + the page number + the line's content hash + its occurrence number, so each line keeps
  the page it came from (scanned pages are read by aera.ocr). Its mapping is {"year": statement year}.
Identical rows that legitimately repeat in one file keep distinct IDs through the occurrence number.
"""
import csv
import io
from dataclasses import dataclass

from aera import amounts, security
from aera.amounts import plain as plain_amount
from datetime import date
from decimal import Decimal, InvalidOperation

from aera.bank_review import BankReviewError, sync_into_company
from aera.company_records import load_state, update_group
from aera.feeds import Consent, Credential, FeedTransaction
from aera.imports import (ColumnMapping, ImportFormatError, apply_mapping, check_statement_completeness,
                          parse_csv, parse_ofx, parse_qif, recognize_format)

FORMATS = ("ofx", "qif", "csv", "pdf")
FILE_PROVIDER = "bank-file"
REQUIRED_FIELDS = ("date", "amount")
SAMPLE_ROWS = 5
REFUSED = "Import refused. Nothing was imported."


class BankFileError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


@dataclass(frozen=True)
class Preview:
    format: str
    confidence: float
    header: tuple
    sample: tuple  # first rows, each a tuple of strings aligned with header
    row_count: int


def resolve_format(data, filename):
    """The format named by the content, or None when it is unknown (the user must pick one).
    Detected formats outside FORMATS are refused."""
    detected = recognize_format(data, filename).format
    if detected == "unknown":
        return None
    if detected not in FORMATS:
        raise BankFileError(f"A {detected} file cannot be imported for bank review. "
                            f"Supported formats: {', '.join(FORMATS)}. {REFUSED}")
    return detected


def _amount(text, where):
    try:
        raw = text.strip()
        if raw.startswith("(") and raw.endswith(")"):  # banks write money out as (45.00)
            raw = "-" + raw[1:-1].strip()
        value = Decimal(amounts.plain(raw))
    except (InvalidOperation, AttributeError):
        raise BankFileError(f"{where}: amount {text!r} is not a decimal number") from None
    if not value.is_finite():
        raise BankFileError(f"{where}: amount is not finite")
    if value == 0:
        raise BankFileError(f"{where}: amount is zero")
    return value


def _date(text, line):
    """YYYY-MM-DD, or month/day/year as US banks write it."""
    try:
        value = text.strip()
        parts = value.split("/")
        if len(parts) == 3 and len(parts[2]) in (2, 4):
            year = int(parts[2]) + (2000 if len(parts[2]) == 2 else 0)
            return date(year, int(parts[0]), int(parts[1])).isoformat()
        return date.fromisoformat(value).isoformat()
    except (ValueError, AttributeError):
        raise BankFileError(f"line {line}: date {text!r} is not YYYY-MM-DD or month/day/year") from None


def _csv_transactions(data, mapping):
    if mapping is None:
        raise BankFileError("A CSV file needs a column mapping. " + REFUSED)
    missing = [name for name in REQUIRED_FIELDS if name not in mapping.fields]
    if missing:
        raise BankFileError(f"The mapping has no column for: {', '.join(missing)}. {REFUSED}")
    try:
        rows = apply_mapping(parse_csv(data), mapping)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    errors, parsed = [], []
    for row in rows:
        try:
            parsed.append((row.source_row, _date(row.fields["date"], row.source_row),
                           _amount(row.fields["amount"], f"line {row.source_row}"),
                           row.fields.get("payee", ""), row.content_hash))
        except BankFileError as error:
            errors.append(str(error))
    if errors:
        raise BankFileError("; ".join(errors) + ". " + REFUSED)
    counts = {}
    out = []
    for _line, day, amount, payee, content in parsed:
        counts[content] = counts.get(content, 0) + 1
        out.append((f"csv:{content}:{counts[content]}", day, amount, payee))
    return out


def _ofx_transactions(data):
    try:
        statement = parse_ofx(data)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    issues = check_statement_completeness(statement)
    if issues:
        detail = "; ".join(f"{issue.kind} {issue.detail}" for issue in issues)
        raise BankFileError(f"Statement completeness check failed: {detail}. {REFUSED}")
    out = []
    for t in statement.transactions:
        out.append((f"ofx:{t.fitid}", t.posted, _amount(t.amount, f"transaction {t.fitid}"), t.name))
    return out


def _qif_transactions(data):
    try:
        records = parse_qif(data)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    counts = {}
    out = []
    for record in records:
        counts[record.content_hash] = counts.get(record.content_hash, 0) + 1
        out.append((f"qif:{record.content_hash}:{counts[record.content_hash]}", record.posted,
                    _amount(record.amount, f"record dated {record.posted}"), record.payee or record.memo))
    return out


def _pdf_transactions(data, mapping, ocr=None):
    import hashlib
    from aera import ocr as reader
    year = str((mapping or {}).get("year", "")).strip()
    if not year.isdigit() or len(year) != 4:
        raise BankFileError(f"Give the statement's year for dates without one. {REFUSED}")
    try:
        lines = reader.statement_lines(reader.pdf_pages(data, ocr=ocr), int(year))
    except reader.OcrError as error:
        raise BankFileError(f"{error} {REFUSED}") from None
    if not lines:
        raise BankFileError(f"No lines with a date and an amount were found in this PDF. {REFUSED}")
    counts, out = {}, []
    for line in lines:
        content = hashlib.sha256(f"{line['date']}|{line['amount']}|{line['description']}".encode()).hexdigest()[:16]
        counts[content] = counts.get(content, 0) + 1
        out.append((f"pdf:{line['page']}:{content}:{counts[content]}", line["date"], line["amount"],
                    line["description"]))
    return out


def pdf_page(provider_id):
    """The statement page a PDF line came from, or None for other lines."""
    parts = str(provider_id).split(":")
    return int(parts[1]) if len(parts) == 4 and parts[0] == "pdf" and parts[1].isdigit() else None


def parse_file(data, fmt, mapping=None, ocr=None):
    """Validated transactions from the file, as FeedTransaction objects. Raises BankFileError on any bad row."""
    if fmt == "pdf":
        raw = _pdf_transactions(data, mapping, ocr)
    elif fmt == "ofx":
        raw = _ofx_transactions(data)
    elif fmt == "qif":
        raw = _qif_transactions(data)
    elif fmt == "csv":
        raw = _csv_transactions(data, mapping)
    else:
        raise BankFileError(f"Format {fmt!r} is not supported. {REFUSED}")
    seen = set()
    for provider_id, *_rest in raw:
        if provider_id in seen:
            raise BankFileError(f"Repeated transaction ID {provider_id} in the file. {REFUSED}")
        seen.add(provider_id)
    check_balances(mapping, [amount for _id, _day, amount, _text in raw])
    return [FeedTransaction(provider_id, day, amount, text) for provider_id, day, amount, text in raw]


def check_balances(mapping, amounts):
    """When the statement's opening and closing balances are given, the lines must take one to the other.
    A difference usually means a misread sign or digit, or a missing page."""
    given = mapping if isinstance(mapping, dict) else {}
    opening, closing = (str(given.get(key, "")).strip() for key in ("opening", "closing"))
    if not opening and not closing:
        return
    try:
        start, end = (Decimal(plain_amount(value)) for value in (opening, closing))
    except ArithmeticError:
        raise BankFileError(f"Give both the opening and closing balance, or neither. {REFUSED}") from None
    total = start + sum((Decimal(str(amount)) for amount in amounts), Decimal("0"))
    if total != end:
        raise BankFileError(f"The lines take {start:.2f} to {total:.2f}, but the statement closes at {end:.2f} "
                            f"(difference {end - total:.2f}). Check signs, digits and missing pages. {REFUSED}")


def looks_reversed(transactions, account_type):
    """True when a card file lists charges as positive. A card has far more charges than payments, and Aera
    records a charge as money out (negative)."""
    if account_type != "CREDIT" or not transactions:
        return False
    positive = sum(1 for t in transactions if t.amount > 0)
    return positive > len(transactions) - positive


def csv_header(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise BankFileError(f"The CSV file is not UTF-8: {error}") from None
    try:
        return tuple(next(csv.reader(io.StringIO(text, newline=""))))
    except StopIteration:
        raise BankFileError("The CSV file is empty.") from None


def inspect_file(data, filename, fmt, mapping=None):
    """Detected format, its confidence, and the first rows, for the preview before import. A PDF needs its
    mapping ({"year"}) here too, and its preview adds each line's page."""
    detected = recognize_format(data, filename)
    if fmt == "csv":
        header = csv_header(data)
        try:
            rows = parse_csv(data)
        except ImportFormatError as error:
            raise BankFileError(f"{error}. {REFUSED}") from None
        sample = tuple(tuple(r.fields[h] for h in header) for r in rows[:SAMPLE_ROWS])
        return Preview("csv", detected.confidence, header, sample, len(rows))
    transactions = parse_file(data, fmt, mapping)
    if fmt == "pdf":
        header = ("Date", "Amount", "Description", "Page")
        sample = tuple((t.date, format(t.amount, "f"), t.description, str(pdf_page(t.provider_id)))
                       for t in transactions[:SAMPLE_ROWS])
        return Preview(fmt, detected.confidence, header, sample, len(transactions))
    header = ("Date", "Amount", "Description")
    sample = tuple((t.date, format(t.amount, "f"), t.description) for t in transactions[:SAMPLE_ROWS])
    return Preview(fmt, detected.confidence, header, sample, len(transactions))


def guess_mapping(header):
    """Column names that look like date, amount and payee, to pre-select in the mapping dialog."""
    def find(*words):
        for name in header:
            if any(word in name.lower() for word in words):
                return name
        return None
    return {"date": find("date"), "amount": find("amount"), "payee": find("payee", "description", "name")}


class FileAdapter:
    """Feed-boundary adapter over transactions already read from a file. No network."""

    def __init__(self, transactions):
        self.transactions = tuple(transactions)

    def fetch(self, credential, since):
        return list(self.transactions)


def saved_mapping(store, bank_account_id):
    """The CSV column mapping saved for this bank account, or None."""
    saved = load_state(store).get("import_mappings", {}).get(bank_account_id)
    return None if saved is None else ColumnMapping.from_dict(saved)


def save_mapping(store, bank_account_id, mapping):
    security.permit(store.path, "records")
    missing = [name for name in REQUIRED_FIELDS if name not in mapping.fields]
    if missing:
        raise BankFileError(f"The mapping has no column for: {', '.join(missing)}. Nothing was saved.")
    update_group(store, "import_mappings", dict,
                 lambda current: ({**current, bank_account_id: mapping.to_dict()}, None))


def import_bank_file(store, *, data, fmt, bank_account_id, granted_by, mapping=None):
    """Validate the whole file, then sync its lines into the company file. Returns the sync counts."""
    security.permit(store.path, "records")
    if not bank_account_id:
        raise BankFileError("No bank account is chosen for this feed. Nothing was imported.")
    if not granted_by or not isinstance(granted_by, str):
        raise BankFileError("The import needs an owner name for consent. Nothing was imported.")
    transactions = parse_file(data, fmt, mapping)
    consent = Consent(FILE_PROVIDER, granted_by, "read-transactions")
    credential = Credential(FILE_PROVIDER, "file-import")
    before = _line_ids(store)
    try:
        counts = sync_into_company(store, adapter=FileAdapter(transactions), credential=credential,
                                   consent=consent, since="", bank_account_id=bank_account_id)
    except BankReviewError as error:
        raise BankFileError(str(error)) from None
    added = [identity for identity in _line_ids(store) if identity not in before]
    if added:
        record = _log_import(store, data, fmt, bank_account_id, granted_by, added)
        if fmt == "pdf":  # keep the statement itself, so each line's page can be opened later
            from aera.attachment_store import AttachmentError, add_attachment
            try:
                add_attachment(store, f"bank-import:{record['import_id']}", "statement.pdf", data, added_by=granted_by)
            except AttachmentError as error:
                counts = dict(counts, note=f"The statement was not kept: {error}.")
    return counts


def line_source(store, provider_id):
    """For a line from a PDF statement: {"page", "import_id", "attachment_id"} of the kept statement, else None."""
    page = pdf_page(provider_id)
    if page is None:
        return None
    from aera.attachment_store import list_attachments
    for record in load_state(store).get("bank_imports") or []:
        if provider_id in record.get("provider_ids", ()):
            kept = list_attachments(store, f"bank-import:{record['import_id']}")
            return {"page": page, "import_id": record["import_id"],
                    "attachment_id": kept[0]["attachment_id"] if kept else ""}
    return {"page": page, "import_id": "", "attachment_id": ""}


def _line_ids(store):
    from aera.company_records import load_state
    book = load_state(store).get("bank_lines")
    return [] if book is None else [line.provider_id for line in book.lines]


def _log_import(store, data, fmt, bank_account_id, granted_by, provider_ids):
    """Keep which lines one file brought in, with the file's SHA-256 and size, so the whole import can be
    traced and reversed later. The file itself is not kept here (attach it as a document to keep it)."""
    import hashlib
    import uuid
    from datetime import datetime, timezone
    from aera.company_records import update_group
    record = {"import_id": uuid.uuid4().hex, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
              "format": fmt, "bank_account_id": bank_account_id, "granted_by": granted_by,
              "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "provider_ids": list(provider_ids), "reversal": None}

    def mutate(current):
        return (list(current) if isinstance(current, list) else []) + [record], record

    return update_group(store, "bank_imports", list, mutate)
