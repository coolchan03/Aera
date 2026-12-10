"""Validated fixed-asset and vehicle-mileage records; no posting side effects."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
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


@dataclass(frozen=True)
class AssetTaxAttribute:
    asset_id: str
    tax_year: int
    jurisdiction: str
    method: str
    basis: str
    source_record_ids: tuple[str, ...]


class AssetRegister:
    def __init__(self):
        self._assets = {}
        self._improvements = {}
        self._tax_attributes = {}
        self._source_record_ids = set()
        self._disposals = {}
        self._depreciation_history = []
        self._depreciation_keys = set()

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
        return asset

    def add_improvement(self, asset_id, *, improvement_id, placed_on, cost, source_record_ids):
        identity = _uuid(asset_id, "Asset ID")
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
                                       sources)
        self._improvements[improvement_identity] = improvement
        return improvement

    def add_tax_attribute(self, asset_id, *, tax_year, jurisdiction, method, basis, source_record_ids):
        identity = _uuid(asset_id, "Asset ID")
        if identity not in self._assets:
            raise ValidationError("Asset was not found.")
        if type(tax_year) is not int or tax_year < 1 or not all(
                isinstance(value, str) and value.strip() for value in (jurisdiction, method)):
            raise ValidationError("Tax attribute identity is invalid.")
        _decimal(basis, "Tax basis", minimum=Decimal("0"))
        key = (identity, tax_year, jurisdiction.strip())
        if key in self._tax_attributes:
            raise ValidationError("Tax attribute already exists.")
        sources = self._sources(source_record_ids)
        attribute = AssetTaxAttribute(identity, tax_year, jurisdiction.strip(), method.strip(),
                                      basis, sources)
        self._tax_attributes[key] = attribute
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
        return dict(result)

    def dispose(self, asset_id, disposal_date, proceeds, book_basis, source_record_ids=()):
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
