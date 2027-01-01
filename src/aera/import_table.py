"""Turn a CSV or Excel sheet with any layout into bank lines: the person picks the header row and the columns,
sees what will come in, and only then imports it."""
from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from aera import amounts

MAX_ROWS = 10000


class TableError(ValueError):
    pass


def read_grid(data, filename):
    """Every row of the CSV file or the first Excel sheet, as lists of text."""
    if data[:4] == b"PK\x03\x04":
        try:
            import openpyxl
            book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            rows = [["" if v is None else v.date().isoformat() if isinstance(v, datetime) else
                     repr(v) if isinstance(v, float) else str(v) for v in row]
                    for row in book.worksheets[0].iter_rows(values_only=True)]
        except Exception as error:
            raise TableError(f"This Excel file cannot be read ({error.__class__.__name__}).") from None
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
        first = text[:4096]
        delimiter = max(",;\t", key=first.count)
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    if len(rows) > MAX_ROWS:
        raise TableError(f"The file has more than {MAX_ROWS} rows. Split it and import each part.")
    width = max((len(r) for r in rows), default=0)
    if not width:
        raise TableError("The file is empty.")
    return [[str(c).strip() for c in r] + [""] * (width - len(r)) for r in rows]


def guess_header_row(rows):
    """The first of the top rows that names a date and some amount column, else the first row."""
    for number, row in enumerate(rows[:25]):
        words = " | ".join(row).lower()
        if ("date" in words or "posted" in words) and any(w in words for w in ("amount", "debit", "credit", "spent", "received",
                                                         "withdrawal", "deposit")):
            return number
    return 0


def guess_columns(header):
    def find(*words):
        return next((i for i, name in enumerate(header) if any(w in name.lower() for w in words)), None)
    spent, received = find("debit", "withdrawal", "spent", "charge"), find("credit", "deposit", "received")
    amount = find("amount")
    if amount is not None:
        spent = received = None
    date_column = find("date")
    return {"date": find("posted") if date_column is None else date_column, "description": find("description", "payee", "memo", "detail", "name"),
            "amount": amount, "spent": spent, "received": received}


def _date(text, day_first):
    text = text.split(" ")[0].split("T")[0]
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    found = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})", text)
    if not found:
        raise TableError(f"date {text!r} is not a date")
    first, second, year = (int(g) for g in found.groups())
    month, day = (second, first) if day_first else (first, second)
    try:
        return date(year + 2000 if year < 100 else year, month, day).isoformat()
    except ValueError:
        raise TableError(f"date {text!r} is not a date") from None


def _money(text):
    clean = text.replace(" ", "")
    if not clean or clean in ("-", "--"):
        return Decimal("0")
    negative = clean.startswith("(") and clean.endswith(")") or clean.endswith("-")
    clean = clean.strip("()").rstrip("-")
    try:
        # "1,200.00" is grouping; "12,50" is a decimal comma, which is refused rather than read as 1250.
        value = Decimal(amounts.plain(clean))
    except InvalidOperation:
        raise TableError(f"amount {text!r} is not a number") from None
    if not value.is_finite():
        raise TableError(f"amount {text!r} is not a number")
    return (-abs(value) if negative else value).quantize(Decimal("0.01"))


def convert(rows, header_row, columns, day_first=False):
    """(lines, skipped). lines: (row number, date, amount, description). skipped: (row number, reason)."""
    if not 0 <= header_row < len(rows):
        raise TableError("Choose the header row.")
    at = {k: v for k, v in columns.items() if isinstance(v, int) and 0 <= v < len(rows[header_row])}
    if "date" not in at:
        raise TableError("Choose the date column.")
    if "amount" not in at and not ({"spent", "received"} & set(at)):
        raise TableError("Choose the amount column, or the money out and money in columns.")
    lines, skipped = [], []
    for number, row in enumerate(rows[header_row + 1:], header_row + 2):
        if not any(row):
            continue
        try:
            day = _date(row[at["date"]], day_first)
            if "amount" in at:
                value = _money(row[at["amount"]])
            else:
                value = (abs(_money(row[at["received"]])) if "received" in at else Decimal("0")) - (
                    abs(_money(row[at["spent"]])) if "spent" in at else Decimal("0"))
            if not value:
                raise TableError("no amount")
        except TableError as error:
            skipped.append((number, str(error)))
            continue
        lines.append((number, day, value, row[at["description"]] if "description" in at else ""))
    return lines, skipped


def to_csv(lines):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["date", "amount", "payee"])
    for _row, day, amount, description in lines:
        writer.writerow([day, format(amount, "f"), " ".join(str(description).split())])
    return out.getvalue().encode("utf-8")
