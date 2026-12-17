"""Straight-line book depreciation. Pure exact-decimal math; book only, not tax."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


class DepreciationError(ValueError):
    pass


@dataclass(frozen=True)
class DepreciationRow:
    year: int
    amount: Decimal
    accumulated: Decimal
    net_book_value: Decimal


def _money(value, name):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal)):
        raise DepreciationError(f"{name} must be a decimal string or Decimal")
    number = Decimal(value)
    if not number.is_finite() or number < 0:
        raise DepreciationError(f"{name} must be finite and non-negative")
    return number


def straight_line_schedule(cost, salvage, years, disposed_in_year=None):
    cost_d = _money(cost, "cost")
    salvage_d = _money(salvage, "salvage")
    if salvage_d > cost_d:
        raise DepreciationError("salvage cannot exceed cost")
    if not isinstance(years, int) or isinstance(years, bool) or years <= 0:
        raise DepreciationError("years must be a positive integer")
    last_year = years if disposed_in_year is None else min(years, disposed_in_year)
    depreciable = cost_d - salvage_d
    annual = (depreciable / years).quantize(CENT, rounding=ROUND_HALF_UP)
    rows, accumulated = [], Decimal("0")
    for year in range(1, last_year + 1):
        amount = depreciable - accumulated if year == years else annual
        accumulated += amount
        rows.append(DepreciationRow(year, amount, accumulated, cost_d - accumulated))
    return rows


@dataclass(frozen=True)
class DisposalLine:
    account: str
    amount: Decimal  # debit positive, credit negative


@dataclass(frozen=True)
class Disposal:
    disposal_date: str
    net_book_value: Decimal
    gain_loss: Decimal  # positive gain, negative loss
    kind: str           # "gain", "loss" or "none"
    lines: tuple        # proposed entry; must still pass the common posting boundary


def dispose_asset(cost, accumulated, proceeds, disposal_date):
    """Gain or loss on disposal and the balanced proposed entry. Book basis only."""
    cost_d = _money(cost, "cost")
    accumulated_d = _money(accumulated, "accumulated depreciation")
    proceeds_d = _money(proceeds, "proceeds")
    if accumulated_d > cost_d:
        raise DepreciationError("accumulated depreciation cannot exceed cost")
    nbv = cost_d - accumulated_d
    gain_loss = proceeds_d - nbv
    kind = "gain" if gain_loss > 0 else "loss" if gain_loss < 0 else "none"
    lines = (DisposalLine("Cash", proceeds_d),
             DisposalLine("Accumulated Depreciation", accumulated_d),
             DisposalLine("Asset Cost", -cost_d),
             DisposalLine("Gain/Loss on Disposal", -gain_loss))
    return Disposal(disposal_date, nbv, gain_loss, kind, lines)
