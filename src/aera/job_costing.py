"""Source-backed project estimate versus actual cost summaries."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from .reports import SourcePosting


class JobCostingError(ValueError):
    pass


def _amount(value, label):
    if not isinstance(value, str):
        raise JobCostingError(f"{label} must be an exact decimal string.")
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise JobCostingError(f"{label} is invalid.") from error
    if not amount.is_finite() or amount < 0:
        raise JobCostingError(f"{label} must be finite and nonnegative.")
    return amount


def _format(value):
    return format(value, "f")


@dataclass(frozen=True)
class JobEstimate:
    job_id: str
    customer_id: str
    estimated_revenue: str
    estimated_cost: str
    source_id: str


class JobCostBook:
    """Keep reviewed job estimates and derive actuals from ledger postings."""

    def __init__(self):
        self._jobs = {}
        self._sources = set()

    def define_job(self, job_id, customer_id, estimated_revenue, estimated_cost, source_id):
        values = (job_id, customer_id, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise JobCostingError("Job, customer, and estimate source IDs are required.")
        key, customer, source = (value.strip() for value in values)
        if key in self._jobs or source in self._sources:
            raise JobCostingError("Job or estimate source ID already exists.")
        revenue = _amount(estimated_revenue, "Estimated revenue")
        cost = _amount(estimated_cost, "Estimated cost")
        estimate = JobEstimate(key, customer, _format(revenue), _format(cost), source)
        self._jobs[key] = estimate
        self._sources.add(source)
        return estimate

    def summarize(self, job_id, postings, *, basis, period_start, period_end):
        if not isinstance(job_id, str) or not job_id.strip() or job_id.strip() not in self._jobs:
            raise JobCostingError("Known job ID is required.")
        if not isinstance(basis, str) or basis not in {"cash", "accrual", "tax"}:
            raise JobCostingError("Reporting basis is unsupported.")
        if (type(period_start) is not date or type(period_end) is not date or
                period_start > period_end):
            raise JobCostingError("Job cost period must be a valid date range.")
        if not isinstance(postings, (tuple, list)):
            raise JobCostingError("Job postings must be a sequence of source postings.")

        estimate = self._jobs[job_id.strip()]
        revenue = Decimal("0")
        cost = Decimal("0")
        costs_by_code = {}
        source_ids = set()
        for posting in postings:
            if not isinstance(posting, SourcePosting):
                raise JobCostingError("Job postings must be source postings.")
            if posting.dimensions.get("project") != estimate.job_id:
                continue
            if not period_start <= posting.posted_on <= period_end:
                continue
            if posting.source_id in source_ids:
                raise JobCostingError("Job posting source IDs must be unique.")
            source_ids.add(posting.source_id)
            if posting.basis != basis:
                raise JobCostingError("Job postings must use one reporting basis.")
            amount = Decimal(posting.amount)
            if posting.account_type == "INCOME":
                revenue -= amount
            elif posting.account_type == "EXPENSE":
                code = posting.dimensions.get("cost_code", "uncoded").strip() or "uncoded"
                costs_by_code[code] = costs_by_code.get(code, Decimal("0")) + amount
                cost += amount

        actual_profit = revenue - cost
        return MappingProxyType({
            "job_id": estimate.job_id,
            "customer_id": estimate.customer_id,
            "basis": basis,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "estimate_source_id": estimate.source_id,
            "estimated_revenue": estimate.estimated_revenue,
            "actual_revenue": _format(revenue),
            "revenue_variance": _format(revenue - Decimal(estimate.estimated_revenue)),
            "estimated_cost": estimate.estimated_cost,
            "actual_cost": _format(cost),
            "cost_variance": _format(Decimal(estimate.estimated_cost) - cost),
            "actual_profit": _format(actual_profit),
            "cost_by_code": MappingProxyType({key: _format(value)
                                               for key, value in sorted(costs_by_code.items())}),
            "source_ids": tuple(sorted(source_ids)),
        })
