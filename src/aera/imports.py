"""Import inbox parsers. Pure logic: no ledger mutation happens here."""
from dataclasses import dataclass
from hashlib import sha256
from html import unescape
import csv
import io
import re

from aera.amounts import plain


class ImportFormatError(ValueError):
    pass


@dataclass(frozen=True)
class ImportRow:
    source_row: int
    fields: dict
    content_hash: str


def _row_hash(header, values):
    canonical = "\x1f".join(f"{h}={v}" for h, v in zip(header, values))
    return sha256(canonical.encode("utf-8")).hexdigest()


def parse_csv(data: bytes, required=()):
    """Parse CSV bytes into ImportRow objects; source_row is the 1-based file line of the data row."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ImportFormatError(f"not UTF-8: {error}") from error
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise ImportFormatError("empty file") from None
    missing = [name for name in required if name not in header]
    if missing:
        raise ImportFormatError(f"missing columns: {', '.join(missing)}")
    rows = []
    for line_number, values in enumerate(reader, start=2):
        if not values:
            continue
        if len(values) != len(header):
            raise ImportFormatError(f"line {line_number}: expected {len(header)} fields, got {len(values)}")
        rows.append(ImportRow(line_number, dict(zip(header, values)), _row_hash(header, values)))
    return rows


@dataclass(frozen=True)
class OfxTransaction:
    fitid: str
    posted: str
    amount: str
    name: str
    content_hash: str


@dataclass(frozen=True)
class OfxStatement:
    currency: str
    statement_start: str
    statement_end: str
    ledger_balance: str
    transactions: tuple


def _ofx_date(value):
    digits = value[:8]
    if len(digits) != 8 or not digits.isdigit():
        raise ImportFormatError(f"invalid OFX date: {value!r}")
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"


def _tag(block, name, required=True):
    import re
    match = re.search(rf"<{name}>([^<\r\n]*)", block)
    if match is None:
        if required:
            raise ImportFormatError(f"missing OFX tag: {name}")
        return None
    return match.group(1).strip()


def parse_ofx(data: bytes):
    """Parse OFX 1.x SGML bank statements. Amounts stay exact decimal strings."""
    import re
    try:
        text = data.decode("cp1252", errors="strict")
    except UnicodeDecodeError as error:
        raise ImportFormatError(f"undecodable OFX: {error}") from error
    if "<STMTRS>" not in text:
        raise ImportFormatError("no bank statement block (STMTRS)")
    currency = _tag(text, "CURDEF")
    start = _ofx_date(_tag(text, "DTSTART"))
    end = _ofx_date(_tag(text, "DTEND"))
    balance = _tag(text, "BALAMT")
    transactions = []
    for block in re.findall(r"<STMTTRN>(.*?)(?=<STMTTRN>|</BANKTRANLIST>|$)", text, re.S):
        fitid = _tag(block, "FITID")
        posted = _ofx_date(_tag(block, "DTPOSTED"))
        amount = _tag(block, "TRNAMT")
        name = unescape(_tag(block, "NAME", required=False) or _tag(block, "MEMO", required=False) or "")
        canonical = "\x1f".join((fitid, posted, amount, name))
        transactions.append(OfxTransaction(fitid, posted, amount, name,
                                           sha256(canonical.encode("utf-8")).hexdigest()))
    return OfxStatement(currency, start, end, balance, tuple(transactions))


@dataclass(frozen=True)
class QifRecord:
    posted: str
    amount: str
    payee: str
    memo: str
    content_hash: str


def parse_qif(data: bytes):
    """Parse QIF bank transaction records (!Type:Bank). Dates are M/D/Y with optional 'yy.
    Only the bank type is supported; other QIF types are rejected explicitly."""
    try:
        text = data.decode("cp1252", errors="strict")
    except UnicodeDecodeError as error:
        raise ImportFormatError(f"undecodable QIF: {error}") from error
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or lines[0] not in ("!Type:Bank", "!Type:CCard"):
        raise ImportFormatError("only !Type:Bank and !Type:CCard QIF are supported")
    records, current = [], {}
    for line in lines[1:]:
        if line == "^":
            records.append(current)
            current = {}
        else:
            current[line[0]] = line[1:]
    if current:
        records.append(current)
    result = []
    for number, record in enumerate(records, start=1):
        if "D" not in record or "T" not in record:
            raise ImportFormatError(f"record {number}: missing date or amount")
        try:
            month, day, year = record["D"].replace("'", "/").split("/")
            year = int(year)
            year = year + 2000 if year < 100 else year
            posted = f"{year:04d}-{int(month):02d}-{int(day):02d}"
        except ValueError:
            raise ImportFormatError(f"record {number}: date {record['D']!r} is not month/day/year") from None
        amount = plain(record["T"])
        payee, memo = record.get("P", ""), record.get("M", "")
        canonical = "\x1f".join((posted, amount, payee, memo))
        result.append(QifRecord(posted, amount, payee, memo,
                                sha256(canonical.encode("utf-8")).hexdigest()))
    return result


@dataclass(frozen=True)
class IifSplit:
    account: str
    amount: str
    memo: str


@dataclass(frozen=True)
class IifTransaction:
    posted: str
    account: str
    amount: str
    payee: str
    splits: tuple
    content_hash: str


def parse_iif(data: bytes):
    """Parse QuickBooks IIF transactions: TRNS with SPL children, ended by ENDTRNS.
    Only TRNS/SPL/ENDTRNS records with their !header lines are supported."""
    try:
        text = data.decode("cp1252", errors="strict")
    except UnicodeDecodeError as error:
        raise ImportFormatError(f"undecodable IIF: {error}") from error
    trns_header = spl_header = None
    results, parent, splits = [], None, []
    for number, raw in enumerate(text.splitlines(), start=1):
        fields = raw.split("\t")
        kind = fields[0]
        if kind == "!TRNS":
            trns_header = fields
        elif kind == "!SPL":
            spl_header = fields
        elif kind == "!ENDTRNS":
            continue
        elif kind == "TRNS":
            if trns_header is None:
                raise ImportFormatError("TRNS before !TRNS header")
            parent = dict(zip(trns_header[1:], fields[1:]))
            splits = []
        elif kind == "SPL":
            if spl_header is None or parent is None:
                raise ImportFormatError(f"line {number}: SPL without header or parent")
            s = dict(zip(spl_header[1:], fields[1:]))
            splits.append(IifSplit(s["ACCNT"], s["AMOUNT"], s.get("MEMO", "")))
        elif kind == "ENDTRNS":
            if parent is None:
                raise ImportFormatError(f"line {number}: ENDTRNS without TRNS")
            m, d, y = parent["DATE"].split("/")
            posted = f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
            canonical = "\x1f".join((posted, parent["ACCNT"], parent["AMOUNT"], parent.get("NAME", "")))
            results.append(IifTransaction(posted, parent["ACCNT"], parent["AMOUNT"],
                                          parent.get("NAME", ""), tuple(splits),
                                          sha256(canonical.encode("utf-8")).hexdigest()))
            parent, splits = None, []
    return results


@dataclass(frozen=True)
class Classified:
    row: object
    status: str  # "new", "duplicate" (matches existing), or "conflict" (repeats earlier row in this file)


def classify_against_existing(rows, known_hashes):
    """Mark rows as new, duplicate of an already-posted/imported record, or an in-file repeat (conflict).
    Identical content is never silently posted twice."""
    seen = set()
    result = []
    for row in rows:
        if row.content_hash in known_hashes:
            status = "duplicate"
        elif row.content_hash in seen:
            status = "conflict"
        else:
            status = "new"
        seen.add(row.content_hash)
        result.append(Classified(row, status))
    return result


def parse_clipboard(text: str, required=()):
    """Parse pasted text: tab-separated when the first line has tabs, otherwise comma-separated."""
    if not text.strip():
        raise ImportFormatError("empty clipboard text")
    first = text.splitlines()[0]
    if "\t" in first:
        rows = []
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t")
        header = next(reader)
        missing = [name for name in required if name not in header]
        if missing:
            raise ImportFormatError(f"missing columns: {', '.join(missing)}")
        for line_number, values in enumerate(reader, start=2):
            if not values:
                continue
            if len(values) != len(header):
                raise ImportFormatError(f"line {line_number}: expected {len(header)} fields, got {len(values)}")
            rows.append(ImportRow(line_number, dict(zip(header, values)), _row_hash(header, values)))
        return rows
    return parse_csv(text.encode("utf-8"), required=required)


@dataclass(frozen=True)
class ColumnMapping:
    name: str
    fields: dict  # Aera field name -> source column header

    def to_dict(self):
        return {"name": self.name, "fields": dict(self.fields)}

    @classmethod
    def from_dict(cls, value):
        return cls(value["name"], dict(value["fields"]))


def apply_mapping(rows, mapping: ColumnMapping):
    """Project parsed rows onto Aera field names using a saved mapping.
    A mapping may not reference a source column the file does not have."""
    if not rows:
        return []
    available = set(rows[0].fields)
    missing = sorted(col for col in mapping.fields.values() if col not in available)
    if missing:
        raise ImportFormatError(f"mapping references missing columns: {', '.join(missing)}")
    return [ImportRow(row.source_row,
                      {aera: row.fields[src] for aera, src in mapping.fields.items()},
                      row.content_hash)
            for row in rows]


@dataclass(frozen=True)
class CompletenessIssue:
    kind: str
    detail: str


def check_statement_completeness(statement):
    """Flag transactions outside the statement period and repeated bank transaction IDs."""
    issues = []
    for t in statement.transactions:
        if not (statement.statement_start <= t.posted <= statement.statement_end):
            issues.append(CompletenessIssue("outside_period", f"{t.fitid} posted {t.posted}"))
    seen = set()
    for t in statement.transactions:
        if t.fitid in seen:
            issues.append(CompletenessIssue("repeated_fitid", t.fitid))
        seen.add(t.fitid)
    return issues


@dataclass(frozen=True)
class Recognition:
    format: str        # "ofx", "qif", "iif", "csv" or "unknown"
    confidence: float  # below 0.9 should go to manual review


def recognize_format(data: bytes, filename: str = "") -> Recognition:
    """Guess the import format from content. Content wins; the filename only breaks ties."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]  # UTF-8 byte-order mark before a text header
    if data[:5] == b"%PDF-":
        # Text extraction is separate; a PDF is never auto-accepted (scanned pages need review).
        return Recognition("pdf", 0.6)
    if data[:4] == b"PK\x03\x04":
        # A ZIP container is also used by other formats; only the extension makes it Excel.
        if filename.lower().endswith((".xlsx", ".xlsm")):
            return Recognition("xlsx", 0.9)
        return Recognition("unknown", 0.0)
    head = data[:2048].decode("cp1252", errors="replace")
    stripped = head.lstrip()
    if stripped.startswith("OFXHEADER:") or "<OFX>" in head:
        return Recognition("ofx", 0.95)
    if stripped.startswith("!Type:"):
        return Recognition("qif", 0.95)
    if stripped.startswith("!TRNS") or stripped.startswith("!ACCNT"):
        return Recognition("iif", 0.95)
    first = head.splitlines()[0] if head.splitlines() else ""
    if "\x00" not in head and ("," in first or "\t" in first):
        return Recognition("csv", 0.7)
    return Recognition("unknown", 0.0)


def _xlsx_text(value):
    """Cell value to import text. Numbers use their shortest decimal form (no binary float noise)."""
    import datetime
    from decimal import Decimal
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime.datetime):
        return value.date().isoformat() if value.time() == datetime.time(0) else value.isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        text = format(Decimal(repr(value)), "f")
        return text
    return str(value)


def parse_xlsx(data: bytes, sheet=None, required=()):
    """Parse the first (or named) worksheet. Needs openpyxl; fails closed if it is not installed.
    Cached formula results are read; formulas never evaluated here."""
    try:
        import openpyxl
    except ImportError as error:
        raise ImportFormatError("openpyxl is required for XLSX import") from error
    try:
        workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:
        raise ImportFormatError(f"not a readable XLSX workbook: {error}") from error
    if sheet is not None and sheet not in workbook.sheetnames:
        raise ImportFormatError(f"no sheet named {sheet!r}")
    rows_iter = (workbook[sheet] if sheet else workbook.worksheets[0]).iter_rows(values_only=True)
    try:
        header = [_xlsx_text(v) for v in next(rows_iter)]
    except StopIteration:
        raise ImportFormatError("empty worksheet") from None
    missing = [name for name in required if name not in header]
    if missing:
        raise ImportFormatError(f"missing columns: {', '.join(missing)}")
    result = []
    for line_number, row in enumerate(rows_iter, start=2):
        values = [_xlsx_text(v) for v in row][:len(header)]
        values += [""] * (len(header) - len(values))
        if not any(values):
            continue
        result.append(ImportRow(line_number, dict(zip(header, values)), _row_hash(header, values)))
    return result


_PDF_STATEMENT_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+(.+?)\s+(-?\d+\.\d{2})$")


def parse_pdf_statement(data: bytes):
    """Rows from a text-based PDF statement lines: 'YYYY-MM-DD description amount'.
    Scanned PDFs without a text layer fail closed; OCR is not implemented here."""
    if data[:5] != b"%PDF-":
        raise ImportFormatError("not a PDF document")
    try:
        import pypdf
    except ImportError as error:
        raise ImportFormatError("pypdf is required for PDF import") from error
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except Exception as error:
        raise ImportFormatError(f"not a readable PDF: {error}") from error
    if not text.strip():
        raise ImportFormatError("no text layer; scanned PDFs need OCR, which is not implemented")
    header = ["Date", "Description", "Amount"]
    result = []
    line_number = 0
    for line in text.splitlines():
        line_number += 1
        match = _PDF_STATEMENT_LINE.match(line.strip())
        if not match:
            continue
        values = [match.group(1), match.group(2), match.group(3)]
        result.append(ImportRow(line_number, dict(zip(header, values)), _row_hash(header, values)))
    return result
