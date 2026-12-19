"""Import a chart of accounts from CSV through the validated account-create path.

The CSV has a header with required columns name and type, and optional columns code, parent_code and
placeholder. parent_code names an existing account's code or a row earlier in the same file; an empty
parent_code puts the account at the top level (the company root). Every row is validated before any
account is created. Each created account goes through CompanyService.create_account, so it is checked
and read back by the native engine. Import stops at the first engine refusal and reports how many
accounts were created before it.
"""
import csv
import io
from uuid import uuid4

from aera.account_changes import EDITABLE_TYPES

REQUIRED_COLUMNS = ("name", "type")
OPTIONAL_COLUMNS = ("code", "parent_code", "placeholder")
_TRUTHY = {"true", "yes", "1"}


class ChartImportError(ValueError):
    pass


def _bool(text, line):
    value = (text or "").strip().lower()
    if value in _TRUTHY:
        return True
    if value in ("", "false", "no", "0"):
        return False
    raise ChartImportError(f"line {line}: placeholder must be true or false")


def parse_chart_csv(text):
    """Parse CSV text into validated row dicts. Raises ChartImportError with the line number."""
    if not isinstance(text, str) or not text.strip():
        raise ChartImportError("the chart file is empty")
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ChartImportError("the chart file has no header row")
    header = {(name or "").strip().lower() for name in reader.fieldnames}
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise ChartImportError("the chart header is missing column(s): " + ", ".join(missing))
    unknown = header - set(REQUIRED_COLUMNS) - set(OPTIONAL_COLUMNS)
    if unknown:
        raise ChartImportError("unknown chart column(s): " + ", ".join(sorted(unknown)))
    rows = []
    for line, raw in enumerate(reader, start=2):
        values = {(k or "").strip().lower(): (v or "").strip() if isinstance(v, str) else "" for k, v in raw.items()}
        name = values.get("name", "")
        kind = values.get("type", "").upper()
        if not name:
            raise ChartImportError(f"line {line}: name is required")
        if len(name) > 200:
            raise ChartImportError(f"line {line}: name is longer than 200 characters")
        if kind not in EDITABLE_TYPES:
            raise ChartImportError(f"line {line}: type must be one of: " + ", ".join(EDITABLE_TYPES))
        code = values.get("code", "")
        if len(code) > 50:
            raise ChartImportError(f"line {line}: code is longer than 50 characters")
        rows.append({"name": name, "account_type": kind, "code": code,
                     "parent_code": values.get("parent_code", ""),
                     "placeholder": _bool(values.get("placeholder", ""), line)})
    if not rows:
        raise ChartImportError("the chart file has no account rows")
    return rows


def build_chart_plan(rows, chart):
    """Check rows against the chart of the open company. Returns a list of create_account specs.

    chart is the saved chart dict: {"root_id": ..., "accounts": [{"account_id", "name", "code", ...}]}.
    A parent_code must match an existing account code or an earlier row's code.
    """
    root_id = chart.get("root_id")
    if not root_id:
        raise ChartImportError("this company has no saved chart, so accounts cannot be imported")
    by_code = {a.get("code", ""): a["account_id"] for a in chart.get("accounts", []) if a.get("code")}
    new_codes = set()
    plan = []
    for index, row in enumerate(rows, start=1):
        code = row["code"]
        if code:
            if code in by_code or code in new_codes:
                raise ChartImportError(f"row {index}: code {code!r} already exists")
            new_codes.add(code)
        parent_code = row["parent_code"]
        if parent_code == "":
            parent_id = root_id
        elif parent_code in by_code:
            parent_id = by_code[parent_code]
        else:
            raise ChartImportError(
                f"row {index}: parent_code {parent_code!r} is not an existing code or an earlier row's code")
        spec = {"name": row["name"], "account_type": row["account_type"], "code": code,
                "parent_id": parent_id, "placeholder": row["placeholder"], "description": ""}
        plan.append(spec)
        if code:
            # Later rows may name this row as their parent. The created id is only known after the
            # engine call; the service resolves parent references by code through the saved chart.
            by_code[code] = ("new", index - 1)
    # Resolve new-parent references: each "new" entry is replaced by the id the engine returned.
    return plan


def import_chart_csv(service, path, csv_text, *, actor, approved=False):
    """Create the accounts in csv_text on the company at path. Returns the created specs (with ids)."""
    from aera import chart_records
    from aera.storage import CompanyStore
    rows = parse_chart_csv(csv_text)
    store = CompanyStore(path)
    chart = chart_records.read_chart(store) or {}
    plan = build_chart_plan(rows, chart)
    by_code = {a.get("code", ""): a["account_id"] for a in chart.get("accounts", []) if a.get("code")}
    created = []
    for index, spec in enumerate(plan):
        parent = spec["parent_id"]
        if isinstance(parent, tuple):
            parent = by_code.get(rows[index]["parent_code"])
            if parent is None:
                raise ChartImportError(f"row {index + 1}: parent account was not created")
        body = {k: spec[k] for k in ("name", "account_type", "code", "placeholder", "description")}
        expected = CompanyStore(path).read().generation
        try:
            receipt = service.create_account(path, command_id=str(uuid4()), parent_id=parent,
                                             expected_generation=expected, actor=actor,
                                             approved=approved, **body)
        except Exception as error:
            raise ChartImportError(
                f"row {index + 1} ({spec['name']}) was refused after {len(created)} account(s) were created: "
                f"{error}") from error
        created.append({"account_id": receipt.native_transaction_id, "name": spec["name"],
                        "code": spec["code"], "account_type": spec["account_type"], "parent_id": parent})
        if spec["code"]:
            by_code[spec["code"]] = receipt.native_transaction_id
    return created
