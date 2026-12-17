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
