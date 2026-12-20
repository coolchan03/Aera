"""Idempotent ledger posting for group records (fund releases, HOA assessments and payments).

Every command goes through the common posting boundary (`post_and_record`), uses a deterministic
command id derived from the company and record id, and saves a posting record in group_records.
A repeated call with the same record id and content adds nothing; a reused id with other content
is refused. Account choices are caller-supplied; no accounting policy or tax treatment is invented.
"""
from dataclasses import replace
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from aera import group_store
from aera.company_records import load_state
from aera.group_store import GroupStoreError
from aera.hoa import OwnerLedger
from aera.intercompany import (Elimination, IntercompanyError, consolidate,
                               match_intercompany)
from aera.models import PostingCommand, SplitInput
from aera.postings import post_and_record
from aera.storage import CompanyStore


class GroupPostingError(ValueError):
    pass


def _text(value, label, limit=200, *, required=True):
    if not isinstance(value, str):
        raise GroupPostingError(f"{label} must be text")
    text = value.strip()
    if required and not text:
        raise GroupPostingError(f"{label} is required")
    if len(text) > limit:
        raise GroupPostingError(f"{label} must be at most {limit} characters")
    return text


def _account(value, label):
    return _text(value, label, 128)


def _money(value, label, *, positive=True):
    if isinstance(value, bool):
        raise GroupPostingError(f"{label} must be a number with at most two decimal places")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise GroupPostingError(f"{label} must be a number with at most two decimal places") from None
    if not number.is_finite() or number.as_tuple().exponent < -2:
        raise GroupPostingError(f"{label} must be a number with at most two decimal places")
    if positive and number <= 0:
        raise GroupPostingError(f"{label} must be greater than zero")
    return number.quantize(Decimal("0.01"))


def _night(value, label):
    if not isinstance(value, str):
        raise GroupPostingError(f"{label} must be an ISO date (YYYY-MM-DD)")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise GroupPostingError(f"{label} must be an ISO date (YYYY-MM-DD)") from None


def _amount_text(value):
    return f"{value:.2f}"


def _company_id(store):
    metadata = CompanyStore(store.path).read().metadata
    company_id = metadata.get("company_id")
    if not company_id:
        raise GroupPostingError("the company file has no company identity")
    return company_id


def _command_id(prefix, company_id, record_id):
    return str(uuid5(NAMESPACE_URL, f"aera-{prefix}:{company_id}:{record_id}"))


def _post(service, store, command, actor):
    if service is None:
        raise GroupPostingError("No ledger engine is available. Nothing was posted.")
    actor = _text(actor, "Actor", 200)
    try:
        return post_and_record(service, store.path, command, actor=actor)
    except Exception as error:
        raise GroupPostingError(f"Posting refused: {error}") from None


def _existing(store, section, record_id, request):
    record = group_store.get_posting_record(store, section, record_id)
    if record is None:
        return None
    if record.get("request") != request:
        raise GroupPostingError(
            f"{record_id!r} is already recorded with other content. Nothing was changed.")
    return {"posted": False, "already_posted": True, "record_id": record_id,
            "command_id": record["command_id"], "amount": Decimal(record["request"]["amount"]),
            "native_transaction_id": record.get("native_transaction_id", ""), "record": record}


def _record(request, command_id, receipt):
    return {"record_id": request["record_id"], "kind": request["kind"], "request": request,
            "command_id": command_id, "native_transaction_id": receipt.native_transaction_id,
            "posted": True}


def post_fund_release(store, release_id, from_fund_id, to_fund_id, amount, purpose, approved_by, *,
                      debit_account_id, credit_account_id, posted_on, service, actor="aera-groups"):
    """Post one release from a restricted fund to an unrestricted fund.

    The journal debits debit_account_id (the restricted fund's equity/release account) and
    credits credit_account_id (the unrestricted fund's equity account). Both accounts are typed
    by the caller; the release is refused unless the saved fund definitions say the source is
    restricted and the target is unrestricted.
    """
    release_id = _text(release_id, "Release id", 128)
    from_fund_id = _text(from_fund_id, "Source fund id", 128)
    to_fund_id = _text(to_fund_id, "Target fund id", 128)
    if from_fund_id == to_fund_id:
        raise GroupPostingError("a fund release needs two different funds")
    amount = _money(amount, "Release amount")
    purpose = _text(purpose, "Release purpose", 200)
    approved_by = _text(approved_by, "Approver", 200)
    debit_account_id = _account(debit_account_id, "Debit account")
    credit_account_id = _account(credit_account_id, "Credit account")
    if debit_account_id == credit_account_id:
        raise GroupPostingError("a fund release needs two different accounts")
    posted_on = _night(posted_on, "Posting date")
    try:
        funds = {fund.fund_id: fund for fund in group_store.list_funds(store)}
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    if from_fund_id not in funds or to_fund_id not in funds:
        raise GroupPostingError("fund release references a fund that is not saved in this company")
    if funds[from_fund_id].restriction == "unrestricted":
        raise GroupPostingError("the source fund is not restricted; there is no restriction to release")
    if funds[to_fund_id].restriction != "unrestricted":
        raise GroupPostingError("the target fund must be unrestricted")
    request = {"record_id": release_id, "kind": "fund_release", "from_fund_id": from_fund_id,
               "to_fund_id": to_fund_id, "amount": _amount_text(amount), "purpose": purpose,
               "approved_by": approved_by, "debit_account_id": debit_account_id,
               "credit_account_id": credit_account_id, "posted_on": posted_on}
    existing = _existing(store, "fund_releases", release_id, request)
    if existing is not None:
        return existing
    company_id = _company_id(store)
    command_id = _command_id("fund-release", company_id, release_id)
    command = PostingCommand(command_id, company_id, posted_on, "USD",
                             f"Fund release {from_fund_id} to {to_fund_id}: {purpose}",
                             (SplitInput(debit_account_id, _amount_text(amount)),
                              SplitInput(credit_account_id, "-" + _amount_text(amount))))
    receipt = _post(service, store, command, actor)
    record = _record(request, command_id, receipt)
    try:
        group_store.append_posting_record(store, "fund_releases", record)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return {"posted": True, "already_posted": False, "record_id": release_id,
            "command_id": command_id, "amount": amount,
            "native_transaction_id": receipt.native_transaction_id, "record": record}


def _hoa_request(kind, record_id, **fields):
    request = {"record_id": record_id, "kind": kind}
    request.update(fields)
    return request


def post_hoa_assessment(store, assessment_id, unit, period, amount, reference, *,
                        receivable_account_id, revenue_account_id, posted_on, service,
                        actor="aera-groups"):
    """Post one HOA assessment (debit receivable, credit revenue) and save it in the owner ledger."""
    assessment_id = _text(assessment_id, "Assessment id", 128)
    unit = _text(unit, "HOA unit", 128)
    period = _text(period, "HOA period", 64)
    amount = _money(amount, "Assessment amount")
    reference = _text(reference, "HOA reference", 200, required=False)
    receivable_account_id = _account(receivable_account_id, "Receivable account")
    revenue_account_id = _account(revenue_account_id, "Revenue account")
    if receivable_account_id == revenue_account_id:
        raise GroupPostingError("an assessment needs two different accounts")
    posted_on = _night(posted_on, "Posting date")
    request = _hoa_request("hoa_assessment", assessment_id, unit=unit, period=period,
                           amount=_amount_text(amount), reference=reference,
                           receivable_account_id=receivable_account_id,
                           revenue_account_id=revenue_account_id, posted_on=posted_on)
    existing = _existing(store, "hoa_postings", assessment_id, request)
    if existing is not None:
        return existing
    try:
        ledger = group_store.hoa_ledger(store)
        if any(e.kind == "assessment" and e.unit == unit and e.date_or_period == period
               for e in ledger.entries):
            raise GroupPostingError(f"{unit} already has a saved assessment for {period}")
        updated = ledger.assess(unit, period, amount, reference)
    except GroupPostingError:
        raise
    except Exception as error:
        raise GroupPostingError(str(error)) from None
    company_id = _company_id(store)
    command_id = _command_id("hoa-assessment", company_id, assessment_id)
    command = PostingCommand(command_id, company_id, posted_on, "USD",
                             f"HOA assessment: {unit} {period}",
                             (SplitInput(receivable_account_id, _amount_text(amount)),
                              SplitInput(revenue_account_id, "-" + _amount_text(amount))))
    receipt = _post(service, store, command, actor)
    record = _record(request, command_id, receipt)
    try:
        group_store.commit_hoa_posting(store, updated, record)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return {"posted": True, "already_posted": False, "record_id": assessment_id,
            "command_id": command_id, "amount": amount,
            "native_transaction_id": receipt.native_transaction_id, "record": record}


def post_hoa_payment(store, payment_id, unit, amount, paid_on, reference, *,
                     bank_account_id, receivable_account_id, service, actor="aera-groups"):
    """Post one HOA owner payment (debit bank, credit receivable) and save it in the owner ledger.
    An overpayment is kept as an explicit owner credit by the existing OwnerLedger rules."""
    payment_id = _text(payment_id, "Payment id", 128)
    unit = _text(unit, "HOA unit", 128)
    amount = _money(amount, "Payment amount")
    paid_on = _night(paid_on, "Payment date")
    reference = _text(reference, "HOA reference", 200, required=False)
    bank_account_id = _account(bank_account_id, "Bank account")
    receivable_account_id = _account(receivable_account_id, "Receivable account")
    if bank_account_id == receivable_account_id:
        raise GroupPostingError("an HOA payment needs two different accounts")
    request = _hoa_request("hoa_payment", payment_id, unit=unit, amount=_amount_text(amount),
                           paid_on=paid_on, reference=reference, bank_account_id=bank_account_id,
                           receivable_account_id=receivable_account_id)
    existing = _existing(store, "hoa_postings", payment_id, request)
    if existing is not None:
        return existing
    try:
        ledger = group_store.hoa_ledger(store)
        updated = ledger.pay(unit, amount, paid_on, reference)
    except Exception as error:
        raise GroupPostingError(str(error)) from None
    company_id = _company_id(store)
    command_id = _command_id("hoa-payment", company_id, payment_id)
    command = PostingCommand(command_id, company_id, paid_on, "USD",
                             f"HOA payment: {unit}",
                             (SplitInput(bank_account_id, _amount_text(amount)),
                              SplitInput(receivable_account_id, "-" + _amount_text(amount))))
    receipt = _post(service, store, command, actor)
    record = _record(request, command_id, receipt)
    try:
        group_store.commit_hoa_posting(store, updated, record)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return {"posted": True, "already_posted": False, "record_id": payment_id,
            "command_id": command_id, "amount": amount,
            "native_transaction_id": receipt.native_transaction_id, "record": record}


def linked_job_ledger(store, job_id, material_issues=()):
    """Build a JobLedger from saved job costs plus caller-supplied inventory issue costs.

    material_issues items are (job_id, category, amount) or mappings with those keys. A mapping
    may also be a MaterialIssue result plus job_id and optional category ('Materials'). The
    stored job must exist; costs for other jobs are validated and skipped.
    """
    from aera import job_store
    from aera.job_costing import JobCostError, JobLedger, MaterialIssue
    if not isinstance(job_id, str) or not job_id.strip():
        raise GroupPostingError("a job id is required")
    job_id = job_id.strip()
    try:
        jobs = {job["job_id"] for job in job_store.list_jobs(store)}
        costs = job_store.list_costs(store)
    except Exception as error:
        raise GroupPostingError(str(error)) from None
    if job_id not in jobs:
        raise GroupPostingError(f"job {job_id!r} is not saved in this company")
    ledger = JobLedger()
    for cost in costs:
        if cost["job_id"] == job_id:
            ledger = ledger.add_cost(job_id, cost["category"], cost["amount"])
    for item in material_issues:
        if isinstance(item, MaterialIssue):
            raise GroupPostingError("a MaterialIssue needs a job id; use a mapping with job_id")
        if isinstance(item, dict):
            issue_job = item.get("job_id")
            issue = item.get("issue")
            if issue is not None:
                if not isinstance(issue, MaterialIssue):
                    raise GroupPostingError("material issue mapping 'issue' must be a MaterialIssue")
                cost = issue.cost
            else:
                cost = item.get("amount")
            category = item.get("category", "Materials")
        else:
            try:
                issue_job, category, cost = item
            except (TypeError, ValueError):
                raise GroupPostingError(
                    "material issues must be (job_id, category, amount) or mappings") from None
        if issue_job not in jobs:
            raise GroupPostingError(f"material issue references unknown job {issue_job!r}")
        if not isinstance(cost, Decimal) or not cost.is_finite() or cost < 0:
            raise GroupPostingError("material issue cost must be a non-negative Decimal")
        if not isinstance(category, str) or not category.strip():
            raise GroupPostingError("material issue category is required")
        if issue_job == job_id:
            try:
                ledger = ledger.add_cost(job_id, category.strip(), cost)
            except JobCostError as error:
                raise GroupPostingError(str(error)) from None
    return ledger


def post_governmental_activity(store, activity_id, fund_id, kind, amount, activity_date,
                               description, reference, *, debit_account_id, credit_account_id,
                               posted_on, service, actor="aera-groups"):
    """Post one saved governmental fund receipt, expenditure or transfer and keep its activity row.

    Debit and credit accounts are caller-supplied; the activity row stores the actual fund and
    positive amount. A retry with the same id and content posts nothing new.
    """
    activity_id = _text(activity_id, "Activity id", 128)
    fund_id = _text(fund_id, "Fund id", 128)
    if kind not in group_store.GOVERNMENTAL_KINDS:
        raise GroupPostingError(f"activity kind must be one of {group_store.GOVERNMENTAL_KINDS}")
    amount = _money(amount, "Activity amount")
    activity_date = _night(activity_date, "Activity date")
    description = _text(description, "Activity description", 200)
    reference = _text(reference, "Activity reference", 200, required=False)
    debit_account_id = _account(debit_account_id, "Debit account")
    credit_account_id = _account(credit_account_id, "Credit account")
    if debit_account_id == credit_account_id:
        raise GroupPostingError("a governmental activity needs two different accounts")
    posted_on = _night(posted_on, "Posting date")
    try:
        if fund_id not in {fund.fund_id for fund in group_store.list_funds(store)}:
            raise GroupPostingError(f"fund {fund_id!r} is not saved in this company")
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    request = {"record_id": activity_id, "kind": "governmental_activity",
               "fund_id": fund_id, "activity_kind": kind,
               "amount": _amount_text(amount), "activity_date": activity_date,
               "description": description, "reference": reference,
               "debit_account_id": debit_account_id, "credit_account_id": credit_account_id,
               "posted_on": posted_on}
    existing = _existing(store, "governmental_postings", activity_id, request)
    if existing is not None:
        return existing
    try:
        if any(item["activity_id"] == activity_id
               for item in group_store.list_governmental_activity(store)):
            raise GroupPostingError(f"governmental activity {activity_id!r} is already saved")
        group_store.list_governmental_activity(store)
    except GroupPostingError:
        raise
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    company_id = _company_id(store)
    command_id = _command_id("governmental-activity", company_id, activity_id)
    command = PostingCommand(command_id, company_id, posted_on, "USD",
                             f"Governmental {kind.replace('_', ' ')} {fund_id}: {description}",
                             (SplitInput(debit_account_id, _amount_text(amount)),
                              SplitInput(credit_account_id, "-" + _amount_text(amount))))
    receipt = _post(service, store, command, actor)
    record = _record(request, command_id, receipt)
    activity = {"activity_id": activity_id, "fund_id": fund_id, "kind": kind,
                "amount": _amount_text(amount), "date": activity_date,
                "description": description, "reference": reference}
    try:
        group_store.commit_governmental_posting(store, activity, record)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return {"posted": True, "already_posted": False, "record_id": activity_id,
            "command_id": command_id, "amount": amount,
            "native_transaction_id": receipt.native_transaction_id, "record": record}


def post_saved_job_cost(store, posting_id, cost_id, *, debit_account_id, credit_account_id,
                        posted_on, description, service, actor="aera-groups"):
    """Post one already saved job cost through the common posting boundary.

    The cost remains one saved job_store entry and can be posted at most once. The posting record
    keeps job id, category, cost date, amount, accounts and the native transaction id.
    """
    from aera import job_store
    posting_id = _text(posting_id, "Posting id", 128)
    cost_id = _text(cost_id, "Cost id", 128)
    debit_account_id = _account(debit_account_id, "Debit account")
    credit_account_id = _account(credit_account_id, "Credit account")
    if debit_account_id == credit_account_id:
        raise GroupPostingError("a job cost needs two different accounts")
    posted_on = _night(posted_on, "Posting date")
    description = _text(description, "Description", 200)
    try:
        costs = job_store.list_costs(store)
    except Exception as error:
        raise GroupPostingError(str(error)) from None
    cost = next((item for item in costs if item.get("cost_id") == cost_id), None)
    if cost is None:
        raise GroupPostingError(f"job cost {cost_id!r} is not saved in this company")
    amount = _money(cost["amount"], "Job cost amount")
    request = {"record_id": posting_id, "kind": "job_cost", "cost_id": cost_id,
               "job_id": cost["job_id"], "category": cost["category"],
               "amount": _amount_text(amount), "cost_date": cost["date"],
               "description": description, "debit_account_id": debit_account_id,
               "credit_account_id": credit_account_id, "posted_on": posted_on}
    existing = _existing(store, "job_postings", posting_id, request)
    if existing is not None:
        return existing
    try:
        for record in group_store.list_posting_records(store, "job_postings"):
            saved_request = record.get("request", {})
            if saved_request.get("cost_id") == cost_id:
                raise GroupPostingError(
                    f"job cost {cost_id!r} was already posted as {record.get('record_id')!r}")
    except GroupPostingError:
        raise
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    company_id = _company_id(store)
    command_id = _command_id("job-cost", company_id, posting_id)
    command = PostingCommand(command_id, company_id, posted_on, "USD",
                             f"Job cost {cost['job_id']}: {description}",
                             (SplitInput(debit_account_id, _amount_text(amount)),
                              SplitInput(credit_account_id, "-" + _amount_text(amount))))
    receipt = _post(service, store, command, actor)
    record = _record(request, command_id, receipt)
    try:
        group_store.append_posting_record(store, "job_postings", record)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return {"posted": True, "already_posted": False, "record_id": posting_id,
            "command_id": command_id, "amount": amount,
            "native_transaction_id": receipt.native_transaction_id, "record": record}


def reciprocal_report(store, currency="USD"):
    """Match saved intercompany entries under one currency policy without posting or changing them.

    The result separates blocking unmatched/mismatch issues from timing differences and keeps the
    matched entry provenance (entity, source id, amount and date).
    """
    if not isinstance(currency, str) or len(currency) != 3 or currency != currency.upper() \
            or not currency.isalpha():
        raise GroupPostingError("currency must be a three-letter uppercase code")
    try:
        entries = group_store.list_intercompany_entries(store)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    for entry in entries:
        if entry.currency != currency:
            raise GroupPostingError(
                f"entry {entry.link_id!r} uses {entry.currency} but the policy currency is {currency}")
    result = match_intercompany(entries)
    blocking = tuple(issue for issue in result.issues
                     if issue.kind in ("unmatched", "amount_mismatch", "entity_mismatch"))
    timing = tuple(issue for issue in result.issues if issue.kind == "timing_difference")
    return {"matched": result.matched, "issues": tuple(result.issues),
            "unmatched": blocking, "timing": timing, "provenance": result.provenance}


def consolidate_saved(store, consolidation_id, entity_balances, *, entity_currencies=None,
                     currency="USD", eliminations=None, save=True):
    """Consolidate entity balances using saved intercompany entries and approved eliminations.

    Saved reciprocal balances are matched first; unmatched, amount-mismatch or wrong-counterparty
    links refuse consolidation and are reported in the error. Timing differences are retained in
    the result and saved record. When eliminations is None, saved eliminations are used; a caller
    may pass approved eliminations instead. Successful results can be saved with their approval
    and reversal provenance; refusing or invalid inputs save nothing.
    """
    consolidation_id = _text(consolidation_id, "Consolidation id", 128)
    try:
        entries = group_store.list_intercompany_entries(store)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    for entry in entries:
        if entry.currency != currency:
            raise IntercompanyError(
                f"entry {entry.link_id!r} uses {entry.currency} but the consolidation policy is {currency}")
    report = reciprocal_report(store, currency)
    if report["unmatched"]:
        details = "; ".join(f"{issue.kind} {issue.link_id}: {issue.detail}"
                            for issue in report["unmatched"])
        raise IntercompanyError(f"unmatched reciprocal balances: {details}")
    if eliminations is None:
        try:
            eliminations = group_store.list_eliminations(store)
        except GroupStoreError as error:
            raise GroupPostingError(str(error)) from None
    result = consolidate(entity_balances, eliminations, entity_currencies=entity_currencies,
                         ic_entries=entries, currency=currency)
    record = None
    if save:
        try:
            record = group_store.add_consolidation(store, consolidation_id, result)
        except GroupStoreError as error:
            raise GroupPostingError(str(error)) from None
    return {"consolidation_id": consolidation_id, "result": result,
            "issues": report["issues"], "unmatched": report["unmatched"],
            "timing": report["timing"], "record": record}


def reverse_saved_elimination(store, original_id, replacement_id, approved_by, approved_on,
                              description, *, source_ids=()):
    """Append an approved replacement elimination that reverses one saved elimination.

    Both entries keep their approval and reversal links (reverses / reversed_by). Existing entries
    are replaced in place only to record the reversed_by link; no other data changes.
    """
    original_id = _text(original_id, "Original elimination id", 128)
    replacement_id = _text(replacement_id, "Replacement elimination id", 128)
    approved_by = _text(approved_by, "Approver", 200)
    approved_on = _night(approved_on, "Approval date")
    description = _text(description, "Description", 300)
    if isinstance(source_ids, (str, bytes)) or not isinstance(source_ids, (list, tuple)):
        raise GroupPostingError("source ids must be a list of record ids")
    source_ids = tuple(_text(item, "Source id", 128) for item in source_ids)
    try:
        eliminations = list(group_store.list_eliminations(store))
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    original = next((item for item in eliminations if item.elimination_id == original_id), None)
    if original is None:
        raise GroupPostingError(f"no saved elimination {original_id!r}")
    if original.reversed_by:
        raise GroupPostingError(f"elimination {original_id!r} is already reversed by {original.reversed_by!r}")
    if any(item.elimination_id == replacement_id for item in eliminations):
        raise GroupPostingError(f"elimination {replacement_id!r} already exists")
    try:
        replacement = Elimination(replacement_id,
                                  {account: -amount for account, amount in original.adjustments.items()},
                                  approved_by, description, original.currency, source_ids,
                                  approved_on, reverses=original_id)
    except IntercompanyError as error:
        raise GroupPostingError(str(error)) from None
    updated = list(eliminations)
    index = updated.index(original)
    updated[index] = replace(original, reversed_by=replacement_id)
    updated.append(replacement)
    try:
        saved = group_store.save_eliminations(store, updated)
    except GroupStoreError as error:
        raise GroupPostingError(str(error)) from None
    return saved[index], saved[-1]
