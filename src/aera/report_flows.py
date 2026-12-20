"""Saved-report flow: saved definition -> exact rows -> verified snapshot -> package.

The flow reads only saved company records: the saved definition version (``templates``), the saved
chart, saved postings and, for cash/tax basis, saved settlement records. A snapshot always carries
the real definition id, version and content hash, the current company generation, company id,
period, basis and notes. Nothing here posts to the ledger or invents a figure.
"""
from dataclasses import dataclass
from decimal import Decimal
from datetime import date

from aera.chart_records import chart_types_and_names, read_chart
from aera.company_records import load_state, update_group
from aera.definitions import DefinitionError, _resolve_periods, run_definition
from aera.package import Cover, package_from_report
from aera.postings import read_postings
from aera.reports import Split
from aera.snapshots import BASES, make_snapshot
from aera.storage import CompanyStore


class ReportFlowError(ValueError):
    """Refused with a reason. Nothing was saved or changed."""


@dataclass(frozen=True)
class SavedReport:
    definition: object
    result: object
    rows: tuple           # header row first, text cells for packages/snapshots
    snapshot: object
    package: object
    saved_snapshot: bool


def _splits(postings):
    out = []
    for posting in postings:
        for index, item in enumerate(posting["splits"]):
            account, value = item[0], item[1]
            dimensions = item[2] if len(item) > 2 and isinstance(item[2], dict) else {}
            out.append(Split(f"{posting['command_id']}:{index}", posting["command_id"],
                             posting["posted_on"], account, Decimal(str(value)),
                             dimensions=dict(dimensions)))
    return out


def _format(value):
    return f"{value:.2f}" if isinstance(value, Decimal) else str(value)


def _definition_rows(definition, result):
    """Header plus rows, with exact Decimal cells rendered to cents as text."""
    if result.grouped:
        labels = result.period_labels
        rows = [["Group", "Line", *labels]]
        for group in sorted(result.grouped):
            grouped = result.grouped[group]
            for row in grouped.rows:
                rows.append([group, str(row[0]), *(_format(v) for v in row[1:])])
        return tuple(tuple(row) for row in rows)
    rows = [list(result.headers)]
    for row in result.rows:
        rows.append([str(row[0]), *(_format(v) for v in row[1:])])
    return tuple(tuple(row) for row in rows)


def _state_objects(store):
    state = load_state(store)
    definitions = state.get("templates")
    if definitions is None:
        raise ReportFlowError("No saved report definitions in this company. Save a definition first.")
    chart = state.get("chart")
    types, names, cash = chart_types_and_names(chart)
    snapshot = store.read()
    return state, definitions, types, names, cash, snapshot


def _clean_filters(filters):
    if filters is None:
        return None
    if not isinstance(filters, dict):
        raise ReportFlowError("filters must be a mapping of dimension name to value.")
    out = {}
    for key, value in filters.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip():
            raise ReportFlowError("filters need non-empty text names and values.")
        out[key.strip()] = value
    return out


def _saved_definition_result(store, definition_id, version=None, *, basis="accrual",
                             filters=None, account=None, tax_adjustments=None):
    if basis not in BASES:
        raise ReportFlowError(f"basis must be one of: {', '.join(BASES)}")
    if not isinstance(definition_id, str) or not definition_id.strip():
        raise ReportFlowError("A saved definition id is required.")
    state, definitions, types, names, cash, company = _state_objects(store)
    try:
        definition = definitions.latest(definition_id) if version is None else definitions.get(definition_id, version)
        definition.validate()
    except (DefinitionError, KeyError, ValueError) as error:
        raise ReportFlowError(str(error)) from None
    clean_filters = _clean_filters(filters)
    postings = read_postings(store)
    try:
        resolved_periods = _resolve_periods(definition.periods)
    except (DefinitionError, ValueError) as error:
        raise ReportFlowError(str(error)) from None
    period_label = ", ".join(period.label for period in resolved_periods)
    if basis == "accrual":
        try:
            result = run_definition(definition, _splits(postings), types, names=names,
                                    source_revision=company.generation, filters=clean_filters,
                                    account=account, cash_accounts=cash)
        except (DefinitionError, ValueError) as error:
            raise ReportFlowError(str(error)) from None
        rows = _definition_rows(definition, result)
    else:
        if definition.kind != "profit_and_loss":
            raise ReportFlowError(f"The {basis} basis is available for Profit and Loss only.")
        if len(resolved_periods) != 1:
            raise ReportFlowError(f"The {basis} basis snapshot needs a single-period definition; "
                                  f"this definition has {len(resolved_periods)} periods.")
        from aera.ui import report_view
        period = resolved_periods[0]
        result = report_view.build_report(
            "profit_and_loss", postings, start=period.start, end=period.end, types=types,
            names=names, demo=False, account=account, cash_accounts=cash, basis=basis,
            source_revision=company.generation, filters=clean_filters,
            tax_adjustments=tax_adjustments, receivables_book=state.get("receivables"),
            links=state.get("arap_links", []), prepaids=state.get("prepaid", ()))
        if not result.exportable:
            raise ReportFlowError(result.reason or f"The {basis} report is not available.")
        rows = tuple(tuple(str(cell) for cell in row) for row in result.rows)
    if len(rows) < 2:
        raise ReportFlowError("The saved report has no data rows to snapshot.")
    return definition, result, rows, company, period_label


def saved_report(store, definition_id, version=None, *, basis="accrual", filters=None,
                 account=None, tax_adjustments=None, notes=(), prepared_by="aera",
                 title=None, save_snapshot=True):
    """Run a saved definition over saved company data and build its verified snapshot and package."""
    if not isinstance(prepared_by, str) or not prepared_by.strip():
        raise ReportFlowError("prepared_by must be non-empty text.")
    definition, result, rows, company, period = _saved_definition_result(
        store, definition_id, version, basis=basis, filters=filters, account=account,
        tax_adjustments=tax_adjustments)
    metadata = company.metadata
    company_id = str(metadata.get("company_id", ""))
    entity = str(metadata.get("name") or company_id)
    if not entity:
        raise ReportFlowError("The company has no name or company id for the snapshot.")
    try:
        snapshot = make_snapshot(definition.definition_id, definition.version,
                                 definition.content_hash(), company.generation, rows[1:],
                                 basis=basis, company_id=company_id, period=period, notes=notes)
    except ValueError as error:
        raise ReportFlowError(str(error)) from None
    if not snapshot.verify():
        raise ReportFlowError("The new snapshot hash does not verify.")
    saved = False
    if save_snapshot:
        def mutate(existing):
            if any(item.snapshot_hash == snapshot.snapshot_hash for item in existing):
                return existing, False
            return list(existing) + [snapshot], True

        saved = update_group(store, "snapshots", list, mutate)
    chosen_title = title if isinstance(title, str) and title.strip() else definition.name
    try:
        cover = Cover(chosen_title.strip(), entity, period, prepared_by.strip(),
                      company.generation, basis)
        package = package_from_report(cover, rows, snapshot, notes=notes)
    except ValueError as error:
        raise ReportFlowError(str(error)) from None
    return SavedReport(definition, result, rows, snapshot, package, saved)
