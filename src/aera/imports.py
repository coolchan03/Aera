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
