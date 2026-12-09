"""Source-backed project estimate versus actual cost summaries."""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from .reports import SourcePosting
from .ar_ap import DocumentError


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
        self._cost_budgets = {}
        self._commitments = {}
        self._billing_events = {}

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

    def record_cost_budget(self, job_id, cost_code, amount, source_id):
        values = (job_id, cost_code, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise JobCostingError("Job, cost code, and budget source IDs are required.")
        job_key, code, source = (value.strip() for value in values)
        if job_key not in self._jobs:
            raise JobCostingError("Cost budget must reference a known job.")
        job_budgets = self._cost_budgets.get(job_key, {})
        if code in job_budgets or source in self._sources:
            raise JobCostingError("Cost code budget or source ID already exists.")
        value = _amount(amount, "Cost code budget")
        estimate = Decimal(self._jobs[job_key].estimated_cost)
        current_total = sum((entry["amount"] for entry in job_budgets.values()), Decimal("0"))
        if current_total + value > estimate:
            raise JobCostingError("Cost code budgets cannot exceed the job estimated cost.")
        self._cost_budgets.setdefault(job_key, {})[code] = {"amount": value, "source_id": source}
        self._sources.add(source)
        return MappingProxyType({"job_id": job_key, "cost_code": code,
                                 "amount": _format(value), "source_id": source})

    def record_commitment(self, commitment_id, job_id, cost_code, amount, source_id, *, committed_on):
        values = (commitment_id, job_id, cost_code, source_id)
        if any(not isinstance(value, str) or not value.strip() for value in values):
            raise JobCostingError("Commitment, job, cost code, and source IDs are required.")
        key, job_key, code, source = (value.strip() for value in values)
        if job_key not in self._jobs or key in self._commitments:
            raise JobCostingError("Commitment must reference a known job and unique commitment ID.")
        if source in self._sources or type(committed_on) is not date:
            raise JobCostingError("Commitment source must be unique and its date must be valid.")
        value = _amount(amount, "Committed amount")
        if value == 0:
            raise JobCostingError("Committed amount must be greater than zero.")
        self._commitments[key] = {
            "job_id": job_key, "cost_code": code, "amount": value,
            "source_id": source, "committed_on": committed_on, "billed": Decimal("0"),
            "bill_source_ids": set(),
        }
        self._sources.add(source)
        return MappingProxyType({"commitment_id": key, "job_id": job_key,
                                 "cost_code": code, "amount": _format(value),
                                 "source_id": source, "committed_on": committed_on.isoformat()})

    def record_purchase_order(self, ar_ap_book, document_id, *, committed_on):
        if not callable(getattr(ar_ap_book, "document_snapshot", None)):
            raise JobCostingError("A/R and A/P document book is required.")
        try:
            order = ar_ap_book.document_snapshot(document_id)
        except DocumentError as error:
            raise JobCostingError("Purchase order document could not be loaded.") from error
        if (order.kind != "purchase_order" or not order.project_id or not order.cost_code or
                not order.source_id):
            raise JobCostingError("Purchase order must have source, job, and cost-code assignments.")
        result = self.record_commitment(order.document_id, order.project_id, order.cost_code,
                                        order.original_amount, order.source_id,
                                        committed_on=committed_on)
        self._commitments[order.document_id]["vendor_id"] = order.counterparty_id
        return result

    def record_bill_against_purchase_order(self, ar_ap_book, bill_id, purchase_order_id, *, billed_on):
        if not callable(getattr(ar_ap_book, "document_snapshot", None)):
            raise JobCostingError("A/R and A/P document book is required.")
        try:
            bill = ar_ap_book.document_snapshot(bill_id)
            order = ar_ap_book.document_snapshot(purchase_order_id)
        except DocumentError as error:
            raise JobCostingError("Bill or purchase-order document could not be loaded.") from error
        if bill.kind != "bill" or order.kind != "purchase_order":
            raise JobCostingError("Vendor bill and purchase order documents are required.")
        commitment = self._commitments.get(order.document_id)
        if commitment is None:
            raise JobCostingError("Purchase order must be recorded as a job commitment first.")
        if (bill.project_id != commitment["job_id"] or bill.cost_code != commitment["cost_code"] or
                bill.counterparty_id != commitment.get("vendor_id") or not bill.source_id):
            raise JobCostingError("Bill vendor, job, and cost code must match the purchase order.")
        return self.apply_commitment(order.document_id, bill.original_amount, bill.source_id,
                                     billed_on=billed_on)

    def apply_commitment(self, commitment_id, amount, source_id, *, billed_on):
        key = commitment_id.strip() if isinstance(commitment_id, str) else commitment_id
        if not isinstance(key, str) or key not in self._commitments:
            raise JobCostingError("Known commitment ID is required.")
        if not isinstance(source_id, str) or not source_id.strip() or type(billed_on) is not date:
            raise JobCostingError("Bill source ID and billed date are required.")
        source = source_id.strip()
        value = _amount(amount, "Billed commitment amount")
        if value == 0:
            raise JobCostingError("Billed commitment amount must be greater than zero.")
        commitment = self._commitments[key]
        previous = self._billing_events.get(source)
        if previous is not None:
            if previous["commitment_id"] != key or previous["amount"] != value or previous["billed_on"] != billed_on:
                raise JobCostingError("Bill source was already applied with different commitment details.")
            return _format(previous["remaining_after"])
        if source in self._sources or billed_on < commitment["committed_on"]:
            raise JobCostingError("Bill source must be unique and cannot predate its commitment.")
        if commitment["billed"] + value > commitment["amount"]:
            raise JobCostingError("Billed amount cannot exceed the remaining commitment.")
        remaining = commitment["amount"] - commitment["billed"] - value
        commitment["billed"] += value
        commitment["bill_source_ids"].add(source)
        self._sources.add(source)
        self._billing_events[source] = {"commitment_id": key, "amount": value,
                                        "billed_on": billed_on, "remaining_after": remaining}
        return _format(remaining)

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

        open_commitments = {}
        commitment_sources = set()
        for commitment in self._commitments.values():
            if commitment["job_id"] != estimate.job_id or commitment["committed_on"] > period_end:
                continue
            billed_by_period_end = sum(
                (event["amount"] for source in commitment["bill_source_ids"]
                 if (event := self._billing_events[source])["billed_on"] <= period_end),
                Decimal("0"))
            remaining = commitment["amount"] - billed_by_period_end
            if remaining <= 0:
                continue
            code = commitment["cost_code"]
            open_commitments[code] = open_commitments.get(code, Decimal("0")) + remaining
            commitment_sources.add(commitment["source_id"])
            commitment_sources.update(
                source for source in commitment["bill_source_ids"]
                if self._billing_events[source]["billed_on"] <= period_end)

        actual_profit = revenue - cost
        open_commitment_total = sum(open_commitments.values(), Decimal("0"))
        projected_cost = cost + open_commitment_total
        budget_rows = self._cost_budgets.get(estimate.job_id, {})
        estimated_by_code = {code: entry["amount"] for code, entry in budget_rows.items()}
        budgeted_total = sum(estimated_by_code.values(), Decimal("0"))
        residual_estimate = Decimal(estimate.estimated_cost) - budgeted_total
        if residual_estimate:
            estimated_by_code["uncoded"] = estimated_by_code.get("uncoded", Decimal("0")) + residual_estimate
        variance_codes = set(estimated_by_code) | set(costs_by_code) | set(open_commitments)
        cost_variance_by_code = {
            code: estimated_by_code.get(code, Decimal("0")) - costs_by_code.get(code, Decimal("0"))
            for code in variance_codes
        }
        projected_variance_by_code = {
            code: estimated_by_code.get(code, Decimal("0")) - costs_by_code.get(code, Decimal("0")) -
                  open_commitments.get(code, Decimal("0"))
            for code in variance_codes
        }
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
            "estimated_cost_by_code": MappingProxyType({key: _format(value)
                                                          for key, value in sorted(estimated_by_code.items())}),
            "cost_variance_by_code": MappingProxyType({key: _format(value)
                                                         for key, value in sorted(cost_variance_by_code.items())}),
            "projected_cost_variance_by_code": MappingProxyType({key: _format(value)
                                                                  for key, value in sorted(projected_variance_by_code.items())}),
            "budget_source_ids": tuple(sorted(entry["source_id"] for entry in budget_rows.values())),
            "open_commitment_total": _format(open_commitment_total),
            "projected_cost": _format(projected_cost),
            "projected_cost_variance": _format(Decimal(estimate.estimated_cost) - projected_cost),
            "actual_profit": _format(actual_profit),
            "cost_by_code": MappingProxyType({key: _format(value)
                                               for key, value in sorted(costs_by_code.items())}),
            "source_ids": tuple(sorted(source_ids)),
            "open_commitments_by_code": MappingProxyType({key: _format(value)
                                                            for key, value in sorted(open_commitments.items())}),
            "commitment_source_ids": tuple(sorted(commitment_sources)),
        })
