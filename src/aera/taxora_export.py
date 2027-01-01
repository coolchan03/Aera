"""Export Aera company data in the Taxora review-proposal format.

Produces a JSON-serialisable dict that Taxora's ``--prepare-import`` accepts:
company id, tax year, USD, explicit cash/accrual basis, export id, source revision,
a balanced trial balance with exact debit/credit decimal strings and source split
ids, plus supporting workpapers (assets, vehicles, payroll, ownership) and Aera's
own profit-and-loss, balance-sheet and depreciation-schedule views.

Aera keeps book accounting separate from tax attributes; this export never invents
missing records. Sections that have no data are empty lists, and ``section_status`` says whether the
section was looked up and empty ("available") or was not supplied at all ("unavailable", with a reason).

The trial balance is for one tax year: income and expense rows hold only that year's activity, because Aera
posts no closing entries. Earlier years' profit not yet closed to equity is one equity row, PRIOR_YEARS.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from aera import reports, taxora_groups
from aera.assets import Asset
from aera.dashboard import postings_to_splits


SCHEMA_VERSION = "aera-taxora/1.0"
PRIOR_YEARS = "prior-years-earnings"  # the trial balance row for earlier years' profit not closed to equity
SECTIONS = ("assets", "vehicles", "mileage", "actual_vehicle_expenses", "trips", "payroll", "ownership",
            "supporting_records")


def _asset_to_dict(asset: Any) -> Dict[str, Any]:
    if isinstance(asset, Asset):
        return {
            "asset_id": str(asset.asset_id),
            "description": asset.description,
            "acquisition_date": asset.acquisition_date,
            "placed_in_service_date": asset.placed_in_service,
            "depreciable": bool(asset.depreciable),
            "classification_reason": asset.depreciable_reason,
            "cost": str(asset.cost),
            "business_use_percent": str(asset.business_use_pct),
            "book_basis": str(asset.cost_basis),
            "tax_basis": None,
            "improvements": [
                {"improvement_id": i.improvement_id, "date": i.date, "amount": str(i.amount)}
                for i in asset.improvements
            ],
            "source_record_ids": [],
        }
    return dict(asset)


def _pnl_to_dict(pnl: reports.ProfitAndLoss) -> Dict[str, Any]:
    return {
        "start": pnl.start,
        "end": pnl.end,
        "source_revision": pnl.source_revision,
        "income": {
            account: {"amount": str(fig.amount), "split_ids": list(fig.split_ids)}
            for account, fig in pnl.income.items()
        },
        "expenses": {
            account: {"amount": str(fig.amount), "split_ids": list(fig.split_ids)}
            for account, fig in pnl.expenses.items()
        },
        "net_income": str(pnl.net_income),
    }


def _bs_to_dict(bs: reports.BalanceSheet, this_year: Decimal) -> Dict[str, Any]:
    return {
        "as_of": bs.as_of,
        "source_revision": bs.source_revision,
        "assets": {
            account: {"amount": str(fig.amount), "split_ids": list(fig.split_ids)}
            for account, fig in bs.assets.items()
        },
        "liabilities": {
            account: {"amount": str(fig.amount), "split_ids": list(fig.split_ids)}
            for account, fig in bs.liabilities.items()
        },
        "equity": {
            account: {"amount": str(fig.amount), "split_ids": list(fig.split_ids)}
            for account, fig in bs.equity.items()
        },
        "current_earnings": str(this_year),
        "prior_years_earnings": str(bs.current_earnings - this_year),
        "total_assets": str(bs.total_assets),
        "total_liabilities": str(bs.total_liabilities),
        "total_equity": str(bs.total_equity),
    }


def _status(rows: Optional[Iterable[Any]], reason: Optional[str]) -> Dict[str, str]:
    if rows is not None:
        return {"status": "available"}
    return {"status": "unavailable", "reason": reason or "Aera was not given these records."}


def build_export(
    *,
    company_id: str,
    tax_year: int,
    accounting_basis: str,
    period_start: str,
    period_end: str,
    postings: List[Dict[str, Any]],
    account_types: Dict[str, str],
    account_names: Optional[Dict[str, str]] = None,
    currency: str = "USD",
    assets: Optional[Iterable[Any]] = None,
    dispositions: Optional[Dict[str, Dict[str, Any]]] = None,
    vehicles: Optional[Iterable[Any]] = None,
    trips: Optional[Iterable[Any]] = None,
    mileage: Optional[Iterable[Any]] = None,
    actual_vehicle_expenses: Optional[Iterable[Any]] = None,
    payroll: Optional[Iterable[Any]] = None,
    ownership: Optional[Iterable[Any]] = None,
    tax_mapping: Optional[Dict[str, Any]] = None,
    tax_type: Optional[str] = None,
    basis_entries: Optional[List[Dict[str, Any]]] = None,
    section_reasons: Optional[Dict[str, str]] = None,
    aera_version: str = "aera",
    engine_version: str = "native",
    company_generation: int = 0,
    source_revision: Any = 0,
    generated_at: Optional[str] = None,
    export_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a Taxora-compatible export payload.

    ``postings`` are Aera saved postings (see ``aera.postings.read_postings``).
    ``account_types`` maps account id to its type string (ASSET, INCOME, ...).
    ``tax_mapping`` maps account id to a group of ``tax_type`` (see ``aera.taxora_groups``). With no
    ``tax_type``, a mapping is sent as the row's ``tax_category`` text for the preparer to read.
    ``basis_entries`` turn the ledger into the stated basis (``book_reports.cash_basis_entries``). They are
    required for cash, so that accrual figures are never labelled cash. The book hash covers ``postings`` only.
    ``dispositions`` gives, by asset id, what was sold or scrapped and when: an asset gone before the year is left
    out, and one that went during it says so.
    ``section_reasons`` says why a section that is not passed is missing.
    """
    account_names = account_names or {}
    given = {"assets": assets, "vehicles": vehicles, "mileage": mileage, "trips": trips, "payroll": payroll,
             "actual_vehicle_expenses": actual_vehicle_expenses, "ownership": ownership}
    asset_list = []
    for asset in map(_asset_to_dict, assets or []):
        gone = (dispositions or {}).get(asset.get("asset_id"))
        if (asset.get("acquisition_date") or "") > period_end or (gone and gone["date"] < period_start):
            continue  # not owned at any time in the year
        if gone and gone["date"] <= period_end:
            asset["disposition"] = dict(gone)
        asset_list.append(asset)
    vehicle_list = [v if isinstance(v, dict) else dict(v) for v in (vehicles or [])]
    trip_list = [t if isinstance(t, dict) else dict(t) for t in (trips or [])]
    mileage_list = [m if isinstance(m, dict) else dict(m) for m in (mileage or [])]
    ave_list = [e if isinstance(e, dict) else dict(e) for e in (actual_vehicle_expenses or [])]
    payroll_list = [p if isinstance(p, dict) else dict(p) for p in (payroll or [])]
    ownership_list = [o if isinstance(o, dict) else dict(o) for o in (ownership or [])]
    mapping = tax_mapping or {}

    if accounting_basis not in ("cash", "accrual"):
        raise ValueError("accounting_basis must be 'cash' or 'accrual'")
    if currency != "USD":
        raise ValueError("Taxora import supports USD only")
    if accounting_basis == "cash" and basis_entries is None:
        raise ValueError("A cash basis export needs the cash basis entries; the ledger itself is accrual.")
    if tax_type is not None and tax_type not in taxora_groups.TAX_TYPES:
        raise ValueError(f"Taxora has no account groups for {tax_type!r}.")

    splits = postings_to_splits([*postings, *(basis_entries or [])])

    revision = source_revision if isinstance(source_revision, int) else 0
    try:
        tb = reports.trial_balance(splits, period_end, source_revision=revision)
        pnl = reports.profit_and_loss(splits, account_types, period_start, period_end, source_revision=revision)
        bs = reports.balance_sheet(splits, account_types, period_end, source_revision=revision)
    except reports.ReportError as error:
        raise ValueError(f"The books cannot be exported yet: {error}.") from error

    # One year's income and expense; what earlier years earned is equity.
    figures = {a: f for a, f in tb.balances.items() if account_types[a] not in ("INCOME", "EXPENSE")}
    for section, sign in ((pnl.income, -1), (pnl.expenses, 1)):
        figures.update({a: reports.Figure(sign * f.amount, f.split_ids) for a, f in section.items()})
    earlier = [s for s in splits if s.date < period_start and account_types[s.account] in ("INCOME", "EXPENSE")]
    if earlier:
        figures[PRIOR_YEARS] = reports.Figure(sum((s.amount for s in earlier), Decimal("0")),
                                              tuple(s.split_id for s in earlier))
    account_names = {PRIOR_YEARS: "Earnings of earlier years, not closed", **account_names}
    if tax_type is not None:
        mapping = {PRIOR_YEARS: "balance_sheet_equity", **mapping}

    rows: List[Dict[str, Any]] = []
    for account_id, figure in sorted(figures.items()):
        balance = figure.amount  # net debit, debit positive
        if balance >= 0:
            debit, credit = balance, Decimal("0")
        else:
            debit, credit = Decimal("0"), -balance
        row = {
            "account_id": str(account_id),
            "account_name": account_names.get(account_id, str(account_id)),
            "debit": str(debit),
            "credit": str(credit),
            "source_split_ids": sorted(figure.split_ids),
            "tax_mapping": None,
        }
        if mapping.get(account_id):
            row["account_group" if tax_type is not None else "tax_category"] = mapping[account_id]
        rows.append(row)

    canonical = json.dumps(
        {"postings": postings, "account_types": account_types}, sort_keys=True, default=str
    )
    book_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    if generated_at is None:
        generated_at = datetime.now(timezone.utc).isoformat()
    if export_id is None:
        export_id = str(uuid.uuid4())

    source_revision_str = source_revision if isinstance(source_revision, str) else str(source_revision)

    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "export_id": export_id,
        "company_id": str(company_id),
        "tax_year": int(tax_year),
        "currency": currency,
        "accounting_basis": accounting_basis,
        "period": {"start": period_start, "end": period_end},
        "source_revision": source_revision_str,
        "created_at": generated_at,
        "trial_balance": rows,
        "assets": asset_list,
        "vehicles": vehicle_list,
        "mileage": mileage_list,
        "actual_vehicle_expenses": ave_list,
        "trips": trip_list,
        "payroll": payroll_list,
        "ownership": ownership_list,
        "supporting_records": [],
        "source": {
            "company_generation": int(company_generation),
            "book_payload_sha256": book_hash,
            "aera_version": aera_version,
            "engine_version": engine_version,
        },
        "section_status": {name: _status(given.get(name), (section_reasons or {}).get(name)) for name in SECTIONS},
        "profit_and_loss": _pnl_to_dict(pnl),
        "balance_sheet": _bs_to_dict(bs, pnl.net_income),
        "depreciation_schedule": [a for a in asset_list if a.get("depreciable")],
    }
    if tax_type is not None:
        payload["tax_type"] = tax_type
    return payload


def to_json(payload: Dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, indent=indent, default=str)


def write_export(path: str, payload: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(to_json(payload))
