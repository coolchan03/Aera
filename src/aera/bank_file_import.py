"""Bank statement files (OFX/QFX, QIF, CSV, Excel, text PDF and pasted clipboard text) brought into the saved bank lines.

Parsing and validation are pure. Every row of a file is validated before anything is written: one bad row
refuses the whole file, with the line number and reason, so a partial file is never imported silently.
The accepted rows go through aera.bank_review.sync_into_company, the same path as a SimpleFIN sync, so
re-importing the same file adds nothing and a changed line under a known ID is counted for review only.

Stable IDs (provider IDs) come from the file contents:
- OFX/QFX: "ofx:" + the bank's FITID (the statement's own transaction ID).
- QIF: "qif:" + the record's content hash + its occurrence number within the file.
- CSV: "csv:" + the row's content hash + its occurrence number within the file.
- Excel: "xlsx:" + the row's content hash + its occurrence number within the file.
- Clipboard: "clipboard:" + the row's content hash + its occurrence number within the paste.
- PDF: "pdf:" + the line's content hash + its occurrence number within the document. Only text-based
  statements with lines of the form "YYYY-MM-DD description amount" are read; scanned PDFs are refused.
Identical rows that legitimately repeat in one file keep distinct IDs through the occurrence number.
"""
import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from aera.bank_review import BankReviewError, sync_into_company
from aera.company_records import load_state, update_group
from aera.feeds import Consent, Credential, FeedTransaction
from aera.imports import (ColumnMapping, ImportFormatError, apply_mapping, check_statement_completeness,
                          parse_clipboard, parse_csv, parse_ofx, parse_pdf_statement, parse_qif,
                          parse_xlsx, recognize_format)

FORMATS = ("ofx", "qif", "csv", "xlsx", "clipboard", "pdf")
MAPPED_FORMATS = ("csv", "xlsx", "clipboard")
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
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError):
        raise BankFileError(f"{where}: amount {text!r} is not a decimal number") from None
    if not value.is_finite():
        raise BankFileError(f"{where}: amount is not finite")
    if value == 0:
        raise BankFileError(f"{where}: amount is zero")
    return value


def _date(text, line):
    try:
        return date.fromisoformat(text.strip()).isoformat()
    except (ValueError, AttributeError):
        raise BankFileError(f"line {line}: date {text!r} is not YYYY-MM-DD") from None


def _mapped_transactions(rows, mapping, where, prefix):
    """Shared date/amount/payee validation for CSV, Excel and clipboard rows."""
    if mapping is None:
        raise BankFileError(f"A {where} file needs a column mapping. " + REFUSED)
    missing = [name for name in REQUIRED_FIELDS if name not in mapping.fields]
    if missing:
        raise BankFileError(f"The mapping has no column for: {', '.join(missing)}. {REFUSED}")
    try:
        mapped = apply_mapping(rows, mapping)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    errors, parsed = [], []
    for row in mapped:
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
        out.append((f"{prefix}:{content}:{counts[content]}", day, amount, payee))
    return out


def _csv_transactions(data, mapping):
    try:
        rows = parse_csv(data)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    return _mapped_transactions(rows, mapping, "CSV", "csv")


def _xlsx_transactions(data, mapping):
    try:
        rows = parse_xlsx(data)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    return _mapped_transactions(rows, mapping, "Excel", "xlsx")


def _clipboard_transactions(data, mapping):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise BankFileError(f"The pasted text is not UTF-8: {error}. {REFUSED}") from None
    try:
        rows = parse_clipboard(text)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    return _mapped_transactions(rows, mapping, "pasted", "clipboard")


def _pdf_transactions(data):
    try:
        rows = parse_pdf_statement(data)
    except ImportFormatError as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    if not rows:
        raise BankFileError("The PDF has no statement lines that match 'YYYY-MM-DD description amount'. "
                            "Nothing was imported.")
    counts = {}
    out = []
    for row in rows:
        try:
            day = _date(row.fields["Date"], row.source_row)
            amount = _amount(row.fields["Amount"], f"line {row.source_row}")
        except BankFileError as error:
            raise BankFileError(f"{error}. {REFUSED}") from None
        payee = row.fields.get("Description", "")
        counts[row.content_hash] = counts.get(row.content_hash, 0) + 1
        out.append((f"pdf:{row.content_hash}:{counts[row.content_hash]}", day, amount, payee))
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


def parse_file(data, fmt, mapping=None):
    """Validated transactions from the file, as FeedTransaction objects. Raises BankFileError on any bad row."""
    if fmt == "ofx":
        raw = _ofx_transactions(data)
    elif fmt == "qif":
        raw = _qif_transactions(data)
    elif fmt == "csv":
        raw = _csv_transactions(data, mapping)
    elif fmt == "xlsx":
        raw = _xlsx_transactions(data, mapping)
    elif fmt == "clipboard":
        raw = _clipboard_transactions(data, mapping)
    elif fmt == "pdf":
        raw = _pdf_transactions(data)
    else:
        raise BankFileError(f"Format {fmt!r} is not supported. {REFUSED}")
    seen = set()
    for provider_id, *_rest in raw:
        if provider_id in seen:
            raise BankFileError(f"Repeated transaction ID {provider_id} in the file. {REFUSED}")
        seen.add(provider_id)
    return [FeedTransaction(provider_id, day, amount, text) for provider_id, day, amount, text in raw]


def csv_header(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise BankFileError(f"The CSV file is not UTF-8: {error}") from None
    try:
        return tuple(next(csv.reader(io.StringIO(text, newline=""))))
    except StopIteration:
        raise BankFileError("The CSV file is empty.") from None


def table_header(data, fmt):
    """Column headers for a mapped format: CSV, Excel or pasted text."""
    if fmt == "csv":
        return csv_header(data)
    try:
        if fmt == "xlsx":
            rows = parse_xlsx(data)
        elif fmt == "clipboard":
            rows = parse_clipboard(data.decode("utf-8-sig"))
        else:
            raise BankFileError(f"Format {fmt!r} has no column header. {REFUSED}")
    except (ImportFormatError, UnicodeDecodeError) as error:
        raise BankFileError(f"{error}. {REFUSED}") from None
    if not rows:
        raise BankFileError("The file has no data rows. Nothing was imported.")
    return tuple(rows[0].fields)


def inspect_file(data, filename, fmt):
    """Detected format, its confidence, and the first rows, for the preview before import."""
    detected = recognize_format(data, filename)
    if fmt in MAPPED_FORMATS:
        try:
            if fmt == "csv":
                header = csv_header(data)
                rows = parse_csv(data)
            elif fmt == "xlsx":
                rows = parse_xlsx(data)
                header = tuple(rows[0].fields) if rows else ()
            else:
                rows = parse_clipboard(data.decode("utf-8-sig"))
                header = tuple(rows[0].fields) if rows else ()
        except (ImportFormatError, UnicodeDecodeError) as error:
            raise BankFileError(f"{error}. {REFUSED}") from None
        sample = tuple(tuple(r.fields[h] for h in header) for r in rows[:SAMPLE_ROWS])
        return Preview(fmt, detected.confidence, header, sample, len(rows))
    transactions = parse_file(data, fmt)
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
    missing = [name for name in REQUIRED_FIELDS if name not in mapping.fields]
    if missing:
        raise BankFileError(f"The mapping has no column for: {', '.join(missing)}. Nothing was saved.")
    update_group(store, "import_mappings", dict,
                 lambda current: ({**current, bank_account_id: mapping.to_dict()}, None))


def import_bank_file(store, *, data, fmt, bank_account_id, granted_by, mapping=None):
    """Validate the whole file, then sync its lines into the company file. Returns the sync counts."""
    if not bank_account_id:
        raise BankFileError("No bank account is chosen for this feed. Nothing was imported.")
    if not granted_by or not isinstance(granted_by, str):
        raise BankFileError("The import needs an owner name for consent. Nothing was imported.")
    transactions = parse_file(data, fmt, mapping)
    consent = Consent(FILE_PROVIDER, granted_by, "read-transactions")
    credential = Credential(FILE_PROVIDER, "file-import")
    try:
        return sync_into_company(store, adapter=FileAdapter(transactions), credential=credential,
                                 consent=consent, since="", bank_account_id=bank_account_id)
    except BankReviewError as error:
        raise BankFileError(str(error)) from None
