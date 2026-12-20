"""Job cost ledger and material issue valuation.

Every valuation result names its method. Methods are caller-declared (FIFO or weighted
average); this module does not choose one for the business. Money is exact Decimal.
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")
UNIT_PLACES = Decimal("0.0001")
METHODS = {
    "fifo": "FIFO (caller-declared)",
    "weighted_average": "weighted average (caller-declared)",
}


UNSUPPORTED_METHODS = {
    "lifo": "unsupported: LIFO is not implemented and is not claimed as a valid method",
    "specific_identification": "unsupported: specific identification is not implemented",
}


class JobCostError(ValueError):
    pass


def _exact(value, name, allow_negative=False):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise JobCostError(f"{name} must be a finite Decimal")
    if not allow_negative and value < 0:
        raise JobCostError(f"{name} must be non-negative")
    return value


@dataclass(frozen=True)
class JobLedger:
    entries: tuple = field(default=())

    def add_cost(self, job_id, category, amount):
        if not job_id or not category:
            raise JobCostError("job_id and category are required")
        _exact(amount, "cost amount")
        return JobLedger(self.entries + ((job_id, category, amount),))

    def job_total(self, job_id):
        return sum((a for j, _, a in self.entries if j == job_id), Decimal("0"))

    def by_category(self, job_id):
        out = {}
        for j, category, amount in self.entries:
            if j == job_id:
                out[category] = out.get(category, Decimal("0")) + amount
        return out


@dataclass(frozen=True)
class MaterialIssue:
    method: str
    cost: Decimal
    remaining: tuple
    remaining_cost: Decimal


def ledger_from_costs(costs, job_id=None):
    """Build a JobLedger from saved cost records or (job_id, category, amount) tuples.

    Records may be job_store entries (mappings with job_id, category and Decimal/string amount)
    or plain triples. When job_id is given, costs for other jobs are validated and skipped.
    """
    ledger = JobLedger()
    for item in costs:
        if isinstance(item, dict):
            item_job, category, amount = item.get("job_id"), item.get("category"), item.get("amount")
        else:
            try:
                item_job, category, amount = item
            except (TypeError, ValueError):
                raise JobCostError("a saved cost needs job_id, category and amount") from None
        if not isinstance(item_job, str) or not item_job.strip():
            raise JobCostError("job_id is required")
        if isinstance(amount, str):
            try:
                amount = Decimal(amount)
            except Exception:
                raise JobCostError("cost amount must be a decimal number") from None
        if job_id is None or item_job == job_id:
            ledger = ledger.add_cost(item_job, category, amount)
    return ledger


def add_material_issue(ledger, job_id, issue, category="Materials"):
    """Link a MaterialIssue result to a job ledger as a cost entry, keeping its method visible
    through the caller's records. The issue cost is already cent-rounded by issue_material."""
    if not isinstance(ledger, JobLedger):
        raise JobCostError("ledger must be a JobLedger")
    if not isinstance(issue, MaterialIssue):
        raise JobCostError("issue must be a MaterialIssue result")
    return ledger.add_cost(job_id, category, issue.cost)


def issue_material(lots, quantity, method):
    """Issue quantity from lots of (quantity, unit_cost). Cost is cent-rounded half-up.
    FIFO consumes lots in the order given; weighted average uses the pooled unit cost."""
    if method in UNSUPPORTED_METHODS:
        raise JobCostError(UNSUPPORTED_METHODS[method])
    if method not in METHODS:
        raise JobCostError(f"unknown valuation method {method!r}")
    quantity = _exact(quantity, "quantity")
    if quantity <= 0:
        raise JobCostError("issue quantity must be positive")
    clean = []
    for qty, unit in lots:
        clean.append((_exact(qty, "lot quantity"), _exact(unit, "lot unit cost")))
    available = sum((q for q, _ in clean), Decimal("0"))
    if quantity > available:
        raise JobCostError(f"issue {quantity} exceeds available {available}")
    label = METHODS[method]
    if method == "fifo":
        need = quantity
        cost = Decimal("0")
        remaining = []
        for qty, unit in clean:
            take = min(need, qty)
            cost += take * unit
            need -= take
            if qty - take > 0:
                remaining.append((qty - take, unit))
        cost = cost.quantize(CENT, rounding=ROUND_HALF_UP)
        remaining_cost = sum((q * u for q, u in remaining), Decimal("0")).quantize(CENT, rounding=ROUND_HALF_UP)
        return MaterialIssue(label, cost, tuple(remaining), remaining_cost)
    pool_cost = sum((q * u for q, u in clean), Decimal("0"))
    unit = (pool_cost / available).quantize(UNIT_PLACES, rounding=ROUND_HALF_UP)
    cost = (quantity * unit).quantize(CENT, rounding=ROUND_HALF_UP)
    left_qty = available - quantity
    left_cost = pool_cost - cost
    remaining = ((left_qty, unit),) if left_qty > 0 else ()
    return MaterialIssue(label, cost, remaining, left_cost.quantize(CENT, rounding=ROUND_HALF_UP))
