"""Report designer: saved custom reports built from a base report plus computed rows.

A design picks a base report (Profit and Loss, Balance Sheet or Trial Balance), the account
rows to keep in the chosen order, and optional formula rows computed from those rows with
the safe formula evaluator in ``aera.formulas``. Designs are versioned by stable id and
stored in the company file's records group ``report_designer``. Nothing here changes the
ledger or any figure in the base report.
"""
from dataclasses import dataclass, field, replace
from decimal import Decimal
import hashlib
import json

from aera.company_records import load_state, update_group
from aera.formulas import FormulaDivisionError, FormulaError, evaluate
from aera.snapshots import BASES, SnapshotError, make_snapshot

GROUP = "report_designer"
KINDS = ("profit_and_loss", "balance_sheet", "trial_balance")
KIND_LABELS = {"profit_and_loss": "Profit and Loss", "balance_sheet": "Balance Sheet",
               "trial_balance": "Trial Balance"}
FILTER_FIELDS = ("customer", "vendor", "project", "location", "department", "class", "fund")
MAX_ROWS = 100
MAX_FORMULAS = 40


class DesignerError(ValueError):
    """Refused with a reason. Nothing was saved or computed."""


@dataclass(frozen=True)
class Design:
    name: str
    kind: str
    accounts: tuple = ()
    formulas: tuple = ()  # tuple of (label, expression)
    definition_id: str = ""
    version: int = 0

    def to_dict(self):
        return {"name": self.name, "kind": self.kind, "accounts": list(self.accounts),
                "formulas": [{"label": label, "expression": expr} for label, expr in self.formulas]}

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise DesignerError("A saved report design must be an object.")
        allowed = {"name", "kind", "accounts", "formulas"}
        unknown = set(value) - allowed
        if unknown:
            raise DesignerError(f"Saved report design has unknown fields: {', '.join(sorted(unknown))}.")
        formulas = value.get("formulas", ())
        if not isinstance(formulas, (list, tuple)):
            raise DesignerError("Saved report design formulas must be a list.")
        pairs = []
        for item in formulas:
            if not isinstance(item, dict) or set(item) != {"label", "expression"}:
                raise DesignerError("Each saved formula needs a label and an expression.")
            pairs.append((str(item["label"]), str(item["expression"])))
        accounts = value.get("accounts", ())
        if not isinstance(accounts, (list, tuple)) or not all(isinstance(a, str) for a in accounts):
            raise DesignerError("Saved report design accounts must be a list of text.")
        return cls(str(value.get("name", "")), str(value.get("kind", "")), tuple(accounts), tuple(pairs))

    def content_hash(self):
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def identifier(text):
    """Turn a row label into a formula name: ASCII letters, digits and underscore."""
    cleaned = "".join(ch if (ch.isascii() and (ch.isalnum() or ch == "_")) else "_" for ch in str(text)).strip("_")
    if not cleaned:
        cleaned = "row"
    if cleaned[0].isdigit():
        cleaned = "r_" + cleaned
    return cleaned


def _identifiers(labels):
    """Unique formula identifiers for labels, in order (deterministic dedupe with _2, _3...)."""
    out, used = [], set()
    for label in labels:
        base = identifier(label)
        name, count = base, 2
        while name in used:
            name = f"{base}_{count}"
            count += 1
        used.add(name)
        out.append(name)
    return tuple(out)


def _clean_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise DesignerError(f"Each {label} needs text.")
    text = value.strip()
    if "\n" in text or "\r" in text:
        raise DesignerError(f"Each {label} must be on one line.")
    return text


def _clean_formulas(formulas):
    if isinstance(formulas, (str, bytes)) or not isinstance(formulas, (list, tuple)):
        raise DesignerError("Formulas must be a list of (label, expression) pairs.")
    if len(formulas) > MAX_FORMULAS:
        raise DesignerError(f"Use at most {MAX_FORMULAS} formula rows.")
    cleaned = []
    for item in formulas:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise DesignerError("Each formula row needs a label and an expression.")
        cleaned.append((_clean_text(item[0], "formula label"), _clean_text(item[1], "formula expression")))
    labels = [label for label, _ in cleaned]
    if len(set(labels)) != len(labels):
        raise DesignerError("Formula labels must be unique.")
    return tuple(cleaned)


def validate(design):
    """Check names, kind, row count, unique labels and formulas for well-formedness."""
    if not isinstance(design.name, str) or not design.name.strip():
        raise DesignerError("A report design needs a name.")
    if len(design.name.strip()) > 80:
        raise DesignerError("The report name must be at most 80 characters.")
    if design.kind not in KINDS:
        raise DesignerError(f"Base report must be one of {', '.join(KINDS)}.")
    accounts = tuple(design.accounts or ())
    if not accounts:
        raise DesignerError("Choose at least one account row.")
    if len(accounts) > MAX_ROWS:
        raise DesignerError(f"Use at most {MAX_ROWS} account rows.")
    if not all(isinstance(a, str) and a.strip() for a in accounts):
        raise DesignerError("Account rows must be non-empty text.")
    if len(set(accounts)) != len(accounts):
        raise DesignerError("Choose each account row only once.")
    formulas = _clean_formulas(design.formulas or ())
    account_ids = _identifiers(accounts)
    formula_ids = _identifiers([label for label, _ in formulas])
    scope = {name: Decimal("1") for name in account_ids}
    for (label, expression), name in zip(formulas, formula_ids):
        try:
            evaluate(expression, scope)
        except FormulaDivisionError:
            pass  # well formed; this sample divides by zero
        except FormulaError as error:
            raise DesignerError(f"Formula {label!r}: {error}") from None
        scope[name] = Decimal("1")
    return replace(design, name=design.name.strip(), accounts=accounts, formulas=formulas)


@dataclass(frozen=True)
class DesignStore:
    versions: tuple = field(default=())

    def all_ids(self):
        return tuple(dict.fromkeys(d.definition_id for d in self.versions))

    def history(self, definition_id):
        return [d for d in self.versions if d.definition_id == definition_id]

    def latest(self, definition_id):
        history = self.history(definition_id)
        if not history:
            raise DesignerError(f"Unknown report design {definition_id!r}.")
        return history[-1]

    def get(self, definition_id, version):
        match = next((d for d in self.history(definition_id) if d.version == version), None)
        if match is None:
            raise DesignerError(f"Report design {definition_id!r} has no version {version}.")
        return match

    def to_json(self):
        records = []
        for d in self.versions:
            record = d.to_dict()
            record["definition_id"] = d.definition_id
            record["version"] = d.version
            records.append(record)
        return json.dumps({"designs": records}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @classmethod
    def from_json(cls, text):
        try:
            data = json.loads(text)
        except (TypeError, ValueError) as error:
            raise DesignerError(f"Saved report designs could not be read: {error}") from None
        if not isinstance(data, dict) or set(data) != {"designs"} or not isinstance(data["designs"], list):
            raise DesignerError("Saved report designs have an unexpected shape.")
        restored = []
        for record in data["designs"]:
            if not isinstance(record, dict):
                raise DesignerError("Saved report design records must be objects.")
            definition_id = record.get("definition_id", "")
            version = record.get("version", 0)
            if not isinstance(definition_id, str) or not definition_id:
                raise DesignerError("A saved report design has no id.")
            if type(version) is not int or version < 1:
                raise DesignerError("A saved report design has an invalid version.")
            body = {k: v for k, v in record.items() if k not in ("definition_id", "version")}
            loaded = validate(Design.from_dict(body))
            restored.append(replace(loaded, definition_id=definition_id, version=version))
        return cls(tuple(restored))

    def save(self, design, definition_id=None):
        design = validate(design)
        if definition_id is None:
            from uuid import uuid4
            saved = replace(design, definition_id=str(uuid4()), version=1)
        else:
            current = self.latest(definition_id)
            if current.content_hash() == design.content_hash():
                return self, current
            saved = replace(design, definition_id=definition_id, version=current.version + 1)
        return DesignStore(self.versions + (saved,)), saved


def _empty_group():
    return {"designs": DesignStore().to_json()}


def _group_store(group):
    if not isinstance(group, dict) or set(group) != {"designs"} or not isinstance(group["designs"], str):
        raise DesignerError("Saved report designs have an unexpected shape.")
    return DesignStore.from_json(group["designs"])


def load_store(company_store):
    """The company's saved report designs. Raises DesignerError when the data is damaged."""
    try:
        state = load_state(company_store)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise DesignerError(f"Saved report designs could not be read: {error}") from None
    if GROUP not in state:
        return DesignStore()
    return _group_store(state[GROUP])


def save_design(company_store, name, kind, accounts, formulas=(), definition_id=None):
    """Validate and save a new version. Identical content returns the existing version."""
    design = validate(Design(name, kind, tuple(accounts or ()), _clean_formulas(formulas)))

    def mutate(group):
        current = _group_store(group) if isinstance(group, dict) else DesignStore()
        updated, saved = current.save(design, definition_id)
        return {"designs": updated.to_json()}, saved

    return update_group(company_store, GROUP, _empty_group, mutate)


def list_designs(company_store):
    """Latest version of each saved design, sorted by name then id."""
    store = load_store(company_store)
    latest = [store.latest(i) for i in store.all_ids()]
    return tuple(sorted(latest, key=lambda d: (d.name.lower(), d.definition_id)))


def base_values(kind, result):
    """Account row label -> exact Decimal amount from a base ReportResult. Raises DesignerError."""
    if kind not in KINDS:
        raise DesignerError(f"Base report must be one of {', '.join(KINDS)}.")
    if result is None or result.kind != kind or not result.rows:
        reason = getattr(result, "reason", "") if result is not None else ""
        raise DesignerError(f"Base report is not available: {reason or 'no rows'}.")
    if result.state != "ok":
        raise DesignerError(f"Base report is not available: {result.reason or result.state}.")
    header = list(result.rows[0])
    values = {}
    body = result.rows[1:]
    if kind in ("profit_and_loss", "balance_sheet"):
        if header != ["Section", "Account", "Amount"]:
            raise DesignerError("Base report has an unexpected layout.")
        for row in body:
            label = str(row[1]).strip()
            if not label:
                continue
            if label in values:
                raise DesignerError(f"Account row {label!r} appears more than once in the base report.")
            try:
                values[label] = Decimal(str(row[2]))
            except Exception:
                raise DesignerError(f"Amount for {label!r} is not a number.") from None
    else:
        if header != ["Account", "Balance"]:
            raise DesignerError("Base report has an unexpected layout.")
        for row in body:
            label = str(row[0]).strip()
            if not label:
                continue
            if label in values:
                raise DesignerError(f"Account row {label!r} appears more than once in the base report.")
            try:
                values[label] = Decimal(str(row[1]))
            except Exception:
                raise DesignerError(f"Amount for {label!r} is not a number.") from None
    return values


def available_variables(kind, result):
    """Rows a design may select: tuple of (identifier, label, amount text)."""
    values = base_values(kind, result)
    labels = sorted(values)
    ids = _identifiers(labels)
    return tuple((ident, label, f"{values[label]:.2f}") for ident, label in zip(ids, labels))


@dataclass(frozen=True)
class CustomResult:
    kind: str
    title: str
    rows: tuple = ()
    state: str = "ok"
    reason: str = ""
    drill_accounts: tuple = ()
    drill_targets: tuple = ()
    drill_metadata: tuple = ()

    @property
    def exportable(self):
        return self.state == "ok" and bool(self.rows)


def _base_row_accounts(kind, result):
    """Map each base-report row label to its ledger account id when available."""
    if kind not in KINDS:
        raise DesignerError(f"Base report must be one of {', '.join(KINDS)}.")
    if result is None or result.kind != kind or not result.rows:
        reason = getattr(result, "reason", "") if result is not None else ""
        raise DesignerError(f"Base report is not available: {reason or 'no rows'}.")
    if result.state != "ok":
        raise DesignerError(f"Base report is not available: {result.reason or result.state}.")
    accounts = tuple(getattr(result, "drill_accounts", ()) or ())
    targets = tuple(getattr(result, "drill_targets", ()) or ())
    labels = {}
    for index, row in enumerate(result.rows[1:], start=1):
        if kind in ("profit_and_loss", "balance_sheet"):
            label = str(row[1]).strip()
        else:
            label = str(row[0]).strip()
        if not label:
            continue
        account = None
        if index < len(accounts) and isinstance(accounts[index], str) and accounts[index]:
            account = accounts[index]
        elif index < len(targets):
            target = targets[index]
            if isinstance(target, (list, tuple)):
                account = next((a for a in target if isinstance(a, str) and a), None)
            elif isinstance(target, str) and target:
                account = target
        labels.setdefault(label, account)
    return labels


def run_design(design, base_result):
    """Run a saved design against a base report result. Returns a CustomResult (no ledger change)."""
    design = validate(design)
    if base_result is None or base_result.kind != design.kind:
        raise DesignerError(f"This report is designed for {KIND_LABELS[design.kind]}.")
    values = base_values(design.kind, base_result)
    row_accounts = _base_row_accounts(design.kind, base_result)
    missing = [a for a in design.accounts if a not in values]
    if missing:
        raise DesignerError(f"Account row not found in the base report: {missing[0]}.")
    account_ids = _identifiers(design.accounts)
    scope = {name: values[label] for name, label in zip(account_ids, design.accounts)}
    rows = [["Line", "Amount"]]
    metadata = [{"row": "Line", "kind": "header", "account": None, "accounts": ()}]
    for label in design.accounts:
        rows.append([label, f"{values[label]:.2f}"])
        account = row_accounts.get(label)
        metadata.append({"row": label, "kind": "account", "account": account,
                         "accounts": (account,) if account else ()})
    formula_ids = _identifiers([label for label, _ in design.formulas])
    for (label, expression), name in zip(design.formulas, formula_ids):
        try:
            value = evaluate(expression, scope)
        except FormulaError as error:
            raise DesignerError(f"Formula {label!r}: {error}") from None
        scope[name] = value
        rows.append([label, f"{value:.2f}"])
        metadata.append({"row": label, "kind": "formula", "account": None, "accounts": ()})
    title = design.name
    return CustomResult(design.kind, title, tuple(rows),
                        drill_accounts=tuple(m["account"] for m in metadata),
                        drill_targets=tuple(m["accounts"] or None for m in metadata),
                        drill_metadata=tuple(metadata))


def parse_filters(filters):
    """Validate optional dimension filters and return a clean dict for metadata/provenance."""
    if filters is None:
        return {}
    if not isinstance(filters, dict):
        raise DesignerError("Filters must be a mapping of dimension name to value.")
    out = {}
    for key, value in filters.items():
        if not isinstance(key, str) or key not in FILTER_FIELDS:
            raise DesignerError(f"Unknown filter field {key!r}; choose one of {', '.join(FILTER_FIELDS)}.")
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            raise DesignerError(f"Filter {key!r} needs one line of non-empty text.")
        out[key] = value.strip()
    return out


@dataclass(frozen=True)
class CustomColumn:
    label: str
    result: CustomResult


@dataclass(frozen=True)
class DatedCustomResult:
    kind: str
    title: str
    columns: tuple
    filters: dict = field(default_factory=dict)

    def table(self):
        """Header followed by one row per design line with each dated column value."""
        out = [["Line", *[column.label for column in self.columns]]]
        for index, row in enumerate(self.columns[0].result.rows[1:], start=1):
            out.append([row[0], *[column.result.rows[index][1] for column in self.columns]])
        return tuple(tuple(row) for row in out)

    @property
    def exportable(self):
        return bool(self.columns) and all(column.result.exportable for column in self.columns)


def dated_columns(design, columns, *, filters=None):
    """Run one design over several dated base reports and align the columns by row label."""
    design = validate(design)
    clean_filters = parse_filters(filters)
    if isinstance(columns, dict):
        items = list(columns.items())
    elif isinstance(columns, (list, tuple)):
        items = list(columns)
    else:
        raise DesignerError("Dated columns must be a mapping or a list of (label, report) pairs.")
    if not items:
        raise DesignerError("Choose at least one dated column.")
    seen = set()
    cleaned = []
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise DesignerError("Each dated column needs a label and a base report.")
        label, base = item
        if not isinstance(label, str) or not label.strip() or "\n" in label or "\r" in label:
            raise DesignerError("Each dated column label must be non-empty single-line text.")
        label = label.strip()
        if len(label) > 80:
            raise DesignerError("A dated column label must be at most 80 characters.")
        if label in seen:
            raise DesignerError("Dated column labels must be unique.")
        seen.add(label)
        if base is None or getattr(base, "kind", None) != design.kind:
            raise DesignerError(f"This report is designed for {KIND_LABELS[design.kind]}.")
        cleaned.append(CustomColumn(label, run_design(design, base)))
    expected = [row[0] for row in cleaned[0].result.rows]
    for column in cleaned[1:]:
        if [row[0] for row in column.result.rows] != expected:
            raise DesignerError("Dated columns must have the same report rows.")
    return DatedCustomResult(design.kind, design.name, tuple(cleaned), clean_filters)


def drill_metadata(design, base_result):
    """Per output row drill metadata: kind (header/account/formula) and ledger accounts."""
    return run_design(design, base_result).drill_metadata


def _snapshot(design, body_rows, source_revision, basis, company_id, period, notes):
    if not design.definition_id or not isinstance(design.version, int) or design.version < 1:
        raise DesignerError("Save the report design before making a snapshot.")
    if type(source_revision) is not int or source_revision < 0:
        raise DesignerError("source_revision must be a non-negative integer.")
    if basis not in BASES:
        raise DesignerError(f"basis must be one of: {', '.join(BASES)}")
    if not body_rows:
        raise DesignerError("The report design has no rows to snapshot.")
    try:
        snapshot = make_snapshot(design.definition_id, design.version, design.content_hash(),
                                 source_revision, body_rows, basis=basis, company_id=company_id,
                                 period=period, notes=notes)
    except SnapshotError as error:
        raise DesignerError(str(error)) from None
    if not snapshot.verify():
        raise DesignerError("The report design snapshot hash does not verify.")
    return snapshot


def snapshot_from_design(design, base_result, source_revision, *, basis="accrual",
                         company_id="", period="", notes=()):
    """Make a verified snapshot of one saved design run. Data rows only, header excluded."""
    design = validate(design)
    result = run_design(design, base_result)
    return _snapshot(design, result.rows[1:], source_revision, basis, company_id, period, notes)


def snapshot_from_columns(design, dated_result, source_revision, *, basis="accrual",
                          company_id="", period="", notes=()):
    """Make a verified snapshot from a dated_columns result. Data rows only."""
    design = validate(design)
    if not isinstance(dated_result, DatedCustomResult):
        raise DesignerError("A dated_columns result is required.")
    if dated_result.kind != design.kind or dated_result.title != design.name:
        raise DesignerError("The dated columns were not produced by this saved design.")
    rows = dated_result.table()
    return _snapshot(design, rows[1:], source_revision, basis, company_id, period, notes)


def save_design_snapshot(company_store, design, base_result, source_revision, *, basis="accrual",
                         company_id="", period="", notes=()):
    """Create a design snapshot and add it to the company's saved snapshots if not already present."""
    snapshot = snapshot_from_design(design, base_result, source_revision, basis=basis,
                                    company_id=company_id, period=period, notes=notes)

    def mutate(existing):
        if any(item.snapshot_hash == snapshot.snapshot_hash for item in existing):
            return existing, False
        return list(existing) + [snapshot], True

    update_group(company_store, "snapshots", list, mutate)
    return snapshot


def design_to_json(design):
    return json.dumps(design.to_dict(), sort_keys=True, separators=(",", ":"))
