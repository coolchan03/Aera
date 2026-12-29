"""Export Aera company data in the versioned Taxora review-proposal format.

The payload is a self-describing package (``schema_version`` ``aera-taxora/1.0``) with:

* versioned IDs (``id_version``) and an explicit tax year, currency and accounting basis;
* a balanced trial balance and tax mapping references;
* the exact transactions with source split IDs and per-transaction hashes;
* assets with acquisition/placed-in-service dates and book basis, plus a depreciation section;
* explicit ``sections`` status so an empty or unsupplied workpaper is never mistaken for zero;
* source hashes, generation and revision metadata plus ``export_sha256`` for tamper detection.

Aera keeps book accounting separate from tax attributes.  Nothing missing is guessed: an
unsupported or unsupplied section is marked ``unavailable`` with a reason and its legacy list is
kept as ``[]`` for older readers.  Tax-only overlays are returned separately by Taxora and stay
outside the financial book; see ``aera.taxora_import``.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from aera import reports
from aera.assets import Asset
from aera.dashboard import postings_to_splits
from aera import taxora_schema

SCHEMA_VERSION = "aera-taxora/1.0"
ID_VERSION = "aera-id/1"
_DECIMAL = taxora_schema.is_decimal_string


class TaxoraExportError(ValueError):
    """The company data or an export payload failed Taxora contract validation."""


def canonical_json(value: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return json.dumps(value, sort_keys=True, default=str)


def payload_sha256(value: Any) -> str:
    """Stable SHA-256 over a JSON-serialisable value (compact canonical JSON)."""
    return hashlib.sha256(canonical_json(value, compact=True).encode("utf-8")).hexdigest()


def _ledger_postings(postings: Iterable[Any]) -> list[dict]:
    """Only the ledger-relevant fields of each posting, in a stable shape.

    Native transaction ids and other saved metadata are deliberately excluded so the hash
    matches a clean re-export and can be recomputed from the exported transaction rows.
    """
    rows = []
    for index, posting in enumerate(postings):
        if not isinstance(posting, dict):
            raise TaxoraExportError(f"posting {index} must be an object")
        command_id = posting.get("command_id")
        if not isinstance(command_id, str) or not command_id.strip():
            raise TaxoraExportError(f"posting {index} needs a non-empty command_id")
        posted_on = _iso_date(posting.get("posted_on"), f"posting {command_id} posted_on")
        description = posting.get("description", "")
        if not isinstance(description, str):
            raise TaxoraExportError(f"posting {command_id} description must be text")
        splits = posting.get("splits")
        if not isinstance(splits, list) or not splits:
            raise TaxoraExportError(f"posting {command_id} needs at least one split")
        clean_splits = []
        for split in splits:
            if not isinstance(split, (list, tuple)) or len(split) != 2:
                raise TaxoraExportError(f"posting {command_id} split must be [account_id, amount]")
            account_id, value = split
            if not isinstance(account_id, str) or not account_id.strip():
                raise TaxoraExportError(f"posting {command_id} split needs an account id")
            amount = _dec(value, f"posting {command_id} split amount")
            clean_splits.append([account_id, _money(amount)])
        rows.append({"command_id": command_id, "posted_on": posted_on,
                     "description": description, "splits": clean_splits})
    return rows


def _clean_account_types(account_types: Dict[str, Any]) -> Dict[str, str]:
    if not isinstance(account_types, dict):
        raise TaxoraExportError("account_types must be a mapping")
    return {str(key): str(value) for key, value in sorted(account_types.items()) if isinstance(value, str) and value}


def book_sha256(postings, account_types) -> str:
    """The canonical book hash shared with taxora_import.book_sha256.

    It covers only saved ledger fields and non-empty account types, so extra saved metadata
    (for example native transaction ids) does not change the hash.
    """
    return payload_sha256({"postings": _ledger_postings(postings),
                           "account_types": _clean_account_types(account_types)})


# Backwards-compatible private alias used by older callers in this module.
_book_sha256 = book_sha256


def _iso_date(value: Any, name: str) -> str:
    if not isinstance(value, str) or len(value) != 10:
        raise TaxoraExportError(f"{name} must be YYYY-MM-DD")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise TaxoraExportError(f"{name} is not a real date") from None
    return value


def _dec(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, Decimal, int)):
        raise TaxoraExportError(f"{name} must be an exact decimal string")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise TaxoraExportError(f"{name} is not a decimal") from None
    if not number.is_finite():
        raise TaxoraExportError(f"{name} must be finite")
    return number


def _money(value: Decimal) -> str:
    return format(value, "f")


def _asset_to_dict(asset: Any) -> Dict[str, Any]:
    if isinstance(asset, Asset):
        row = {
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
            "disposition": None,
            "source_record_ids": [str(asset.asset_id)],
        }
        return row
    if is_dataclass(asset):
        asset = asdict(asset)
    if not isinstance(asset, dict):
        raise TaxoraExportError("each asset must be an Asset or an object")
    row = dict(asset)
    # Accept the asset register's stored field name while emitting the package's versioned name.
    if "placed_in_service_date" not in row and "placed_in_service" in row:
        row["placed_in_service_date"] = row.pop("placed_in_service")
    row.setdefault("asset_id", "")
    row.setdefault("placed_in_service_date", None)
    row.setdefault("tax_basis", None)
    row.setdefault("disposition", None)
    row.setdefault("improvements", [])
    row.setdefault("source_record_ids", [str(row.get("asset_id", ""))] if row.get("asset_id") else [])
    if "book_basis" not in row:
        cost = _dec(row.get("cost", "0"), "asset cost")
        improvements = sum((_dec(i.get("amount", "0"), "improvement amount") for i in row.get("improvements", [])
                            if isinstance(i, dict)), Decimal("0"))
        row["book_basis"] = _money(cost + improvements)
    if "business_use_percent" not in row and "business_use_pct" in row:
        row["business_use_percent"] = row.pop("business_use_pct")
    if "classification_reason" not in row and "depreciable_reason" in row:
        row["classification_reason"] = row.pop("depreciable_reason")
    return row


def _plain_rows(items: Optional[Iterable[Any]], name: str) -> tuple[list, bool]:
    """(rows, supplied). ``None`` stays explicit as unavailable; [] is an empty available section."""
    if items is None:
        return [], False
    rows = []
    for item in items:
        if isinstance(item, dict):
            rows.append(dict(item))
        elif is_dataclass(item):
            rows.append(asdict(item))
        else:
            raise TaxoraExportError(f"{name} rows must be objects")
    return rows, True


def _normalise_postings(postings: Iterable[Any]) -> list[dict]:
    out = []
    for index, posting in enumerate(postings):
        if not isinstance(posting, dict):
            raise TaxoraExportError(f"posting {index} must be an object")
        command_id = posting.get("command_id")
        if not isinstance(command_id, str) or not command_id.strip():
            raise TaxoraExportError(f"posting {index} needs a non-empty command_id")
        posted_on = _iso_date(posting.get("posted_on"), f"posting {command_id} posted_on")
        description = posting.get("description", "")
        if not isinstance(description, str):
            raise TaxoraExportError(f"posting {command_id} description must be text")
        splits = posting.get("splits")
        if not isinstance(splits, list) or not splits:
            raise TaxoraExportError(f"posting {command_id} needs at least one split")
        clean_splits = []
        for split in splits:
            if not isinstance(split, (list, tuple)) or len(split) != 2:
                raise TaxoraExportError(f"posting {command_id} split must be [account_id, amount]")
            account_id, value = split
            if not isinstance(account_id, str) or not account_id.strip():
                raise TaxoraExportError(f"posting {command_id} split needs an account id")
            amount = _dec(value, f"posting {command_id} split amount")
            clean_splits.append([account_id, _money(amount)])
        # Keep only ledger fields so source hashes and the book hash are deterministic even if
        # callers pass saved records with extra metadata (for example native_transaction_id).
        out.append({"command_id": command_id, "posted_on": posted_on,
                    "description": description, "splits": clean_splits})
    return out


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


def _section(count: int, supplied: bool, reason: str) -> Dict[str, Any]:
    if not supplied:
        return {"status": "unavailable", "count": 0, "reason": reason}
    return {"status": "available", "count": int(count)}


def _build_transactions(postings: list[dict], account_names: Dict[str, str], period_start: str, period_end: str):
    rows = []
    for posting in postings:
        command_id = posting["command_id"]
        split_rows = []
        source_ids = []
        for index, (account, amount) in enumerate(posting["splits"]):
            split_id = f"{command_id}:{index}"
            source_ids.append(split_id)
            split_rows.append({
                "split_id": split_id,
                "source_split_id": split_id,
                "account_id": account,
                "account_name": account_names.get(account, account),
                "amount": amount,
            })
        rows.append({
            "transaction_id": command_id,
            "date": posting["posted_on"],
            "description": posting["description"],
            "in_period": period_start <= posting["posted_on"] <= period_end,
            "source_sha256": payload_sha256(posting),
            "source_split_ids": source_ids,
            "splits": split_rows,
        })
    return rows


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
    supporting_records: Optional[Iterable[Any]] = None,
    aera_version: str = "aera",
    engine_version: str = "native",
    company_generation: int = 0,
    source_revision: Any = 0,
    records_sha256: Optional[str] = None,
    generated_at: Optional[str] = None,
    export_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Build a Taxora-compatible export payload.

    ``postings`` are Aera saved postings (see ``aera.postings.read_postings``).
    ``account_types`` maps account id to its type string (BANK, INCOME, ...).
    Sections left as ``None`` are marked ``unavailable`` in ``sections`` and stay ``[]`` for
    compatibility with earlier readers.  Passing an empty iterable marks the section available
    with a zero count, so callers can distinguish "none" from "not supplied".
    """
    if not isinstance(company_id, str) or not company_id.strip():
        raise TaxoraExportError("company_id must be non-empty text")
    if type(tax_year) is not int or not 1900 <= tax_year <= 9999:
        raise TaxoraExportError("tax_year must be a four-digit integer")
    if accounting_basis not in ("cash", "accrual"):
        raise TaxoraExportError("accounting_basis must be 'cash' or 'accrual'")
    if currency != "USD":
        raise TaxoraExportError("Taxora import supports USD only")
    period_start = _iso_date(period_start, "period_start")
    period_end = _iso_date(period_end, "period_end")
    if period_start > period_end:
        raise TaxoraExportError("period_start cannot be after period_end")
    account_types = _clean_account_types(account_types)
    account_names = {str(k): str(v) for k, v in (account_names or {}).items()}
    mapping = {str(k): (str(v).strip() if isinstance(v, str) and v.strip() else None)
               for k, v in (tax_mapping or {}).items()}
    if type(company_generation) is not int or company_generation < 0:
        raise TaxoraExportError("company_generation must be a nonnegative integer")
    if records_sha256 is not None and (
            not isinstance(records_sha256, str) or len(records_sha256) != 64
            or any(c not in "0123456789abcdef" for c in records_sha256)):
        raise TaxoraExportError("records_sha256 must be a lowercase SHA-256 hex string or None")
    if generated_at is not None:
        try:
            datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except ValueError:
            raise TaxoraExportError("generated_at must be an ISO date-time") from None
    else:
        generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    postings = _normalise_postings(postings)
    assets_supplied = assets is not None
    asset_rows = [_asset_to_dict(a) for a in assets] if assets is not None else []
    vehicle_rows, vehicles_supplied = _plain_rows(vehicles, "vehicles")
    trip_rows, trips_supplied = _plain_rows(trips, "trips")
    mileage_rows, mileage_supplied = _plain_rows(mileage, "mileage")
    ave_rows, ave_supplied = _plain_rows(actual_vehicle_expenses, "actual_vehicle_expenses")
    payroll_rows, payroll_supplied = _plain_rows(payroll, "payroll")
    ownership_rows, ownership_supplied = _plain_rows(ownership, "ownership")
    support_rows, support_supplied = _plain_rows(supporting_records, "supporting_records")

    splits = postings_to_splits(postings)
    revision = source_revision if isinstance(source_revision, int) and not isinstance(source_revision, bool) else 0
    tb = reports.trial_balance(splits, period_end, source_revision=revision)
    try:
        pnl = reports.profit_and_loss(splits, account_types, period_start, period_end, source_revision=revision)
    except reports.ReportError:
        pnl = None
    try:
        bs = reports.balance_sheet(splits, account_types, period_end, source_revision=revision)
    except reports.ReportError:
        bs = None

    account_ids = sorted(set(account_types) | set(account_names) | {s.account for s in splits})
    accounts = [{
        "account_id": str(account_id),
        "account_name": account_names.get(account_id, str(account_id)),
        "account_type": account_types.get(account_id),
        "tax_mapping_id": mapping.get(account_id),
        "source_record_ids": [f"account:{account_id}"],
    } for account_id in account_ids]

    trial_rows: List[Dict[str, Any]] = []
    for account_id, figure in sorted(tb.balances.items()):
        balance = figure.amount  # net debit, debit positive
        if balance >= 0:
            debit, credit = balance, Decimal("0")
        else:
            debit, credit = Decimal("0"), -balance
        trial_rows.append({
            "account_id": str(account_id),
            "account_name": account_names.get(account_id, str(account_id)),
            "debit": _money(debit),
            "credit": _money(credit),
            "net_debit_balance": _money(balance),
            "source_split_ids": sorted(figure.split_ids),
            "tax_mapping": mapping.get(account_id),
            "tax_mapping_id": mapping.get(account_id),
        })

    mapping_rows = [{
        "account_id": row["account_id"],
        "account_name": row["account_name"],
        "tax_mapping_id": row["tax_mapping_id"],
        "source_record_ids": [f"tax_mapping:{row['account_id']}"],
    } for row in accounts]

    transactions = _build_transactions(postings, account_names, period_start, period_end)
    book_hash = _book_sha256(postings, account_types)
    source_revision_str = source_revision if isinstance(source_revision, str) else str(source_revision)
    if export_id is None:
        export_id = str(uuid.uuid4())
    elif not isinstance(export_id, str) or not export_id.strip():
        raise TaxoraExportError("export_id must be non-empty text")

    sections = {
        "trial_balance": _section(len(trial_rows), True, "trial balance built from saved postings"),
        "adjusted_trial_balance": _section(0, False, "no Taxora adjustments have been returned yet"),
        "accounts": _section(len(accounts), True, "account list built from saved account types/names"),
        "tax_mappings": _section(len(mapping_rows), True, "mapping rows built from saved tax mapping"),
        "transactions": _section(len(transactions), True, "transactions built from saved postings"),
        "assets": _section(len(asset_rows), assets_supplied, "assets were not supplied to the exporter"),
        "vehicles": _section(len(vehicle_rows), vehicles_supplied, "vehicle records were not supplied to the exporter"),
        "trips": _section(len(trip_rows), trips_supplied, "trip records were not supplied to the exporter"),
        "mileage": _section(len(mileage_rows), mileage_supplied, "mileage records were not supplied to the exporter"),
        "actual_vehicle_expenses": _section(len(ave_rows), ave_supplied,
                                             "actual vehicle expenses were not supplied to the exporter"),
        "payroll": _section(len(payroll_rows), payroll_supplied, "payroll records were not supplied to the exporter"),
        "ownership": _section(len(ownership_rows), ownership_supplied,
                              "ownership records were not supplied to the exporter"),
        "supporting_records": _section(len(support_rows), support_supplied,
                                       "supporting records were not supplied to the exporter"),
        "depreciation_schedule": _section(len([a for a in asset_rows if a.get("depreciable")]), assets_supplied,
                                          "assets were not supplied to the exporter"),
    }

    payload: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "id_version": ID_VERSION,
        "export_id": export_id,
        "company_id": str(company_id),
        "tax_year": int(tax_year),
        "currency": currency,
        "accounting_basis": accounting_basis,
        "period": {"start": period_start, "end": period_end},
        "source_revision": source_revision_str,
        "trial_balance": trial_rows,
        "adjusted_trial_balance": None,
        "accounts": accounts,
        "tax_mappings": mapping_rows,
        "transactions": transactions,
        "assets": asset_rows,
        "vehicles": vehicle_rows,
        "trips": trip_rows,
        "mileage": mileage_rows,
        "actual_vehicle_expenses": ave_rows,
        "payroll": payroll_rows,
        "ownership": ownership_rows,
        "supporting_records": support_rows,
        "sections": sections,
        "source": {
            "company_generation": int(company_generation),
            "book_payload_sha256": book_hash,
            "aera_version": str(aera_version),
            "engine_version": str(engine_version),
            "generated_at": generated_at,
            "source_revision": source_revision_str,
            "transaction_count": len(transactions),
            "split_count": sum(len(t["splits"]) for t in transactions),
            "records_sha256": records_sha256,
            "id_version": ID_VERSION,
        },
        "profit_and_loss": _pnl_to_dict(pnl) if pnl is not None else None,
        "balance_sheet": _bs_to_dict(bs) if bs is not None else None,
        "depreciation_schedule": [a for a in asset_rows if a.get("depreciable")],
    }
    payload["export_sha256"] = export_sha256(payload)
    # Fail closed on an invalid export rather than writing a package Taxora cannot verify.
    validate_export(payload)
    return payload


def export_sha256(payload: Dict[str, Any]) -> str:
    """Hash of the export payload without the ``export_sha256`` field itself."""
    core = {k: v for k, v in payload.items() if k != "export_sha256"}
    return payload_sha256(core)


def validate_export(payload: Any) -> Dict[str, Any]:
    """Validate an export payload against the contract and its internal hashes/balances.

    Raises TaxoraExportError for any structural, arithmetic, reference or tamper failure.
    Returns the payload for convenient chaining.
    """
    try:
        taxora_schema.check(payload, taxora_schema.TRANSFER_SCHEMA, "export package")
    except taxora_schema.TaxoraSchemaError as error:
        raise TaxoraExportError(str(error)) from None
    assert isinstance(payload, dict)
    if payload.get("export_sha256") != export_sha256(payload):
        raise TaxoraExportError("export_sha256 does not match the export contents; the package was changed.")
    period = payload["period"]
    if period["start"] > period["end"]:
        raise TaxoraExportError("period start is after period end")

    accounts = payload["accounts"]
    by_account = {}
    for row in accounts:
        aid = row["account_id"]
        if aid in by_account:
            raise TaxoraExportError(f"duplicate account id {aid!r}")
        by_account[aid] = row
    tx_ids = set()
    source_split_ids = set()
    reconstructed_postings = []
    for txn in payload["transactions"]:
        tid = txn["transaction_id"]
        if tid in tx_ids:
            raise TaxoraExportError(f"duplicate transaction id {tid!r}")
        tx_ids.add(tid)
        total = Decimal("0")
        posting_splits = []
        tx_split_ids = []
        for split in txn["splits"]:
            sid = split["split_id"]
            if sid in source_split_ids:
                raise TaxoraExportError(f"duplicate split id {sid!r}")
            source_split_ids.add(sid)
            tx_split_ids.append(sid)
            if split["account_id"] not in by_account:
                raise TaxoraExportError(f"split {sid!r} references unknown account {split['account_id']!r}")
            if split["source_split_id"] != sid:
                raise TaxoraExportError(f"split {sid!r} has a different source_split_id")
            amount = Decimal(split["amount"])
            total += amount
            posting_splits.append([split["account_id"], split["amount"]])
        if total != 0:
            raise TaxoraExportError(f"transaction {tid!r} does not balance (total {total})")
        if sorted(tx_split_ids) != sorted(txn["source_split_ids"]):
            raise TaxoraExportError(f"transaction {tid!r} source_split_ids do not match its splits")
        posting = {"command_id": tid, "posted_on": txn["date"], "description": txn["description"],
                   "splits": posting_splits}
        if txn["source_sha256"] != payload_sha256(posting):
            raise TaxoraExportError(f"transaction {tid!r} source hash does not match its contents")
        reconstructed_postings.append(posting)

    total_debit = total_credit = Decimal("0")
    tb_split_ids = set()
    for row in payload["trial_balance"]:
        debit, credit = Decimal(row["debit"]), Decimal(row["credit"])
        if debit < 0 or credit < 0:
            raise TaxoraExportError("trial balance debit and credit must be nonnegative")
        if debit and credit:
            raise TaxoraExportError(f"trial balance row {row['account_id']!r} has both debit and credit")
        if Decimal(row["net_debit_balance"]) != debit - credit:
            raise TaxoraExportError(f"trial balance row {row['account_id']!r} net balance does not equal debit minus credit")
        if row["account_id"] not in by_account:
            raise TaxoraExportError(f"trial balance references unknown account {row['account_id']!r}")
        unknown_ids = sorted(set(row["source_split_ids"]) - source_split_ids)
        if unknown_ids:
            raise TaxoraExportError(f"trial balance references unknown split(s): {', '.join(unknown_ids[:3])}")
        tb_split_ids.update(row["source_split_ids"])
        total_debit += debit
        total_credit += credit
    if total_debit != total_credit:
        raise TaxoraExportError(f"trial balance is not balanced: debit {total_debit} != credit {total_credit}")

    account_types = {row["account_id"]: row["account_type"] for row in accounts if row["account_type"] is not None}
    if payload["source"]["book_payload_sha256"] != book_sha256(reconstructed_postings, account_types):
        raise TaxoraExportError("source.book_payload_sha256 does not match the exported transactions and accounts")
    if payload["source"]["transaction_count"] != len(payload["transactions"]):
        raise TaxoraExportError("source.transaction_count does not match transactions")
    if payload["source"]["split_count"] != len(source_split_ids):
        raise TaxoraExportError("source.split_count does not match transaction splits")

    asset_ids = [a["asset_id"] for a in payload["assets"]]
    if len(asset_ids) != len(set(asset_ids)):
        raise TaxoraExportError("duplicate asset id in export")
    for row in payload["depreciation_schedule"]:
        if row.get("asset_id") not in asset_ids:
            raise TaxoraExportError(f"depreciation schedule references unknown asset {row.get('asset_id')!r}")
        if not row.get("depreciable"):
            raise TaxoraExportError(f"depreciation schedule includes non-depreciable asset {row.get('asset_id')!r}")

    adj = payload.get("adjusted_trial_balance")
    if adj is not None:
        _validate_adjusted_tb(adj, by_account, source_split_ids, payload["export_id"])

    expected_counts = {
        "trial_balance": len(payload["trial_balance"]),
        "adjusted_trial_balance": 0 if adj is None else len(adj["rows"]),
        "accounts": len(payload["accounts"]),
        "tax_mappings": len(payload["tax_mappings"]),
        "transactions": len(payload["transactions"]),
        "assets": len(payload["assets"]),
        "vehicles": len(payload["vehicles"]),
        "trips": len(payload["trips"]),
        "mileage": len(payload["mileage"]),
        "actual_vehicle_expenses": len(payload["actual_vehicle_expenses"]),
        "payroll": len(payload["payroll"]),
        "ownership": len(payload["ownership"]),
        "supporting_records": len(payload["supporting_records"]),
        "depreciation_schedule": len(payload["depreciation_schedule"]),
    }
    for name, expected in expected_counts.items():
        section = payload["sections"][name]
        if section["status"] == "available" and section["count"] != expected:
            raise TaxoraExportError(f"section {name!r} count {section['count']} does not match {expected}")
        if section["status"] == "unavailable" and expected and name != "adjusted_trial_balance":
            raise TaxoraExportError(f"section {name!r} is marked unavailable but contains rows")
    if adj is None and payload["sections"]["adjusted_trial_balance"]["status"] == "available":
        raise TaxoraExportError("adjusted_trial_balance is marked available but null")
    return payload


def _validate_adjusted_tb(adj: Any, accounts: Dict[str, Any] | None = None,
                          source_split_ids: set | None = None, export_id: str | None = None) -> Dict[str, Any]:
    if not isinstance(adj, dict) or not isinstance(adj.get("generated_by"), str) or not adj["generated_by"].strip():
        raise TaxoraExportError("adjusted_trial_balance must have a generated_by label")
    if "source_export_id" in adj and export_id is not None and adj["source_export_id"] != export_id:
        raise TaxoraExportError("adjusted_trial_balance belongs to another export")
    if "source_export_sha256" in adj:
        value = adj["source_export_sha256"]
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise TaxoraExportError("adjusted_trial_balance source_export_sha256 is not a SHA-256")
    rows = adj.get("rows")
    if not isinstance(rows, list):
        raise TaxoraExportError("adjusted_trial_balance rows must be a list")
    total_debit = total_credit = Decimal("0")
    seen = set()
    tb_ids = set()
    for row in rows:
        if not isinstance(row, dict):
            raise TaxoraExportError("each adjusted trial balance row must be an object")
        for key in ("account_id", "account_name", "debit", "credit", "source_split_ids"):
            if key not in row:
                raise TaxoraExportError(f"adjusted trial balance row is missing {key}")
        aid = row["account_id"]
        if not isinstance(aid, str) or not aid:
            raise TaxoraExportError("adjusted trial balance account_id must be text")
        if aid in seen:
            raise TaxoraExportError(f"duplicate adjusted trial balance account {aid!r}")
        seen.add(aid)
        if accounts is not None and aid not in accounts:
            raise TaxoraExportError(f"adjusted trial balance references unknown account {aid!r}")
        if not taxora_schema.is_decimal_string(row["debit"]) or not taxora_schema.is_decimal_string(row["credit"]):
            raise TaxoraExportError("adjusted trial balance debit/credit must be exact decimal strings")
        debit, credit = Decimal(row["debit"]), Decimal(row["credit"])
        if debit < 0 or credit < 0:
            raise TaxoraExportError("adjusted trial balance debit/credit cannot be negative")
        if debit and credit:
            raise TaxoraExportError(f"adjusted trial balance account {aid!r} has both debit and credit")
        if "net_debit_balance" in row:
            if not taxora_schema.is_decimal_string(row["net_debit_balance"]):
                raise TaxoraExportError("adjusted trial balance net_debit_balance must be an exact decimal string")
            if Decimal(row["net_debit_balance"]) != debit - credit:
                raise TaxoraExportError(f"adjusted trial balance account {aid!r} net balance does not tie")
        ids = row["source_split_ids"]
        if not isinstance(ids, list) or not all(isinstance(x, str) and x for x in ids):
            raise TaxoraExportError("adjusted trial balance source_split_ids must be text ids")
        tb_ids.update(ids)
        total_debit += debit
        total_credit += credit
    if total_debit != total_credit:
        raise TaxoraExportError(f"adjusted trial balance is not balanced: debit {total_debit} != credit {total_credit}")
    return adj


def to_json(payload: Dict[str, Any], *, indent: int = 2) -> str:
    return json.dumps(payload, indent=indent, default=str)


def write_export(path: str, payload: Dict[str, Any]) -> None:
    """Write the export atomically; the file is replaced only after a complete write."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = to_json(payload)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                         prefix=f".{target.name}.", suffix=".tmp", delete=False)
    staged = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staged, target)
    finally:
        if staged.exists():
            staged.unlink()
