"""Import inbox parsers. Pure logic: no ledger mutation happens here."""
from dataclasses import dataclass
from hashlib import sha256
import csv
import io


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
        name = _tag(block, "NAME", required=False) or ""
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
    if not lines or lines[0] != "!Type:Bank":
        raise ImportFormatError("only !Type:Bank QIF is supported")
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
        month, day, year = record["D"].replace("'", "/").split("/")
        year = int(year)
        year = year + 2000 if year < 100 else year
        posted = f"{year:04d}-{int(month):02d}-{int(day):02d}"
        amount = record["T"].replace(",", "")
        payee, memo = record.get("P", ""), record.get("M", "")
        canonical = "\x1f".join((posted, amount, payee, memo))
        result.append(QifRecord(posted, amount, payee, memo,
                                sha256(canonical.encode("utf-8")).hexdigest()))
    return result
