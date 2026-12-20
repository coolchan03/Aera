"""Jobs and projects: records group "jobs" holding {"jobs": [...], "costs": [...]}.

Jobs keep a name, customer, status, dates, contract amount and note. Cost entries belong to
one job and carry a date, category, amount and billable/invoiced flags. Money is exact
Decimal, stored as strings. Summaries are computed on read. Nothing here posts to the ledger.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from aera.company_records import load_state, update_group

GROUP = "jobs"
JOB_FIELDS = ("job_id", "name", "customer", "status", "start_date", "end_date", "contract_amount", "note")
COST_FIELDS = ("cost_id", "job_id", "date", "category", "amount", "description", "billable", "invoiced")
STATUSES = ("open", "closed")
CENT = Decimal("0.01")


class JobStoreError(ValueError):
    """Refused with a reason. Nothing was written when this is raised."""


def _text(value, label, limit=200, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise JobStoreError(f"{label} must be text.")
    text = value.strip()
    if required and not text:
        raise JobStoreError(f"{label} is required.")
    if len(text) > limit:
        raise JobStoreError(f"{label} must be at most {limit} characters.")
    return text


def _money(value, label, *, positive=False):
    if isinstance(value, bool):
        raise JobStoreError(f"{label} must be a number with at most two decimal places.")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise JobStoreError(f"{label} must be a number with at most two decimal places.") from None
    if not number.is_finite() or number.as_tuple().exponent < -2:
        raise JobStoreError(f"{label} must be a number with at most two decimal places.")
    if positive and number <= 0:
        raise JobStoreError(f"{label} must be greater than zero.")
    if not positive and number < 0:
        raise JobStoreError(f"{label} cannot be negative.")
    return number.quantize(CENT)


def _iso(value, label):
    if not isinstance(value, str):
        raise JobStoreError(f"{label} must be an ISO date (YYYY-MM-DD).")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise JobStoreError(f"{label} must be an ISO date (YYYY-MM-DD).") from None


def _flag(value, label):
    if not isinstance(value, bool):
        raise JobStoreError(f"{label} must be true or false.")
    return value


def make_job(fields, job_id=None):
    """Validate one job record from input fields or a full saved record."""
    if not isinstance(fields, dict):
        raise JobStoreError("A job record must be an object.")
    status = fields.get("status", "open")
    if status not in STATUSES:
        raise JobStoreError("Status must be open or closed.")
    start = _iso(fields.get("start_date"), "Start date")
    end_raw = fields.get("end_date", "")
    end = _iso(end_raw, "End date") if end_raw not in (None, "") else ""
    if end and end < start:
        raise JobStoreError("End date cannot be before the start date.")
    return {
        "job_id": job_id or str(uuid4().hex),
        "name": _text(fields.get("name"), "Name", required=True),
        "customer": _text(fields.get("customer"), "Customer"),
        "status": status,
        "start_date": start,
        "end_date": end,
        "contract_amount": _money(fields.get("contract_amount", "0"), "Contract amount"),
        "note": _text(fields.get("note"), "Note", 500),
    }


def make_cost(fields, cost_id=None):
    """Validate one cost entry from input fields or a full saved record."""
    if not isinstance(fields, dict):
        raise JobStoreError("A cost entry must be an object.")
    job_id = _text(fields.get("job_id"), "Job", 128, required=True)
    return {
        "cost_id": cost_id or str(uuid4().hex),
        "job_id": job_id,
        "date": _iso(fields.get("date"), "Date"),
        "category": _text(fields.get("category"), "Category", 100, required=True),
        "amount": _money(fields.get("amount"), "Amount", positive=True),
        "description": _text(fields.get("description"), "Description", 300),
        "billable": _flag(fields.get("billable", False), "Billable"),
        "invoiced": _flag(fields.get("invoiced", False), "Invoiced"),
    }


def _encode(jobs, costs):
    def job_out(job):
        item = {key: job[key] for key in JOB_FIELDS if key != "contract_amount"}
        item["contract_amount"] = format(job["contract_amount"], "f")
        return item

    def cost_out(cost):
        item = {key: cost[key] for key in COST_FIELDS if key != "amount"}
        item["amount"] = format(cost["amount"], "f")
        return item

    return {"jobs": [job_out(job) for job in jobs], "costs": [cost_out(cost) for cost in costs]}


def _decode(raw):
    if not isinstance(raw, dict) or set(raw) != {"jobs", "costs"}:
        raise JobStoreError("Saved jobs data must hold exactly jobs and costs lists.")
    if not isinstance(raw["jobs"], list) or not isinstance(raw["costs"], list):
        raise JobStoreError("Saved jobs data must hold exactly jobs and costs lists.")
    jobs = []
    seen = set()
    for item in raw["jobs"]:
        if not isinstance(item, dict) or set(item) != set(JOB_FIELDS):
            raise JobStoreError("A saved job has missing or unknown fields.")
        job = make_job(item, item.get("job_id"))
        if not isinstance(item.get("contract_amount"), str):
            raise JobStoreError("A saved job contract amount is not stored as text.")
        if job["job_id"] in seen:
            raise JobStoreError("Saved jobs contain a duplicate id.")
        seen.add(job["job_id"])
        normalized = dict(job)
        normalized["contract_amount"] = format(job["contract_amount"], "f")
        if normalized != item:
            raise JobStoreError("A saved job is not normalized.")
        jobs.append(job)
    costs = []
    seen_costs = set()
    for item in raw["costs"]:
        if not isinstance(item, dict) or set(item) != set(COST_FIELDS):
            raise JobStoreError("A saved cost entry has missing or unknown fields.")
        cost = make_cost(item, item.get("cost_id"))
        if not isinstance(item.get("amount"), str):
            raise JobStoreError("A saved cost amount is not stored as text.")
        if cost["job_id"] not in seen:
            raise JobStoreError("A saved cost entry refers to a job that does not exist.")
        if cost["cost_id"] in seen_costs:
            raise JobStoreError("Saved cost entries contain a duplicate id.")
        seen_costs.add(cost["cost_id"])
        normalized = dict(cost)
        normalized["amount"] = format(cost["amount"], "f")
        if normalized != item:
            raise JobStoreError("A saved cost entry is not normalized.")
        costs.append(cost)
    return tuple(jobs), tuple(costs)


def _load(store):
    raw = load_state(store).get(GROUP, {"jobs": [], "costs": []})
    return _decode(raw)


def _store(store, jobs, costs):
    update_group(store, GROUP, dict, lambda _old: (_encode(jobs, costs), None))


def list_jobs(store):
    """Saved jobs in saved order."""
    return _load(store)[0]


def list_costs(store, job_id=None):
    """Saved cost entries, for one job when job_id is given, in saved order."""
    costs = _load(store)[1]
    if job_id is None:
        return costs
    return tuple(cost for cost in costs if cost["job_id"] == job_id)


def _find_job(jobs, job_id):
    for job in jobs:
        if job["job_id"] == job_id:
            return job
    return None


def add_job(store, fields):
    """Add one job and return it."""
    job = make_job(fields)
    jobs, costs = _load(store)
    _store(store, jobs + (job,), costs)
    return job


def update_job(store, job_id, fields):
    """Replace one job's fields. The job id never changes."""
    jobs, costs = _load(store)
    if _find_job(jobs, job_id) is None:
        raise JobStoreError(f"No saved job with id {job_id!r}. Nothing was changed.")
    job = make_job(fields, job_id)
    _store(store, tuple(job if item["job_id"] == job_id else item for item in jobs), costs)
    return job


def set_job_status(store, job_id, status):
    """Open or close one job."""
    if status not in STATUSES:
        raise JobStoreError("Status must be open or closed.")
    jobs, costs = _load(store)
    current = _find_job(jobs, job_id)
    if current is None:
        raise JobStoreError(f"No saved job with id {job_id!r}. Nothing was changed.")
    fields = {key: current[key] for key in JOB_FIELDS if key != "job_id"}
    fields["status"] = status
    job = make_job(fields, job_id)
    _store(store, tuple(job if item["job_id"] == job_id else item for item in jobs), costs)
    return job


def remove_job(store, job_id):
    """Remove a job that has no cost entries. Refuses when costs exist."""
    jobs, costs = _load(store)
    if _find_job(jobs, job_id) is None:
        raise JobStoreError(f"No saved job with id {job_id!r}. Nothing was removed.")
    count = sum(1 for cost in costs if cost["job_id"] == job_id)
    if count:
        raise JobStoreError(f"This job has {count} cost entries. Remove those costs first.")
    _store(store, tuple(job for job in jobs if job["job_id"] != job_id), costs)
    return True


def add_cost(store, fields):
    """Add one cost entry to an existing job and return it."""
    cost = make_cost(fields)
    jobs, costs = _load(store)
    if _find_job(jobs, cost["job_id"]) is None:
        raise JobStoreError("Choose a job that exists in this company. Nothing was saved.")
    _store(store, jobs, costs + (cost,))
    return cost


def _find_cost(costs, cost_id):
    for cost in costs:
        if cost["cost_id"] == cost_id:
            return cost
    return None


def remove_cost(store, cost_id):
    """Remove one cost entry."""
    jobs, costs = _load(store)
    if _find_cost(costs, cost_id) is None:
        raise JobStoreError(f"No saved cost entry with id {cost_id!r}. Nothing was removed.")
    _store(store, jobs, tuple(cost for cost in costs if cost["cost_id"] != cost_id))
    return True


def mark_cost_invoiced(store, cost_id, invoiced=True):
    """Set the invoiced flag on a billable cost entry and return it."""
    invoiced = _flag(invoiced, "Invoiced")
    jobs, costs = _load(store)
    cost = _find_cost(costs, cost_id)
    if cost is None:
        raise JobStoreError(f"No saved cost entry with id {cost_id!r}. Nothing was changed.")
    if invoiced and not cost["billable"]:
        raise JobStoreError("Only a billable cost entry can be marked invoiced.")
    updated = dict(cost)
    updated["invoiced"] = invoiced
    _store(store, jobs, tuple(updated if item["cost_id"] == cost_id else item for item in costs))
    return updated


def job_ledger(store, job_id):
    """A JobLedger built from this job's saved cost records, for job-cost reports and links to
    inventory or material issues. Refuses an unknown job."""
    from aera.job_costing import JobCostError, ledger_from_costs
    if _find_job(_load(store)[0], job_id) is None:
        raise JobStoreError(f"No saved job with id {job_id!r}.")
    try:
        return ledger_from_costs(list_costs(store, job_id), job_id=job_id)
    except JobCostError as error:
        raise JobStoreError(str(error)) from None


def job_summary(store, job_id):
    """Cost totals, category totals, billable and uninvoiced totals, contract and margin."""
    jobs, costs = _load(store)
    job = _find_job(jobs, job_id)
    if job is None:
        raise JobStoreError(f"No saved job with id {job_id!r}.")
    mine = [cost for cost in costs if cost["job_id"] == job_id]
    by_category = {}
    for cost in mine:
        by_category[cost["category"]] = by_category.get(cost["category"], Decimal("0.00")) + cost["amount"]
    total = sum((cost["amount"] for cost in mine), Decimal("0.00"))
    billable = sum((cost["amount"] for cost in mine if cost["billable"]), Decimal("0.00"))
    uninvoiced = sum((cost["amount"] for cost in mine if cost["billable"] and not cost["invoiced"]),
                     Decimal("0.00"))
    return {
        "total_cost": total,
        "by_category": {key: by_category[key] for key in sorted(by_category)},
        "billable_total": billable,
        "uninvoiced_billable_total": uninvoiced,
        "contract_amount": job["contract_amount"],
        "margin": job["contract_amount"] - total,
    }
