"""Saved report definitions: stable IDs, immutable versions, canonical content hashes, and runner.
Formulas are validated with the safe evaluator at save time and executed by run_definition."""
import hashlib
import json
import re
from dataclasses import dataclass, replace, field
from datetime import date
from decimal import Decimal
from uuid import uuid4

from aera.formulas import evaluate, FormulaError, FormulaDivisionError
from aera.periods import Period, monthly_periods, quarterly_periods
from aera import reports

KINDS = ("profit_and_loss", "balance_sheet", "trial_balance", "general_ledger", "cash_flow")
PERIOD_TYPES = ("custom", "year", "annual", "annual_columns", "monthly", "quarterly")
GROUP_FIELDS = ("customer", "vendor", "project", "location", "department", "class", "fund")
PERIOD_KEYS = {
    "custom": {"type", "label", "start", "end", "periods"},
    "year": {"type", "year", "fiscal_start_month"},
    "annual": {"type", "year", "years"},
    "annual_columns": {"type", "years"},
    "monthly": {"type", "year", "fiscal_start_month"},
    "quarterly": {"type", "year", "fiscal_start_month"},
}


def _check_iso(text, label):
    if not isinstance(text, str):
        raise DefinitionError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        raise DefinitionError(f"{label} must be an ISO date (YYYY-MM-DD)") from None
    if parsed.isoformat() != text:
        raise DefinitionError(f"{label} must be an ISO date (YYYY-MM-DD)")
    return text


def _check_year(value, label="year"):
    if not isinstance(value, int) or isinstance(value, bool) or not 1900 <= value <= 2200:
        raise DefinitionError(f"{label} must be an integer between 1900 and 2200")
    return value


def _check_month(value):
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 12:
        raise DefinitionError("fiscal_start_month must be an integer from 1 to 12")
    return value


def _make_period(label, start, end):
    try:
        return Period(label, start, end)
    except ValueError as error:
        raise DefinitionError(str(error)) from None


def _resolve_periods(periods):
    """Validate saved period specs and return concrete Period objects."""
    if not isinstance(periods, (list, tuple)) or not periods:
        raise DefinitionError("a definition needs at least one period")
    out = []
    for index, spec in enumerate(periods):
        if not isinstance(spec, dict):
            raise DefinitionError(f"period {index + 1} must be an object")
        kind = spec.get("type")
        if kind is None:
            if "start" in spec or "end" in spec or "label" in spec:
                kind = "custom"
            else:
                raise DefinitionError(f"period {index + 1} needs a type")
        if kind not in PERIOD_TYPES:
            raise DefinitionError(f"unknown period type {kind!r}")
        allowed = PERIOD_KEYS[kind]
        unknown = set(spec) - allowed
        if unknown:
            raise DefinitionError(f"period {index + 1} has unknown fields: {', '.join(sorted(unknown))}")
        if kind == "custom":
            if "periods" in spec:
                if set(spec) - {"type", "periods"}:
                    raise DefinitionError("custom periods list cannot mix single-period fields")
                inner = spec["periods"]
                if not isinstance(inner, (list, tuple)) or not inner:
                    raise DefinitionError("custom periods must be a non-empty list")
                for item in inner:
                    if not isinstance(item, dict) or set(item) != {"label", "start", "end"}:
                        raise DefinitionError("each custom period needs only label, start and end")
                    out.append(_make_period(item["label"], _check_iso(item["start"], "period start"),
                                            _check_iso(item["end"], "period end")))
            else:
                missing = {"label", "start", "end"} - set(spec)
                if missing:
                    raise DefinitionError(f"custom period is missing {', '.join(sorted(missing))}")
                out.append(_make_period(spec["label"], _check_iso(spec["start"], "period start"),
                                        _check_iso(spec["end"], "period end")))
        elif kind in ("year", "annual"):
            if "year" in spec and "years" in spec:
                raise DefinitionError("a period cannot have both year and years")
            if "years" in spec:
                years = spec["years"]
                if not isinstance(years, (list, tuple)) or not years:
                    raise DefinitionError("years must be a non-empty list")
                for year in years:
                    y = _check_year(year)
                    out.append(_make_period(str(y), f"{y:04d}-01-01", f"{y:04d}-12-31"))
            elif "year" in spec:
                y = _check_year(spec["year"])
                month = _check_month(spec.get("fiscal_start_month", 1))
                months = monthly_periods(y, month)
                label = str(y) if month == 1 else f"FY{y}"
                out.append(_make_period(label, months[0].start, months[-1].end))
            else:
                raise DefinitionError("a year period needs year or years")
        elif kind == "annual_columns":
            years = spec.get("years")
            if not isinstance(years, (list, tuple)) or not years:
                raise DefinitionError("annual_columns needs a non-empty years list")
            for year in years:
                y = _check_year(year)
                out.append(_make_period(str(y), f"{y:04d}-01-01", f"{y:04d}-12-31"))
        else:  # monthly / quarterly
            if "year" not in spec:
                raise DefinitionError(f"{kind} period needs year")
            y = _check_year(spec["year"])
            month = _check_month(spec.get("fiscal_start_month", 1))
            out.extend(monthly_periods(y, month) if kind == "monthly" else quarterly_periods(y, month))
    labels = [p.label for p in out]
    if len(set(labels)) != len(labels):
        raise DefinitionError("period labels must be unique")
    return tuple(out)


class DefinitionError(ValueError):
    pass


@dataclass(frozen=True)
class ReportDefinition:
    name: str
    kind: str
    periods: tuple
    group_by: str = ""
    formulas: tuple = ()
    row_names: tuple = ()
    definition_id: str = ""
    version: int = 0

    def to_dict(self):
        return {"name": self.name, "kind": self.kind, "periods": [dict(p) for p in self.periods],
                "group_by": self.group_by, "formulas": [dict(f) for f in self.formulas],
                "row_names": list(self.row_names)}

    @classmethod
    def from_dict(cls, value):
        return cls(value["name"], value["kind"], tuple(value["periods"]), value.get("group_by", ""),
                   tuple(value.get("formulas", ())), tuple(value.get("row_names", ())))

    def content_hash(self):
        canonical = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def validate(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise DefinitionError("a definition needs a name")
        if self.kind not in KINDS:
            raise DefinitionError(f"unknown report kind {self.kind!r}")
        if not isinstance(self.group_by, str) or (self.group_by not in ("",) + GROUP_FIELDS):
            raise DefinitionError(f"unknown group_by {self.group_by!r}")
        _resolve_periods(self.periods)
        if not isinstance(self.row_names, (list, tuple)):
            raise DefinitionError("row_names must be a list")
        for name in self.row_names:
            if not isinstance(name, str) or not name.strip() or len(name) > 200:
                raise DefinitionError("row names must be non-blank text")
        if len(set(self.row_names)) != len(self.row_names):
            raise DefinitionError("row names must be unique")
        if not isinstance(self.formulas, (list, tuple)):
            raise DefinitionError("formulas must be a list")
        labels = []
        for index, f in enumerate(self.formulas):
            if not isinstance(f, dict) or set(f) != {"label", "expression"}:
                raise DefinitionError(f"formula {index + 1} needs only label and expression")
            if not isinstance(f["label"], str) or not f["label"].strip():
                raise DefinitionError("formula labels must be non-blank text")
            if not isinstance(f["expression"], str) or not f["expression"].strip():
                raise DefinitionError(f"formula {f['label']!r} needs an expression")
            labels.append(f["label"])
        if len(set(labels)) != len(labels):
            raise DefinitionError("formula labels must be unique")
        if set(labels) & set(self.row_names):
            raise DefinitionError("formula labels cannot repeat a row name")
        sample = {name: Decimal("1") for name in self.row_names}
        for f in self.formulas:
            try:
                evaluate(f["expression"], sample)
            except FormulaDivisionError:
                continue  # well formed; only this sample divides by zero
            except FormulaError as error:
                raise DefinitionError(f"formula {f['label']!r}: {error}") from None


@dataclass(frozen=True)
class DefinitionStore:
    versions: tuple = field(default=())  # tuple of saved ReportDefinition, oldest first

    def all_ids(self):
        return tuple(dict.fromkeys(d.definition_id for d in self.versions))

    def history(self, definition_id):
        return [d for d in self.versions if d.definition_id == definition_id]

    def latest(self, definition_id):
        history = self.history(definition_id)
        if not history:
            raise DefinitionError(f"unknown definition {definition_id!r}")
        return history[-1]

    def get(self, definition_id, version):
        match = next((d for d in self.history(definition_id) if d.version == version), None)
        if match is None:
            raise DefinitionError(f"definition {definition_id!r} has no version {version}")
        return match

    def to_json(self):
        """Plain JSON of every saved version, keeping stable ids and version numbers."""
        records = []
        for d in self.versions:
            record = d.to_dict()
            record["definition_id"] = d.definition_id
            record["version"] = d.version
            records.append(record)
        return json.dumps({"definitions": records}, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False)

    @classmethod
    def from_json(cls, text):
        data = json.loads(text)
        allowed = {"name", "kind", "periods", "group_by", "formulas", "row_names",
                   "definition_id", "version"}
        restored = []
        for record in data.get("definitions", []):
            unknown = set(record) - allowed
            if unknown:
                raise DefinitionError(f"unknown definition fields: {', '.join(sorted(unknown))}")
            body = {k: v for k, v in record.items() if k not in ("definition_id", "version")}
            loaded = ReportDefinition.from_dict(body)
            restored.append(replace(loaded, definition_id=record.get("definition_id", ""),
                                    version=int(record.get("version", 0))))
        return cls(tuple(restored))

    def save(self, definition, definition_id=None):
        definition.validate()
        if definition_id is None:
            saved = replace(definition, definition_id=str(uuid4()), version=1)
        else:
            current = self.latest(definition_id)
            if current.content_hash() == definition.content_hash():
                return self, current
            saved = replace(definition, definition_id=definition_id, version=current.version + 1)
        return DefinitionStore(self.versions + (saved,)), saved


@dataclass(frozen=True)
class DefinitionResult:
    """Result of running a saved definition. Values are exact Decimals, one per period column."""
    kind: str
    definition_id: str
    definition_version: int
    definition_hash: str
    source_revision: int
    period_labels: tuple
    headers: tuple
    rows: tuple  # data rows: (label, Decimal for each period)
    grouped: dict = field(default_factory=dict)
    drill_accounts: tuple = ()


def _safe_key(text):
    return re.sub(r"\W", "_", str(text))


def _add_values(values, name, amount):
    if isinstance(name, str) and name:
        values[name] = amount
        values[_safe_key(name)] = amount


def _publish_aliases(values, amounts):
    for label, amount in amounts.items():
        _add_values(values, label, amount)
        values[label.lower().replace(" ", "_")] = amount


def _column_values(kind, splits, account_types, names, start, end, cash_accounts, categories):
    """Row-name value maps and ordered account rows for one period column."""
    values, rows, drills = {}, [], []
    if kind == "profit_and_loss":
        report = reports.profit_and_loss(splits, account_types, start, end, 0)
        for section, figures in (("Income", report.income), ("Expense", report.expenses)):
            for account, figure in sorted(figures.items()):
                label = (names or {}).get(account) or account
                _add_values(values, account, figure.amount)
                _add_values(values, label, figure.amount)
                rows.append(label)
                drills.append(account)
        total_income = sum((f.amount for f in report.income.values()), Decimal("0"))
        total_expenses = sum((f.amount for f in report.expenses.values()), Decimal("0"))
        _publish_aliases(values, {"income_total": total_income, "revenue": total_income,
                                  "expense_total": total_expenses, "expenses": total_expenses,
                                  "net_income": report.net_income})
    elif kind == "balance_sheet":
        report = reports.balance_sheet(splits, account_types, end, 0)
        for section, figures in (("Asset", report.assets), ("Liability", report.liabilities),
                                 ("Equity", report.equity)):
            for account, figure in sorted(figures.items()):
                label = (names or {}).get(account) or account
                _add_values(values, account, figure.amount)
                _add_values(values, label, figure.amount)
                rows.append(label)
                drills.append(account)
        _publish_aliases(values, {"total_assets": report.total_assets,
                                  "total_liabilities": report.total_liabilities,
                                  "total_equity": report.total_equity,
                                  "current_earnings": report.current_earnings})
    elif kind == "trial_balance":
        report = reports.trial_balance(splits, end, 0)
        for account, figure in sorted(report.balances.items()):
            label = (names or {}).get(account) or account
            _add_values(values, account, figure.amount)
            _add_values(values, label, figure.amount)
            rows.append(label)
            drills.append(account)
    elif kind == "cash_flow":
        report = reports.cash_flow_statement(splits, set(cash_accounts), categories, start, end, 0)
        amounts = {"opening_cash": report.opening_cash, "operating": report.operating.amount,
                   "investing": report.investing.amount, "financing": report.financing.amount,
                   "net_change": report.net_change, "closing_cash": report.closing_cash}
        _publish_aliases(values, amounts)
        for label, key in (("Operating", "operating"), ("Investing", "investing"),
                           ("Financing", "financing"), ("Net change in cash", "net_change"),
                           ("Opening cash", "opening_cash"), ("Closing cash", "closing_cash")):
            _add_values(values, label, amounts[key])
            rows.append(label)
            drills.append(None)
    else:
        raise DefinitionError("general_ledger needs an account; use general_ledger_definition")
    return values, rows, drills


def _table_columns(definition, periods, splits, account_types, names, cash_accounts, categories,
                   account, filters):
    splits = reports.apply_dimension_filters(splits, filters)
    values_by_column = []
    order, drill_for = [], {}
    if definition.kind == "general_ledger":
        if not account:
            raise DefinitionError("a general ledger definition needs an account")
        result = reports.general_ledger_periods(splits, account, periods, 0)
        for column in result.columns:
            values = {}
            _publish_aliases(values, {"opening_balance": column.report.opening_balance,
                                      "closing_balance": column.report.closing_balance})
            values_by_column.append(values)
        order = ["Opening balance", "Closing balance"]
        drill_for = {"Opening balance": account, "Closing balance": account}
    else:
        for period in periods:
            values, column_rows, column_drills = _column_values(
                definition.kind, splits, account_types, names, period.start, period.end,
                cash_accounts, categories)
            values_by_column.append(values)
            for label, drill in zip(column_rows, column_drills):
                if label not in order:
                    order.append(label)
                    drill_for[label] = drill
    rows_out = []
    for label in order:
        cells = tuple(values.get(label, Decimal("0")) for values in values_by_column)
        rows_out.append((label, cells))
        for values in values_by_column:
            values.setdefault(label, Decimal("0"))
            values.setdefault(_safe_key(label), Decimal("0"))
    for formula in definition.formulas:
        cells = []
        for values in values_by_column:
            try:
                amount = evaluate(formula["expression"], values)
            except FormulaDivisionError:
                raise DefinitionError(f"formula {formula['label']!r}: division by zero") from None
            except FormulaError as error:
                raise DefinitionError(f"formula {formula['label']!r}: {error}") from None
            cells.append(amount)
            values[formula["label"]] = amount
            values[_safe_key(formula["label"])] = amount
        rows_out.append((formula["label"], tuple(cells)))
        drill_for[formula["label"]] = None
    drills = tuple(drill_for[label] for label, _cells in rows_out)
    return rows_out, drills


def _run_one(definition, periods, splits, account_types, names, cash_accounts, categories,
             account, filters):
    rows, drills = _table_columns(definition, periods, splits, account_types, names,
                                  cash_accounts, categories, account, filters)
    labels = tuple(p.label for p in periods)
    return tuple((label,) + tuple(cells) for label, cells in rows), tuple(drills), ("Line",) + labels


def run_definition(definition, splits, account_types, *, names=None, source_revision=0,
                   filters=None, account=None, cash_accounts=(), categories=None):
    """Run a validated saved definition over split data and return exact Decimal columns.

    Periods are resolved from the saved definition (annual, monthly, quarterly or custom). A
    group_by dimension produces one DefinitionResult per group in `grouped`; missing dimension
    values go to the explicit '(unassigned)' group. Never invents missing account types or rates.
    """
    definition.validate()
    if type(source_revision) is not int or source_revision < 0:
        raise DefinitionError("source_revision must be a nonnegative integer")
    periods = _resolve_periods(definition.periods)
    if definition.kind in ("profit_and_loss", "balance_sheet") and not account_types:
        raise DefinitionError("account types are required for this report")
    if definition.kind == "cash_flow":
        if not cash_accounts:
            raise DefinitionError("cash accounts are required for a cash flow definition")
        if categories is None:
            categories = reports.default_cash_flow_categories(account_types)
    splits = reports.apply_dimension_filters(splits, filters)
    labels = tuple(p.label for p in periods)
    if definition.group_by:
        buckets = {}
        for split in splits:
            value = split.dimensions.get(definition.group_by) or reports.UNASSIGNED
            buckets.setdefault(value, []).append(split)
        grouped = {}
        for value in sorted(buckets):
            rows, drills, headers = _run_one(definition, periods, buckets[value], account_types, names,
                                             cash_accounts, categories, account, None)
            grouped[value] = DefinitionResult(definition.kind, definition.definition_id,
                                              definition.version, definition.content_hash(),
                                              source_revision, labels, headers, rows, {}, drills)
        return DefinitionResult(definition.kind, definition.definition_id, definition.version,
                                definition.content_hash(), source_revision, labels, ("Line",) + labels,
                                (), grouped, ())
    rows, drills, headers = _run_one(definition, periods, splits, account_types, names,
                                     cash_accounts, categories, account, None)
    return DefinitionResult(definition.kind, definition.definition_id, definition.version,
                            definition.content_hash(), source_revision, labels, headers, rows, {}, drills)


def run_saved_definition(store, definition_id, version, splits, account_types, **kwargs):
    """Look up one saved definition version and run it."""
    return run_definition(store.get(definition_id, version), splits, account_types, **kwargs)
