"""Fund and restriction tracking (nonprofit-style). Pure logic; declared scope only, no GAAP/GASB compliance claim."""
from dataclasses import dataclass, replace, field
from decimal import Decimal


class FundError(ValueError):
    pass


@dataclass(frozen=True)
class Movement:
    kind: str       # "receipt" or "release"
    fund: str
    counter_fund: str
    amount: Decimal
    source: str = ""    # who/what the money came from (receipts)
    purpose: str = ""   # why it was released (releases)
    approved_by: str = ""


@dataclass(frozen=True)
class FundLedger:
    balances: tuple = field(default=())      # ((fund, Decimal), ...)
    restrictions: tuple = field(default=())  # ((fund, restriction text or ""), ...)
    history: tuple = field(default=())

    def _map(self):
        return dict(self.balances)

    def balance(self, fund):
        return self._map().get(fund, Decimal("0"))

    def is_restricted(self, fund):
        return bool(dict(self.restrictions).get(fund))

    def total(self, restricted):
        return sum((b for f, b in self.balances if self.is_restricted(f) == restricted), Decimal("0"))

    def receive(self, fund, amount, restricted, source, restriction=""):
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise FundError("amount must be a positive finite Decimal")
        if restricted and not restriction.strip():
            raise FundError("a restricted fund requires a stated restriction")
        if fund in dict(self.restrictions) and self.is_restricted(fund) != restricted:
            raise FundError(f"fund {fund!r} cannot change restriction class")
        balances = self._map()
        balances[fund] = balances.get(fund, Decimal("0")) + amount
        restrictions = dict(self.restrictions)
        restrictions.setdefault(fund, restriction if restricted else "")
        return replace(self, balances=tuple(balances.items()), restrictions=tuple(restrictions.items()),
                       history=self.history + (Movement("receipt", fund, "", amount, source=source),))

    def release(self, from_fund, to_fund, amount, purpose, approved_by):
        if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
            raise FundError("amount must be a positive finite Decimal")
        if not purpose.strip() or not approved_by.strip():
            raise FundError("a release requires a purpose and a named approver")
        if not self.is_restricted(from_fund) or self.is_restricted(to_fund):
            raise FundError("a release moves from a restricted fund to an unrestricted fund")
        if amount > self.balance(from_fund):
            raise FundError("release exceeds the restricted balance")
        balances = self._map()
        balances[from_fund] -= amount
        balances[to_fund] = balances.get(to_fund, Decimal("0")) + amount
        return replace(self, balances=tuple(balances.items()),
                       history=self.history + (Movement("release", from_fund, to_fund, amount, purpose=purpose, approved_by=approved_by),))


RESTRICTIONS = ("unrestricted", "temporarily_restricted", "permanently_restricted")


@dataclass(frozen=True)
class FundDefinition:
    """Caller-supplied fund definition with its restriction class."""
    fund_id: str
    name: str
    restriction: str

    def __post_init__(self):
        if not self.fund_id or not self.name:
            raise FundError("fund_id and name are required")
        if self.restriction not in RESTRICTIONS:
            raise FundError(f"unknown restriction class {self.restriction!r}")


@dataclass(frozen=True)
class FundLine:
    fund_id: str
    amount: Decimal


@dataclass(frozen=True)
class FundBalances:
    by_fund: dict
    total: Decimal


@dataclass(frozen=True)
class Reserve:
    reserve_id: str
    fund_id: str
    amount: Decimal
    purpose: str

    def __post_init__(self):
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount <= 0:
            raise FundError("reserve amount must be a positive finite Decimal")
        if not self.purpose:
            raise FundError("reserve purpose is required")


@dataclass(frozen=True)
class ReserveCheck:
    reserved_by_fund: dict
    available_by_fund: dict
    shortfall_by_fund: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.shortfall_by_fund


def _fund_index(funds):
    index = {}
    for fund in funds:
        if not isinstance(fund, FundDefinition):
            raise FundError("funds must be FundDefinition values")
        if fund.fund_id in index:
            raise FundError(f"duplicate fund {fund.fund_id}")
        index[fund.fund_id] = fund
    return index


def fund_balances(funds, lines):
    """Per-fund exact sums; a line for an unknown fund is rejected, never absorbed."""
    index = _fund_index(funds)
    by_fund = {fid: Decimal("0") for fid in index}
    for line in lines:
        if line.fund_id not in index:
            raise FundError(f"line references unknown fund {line.fund_id!r}")
        if not isinstance(line.amount, Decimal) or not line.amount.is_finite():
            raise FundError("fund line amount must be a finite Decimal")
        by_fund[line.fund_id] += line.amount
    return FundBalances(by_fund, sum(by_fund.values(), Decimal("0")))


def restriction_totals(funds, balances):
    index = _fund_index(funds)
    totals = {r: Decimal("0") for r in RESTRICTIONS}
    for fid, amount in balances.by_fund.items():
        totals[index[fid].restriction] += amount
    return totals


def reserve_check(funds, balances, reserves):
    """Reserves against fund balances; shortfalls are reported exactly, not repaired."""
    index = _fund_index(funds)
    reserved = {fid: Decimal("0") for fid in index}
    for reserve in reserves:
        if reserve.fund_id not in index:
            raise FundError(f"reserve {reserve.reserve_id} references unknown fund {reserve.fund_id!r}")
        reserved[reserve.fund_id] += reserve.amount
    available = {fid: balances.by_fund.get(fid, Decimal("0")) - reserved[fid] for fid in index}
    shortfall = {fid: -value for fid, value in available.items() if value < 0}
    return ReserveCheck(reserved, available, shortfall)


@dataclass(frozen=True)
class GovernmentalReconciliation:
    governmental_total: Decimal
    reconciling_total: Decimal
    difference: Decimal

    @property
    def ties(self):
        return self.difference == 0


def reconcile_governmental_funds(funds, governmental, fund_totals, government_wide_total, reconciling_items):
    """Modified-accrual style tie-out with caller-supplied governmental fund IDs and reconciling
    items (for example capital assets, long-term debt). A difference is reported, never plugged.
    Scope is a reconciliation check only; no GASB rule is applied."""
    index = _fund_index(funds)
    total = Decimal("0")
    for fid in governmental:
        if fid not in index:
            raise FundError(f"governmental fund {fid!r} is not defined")
        total += _fund_amount(fund_totals.get(fid, Decimal("0")), fid)
    items = Decimal("0")
    for label, amount in reconciling_items.items():
        items += _fund_amount(amount, label)
    wide = _fund_amount(government_wide_total, "government_wide_total")
    return GovernmentalReconciliation(total, items, wide - (total + items))


def donor_restricted_report(funds, gifts):
    """Gifts are caller data: (donor_id, fund_id, amount). Totals are grouped by donor and by the
    restriction class of the receiving fund. Unknown funds and non-Decimal amounts are rejected."""
    index = _fund_index(funds)
    by_restriction = {r: Decimal("0") for r in RESTRICTIONS}
    by_donor = {}
    total = Decimal("0")
    for donor, fid, amount in gifts:
        if fid not in index:
            raise FundError(f"gift references unknown fund {fid!r}")
        amount = _fund_amount(amount, "gift amount")
        by_restriction[index[fid].restriction] += amount
        by_donor[donor] = by_donor.get(donor, Decimal("0")) + amount
        total += amount
    return {"by_restriction": by_restriction, "by_donor": by_donor, "total": total}


def _fund_amount(value, name):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise FundError(f"{name} must be a finite Decimal")
    return value
