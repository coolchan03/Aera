"""HOA owner ledgers: assessments, payments and explicit credit balances. Declared scope only."""
from dataclasses import dataclass, replace, field
from decimal import Decimal


class HoaError(ValueError):
    pass


@dataclass(frozen=True)
class OwnerEntry:
    unit: str
    kind: str        # "assessment" or "payment"
    date_or_period: str
    amount: Decimal  # charges positive, payments negative
    reference: str
    running_balance: Decimal = Decimal("0")


def _amount(value):
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise HoaError("amount must be a positive finite Decimal")
    return value


@dataclass(frozen=True)
class OwnerLedger:
    entries: tuple = field(default=())

    def balance(self, unit):
        return sum((e.amount for e in self.entries if e.unit == unit), Decimal("0"))

    def credit_balance(self, unit):
        return max(-self.balance(unit), Decimal("0"))

    def total_receivable(self):
        units = {e.unit for e in self.entries}
        return sum((max(self.balance(u), Decimal("0")) for u in units), Decimal("0"))

    def assess(self, unit, period, amount, reference):
        _amount(amount)
        if any(e.unit == unit and e.kind == "assessment" and e.date_or_period == period for e in self.entries):
            raise HoaError(f"{unit} already assessed for {period}")
        return replace(self, entries=self.entries + (OwnerEntry(unit, "assessment", period, amount, reference),))

    def pay(self, unit, amount, date, reference):
        _amount(amount)
        if not any(e.unit == unit for e in self.entries):
            raise HoaError(f"unknown unit {unit!r}")
        return replace(self, entries=self.entries + (OwnerEntry(unit, "payment", date, -amount, reference),))

    def statement(self, unit):
        running, out = Decimal("0"), []
        for e in self.entries:
            if e.unit == unit:
                running += e.amount
                out.append(replace(e, running_balance=running))
        return out
