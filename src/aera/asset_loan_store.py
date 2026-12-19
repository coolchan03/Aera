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
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from aera.assets import Asset, AssetError, Improvement, add_improvement
from aera.company_records import load_state, update_group
from aera.depreciation import DepreciationError, dispose_asset, straight_line_schedule
from aera.loans import LoanError, amortization_schedule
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
        ("expense_account_id", "Depreciation expense account"))}
    posted_years = _posted_list(raw.get("posted_years", []), years, "posted years")
    if not asset.depreciable and posted_years:
        raise AssetStoreError("A non-depreciable asset cannot have posted depreciation years")
    disposed = raw.get("disposed", False)
    if type(disposed) is not bool:
        raise AssetStoreError("Disposed must be true or false")
    disposal_date = _iso_date(raw.get("disposal_date", "") or "", "Disposal date", optional=True)
    disposal_proceeds = _money(raw.get("disposal_proceeds", "0") or "0", "Disposal proceeds")
    disposal_note = _optional_text(raw.get("disposal_note", ""), "Disposal note", 300)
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
            "expense_account_id": accounts["expense_account_id"], "posted_years": posted_years,
            "disposed": disposed, "disposal_date": disposal_date,
            "disposal_proceeds": f"{disposal_proceeds:.2f}", "disposal_note": disposal_note}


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
    business_basis = cost_basis * Decimal(record["business_use_pct"]) / 100
    schedule = ()
    if record["depreciable"]:
        try:
            rows = straight_line_schedule(cost_basis, Decimal(record["salvage"]), record["useful_life_years"])
        except DepreciationError as error:
            raise AssetStoreError(str(error)) from None
        schedule = tuple({"year": r.year, "amount": f"{r.amount:.2f}", "accumulated": f"{r.accumulated:.2f}",
                          "net_book_value": f"{r.net_book_value:.2f}"} for r in rows)
    view = dict(record)
    view.update({"cost_basis": f"{cost_basis:.2f}", "business_basis": f"{business_basis:.2f}",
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
                   "improvements", "asset_account_id", "accumulated_account_id", "expense_account_id")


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
                    "disposal_note": clean_note})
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
        return [i for i in items if i is not match], _asset_view(record)

    return update_group(store, "assets", list, mutate)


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
    try:
        amortization_schedule(principal, rate / 100, periods)  # saved as percent, loans takes a fraction
    except LoanError as error:
        raise AssetStoreError(str(error)) from None
    accounts = {key: _optional_account(raw.get(key, ""), label) for key, label in (
        ("loan_account_id", "Loan liability account"),
        ("interest_account_id", "Interest expense account"),
        ("payment_account_id", "Payment account"))}
    posted_periods = _posted_list(raw.get("posted_periods", []), periods, "posted periods")
    return {"loan_id": loan_id, "name": name, "principal": f"{principal:.2f}", "annual_rate": str(rate),
            "periods": periods, "start_date": start_date,
            "loan_account_id": accounts["loan_account_id"],
            "interest_account_id": accounts["interest_account_id"],
            "payment_account_id": accounts["payment_account_id"], "posted_periods": posted_periods}


_LOAN_EDITABLE = ("name", "principal", "annual_rate", "periods", "start_date", "loan_account_id",
                  "interest_account_id", "payment_account_id")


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
        rows = amortization_schedule(Decimal(record["principal"]), Decimal(record["annual_rate"]) / 100,
                                     record["periods"])
    except LoanError as error:
        raise AssetStoreError(str(error)) from None
    total_interest = sum((r.interest for r in rows), Decimal("0"))
    view = dict(record)
    view.update({
        "monthly_payment": f"{rows[0].payment:.2f}",
        "total_interest": f"{total_interest:.2f}",
        "final_balance": f"{rows[-1].closing_balance:.2f}",
        "schedule": tuple({"period": r.period, "payment": f"{r.payment:.2f}", "interest": f"{r.interest:.2f}",
                           "principal": f"{r.principal:.2f}", "closing_balance": f"{r.closing_balance:.2f}"}
                          for r in rows),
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
        "loan_account_id": fields.get("loan_account_id", ""),
        "interest_account_id": fields.get("interest_account_id", ""),
        "payment_account_id": fields.get("payment_account_id", ""),
        "posted_periods": [],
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
    missing = [label for key, label in (("loan_account_id", "loan liability account"),
                                        ("interest_account_id", "interest expense account"),
                                        ("payment_account_id", "payment account")) if not record[key]]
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
        if payment <= 0:
            continue
        splits = [(record["loan_account_id"], _amount_text(principal))]
        if interest > 0:
            splits.append((record["interest_account_id"], _amount_text(interest)))
        splits.append((record["payment_account_id"], "-" + _amount_text(payment)))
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
        total += payment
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
