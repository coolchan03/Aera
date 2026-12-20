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

GROUP = "report_designer"
KINDS = ("profit_and_loss", "balance_sheet", "trial_balance")
KIND_LABELS = {"profit_and_loss": "Profit and Loss", "balance_sheet": "Balance Sheet",
               "trial_balance": "Trial Balance"}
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

    @property
    def exportable(self):
        return self.state == "ok" and bool(self.rows)


def run_design(design, base_result):
    """Run a saved design against a base report result. Returns a CustomResult (no ledger change)."""
    design = validate(design)
    if base_result is None or base_result.kind != design.kind:
        raise DesignerError(f"This report is designed for {KIND_LABELS[design.kind]}.")
    values = base_values(design.kind, base_result)
    missing = [a for a in design.accounts if a not in values]
    if missing:
        raise DesignerError(f"Account row not found in the base report: {missing[0]}.")
    account_ids = _identifiers(design.accounts)
    scope = {name: values[label] for name, label in zip(account_ids, design.accounts)}
    rows = [["Line", "Amount"]]
    for label in design.accounts:
        rows.append([label, f"{values[label]:.2f}"])
    formula_ids = _identifiers([label for label, _ in design.formulas])
    for (label, expression), name in zip(design.formulas, formula_ids):
        try:
            value = evaluate(expression, scope)
        except FormulaError as error:
            raise DesignerError(f"Formula {label!r}: {error}") from None
        scope[name] = value
        rows.append([label, f"{value:.2f}"])
    title = design.name
    return CustomResult(design.kind, title, tuple(rows), drill_accounts=(None,) * len(rows))


def design_to_json(design):
    return json.dumps(design.to_dict(), sort_keys=True, separators=(",", ":"))
