"""Saved fixed-asset and loan registers (records groups "assets" and "loans").

The registers store inputs; schedules are computed with aera.depreciation and aera.loans on
read, using exact decimals. Book depreciation is straight-line; no tax rule is applied here.

Posting to the ledger is optional and opt-in by record. An asset has optional asset cost,
accumulated depreciation and depreciation expense accounts; a loan has optional loan liability,
interest expense and payment accounts. With a service, post_depreciation posts one balanced
journal for each due schedule year (debit depreciation expense, credit accumulated depreciation),
and post_loan_payments posts one balanced journal for each due period (debit loan liability for
principal, debit interest expense for interest, credit the payment account). Each journal has a
deterministic command id (company, record and year or period), so a repeated call adds nothing;
posted years or periods are saved on the record and a record with postings cannot be removed.
Records saved before these fields existed load with blank accounts and no posted entries.

Saved assets and loans can be edited while they have no posted entries; the asset id, loan id,
posted markers and disposal state are kept. An asset can be marked disposed with a date, proceeds
and note. The book gain or loss uses full 12-month depreciation years only (a schedule year counts
when its year-end date is on or before the disposal date; no partial-year depreciation) and comes
from aera.depreciation.dispose_asset. Disposal is a record only and posts nothing; a disposed
asset cannot have depreciation posted or be edited.
"""
import calendar
import csv
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from uuid import NAMESPACE_URL, uuid5

from aera.assets import Asset, AssetError, Improvement, add_improvement
from aera.company_records import load_state, update_group
from aera.depreciation import DepreciationError, dispose_asset, straight_line_schedule
from aera.loan_split_plan import SplitPlanError, plan_import_split
from aera.loans import (LoanError, amortization_schedule, reconcile_statement, schedule_with_extra,
                        simple_interest_schedule, variable_rate_schedule)
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore


class AssetStoreError(ValueError):
    pass


def _decimal(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise AssetStoreError(f"{label} must be a decimal number")
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        raise AssetStoreError(f"{label} is not a number") from None
    if not number.is_finite():
        raise AssetStoreError(f"{label} must be finite")
    return number


def _money(value, label, *, allow_negative=False):
    number = _decimal(value, label)
    if number < 0 and not allow_negative:
        raise AssetStoreError(f"{label} cannot be negative")
    if number.as_tuple().exponent < -2:
        raise AssetStoreError(f"{label} can have at most two decimal places")
    return number.quantize(Decimal("0.01"))


def _rate(value, label):
    number = _decimal(value, label)
    if number < 0:
        raise AssetStoreError(f"{label} cannot be negative")
    if number > 100:
        raise AssetStoreError(f"{label} cannot be more than 100 percent")
    if number.as_tuple().exponent < -6:
        raise AssetStoreError(f"{label} can have at most six decimal places")
    return number


def _iso_date(value, label, *, optional=False):
    if optional and (value is None or value == ""):
        return ""
    if not isinstance(value, str):
        raise AssetStoreError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise AssetStoreError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _text(value, label, limit=200):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise AssetStoreError(f"{label} is required and must be at most {limit} characters")
    return value.strip()


def _id(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise AssetStoreError(f"{label} is required and must be at most 128 characters")
    return value.strip()


def _optional_text(value, label, limit):
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise AssetStoreError(f"{label} must be text")
    text = value.strip()
    if len(text) > limit:
        raise AssetStoreError(f"{label} must be at most {limit} characters")
    return text


def _optional_account(value, label):
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise AssetStoreError(f"{label} must be text")
    text = value.strip()
    if not text or len(text) > 128:
        raise AssetStoreError(f"{label} must be at most 128 characters")
    return text


def _posted_list(raw, limit, label):
    """Saved posted years or periods: sorted unique whole numbers from 1 to limit."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AssetStoreError(f"saved {label} are damaged")
    out = []
    for value in raw:
        if type(value) is not int or value < 1 or value > limit:
            raise AssetStoreError(f"saved {label} are damaged")
        out.append(value)
    if out != sorted(set(out)):
        raise AssetStoreError(f"saved {label} are damaged")
    return out


def _add_months_iso(start_iso, offset):
    """The start date moved forward offset months, day clamped to the month's last day."""
    start = date.fromisoformat(start_iso)
    index = start.month - 1 + offset
    year = start.year + index // 12
    month = index % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(start.day, last)).isoformat()


def _depreciation_year_end(placed_iso, year):
    """Last day of the 12-month depreciation year: placed date plus year years, minus one day."""
    placed = date.fromisoformat(placed_iso)
    target_year = placed.year + year
    try:
        anniversary = date(target_year, placed.month, placed.day)
    except ValueError:  # 29 February in a year that is not a leap year: the period ends 28 February
        anniversary = date(target_year, 2, 28) + timedelta(days=1)
    return (anniversary - timedelta(days=1)).isoformat()


def _amount_text(value):
    return f"{Decimal(value).quantize(Decimal('0.01')):.2f}"


def _asset_record(raw):
    """Validate a saved asset record and return a normalized copy."""
    if not isinstance(raw, dict):
        raise AssetStoreError("saved asset record is not an object")
    required = ("asset_id", "description", "acquisition_date", "placed_in_service", "cost", "salvage",
                "useful_life_years", "depreciable", "depreciable_reason", "business_use_pct", "improvements")
    if any(k not in raw for k in required):
        raise AssetStoreError("saved asset record is incomplete")
    asset_id = _id(raw["asset_id"], "Asset id")
    description = _text(raw["description"], "Description")
    acquisition = _iso_date(raw["acquisition_date"], "Acquisition date")
    placed = _iso_date(raw["placed_in_service"], "Placed-in-service date")
    cost = _money(raw["cost"], "Cost")
    salvage = _money(raw["salvage"], "Salvage value")
    years = raw["useful_life_years"]
    if type(years) is not int or years < 0 or years > 100:
        raise AssetStoreError("Useful life must be a whole number of years from 0 to 100")
    if type(raw["depreciable"]) is not bool:
        raise AssetStoreError("Depreciable must be true or false")
    if not isinstance(raw["depreciable_reason"], str):
        raise AssetStoreError("Depreciable reason must be text")
    if raw["depreciable"] and years == 0:
        raise AssetStoreError("A depreciable asset needs a useful life of at least 1 year")
    if not raw["depreciable"] and years != 0:
        raise AssetStoreError("A non-depreciable asset must have useful life 0")
    pct = _decimal(raw["business_use_pct"], "Business use")
    try:
        asset = Asset(asset_id, description, acquisition, placed, cost, raw["depreciable"],
                      raw["depreciable_reason"], pct)
    except AssetError as error:
        raise AssetStoreError(str(error)) from None
    improvements = raw["improvements"]
    if not isinstance(improvements, list):
        raise AssetStoreError("Improvements must be a list")
    for item in improvements:
        if not isinstance(item, dict) or set(item) != {"improvement_id", "date", "amount"}:
            raise AssetStoreError("saved improvement record is incomplete")
        try:
            asset = add_improvement(asset, _id(item["improvement_id"], "Improvement id"),
                                    _iso_date(item["date"], "Improvement date"),
                                    _money(item["amount"], "Improvement amount"))
        except AssetError as error:
            raise AssetStoreError(str(error)) from None
    if salvage > asset.cost_basis:
        raise AssetStoreError("Salvage value cannot exceed the asset cost basis")
    accounts = {key: _optional_account(raw.get(key, ""), label) for key, label in (
        ("asset_account_id", "Asset account"), ("accumulated_account_id", "Accumulated depreciation account"),
        ("expense_account_id", "Depreciation expense account"),
        ("disposal_proceeds_account_id", "Disposal proceeds account"),
        ("disposal_gain_loss_account_id", "Disposal gain or loss account"))}
    posted_years = _posted_list(raw.get("posted_years", []), years, "posted years")
    if not asset.depreciable and posted_years:
        raise AssetStoreError("A non-depreciable asset cannot have posted depreciation years")
    disposed = raw.get("disposed", False)
    if type(disposed) is not bool:
        raise AssetStoreError("Disposed must be true or false")
    disposal_date = _iso_date(raw.get("disposal_date", "") or "", "Disposal date", optional=True)
    disposal_proceeds = _money(raw.get("disposal_proceeds", "0") or "0", "Disposal proceeds")
    disposal_note = _optional_text(raw.get("disposal_note", ""), "Disposal note", 300)
    disposal_posted = raw.get("disposal_posted", False)
    if type(disposal_posted) is not bool:
        raise AssetStoreError("Disposal posted must be true or false")
    if disposal_posted and not disposed:
        raise AssetStoreError("A disposal posting marker needs disposed true")
    if disposed:
        if not disposal_date:
            raise AssetStoreError("A disposed asset needs a disposal date")
        if disposal_date < placed:
            raise AssetStoreError("Disposal date cannot be before the placed-in-service date")
    elif disposal_date or disposal_proceeds != 0 or disposal_note:
        raise AssetStoreError("A disposal date, proceeds or note needs disposed true")
    return {"asset_id": asset.asset_id, "description": asset.description,
            "acquisition_date": asset.acquisition_date, "placed_in_service": asset.placed_in_service,
            "cost": f"{asset.cost:.2f}", "salvage": f"{salvage:.2f}", "useful_life_years": years,
            "depreciable": asset.depreciable, "depreciable_reason": asset.depreciable_reason,
            "business_use_pct": str(pct), "improvements": [
                {"improvement_id": i.improvement_id, "date": i.date, "amount": f"{i.amount:.2f}"}
                for i in asset.improvements],
            "asset_account_id": accounts["asset_account_id"],
            "accumulated_account_id": accounts["accumulated_account_id"],
            "expense_account_id": accounts["expense_account_id"],
            "disposal_proceeds_account_id": accounts["disposal_proceeds_account_id"],
            "disposal_gain_loss_account_id": accounts["disposal_gain_loss_account_id"],
            "posted_years": posted_years,
            "disposed": disposed, "disposal_date": disposal_date,
            "disposal_proceeds": f"{disposal_proceeds:.2f}", "disposal_note": disposal_note,
            "disposal_posted": disposal_posted}


def _cost_basis_of(asset):
    if "cost_basis" in asset:
        return Decimal(str(asset["cost_basis"]))
    improvements = asset.get("improvements", []) or []
    return Decimal(str(asset["cost"])) + sum((Decimal(str(i["amount"])) for i in improvements), Decimal("0.00"))


def disposal_summary(asset):
    """Book gain or loss on disposal of a saved asset view or record, as exact Decimals.

    Accumulated depreciation counts each straight-line schedule year whose 12-month depreciation
    year ends on or before the disposal date; no partial-year depreciation is taken. The gain or
    loss comes from aera.depreciation.dispose_asset. Not disposed assets return zero values and
    kind "none". Nothing here posts to the ledger."""
    if not isinstance(asset, dict):
        raise AssetStoreError("asset must be a mapping")
    if not asset.get("disposed", False):
        return {"disposed": False, "disposal_date": "", "proceeds": Decimal("0.00"),
                "accumulated": Decimal("0.00"), "net_book_value": Decimal("0.00"),
                "gain_loss": Decimal("0.00"), "kind": "none"}
    disposal_date = asset.get("disposal_date", "")
    try:
        proceeds = _money(asset.get("disposal_proceeds", "0") or "0", "Disposal proceeds")
        cost_basis = _cost_basis_of(asset).quantize(Decimal("0.01"))
        accumulated = Decimal("0.00")
        if asset.get("depreciable"):
            rows = straight_line_schedule(cost_basis, Decimal(str(asset["salvage"])), asset["useful_life_years"])
            for row in rows:
                if _depreciation_year_end(asset["placed_in_service"], row.year) <= disposal_date:
                    accumulated = row.accumulated
                else:
                    break
        result = dispose_asset(cost_basis, accumulated, proceeds, disposal_date)
    except (KeyError, InvalidOperation, DepreciationError, TypeError) as error:
        raise AssetStoreError(f"disposal cannot be calculated: {error}") from None
    return {"disposed": True, "disposal_date": disposal_date, "proceeds": proceeds,
            "accumulated": accumulated, "net_book_value": result.net_book_value,
            "gain_loss": result.gain_loss, "kind": result.kind}


def _asset_view(record):
    cost_basis = Decimal(record["cost"]) + sum((Decimal(i["amount"]) for i in record["improvements"]),
                                               Decimal("0"))
    business_pct = Decimal(record["business_use_pct"])
    business_basis = cost_basis * business_pct / 100
    schedule = ()
    business_total = Decimal("0.00")
    if record["depreciable"]:
        try:
            rows = straight_line_schedule(cost_basis, Decimal(record["salvage"]), record["useful_life_years"])
        except DepreciationError as error:
            raise AssetStoreError(str(error)) from None
        for r in rows:
            business_amount = (r.amount * business_pct / 100).quantize(Decimal("0.01"),
                                                                       rounding=ROUND_HALF_UP)
            business_total += business_amount
            schedule += ({"year": r.year, "amount": f"{r.amount:.2f}", "accumulated": f"{r.accumulated:.2f}",
                          "net_book_value": f"{r.net_book_value:.2f}",
                          "business_amount": f"{business_amount:.2f}"},)
    view = dict(record)
    view.update({"cost_basis": f"{cost_basis:.2f}", "business_basis": f"{business_basis:.2f}",
                 "business_depreciation_total": f"{business_total:.2f}",
                 "schedule_basis": "straight-line from placed-in-service (improvements share the same start date); "
                                   "book depreciation posts in full and business_amount shows the business-use share only",
                 "schedule": schedule})
    summary = disposal_summary(view)
    view["disposal"] = {"disposed": summary["disposed"], "disposal_date": summary["disposal_date"],
                        "proceeds": f"{summary['proceeds']:.2f}",
                        "accumulated": f"{summary['accumulated']:.2f}",
                        "net_book_value": f"{summary['net_book_value']:.2f}",
                        "gain_loss": f"{summary['gain_loss']:.2f}", "kind": summary["kind"]}
    return view


def list_assets(store):
    """All saved assets with cost basis, business basis and book depreciation schedule."""
    raw = load_state(store).get("assets", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved assets group has an unexpected shape")
    seen = set()
    out = []
    for item in raw:
        record = _asset_record(item)
        if record["asset_id"] in seen:
            raise AssetStoreError(f"asset id {record['asset_id']!r} is saved twice")
        seen.add(record["asset_id"])
        out.append(_asset_view(record))
    return out


def add_asset(store, fields):
    """Validate and save one asset (fields: description, acquisition_date, placed_in_service, cost,
    useful_life_years, salvage, depreciable, depreciable_reason, business_use_pct, asset_id optional)."""
    if not isinstance(fields, dict):
        raise AssetStoreError("asset fields must be a mapping")
    record = _asset_record({
        "asset_id": fields.get("asset_id") or _new_id("asset"),
        "description": fields.get("description", ""),
        "acquisition_date": fields.get("acquisition_date", ""),
        "placed_in_service": fields.get("placed_in_service", ""),
        "cost": fields.get("cost", ""),
        "salvage": fields.get("salvage", "0") or "0",
        "useful_life_years": fields.get("useful_life_years", 5 if fields.get("depreciable", True) else 0),
        "depreciable": fields.get("depreciable", True),
        "depreciable_reason": fields.get("depreciable_reason", ""),
        "business_use_pct": fields.get("business_use_pct", "100") or "100",
        "improvements": fields.get("improvements", []) or [],
        "asset_account_id": fields.get("asset_account_id", ""),
        "accumulated_account_id": fields.get("accumulated_account_id", ""),
        "expense_account_id": fields.get("expense_account_id", ""),
        "disposal_proceeds_account_id": fields.get("disposal_proceeds_account_id", ""),
        "disposal_gain_loss_account_id": fields.get("disposal_gain_loss_account_id", ""),
        "posted_years": [],
    })

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved assets group has an unexpected shape")
        if any(isinstance(i, dict) and i.get("asset_id") == record["asset_id"] for i in items):
            raise AssetStoreError(f"asset id {record['asset_id']!r} already exists")
        return items + [record], _asset_view(record)

    return update_group(store, "assets", list, mutate)


def _new_id(prefix):
    from uuid import uuid4
    return f"{prefix}-{uuid4().hex[:12]}"


_ASSET_EDITABLE = ("description", "acquisition_date", "placed_in_service", "cost", "salvage",
                   "useful_life_years", "depreciable", "depreciable_reason", "business_use_pct",
                   "improvements", "asset_account_id", "accumulated_account_id", "expense_account_id",
                   "disposal_proceeds_account_id", "disposal_gain_loss_account_id")


def update_asset(store, asset_id, fields):
    """Edit the saved inputs of one asset. Keeps the asset id, posted years and disposal state.
    Refuses when the asset has posted depreciation or is disposed; saves nothing on refusal."""
    if not isinstance(fields, dict):
        raise AssetStoreError("asset fields must be a mapping")
    unknown = set(fields) - set(_ASSET_EDITABLE)
    if unknown:
        raise AssetStoreError(f"unknown asset field {sorted(unknown)[0]!r}. Nothing was saved.")

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved assets group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("asset_id") == asset_id), None)
        if match is None:
            raise AssetStoreError(f"asset {asset_id!r} does not exist. Nothing was saved.")
        current = _asset_record(match)
        if current["posted_years"]:
            raise AssetStoreError("This asset has posted depreciation and cannot be edited. Nothing was saved.")
        if current["disposed"]:
            raise AssetStoreError("A disposed asset cannot be edited. Nothing was saved.")
        merged = dict(current)
        for key in _ASSET_EDITABLE:
            if key in fields:
                merged[key] = fields[key]
        updated = _asset_record(merged)
        replaced = [updated if (isinstance(i, dict) and i.get("asset_id") == asset_id) else i for i in items]
        return replaced, _asset_view(updated)

    return update_group(store, "assets", list, mutate)


def dispose_asset_record(store, asset_id, disposal_date, proceeds, note=""):
    """Record the disposal of one saved asset (date, proceeds, note). Records only: nothing posts.
    Gain or loss uses full 12-month depreciation years, see disposal_summary. Returns the summary
    with exact Decimal amounts."""
    day = _iso_date(disposal_date, "Disposal date")
    amount = _money(proceeds if proceeds not in (None, "") else "0", "Disposal proceeds")
    clean_note = _optional_text(note, "Disposal note", 300)

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved assets group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("asset_id") == asset_id), None)
        if match is None:
            raise AssetStoreError(f"asset {asset_id!r} does not exist. Nothing was saved.")
        current = _asset_record(match)
        if current["disposed"]:
            raise AssetStoreError("This asset is already disposed. Nothing was saved.")
        if day < current["placed_in_service"]:
            raise AssetStoreError("Disposal date cannot be before the placed-in-service date. Nothing was saved.")
        raw = dict(current)
        raw.update({"disposed": True, "disposal_date": day, "disposal_proceeds": f"{amount:.2f}",
                    "disposal_note": clean_note, "disposal_posted": False})
        updated = _asset_record(raw)
        replaced = [updated if (isinstance(i, dict) and i.get("asset_id") == asset_id) else i for i in items]
        return replaced, disposal_summary(_asset_view(updated))

    return update_group(store, "assets", list, mutate)


def remove_asset(store, asset_id):
    """Remove one saved asset. Raises when it does not exist."""

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved assets group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("asset_id") == asset_id), None)
        if match is None:
            raise AssetStoreError(f"asset {asset_id!r} does not exist")
        record = _asset_record(match)
        if record["posted_years"]:
            raise AssetStoreError("This asset has posted depreciation and cannot be removed")
        if record["disposal_posted"]:
            raise AssetStoreError("This asset has a posted disposal and cannot be removed")
        return [i for i in items if i is not match], _asset_view(record)

    return update_group(store, "assets", list, mutate)


def _loan_assumptions(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AssetStoreError("Saved loan assumption history must be a list")
    out, previous = [], ""
    for item in raw:
        if not isinstance(item, dict) or set(item) != {"effective_on", "annual_rate", "source"}:
            raise AssetStoreError("A saved loan assumption is incomplete or has unknown fields")
        effective = _iso_date(item["effective_on"], "Assumption effective date")
        if previous and effective <= previous:
            raise AssetStoreError("Loan assumption dates must be strictly increasing")
        rate = _rate(item["annual_rate"], "Assumption annual rate")
        source = _optional_text(item["source"], "Assumption source", 300)
        if not source:
            raise AssetStoreError("A loan assumption needs a source")
        out.append({"effective_on": effective, "annual_rate": str(rate), "source": source})
        previous = effective
    return out


def _loan_rate_changes(raw, start_date, periods):
    """Normalize saved rate-change events. Each event must fall on a payment date for periods
    2..periods, carry a source, and have strictly increasing dates."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AssetStoreError("Saved loan rate changes must be a list")
    if not raw:
        return []
    if not start_date:
        raise AssetStoreError("A loan with rate changes needs a start date")
    out, previous_date, previous_period = [], "", 0
    for item in raw:
        if not isinstance(item, dict):
            raise AssetStoreError("A saved loan rate change must be an object")
        allowed = {"effective_date", "annual_rate", "source", "period"}
        required = {"effective_date", "annual_rate", "source"}
        if set(item) - allowed or not required <= set(item):
            raise AssetStoreError("A saved loan rate change has missing or unknown fields")
        effective = _iso_date(item["effective_date"], "Rate change effective date")
        rate = _rate(item["annual_rate"], "Rate change annual rate")
        source = _optional_text(item["source"], "Rate change source", 300)
        if not source:
            raise AssetStoreError("A loan rate change needs a source")
        if effective <= previous_date:
            raise AssetStoreError("Loan rate change dates must be strictly increasing")
        period = None
        for candidate in range(2, periods + 1):
            if _add_months_iso(start_date, candidate - 1) == effective:
                period = candidate
                break
        if period is None:
            raise AssetStoreError("A loan rate change date must be a scheduled payment date for period 2 "
                                  "or later")
        if "period" in item and (type(item["period"]) is not int or item["period"] != period):
            raise AssetStoreError("A saved loan rate change period does not match its effective date")
        if period <= previous_period:
            raise AssetStoreError("Loan rate change periods must be strictly increasing")
        out.append({"effective_date": effective, "annual_rate": str(rate), "source": source,
                    "period": period})
        previous_date, previous_period = effective, period
    return out


def _loan_statement_history(raw, periods):
    """Normalize saved lender-statement rows: period, interest, principal, optional payment,
    closing balance, fees, escrow, and a required source reference."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AssetStoreError("Saved loan statement history must be a list")
    out = []
    allowed = {"period", "interest", "principal", "payment", "closing_balance", "fees", "escrow", "source"}
    required = {"period", "interest", "principal", "source"}
    for item in raw:
        if not isinstance(item, dict):
            raise AssetStoreError("A saved loan statement row must be an object")
        if set(item) - allowed or not required <= set(item):
            raise AssetStoreError("A saved loan statement row has missing or unknown fields")
        period = item["period"]
        if type(period) is not int or not 1 <= period <= periods:
            raise AssetStoreError("A saved loan statement period must be within the loan periods")
        clean = {"period": period,
                 "interest": f"{_money(item['interest'], 'Statement interest'):.2f}",
                 "principal": f"{_money(item['principal'], 'Statement principal'):.2f}",
                 "payment": "", "closing_balance": "", "fees": "", "escrow": "",
                 "source": _optional_text(item["source"], "Statement source", 300)}
        if not clean["source"]:
            raise AssetStoreError("A saved loan statement row needs a source")
        for key, label in (("payment", "Statement payment"), ("closing_balance", "Statement closing balance"),
                           ("fees", "Statement fees"), ("escrow", "Statement escrow")):
            value = item.get(key, "")
            if value in (None, ""):
                continue
            clean[key] = f"{_money(value, label):.2f}"
        out.append(clean)
    return out


def _loan_import_splits(raw, periods):
    """Normalize saved approved import split records."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise AssetStoreError("Saved loan import splits must be a list")
    out = []
    allowed = {"period", "mode", "interest", "principal", "fees", "escrow", "source",
               "approved_by", "command_id"}
    for item in raw:
        if not isinstance(item, dict) or set(item) != allowed:
            raise AssetStoreError("A saved loan import split has missing or unknown fields")
        period = item["period"]
        if type(period) is not int or not 1 <= period <= periods:
            raise AssetStoreError("A saved loan import split period must be within the loan periods")
        if item["mode"] not in ("manual", "suggested", "automatic"):
            raise AssetStoreError("A saved loan import split mode is not valid")
        clean = {"period": period, "mode": item["mode"],
                 "source": _optional_text(item["source"], "Import split source", 300),
                 "approved_by": _optional_text(item["approved_by"], "Import split approver", 200),
                 "command_id": _optional_text(item["command_id"], "Import split command id", 100)}
        if not clean["source"] or not clean["command_id"]:
            raise AssetStoreError("A saved loan import split needs a source and command id")
        if item["mode"] != "manual" and not clean["approved_by"]:
            raise AssetStoreError("A saved suggested or automatic import split needs an approver")
        for key, label in (("interest", "Import interest"), ("principal", "Import principal"),
                           ("fees", "Import fees"), ("escrow", "Import escrow")):
            clean[key] = f"{_money(item[key], label):.2f}"
        out.append(clean)
    return out


def _loan_schedule(principal, rate, periods, extra, extra_period, mode="compound",
                   rate_changes=()):
    extras = {extra_period: extra} if extra > 0 else {}
    changes = {entry["period"]: Decimal(entry["annual_rate"]) / 100 for entry in rate_changes}
    if changes:
        if mode == "simple":
            return simple_interest_schedule(principal, rate / 100, periods, changes, extra=extras)
        return variable_rate_schedule(principal, rate / 100, periods, changes, extra=extras)
    if mode == "simple":
        return simple_interest_schedule(principal, rate / 100, periods, extra=extras)
    if extras:
        return schedule_with_extra(principal, rate / 100, periods, extras)
    return amortization_schedule(principal, rate / 100, periods)


def _statement_check(entry, rows):
    """Compare one saved statement row with the current schedule using the pure reconciler."""
    def optional(key):
        value = entry.get(key, "")
        return None if value in (None, "") else Decimal(value)
    result = reconcile_statement(
        rows, entry["period"], Decimal(entry["interest"]), Decimal(entry["principal"]),
        payment=optional("payment"), closing_balance=optional("closing_balance"),
        fees=optional("fees"), escrow=optional("escrow"))
    return {"period": result.period, "matched": result.matched,
            "differences": {key: f"{value:.2f}" for key, value in result.differences.items()}}


def _loan_record(raw):
    if not isinstance(raw, dict):
        raise AssetStoreError("saved loan record is not an object")
    required = ("loan_id", "name", "principal", "annual_rate", "periods", "start_date")
    if any(k not in raw for k in required):
        raise AssetStoreError("saved loan record is incomplete")
    loan_id = _id(raw["loan_id"], "Loan id")
    name = _text(raw["name"], "Loan name")
    principal = _money(raw["principal"], "Principal")
    if principal <= 0:
        raise AssetStoreError("Principal must be positive")
    rate = _rate(raw["annual_rate"], "Annual rate")
    periods = raw["periods"]
    if type(periods) is not int or periods < 1 or periods > 600:
        raise AssetStoreError("Periods must be a whole number from 1 to 600")
    start_date = _iso_date(raw["start_date"], "Start date", optional=True)
    interest_mode = raw.get("interest_mode", "compound") or "compound"
    if interest_mode not in ("compound", "simple"):
        raise AssetStoreError("Interest mode must be compound or simple")
    extra = _money(raw.get("extra_principal", "0") or "0", "Extra principal")
    extra_period = raw.get("extra_principal_period", 0) or 0
    if type(extra_period) is not int or extra_period < 0 or extra_period > periods:
        raise AssetStoreError("Extra principal period must be a whole number from 0 to the loan periods")
    if extra > 0 and extra_period == 0:
        raise AssetStoreError("An extra principal amount needs its period number")
    if extra == 0 and extra_period != 0:
        raise AssetStoreError("An extra principal period needs an extra principal amount")
    fees = _money(raw.get("fees_period", "0") or "0", "Periodic fees")
    escrow = _money(raw.get("escrow_period", "0") or "0", "Periodic escrow")
    rate_changes = _loan_rate_changes(raw.get("rate_changes", []), start_date, periods)
    statement_history = _loan_statement_history(raw.get("statement_history", []), periods)
    import_splits = _loan_import_splits(raw.get("import_splits", []), periods)
    try:
        _loan_schedule(principal, rate, periods, extra, extra_period, interest_mode, rate_changes)
    except LoanError as error:
        raise AssetStoreError(str(error)) from None
    accounts = {key: _optional_account(raw.get(key, ""), label) for key, label in (
        ("loan_account_id", "Loan liability account"),
        ("interest_account_id", "Interest expense account"),
        ("payment_account_id", "Payment account"),
        ("fee_account_id", "Fee expense account"),
        ("escrow_account_id", "Escrow asset account"))}
    posted_periods = _posted_list(raw.get("posted_periods", []), periods, "posted periods")
    assumptions = _loan_assumptions(raw.get("assumption_history", []))
    return {"loan_id": loan_id, "name": name, "principal": f"{principal:.2f}", "annual_rate": str(rate),
            "periods": periods, "start_date": start_date, "interest_mode": interest_mode,
            "extra_principal": f"{extra:.2f}", "extra_principal_period": extra_period,
            "fees_period": f"{fees:.2f}", "escrow_period": f"{escrow:.2f}",
            "loan_account_id": accounts["loan_account_id"],
            "interest_account_id": accounts["interest_account_id"],
            "payment_account_id": accounts["payment_account_id"],
            "fee_account_id": accounts["fee_account_id"],
            "escrow_account_id": accounts["escrow_account_id"],
            "posted_periods": posted_periods, "assumption_history": assumptions,
            "rate_changes": rate_changes, "statement_history": statement_history,
            "import_splits": import_splits}


_LOAN_EDITABLE = ("name", "principal", "annual_rate", "periods", "start_date", "loan_account_id",
                  "interest_account_id", "payment_account_id", "extra_principal",
                  "extra_principal_period", "fees_period", "escrow_period", "fee_account_id",
                  "escrow_account_id", "interest_mode", "rate_changes")


def update_loan(store, loan_id, fields):
    """Edit the saved inputs of one loan. Keeps the loan id and posted periods.
    Refuses when the loan has posted payments; saves nothing on refusal."""
    if not isinstance(fields, dict):
        raise AssetStoreError("loan fields must be a mapping")
    unknown = set(fields) - set(_LOAN_EDITABLE)
    if unknown:
        raise AssetStoreError(f"unknown loan field {sorted(unknown)[0]!r}. Nothing was saved.")

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist. Nothing was saved.")
        current = _loan_record(match)
        if current["posted_periods"]:
            raise AssetStoreError("This loan has posted payments and cannot be edited. Nothing was saved.")
        merged = dict(current)
        for key in _LOAN_EDITABLE:
            if key in fields:
                merged[key] = fields[key]
        updated = _loan_record(merged)
        replaced = [updated if (isinstance(i, dict) and i.get("loan_id") == loan_id) else i for i in items]
        return replaced, _loan_view(updated)

    return update_group(store, "loans", list, mutate)


def _loan_view(record):
    try:
        rows = _loan_schedule(Decimal(record["principal"]), Decimal(record["annual_rate"]),
                              record["periods"], Decimal(record["extra_principal"]),
                              record["extra_principal_period"], record.get("interest_mode", "compound"),
                              record.get("rate_changes", []))
    except LoanError as error:
        raise AssetStoreError(str(error)) from None
    total_interest = sum((r.interest for r in rows), Decimal("0"))
    view = dict(record)
    view.update({
        "monthly_payment": f"{rows[0].payment:.2f}",
        "total_interest": f"{total_interest:.2f}",
        "final_balance": f"{rows[-1].closing_balance:.2f}",
        "schedule": tuple({"period": r.period, "payment": f"{r.payment:.2f}", "interest": f"{r.interest:.2f}",
                           "principal": f"{r.principal:.2f}",
                           "extra_principal": f"{getattr(r, 'extra_principal', Decimal('0.00')):.2f}",
                           "closing_balance": f"{r.closing_balance:.2f}",
                           **({"rate": format(r.rate * 100, "f")} if hasattr(r, "rate") else {})}
                          for r in rows),
        "statement_checks": tuple(_statement_check(entry, rows)
                                  for entry in record.get("statement_history", [])),
    })
    return view


def list_loans(store):
    """All saved loans with monthly payment, total interest and amortization schedule."""
    raw = load_state(store).get("loans", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved loans group has an unexpected shape")
    seen = set()
    out = []
    for item in raw:
        record = _loan_record(item)
        if record["loan_id"] in seen:
            raise AssetStoreError(f"loan id {record['loan_id']!r} is saved twice")
        seen.add(record["loan_id"])
        out.append(_loan_view(record))
    return out


def add_loan(store, fields):
    """Validate and save one loan (name, principal, annual_rate, periods, start_date optional)."""
    if not isinstance(fields, dict):
        raise AssetStoreError("loan fields must be a mapping")
    record = _loan_record({
        "loan_id": fields.get("loan_id") or _new_id("loan"),
        "name": fields.get("name", ""),
        "principal": fields.get("principal", ""),
        "annual_rate": fields.get("annual_rate", ""),
        "periods": fields.get("periods", 0),
        "start_date": fields.get("start_date", ""),
        "extra_principal": fields.get("extra_principal", "0") or "0",
        "extra_principal_period": fields.get("extra_principal_period", 0) or 0,
        "fees_period": fields.get("fees_period", "0") or "0",
        "escrow_period": fields.get("escrow_period", "0") or "0",
        "loan_account_id": fields.get("loan_account_id", ""),
        "interest_account_id": fields.get("interest_account_id", ""),
        "payment_account_id": fields.get("payment_account_id", ""),
        "fee_account_id": fields.get("fee_account_id", ""),
        "escrow_account_id": fields.get("escrow_account_id", ""),
        "interest_mode": fields.get("interest_mode", "compound") or "compound",
        "rate_changes": fields.get("rate_changes", []) or [],
        "statement_history": fields.get("statement_history", []) or [],
        "posted_periods": [], "assumption_history": [], "import_splits": [],
    })

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        if any(isinstance(i, dict) and i.get("loan_id") == record["loan_id"] for i in items):
            raise AssetStoreError(f"loan id {record['loan_id']!r} already exists")
        return items + [record], _loan_view(record)

    return update_group(store, "loans", list, mutate)


def remove_loan(store, loan_id):
    """Remove one saved loan. Raises when it does not exist."""

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist")
        record = _loan_record(match)
        if record["posted_periods"]:
            raise AssetStoreError("This loan has posted payments and cannot be removed")
        return [i for i in items if i is not match], _loan_view(record)

    return update_group(store, "loans", list, mutate)


def record_loan_assumption(store, loan_id, effective_on, annual_rate, source):
    """Append one rate assumption to a saved loan, including after payments are posted.

    Existing history is never rewritten, and dates must be strictly increasing. The saved
    annual_rate drives the level schedule; the history keeps the dated basis for audit.
    """
    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist. Nothing was saved.")
        current = _loan_record(match)
        history = list(current.get("assumption_history", []))
        raw = dict(current)
        raw["assumption_history"] = history + [{"effective_on": effective_on,
                                                "annual_rate": annual_rate, "source": source}]
        updated = _loan_record(raw)
        replaced = [updated if (isinstance(i, dict) and i.get("loan_id") == loan_id) else i for i in items]
        return replaced, _loan_view(updated)

    return update_group(store, "loans", list, mutate)


def record_loan_rate_change(store, loan_id, effective_date, annual_rate, source):
    """Append one dated variable-rate change with a required source reference.

    The date must be a scheduled payment date for period 2 or later, after any earlier rate
    change and after every period already posted. The saved schedule and later postings use the
    new rate from its period onward; earlier schedule rows and posted periods are unchanged.
    """
    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist. Nothing was saved.")
        current = _loan_record(match)
        raw = dict(current)
        raw["rate_changes"] = list(current.get("rate_changes", [])) + [
            {"effective_date": effective_date, "annual_rate": annual_rate, "source": source}]
        updated = _loan_record(raw)
        new_entry = updated["rate_changes"][-1]
        if any(period >= new_entry["period"] for period in updated["posted_periods"]):
            raise AssetStoreError("A new rate change must take effect after all posted periods. "
                                  "Nothing was saved.")
        replaced = [updated if (isinstance(i, dict) and i.get("loan_id") == loan_id) else i for i in items]
        return replaced, _loan_view(updated)

    return update_group(store, "loans", list, mutate)


def record_loan_statement(store, loan_id, period, *, interest, principal, payment=None,
                          closing_balance=None, fees=None, escrow=None, source):
    """Append one imported lender-statement row with its source reference and compare it with
    the current schedule. Differences are saved with the row as reconciliation history, not
    hidden; the row is refused when it is malformed or its source is missing."""
    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist. Nothing was saved.")
        current = _loan_record(match)
        raw = dict(current)
        raw["statement_history"] = list(current.get("statement_history", [])) + [{
            "period": period, "interest": interest, "principal": principal,
            "payment": "" if payment is None else payment,
            "closing_balance": "" if closing_balance is None else closing_balance,
            "fees": "" if fees is None else fees,
            "escrow": "" if escrow is None else escrow, "source": source,
        }]
        updated = _loan_record(raw)
        view = _loan_view(updated)
        entry = updated["statement_history"][-1]
        check = view["statement_checks"][-1]
        replaced = [updated if (isinstance(i, dict) and i.get("loan_id") == loan_id) else i for i in items]
        return replaced, {"entry": dict(entry), "matched": check["matched"],
                          "differences": dict(check["differences"]), "view": view}

    return update_group(store, "loans", list, mutate)


# --- lender statement CSV import -------------------------------------------

_STATEMENT_ALIASES = {
    "period": "period", "payment_number": "period", "payment_no": "period", "number": "period",
    "interest": "interest", "interest_paid": "interest", "interest_amount": "interest",
    "principal": "principal", "principal_paid": "principal", "principal_amount": "principal",
    "payment": "payment", "total_payment": "payment", "amount": "payment",
    "closing_balance": "closing_balance", "balance": "closing_balance", "principal_balance": "closing_balance",
    "fees": "fees", "fee": "fees", "fees_paid": "fees",
    "escrow": "escrow", "escrow_paid": "escrow", "escrow_amount": "escrow",
    "source": "source",
}


def parse_loan_statement_csv(text, *, source="", column_map=None):
    """Pure lender statement CSV parser. Returns normalized statement rows in file order.

    column_map maps a semantic name (period, interest, principal, payment, closing_balance,
    fees, escrow, source) to the lender CSV header. Without a map, common header aliases are
    accepted. Every row gets a required source; malformed input raises AssetStoreError.
    """
    if not isinstance(text, str) or not text.strip():
        raise AssetStoreError("Statement CSV is empty")
    if column_map is not None and not isinstance(column_map, dict):
        raise AssetStoreError("column_map must be a mapping of semantic names to CSV headers")
    rows = [row for row in csv.reader(text.splitlines()) if any(cell.strip() for cell in row)]
    if len(rows) < 2:
        raise AssetStoreError("Statement CSV needs a header row and at least one data row")
    headers = [cell.strip() for cell in rows[0]]
    if any(not header for header in headers):
        raise AssetStoreError("Statement CSV has a blank column header")
    if len(set(headers)) != len(headers):
        raise AssetStoreError("Statement CSV has duplicate column headers")
    mapping = {}
    if column_map:
        for semantic, header in column_map.items():
            if semantic not in ("period", "interest", "principal", "payment", "closing_balance",
                                "fees", "escrow", "source"):
                raise AssetStoreError(f"unknown statement column mapping {semantic!r}")
            if header not in headers:
                raise AssetStoreError(f"column mapping header {header!r} is not in the CSV")
            mapping[semantic] = header
    else:
        for header in headers:
            key = header.strip().lower().replace(" ", "_").replace("-", "_")
            semantic = _STATEMENT_ALIASES.get(key)
            if semantic is not None and semantic not in mapping:
                mapping[semantic] = header
    for required in ("period", "interest", "principal"):
        if required not in mapping:
            raise AssetStoreError(f"Statement CSV needs a {required} column")
    fallback_source = source.strip() if isinstance(source, str) else ""
    out, seen = [], set()
    for line_number, row in enumerate(rows[1:], start=2):
        if len(row) != len(headers):
            raise AssetStoreError(f"Statement CSV line {line_number} does not match the header column count")
        values = dict(zip(headers, row))
        def cell(semantic):
            header = mapping.get(semantic)
            return "" if header is None else values[header].strip()
        period_text = cell("period")
        try:
            period = int(period_text)
        except ValueError:
            raise AssetStoreError(f"Statement CSV line {line_number} period must be a whole number") from None
        if period_text != str(period) or period < 1:
            raise AssetStoreError(f"Statement CSV line {line_number} period must be a positive whole number")
        if period in seen:
            raise AssetStoreError(f"Statement CSV has a duplicate period {period}")
        seen.add(period)
        row_source = cell("source") or fallback_source
        if not row_source:
            raise AssetStoreError(f"Statement CSV line {line_number} needs a source")
        clean = {"period": period,
                 "interest": f"{_money(cell('interest'), 'Statement interest'):.2f}",
                 "principal": f"{_money(cell('principal'), 'Statement principal'):.2f}",
                 "source": row_source}
        for semantic, label in (("payment", "Statement payment"),
                                ("closing_balance", "Statement closing balance"),
                                ("fees", "Statement fees"), ("escrow", "Statement escrow")):
            value = cell(semantic)
            if value:
                clean[semantic] = f"{_money(value, label):.2f}"
        out.append(clean)
    return out


def import_loan_statement_csv(store, loan_id, text, *, source="", column_map=None):
    """Parse and save all lender statement rows in one atomic change.
    Malformed rows or a missing source save nothing. Returns saved entries and checks."""
    parsed = parse_loan_statement_csv(text, source=source, column_map=column_map)

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError("saved loans group has an unexpected shape")
        match = next((i for i in items if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
        if match is None:
            raise AssetStoreError(f"loan {loan_id!r} does not exist")
        current = _loan_record(match)
        raw = dict(current)
        raw["statement_history"] = list(current.get("statement_history", [])) + parsed
        updated = _loan_record(raw)
        view = _loan_view(updated)
        checks = view["statement_checks"][-len(parsed):]
        replaced = [updated if (isinstance(i, dict) and i.get("loan_id") == loan_id) else i for i in items]
        return replaced, {"imported": len(parsed),
                          "entries": [dict(e) for e in updated["statement_history"][-len(parsed):]],
                          "checks": [{"matched": c["matched"], "differences": dict(c["differences"])}
                                     for c in checks],
                          "view": view}

    return update_group(store, "loans", list, mutate)


def post_loan_import_split(store, loan_id, period, *, mode, source, fees=Decimal("0"),
                           escrow=Decimal("0"), manual=None, approved=False, approved_by="",
                           service, actor="aera-loans"):
    """Post one loan payment using a manual, suggested or automatic import split plan.

    Principal always reduces the loan liability and is never expensed. Suggested and automatic
    plans need approved=True and a named approved_by before posting. A repeated call for the same
    saved import split returns already_posted and adds nothing.
    """
    if service is None:
        raise AssetStoreError("No ledger engine is available. Nothing was posted.")
    source_text = source.strip() if isinstance(source, str) else ""
    if not source_text:
        raise AssetStoreError("An import split needs a source")
    approver = approved_by.strip() if isinstance(approved_by, str) else ""
    try:
        fee_value = _money(fees, "Import fees")
        escrow_value = _money(escrow, "Import escrow")
    except AssetStoreError:
        raise
    raw = load_state(store).get("loans", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved loans group has an unexpected shape")
    match = next((i for i in raw if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
    if match is None:
        raise AssetStoreError(f"loan {loan_id!r} does not exist")
    record = _loan_record(match)
    view = _loan_view(record)
    if type(period) is not int or not 1 <= period <= record["periods"]:
        raise AssetStoreError(f"Period must be a whole number from 1 to {record['periods']}")
    stored = next((entry for entry in record.get("import_splits", []) if entry["period"] == period), None)
    if stored is not None and period in record["posted_periods"]:
        stored_total = sum((Decimal(stored[key]) for key in ("interest", "principal", "fees", "escrow")),
                           Decimal("0.00")).quantize(Decimal("0.01"))
        return {"posted": False, "already_posted": True, "period": period,
                "command_id": stored["command_id"], "total": stored_total, "plan": dict(stored)}
    if period in record["posted_periods"]:
        raise AssetStoreError(f"Period {period} is already posted")
    manual_values = None
    if manual is not None:
        if not isinstance(manual, (tuple, list)) or len(manual) != 4:
            raise AssetStoreError("Manual split needs (interest, principal, fees, escrow)")
        manual_values = tuple(_money(value, "Manual split amount") for value in manual)
    try:
        plan = plan_import_split(view["schedule"], period, fee_value, escrow_value, mode,
                                 manual=manual_values)
    except SplitPlanError as error:
        raise AssetStoreError(str(error)) from None
    if plan.expense_principal != 0:
        raise AssetStoreError("Principal cannot be expensed")
    if plan.needs_approval and not approved:
        raise AssetStoreError(f"{mode} import splits need approval before posting. Nothing was posted.")
    if plan.needs_approval and not approver:
        raise AssetStoreError(f"{mode} import splits need a named approver. Nothing was posted.")
    required = [("loan_account_id", "loan liability account"),
                ("interest_account_id", "interest expense account"),
                ("payment_account_id", "payment account")]
    if plan.fees > 0:
        required.append(("fee_account_id", "fee expense account"))
    if plan.escrow > 0:
        required.append(("escrow_account_id", "escrow asset account"))
    missing = [label for key, label in required if not record[key]]
    if missing:
        raise AssetStoreError("Set the " + " and ".join(missing) + " on this loan before posting. Nothing was posted.")
    if not record["start_date"]:
        raise AssetStoreError("Set the loan start date before posting payments. Nothing was posted.")
    splits = []
    if plan.principal > 0:
        splits.append((record["loan_account_id"], _amount_text(plan.principal)))
    if plan.interest > 0:
        splits.append((record["interest_account_id"], _amount_text(plan.interest)))
    if plan.fees > 0:
        splits.append((record["fee_account_id"], _amount_text(plan.fees)))
    if plan.escrow > 0:
        splits.append((record["escrow_account_id"], _amount_text(plan.escrow)))
    total = plan.interest + plan.principal + plan.fees + plan.escrow
    if total <= 0:
        raise AssetStoreError("Import split total must be positive")
    splits.append((record["payment_account_id"], "-" + _amount_text(total)))
    company_id, currency = _company_facts(store)
    command_id = str(uuid5(NAMESPACE_URL, f"aera-loans:{company_id}:{loan_id}:split:{period}"))
    posted_on = _add_months_iso(record["start_date"], period - 1)
    description = f"Loan import split: {record['name']} period {period}"
    try:
        _post_journal(service, store, command_id, company_id, currency, posted_on, description,
                      splits, actor)
    except (ValueError, PermissionError) as error:
        raise AssetStoreError(f"Posting refused: {error}. Nothing was posted.") from None
    entry = {"period": period, "mode": plan.mode, "interest": f"{plan.interest:.2f}",
             "principal": f"{plan.principal:.2f}", "fees": f"{plan.fees:.2f}",
             "escrow": f"{plan.escrow:.2f}", "source": source_text,
             "approved_by": approver, "command_id": command_id}
    updated = dict(record)
    updated["posted_periods"] = sorted(set(record["posted_periods"]) | {period})
    updated["import_splits"] = list(record.get("import_splits", [])) + [entry]
    updated = _loan_record(updated)
    _replace_record(store, "loans", "loan_id", updated, "loan", _loan_view)
    return {"posted": True, "already_posted": False, "period": period, "command_id": command_id,
            "total": total.quantize(Decimal("0.01")), "plan": entry}


# --- optional ledger posting -----------------------------------------------

def _company_facts(store):
    metadata = CompanyStore(store.path).read().metadata
    return metadata["company_id"], metadata.get("currency", "USD")


def _replace_record(store, group, id_key, record, label, view):
    """Save one already validated record in place and return its view."""
    record_id = record[id_key]

    def mutate(items):
        if not isinstance(items, list):
            raise AssetStoreError(f"saved {label}s group has an unexpected shape")
        replaced, found = [], False
        for item in items:
            if isinstance(item, dict) and item.get(id_key) == record_id:
                replaced.append(record)
                found = True
            else:
                replaced.append(item)
        if not found:
            raise AssetStoreError(f"{label} {record_id!r} does not exist")
        return replaced, view(record)

    return update_group(store, group, list, mutate)


def _post_journal(service, store, command_id, company_id, currency, posted_on, description, splits, actor):
    command = PostingCommand(command_id, company_id, posted_on, currency, description[:300],
                              tuple(SplitInput(account, text) for account, text in splits))
    post_and_record(service, store.path, command, actor=actor)


def _posting_result(posted, through, total, command_ids):
    return {"posted": posted, "already_posted": through, "total": total.quantize(Decimal("0.01")),
            "command_ids": list(command_ids)}


def post_loan_payments(store, loan_id, through_period, *, service, actor="aera-loans"):
    """Post the amortization rows of one loan up to through_period as balanced journals.
    Debit the loan liability account for principal, debit interest expense for interest, credit the
    payment account for the payment. Rows already posted are skipped; each posted period is saved
    on the loan at once. Returns {posted, already_posted, total, command_ids}."""
    raw = load_state(store).get("loans", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved loans group has an unexpected shape")
    match = next((i for i in raw if isinstance(i, dict) and i.get("loan_id") == loan_id), None)
    if match is None:
        raise AssetStoreError(f"loan {loan_id!r} does not exist")
    record = _loan_record(match)
    if type(through_period) is not int or through_period < 1 or through_period > record["periods"]:
        raise AssetStoreError(f"Through period must be a whole number from 1 to {record['periods']}")
    if service is None:
        raise AssetStoreError("No ledger engine is available. Nothing was posted.")
    required_accounts = [("loan_account_id", "loan liability account"),
                         ("interest_account_id", "interest expense account"),
                         ("payment_account_id", "payment account")]
    if Decimal(record["fees_period"]) > 0:
        required_accounts.append(("fee_account_id", "fee expense account"))
    if Decimal(record["escrow_period"]) > 0:
        required_accounts.append(("escrow_account_id", "escrow asset account"))
    missing = [label for key, label in required_accounts if not record[key]]
    if missing:
        raise AssetStoreError("Set the " + " and ".join(missing) + " on this loan before posting. Nothing was posted.")
    if not record["start_date"]:
        raise AssetStoreError("Set the loan start date before posting payments. Nothing was posted.")
    view = _loan_view(record)
    company_id, currency = _company_facts(store)
    posted = list(record["posted_periods"])
    count, already, total, command_ids = 0, 0, Decimal("0.00"), []
    for row in view["schedule"]:
        period = row["period"]
        if period > through_period:
            break
        if period in posted:
            already += 1
            continue
        payment, interest, principal = Decimal(row["payment"]), Decimal(row["interest"]), Decimal(row["principal"])
        extra = Decimal(row.get("extra_principal", "0.00"))
        fees = Decimal(record["fees_period"])
        escrow = Decimal(record["escrow_period"])
        cash = payment + extra + fees + escrow
        if cash <= 0:
            continue
        liability = principal + extra
        splits = []
        if liability > 0:
            splits.append((record["loan_account_id"], _amount_text(liability)))
        if interest > 0:
            splits.append((record["interest_account_id"], _amount_text(interest)))
        if fees > 0:
            splits.append((record["fee_account_id"], _amount_text(fees)))
        if escrow > 0:
            splits.append((record["escrow_account_id"], _amount_text(escrow)))
        splits.append((record["payment_account_id"], "-" + _amount_text(cash)))
        command_id = str(uuid5(NAMESPACE_URL, f"aera-loans:{company_id}:{loan_id}:{period}"))
        posted_on = _add_months_iso(record["start_date"], period - 1)
        description = f"Loan payment: {record['name']} period {period} of {record['periods']}"
        try:
            _post_journal(service, store, command_id, company_id, currency, posted_on, description, splits, actor)
        except (ValueError, PermissionError) as error:
            raise AssetStoreError(f"Posting refused: {error}. Earlier rows, if any, were kept.") from None
        posted.append(period)
        posted.sort()
        record["posted_periods"] = posted
        _replace_record(store, "loans", "loan_id", record, "loan", _loan_view)
        count += 1
        total += cash
        command_ids.append(command_id)
    return _posting_result(count, already, total, command_ids)


def post_depreciation(store, asset_id, through_year, *, service, actor="aera-assets"):
    """Post straight-line book depreciation years up to through_year as balanced journals.
    Debit the depreciation expense account, credit the accumulated depreciation account. Years
    already posted are skipped; each posted year is saved on the asset at once. Each journal is
    dated on the last day of its 12-month depreciation year. Returns {posted, already_posted,
    total, command_ids}."""
    raw = load_state(store).get("assets", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved assets group has an unexpected shape")
    match = next((i for i in raw if isinstance(i, dict) and i.get("asset_id") == asset_id), None)
    if match is None:
        raise AssetStoreError(f"asset {asset_id!r} does not exist")
    record = _asset_record(match)
    if record["disposed"]:
        raise AssetStoreError("This asset is disposed and cannot have depreciation posted. Nothing was posted.")
    if not record["depreciable"]:
        raise AssetStoreError("This asset is not depreciable. Nothing was posted.")
    years = record["useful_life_years"]
    if type(through_year) is not int or through_year < 1 or through_year > years:
        raise AssetStoreError(f"Through year must be a whole number from 1 to {years}")
    if service is None:
        raise AssetStoreError("No ledger engine is available. Nothing was posted.")
    missing = [label for key, label in (("expense_account_id", "depreciation expense account"),
                                        ("accumulated_account_id", "accumulated depreciation account"),
                                        ("asset_account_id", "asset cost account")) if not record[key]]
    if missing:
        raise AssetStoreError("Set the " + " and ".join(missing) + " on this asset before posting. Nothing was posted.")
    view = _asset_view(record)
    company_id, currency = _company_facts(store)
    posted = list(record["posted_years"])
    count, already, total, command_ids = 0, 0, Decimal("0.00"), []
    for row in view["schedule"]:
        year = row["year"]
        if year > through_year:
            break
        if year in posted:
            already += 1
            continue
        amount = Decimal(row["amount"])
        if amount <= 0:
            continue
        splits = [(record["expense_account_id"], _amount_text(amount)),
                  (record["accumulated_account_id"], "-" + _amount_text(amount))]
        command_id = str(uuid5(NAMESPACE_URL, f"aera-assets:{company_id}:{asset_id}:{year}"))
        posted_on = _depreciation_year_end(record["placed_in_service"], year)
        description = f"Depreciation: {record['description']} year {year} of {years}"
        try:
            _post_journal(service, store, command_id, company_id, currency, posted_on, description, splits, actor)
        except (ValueError, PermissionError) as error:
            raise AssetStoreError(f"Posting refused: {error}. Earlier rows, if any, were kept.") from None
        posted.append(year)
        posted.sort()
        record["posted_years"] = posted
        _replace_record(store, "assets", "asset_id", record, "asset", _asset_view)
        count += 1
        total += amount
        command_ids.append(command_id)
    return _posting_result(count, already, total, command_ids)


def post_disposal(store, asset_id, *, service, actor="aera-assets"):
    """Post the book disposal of one saved asset through the common posting boundary.

    Debits the proceeds account for proceeds, debits accumulated depreciation, credits the asset
    cost account for cost basis, and debits a loss or credits a gain on the disposal account.
    Requires disposed true and the proceeds, gain/loss and cost accounts (plus accumulated when
    it is not zero). A successful posting sets disposal_posted on the record, so a repeated call
    posts nothing; the command id is deterministic for retry safety.
    """
    raw = load_state(store).get("assets", [])
    if not isinstance(raw, list):
        raise AssetStoreError("saved assets group has an unexpected shape")
    match = next((i for i in raw if isinstance(i, dict) and i.get("asset_id") == asset_id), None)
    if match is None:
        raise AssetStoreError(f"asset {asset_id!r} does not exist")
    record = _asset_record(match)
    if not record["disposed"]:
        raise AssetStoreError("Record the asset disposal before posting it. Nothing was posted.")
    view = _asset_view(record)
    summary = disposal_summary(view)
    if record["disposal_posted"]:
        return {"posted": 0, "already_posted": 1, "total": Decimal("0.00"), "command_ids": [],
                "gain_loss": summary["gain_loss"], "cost_basis": Decimal(view["cost_basis"])}
    if service is None:
        raise AssetStoreError("No ledger engine is available. Nothing was posted.")
    required = [("asset_account_id", "asset cost account"),
                ("disposal_proceeds_account_id", "disposal proceeds account"),
                ("disposal_gain_loss_account_id", "disposal gain or loss account")]
    if summary["accumulated"] > 0:
        required.append(("accumulated_account_id", "accumulated depreciation account"))
    missing = [label for key, label in required if not record[key]]
    if missing:
        raise AssetStoreError("Set the " + " and ".join(missing) +
                              " on this asset before posting the disposal. Nothing was posted.")
    proceeds, accumulated, gain_loss = summary["proceeds"], summary["accumulated"], summary["gain_loss"]
    cost_basis = Decimal(view["cost_basis"]).quantize(Decimal("0.01"))
    splits = []
    if proceeds > 0:
        splits.append((record["disposal_proceeds_account_id"], _amount_text(proceeds)))
    if accumulated > 0:
        splits.append((record["accumulated_account_id"], _amount_text(accumulated)))
    if cost_basis > 0:
        splits.append((record["asset_account_id"], "-" + _amount_text(cost_basis)))
    if gain_loss > 0:
        splits.append((record["disposal_gain_loss_account_id"], "-" + _amount_text(gain_loss)))
    elif gain_loss < 0:
        splits.append((record["disposal_gain_loss_account_id"], _amount_text(-gain_loss)))
    if not splits:
        raise AssetStoreError("The disposal has no amounts to post. Nothing was posted.")
    if sum((Decimal(value) for _account, value in splits), Decimal("0.00")) != 0:
        raise AssetStoreError("The disposal journal does not balance. Nothing was posted.")
    company_id, currency = _company_facts(store)
    command_id = str(uuid5(NAMESPACE_URL,
                           f"aera-assets-disposal:{company_id}:{asset_id}:{record['disposal_date']}"))
    description = f"Disposal: {record['description']}"
    try:
        _post_journal(service, store, command_id, company_id, currency, record["disposal_date"],
                      description, splits, actor)
    except (ValueError, PermissionError) as error:
        raise AssetStoreError(f"Posting refused: {error}. Nothing was posted.") from None
    record["disposal_posted"] = True
    _replace_record(store, "assets", "asset_id", record, "asset", _asset_view)
    return {"posted": 1, "already_posted": 0, "total": proceeds.quantize(Decimal("0.01")),
            "command_ids": [command_id], "gain_loss": gain_loss, "cost_basis": cost_basis}
