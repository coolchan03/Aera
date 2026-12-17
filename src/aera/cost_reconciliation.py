"""Tie inventory and job costs to the ordinary company books (M19.01).

Three pieces connect the subledgers to the general ledger:

* ``post_job_inventory_relief`` moves the exact FIFO cost of stock issued to a
  job out of the inventory asset account and into a job cost account through
  the shared posting boundary. Each issue source is claimed once, durably, in
  the inventory book, so the same issue can never be relieved by both an
  invoice and a job posting, and the posted job-cost split is tagged with the
  job and its cost code.
* ``reconcile_inventory_to_ledger`` compares the inventory book's FIFO value on
  a date with the inventory asset accounts in a company-ledger report and lists
  issues that no ledger posting has relieved yet.
* ``job_cost_postings`` and ``reconcile_job_costs`` read the report's ledger
  rows back through the split dimensions, feed them to the job-cost summary,
  and tie the job's materials cost to the stock issued to that job.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from types import MappingProxyType
from uuid import UUID

from .inventory import InventoryBook
from .job_costing import JobCostBook
from .models import PostingCommand, SplitInput
from .report_dimensions import ReportDimensionBook
from .reports import ReportSnapshot, SourcePosting

_CENT = Decimal("0.01")


class CostReconciliationError(ValueError):
    """Raised when subledger costs cannot be tied to the company books."""


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise CostReconciliationError(f"{label} is required.")
    return value.strip()


def _money(value):
    return format(value.quantize(_CENT, rounding=ROUND_HALF_UP), "f")


def _day(value, label):
    if type(value) is not date:
        raise CostReconciliationError(f"{label} must be a calendar date.")
    return value


def _dated_movements(inventory_book):
    if not isinstance(inventory_book, InventoryBook):
        raise CostReconciliationError("An inventory book is required.")
    movements = inventory_book.movements
    if any(row.get("occurred_on") is None for row in movements):
        raise CostReconciliationError(
            "Every inventory movement needs a date before it can be tied to the ledger.")
    return movements


def _claimed_sources(inventory_book):
    claimed = {}
    for claim_id, source_ids in inventory_book.issue_relief_claims.items():
        for source_id in source_ids:
            claimed[source_id] = claim_id
    return claimed


def inventory_value_as_of(inventory_book, as_of):
    """Return FIFO quantity and value on hand at the end of ``as_of``.

    Receipts add their cost; issues remove the FIFO cost the inventory book
    assigned to them, so the value on the last movement date equals the book's
    own valuation.
    """
    day = _day(as_of, "Inventory date").isoformat()
    movements = _dated_movements(inventory_book)
    issue_costs = inventory_book.issue_costs_by_source()
    items = {}
    for row in movements:
        if row["occurred_on"] > day:
            continue
        item = items.setdefault(row["item_id"], {"quantity": Decimal("0"), "value": Decimal("0")})
        quantity = Decimal(row["quantity"])
        if row["kind"] == "receipt":
            item["quantity"] += quantity
            item["value"] += quantity * Decimal(row["unit_cost"])
        else:
            item["quantity"] -= quantity
            item["value"] -= Decimal(issue_costs[row["source_id"]]["cost"])
    total = sum((item["value"] for item in items.values()), Decimal("0"))
    return MappingProxyType({
        "as_of": day,
        "value": format(total, "f"),
        "items": MappingProxyType({
            item_id: MappingProxyType({"quantity_on_hand": format(values["quantity"], "f"),
                                       "value": format(values["value"], "f")})
            for item_id, values in sorted(items.items())}),
    })


def _report_rows(report, through):
    if not isinstance(report, ReportSnapshot):
        raise CostReconciliationError("A company-ledger report snapshot is required.")
    if report.filters:
        raise CostReconciliationError("Cost reconciliation needs an unfiltered ledger report.")
    if report.period_start is None or report.period_end is None:
        raise CostReconciliationError("The ledger report must cover a stated period.")
    if report.period_end < through:
        raise CostReconciliationError("The ledger report ends before the reconciliation date.")
    return [row for row in report.general_ledger if row["posted_on"] <= through.isoformat()]


def reconcile_inventory_to_ledger(report, inventory_book, *, inventory_account_ids, as_of):
    """Compare FIFO inventory on ``as_of`` with the ledger's inventory accounts.

    The report must start on or before the first inventory movement so every
    receipt and relief posted to the inventory accounts is inside it. Issues
    that no invoice or job posting has claimed are listed with their FIFO cost:
    the ledger still carries those costs, so they explain a ledger balance
    above the inventory book. A claim carries no ledger date, so an issue
    relieved by a posting dated after ``as_of`` shows in the unexplained
    difference rather than in the unrelieved list.
    """
    day = _day(as_of, "Reconciliation date")
    if (not isinstance(inventory_account_ids, (tuple, list, set, frozenset)) or
            not inventory_account_ids):
        raise CostReconciliationError("At least one inventory asset account is required.")
    accounts = {_text(account_id, "Inventory account ID") for account_id in inventory_account_ids}
    movements = _dated_movements(inventory_book)
    if movements:
        first = min(row["occurred_on"] for row in movements)
        report_start = getattr(report, "period_start", None)
        if report_start is not None and report_start.isoformat() > first:
            raise CostReconciliationError(
                "The ledger report must start on or before the first inventory movement.")
    rows = _report_rows(report, day)
    ledger = Decimal("0")
    ledger_sources = []
    for row in rows:
        if row["account_id"] in accounts:
            if row["account_type"] != "ASSET":
                raise CostReconciliationError("Inventory accounts must be asset accounts.")
            ledger += Decimal(row["amount"])
            ledger_sources.append(row["source_id"])
    book = inventory_value_as_of(inventory_book, day)
    claimed = _claimed_sources(inventory_book)
    issue_costs = inventory_book.issue_costs_by_source()
    unrelieved = []
    for row in movements:
        if row["kind"] != "issue" or row["occurred_on"] > day.isoformat():
            continue
        if row["source_id"] in claimed:
            continue
        unrelieved.append(MappingProxyType({
            "source_id": row["source_id"], "item_id": row["item_id"],
            "job_id": row.get("job_id"), "occurred_on": row["occurred_on"],
            "quantity": row["quantity"], "cost": issue_costs[row["source_id"]]["cost"]}))
    unrelieved_cost = sum((Decimal(item["cost"]) for item in unrelieved), Decimal("0"))
    difference = ledger - Decimal(book["value"])
    return MappingProxyType({
        "as_of": day.isoformat(),
        "ledger_balance": _money(ledger),
        "inventory_value": book["value"],
        "difference": format(difference, "f"),
        "tied": difference == 0,
        "unrelieved_issues": tuple(unrelieved),
        "unrelieved_cost": format(unrelieved_cost, "f"),
        "explained": difference == unrelieved_cost,
        "unexplained_difference": format(difference - unrelieved_cost, "f"),
        "relieved_source_ids": tuple(sorted(source for source in claimed
                                            if source in issue_costs and
                                            (issue_costs[source]["occurred_on"] or "") <= day.isoformat())),
        "ledger_source_ids": tuple(ledger_sources),
        "generation": report.generation,
        "book_hash": report.book_hash,
    })


def job_relief_claim_id(command_id):
    return f"job-relief:{_text(command_id, 'Command ID')}"


def job_inventory_relief_command(inventory_book, job_id, source_ids, *, command_id, company_id,
                                 posted_on, currency, job_cost_account_id,
                                 inventory_asset_account_id):
    """Build the balanced journal that moves issued FIFO cost into a job."""
    job = _text(job_id, "Job ID")
    command = _text(command_id, "Command ID")
    day = _day(posted_on, "Posting date")
    job_account = _text(job_cost_account_id, "Job cost account ID")
    inventory_account = _text(inventory_asset_account_id, "Inventory account ID")
    if job_account == inventory_account:
        raise CostReconciliationError("Job cost and inventory accounts must differ.")
    if (not isinstance(source_ids, (tuple, list)) or not source_ids or
            len({_text(item, "Issue source ID") for item in source_ids}) != len(source_ids)):
        raise CostReconciliationError("Job relief needs unique inventory issue source IDs.")
    sources = tuple(item.strip() for item in source_ids)
    movements = _dated_movements(inventory_book)
    by_source = {row["source_id"]: row for row in movements}
    issue_costs = inventory_book.issue_costs_by_source()
    total = Decimal("0")
    for source in sources:
        row = by_source.get(source)
        if row is None or row["kind"] != "issue":
            raise CostReconciliationError("Job relief references an unknown inventory issue.")
        if row.get("job_id") != job:
            raise CostReconciliationError("Every relieved issue must have been issued to this job.")
        if row["occurred_on"] > day.isoformat():
            raise CostReconciliationError("A job relief cannot be posted before its issue date.")
        cost = Decimal(issue_costs[source]["cost"])
        if cost <= 0 or cost.quantize(_CENT) != cost:
            raise CostReconciliationError("FIFO issue cost must be positive and exact to cents.")
        total += cost
    amount = format(total, ".2f")
    splits = (SplitInput(job_account, amount, f"Job {job} materials from inventory"),
              SplitInput(inventory_account, format(-total, ".2f"),
                         f"Job {job} inventory relieved"))
    return PostingCommand(command, _text(company_id, "Company ID"), day.isoformat(),
                          _text(currency, "Currency"), f"Job {job} inventory issues", splits)


def post_job_inventory_relief(service, path, inventory_book, job_id, source_ids, *, command_id,
                              posted_on, job_cost_account_id, inventory_asset_account_id,
                              expected_generation, actor, approved=False, permissions=None,
                              encryption_password=None, dimension_book=None,
                              cost_code="materials", dimension_actor=None):
    """Post a job's inventory issues to the ledger and claim each issue once.

    The claim is checked before posting and saved before the ledger write, so a
    retry with the same command finishes the same posting, while any other
    invoice or job posting that tries to relieve the same issue is refused.
    With a dimension book, the job-cost split is tagged ``project`` = job and
    ``custom:cost_code`` = ``cost_code`` so job reports read it back.
    """
    from .inventory import InventoryError
    if not inventory_book.is_durable:
        raise CostReconciliationError("Job relief needs a durable inventory book.")
    snapshot, native = service.inspect(path, encryption_password=encryption_password,
                                       permissions=permissions)
    company_id = snapshot.metadata["company_id"]
    if inventory_book.book_id != company_id:
        raise CostReconciliationError("Inventory book does not belong to this company.")
    if dimension_book is not None:
        if not isinstance(dimension_book, ReportDimensionBook) or not dimension_book.is_durable:
            raise CostReconciliationError("Job cost tags need a durable dimension book.")
        if dimension_book.company_id != company_id:
            raise CostReconciliationError("Dimension book does not belong to this company.")
        if dimension_actor is None:
            raise CostReconciliationError("Tagging the job cost needs the reviewer's permissions.")
        code = _text(cost_code, "Cost code")
    account_types = {account.account_id: account.account_type for account in native.book.accounts}
    if account_types.get(_text(job_cost_account_id, "Job cost account ID")) != "EXPENSE":
        raise CostReconciliationError("The job cost account must be an expense account.")
    if account_types.get(_text(inventory_asset_account_id, "Inventory account ID")) != "ASSET":
        raise CostReconciliationError("The inventory account must be an asset account.")
    command = job_inventory_relief_command(
        inventory_book, job_id, source_ids, command_id=command_id, company_id=company_id,
        posted_on=posted_on, currency=snapshot.metadata["currency"],
        job_cost_account_id=job_cost_account_id,
        inventory_asset_account_id=inventory_asset_account_id)
    validated = service.validate(path, command, encryption_password=encryption_password,
                                 permissions=permissions)
    claim_id = job_relief_claim_id(command_id)
    sources = tuple(item.strip() for item in source_ids)
    try:
        inventory_book.validate_invoice_cogs_claim(claim_id, sources, validated.request_hash)
        inventory_book.claim_invoice_cogs(claim_id, sources, validated.request_hash)
    except InventoryError as error:
        raise CostReconciliationError(f"Job relief source claim failed: {error}") from error
    receipt = service.post(path, command, expected_generation=expected_generation, actor=actor,
                           approved=approved, encryption_password=encryption_password,
                           permissions=permissions)
    if dimension_book is not None:
        _, posted = service.inspect(path, encryption_password=encryption_password,
                                    permissions=permissions)
        transaction_key = UUID(receipt.native_transaction_id).hex
        transaction = next((item for item in posted.details.get("transactions", ())
                            if UUID(item["id"]).hex == transaction_key), None)
        if transaction is None:
            raise CostReconciliationError("Posted job relief is missing from the ledger.")
        job_splits = [split for split in transaction["splits"]
                      if split["account_id"] == job_cost_account_id.strip()]
        if len(job_splits) != 1:
            raise CostReconciliationError("Posted job relief must have one job cost split.")
        source_id = f"{claim_id}:dimensions"
        if not any(row["source_id"] == source_id for row in dimension_book.assignments):
            dimension_book.assign_split(
                job_splits[0]["id"], {"project": job_id.strip(), "custom:cost_code": code},
                posted_on, source_id=source_id, actor=dimension_actor)
    return receipt


def _split_id(source_id):
    marker = ":split:"
    if marker in source_id:
        return source_id.rsplit(marker, 1)[-1]
    return source_id.rpartition(":")[2]


def job_cost_postings(report, dimension_book, *, cost_code_dimension="custom:cost_code"):
    """Turn tagged ledger report rows into job-cost source postings."""
    if not isinstance(report, ReportSnapshot):
        raise CostReconciliationError("A company-ledger report snapshot is required.")
    if not isinstance(dimension_book, ReportDimensionBook):
        raise CostReconciliationError("A report dimension book is required.")
    code_key = _text(cost_code_dimension, "Cost code dimension")
    postings = []
    for row in report.general_ledger:
        posted_on = date.fromisoformat(row["posted_on"])
        dimensions = dimension_book.dimensions_for_split(_split_id(row["source_id"]), posted_on)
        project = dimensions.get("project")
        if not project:
            continue
        tags = {"project": project}
        if dimensions.get(code_key):
            tags["cost_code"] = dimensions[code_key]
        postings.append(SourcePosting(row["account_id"], row["account_type"], row["amount"],
                                      posted_on, row["source_id"], row["basis"], dimensions=tags))
    return tuple(postings)


def reconcile_job_costs(report, dimension_book, job_book, inventory_book, job_id, *,
                        period_start, period_end, materials_cost_code="materials",
                        cost_code_dimension="custom:cost_code"):
    """Summarize a job from the ledger and tie its materials to issued stock.

    The job's ledger materials cost (expense rows tagged with the job and the
    materials cost code) must equal the FIFO cost of stock issued to the job in
    the same period. Issues not yet relieved to the job explain a shortfall.
    """
    if not isinstance(job_book, JobCostBook):
        raise CostReconciliationError("A job cost book is required.")
    start = _day(period_start, "Period start")
    end = _day(period_end, "Period end")
    if start > end:
        raise CostReconciliationError("Job period must be a valid date range.")
    job = _text(job_id, "Job ID")
    code = _text(materials_cost_code, "Materials cost code")
    _report_rows(report, end)
    if report.period_start > start:
        raise CostReconciliationError("The ledger report starts after the job period.")
    postings = job_cost_postings(report, dimension_book, cost_code_dimension=cost_code_dimension)
    summary = job_book.summarize(job, postings, basis=report.basis,
                                 period_start=start, period_end=end)
    ledger_materials = Decimal(summary["cost_by_code"].get(code, "0"))
    movements = _dated_movements(inventory_book)
    issue_costs = inventory_book.issue_costs_by_source()
    claimed = _claimed_sources(inventory_book)
    issued = Decimal("0")
    unrelieved = []
    for row in movements:
        if (row["kind"] != "issue" or row.get("job_id") != job or
                not start.isoformat() <= row["occurred_on"] <= end.isoformat()):
            continue
        cost = Decimal(issue_costs[row["source_id"]]["cost"])
        issued += cost
        if not claimed.get(row["source_id"], "").startswith("job-relief:"):
            unrelieved.append(MappingProxyType({
                "source_id": row["source_id"], "item_id": row["item_id"],
                "occurred_on": row["occurred_on"], "quantity": row["quantity"],
                "cost": format(cost, "f")}))
    unrelieved_cost = sum((Decimal(item["cost"]) for item in unrelieved), Decimal("0"))
    difference = ledger_materials - issued
    return MappingProxyType({
        "job_id": job,
        "summary": summary,
        "ledger_materials_cost": _money(ledger_materials),
        "issued_inventory_cost": format(issued, "f"),
        "difference": format(difference, "f"),
        "tied": difference == 0,
        "unrelieved_issues": tuple(unrelieved),
        "unrelieved_cost": format(unrelieved_cost, "f"),
        "explained": difference == -unrelieved_cost,
        "generation": report.generation,
        "book_hash": report.book_hash,
    })
