"""Export Aera company data in the Taxora review-proposal format.

Produces a JSON-serialisable dict that Taxora's ``--prepare-import`` accepts:
company id, tax year, USD, explicit cash/accrual basis, export id, source revision,
a balanced trial balance with exact debit/credit decimal strings and source split
ids, plus supporting workpapers (assets, vehicles, payroll, ownership) and Aera's
own profit-and-loss, balance-sheet and depreciation-schedule views.

Aera keeps book accounting separate from tax attributes; this export never invents
missing records. Sections that have no data are passed through as empty lists (a
legitimately empty result), never as zero amounts.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional

from aera import reports
from aera.assets import Asset
from aera.dashboard import postings_to_splits


SCHEMA_VERSION = "aera-taxora/1.0"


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


def _bs_to_dict(bs: reports.BalanceSheet) -> Dict[str, Any]:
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
        "current_earnings": str(bs.current_earnings),
        "total_assets": str(bs.total_assets),
        "total_liabilities": str(bs.total_liabilities),
        "total_equity": str(bs.total_equity),
    }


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
    vehicles: Optional[Iterable[Any]] = None,
    trips: Optional[Iterable[Any]] = None,
    mileage: Optional[Iterable[Any]] = None,
    actual_vehicle_expenses: Optional[Iterable[Any]] = None,
    payroll: Optional[Iterable[Any]] = None,
    ownership: Optional[Iterable[Any]] = None,
    tax_mapping: Optional[Dict[str, Any]] = None,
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
    """
    account_names = account_names or {}
    asset_list = [_asset_to_dict(a) for a in (assets or [])]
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

    splits = postings_to_splits(postings)

    tb = reports.trial_balance(splits, period_end, source_revision=source_revision if isinstance(source_revision, int) else 0)

    try:
        pnl = reports.profit_and_loss(splits, account_types, period_start, period_end,
                                      source_revision=source_revision if isinstance(source_revision, int) else 0)
    except reports.ReportError:
        pnl = None
    try:
        bs = reports.balance_sheet(splits, account_types, period_end,
                                   source_revision=source_revision if isinstance(source_revision, int) else 0)
    except reports.ReportError:
        bs = None

    rows: List[Dict[str, Any]] = []
    for account_id, figure in sorted(tb.balances.items()):
        balance = figure.amount  # net debit, debit positive
        if balance >= 0:
            debit, credit = balance, Decimal("0")
        else:
            debit, credit = Decimal("0"), -balance
        rows.append({
            "account_id": str(account_id),
            "account_name": account_names.get(account_id, str(account_id)),
            "debit": str(debit),
            "credit": str(credit),
            "source_split_ids": sorted(figure.split_ids),
            "tax_mapping": mapping.get(account_id),
        })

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
            "generated_at": generated_at,
        },
        "profit_and_loss": _pnl_to_dict(pnl) if pnl is not None else None,
        "balance_sheet": _bs_to_dict(bs) if bs is not None else None,
        "depreciation_schedule": [a for a in asset_list if a.get("depreciable")],
    }
    return payload


def to_json(payload: Dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, indent=indent, default=str)


def write_export(path: str, payload: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(to_json(payload))
