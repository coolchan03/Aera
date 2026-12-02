"""Revisioned loan forecasts and nonposting lender-balance comparisons.

Reuse the existing loan-payment account eligibility and dated ledger balance.
Do not post an opening balance, reserve a payment, or update account balances.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.database import begin_write
from app.models.accounts import Account
from app.models.loan_plan_profiles import LoanPlanProfile, LoanPlanRevision, LoanStatementCheck
from app.schemas.loan_plan_profiles import ProfileTerms
from app.services import bank_register, loan_payments
from app.services.loan_planning import plan, amount
from app.services.request_context import acting_username

MAX_REVISION = 2147483647
MAX_LEDGER_CENTS = 9223372036854775807


def conflict(detail):
    raise HTTPException(409, detail)


def actor(db):
    return (db.info.get("acting_username") or acting_username.get() or "system")[:200]


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def forecast_hash(result):
    return hashlib.sha256(canonical(result).encode("utf-8")).hexdigest()


def normalize(body):
    """Stable serialized decimal strings, including automatic payment choice."""
    out = body.model_dump(mode="json", include=set(ProfileTerms.model_fields))
    t = out["terms"]
    for key in ("beginning_balance", "regular_payment", "fee_per_payment", "escrow_per_payment"):
        if t[key] is not None:
            t[key] = amount(Decimal(t[key]))
    t["apr_percent"] = format(Decimal(t["apr_percent"]).normalize(), "f")
    for change in t["rate_changes"]:
        change["apr_percent"] = format(Decimal(change["apr_percent"]).normalize(), "f")
    for change in t["additional_principal"]:
        change["amount"] = amount(Decimal(change["amount"]))
    for key in ("rate_changes", "additional_principal"):
        t[key].sort(key=lambda row: row["period"])
    if out["original_principal"] is not None:
        out["original_principal"] = amount(Decimal(out["original_principal"]))
    # Validate the actual shape that will be saved and replayed.
    ProfileTerms.model_validate(out)
    return out


def checked_plan(terms):
    try:
        return plan(terms)
    except (ValueError, InvalidOperation, OverflowError) as exc:
        raise HTTPException(422, str(exc) or "Invalid loan schedule.") from exc


def account_snapshot(account):
    return {"id": account.id, "name": account.name, "account_number": account.account_number,
            "created_at": account.created_at.isoformat() if account.created_at else None,
            "account_type": account.account_type.value}


def get_account(db, account_id, *, lock=False):
    if account_id is None:
        return None
    query = db.query(Account).filter_by(id=account_id)
    if lock:
        query = query.with_for_update().populate_existing()
    return query.first()


def linked_snapshot(db, account_id):
    if account_id is None:
        return None
    account = get_account(db, account_id, lock=True)
    if (not loan_payments.eligible(account, "principal") or not account.created_at
            or db.query(Account.id).filter_by(parent_id=account.id).first() is not None):
        raise HTTPException(422, "Select an active, non-control leaf liability account dedicated to this loan with a known creation date.")
    return account_snapshot(account)


def available_accounts(db):
    claims = dict(db.query(LoanPlanProfile.active_account_id, LoanPlanProfile.id)
                  .filter(LoanPlanProfile.active_account_id.isnot(None)).all())
    parents = {pid for (pid,) in db.query(Account.parent_id).filter(Account.parent_id.isnot(None)).distinct()}
    undated = {aid for (aid,) in db.query(Account.id).filter(Account.created_at.is_(None))}
    return [{**a, "claimed_by": claims.get(a["id"])}
            for a in loan_payments.account_choices(db)["principal_accounts"]
            if a["id"] not in parents and a["id"] not in undated]


def get_profile(db, profile_id, *, write=False):
    if write:
        begin_write(db)
    q = db.query(LoanPlanProfile).filter_by(id=profile_id)
    if write:
        q = q.with_for_update().populate_existing()
    p = q.first()
    if p is None:
        raise HTTPException(404, "Loan profile not found.")
    return p


def get_revision(db, profile, revision=None):
    requested = profile.revision if revision is None else revision
    row = db.query(LoanPlanRevision).filter_by(profile_id=profile.id, revision=requested).first()
    if row is None:
        if requested == profile.revision:
            conflict("The current saved loan revision is missing. Restore or review the company data.")
        raise HTTPException(404, "Loan profile revision not found.")
    return row


def decode(row):
    try:
        data = json.loads(row.snapshot)
        if data.get("format") != "aera.loan-profile.v1" or type(data.get("active")) is not bool:
            raise ValueError("Unexpected profile version")
        if not isinstance(data.get("planner_format"), str) or not re.fullmatch(r"[a-f0-9]{64}", data.get("forecast_sha256", "")):
            raise ValueError("Missing saved forecast identity")
        validated = ProfileTerms.model_validate(data["data"])
        snapshot = data["account"]
        if snapshot is not None and (not isinstance(snapshot, dict) or snapshot.get("id") != validated.principal_account_id):
            raise ValueError("Linked account mismatch")
        if (snapshot is None) != (validated.principal_account_id is None):
            raise ValueError("Linked account missing")
        return data, validated
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise HTTPException(409, "Saved loan revision is invalid. Review the original record before using it.") from exc


def current_record(profile, row, data):
    if row.revision != profile.revision:
        conflict("The saved loan profile revision has changed. Refresh before editing.")
    if profile.active != data["active"] or profile.active_account_id != (data["data"]["principal_account_id"] if profile.active else None):
        conflict("Saved loan metadata is inconsistent. Review the company data.")


def revision_payload(profile, row, *, detail=True):
    snap, _ = decode(row)
    if row.revision == profile.revision:
        current_record(profile, row, snap)
    out = {"id": profile.id, "record_id": profile.record_id, "revision": row.revision,
           "current_revision": profile.revision, "active": snap["active"], "current_active": profile.active,
           "reason": row.reason, "created_by": row.created_by, "created_at": row.created_at.isoformat(),
           "name": snap["data"]["name"], "lender": snap["data"]["lender"],
           "balance_date": snap["data"]["terms"]["balance_date"],
           "beginning_balance": snap["data"]["terms"]["beginning_balance"],
           "principal_account_id": snap["data"]["principal_account_id"], "ledger_posted": False,
           "planner_format": snap["planner_format"], "forecast_sha256": snap["forecast_sha256"]}
    if detail:
        out.update(data=snap["data"], account_snapshot=snap["account"])
    return out


def check_expected(profile, revision, *, increment=True):
    if profile.revision != revision:
        conflict("The saved loan profile has changed. Refresh before editing.")
    if increment and profile.revision >= MAX_REVISION:
        conflict("Loan profile revision limit reached.")


def commit(db):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        conflict("The record or dedicated account conflicts with another saved loan. Refresh and review.")


def add_revision(db, profile, snapshot, reason):
    row = LoanPlanRevision(profile_id=profile.id, revision=profile.revision,
                           snapshot=canonical(snapshot), reason=reason, created_by=actor(db))
    db.add(row)
    return row


def snapshot_for(db, data, forecast):
    account = linked_snapshot(db, data["principal_account_id"])
    return {"format": "aera.loan-profile.v1", "active": True, "data": data, "account": account,
            "planner_format": forecast["format"], "forecast_sha256": forecast_hash(forecast)}


def create_profile(db, body):
    data = normalize(body)
    forecast = checked_plan(ProfileTerms.model_validate(data).terms)
    begin_write(db)
    existing = db.query(LoanPlanProfile).filter_by(record_id=str(body.record_id)).with_for_update().first()
    if existing is not None:
        row = get_revision(db, existing)
        snap, _ = decode(row)
        if existing.revision == 1 and existing.active and snap["data"] == data:
            return revision_payload(existing, row)
        conflict("This record ID already belongs to different or revised loan evidence.")
    snapshot = snapshot_for(db, data, forecast)
    profile = LoanPlanProfile(record_id=str(body.record_id), revision=1, active=True,
                              active_account_id=data["principal_account_id"])
    db.add(profile)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # A concurrent retry with the same UUID can be accepted only if the
        # exact original request already committed; another claim is a 409.
        existing = db.query(LoanPlanProfile).filter_by(record_id=str(body.record_id)).first()
        if existing and existing.revision == 1 and existing.active:
            row = get_revision(db, existing)
            if decode(row)[0]["data"] == data:
                return revision_payload(existing, row)
        conflict("This record or liability account is already claimed by another saved loan.")
    row = add_revision(db, profile, snapshot, "Initial saved forecast")
    db.flush()
    result = revision_payload(profile, row)
    commit(db)
    return result


def revise_profile(db, profile_id, body):
    data = normalize(body)
    forecast = checked_plan(ProfileTerms.model_validate(data).terms)
    p = get_profile(db, profile_id, write=True)
    check_expected(p, body.revision)
    previous = get_revision(db, p)
    current, _ = decode(previous)
    current_record(p, previous, current)
    snap = snapshot_for(db, data, forecast)
    p.revision += 1
    p.active = True
    p.active_account_id = data["principal_account_id"]
    row = add_revision(db, p, snap, body.reason)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        conflict("The dedicated account is already claimed by another active loan.")
    result = revision_payload(p, row)
    commit(db)
    return result


def archive_profile(db, profile_id, body):
    p = get_profile(db, profile_id, write=True)
    check_expected(p, body.revision)
    previous = get_revision(db, p)
    snap, _ = decode(previous)
    current_record(p, previous, snap)
    if not p.active:
        conflict("This loan profile is already archived.")
    p.revision += 1
    p.active = False
    p.active_account_id = None
    # Preserve historical account identity even if the chart was changed.
    snap["active"] = False
    row = add_revision(db, p, snap, body.reason)
    db.flush()
    result = revision_payload(p, row)
    commit(db)
    return result


def regenerate(db, profile_id, revision=None):
    profile = get_profile(db, profile_id)
    row = get_revision(db, profile, revision)
    data, terms = decode(row)
    if row.revision == profile.revision:
        current_record(profile, row, data)
    result = checked_plan(terms.terms)
    fingerprint = forecast_hash(result)
    matches = data["planner_format"] == result["format"] and data["forecast_sha256"] == fingerprint
    if not matches:
        result["warnings"].append("The recalculated schedule differs from the saved forecast fingerprint; review a new revision before relying on it.")
    return {"profile_id": profile.id, "profile_revision": row.revision,
            "profile_name": data["data"]["name"], "forecast_matches_saved": matches,
            "saved_forecast_sha256": data["forecast_sha256"], "calculated_forecast_sha256": fingerprint,
            **result}


def live_account(db, profile, snap, *, lock=False):
    account_id = snap["data"]["principal_account_id"]
    if not profile.active or not account_id or profile.active_account_id != account_id:
        return None, "The profile no longer claims this dedicated account."
    account = get_account(db, account_id, lock=lock)
    if not loan_payments.eligible(account, "principal") or account_snapshot(account) != snap["account"]:
        return None, "The linked liability account is missing, changed or inactive. Review and save a new profile revision."
    # A liability account with descendants is not a dedicated leaf balance.
    if db.query(Account.id).filter_by(parent_id=account.id).first() is not None:
        return None, "Select a dedicated leaf liability account, not a parent account."
    return account, None


def cents(value):
    v = Decimal(str(value)) * 100
    if not v.is_finite() or v != v.to_integral_value() or abs(v) > MAX_LEDGER_CENTS:
        conflict("The ledger balance cannot be represented exactly in this statement check.")
    return int(v)


def dollars(value):
    return format(Decimal(value) / Decimal(100), ".2f")


def comparison(lender_cents, ledger_cents, line_count):
    # An empty ledger and a zero lender balance are not evidence of a tie.
    difference = ledger_cents - lender_cents
    return {"lender_principal": dollars(lender_cents), "ledger_principal": dollars(ledger_cents),
            "difference_ledger_minus_lender": dollars(difference), "ledger_line_count": line_count,
            "status": "no_ledger_activity" if not line_count else ("matches" if not difference else "difference")}


def check_payload(row):
    return {"id": row.id, "record_id": row.record_id, "profile_id": row.profile_id,
            "profile_revision": row.profile_revision, "statement_date": row.statement_date.isoformat(),
            "reference": row.reference, "note": row.note, "created_at": row.created_at.isoformat(),
            "created_by": row.created_by, "basis": "accrual", "ledger_posted": False,
            "observed": comparison(row.lender_cents, row.ledger_cents, row.line_count)}


def check_request_matches(row, profile, body):
    return (row.profile_id == profile.id and row.profile_revision == body.revision
            and row.statement_date == body.statement_date and row.lender_cents == cents(body.lender_principal)
            and row.reference == body.reference and row.note == body.note)


def save_statement_check(db, profile_id, body):
    p = get_profile(db, profile_id, write=True)
    existing = db.query(LoanStatementCheck).filter_by(record_id=str(body.record_id)).first()
    if existing is not None:
        if check_request_matches(existing, p, body):
            return check_payload(existing)
        conflict("This statement check ID belongs to different evidence.")
    check_expected(p, body.revision, increment=False)
    revision = get_revision(db, p)
    snap, terms = decode(revision)
    current_record(p, revision, snap)
    account, reason = live_account(db, p, snap, lock=True)
    if account is None:
        conflict(reason)
    if body.statement_date > date.today():
        raise HTTPException(422, "A lender statement check cannot have a future statement date.")
    if terms.commencement_date and body.statement_date < terms.commencement_date:
        raise HTTPException(422, "Statement date precedes loan commencement.")
    # The native dated ledger query uses the default accrual reading. It
    # includes reversals and excludes cash-only counterpart lines. No use
    # of Account.balance or a forecast balance as a substitute for the GL.
    ledger, n = bank_register.balance_as_of(db, account, body.statement_date)
    row = LoanStatementCheck(record_id=str(body.record_id), profile_id=p.id,
                            profile_revision=p.revision, statement_date=body.statement_date,
                            lender_cents=cents(body.lender_principal), ledger_cents=cents(ledger),
                            line_count=n, reference=body.reference, note=body.note, created_by=actor(db))
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.query(LoanStatementCheck).filter_by(record_id=str(body.record_id)).first()
        if existing is not None and check_request_matches(existing, p, body):
            return check_payload(existing)
        conflict("The statement check already exists with different evidence.")
    result = check_payload(row)
    commit(db)
    return result


def statement_detail(db, profile_id, check_id):
    profile = get_profile(db, profile_id)
    row = db.query(LoanStatementCheck).filter_by(profile_id=profile.id, id=check_id).first()
    if row is None:
        raise HTTPException(404, "Statement check not found.")
    snap, _ = decode(get_revision(db, profile, row.profile_revision))
    account, reason = live_account(db, profile, snap)
    out = check_payload(row)
    out["account_snapshot"] = snap["account"]
    if account is None:
        out.update(live=None, live_unavailable_reason=reason)
    else:
        balance, n = bank_register.balance_as_of(db, account, row.statement_date)
        live_cents = cents(balance)
        out.update(live={**comparison(row.lender_cents, live_cents, n),
                         "changed_since_check": live_cents != row.ledger_cents or n != row.line_count})
    return out


def bank_payment_proposal(db, profile_id, body):
    """Conservative optional suggestion for A2's existing bank review.

    A forecast is never lender evidence. Refuse a proposed split unless the
    current active profile, dated opening GL principal, amount, due date,
    and live unclaimed bank withdrawal agree. Never select expense accounts,
    reserve the row, or call a posting service. A2 must still perform its
    native duplicate/match checks and operator-reviewed allocation.
    """
    from datetime import timedelta
    from app.models.accounts import AccountType
    from app.models.banking import BankAccount, BankTransaction

    profile = get_profile(db, profile_id)
    if profile.revision != body.revision:
        conflict("The loan profile changed; refresh before proposing an allocation.")
    revision = get_revision(db, profile)
    snap, metadata = decode(revision)
    current_record(profile, revision, snap)
    account, reason = live_account(db, profile, snap)
    row = db.get(BankTransaction, body.statement_line_id)
    if row is None:
        raise HTTPException(404, "Bank statement line not found.")
    if row.match_status != "unmatched" or row.transaction_id is not None or row.transaction_line_id is not None:
        conflict("The bank statement line is no longer awaiting review.")
    forecast = checked_plan(metadata.terms)
    installment = next((r for r in forecast["rows"] if r["period"] == body.period), None)
    if installment is None:
        raise HTTPException(422, "The selected installment is outside the modeled schedule or after payoff.")
    result = {"format": "aera.loan-allocation-proposal.v1", "profile_id": profile.id,
              "profile_revision": profile.revision, "statement_line_id": row.id,
              "requires_lender_review": True, "ledger_posted": False, "forecast_only": True,
              "forecast_installment": installment, "proposal": None, "reasons": [],
              "warning": "A schedule is not lender evidence. Check for existing ledger matches and confirm the lender's principal, interest, fees and escrow before using native loan payment review."}
    reasons = result["reasons"]
    if snap["planner_format"] != forecast["format"] or snap["forecast_sha256"] != forecast_hash(forecast):
        reasons.append("The forecast differs from the saved calculation fingerprint. Review and save a new revision first.")
    if reason:
        reasons.append(reason)
    feed = db.get(BankAccount, row.bank_account_id)
    bank = db.get(Account, feed.account_id) if feed and feed.account_id else None
    if not (feed and feed.is_active and bank and bank.is_active and bank.account_type == AccountType.ASSET and bank.bank_kind == "bank"):
        reasons.append("The withdrawal must belong to an active feed linked to a bank asset account.")
    if row.reconciled or row.amount is None or row.amount >= 0:
        reasons.append("The source must be an unreconciled bank withdrawal awaiting review.")
    due = date.fromisoformat(installment["due_date"])
    if row.date != due:
        reasons.append("The statement date differs from the modeled due date.")
    if row.amount is None or -row.amount != Decimal(installment["cash_outflow"]):
        reasons.append("The withdrawal differs from the modeled total cash outflow.")
    if account is not None and row.date == due:
        opening, count = bank_register.balance_as_of(db, account, due - timedelta(days=1))
        closing, close_count = bank_register.balance_as_of(db, account, due)
        result["prior_day_gl_principal"] = dollars(cents(opening))
        if not count or opening != Decimal(installment["opening_balance"]):
            reasons.append("The prior-day dated GL principal does not match the modeled opening principal.")
        # An unmatched feed line can still have a manual journal already in
        # the books. Do not propose another payment when there is ANY dated
        # liability movement on the due date, even a net-zero movement.
        if close_count != count or closing != opening:
            reasons.append("The loan account already has ledger activity on the due date; review existing matches first.")
    if reasons:
        result["status"] = "needs_review"
        return result
    # Partial payload only: the operator still picks expense/escrow accounts
    # and verifies all components with independent lender evidence. Never
    # auto-record or pass this straight to the record route.
    result.update(status="candidate", proposal={
        "account_id": bank.id, "statement_date": row.date.isoformat(),
        "payment_amount": amount(-row.amount), "principal_account_id": account.id,
        "principal_amount": installment["principal"], "interest_amount": installment["interest"],
        "fee_amount": installment["fee"], "escrow_amount": installment["escrow"],
    })
    return result
