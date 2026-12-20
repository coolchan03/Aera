"""HOA owner ledgers: assessments, payments and explicit credit balances. Declared scope only."""
import csv
import io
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

    def units(self):
        return tuple(sorted({e.unit for e in self.entries}))


def statement_csv(ledger, unit, owner_name=""):
    """CSV owner statement from saved ledger entries. Exact cents, no reserve or association-law claim."""
    if not isinstance(ledger, OwnerLedger):
        raise HoaError("ledger must be an OwnerLedger")
    if not isinstance(unit, str) or not unit.strip():
        raise HoaError("a unit is required for an owner statement")
    unit = unit.strip()
    if not isinstance(owner_name, str):
        raise HoaError("owner name must be text")
    owner_name = owner_name.strip()
    if len(owner_name) > 200:
        raise HoaError("owner name must be at most 200 characters")
    rows = ledger.statement(unit)
    if not rows:
        raise HoaError(f"unknown unit {unit!r}")
    charges = sum((e.amount for e in rows if e.amount > 0), Decimal("0"))
    payments = sum((-e.amount for e in rows if e.amount < 0), Decimal("0"))
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["unit", "owner", "date_or_period", "kind", "reference",
                     "charge", "payment", "balance"])
    for entry in rows:
        charge = f"{entry.amount:.2f}" if entry.amount > 0 else ""
        payment = f"{-entry.amount:.2f}" if entry.amount < 0 else ""
        writer.writerow([unit, owner_name, entry.date_or_period, entry.kind, entry.reference,
                         charge, payment, f"{entry.running_balance:.2f}"])
    writer.writerow([unit, owner_name, "BALANCE", "", "", f"{charges:.2f}",
                     f"{payments:.2f}", f"{ledger.balance(unit):.2f}"])
    return buffer.getvalue()
