"""Tax depreciation by asset, tax year and jurisdiction, kept apart from the books.

Each asset gets one tax attribute per jurisdiction: the method, recovery period,
convention, section 179 and special allowance the return uses, and the source of
those choices. Aera computes only federal MACRS from the IRS Publication 946
tables (aera.macrs). Any other method, or a jurisdiction with no attribute, stays
MISSING on the tax-ready report instead of being guessed. Every line cites its source.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from aera import security
from aera.tax_rules import MISSING


class TaxDepreciationError(ValueError):
    pass


@dataclass(frozen=True)
class TaxDepreciationRule:
    jurisdiction: str
    year: int
    method: object
    rate: object
    source: str

    def missing_fields(self):
        return tuple(n for n in ("method", "rate") if getattr(self, n) is MISSING)


def tax_ready_report(lines):
    out = []
    missing = []
    total = Decimal("0")
    for line in lines:
        if not line.get("source") or not str(line["source"]).strip():
            raise TaxDepreciationError(f"line for {line.get('asset_id')} has no source")
        if line["amount"] is MISSING:
            missing.append(line["asset_id"])
        else:
            if not isinstance(line["amount"], Decimal) or not line["amount"].is_finite():
                raise TaxDepreciationError("amount must be an exact Decimal or MISSING")
            total += line["amount"]
        out.append(dict(line))
    return {"lines": tuple(out), "total": total, "missing": tuple(missing)}


METHODS = ("MACRS", "other")
CONVENTIONS = ("half_year", "mid_quarter", "mid_month")


@dataclass(frozen=True)
class TaxAttribute:
    """How one asset is depreciated for one jurisdiction's return.

    method "MACRS" is computed from Publication 946; "other" records a method Aera
    does not compute (for example a state's own rules), so its amounts stay MISSING.
    recovery_years is 3, 5, 7, 10, 15, 20, "27.5" or 39. convention is left empty to
    let the 40% test choose half-year or mid-quarter (real property is always
    mid-month). disposed_on is the tax disposal date, if any.
    """
    asset_id: str
    jurisdiction: str
    method: str
    source: str
    recovery_years: object = None
    convention: str = ""
    section_179: Decimal = Decimal("0")
    bonus_percent: Decimal = Decimal("0")
    basis: object = None
    disposed_on: str = ""

    def __post_init__(self):
        from aera.macrs import recovery_key
        for name in ("asset_id", "jurisdiction", "source"):
            if not isinstance(getattr(self, name), str) or not getattr(self, name).strip():
                raise TaxDepreciationError(f"{name} is required")
        if self.method not in METHODS:
            raise TaxDepreciationError("method must be MACRS or other")
        if self.method == "MACRS":
            try:
                recovery_key(self.recovery_years)
            except ValueError as error:
                raise TaxDepreciationError(str(error)) from error
        if self.convention and self.convention not in CONVENTIONS:
            raise TaxDepreciationError("convention must be half_year, mid_quarter or mid_month")
        for name in ("section_179", "bonus_percent"):
            value = getattr(self, name)
            if not isinstance(value, Decimal) or not value.is_finite() or value < 0:
                raise TaxDepreciationError(f"{name} must be a non-negative Decimal")
        if self.bonus_percent > 100:
            raise TaxDepreciationError("bonus_percent can't be over 100")
        if self.basis is not None and (not isinstance(self.basis, Decimal) or not self.basis.is_finite()
                                       or self.basis < 0):
            raise TaxDepreciationError("basis must be a non-negative Decimal when given")
        if self.disposed_on:
            date.fromisoformat(self.disposed_on)

    def to_dict(self):
        return {"asset_id": self.asset_id, "jurisdiction": self.jurisdiction, "method": self.method,
                "source": self.source, "recovery_years": self.recovery_years,
                "convention": self.convention, "section_179": str(self.section_179),
                "bonus_percent": str(self.bonus_percent),
                "basis": None if self.basis is None else str(self.basis),
                "disposed_on": self.disposed_on}

    @classmethod
    def from_dict(cls, data):
        return cls(data["asset_id"], data["jurisdiction"], data["method"], data["source"],
                   data.get("recovery_years"), data.get("convention", ""),
                   Decimal(data.get("section_179", "0")), Decimal(data.get("bonus_percent", "0")),
                   None if data.get("basis") is None else Decimal(data["basis"]),
                   data.get("disposed_on", ""))


def _tax_basis(asset, attribute):
    """Tax basis before business use: the attribute's own basis, or the book cost basis."""
    return attribute.basis if attribute.basis is not None else asset.cost_basis


def _business_basis_less_179(asset, attribute):
    from aera.macrs import _cents
    return max(_cents(_tax_basis(asset, attribute) * asset.business_use_pct / 100)
               - attribute.section_179, Decimal("0"))


def macrs_schedule_for(asset, attribute, attributes_by_asset, assets_by_id):
    """The Publication 946 schedule for one asset in one jurisdiction.

    Real property takes mid-month. Other property takes the convention the 40% test
    requires for the year placed in service, over every MACRS asset of the same
    jurisdiction placed in service that year (real property and property disposed
    of the same year left out). A declared convention that disagrees is refused.
    """
    from aera.macrs import REAL_PROPERTY_PERIODS, macrs_schedule, mid_quarter_test, recovery_key
    placed = date.fromisoformat(asset.placed_in_service)
    key = recovery_key(attribute.recovery_years)
    if key in REAL_PROPERTY_PERIODS:
        convention = attribute.convention or "mid_month"
        test = None
    else:
        items = []
        for other_id, other in attributes_by_asset.items():
            other_asset = assets_by_id.get(other_id)
            if (other_asset is None or other.method != "MACRS" or not other_asset.depreciable
                    or recovery_key(other.recovery_years) in REAL_PROPERTY_PERIODS):
                continue
            other_placed = date.fromisoformat(other_asset.placed_in_service)
            if other_placed.year != placed.year:
                continue
            if other.disposed_on and date.fromisoformat(other.disposed_on).year == placed.year:
                continue
            items.append((other_id, _business_basis_less_179(other_asset, other), other_placed.month))
        test = mid_quarter_test(items)
        convention = attribute.convention or test["convention"]
        if convention != test["convention"]:
            raise TaxDepreciationError(
                f"The {test['convention'].replace('_', '-')} convention applies to property placed in "
                f"service in {placed.year} ({test['last_quarter_percent']}% went into service in the "
                f"last quarter), not the declared {convention.replace('_', '-')} convention.")
    schedule = macrs_schedule(basis=format(_tax_basis(asset, attribute), "f"),
                              recovery_years=attribute.recovery_years, placed_in_service_year=placed.year,
                              convention=convention, placed_in_service_month=placed.month,
                              business_use_percent=format(asset.business_use_pct, "f"),
                              section_179=format(attribute.section_179, "f"),
                              bonus_percent=format(attribute.bonus_percent, "f"))
    return schedule, test


def _tax_year_row(attribute, schedule, tax_year):
    """One year of a MACRS schedule, with the same rules and wording as the tax report."""
    from aera.macrs import deduction_for_year
    disposal = date.fromisoformat(attribute.disposed_on) if attribute.disposed_on else None
    amount, fraction = deduction_for_year(
        schedule, tax_year, disposal_year=disposal.year if disposal else None,
        disposal_month=disposal.month if disposal else None)
    first_year = schedule["years"][0]["tax_year"] == tax_year
    if amount is None:
        return {"tax_year": tax_year, "amount": None,
                "note": "A disposal in the year placed in service or in the last recovery year needs a review by hand."}
    if first_year:
        amount += Decimal(schedule["section_179"]) + Decimal(schedule["special_allowance"])
    note = f"MACRS {schedule['convention'].replace('_', '-')}"
    if fraction is not None:
        note += f"; year of disposal, {format(fraction.normalize(), 'f')} of a year"
    return {"tax_year": tax_year, "amount": amount,
            "section_179": Decimal(schedule["section_179"]) if first_year else Decimal("0"),
            "special_allowance": Decimal(schedule["special_allowance"]) if first_year else Decimal("0"),
            "note": note}


def _asset_schedule(asset, attribute, attributes, assets):
    mine = {a.asset_id: a for a in attributes if a.jurisdiction == attribute.jurisdiction}
    if attribute.asset_id not in mine:
        mine[attribute.asset_id] = attribute
    assets_by_id = {a.asset_id: a for a in assets}
    if asset.asset_id not in assets_by_id:
        assets_by_id[asset.asset_id] = asset
    try:
        schedule, _test = macrs_schedule_for(asset, attribute, mine, assets_by_id)
    except ValueError as error:
        return None, "", str(error)
    return schedule, f"{schedule['source_id']}; {attribute.source}", ""


def asset_tax_years(asset, attribute, attributes, assets, *, first_year=None, last_year=None):
    """Year-by-year MACRS deductions for one asset from its saved tax attribute.

    Returns {"years": tuple of rows, "missing": reason or "", "source": source text}.
    A year whose deduction needs review by hand has amount None and the reason in note.
    Another method, or a convention that disagrees with the 40% test, is returned as
    missing rather than guessed. Without first_year or last_year, every year of the
    recovery period is returned; with them, every whole year from first to last.
    """
    if attribute.method != "MACRS":
        return {"years": (), "missing": "Aera computes MACRS only; enter this method's figure by hand.",
                "source": attribute.source}
    schedule, source, missing = _asset_schedule(asset, attribute, attributes, assets)
    if schedule is None:
        return {"years": (), "missing": missing, "source": attribute.source}
    scheduled = [row["tax_year"] for row in schedule["years"]]
    start = scheduled[0] if first_year is None else first_year
    end = scheduled[-1] if last_year is None else last_year
    if type(start) is not int or type(end) is not int or end < start:
        raise TaxDepreciationError("first_year and last_year must be whole years in order")
    rows = tuple(_tax_year_row(attribute, schedule, year) for year in range(start, end + 1))
    return {"years": rows, "missing": "", "source": source}


def tax_depreciation_lines(assets, attributes, tax_year, jurisdiction):
    """Report lines for one tax year and jurisdiction, ready for tax_ready_report.

    Every depreciable asset placed in service by the end of the year gets a line.
    Its amount is the MACRS deduction for the year (with section 179 and the special
    allowance in the first year), or MISSING with the reason when there is no
    attribute, the method isn't computed, or the case needs a review by hand.
    """
    if type(tax_year) is not int:
        raise TaxDepreciationError("tax_year must be a whole year")
    lines = []
    for asset in sorted(assets, key=lambda a: (a.placed_in_service, a.asset_id)):
        if not asset.depreciable or date.fromisoformat(asset.placed_in_service).year > tax_year:
            continue
        line = {"asset_id": asset.asset_id, "jurisdiction": jurisdiction, "year": tax_year}
        attribute = next((a for a in attributes
                          if a.asset_id == asset.asset_id and a.jurisdiction == jurisdiction), None)
        if attribute is None:
            lines.append({**line, "amount": MISSING, "source": "No tax attribute recorded",
                          "note": f"Record how this asset is depreciated for {jurisdiction}."})
            continue
        result = asset_tax_years(asset, attribute, attributes, assets, first_year=tax_year, last_year=tax_year)
        if result["missing"]:
            lines.append({**line, "amount": MISSING, "source": attribute.source, "note": result["missing"]})
            continue
        row = result["years"][0]
        if row["amount"] is None:
            lines.append({**line, "amount": MISSING, "source": attribute.source, "note": row["note"]})
            continue
        lines.append({**line, "amount": row["amount"], "source": result["source"], "note": row["note"],
                      "section_179": row["section_179"], "special_allowance": row["special_allowance"]})
    return lines


def list_tax_attributes(store):
    from aera.company_records import load_state
    return [TaxAttribute.from_dict(r) for r in (load_state(store).get("tax_depreciation") or [])]


def save_tax_attribute(store, attribute):
    security.permit(store.path, "records")
    from aera.company_records import update_group

    def mutate(current):
        current = [r for r in (current if isinstance(current, list) else [])
                   if (r.get("asset_id"), r.get("jurisdiction")) != (attribute.asset_id, attribute.jurisdiction)]
        current.append(attribute.to_dict())
        return current, attribute

    return update_group(store, "tax_depreciation", list, mutate)


def delete_tax_attribute(store, asset_id, jurisdiction):
    security.permit(store.path, "records")
    from aera.company_records import update_group

    def mutate(current):
        current = [r for r in (current if isinstance(current, list) else [])
                   if (r.get("asset_id"), r.get("jurisdiction")) != (asset_id, jurisdiction)]
        return current, None

    return update_group(store, "tax_depreciation", list, mutate)
