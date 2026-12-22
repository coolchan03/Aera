"""Fixed-asset register records. Book data only; tax attributes by jurisdiction/year are separate and not modelled here."""
from dataclasses import dataclass, replace, field
from decimal import Decimal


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


def save_asset(store, asset):
    from aera.company_records import update_group
    from aera.records_store import encode_records

    def mutate(current):
        current = [asset_to_dict(a) for a in (current if isinstance(current, list) else [])]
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
    from aera.company_records import update_group

    def mutate(current):
        current = [r for r in (current if isinstance(current, list) else []) if r.get("asset_id") != asset_id]
        return current, None

    return update_group(store, "assets", list, mutate)
