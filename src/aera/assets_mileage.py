"""Validated fixed-asset and vehicle-mileage records.

The asset register keeps book depreciation, tax depreciation and disposals
apart. Book depreciation entries can be posted to the ledger through
CompanyService; tax schedules never post.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import calendar
import hashlib
import json
from pathlib import Path
import sqlite3
from types import MappingProxyType
from uuid import UUID


class ValidationError(ValueError):
    pass


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _uuid(value, label):
    try:
        identity = UUID(value)
        if not identity.int:
            raise ValidationError(f"{label} cannot be the zero UUID.")
        return str(identity)
    except (TypeError, ValueError, AttributeError) as error:
        raise ValidationError(f"{label} must be a UUID.") from error


def _decimal(value, label, *, minimum=None, maximum=None):
    if not isinstance(value, str):
        raise ValidationError(f"{label} must be an exact decimal string.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValidationError(f"{label} is not a decimal.") from error
    if not result.is_finite() or (minimum is not None and result < minimum) or (maximum is not None and result > maximum):
        raise ValidationError(f"{label} is outside its supported range.")
    return value


@dataclass(frozen=True)
class Asset:
    asset_id: str
    acquisition_date: date
    placed_in_service_date: date | None
    depreciable: bool
    classification_reason: str | None
    cost: str
    business_use_percent: str
    source_record_ids: tuple[str, ...]


@dataclass(frozen=True)
class AssetImprovement:
    improvement_id: str
    asset_id: str
    placed_on: date
    cost: str
    source_record_ids: tuple[str, ...]
    useful_life_months: int | None = None


@dataclass(frozen=True)
class AssetTaxAttribute:
    asset_id: str
    tax_year: int
    jurisdiction: str
    method: str
    basis: str
    source_record_ids: tuple[str, ...]
    recovery_years: int | None = None
    convention: str | None = None
    section_179: str = "0"
    bonus_percent: str = "0"
    listed_property: bool = False


_CENT = Decimal("0.01")


def _month_index(day):
    return day.year * 12 + day.month


def _encode(value):
    if isinstance(value, date):
        return {"$date": value.isoformat()}
    if isinstance(value, (tuple, list)):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    return value


def _decode(value):
    if isinstance(value, dict):
        if set(value) == {"$date"}:
            return date.fromisoformat(value["$date"])
        return {key: _decode(item) for key, item in value.items()}
    if isinstance(value, list):
        return tuple(_decode(item) for item in value)
    return value


class AssetRegister:
    def __init__(self, register_id="assets", *, company_id=None):
        if not isinstance(register_id, str) or not register_id.strip():
            raise ValidationError("Asset register ID is required.")
        if company_id is not None and (not isinstance(company_id, str) or not company_id.strip()):
            raise ValidationError("Asset register company ID must be nonempty when supplied.")
        self.register_id = register_id.strip()
        self.company_id = company_id.strip() if company_id else None
        self._events = []
        self._book_policies = {}
        self._business_use = {}
        self._book_entries = []
        self._assets = {}
        self._improvements = {}
        self._tax_attributes = {}
        self._source_record_ids = set()
        self._disposals = {}
        self._depreciation_history = []
        self._depreciation_keys = set()
        self._market_values = []
        self._ledger_receipts = {}

    @property
    def assets(self):
        return tuple(self._assets[key] for key in sorted(self._assets))

    @property
    def improvements(self):
        return tuple(self._improvements[key] for key in sorted(self._improvements))

    @property
    def tax_attributes(self):
        return tuple(self._tax_attributes[key] for key in sorted(self._tax_attributes))

    @property
    def depreciation_history(self):
        return tuple(MappingProxyType(dict(record)) for record in self._depreciation_history)

    def _sources(self, values):
        if not isinstance(values, (tuple, list)):
            raise ValidationError("Source record IDs must be a sequence.")
        normalized = tuple(value.strip() for value in values
                           if isinstance(value, str) and value.strip())
        if len(normalized) != len(values) or len(set(normalized)) != len(normalized):
            raise ValidationError("Source record IDs must be unique nonempty strings.")
        if any(value in self._source_record_ids for value in normalized):
            raise ValidationError("Source record ID was already recorded.")
        self._source_record_ids.update(normalized)
        return normalized

    def add_asset(self, *, asset_id, acquisition_date, placed_in_service_date,
                  depreciable, classification_reason, cost, business_use_percent,
                  source_record_ids):
        identity = _uuid(asset_id, "Asset ID")
        if not isinstance(acquisition_date, date) or not isinstance(depreciable, bool):
            raise ValidationError("Asset date and depreciable flag are required.")
        if placed_in_service_date is not None and placed_in_service_date < acquisition_date:
            raise ValidationError("Placed-in-service date cannot precede acquisition.")
        if not depreciable and (not isinstance(classification_reason, str) or not classification_reason.strip()):
            raise ValidationError("Non-depreciable assets require a classification reason.")
        _decimal(cost, "Cost", minimum=Decimal("0"))
        _decimal(business_use_percent, "Business use", minimum=Decimal("0"), maximum=Decimal("100"))
        if identity in self._assets:
            raise ValidationError("Asset ID already exists.")
        sources = self._sources(source_record_ids)
        asset = Asset(identity, acquisition_date, placed_in_service_date, depreciable,
                      classification_reason, cost, business_use_percent,
                      sources)
        self._assets[identity] = asset
        self._log("add_asset", asset_id=identity, acquisition_date=acquisition_date,
                  placed_in_service_date=placed_in_service_date, depreciable=depreciable,
                  classification_reason=classification_reason, cost=cost,
                  business_use_percent=business_use_percent, source_record_ids=sources)
        return asset

    def add_improvement(self, asset_id, *, improvement_id, placed_on, cost, source_record_ids,
                        useful_life_months=None):
        identity = _uuid(asset_id, "Asset ID")
        if useful_life_months is not None and (type(useful_life_months) is not int
                                               or useful_life_months <= 0):
            raise ValidationError("Improvement useful life must be positive months.")
        last = self._last_recorded_period(identity) if identity in self._assets else None
        if last is not None and isinstance(placed_on, date) and placed_on <= last:
            raise ValidationError("An improvement can't be dated inside a period whose "
                                  "depreciation is already recorded.")
        improvement_identity = _uuid(improvement_id, "Improvement ID")
        if identity not in self._assets:
            raise ValidationError("Asset was not found.")
        if identity in self._disposals:
            raise ValidationError("Disposed assets cannot receive improvements.")
        if not isinstance(placed_on, date) or placed_on < self._assets[identity].acquisition_date:
            raise ValidationError("Improvement date is invalid.")
        _decimal(cost, "Improvement cost", minimum=Decimal("0"))
        if improvement_identity in self._improvements:
            raise ValidationError("Improvement ID already exists.")
        sources = self._sources(source_record_ids)
        improvement = AssetImprovement(improvement_identity, identity, placed_on, cost,
                                       sources, useful_life_months)
        self._improvements[improvement_identity] = improvement
        self._log("add_improvement", asset_id=identity, improvement_id=improvement_identity,
                  placed_on=placed_on, cost=cost, source_record_ids=sources,
                  useful_life_months=useful_life_months)
        return improvement

    def add_tax_attribute(self, asset_id, *, tax_year, jurisdiction, method, basis, source_record_ids,
                          recovery_years=None, convention=None, section_179="0",
                          bonus_percent="0", listed_property=False):
        identity = _uuid(asset_id, "Asset ID")
        if identity not in self._assets:
            raise ValidationError("Asset was not found.")
        _decimal(section_179, "Section 179", minimum=Decimal("0"))
        _decimal(bonus_percent, "Bonus percent", minimum=Decimal("0"), maximum=Decimal("100"))
        if type(listed_property) is not bool:
            raise ValidationError("Listed property must be true or false.")
        if recovery_years is not None and recovery_years != "27.5" and (
                type(recovery_years) is not int or recovery_years <= 0):
            raise ValidationError("Recovery period must be positive whole years or \"27.5\".")
        if convention is not None and (not isinstance(convention, str) or not convention.strip()):
            raise ValidationError("Convention must be nonempty when supplied.")
        if type(tax_year) is not int or tax_year < 1 or not all(
                isinstance(value, str) and value.strip() for value in (jurisdiction, method)):
            raise ValidationError("Tax attribute identity is invalid.")
        _decimal(basis, "Tax basis", minimum=Decimal("0"))
        key = (identity, tax_year, jurisdiction.strip())
        if key in self._tax_attributes:
            raise ValidationError("Tax attribute already exists.")
        sources = self._sources(source_record_ids)
        attribute = AssetTaxAttribute(identity, tax_year, jurisdiction.strip(), method.strip(),
                                      basis, sources, recovery_years,
                                      convention.strip() if convention else None,
                                      section_179, bonus_percent, listed_property)
        self._tax_attributes[key] = attribute
        self._log("add_tax_attribute", asset_id=identity, tax_year=tax_year,
                  jurisdiction=jurisdiction.strip(), method=method.strip(), basis=basis,
                  source_record_ids=sources, recovery_years=recovery_years,
                  convention=attribute.convention, section_179=section_179,
                  bonus_percent=bonus_percent, listed_property=listed_property)
        return attribute

    def book_depreciation(self, asset_id, as_of, useful_life_months, salvage_value,
                          source_record_ids=()):
        identity = _uuid(asset_id, "Asset ID")
        asset = self._assets.get(identity)
        if asset is None or not asset.depreciable or asset.placed_in_service_date is None:
            raise ValidationError("A depreciable asset with a service date is required.")
        if identity in self._disposals:
            raise ValidationError("Disposed assets cannot receive further depreciation.")
        if not isinstance(as_of, date) or as_of < asset.placed_in_service_date:
            raise ValidationError("Depreciation date is invalid.")
        depreciation_key = (identity, as_of)
        if depreciation_key in self._depreciation_keys:
            raise ValidationError("Depreciation was already recorded for this asset and date.")
        if type(useful_life_months) is not int or useful_life_months <= 0:
            raise ValidationError("Useful life must be positive months.")
        cost = Decimal(asset.cost) + sum(
            (Decimal(improvement.cost) for improvement in self._improvements.values()
             if improvement.asset_id == asset.asset_id and improvement.placed_on <= as_of),
            Decimal("0"),
        )
        salvage = Decimal(_decimal(salvage_value, "Salvage value", minimum=Decimal("0")))
        if salvage > cost:
            raise ValidationError("Salvage value cannot exceed cost.")
        sources = self._sources(source_record_ids)
        months = ((as_of.year - asset.placed_in_service_date.year) * 12 +
                  as_of.month - asset.placed_in_service_date.month + 1)
        months = min(months, useful_life_months)
        depreciation = ((cost - salvage) * Decimal(months) / Decimal(useful_life_months)).quantize(Decimal("0.01"))
        business_use = (depreciation * Decimal(asset.business_use_percent) / Decimal("100")).quantize(Decimal("0.01"))
        result = {"asset_id": asset.asset_id, "as_of": as_of.isoformat(),
                "depreciation": format(depreciation, "f"),
                "business_use_depreciation": format(business_use, "f"),
                "useful_life_months": useful_life_months,
                "source_record_ids": sources}
        self._depreciation_history.append(dict(result))
        self._depreciation_keys.add(depreciation_key)
        self._log("book_depreciation", asset_id=identity, as_of=as_of,
                  useful_life_months=useful_life_months, salvage_value=salvage_value,
                  source_record_ids=sources)
        return dict(result)

    def dispose(self, asset_id, disposal_date, proceeds, book_basis, source_record_ids=()):
        result = self._dispose(asset_id, disposal_date, proceeds, book_basis, source_record_ids)
        self._log("dispose", asset_id=result["asset_id"], disposal_date=disposal_date,
                  proceeds=proceeds, book_basis=book_basis, source_record_ids=result["source_record_ids"])
        return result

    def _dispose(self, asset_id, disposal_date, proceeds, book_basis, source_record_ids=()):
        identity = _uuid(asset_id, "Asset ID")
        asset = self._assets.get(identity)
        if asset is None:
            raise ValidationError("Asset was not found.")
        if identity in self._disposals:
            raise ValidationError("Asset was already disposed.")
        if not isinstance(disposal_date, date) or asset.placed_in_service_date is not None and disposal_date < asset.placed_in_service_date:
            raise ValidationError("Disposal date is invalid.")
        proceeds_value = Decimal(_decimal(proceeds, "Disposal proceeds", minimum=Decimal("0")))
        basis_value = Decimal(_decimal(book_basis, "Book basis", minimum=Decimal("0")))
        if not isinstance(source_record_ids, (tuple, list)):
            raise ValidationError("Disposal source record IDs must be a sequence.")
        sources = tuple(value.strip() for value in source_record_ids
                        if isinstance(value, str) and value.strip())
        if len(sources) != len(source_record_ids) or len(set(sources)) != len(sources):
            raise ValidationError("Disposal source record IDs must be unique nonempty strings.")
        if any(source in self._source_record_ids for source in sources):
            raise ValidationError("Disposal source record ID was already recorded.")
        gain_or_loss = proceeds_value - basis_value
        result = {"asset_id": asset.asset_id, "disposal_date": disposal_date.isoformat(),
                "proceeds": format(proceeds_value, "f"), "book_basis": format(basis_value, "f"),
                "gain_or_loss": format(gain_or_loss, "f"), "source_record_ids": sources}
        self._disposals[identity] = result
        self._source_record_ids.update(sources)
        return dict(result)

    @property
    def disposals(self):
        return tuple(MappingProxyType(dict(self._disposals[key]))
                     for key in sorted(self._disposals))

    # Event log, book policy, schedules and reconciliation.

    def _log(self, event, **values):
        self._events.append({"event": event, "values": _encode(values)})

    def _asset(self, asset_id):
        identity = _uuid(asset_id, "Asset ID")
        asset = self._assets.get(identity)
        if asset is None:
            raise ValidationError("Asset was not found.")
        return asset

    def set_book_policy(self, asset_id, *, useful_life_months, salvage_value, source_record_ids):
        """Straight-line book policy: the month placed in service counts in full, the
        month of disposal does not."""
        asset = self._asset(asset_id)
        if not asset.depreciable or asset.placed_in_service_date is None:
            raise ValidationError("Only a depreciable asset placed in service takes a book policy; "
                                  f"this one is not depreciable: {asset.classification_reason or 'no service date'}.")
        if asset.asset_id in self._book_policies:
            raise ValidationError("This asset already has a book policy.")
        if type(useful_life_months) is not int or useful_life_months <= 0:
            raise ValidationError("Useful life must be positive months.")
        salvage = Decimal(_decimal(salvage_value, "Salvage value", minimum=Decimal("0")))
        if salvage > Decimal(asset.cost):
            raise ValidationError("Salvage value cannot exceed cost.")
        sources = self._sources(source_record_ids)
        policy = {"useful_life_months": useful_life_months, "salvage_value": format(salvage, "f"),
                  "source_record_ids": sources}
        self._book_policies[asset.asset_id] = policy
        self._log("set_book_policy", asset_id=asset.asset_id, useful_life_months=useful_life_months,
                  salvage_value=salvage_value, source_record_ids=sources)
        return MappingProxyType(dict(policy))

    def _book_accumulated(self, asset, through):
        policy = self._book_policies.get(asset.asset_id)
        if policy is None:
            raise ValidationError("Set the asset's book policy first.")
        disposal = self._disposals.get(asset.asset_id)
        last_month = _month_index(through)
        if disposal is not None:
            last_month = min(last_month, _month_index(date.fromisoformat(disposal["disposal_date"])) - 1)
        components = [(asset.placed_in_service_date, Decimal(asset.cost) - Decimal(policy["salvage_value"]),
                       policy["useful_life_months"])]
        components += [(item.placed_on, Decimal(item.cost),
                        item.useful_life_months or policy["useful_life_months"])
                       for item in self._improvements.values() if item.asset_id == asset.asset_id]
        total = Decimal("0")
        for start, base, life in components:
            months = max(0, min(life, last_month - _month_index(start) + 1))
            total += (base * months / life).quantize(_CENT, rounding=ROUND_HALF_UP)
        return total

    def book_schedule(self, asset_id, through):
        """Accumulated straight-line book depreciation at each month end through a date."""
        asset = self._asset(asset_id)
        if asset.placed_in_service_date is None:
            raise ValidationError("The asset has no placed-in-service date.")
        if not isinstance(through, date) or through < asset.placed_in_service_date:
            raise ValidationError("Schedule date is invalid.")
        rows, previous = [], Decimal("0")
        for index in range(_month_index(asset.placed_in_service_date), _month_index(through) + 1):
            year, month = divmod(index - 1, 12)
            day = date(year, month + 1, 1)
            accumulated = self._book_accumulated(asset, day)
            rows.append(MappingProxyType({"month": f"{year:04d}-{month + 1:02d}",
                                          "depreciation": format(accumulated - previous, "f"),
                                          "accumulated": format(accumulated, "f")}))
            previous = accumulated
        return tuple(rows)

    def _last_recorded_period(self, asset_id):
        periods = [entry["period_end"] for entry in self._book_entries if entry["asset_id"] == asset_id]
        return max(periods) if periods else None

    def _recorded_total(self, asset_id, through=None, *, posted_only=False):
        return sum((Decimal(entry["amount"]) for entry in self._book_entries
                    if entry["asset_id"] == asset_id
                    and (through is None or entry["period_end"] <= through)
                    and (not posted_only or entry["ledger_receipt"] is not None)), Decimal("0"))

    @property
    def book_entries(self):
        return tuple(MappingProxyType(dict(entry)) for entry in self._book_entries)

    def record_book_depreciation(self, asset_id, *, entry_id, period_end, source_record_ids):
        """Record the depreciation since the last recorded period, ready to post."""
        asset = self._asset(asset_id)
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValidationError("Depreciation entry ID is required.")
        if any(entry["entry_id"] == entry_id.strip() for entry in self._book_entries):
            raise ValidationError("Depreciation entry ID already exists.")
        if asset.asset_id not in self._book_policies:
            raise ValidationError("Set a book depreciation policy before recording depreciation.")
        if asset.placed_in_service_date is None:
            raise ValidationError("The asset has no placed-in-service date.")
        if not isinstance(period_end, date) or period_end < asset.placed_in_service_date:
            raise ValidationError("Depreciation period end is invalid.")
        if period_end.day != calendar.monthrange(period_end.year, period_end.month)[1]:
            raise ValidationError("Book depreciation is recorded through a month end.")
        last = self._last_recorded_period(asset.asset_id)
        if last is not None and period_end <= last:
            raise ValidationError("Depreciation periods must be recorded in date order.")
        accumulated = self._book_accumulated(asset, period_end)
        amount = accumulated - self._recorded_total(asset.asset_id)
        if amount <= 0:
            raise ValidationError("There is no new depreciation to record for that period.")
        sources = self._sources(source_record_ids)
        entry = {"entry_id": entry_id.strip(), "asset_id": asset.asset_id, "period_end": period_end,
                 "amount": format(amount, "f"), "accumulated": format(accumulated, "f"),
                 "source_record_ids": sources, "ledger_receipt": None}
        self._book_entries.append(entry)
        self._log("record_book_depreciation", asset_id=asset.asset_id, entry_id=entry["entry_id"],
                  period_end=period_end, source_record_ids=sources)
        return MappingProxyType(dict(entry))

    def record_depreciation_receipt(self, entry_id, receipt):
        entry = next((item for item in self._book_entries if item["entry_id"] == entry_id), None)
        if entry is None:
            raise ValidationError("Depreciation entry was not found.")
        required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                    "posted_on", "splits"}
        if not isinstance(receipt, dict) or set(receipt) != required:
            raise ValidationError("A depreciation ledger receipt has an unsupported shape.")
        record = json.loads(json.dumps(receipt, sort_keys=True))
        if record["posted_on"] != entry["period_end"].isoformat():
            raise ValidationError("Depreciation posts on its period end.")
        if entry["ledger_receipt"] is not None:
            if entry["ledger_receipt"] != record:
                raise ValidationError("This depreciation entry already has a different ledger receipt.")
            return MappingProxyType(dict(record))
        entry["ledger_receipt"] = record
        self._log("record_depreciation_receipt", entry_id=entry_id, receipt=record)
        return MappingProxyType(dict(record))

    def reconcile_book_depreciation(self, through, ledger_accumulated, *, asset_ids=None):
        """Tie the schedule, the recorded entries, the posted entries and the ledger's
        accumulated depreciation balance at a date."""
        if not isinstance(through, date):
            raise ValidationError("Reconciliation date is required.")
        ledger = Decimal(_decimal(ledger_accumulated, "Ledger accumulated depreciation"))
        chosen = (self._book_policies if asset_ids is None
                  else [self._asset(asset_id).asset_id for asset_id in asset_ids])
        rows, schedule_total, recorded_total, posted_total = [], Decimal("0"), Decimal("0"), Decimal("0")
        for asset_id in sorted(chosen):
            asset = self._assets[asset_id]
            if through < asset.placed_in_service_date:
                continue
            scheduled = self._book_accumulated(asset, through)
            recorded = self._recorded_total(asset_id, through)
            posted = self._recorded_total(asset_id, through, posted_only=True)
            schedule_total, recorded_total, posted_total = (
                schedule_total + scheduled, recorded_total + recorded, posted_total + posted)
            rows.append(MappingProxyType({"asset_id": asset_id, "scheduled": format(scheduled, "f"),
                                          "recorded": format(recorded, "f"),
                                          "posted": format(posted, "f"),
                                          "unrecorded": format(scheduled - recorded, "f"),
                                          "unposted": format(recorded - posted, "f")}))
        ledger_difference = ledger - posted_total
        return MappingProxyType({
            "through": through.isoformat(), "assets": tuple(rows),
            "scheduled": format(schedule_total, "f"), "recorded": format(recorded_total, "f"),
            "posted": format(posted_total, "f"), "ledger": format(ledger, "f"),
            "ledger_difference": format(ledger_difference, "f"),
            "reconciled": schedule_total == recorded_total == posted_total and ledger_difference == 0})

    def net_book_value(self, asset_id, on):
        asset = self._asset(asset_id)
        cost = Decimal(asset.cost) + sum((Decimal(item.cost) for item in self._improvements.values()
                                          if item.asset_id == asset.asset_id and item.placed_on <= on),
                                         Decimal("0"))
        if not asset.depreciable:
            return format(cost, "f")
        return format(cost - self._book_accumulated(asset, on), "f")

    def dispose_at_book_value(self, asset_id, disposal_date, proceeds, source_record_ids):
        """Dispose using the schedule's net book value; depreciation through the month
        before disposal must already be recorded so the ledger and the gain agree."""
        asset = self._asset(asset_id)
        if not isinstance(disposal_date, date):
            raise ValidationError("Disposal date is invalid.")
        cost = Decimal(asset.cost) + sum((Decimal(item.cost) for item in self._improvements.values()
                                          if item.asset_id == asset.asset_id
                                          and item.placed_on <= disposal_date), Decimal("0"))
        if asset.depreciable:
            if asset.asset_id not in self._book_policies:
                raise ValidationError("Set the asset's book policy first.")
            prior_month_end = date(disposal_date.year, disposal_date.month, 1) - timedelta(days=1)
            scheduled = (self._book_accumulated(asset, prior_month_end)
                         if prior_month_end >= asset.placed_in_service_date else Decimal("0"))
            if scheduled != self._recorded_total(asset.asset_id):
                raise ValidationError("Record depreciation through the month before disposal first.")
            cost -= scheduled
        basis = format(cost, "f")
        result = self._dispose(asset.asset_id, disposal_date, proceeds, basis, source_record_ids)
        self._log("dispose_at_book_value", asset_id=asset.asset_id, disposal_date=disposal_date,
                  proceeds=proceeds, source_record_ids=result["source_record_ids"])
        return result

    def set_business_use(self, asset_id, *, tax_year, business_use_percent, source_record_ids):
        asset = self._asset(asset_id)
        if type(tax_year) is not int or tax_year < asset.acquisition_date.year:
            raise ValidationError("Business use year is invalid.")
        _decimal(business_use_percent, "Business use", minimum=Decimal("0"), maximum=Decimal("100"))
        if (asset.asset_id, tax_year) in self._business_use:
            raise ValidationError("Business use for that year is already recorded.")
        sources = self._sources(source_record_ids)
        self._business_use[(asset.asset_id, tax_year)] = {
            "business_use_percent": format(Decimal(business_use_percent), "f"), "source_record_ids": sources}
        self._log("set_business_use", asset_id=asset.asset_id, tax_year=tax_year,
                  business_use_percent=business_use_percent, source_record_ids=sources)

    def business_use_for(self, asset_id, tax_year):
        asset = self._asset(asset_id)
        record = self._business_use.get((asset.asset_id, tax_year))
        return record["business_use_percent"] if record else format(Decimal(asset.business_use_percent), "f")

    def tax_depreciation_schedule(self, asset_id, jurisdiction):
        """The tax schedule declared for one jurisdiction. It never posts to the books."""
        from .depreciation import DepreciationError, macrs_schedule
        asset = self._asset(asset_id)
        if not asset.depreciable or asset.placed_in_service_date is None:
            raise ValidationError("Only a depreciable asset placed in service has a tax schedule.")
        year = asset.placed_in_service_date.year
        if not isinstance(jurisdiction, str) or not jurisdiction.strip():
            raise ValidationError("Jurisdiction is required.")
        attribute = self._tax_attributes.get((asset.asset_id, year, jurisdiction.strip()))
        if attribute is None:
            raise ValidationError("No tax attribute for that jurisdiction in the year placed in service.")
        if attribute.method != "MACRS" or attribute.recovery_years is None:
            raise ValidationError(f"Aera doesn't compute the {attribute.method} method; "
                                  "only MACRS with a recovery period is supported.")
        first_use = self.business_use_for(asset.asset_id, year)
        changed = sorted(tax_year for (identity, tax_year), record in self._business_use.items()
                         if identity == asset.asset_id and tax_year > year
                         and Decimal(record["business_use_percent"]) != Decimal(first_use))
        if changed:
            raise ValidationError("Business use changed after the first year; that needs a recapture "
                                  "review Aera doesn't compute yet.")
        from .depreciation import REAL_PROPERTY_PERIODS, disposal_fraction, recovery_key
        real_property = recovery_key(attribute.recovery_years) in REAL_PROPERTY_PERIODS
        convention = attribute.convention or ("mid_month" if real_property else "half_year")
        if not real_property:
            test = self.mid_quarter_test(year, attribute.jurisdiction)
            if convention != test["required_convention"]:
                raise ValidationError(
                    f"The {test['required_convention'].replace('_', '-')} convention applies to "
                    f"property placed in service in {year} ({test['last_quarter_percent']}% of the "
                    "year's depreciable basis was placed in service in the last quarter), "
                    f"not the declared {convention.replace('_', '-')} convention.")
        try:
            schedule = macrs_schedule(basis=attribute.basis, recovery_years=attribute.recovery_years,
                                      placed_in_service_year=year, convention=convention,
                                      placed_in_service_month=asset.placed_in_service_date.month,
                                      business_use_percent=first_use, section_179=attribute.section_179,
                                      bonus_percent=attribute.bonus_percent,
                                      listed_property=attribute.listed_property)
        except DepreciationError as error:
            raise ValidationError(str(error)) from error
        disposal = self._disposals.get(asset.asset_id)
        years = schedule["years"]
        if disposal is not None:
            disposed_on = date.fromisoformat(disposal["disposal_date"])
            disposal_year = disposed_on.year
            if disposal_year == year:
                raise ValidationError("Property disposed of in the year it was placed in service gets "
                                      "no MACRS deduction; review section 179 and bonus by hand.")
            # Publication 946: a full year's deduction times the part of the year the
            # property is treated as in service (half a year, the midpoint of the quarter,
            # or the months with the month of disposal as half a month).
            kept = []
            for row in years:
                if row["tax_year"] < disposal_year:
                    kept.append(row)
                elif row["tax_year"] == disposal_year:
                    if row is years[-1]:
                        if convention != "half_year":
                            raise ValidationError("Disposal in the last recovery year under the "
                                                  f"{convention.replace('_', '-')} convention needs a "
                                                  "review by hand.")
                        kept.append(row)  # the half-year table's last rate is already a half year
                        continue
                    fraction = disposal_fraction(convention, disposed_on.month)
                    part = (Decimal(row["depreciation"]) * fraction).quantize(_CENT, rounding=ROUND_HALF_UP)
                    kept.append(MappingProxyType({**row, "depreciation": format(part, "f"),
                                                  "disposal_year": True,
                                                  "disposal_fraction": format(fraction.normalize(), "f")}))
            years = tuple(kept)
        return MappingProxyType({**schedule, "asset_id": asset.asset_id,
                                 "jurisdiction": attribute.jurisdiction, "years": years,
                                 "attribute_source_record_ids": attribute.source_record_ids})

    def annual_tax_depreciation(self, tax_year, jurisdiction):
        """One jurisdiction's deductions for one tax year, each with its source evidence."""
        if type(tax_year) is not int:
            raise ValidationError("Tax year is required.")
        rows, review, total = [], [], Decimal("0")
        for (asset_id, attribute_year, place), attribute in sorted(self._tax_attributes.items()):
            asset = self._assets[asset_id]
            if place != jurisdiction or asset.placed_in_service_date is None \
                    or attribute_year != asset.placed_in_service_date.year:
                continue
            try:
                schedule = self.tax_depreciation_schedule(asset_id, jurisdiction)
            except ValidationError as error:
                review.append(MappingProxyType({"asset_id": asset_id, "reason": str(error)}))
                continue
            row = next((item for item in schedule["years"] if item["tax_year"] == tax_year), None)
            first_year_extra = (Decimal(schedule["section_179"]) + Decimal(schedule["special_allowance"])
                                if tax_year == attribute_year else Decimal("0"))
            if row is None and not first_year_extra:
                continue
            amount = (Decimal(row["depreciation"]) if row else Decimal("0")) + first_year_extra
            total += amount
            rows.append(MappingProxyType({"asset_id": asset_id, "deduction": format(amount, "f"),
                                          "section_179": schedule["section_179"] if first_year_extra else "0",
                                          "special_allowance": schedule["special_allowance"] if first_year_extra else "0",
                                          "source_record_ids": attribute.source_record_ids,
                                          "table_source_id": schedule["source_id"]}))
        return MappingProxyType({"tax_year": tax_year, "jurisdiction": jurisdiction,
                                 "assets": tuple(rows), "total": format(total, "f"),
                                 "needs_review": tuple(review)})

    def mid_quarter_test(self, tax_year, jurisdiction):
        """Publication 946's 40% test for one jurisdiction and calendar tax year.

        Counts each MACRS asset placed in service that year at its business-use
        basis less section 179 (the special allowance is not taken off), leaving
        out real property and property disposed of in the same year. When more
        than 40% of that total was placed in service in October to December, the
        mid-quarter convention applies to all of it.
        """
        from .depreciation import REAL_PROPERTY_PERIODS, recovery_key
        if type(tax_year) is not int:
            raise ValidationError("Tax year is required.")
        total = last_quarter = Decimal("0")
        counted = []
        for (asset_id, attribute_year, place), attribute in sorted(self._tax_attributes.items()):
            asset = self._assets[asset_id]
            if (place != jurisdiction or attribute_year != tax_year or attribute.method != "MACRS"
                    or attribute.recovery_years is None or asset.placed_in_service_date is None
                    or asset.placed_in_service_date.year != tax_year
                    or recovery_key(attribute.recovery_years) in REAL_PROPERTY_PERIODS):
                continue
            disposal = self._disposals.get(asset_id)
            if disposal is not None and date.fromisoformat(disposal["disposal_date"]).year == tax_year:
                continue
            use = Decimal(self.business_use_for(asset_id, tax_year))
            basis = (Decimal(attribute.basis) * use / 100).quantize(_CENT, rounding=ROUND_HALF_UP) \
                - Decimal(attribute.section_179)
            basis = max(basis, Decimal("0"))
            total += basis
            if asset.placed_in_service_date.month >= 10:
                last_quarter += basis
            counted.append(asset_id)
        share = (last_quarter * 100 / total).quantize(_CENT, rounding=ROUND_HALF_UP) if total else Decimal("0")
        return MappingProxyType({
            "tax_year": tax_year, "jurisdiction": jurisdiction, "assets": tuple(counted),
            "total_basis": format(total, "f"), "last_quarter_basis": format(last_quarter, "f"),
            "last_quarter_percent": format(share, "f"),
            "required_convention": "mid_quarter" if total and last_quarter * 10 > total * 4 else "half_year",
            "source_id": "irs-pub-946-2025-mid-quarter-convention"})

    def add_real_property_purchase(self, *, land_asset_id, building_asset_id, acquisition_date,
                                   placed_in_service_date, total_cost, land_value, building_value,
                                   allocation_basis, business_use_percent, source_record_ids):
        """Split one purchase price between land and the building on it.

        The price is shared in proportion to the land and building values on the
        allocation document (for example the assessor's values or an appraisal),
        as IRS Publication 551 (Allocating the basis) describes. The building
        takes the rounded share and the land the remainder, so they add up to the
        price. Land is recorded as not depreciable.
        """
        price = Decimal(_decimal(total_cost, "Purchase price", minimum=Decimal("0")))
        land = Decimal(_decimal(land_value, "Land value", minimum=Decimal("0")))
        building = Decimal(_decimal(building_value, "Building value", minimum=Decimal("0")))
        if land + building <= 0 or building <= 0:
            raise ValidationError("The allocation needs a building value above zero.")
        if not isinstance(allocation_basis, str) or not allocation_basis.strip():
            raise ValidationError("Say what the land and building values come from.")
        sources = tuple(source_record_ids) if isinstance(source_record_ids, (tuple, list)) else None
        if not sources or not all(isinstance(value, str) and value.strip() for value in sources):
            raise ValidationError("The purchase needs its source records.")
        land_key, building_key = _uuid(land_asset_id, "Land asset ID"), _uuid(building_asset_id, "Building asset ID")
        if land_key == building_key or land_key in self._assets or building_key in self._assets:
            raise ValidationError("Land and building need two new asset IDs.")
        if any(f"{value.strip()}:{part}" in self._source_record_ids
               for value in sources for part in ("land", "building")):
            raise ValidationError("Source record ID was already recorded.")
        building_cost = (price * building / (land + building)).quantize(_CENT, rounding=ROUND_HALF_UP)
        land_cost = price - building_cost
        building_asset = self.add_asset(
            asset_id=building_asset_id, acquisition_date=acquisition_date,
            placed_in_service_date=placed_in_service_date, depreciable=True,
            classification_reason=None, cost=format(building_cost, "f"),
            business_use_percent=business_use_percent,
            source_record_ids=tuple(f"{value.strip()}:building" for value in sources))
        reason = (f"Land is not depreciable (IRS Publication 946). {format(land_cost, 'f')} of the "
                  f"{format(price, 'f')} price allocated by {allocation_basis.strip()}: land "
                  f"{format(land, 'f')}, building {format(building, 'f')}.")
        land_asset = self.add_asset(
            asset_id=land_asset_id, acquisition_date=acquisition_date,
            placed_in_service_date=placed_in_service_date, depreciable=False,
            classification_reason=reason, cost=format(land_cost, "f"),
            business_use_percent=business_use_percent,
            source_record_ids=tuple(f"{value.strip()}:land" for value in sources))
        return MappingProxyType({"land": land_asset, "building": building_asset,
                                 "land_cost": format(land_cost, "f"),
                                 "building_cost": format(building_cost, "f")})

    # Market values are information only: they never change book or tax figures.

    def record_market_value(self, asset_id, *, as_of, value, source_id, provider):
        asset = self._asset(asset_id)
        if not isinstance(as_of, date) or as_of < asset.acquisition_date:
            raise ValidationError("Market value date is invalid.")
        amount = Decimal(_decimal(value, "Market value", minimum=Decimal("0")))
        if not isinstance(provider, str) or not provider.strip():
            raise ValidationError("Say where the market value came from.")
        if any(item["asset_id"] == asset.asset_id and item["as_of"] == as_of
               for item in self._market_values):
            raise ValidationError("A market value for that asset and date is already recorded.")
        sources = self._sources((source_id,))
        record = {"asset_id": asset.asset_id, "as_of": as_of, "value": format(amount, "f"),
                  "provider": provider.strip(), "source_record_ids": sources}
        self._market_values.append(record)
        self._log("record_market_value", asset_id=asset.asset_id, as_of=as_of, value=value,
                  source_id=sources[0], provider=provider.strip())
        return MappingProxyType(dict(record))

    def refresh_market_values(self, provider, on):
        """Ask a quote provider for each asset still held on a date. The provider
        has a name and quote(asset_id, on) returning {"value", "source_id"} or None.
        Aera ships no live quote service; connecting one is the user's choice."""
        name = getattr(provider, "name", None)
        if not isinstance(name, str) or not callable(getattr(provider, "quote", None)):
            raise ValidationError("A quote provider needs a name and a quote method.")
        recorded, missing = [], []
        for asset in self.assets:
            if asset.asset_id in self._disposals or asset.acquisition_date > on:
                continue
            quote = provider.quote(asset.asset_id, on)
            if quote is None:
                missing.append(asset.asset_id)
                continue
            if not isinstance(quote, dict) or set(quote) != {"value", "source_id"}:
                raise ValidationError("A quote must have exactly a value and a source ID.")
            recorded.append(self.record_market_value(asset.asset_id, as_of=on, value=quote["value"],
                                                     source_id=quote["source_id"], provider=name))
        return MappingProxyType({"recorded": tuple(recorded), "no_quote": tuple(missing)})

    def market_value_report(self, on):
        """Latest market value on or before a date beside net book value, for assets held."""
        if not isinstance(on, date):
            raise ValidationError("Report date is required.")
        rows = []
        for asset in self.assets:
            if asset.acquisition_date > on or (asset.asset_id in self._disposals and date.fromisoformat(
                    self._disposals[asset.asset_id]["disposal_date"]) <= on):
                continue
            values = [item for item in self._market_values
                      if item["asset_id"] == asset.asset_id and item["as_of"] <= on]
            book = (self.net_book_value(asset.asset_id, on)
                    if not asset.depreciable or asset.asset_id in self._book_policies else None)
            latest = max(values, key=lambda item: item["as_of"]) if values else None
            rows.append(MappingProxyType({
                "asset_id": asset.asset_id, "net_book_value": book,
                "market_value": latest["value"] if latest else None,
                "as_of": latest["as_of"].isoformat() if latest else None,
                "provider": latest["provider"] if latest else None,
                "difference": (format(Decimal(latest["value"]) - Decimal(book), "f")
                               if latest and book is not None else None)}))
        return tuple(rows)

    # Ledger receipts for acquisitions and disposals.

    def acquisition_journal(self, asset_id, improvement_id=None):
        asset = self._asset(asset_id)
        if improvement_id is None:
            return "acquisition", asset.asset_id, asset.acquisition_date, asset.cost
        improvement = self._improvements.get(_uuid(improvement_id, "Improvement ID"))
        if improvement is None or improvement.asset_id != asset.asset_id:
            raise ValidationError("Improvement was not found on that asset.")
        return "improvement", improvement.improvement_id, improvement.placed_on, improvement.cost

    def disposal_journal(self, asset_id):
        """Cost removed, accumulated depreciation cleared, proceeds and gain or loss."""
        asset = self._asset(asset_id)
        disposal = self._disposals.get(asset.asset_id)
        if disposal is None:
            raise ValidationError("The asset has not been disposed of.")
        disposed_on = date.fromisoformat(disposal["disposal_date"])
        cost = Decimal(asset.cost) + sum((Decimal(item.cost) for item in self._improvements.values()
                                          if item.asset_id == asset.asset_id
                                          and item.placed_on <= disposed_on), Decimal("0"))
        accumulated = cost - Decimal(disposal["book_basis"])
        posted = self._recorded_total(asset.asset_id, posted_only=True)
        if accumulated != posted or self._recorded_total(asset.asset_id) != posted:
            raise ValidationError("Post the asset's recorded depreciation before posting its "
                                  f"disposal; the disposal assumes {format(accumulated, 'f')} and "
                                  f"{format(posted, 'f')} is posted.")
        return MappingProxyType({"asset_id": asset.asset_id, "disposal_date": disposed_on,
                                 "cost": format(cost, "f"), "accumulated": format(accumulated, "f"),
                                 "proceeds": disposal["proceeds"],
                                 "gain_or_loss": disposal["gain_or_loss"]})

    @property
    def ledger_receipts(self):
        return MappingProxyType({f"{kind}:{key}": MappingProxyType(dict(value))
                                 for (kind, key), value in sorted(self._ledger_receipts.items())})

    def record_ledger_receipt(self, kind, key, receipt):
        if kind not in {"acquisition", "improvement", "disposal"}:
            raise ValidationError("Unknown asset journal kind.")
        required = {"command_id", "generation", "payload_hash", "native_transaction_id",
                    "posted_on", "splits"}
        if not isinstance(receipt, dict) or set(receipt) != required:
            raise ValidationError("An asset ledger receipt has an unsupported shape.")
        if kind == "improvement":
            item = self._improvements.get(key)
            if item is None:
                raise ValidationError("Improvement was not found.")
            expected = item.placed_on
        else:
            asset = self._asset(key)
            expected = (asset.acquisition_date if kind == "acquisition"
                        else date.fromisoformat(self._disposals[asset.asset_id]["disposal_date"])
                        if asset.asset_id in self._disposals else None)
        record = json.loads(json.dumps(receipt, sort_keys=True))
        if expected is None or record["posted_on"] != expected.isoformat():
            raise ValidationError(f"The {kind} journal posts on its own date.")
        current = self._ledger_receipts.get((kind, key))
        if current is not None:
            if current != record:
                raise ValidationError(f"This {kind} already has a different ledger receipt.")
            return MappingProxyType(dict(record))
        self._ledger_receipts[(kind, key)] = record
        self._log("record_ledger_receipt", kind=kind, key=key, receipt=record)
        return MappingProxyType(dict(record))

    def to_payload(self):
        return {"schema_version": 1, "register_id": self.register_id, "company_id": self.company_id,
                "events": json.loads(json.dumps(self._events))}

    @classmethod
    def from_payload(cls, payload):
        if not isinstance(payload, dict) or payload.get("schema_version") != 1:
            raise ValidationError("Unsupported asset register payload.")
        register = cls(payload["register_id"], company_id=payload["company_id"])
        for event in payload["events"]:
            values = _decode(event["values"])
            name = event["event"]
            if name == "record_depreciation_receipt":
                register.record_depreciation_receipt(values["entry_id"], json.loads(json.dumps(
                    event["values"]["receipt"])))
                continue
            if name == "record_ledger_receipt":
                register.record_ledger_receipt(values["kind"], values["key"], json.loads(json.dumps(
                    event["values"]["receipt"])))
                continue
            if name not in {"add_asset", "add_improvement", "add_tax_attribute", "book_depreciation",
                            "dispose", "set_book_policy", "record_book_depreciation",
                            "dispose_at_book_value", "set_business_use", "record_market_value"}:
                raise ValidationError("Saved asset register has an unknown event.")
            if name in {"add_asset"}:
                register.add_asset(**values)
            elif name in {"book_depreciation", "dispose", "dispose_at_book_value"}:
                asset = values.pop("asset_id")
                getattr(register, name)(asset, **values)
            else:
                asset = values.pop("asset_id")
                getattr(register, name)(asset, **values)
        if register.to_payload() != payload:
            raise ValidationError("Saved asset register does not replay to the same records.")
        return register


class SQLiteAssetStore:
    """Asset registers saved with a revision check and a content digest."""

    def __init__(self, path):
        self.path = Path(path)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._create()
        except (OSError, sqlite3.Error) as error:
            raise ValidationError(f"Asset store could not be opened: {error}") from error

    def _create(self):
        with closing(sqlite3.connect(self.path)) as connection, connection:
            connection.execute("CREATE TABLE IF NOT EXISTS asset_register (register_id TEXT PRIMARY KEY,"
                               " revision INTEGER NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL)")

    @staticmethod
    def _encode(register):
        payload = json.dumps(register.to_payload(), sort_keys=True, separators=(",", ":"))
        return payload, hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def load(self, register_id):
        try:
            return self._load(register_id)
        except ValidationError:
            raise
        except (sqlite3.Error, ValueError, KeyError, TypeError) as error:
            raise ValidationError(f"Saved asset register could not be read: {error}") from error

    def _load(self, register_id):
        with closing(sqlite3.connect(self.path, timeout=10)) as connection:
            row = connection.execute("SELECT revision,payload,digest FROM asset_register WHERE register_id=?",
                                     (register_id,)).fetchone()
        if row is None:
            raise ValidationError("Asset register was not found.")
        revision, payload, digest = row
        if hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise ValidationError("Saved asset register failed its integrity check.")
        register = AssetRegister.from_payload(json.loads(payload))
        register._store_revision = revision
        return register

    def save(self, register):
        if not isinstance(register, AssetRegister):
            raise ValidationError("An asset register is required.")
        try:
            return self._save(register)
        except ValidationError:
            raise
        except sqlite3.Error as error:
            raise ValidationError(f"Asset register could not be saved: {error}") from error

    def _save(self, register):
        expected = getattr(register, "_store_revision", 0)
        payload, digest = self._encode(register)
        with closing(sqlite3.connect(self.path, timeout=10)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT revision FROM asset_register WHERE register_id=?",
                                     (register.register_id,)).fetchone()
            current = row[0] if row else 0
            if current != expected:
                raise ValidationError("Asset register changed since it was opened; reload before saving.")
            connection.execute("INSERT OR REPLACE INTO asset_register VALUES (?,?,?,?)",
                               (register.register_id, current + 1, payload, digest))
        register._store_revision = current + 1
        return current + 1


@dataclass(frozen=True)
class MileageTrip:
    trip_id: str
    vehicle_id: str
    trip_date: date
    purpose: str
    distance: str
    distance_unit: str
    business_purpose: str
    source_record_ids: tuple[str, ...]
    odometer_start: str | None = None
    odometer_end: str | None = None


class MileageRegister:
    def __init__(self):
        self._trips = {}
        self._expense_sources = set()
        self._trip_sources = set()
        self._actual_expenses = {}
        self._expense_vehicles = {}

    @property
    def trips(self):
        return tuple(self._trips[key] for key in sorted(self._trips))

    @property
    def actual_expenses(self):
        return tuple((source_id, *self._actual_expenses[source_id])
                     for source_id in sorted(self._actual_expenses))

    def record_expense(self, source_id):
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValidationError("Expense source ID is required.")
        source = source_id.strip()
        if source in self._expense_sources or source in self._trip_sources:
            raise ValidationError("Expense source was already recorded.")
        self._expense_sources.add(source)

    def record_actual_expense(self, source_id, expense_date, amount, category, *, vehicle_id=None):
        if not isinstance(source_id, str) or not source_id.strip() or not isinstance(expense_date, date):
            raise ValidationError("Expense source and date are required.")
        if not isinstance(category, str) or not category.strip():
            raise ValidationError("Expense category is required.")
        source = source_id.strip()
        if source in self._expense_sources or source in self._trip_sources:
            raise ValidationError("Expense source was already recorded.")
        amount_value = Decimal(_decimal(amount, "Actual expense", minimum=Decimal("0")))
        vehicle = _uuid(vehicle_id, "Vehicle ID") if vehicle_id is not None else None
        self._expense_sources.add(source)
        self._actual_expenses[source] = (expense_date, format(amount_value, "f"), category.strip())
        self._expense_vehicles[source] = vehicle

    def actual_expense_summary(self, year, vehicle_id=None):
        if type(year) is not int or year < 1:
            raise ValidationError("Expense year is invalid.")
        total = Decimal("0")
        categories = {}
        vehicle = _uuid(vehicle_id, "Vehicle ID") if vehicle_id is not None else None
        for source, (expense_date, amount, category) in self._actual_expenses.items():
            if expense_date.year == year and (
                    vehicle is None or self._expense_vehicles[source] in (None, vehicle)):
                value = Decimal(amount)
                total += value
                categories[category] = format(Decimal(categories.get(category, "0")) + value, "f")
        return _freeze({"year": year, "total": format(total, "f"), "categories": categories})

    def deduction_summary(self, vehicle_id, year, *, method, mileage_rate=None):
        """Return one explicit vehicle deduction method for a tax year."""
        if method not in {"mileage", "actual"}:
            raise ValidationError("Deduction method must be mileage or actual.")
        if type(year) is not int or year < 1:
            raise ValidationError("Deduction year is invalid.")
        if method == "actual":
            vehicle = _uuid(vehicle_id, "Vehicle ID")
            summary = self.actual_expense_summary(year, vehicle)
            return _freeze({"vehicle_id": vehicle, "year": year,
                            "method": method, "amount": summary["total"],
                            "source_ids": tuple(sorted(source for source, value in self._actual_expenses.items()
                                                        if value[0].year == year and
                                                        self._expense_vehicles[source] in (None, vehicle)))})
        if mileage_rate is None:
            raise ValidationError("A mileage rate is required for mileage deductions.")
        rate = Decimal(_decimal(mileage_rate, "Mileage rate", minimum=Decimal("0")))
        summary = self.annual_summary(vehicle_id, year)
        business_distance = Decimal(summary["business_distance"])
        # Convert kilometers to statute miles before applying a per-mile rate.
        business_miles = (business_distance / Decimal("1.609344")
                          if summary["distance_unit"] == "kilometer" else business_distance)
        amount = (business_miles * rate).quantize(Decimal("0.01"))
        return _freeze({"vehicle_id": summary["vehicle_id"], "year": year, "method": method,
                        "amount": format(amount, "f"), "distance_unit": summary["distance_unit"],
                        "business_distance": summary["business_distance"],
                        "business_miles": format(business_miles, "f"),
                        "source_ids": summary["source_ids"]})

    def record_trip(self, *, trip_id, vehicle_id, trip_date, purpose, distance,
                    distance_unit, business_purpose, source_record_ids,
                    odometer_start=None, odometer_end=None):
        trip = MileageTrip(_uuid(trip_id, "Trip ID"), _uuid(vehicle_id, "Vehicle ID"),
                           trip_date, purpose, distance, distance_unit, business_purpose,
                           tuple(source_record_ids), odometer_start, odometer_end)
        if not isinstance(trip_date, date) or purpose not in {"business", "personal", "commuting", "other"}:
            raise ValidationError("Trip date or purpose is invalid.")
        if distance_unit not in {"mile", "kilometer"}:
            raise ValidationError("Distance unit is unsupported.")
        _decimal(distance, "Distance", minimum=Decimal("0"))
        distance_value = Decimal(distance)
        if (odometer_start is None) != (odometer_end is None):
            raise ValidationError("Both odometer readings are required together.")
        if odometer_start is not None:
            start = Decimal(_decimal(odometer_start, "Starting odometer", minimum=Decimal("0")))
            end = Decimal(_decimal(odometer_end, "Ending odometer", minimum=Decimal("0")))
            if end < start:
                raise ValidationError("Ending odometer cannot precede starting odometer.")
            if end - start != distance_value:
                raise ValidationError("Trip distance must match the odometer delta.")
        if not isinstance(business_purpose, str) or not business_purpose.strip():
            raise ValidationError("Business purpose evidence is required.")
        if (not isinstance(source_record_ids, (tuple, list)) or
                any(not isinstance(source, str) or not source.strip() for source in source_record_ids)):
            raise ValidationError("Trip source record IDs must be nonempty strings.")
        normalized_sources = tuple(source.strip() for source in source_record_ids)
        if len(set(normalized_sources)) != len(normalized_sources):
            raise ValidationError("Trip source record IDs must be unique within a trip.")
        if any(source in self._expense_sources for source in normalized_sources):
            raise ValidationError("An expense source cannot also support a mileage deduction.")
        if any(source in self._trip_sources for source in normalized_sources):
            raise ValidationError("A mileage source cannot support multiple trips.")
        if trip.trip_id in self._trips:
            raise ValidationError("Trip ID already exists.")
        self._trips[trip.trip_id] = MileageTrip(
            trip.trip_id, trip.vehicle_id, trip.trip_date, trip.purpose, trip.distance,
            trip.distance_unit, trip.business_purpose, normalized_sources,
            trip.odometer_start, trip.odometer_end)
        self._trip_sources.update(normalized_sources)
        return self._trips[trip.trip_id]

    def annual_summary(self, vehicle_id, year):
        vehicle_id = _uuid(vehicle_id, "Vehicle ID")
        if type(year) is not int or year < 1:
            raise ValidationError("Mileage year is invalid.")
        trips = [trip for trip in self._trips.values()
                 if trip.vehicle_id == vehicle_id and trip.trip_date.year == year]
        if not trips:
            raise ValidationError("No mileage exists for this vehicle and year.")
        units = {trip.distance_unit for trip in trips}
        if len(units) != 1:
            raise ValidationError("Mixed mileage units require explicit conversion.")
        totals = {purpose: Decimal("0") for purpose in {"business", "personal", "commuting", "other"}}
        for trip in trips:
            totals[trip.purpose] += Decimal(trip.distance)
        total = sum(totals.values(), Decimal("0"))
        business_percent = (totals["business"] / total * Decimal("100")).quantize(Decimal("0.01")) if total else Decimal("0")
        unit = next(iter(units))
        result = {"vehicle_id": vehicle_id, "year": year, "distance_unit": unit,
                        "business_distance": format(totals["business"], "f"),
                        "personal_distance": format(totals["personal"], "f"),
                        "commuting_distance": format(totals["commuting"], "f"),
                        "other_distance": format(totals["other"], "f"),
                        "total_distance": format(total, "f"),
                        "business_use_percent": format(business_percent, "f"),
                        "source_ids": tuple(sorted(source for trip in trips
                                                    for source in trip.source_record_ids))}
        if unit == "mile":
            result.update({"business_miles": result["business_distance"],
                           "personal_miles": result["personal_distance"],
                           "commuting_miles": result["commuting_distance"],
                           "other_miles": result["other_distance"],
                           "total_miles": result["total_distance"]})
        return _freeze(result)


REPAIR_CAPITAL_SOURCES = MappingProxyType({
    "de_minimis": "26 CFR 1.263(a)-1(f); IRS Notice 2015-82 ($2,500 without an applicable "
                  "financial statement, $5,000 with one)",
    "improvements": "26 CFR 1.263(a)-3 (betterment, restoration and adaptation)",
    "routine_maintenance": "26 CFR 1.263(a)-3(i)",
})


def review_repair(amount, *, per_invoice_or_item=True, has_applicable_financial_statement=False,
                  de_minimis_election=True, betterment=False, restoration=False,
                  adaptation=False, routine_maintenance=False):
    """Warn when a repair may have to be capitalized instead of expensed.

    Aera never decides this silently: the answer comes back as "expense" only when
    the de minimis safe harbor plainly covers it, and otherwise as "review" with each
    reason and its source. The user (or their tax preparer) makes the final call.
    """
    value = Decimal(_decimal(amount, "Repair amount", minimum=Decimal("0")))
    flags = {"betterment": betterment, "restoration": restoration, "adaptation": adaptation,
             "routine_maintenance": routine_maintenance}
    for label, flag in {**flags, "per_invoice_or_item": per_invoice_or_item,
                        "has_applicable_financial_statement": has_applicable_financial_statement,
                        "de_minimis_election": de_minimis_election}.items():
        if not isinstance(flag, bool):
            raise ValidationError(f"{label} must be true or false.")
    limit = Decimal("5000") if has_applicable_financial_statement else Decimal("2500")
    warnings = []
    improvement = betterment or restoration or adaptation
    covered = de_minimis_election and per_invoice_or_item and value <= limit and not improvement
    if not de_minimis_election:
        warnings.append("No de minimis safe harbor election is recorded for the year.")
    elif not per_invoice_or_item:
        warnings.append("The de minimis limit applies per invoice or per item; this amount "
                        "is not stated that way.")
    elif value > limit:
        warnings.append(f"The amount is over the {format(limit, 'f')} de minimis limit.")
    for label in ("betterment", "restoration", "adaptation"):
        if flags[label]:
            warnings.append(f"The work is marked as a {label}, which is an improvement that "
                            "is capitalized unless a safe harbor covers it; review it before expensing.")
    if covered:
        status = "expense"
    elif routine_maintenance and not improvement:
        status = "review"
        warnings.append("Routine maintenance may still be deductible under its own safe harbor; "
                        "confirm it is expected to recur and keeps the property in its "
                        "ordinary operating condition.")
    else:
        status = "review"
    return MappingProxyType({"amount": format(value, "f"), "de_minimis_limit": format(limit, "f"),
                             "status": status, "warnings": tuple(warnings),
                             "sources": REPAIR_CAPITAL_SOURCES})
