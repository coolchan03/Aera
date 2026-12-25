"""Fixed-asset register records. Book data only; tax attributes by jurisdiction/year are separate and not modelled here."""
from dataclasses import dataclass, replace, field
from decimal import Decimal

from aera import security


class AssetError(ValueError):
    pass


@dataclass(frozen=True)
class Improvement:
    improvement_id: str
    date: str
    amount: Decimal


@dataclass(frozen=True)
class Asset:
    asset_id: str
    description: str
    acquisition_date: str
    placed_in_service: str
    cost: Decimal
    depreciable: bool
    depreciable_reason: str
    business_use_pct: Decimal
    improvements: tuple = field(default=())

    def __post_init__(self):
        if not isinstance(self.cost, Decimal) or not self.cost.is_finite() or self.cost < 0:
            raise AssetError("cost must be a non-negative finite Decimal")
        if not self.depreciable_reason or not self.depreciable_reason.strip():
            raise AssetError("the depreciable flag requires a stated reason")
        if self.placed_in_service < self.acquisition_date:
            raise AssetError("placed-in-service date cannot precede acquisition")
        if not isinstance(self.business_use_pct, Decimal) or not Decimal(0) <= self.business_use_pct <= Decimal(100):
            raise AssetError("business use must be between 0 and 100")

    @property
    def cost_basis(self):
        return self.cost + sum((i.amount for i in self.improvements), Decimal("0"))

    @property
    def business_basis(self):
        return self.cost_basis * self.business_use_pct / 100


def add_improvement(asset, improvement_id, date, amount):
    if isinstance(amount, bool) or not isinstance(amount, (str, Decimal)):
        raise AssetError("amount must be a decimal string or Decimal")
    value = Decimal(amount)
    if not value.is_finite() or value <= 0:
        raise AssetError("improvement amount must be positive and finite")
    if date < asset.placed_in_service:
        raise AssetError("improvement cannot predate the placed-in-service date")
    if any(i.improvement_id == improvement_id for i in asset.improvements):
        raise AssetError(f"improvement {improvement_id!r} already recorded")
    return replace(asset, improvements=asset.improvements + (Improvement(improvement_id, date, value),))


def asset_to_dict(asset):
    return {
        "asset_id": asset.asset_id,
        "description": asset.description,
        "acquisition_date": asset.acquisition_date,
        "placed_in_service": asset.placed_in_service,
        "cost": str(asset.cost),
        "depreciable": asset.depreciable,
        "depreciable_reason": asset.depreciable_reason,
        "business_use_pct": str(asset.business_use_pct),
        "improvements": [
            {"improvement_id": i.improvement_id, "date": i.date, "amount": str(i.amount)}
            for i in asset.improvements
        ],
    }


def asset_from_dict(data):
    return Asset(
        asset_id=data["asset_id"],
        description=data["description"],
        acquisition_date=data["acquisition_date"],
        placed_in_service=data["placed_in_service"],
        cost=Decimal(data["cost"]),
        depreciable=bool(data["depreciable"]),
        depreciable_reason=data["depreciable_reason"],
        business_use_pct=Decimal(data["business_use_pct"]),
        improvements=tuple(
            Improvement(i["improvement_id"], i["date"], Decimal(i["amount"]))
            for i in data.get("improvements", [])
        ),
    )


def list_assets(store):
    from aera.company_records import load_state
    rows = load_state(store).get("assets") or []
    return [asset_from_dict(r) for r in rows]


def list_market_values(store):
    """Saved market values (information only), newest date first."""
    from aera.company_records import load_state
    rows = load_state(store).get("asset_market_values") or []
    return sorted((dict(r) for r in rows if isinstance(r, dict)),
                  key=lambda r: (r.get("as_of", ""), r.get("asset_id", "")), reverse=True)


def save_asset(store, asset):
    security.permit(store.path, "records")
    from aera.company_records import update_group
    from aera.records_store import encode_records

    def mutate(current):
        current = [asset_to_dict(a) if isinstance(a, Asset) else a
                   for a in (current if isinstance(current, list) else [])]
        # Replace an existing asset with the same id, otherwise append.
        index = next((i for i, r in enumerate(current) if r["asset_id"] == asset.asset_id), None)
        record = asset_to_dict(asset)
        if index is None:
            current.append(record)
        else:
            current[index] = record
        return current, asset

    return update_group(store, "assets", list, mutate)


def delete_asset(store, asset_id):
    security.permit(store.path, "records")
    from aera.company_records import update_group

    def mutate(current):
        current = [r for r in (current if isinstance(current, list) else []) if r.get("asset_id") != asset_id]
        return current, None

    return update_group(store, "assets", list, mutate)


CENT = Decimal("0.01")


def split_purchase_price(total, land_value, building_value):
    """Share one purchase price between land and the building on it in proportion to the
    values on the allocation document (an assessment or appraisal), as IRS Publication 551
    (Allocating the basis) describes. The building takes its rounded share and the land the
    rest, so the two add up to the price. Returns (land_cost, building_cost)."""
    from decimal import ROUND_HALF_UP
    price, land, building = (Decimal(str(v)) for v in (total, land_value, building_value))
    if any(not v.is_finite() or v < 0 for v in (price, land, building)) or building <= 0:
        raise AssetError("the price and both values must be zero or more, with a building value above zero")
    building_cost = (price * building / (land + building)).quantize(CENT, rounding=ROUND_HALF_UP)
    return price - building_cost, building_cost


REPAIR_SOURCES = {
    "de_minimis": "26 CFR 1.263(a)-1(f); IRS Notice 2015-82 ($2,500 an invoice or item without an "
                  "applicable financial statement, $5,000 with one)",
    "improvements": "26 CFR 1.263(a)-3 (betterment, restoration and adaptation)",
    "routine_maintenance": "26 CFR 1.263(a)-3(i)",
}


def review_repair(amount, *, per_invoice_or_item=True, has_applicable_financial_statement=False,
                  de_minimis_election=True, betterment=False, restoration=False, adaptation=False,
                  routine_maintenance=False):
    """Warn when a repair may have to be capitalized instead of expensed.

    "expense" comes back only when the de minimis safe harbor plainly covers the amount and
    the work is not marked as an improvement; anything else is "review", with each reason
    and its source. The final call is the user's or their tax preparer's.
    """
    value = Decimal(str(amount))
    if not value.is_finite() or value < 0:
        raise AssetError("the repair amount must be zero or more")
    flags = (per_invoice_or_item, has_applicable_financial_statement, de_minimis_election, betterment,
             restoration, adaptation, routine_maintenance)
    if not all(isinstance(flag, bool) for flag in flags):
        raise AssetError("each repair question is answered true or false")
    limit = Decimal("5000") if has_applicable_financial_statement else Decimal("2500")
    improvement = betterment or restoration or adaptation
    warnings = []
    if not de_minimis_election:
        warnings.append("No de minimis safe harbor election is recorded for the year.")
    elif not per_invoice_or_item:
        warnings.append("The de minimis limit applies per invoice or per item; this amount isn't stated that way.")
    elif value > limit:
        warnings.append(f"The amount is over the {limit} de minimis limit.")
    for label, flag in (("betterment", betterment), ("restoration", restoration), ("adaptation", adaptation)):
        if flag:
            warnings.append(f"The work is marked as a {label}, an improvement that is capitalized unless a "
                            "safe harbor covers it; review it before expensing.")
    covered = de_minimis_election and per_invoice_or_item and value <= limit and not improvement
    if not covered and routine_maintenance and not improvement:
        warnings.append("Routine maintenance may still be deductible under its own safe harbor if it is "
                        "expected to recur and keeps the property in its ordinary operating condition.")
    return {"amount": value, "de_minimis_limit": limit, "status": "expense" if covered else "review",
            "warnings": tuple(warnings), "sources": dict(REPAIR_SOURCES)}


# Questions and labels shared by the desktop and web screens.

PROPERTY_FIELDS = (("land_id", "Land asset ID", ""), ("building_id", "Building asset ID", ""),
                   ("description", "Property", ""), ("acquisition_date", "Bought (YYYY-MM-DD)", ""),
                   ("placed_in_service", "In service (YYYY-MM-DD)", ""), ("total_cost", "Price", ""),
                   ("land_value", "Land value on the document", ""),
                   ("building_value", "Building value on the document", ""),
                   ("allocation_basis", "Values come from", "County assessment"),
                   ("business_use_pct", "Business use %", "100"))


REPAIR_QUESTIONS = (("betterment", "It makes the property better or bigger"),
                    ("restoration", "It restores or replaces a major part"),
                    ("adaptation", "It adapts the property to a new use"),
                    ("routine_maintenance", "It is routine maintenance expected to recur"),
                    ("has_applicable_financial_statement", "The business has audited or filed financial statements"))


def repair_text(amount, answers):
    result = review_repair(amount, **answers)
    head = ("You can expense it under the de minimis safe harbor." if result["status"] == "expense"
            else "Review it before expensing; it may have to be capitalized.")
    return "\n".join([head, *result["warnings"], "", *(f"Source: {s}" for s in result["sources"].values())])
