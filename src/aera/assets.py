"""Fixed asset register: cost, book depreciation and market values.

This module never posts to the ledger. It computes figures and proposals
(depreciation for a period, a land and building split, market values) that a
person reviews and then posts, if they choose, through the normal journal
boundary. GnuCash stays the ledger; these records are supporting detail for
the fixed asset accounts (1510-1590), not a second ledger.

Money is exact decimal text held as Fractions. Floats and booleans are
refused. Depreciation is calculated exactly and rounded to cents (half up)
only for presentation; the rounded monthly amounts of a schedule always add
up to its rounded total, with any difference in the final month.

Land is never depreciated, and securities (stocks and funds) are carried at
market value instead of being depreciated. Tax depreciation is not computed
here: it follows rules (such as MACRS tables and elections) this module does
not implement, so the user enters each asset's tax schedule and reports say
which assets are missing one rather than inventing a figure.
"""
from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction
import re
from types import MappingProxyType
from typing import Callable
from uuid import uuid4

from .inventory import decimal_text, round_cents
from .ledger import money, parse_money
from .storage import RECORD_ID

KINDS = ("land", "building", "land_improvement", "vehicle", "equipment", "furniture",
         "software", "intangible", "security", "other")
NOT_DEPRECIATED = frozenset({"land", "security"})
REAL_PROPERTY = frozenset({"land", "building", "land_improvement"})
METHODS = ("straight_line",)
CONVENTIONS = ("full_month", "mid_month")

# Common recovery periods, offered as defaults only. The user chooses the life.
NONRESIDENTIAL_MONTHS = 468   # 39 years
RESIDENTIAL_RENTAL_MONTHS = 330   # 27.5 years
MAX_LIFE_MONTHS = 1200

VALUATION_SOURCES = ("manual", "stock_quote", "tax_roll", "vehicle_listing", "appraisal",
                     "ai_research")
VALUATION_STATUSES = ("proposed", "accepted")

ASSET_RECORD = "fixed_asset"
GROUP_RECORD = "real_property_group"
TAX_SCHEDULE_RECORD = "asset_tax_schedule"
VALUATION_HISTORY = "asset_valuation"

POSTING_NOTE = "Not posted. Review these figures and post through the journal."

_REAL_PROPERTY_WORDS = re.compile(
    r"\b(house|home|building|propert(?:y|ies)|lot|rental|warehouse|office)s?\b", re.IGNORECASE)


# ----- exact values ----------------------------------------------------------
def _cents(raw, label):
    """Exact whole-cent amount. Floats, booleans and fractions of a cent are refused."""
    try:
        value = parse_money(raw)
    except ValueError as error:
        raise ValueError(f"{label} must be an exact decimal string such as \"1250.00\", "
                         "not a floating-point number.") from error
    if (value * 100).denominator != 1:
        raise ValueError(f"{label} must be a whole number of cents, such as \"1250.00\".")
    return value


def _decimal(raw, label):
    """Exact terminating decimal (prices and share counts may have more places)."""
    try:
        value = parse_money(raw)
        decimal_text(value)
    except ValueError as error:
        raise ValueError(f"{label} must be an exact decimal string such as \"12.345\", "
                         "not a floating-point number.") from error
    return value


def _date(value, label, *, optional=False):
    if value is None and optional:
        return
    if type(value) is not date:
        raise ValueError(f"{label} must be a calendar date.")


def _parse_date(raw, label, *, optional=False):
    if raw is None and optional:
        return None
    if not isinstance(raw, str):
        raise ValueError(f"{label} must be YYYY-MM-DD text.")
    try:
        return date.fromisoformat(raw)
    except ValueError as error:
        raise ValueError(f"{label} must be YYYY-MM-DD text.") from error


def _text(value, label, *, required=False):
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text.")
    if required and not value.strip():
        raise ValueError(f"{label} must be non-empty text.")


def _record_id(value, label, *, optional=False):
    if optional and value == "":
        return
    if not isinstance(value, str) or not RECORD_ID.fullmatch(value):
        raise ValueError(f"{label} must be 1 to 128 letters, digits, dots, dashes or colons, "
                         "starting with a letter or digit.")


def _month_end(year, month):
    return date(year, month, monthrange(year, month)[1])


def _next_month(year, month):
    return (year + 1, 1) if month == 12 else (year, month + 1)


# ----- records ---------------------------------------------------------------
@dataclass(frozen=True)
class Asset:
    """One fixed asset. ``cost`` and ``salvage`` are exact whole-cent amounts."""
    asset_id: str
    name: str
    kind: str
    acquired_on: date
    cost: Fraction
    account_id: str = ""
    group_id: str = ""
    placed_in_service: date | None = None
    useful_life_months: int | None = None
    salvage: Fraction = Fraction(0)
    method: str = "straight_line"
    disposed_on: date | None = None
    notes: str = ""
    symbol: str = ""   # ticker for a security, used by quote_securities

    def __post_init__(self):
        _record_id(self.asset_id, "Asset id")
        _text(self.name, "Asset name", required=True)
        if self.kind not in KINDS:
            raise ValueError("Asset kind must be one of: " + ", ".join(KINDS) + ".")
        _date(self.acquired_on, "Acquisition date")
        cost = _cents(self.cost, "Cost")
        if cost < 0:
            raise ValueError("Cost cannot be negative.")
        object.__setattr__(self, "cost", cost)
        _text(self.account_id, "Account id")
        _record_id(self.group_id, "Group id", optional=True)
        _date(self.placed_in_service, "Placed-in-service date", optional=True)
        if self.placed_in_service is not None and self.placed_in_service < self.acquired_on:
            raise ValueError("An asset cannot be placed in service before it was acquired.")
        life = self.useful_life_months
        if life is not None:
            if self.kind == "land":
                raise ValueError("Land is never depreciated, so it cannot have a useful life. "
                                 "Record the building or improvements as a separate asset in "
                                 "the same group and give that asset the useful life.")
            if self.kind == "security":
                raise ValueError("Stocks and funds are not depreciated, so they cannot have a "
                                 "useful life. Track their market value instead.")
            if type(life) is not int or not 1 <= life <= MAX_LIFE_MONTHS:
                raise ValueError(f"Useful life must be a whole number of months from 1 to "
                                 f"{MAX_LIFE_MONTHS}.")
        salvage = _cents(self.salvage, "Salvage value")
        if salvage < 0:
            raise ValueError("Salvage value cannot be negative.")
        if salvage > cost:
            raise ValueError("Salvage value cannot be more than the cost.")
        if salvage and self.kind in NOT_DEPRECIATED:
            raise ValueError("Salvage value only applies to depreciated assets; land and "
                             "securities are not depreciated.")
        object.__setattr__(self, "salvage", salvage)
        if self.method not in METHODS:
            raise ValueError("Only straight-line depreciation is supported.")
        _date(self.disposed_on, "Disposal date", optional=True)
        if self.disposed_on is not None:
            if self.disposed_on < self.acquired_on:
                raise ValueError("An asset cannot be disposed of before it was acquired.")
            if self.placed_in_service is not None and self.disposed_on < self.placed_in_service:
                raise ValueError("An asset cannot be disposed of before it was placed in service.")
        _text(self.notes, "Notes")
        _text(self.symbol, "Symbol")

    @property
    def depreciable(self):
        """True for kinds that are depreciated (everything but land and securities)."""
        return self.kind not in NOT_DEPRECIATED

    def as_dict(self):
        return {"asset_id": self.asset_id, "name": self.name, "kind": self.kind,
                "acquired_on": self.acquired_on.isoformat(), "cost": money(self.cost),
                "account_id": self.account_id, "group_id": self.group_id,
                "placed_in_service": (self.placed_in_service.isoformat()
                                      if self.placed_in_service else None),
                "useful_life_months": self.useful_life_months, "salvage": money(self.salvage),
                "method": self.method,
                "disposed_on": self.disposed_on.isoformat() if self.disposed_on else None,
                "notes": self.notes, "symbol": self.symbol}


def asset_from_dict(record):
    """Build an Asset from a stored JSON record (dates as YYYY-MM-DD)."""
    if not isinstance(record, dict):
        raise ValueError("A fixed asset record must be an object.")
    return Asset(record.get("asset_id"), record.get("name"), record.get("kind"),
                 _parse_date(record.get("acquired_on"), "Acquisition date"), record.get("cost"),
                 account_id=record.get("account_id", ""), group_id=record.get("group_id", ""),
                 placed_in_service=_parse_date(record.get("placed_in_service"),
                                               "Placed-in-service date", optional=True),
                 useful_life_months=record.get("useful_life_months"),
                 salvage=record.get("salvage", "0"), method=record.get("method", "straight_line"),
                 disposed_on=_parse_date(record.get("disposed_on"), "Disposal date", optional=True),
                 notes=record.get("notes", ""), symbol=record.get("symbol", ""))


@dataclass(frozen=True)
class RealPropertyGroup:
    """Keeps land and the buildings on it together while they are separate assets."""
    group_id: str
    name: str
    address: str = ""
    parcel_id: str = ""

    def __post_init__(self):
        _record_id(self.group_id, "Group id")
        _text(self.name, "Group name", required=True)
        _text(self.address, "Address")
        _text(self.parcel_id, "Parcel id")

    def as_dict(self):
        return {"group_id": self.group_id, "name": self.name, "address": self.address,
                "parcel_id": self.parcel_id}


def group_from_dict(record):
    if not isinstance(record, dict):
        raise ValueError("A real property group record must be an object.")
    return RealPropertyGroup(record.get("group_id"), record.get("name"),
                             record.get("address", ""), record.get("parcel_id", ""))


# ----- land and building -------------------------------------------------------
def _share(raw, label):
    value = _decimal(raw, label)
    if not 0 <= value <= 1:
        raise ValueError(f"{label} must be between 0 and 1, such as \"0.25\" for 25%.")
    return value


def split_real_property(group_id, name, total_cost, land_share=None, *, acquired_on,
                        tax_roll_land=None, tax_roll_improvements=None, land_cost=None,
                        useful_life_months=NONRESIDENTIAL_MONTHS, placed_in_service=None,
                        land_asset_id=None, building_asset_id=None, land_account_id="",
                        building_account_id="", salvage=Fraction(0)):
    """Split one purchase price into a land asset and a building asset.

    The land portion comes from the user, either as ``land_share`` (a ratio
    such as "0.25") or ``land_cost`` (an amount), or is proposed from the
    property tax roll as land / (land + improvements). The land cost is
    rounded down to the cent so the two costs add to exactly ``total_cost``
    with any rounding cent on the building. The default useful life is 468
    months (39 years, nonresidential real property); a residential rental is
    usually 330 months (27.5 years). Returns ``(land, building)``; both share
    ``group_id``. Nothing is saved or posted.
    """
    _record_id(group_id, "Group id")
    _text(name, "Property name", required=True)
    total = _cents(total_cost, "Total cost")
    if total <= 0:
        raise ValueError("Total cost must be greater than zero.")
    given = [land_share is not None, land_cost is not None,
             tax_roll_land is not None or tax_roll_improvements is not None]
    if sum(given) > 1:
        raise ValueError("Give only one of: a land share, a land cost, or the tax roll's land "
                         "and improvement values.")
    if not any(given):
        raise ValueError("Split the land from the building before recording this property: "
                         "land is not depreciable, so it must be a separate asset. Give the "
                         "land share or land cost, or the land and improvement values from "
                         "the property tax roll so a split can be proposed.")
    if land_cost is not None:
        land = _cents(land_cost, "Land cost")
        if not 0 <= land <= total:
            raise ValueError("Land cost must be between zero and the total cost.")
        basis = f"Land cost {money(land)} entered by the user."
    elif land_share is not None:
        share = _share(land_share, "Land share")
        land = Fraction(int(total * share * 100), 100)
        basis = f"Land share {decimal_text(share)} entered by the user."
    else:
        if tax_roll_land is None or tax_roll_improvements is None:
            raise ValueError("Give both the tax roll's land value and its improvement value.")
        roll_land = _cents(tax_roll_land, "Tax roll land value")
        roll_improvements = _cents(tax_roll_improvements, "Tax roll improvement value")
        if roll_land < 0 or roll_improvements < 0 or roll_land + roll_improvements <= 0:
            raise ValueError("Tax roll values cannot be negative and must not both be zero.")
        share = roll_land / (roll_land + roll_improvements)
        land = Fraction(int(total * share * 100), 100)
        basis = (f"Land share proposed from the tax roll: land {money(roll_land)} / "
                 f"(land {money(roll_land)} + improvements {money(roll_improvements)}). "
                 "Review before saving.")
    building = total - land
    land_asset = Asset(land_asset_id or f"{group_id}-land", f"{name} - land", "land",
                       acquired_on, land, account_id=land_account_id, group_id=group_id,
                       placed_in_service=placed_in_service, notes=basis)
    building_asset = Asset(building_asset_id or f"{group_id}-building", f"{name} - building",
                           "building", acquired_on, building, account_id=building_account_id,
                           group_id=group_id, placed_in_service=placed_in_service,
                           useful_life_months=useful_life_months, salvage=salvage, notes=basis)
    return land_asset, building_asset


def needs_land_split(assets):
    """Prompts for property that may still hold land inside a depreciable cost.

    A building with no land asset in its group is flagged, and so is an asset
    of kind "building" or "other" whose name suggests real property. Returns
    a list of ``{"asset_id", "name", "message"}``; empty means nothing to do.
    """
    assets = list(assets)
    land_groups = {a.group_id for a in assets if a.kind == "land" and a.group_id}
    prompts = []
    for asset in assets:
        if asset.kind not in ("building", "other"):
            continue
        has_land = bool(asset.group_id) and asset.group_id in land_groups
        if has_land:
            continue
        if asset.kind == "building" or _REAL_PROPERTY_WORDS.search(asset.name):
            prompts.append({"asset_id": asset.asset_id, "name": asset.name, "message": (
                f"\"{asset.name}\" looks like real property with no land recorded beside it. "
                "Separate the land from the building, since land is not depreciable, and keep "
                "both in the same property group so they stay together.")})
    return prompts


# ----- book depreciation ---------------------------------------------------------
@dataclass(frozen=True)
class DepreciationRow:
    """One month. ``exact`` is the true amount; ``amount`` is it in cents."""
    period_end: date
    exact: Fraction
    amount: Fraction
    accumulated: Fraction
    book_value: Fraction

    def as_dict(self):
        return {"period_end": self.period_end.isoformat(), "amount": money(self.amount),
                "accumulated": money(self.accumulated), "book_value": money(self.book_value)}


@dataclass(frozen=True)
class DepreciationSchedule:
    asset_id: str
    convention: str
    monthly: Fraction
    rows: tuple

    @property
    def total(self):
        """Total in cents: the sum of the rows' rounded amounts."""
        return sum((row.amount for row in self.rows), Fraction(0))

    @property
    def exact_total(self):
        return sum((row.exact for row in self.rows), Fraction(0))

    def as_dict(self):
        return {"asset_id": self.asset_id, "convention": self.convention,
                "monthly": money(round_cents(self.monthly)), "total": money(self.total),
                "rows": [row.as_dict() for row in self.rows], "posting": POSTING_NOTE}


def _check_convention(convention):
    if convention not in CONVENTIONS:
        raise ValueError("Convention must be full_month or mid_month.")


def _missing_for_depreciation(asset):
    if asset.useful_life_months is None:
        return f"\"{asset.name}\" has no useful life, so it cannot be depreciated yet."
    if asset.placed_in_service is None:
        return (f"\"{asset.name}\" has no placed-in-service date; depreciation starts when an "
                "asset is placed in service.")
    return None


def _months(asset, convention):
    """(year, month, fraction of a month) for the asset's whole depreciable life."""
    start = asset.placed_in_service
    life = asset.useful_life_months
    if convention == "full_month":
        fractions = [Fraction(1)] * life
    else:
        fractions = [Fraction(1, 2)] + [Fraction(1)] * (life - 1) + [Fraction(1, 2)]
    year, month = start.year, start.month
    months = []
    for fraction in fractions:
        months.append((year, month, fraction))
        year, month = _next_month(year, month)
    disposed = asset.disposed_on
    if disposed is None:
        return months
    cut = (disposed.year, disposed.month)
    kept = [entry for entry in months if entry[:2] < cut]
    # Mid-month: half a month in the month of disposal, unless the asset was
    # also placed in service that month (in at mid-month, out at mid-month).
    if convention == "mid_month" and cut != (start.year, start.month):
        for entry in months:
            if entry[:2] == cut:
                kept.append((entry[0], entry[1], min(entry[2], Fraction(1, 2))))
    return kept


def _rounded(exacts):
    """Cents per month that add to the rounded total, the difference in the last month."""
    if not exacts:
        return []
    total = round_cents(sum(exacts, Fraction(0)))
    amounts = [round_cents(value) for value in exacts]
    amounts[-1] = total - sum(amounts[:-1], Fraction(0))
    if amounts[-1] >= 0:
        return amounts
    # Only for tiny amounts (under a cent a month) can rounding every month up
    # overshoot the total; round the running total instead so no month is negative.
    result, running, posted = [], Fraction(0), Fraction(0)
    for value in exacts:
        running += value
        result.append(round_cents(running) - posted)
        posted += result[-1]
    return result


def _full_schedule(asset, convention):
    monthly = (asset.cost - asset.salvage) / asset.useful_life_months
    months = _months(asset, convention)
    exacts = [fraction * monthly for _, _, fraction in months]
    rows, accumulated = [], Fraction(0)
    for (year, month, _), exact, amount in zip(months, exacts, _rounded(exacts)):
        accumulated += amount
        rows.append(DepreciationRow(_month_end(year, month), exact, amount, accumulated,
                                    asset.cost - accumulated))
    return monthly, rows


def depreciation_schedule(asset, through, convention="full_month"):
    """Straight-line monthly book depreciation through a date.

    ``full_month`` (the default) takes a full month in the month the asset is
    placed in service and none in the month it is disposed of. ``mid_month``
    takes half a month in each of those months, so the life ends with a final
    half month. A month counts once its last day is on or before ``through``.
    Book value never goes below salvage, and depreciation stops at disposal.
    """
    if not isinstance(asset, Asset):
        raise ValueError("A fixed asset is required.")
    _date(through, "Through date")
    _check_convention(convention)
    if asset.kind == "land":
        raise ValueError("Land is never depreciated.")
    if asset.kind == "security":
        raise ValueError("Stocks and funds are not depreciated; track their market value.")
    missing = _missing_for_depreciation(asset)
    if missing:
        raise ValueError(missing)
    monthly, rows = _full_schedule(asset, convention)
    return DepreciationSchedule(asset.asset_id, convention, monthly,
                                tuple(row for row in rows if row.period_end <= through))


@dataclass(frozen=True)
class PeriodDepreciation:
    """Book depreciation for a period, per asset and in total (in cents)."""
    start: date
    end: date
    convention: str
    per_asset: dict
    exact: dict
    missing: list
    not_depreciated: list

    @property
    def total(self):
        return sum(self.per_asset.values(), Fraction(0))

    def as_dict(self):
        return {"period": {"start": self.start.isoformat(), "end": self.end.isoformat()},
                "convention": self.convention, "total": money(self.total),
                "per_asset": {key: money(value) for key, value in self.per_asset.items()},
                "missing": list(self.missing), "not_depreciated": list(self.not_depreciated),
                "posting": POSTING_NOTE}


def depreciation_for_period(assets, start, end, convention="full_month"):
    """Depreciation for months whose last day falls from ``start`` to ``end``.

    Land and securities are listed under ``not_depreciated``. An asset that
    lacks a useful life or a placed-in-service date is listed under
    ``missing`` with what to fill in, never guessed.
    """
    _date(start, "Start")
    _date(end, "End")
    if end < start:
        raise ValueError("End date must be on or after the start date.")
    _check_convention(convention)
    per_asset, exact, missing, skipped, seen = {}, {}, [], [], set()
    for asset in assets:
        if asset.asset_id in seen:
            raise ValueError(f"Asset {asset.asset_id} is listed more than once.")
        seen.add(asset.asset_id)
        if not asset.depreciable:
            skipped.append(asset.asset_id)
            continue
        problem = _missing_for_depreciation(asset)
        if problem:
            missing.append({"asset_id": asset.asset_id, "message": problem})
            continue
        _, rows = _full_schedule(asset, convention)
        inside = [row for row in rows if start <= row.period_end <= end]
        per_asset[asset.asset_id] = sum((row.amount for row in inside), Fraction(0))
        exact[asset.asset_id] = sum((row.exact for row in inside), Fraction(0))
    return PeriodDepreciation(start, end, convention, per_asset, exact, missing, skipped)


# ----- tax depreciation (entered, not computed) ------------------------------------
@dataclass(frozen=True)
class TaxSchedule:
    """Tax depreciation by year, as entered by the user or their tax preparer."""
    asset_id: str
    amounts: dict

    def __post_init__(self):
        _record_id(self.asset_id, "Asset id")
        if not isinstance(self.amounts, dict):
            raise ValueError("Tax amounts must map years to amounts.")
        clean = {}
        for year, amount in self.amounts.items():
            if type(year) is not int or not 1900 <= year <= 9999:
                raise ValueError("Each tax year must be a four-digit whole number.")
            value = _cents(amount, f"Tax depreciation for {year}")
            if value < 0:
                raise ValueError(f"Tax depreciation for {year} cannot be negative.")
            clean[year] = value
        object.__setattr__(self, "amounts", MappingProxyType(dict(sorted(clean.items()))))

    def as_dict(self):
        return {"asset_id": self.asset_id,
                "amounts": {str(year): money(value) for year, value in self.amounts.items()}}


def tax_schedule_from_dict(record):
    if not isinstance(record, dict) or not isinstance(record.get("amounts"), dict):
        raise ValueError("A tax schedule record must be an object with amounts by year.")
    amounts = {}
    for year, value in record["amounts"].items():
        if not isinstance(year, str) or not year.isdigit():
            raise ValueError("Each tax year must be a four-digit whole number.")
        amounts[int(year)] = value
    return TaxSchedule(record.get("asset_id"), amounts)


@dataclass(frozen=True)
class TaxDepreciation:
    year: int
    per_asset: dict
    missing: list

    @property
    def total(self):
        return sum(self.per_asset.values(), Fraction(0))

    @property
    def complete(self):
        return not self.missing

    def as_dict(self):
        return {"year": self.year, "total": money(self.total),
                "per_asset": {key: money(value) for key, value in self.per_asset.items()},
                "missing": list(self.missing), "complete": self.complete}


def _in_service_during(asset, year):
    began = asset.placed_in_service or asset.acquired_on
    return began.year <= year and (asset.disposed_on is None or asset.disposed_on.year >= year)


def tax_depreciation_for_year(schedules, year, assets):
    """Entered tax depreciation for a year, and the asset ids missing a figure.

    An asset needs a figure when it is depreciable and held in service during
    the year. A schedule without that year counts as missing, not as zero:
    enter "0.00" for a year with no deduction.
    """
    if type(year) is not int:
        raise ValueError("Year must be a whole number.")
    by_asset = {}
    for schedule in schedules:
        if schedule.asset_id in by_asset:
            raise ValueError(f"Asset {schedule.asset_id} has more than one tax schedule.")
        by_asset[schedule.asset_id] = schedule
    per_asset, missing = {}, []
    for asset in assets:
        if not asset.depreciable or not _in_service_during(asset, year):
            continue
        schedule = by_asset.get(asset.asset_id)
        if schedule is None or year not in schedule.amounts:
            missing.append(asset.asset_id)
        else:
            per_asset[asset.asset_id] = schedule.amounts[year]
    return TaxDepreciation(year, per_asset, missing)


# ----- market values -------------------------------------------------------------
@dataclass(frozen=True)
class Valuation:
    """A market value on a date. Only accepted values count.

    ``status`` defaults to "accepted", except that an ``ai_research`` value
    starts as "proposed" and counts only once a named person accepts it.
    """
    asset_id: str
    as_of: date
    value: Fraction
    source: str
    source_detail: str = ""
    status: str | None = None
    valuation_id: str = ""
    accepted_by: str = ""

    def __post_init__(self):
        _record_id(self.asset_id, "Asset id")
        _date(self.as_of, "Valuation date")
        value = _decimal(self.value, "Market value")
        if value < 0:
            raise ValueError("Market value cannot be negative.")
        object.__setattr__(self, "value", value)
        if self.source not in VALUATION_SOURCES:
            raise ValueError("Valuation source must be one of: " + ", ".join(VALUATION_SOURCES) + ".")
        _text(self.source_detail, "Source detail")
        status = self.status
        if status is None:
            status = "proposed" if self.source == "ai_research" else "accepted"
        if status not in VALUATION_STATUSES:
            raise ValueError("Valuation status must be proposed or accepted.")
        object.__setattr__(self, "status", status)
        _text(self.valuation_id, "Valuation id")
        _text(self.accepted_by, "Accepted by")
        if self.source == "ai_research" and status == "accepted" and not self.accepted_by.strip():
            raise ValueError("A researched value counts only once a named person accepts it.")

    @property
    def counts(self):
        return self.status == "accepted"

    def as_dict(self):
        return {"valuation_id": self.valuation_id, "asset_id": self.asset_id,
                "as_of": self.as_of.isoformat(), "value": decimal_text(self.value),
                "source": self.source, "source_detail": self.source_detail, "status": self.status,
                "accepted_by": self.accepted_by}


def valuation_from_dict(record):
    if not isinstance(record, dict):
        raise ValueError("A valuation record must be an object.")
    return Valuation(record.get("asset_id"), _parse_date(record.get("as_of"), "Valuation date"),
                     record.get("value"), record.get("source"), record.get("source_detail", ""),
                     record.get("status"), record.get("valuation_id", ""),
                     record.get("accepted_by", ""))


def latest_value(asset_id, valuations, as_of):
    """The latest accepted valuation on or before ``as_of``, or None.

    Proposed values (such as unreviewed research) are ignored. On the same
    date, the one recorded later wins.
    """
    _date(as_of, "As-of date")
    best = None
    for valuation in valuations:
        if valuation.asset_id != asset_id or not valuation.counts or valuation.as_of > as_of:
            continue
        if best is None or valuation.as_of >= best.as_of:
            best = valuation
    return best


def _price(raw, symbol):
    if isinstance(raw, (bool, float)):
        raise ValueError(f"The quote for {symbol} must be an exact decimal, not a "
                         "floating-point number.")
    value = _decimal(raw, f"The quote for {symbol}")
    if value <= 0:
        raise ValueError(f"The quote for {symbol} must be greater than zero.")
    return value


def quote_securities(assets, holdings, fetch_quote: Callable[[str], Fraction | str], as_of):
    """Market values for securities from an injected price lookup.

    ``holdings`` maps a security's asset id to its share count. ``fetch_quote``
    takes the asset's ``symbol`` and returns an exact price; this module makes
    no network call. Returns accepted ``stock_quote`` valuations.
    """
    _date(as_of, "Quote date")
    if not isinstance(holdings, dict):
        raise ValueError("Holdings must map asset ids to share counts.")
    if not callable(fetch_quote):
        raise ValueError("A quote lookup function is required.")
    by_id = {asset.asset_id: asset for asset in assets}
    result = []
    for asset_id, raw_shares in holdings.items():
        asset = by_id.get(asset_id)
        if asset is None:
            raise ValueError(f"Holding {asset_id} is not in the asset list.")
        if asset.kind != "security":
            raise ValueError(f"\"{asset.name}\" is not a security, so it has no stock quote.")
        if not asset.symbol.strip():
            raise ValueError(f"\"{asset.name}\" has no ticker symbol to look up.")
        shares = _decimal(raw_shares, f"Shares of {asset.symbol}")
        if shares <= 0:
            raise ValueError(f"Shares of {asset.symbol} must be greater than zero.")
        price = _price(fetch_quote(asset.symbol), asset.symbol)
        result.append(Valuation(asset_id, as_of, price * shares, "stock_quote",
                                f"{asset.symbol}: {decimal_text(shares)} shares at "
                                f"{decimal_text(price)}", "accepted"))
    return result


def valuation_request(asset, group=None):
    """Describe what an internet-connected assistant should look up. Never fetches.

    Vehicles: comparable sales on vehicle listing sites. Land, buildings and
    land improvements: the county or municipal property tax roll, by parcel
    or address (from ``group``). The answer comes back as a proposed
    ``ai_research`` valuation that a person accepts or ignores.
    """
    if not isinstance(asset, Asset):
        raise ValueError("A fixed asset is required.")
    base = {"asset_id": asset.asset_id, "name": asset.name, "kind": asset.kind,
            "record_as": {"source": "ai_research", "status": "proposed"},
            "note": "Record the answer as a proposed valuation, naming the pages used in the "
                    "source detail. It counts only after a person accepts it."}
    if asset.kind == "vehicle":
        return {**base, "evidence": "vehicle_listing",
                "look_up": "Asking and sold prices for comparable vehicles on vehicle listing "
                           "and pricing sites, matched on year, make, model, trim, mileage "
                           "and condition.",
                "details": {"description": asset.name, "notes": asset.notes,
                            "acquired_on": asset.acquired_on.isoformat()}}
    if asset.kind in REAL_PROPERTY:
        if group is not None and not isinstance(group, RealPropertyGroup):
            raise ValueError("The property group must be a RealPropertyGroup.")
        if group is not None and group.group_id != asset.group_id:
            raise ValueError("That property group does not belong to this asset.")
        address = group.address if group else ""
        parcel = group.parcel_id if group else ""
        if not address.strip() and not parcel.strip():
            raise ValueError("Add the property's address or parcel id to its group so the tax "
                             "roll can be looked up.")
        return {**base, "evidence": "tax_roll",
                "look_up": "The assessed land and improvement values on the county or "
                           "municipal property tax roll for this parcel.",
                "details": {"address": address, "parcel_id": parcel}}
    if asset.kind == "security":
        raise ValueError("Securities are valued from stock quotes; use quote_securities.")
    raise ValueError(f"There is no lookup for {asset.kind.replace('_', ' ')} assets; enter a "
                     "manual value or an appraisal.")


# ----- persistence -----------------------------------------------------------------
class AssetRegister:
    """Saves register records beside the native book. Never posts."""

    def __init__(self, store):
        self.store = store

    # assets
    def save_asset(self, asset, *, expected_revision, actor):
        if not isinstance(asset, Asset):
            raise ValueError("A fixed asset is required.")
        return self.store.put_record(ASSET_RECORD, asset.asset_id, asset.as_dict(),
                                     expected_revision=expected_revision, actor=actor)

    def get_asset(self, asset_id):
        """(Asset, revision) or None."""
        record = self.store.get_record(ASSET_RECORD, asset_id)
        if record is None or record["retired"]:
            return None
        return asset_from_dict(record["payload"]), record["revision"]

    def assets(self):
        return [asset_from_dict(r["payload"]) for r in self.store.list_records(ASSET_RECORD)]

    # real property groups
    def save_group(self, group, *, expected_revision, actor):
        if not isinstance(group, RealPropertyGroup):
            raise ValueError("A real property group is required.")
        return self.store.put_record(GROUP_RECORD, group.group_id, group.as_dict(),
                                     expected_revision=expected_revision, actor=actor)

    def get_group(self, group_id):
        """(RealPropertyGroup, revision) or None."""
        record = self.store.get_record(GROUP_RECORD, group_id)
        if record is None or record["retired"]:
            return None
        return group_from_dict(record["payload"]), record["revision"]

    def groups(self):
        return [group_from_dict(r["payload"]) for r in self.store.list_records(GROUP_RECORD)]

    def save_property(self, assets, *, actor, group=None, group_expected_revision=0):
        """Save new assets, and optionally their property group, in one transaction.

        Every asset is new (expected revision 0). Either everything is saved
        or, on any conflict, nothing is.
        """
        if group is not None and not isinstance(group, RealPropertyGroup):
            raise ValueError("A real property group is required.")
        if not assets or not all(isinstance(asset, Asset) for asset in assets):
            raise ValueError("Fixed assets are required.")
        records = []
        if group is not None:
            records.append((GROUP_RECORD, group.group_id, group.as_dict(), group_expected_revision))
        records.extend((ASSET_RECORD, asset.asset_id, asset.as_dict(), 0) for asset in assets)
        return self.store.put_records(records, actor=actor)

    # tax schedules
    def save_tax_schedule(self, schedule, *, expected_revision, actor):
        if not isinstance(schedule, TaxSchedule):
            raise ValueError("A tax schedule is required.")
        return self.store.put_record(TAX_SCHEDULE_RECORD, schedule.asset_id, schedule.as_dict(),
                                     expected_revision=expected_revision, actor=actor)

    def tax_schedules(self):
        return [tax_schedule_from_dict(r["payload"])
                for r in self.store.list_records(TAX_SCHEDULE_RECORD)]

    # valuations (append-only)
    def record_valuation(self, valuation, *, actor):
        """Append a valuation and return it with its id. Research stays proposed."""
        if not isinstance(valuation, Valuation):
            raise ValueError("A valuation is required.")
        if valuation.source == "ai_research" and valuation.status != "proposed":
            raise ValueError("A researched value is recorded as proposed; a person accepts it "
                             "afterwards.")
        if valuation.accepted_by:
            raise ValueError("Acceptance is recorded separately with accept_valuation.")
        if self.get_asset(valuation.asset_id) is None:
            raise ValueError(f"Asset {valuation.asset_id} is not in the register.")
        valuation_id = valuation.valuation_id or str(uuid4())
        if any(v.asset_id == valuation.asset_id and v.valuation_id == valuation_id
               for v in self.valuations(valuation.asset_id)):
            raise ValueError("That valuation id is already recorded.")
        valuation = replace(valuation, valuation_id=valuation_id)
        self.store.append_history(VALUATION_HISTORY, valuation.asset_id,
                                  {"event": "recorded", "valuation": valuation.as_dict()},
                                  actor=actor)
        return valuation

    def valuations(self, asset_id=None):
        """Valuations in the order recorded, with acceptances applied.

        A valuation id is unique only within its asset, so valuations are keyed
        by (asset_id, valuation_id), and an acceptance applies only to the
        valuation of the asset it was recorded under.
        """
        found = {}
        for entry in self.store.list_history(VALUATION_HISTORY, asset_id):
            payload = entry["payload"]
            if payload.get("event") == "recorded":
                valuation = valuation_from_dict(payload["valuation"])
                found[(valuation.asset_id, valuation.valuation_id)] = valuation
            elif payload.get("event") == "accepted":
                key = (entry["record_id"], payload.get("valuation_id"))
                current = found.get(key)
                if current is not None and current.status == "proposed":
                    found[key] = replace(current, status="accepted", accepted_by=entry["actor"])
        return list(found.values())

    def accept_valuation(self, asset_id, valuation_id, *, actor):
        """A person accepts a proposed valuation. Appends an event; nothing is changed."""
        current = next((v for v in self.valuations(asset_id)
                        if v.asset_id == asset_id and v.valuation_id == valuation_id), None)
        if current is None:
            raise ValueError("That valuation was not found for this asset.")
        if current.status != "proposed":
            raise ValueError("That valuation is already accepted.")
        self.store.append_history(VALUATION_HISTORY, asset_id,
                                  {"event": "accepted", "valuation_id": valuation_id}, actor=actor)
        return replace(current, status="accepted", accepted_by=actor)
