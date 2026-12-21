"""Chart import file reader: CSV with a header row.

Required columns: name, type. Optional: code, parent_code, placeholder.
- parent_code is empty for a top-level account, or the code of an existing placeholder account, or the
  code of an earlier placeholder row in the same file.
- placeholder accepts true/false/yes/no/1/0 (empty means false).

Only reads and shapes the rows; aera.account_changes and aera.company validate and import them.
"""
import csv
import io

COLUMNS = ("code", "name", "type", "parent_code", "placeholder")
REQUIRED = ("name", "type")
_TRUE = ("true", "yes", "1")
_FALSE = ("", "false", "no", "0")


class ChartImportError(ValueError):
    """The chart file cannot be read as a chart list. Nothing was imported."""


def parse_chart_csv(text):
    """Parse chart CSV text into row dicts with name, code, account_type, parent_code, placeholder."""
    if not isinstance(text, str):
        raise ChartImportError("The chart file must be text.")
    text = text.lstrip("\ufeff")
    if not text.strip():
        raise ChartImportError("The chart file is empty. Nothing was imported.")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise ChartImportError("The chart file is empty. Nothing was imported.") from None
    names = [column.strip().lower() for column in header]
    if len(set(names)) != len(names):
        raise ChartImportError("The chart file has a duplicate column name.")
    unknown = [name for name in names if name not in COLUMNS]
    if unknown:
        raise ChartImportError("Unknown chart column(s): " + ", ".join(unknown) + ". Allowed columns: "
                               + ", ".join(COLUMNS) + ".")
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise ChartImportError("The chart file needs these columns: " + ", ".join(missing) + ".")
    rows = []
    for line, values in enumerate(reader, start=2):
        if not any(value.strip() for value in values):
            continue
        if len(values) != len(names):
            raise ChartImportError(f"Line {line}: expected {len(names)} value(s), found {len(values)}.")
        record = {name: value.strip() for name, value in zip(names, values)}
        flag = record.get("placeholder", "").lower()
        if flag not in _TRUE + _FALSE:
            raise ChartImportError(f"Line {line}: placeholder must be true or false.")
        rows.append({"name": record["name"], "code": record.get("code", ""),
                     "account_type": record["type"], "parent_code": record.get("parent_code", ""),
                     "placeholder": flag in _TRUE})
    if not rows:
        raise ChartImportError("The chart file has no account rows. Nothing was imported.")
    return rows
