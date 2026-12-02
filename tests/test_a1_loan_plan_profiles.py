"""Saved forecast revisions and lender/GL evidence; never a posting API."""
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from app.models.accounts import Account, AccountType
from app.models.loan_plan_profiles import LoanPlanProfile, LoanPlanRevision, LoanStatementCheck
from app.models.transactions import Transaction, TransactionLine
from app.services.accounting import create_journal_entry

BASE = "/api/loan-planning"
PROFILES = BASE + "/profiles"
D = Decimal


def uid():
    return str(uuid4())


def terms(**kw):
    return {"balance_date": "2024-01-31", "beginning_balance": "1200.00", "apr_percent": "12",
            "installments": 3, "regular_payment": "400.00", "payoff_at_maturity": True, **kw}


def body(**kw):
    return {"name": "Equipment financing", "lender": "Example lender", "original_principal": "2000",
            "commencement_date": "2023-01-01", "terms": terms(), "record_id": uid(), **kw}


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def create(client, **kw):
    return ok(client.post(PROFILES, json=body(**kw)), 201)


def edit_body(p, **kw):
    return {**p["data"], "revision": p["revision"], "reason": "Updated lender terms", **kw}


def path(p, tail=""):
    return f'{PROFILES}/{p["id"]}{tail}'


def ledger_snapshot(db):
    db.expire_all()
    return (db.query(Transaction).count(), db.query(TransactionLine).execution_options(ledger_basis="all").count(),
            [(a.id, a.balance) for a in db.query(Account).order_by(Account.id)])


@pytest.fixture
def loan_accounts(db_session):
    bank = Account(name="A1 synthetic bank", account_type=AccountType.ASSET, bank_kind="bank", is_active=True)
    loan = Account(name="A1 synthetic loan", account_type=AccountType.LIABILITY, detail_type="long_term_liability", is_active=True)
    db_session.add_all([bank, loan]); db_session.commit()
    return bank.id, loan.id


def linked(client, loan_accounts, **kw):
    return create(client, principal_account_id=loan_accounts[1], dedicated_account_confirmed=True, **kw)


def post(db, bank, loan, day, principal, *, increase=True, basis="both"):
    d = D(principal)
    db.expire_all()
    # The native posting engine, not fixture-invented balance values.
    txn = create_journal_entry(db, date.fromisoformat(day), "Synthetic loan event", [
        {"account_id": bank, "debit": d if increase else 0, "credit": 0 if increase else d, "basis": basis},
        {"account_id": loan, "debit": 0 if increase else d, "credit": d if increase else 0, "basis": basis}], source_type="manual")
    db.commit()
    return txn


def statement(p, **kw):
    return {"record_id": uid(), "revision": p["revision"], "statement_date": "2024-01-31",
            "lender_principal": "1200", "reference": "Statement January 2024", **kw}


def check(client, p, **kw):
    return client.post(path(p, "/statement-checks"), json=statement(p, **kw))


def test_create_regenerate_exact_and_no_posting(client, db_session):
    before = ledger_snapshot(db_session)
    p = create(client)
    assert p["revision"] == p["current_revision"] == 1
    assert p["data"]["original_principal"] == "2000.00"
    assert p["data"]["terms"]["beginning_balance"] == "1200.00"
    assert p["ledger_posted"] is False
    assert ok(client.get(path(p))) == p
    forecast = ok(client.get(path(p, "/schedule")))
    assert forecast["profile_revision"] == 1
    assert forecast["rows"][-1]["balloon_principal"] == "24.32"
    assert forecast["totals"]["cash_outflow"] == "1224.32"
    assert forecast["ledger_posted"] is False and forecast["forecast_only"] is True
    assert ledger_snapshot(db_session) == before


def test_create_retry_canonical_equivalent_and_conflict(client, db_session):
    b = body(terms=terms(rate_changes=[{"period": 3, "apr_percent": "12.000"}, {"period": 2, "apr_percent": "11"}]))
    p = ok(client.post(PROFILES, json=b), 201)
    b["terms"]["beginning_balance"] = "1200"
    b["terms"]["rate_changes"].reverse()
    b["terms"]["rate_changes"][1]["apr_percent"] = "12"
    assert ok(client.post(PROFILES, json=b), 201) == p
    assert client.post(PROFILES, json={**b, "name": "Different"}).status_code == 409
    assert db_session.query(LoanPlanProfile).count() == 1
    assert db_session.query(LoanPlanRevision).count() == 1


def test_revise_history_stale_archive_and_reactivate(client, db_session):
    p = create(client)
    update = edit_body(p, name="Revised loan", terms=terms(regular_payment="500"))
    revised = ok(client.put(path(p), json=update))
    assert revised["revision"] == 2 and revised["active"]
    assert client.put(path(p), json=update).status_code == 409
    history = ok(client.get(path(p, "/revisions")))
    assert [r["revision"] for r in history["items"]] == [2, 1]
    first = ok(client.get(path(p, "/revisions/1")))
    assert first["data"] == p["data"] and first["current_revision"] == 2
    assert ok(client.get(path(p, "/schedule?revision=1")))["regular_payment"] == "400.00"
    assert ok(client.get(path(p, "/schedule")))["regular_payment"] == "500.00"
    archived = ok(client.post(path(p, "/archive"), json={"revision": 2, "reason": "Finished"}))
    assert archived["revision"] == 3 and not archived["active"]
    assert ok(client.get(PROFILES))["items"] == []
    assert ok(client.get(PROFILES, params={"include_archived": True}))["items"][0]["id"] == p["id"]
    assert client.post(path(p, "/archive"), json={"revision": 3, "reason": "Repeat"}).status_code == 409
    restored = ok(client.put(path(p), json=edit_body(archived, reason="Reopened")))
    assert restored["revision"] == 4 and restored["active"]
    assert db_session.query(LoanPlanRevision).count() == 4
    assert client.delete(path(p)).status_code == 405


@pytest.mark.parametrize("changes", [
    {"name": "   "}, {"name": "bad\x00name"}, {"original_principal": 1000.0},
    {"original_principal": "12.001"}, {"original_principal": "0"},
    {"commencement_date": "2024-02-01"}, {"record_id": "not-a-uuid"},
    {"terms": terms(regular_payment="1")}, {"terms": terms(beginning_balance="0")},
    {"terms": terms(rate_changes=[{"period": 4, "apr_percent": "6"}])},
    {"dedicated_account_confirmed": True}, {"principal_account_id": 1},
    {"principal_account_id": True, "dedicated_account_confirmed": True},
    {"unexpected": "unknown"},
])
def test_invalid_profile_refused_without_partial_save(client, db_session, changes):
    assert client.post(PROFILES, json=body(**changes)).status_code == 422
    assert db_session.query(LoanPlanProfile).count() == 0
    assert db_session.query(LoanPlanRevision).count() == 0


def test_account_claim_exclusive_released_by_archive(client, loan_accounts, db_session):
    p = linked(client, loan_accounts)
    assert p["account_snapshot"]["id"] == loan_accounts[1]
    choices = ok(client.get(BASE + "/principal-accounts"))
    assert next(c for c in choices if c["id"] == loan_accounts[1])["claimed_by"] == p["id"]
    assert client.post(PROFILES, json=body(principal_account_id=loan_accounts[1], dedicated_account_confirmed=True)).status_code == 409
    assert client.post(PROFILES, json=body(principal_account_id=loan_accounts[0], dedicated_account_confirmed=True)).status_code == 422
    assert db_session.query(LoanPlanProfile).count() == 1
    archived = ok(client.post(path(p, "/archive"), json={"revision": 1, "reason": "Paid off"}))
    another = linked(client, loan_accounts, name="Replacement profile")
    assert another["id"] != p["id"]
    assert client.put(path(p), json=edit_body(archived)).status_code == 409
    assert not ok(client.get(path(p)))["active"]


def test_parent_and_inactive_accounts_refused(client, loan_accounts, db_session):
    parent = db_session.get(Account, loan_accounts[1])
    child = Account(name="Child loan", account_type=AccountType.LIABILITY, parent_id=parent.id, is_active=True)
    inactive = Account(name="Inactive loan", account_type=AccountType.LIABILITY, is_active=False)
    db_session.add_all([child, inactive]); db_session.commit()
    for aid in (parent.id, inactive.id):
        r = client.post(PROFILES, json=body(principal_account_id=aid, dedicated_account_confirmed=True))
        assert r.status_code == 422
    choices = ok(client.get(BASE + "/principal-accounts"))
    assert parent.id not in {a["id"] for a in choices}


def test_statement_uses_real_dated_gl_not_cached_balance_or_forecast(client, loan_accounts, db_session):
    bank, loan = loan_accounts
    p = linked(client, loan_accounts)
    post(db_session, bank, loan, "2024-01-01", "1500")
    post(db_session, bank, loan, "2024-01-15", "300", increase=False)
    post(db_session, bank, loan, "2024-02-01", "50", increase=False)
    post(db_session, bank, loan, "2024-01-20", "999", basis="cash")
    before = ledger_snapshot(db_session)
    checked = ok(check(client, p), 201)
    assert checked["basis"] == "accrual" and checked["ledger_posted"] is False
    assert checked["observed"] == {"lender_principal": "1200.00", "ledger_principal": "1200.00",
        "difference_ledger_minus_lender": "0.00", "ledger_line_count": 2, "status": "matches"}
    detail = ok(client.get(path(p, f'/statement-checks/{checked["id"]}')))
    assert detail["live"]["changed_since_check"] is False
    assert ledger_snapshot(db_session) == before
    # A new backdated posting changes live values; original observation is immutable.
    post(db_session, bank, loan, "2024-01-25", "10", increase=False)
    detail = ok(client.get(path(p, f'/statement-checks/{checked["id"]}')))
    assert detail["observed"] == checked["observed"]
    assert detail["live"]["changed_since_check"] is True
    assert detail["live"]["difference_ledger_minus_lender"] == "-10.00"
    assert detail["live"]["status"] == "difference"
    assert db_session.query(LoanStatementCheck).count() == 1


def test_statement_empty_ledger_not_reconciled_and_signed_balance(client, loan_accounts, db_session):
    p = linked(client, loan_accounts)
    zero = ok(check(client, p, lender_principal="0"), 201)
    assert zero["observed"]["status"] == "no_ledger_activity"
    post(db_session, *loan_accounts, "2024-01-10", "10.02", increase=False)
    result = ok(check(client, p, lender_principal="0"), 201)
    assert result["observed"]["ledger_principal"] == "-10.02"
    assert result["observed"]["difference_ledger_minus_lender"] == "-10.02"
    assert result["observed"]["status"] == "difference"


def test_statement_retry_and_old_revision(client, loan_accounts, db_session):
    p = linked(client, loan_accounts)
    b = statement(p)
    x = ok(client.post(path(p, "/statement-checks"), json=b), 201)
    revised = ok(client.put(path(p), json=edit_body(p, name="Updated")))
    assert ok(client.post(path(p, "/statement-checks"), json=b), 201) == x
    assert client.post(path(p, "/statement-checks"), json={**b, "note": "Changed"}).status_code == 409
    assert check(client, p).status_code == 409
    assert check(client, revised).status_code == 201
    assert db_session.query(LoanStatementCheck).count() == 2


def test_changed_account_requires_new_review_and_archive_remains_possible(client, loan_accounts, db_session):
    p = linked(client, loan_accounts)
    prior = ok(check(client, p), 201)
    a = db_session.get(Account, loan_accounts[1]); a.name = "Renamed liability"; db_session.commit()
    assert check(client, p).status_code == 409
    assert ok(client.get(path(p, f'/statement-checks/{prior["id"]}')))["live"] is None
    revised = ok(client.put(path(p), json=edit_body(p)))
    assert revised["account_snapshot"]["name"] == "Renamed liability"
    assert check(client, revised).status_code == 201
    a = db_session.get(Account, loan_accounts[1]); a.is_active = False; db_session.commit()
    archived = ok(client.post(path(p, "/archive"), json={"revision": 2, "reason": "Account inactive"}))
    assert archived["account_snapshot"]["name"] == "Renamed liability"
    assert check(client, archived).status_code == 409


@pytest.mark.parametrize("invalid", [{"lender_principal": "1.001"}, {"lender_principal": 1200.0},
    {"lender_principal": "-1"}, {"statement_date": "2022-01-01"}, {"reference": " "}, {"revision": True}])
def test_invalid_statement_refused(client, loan_accounts, db_session, invalid):
    p = linked(client, loan_accounts)
    assert check(client, p, **invalid).status_code == 422
    assert db_session.query(LoanStatementCheck).count() == 0


def test_unlinked_no_comparison_and_cross_profile_statement_isolation(client, loan_accounts):
    p = linked(client, loan_accounts)
    s = ok(check(client, p), 201)
    other = create(client, name="Separate unlinked loan")
    assert check(client, other).status_code == 409
    assert client.get(path(other, f'/statement-checks/{s["id"]}')).status_code == 404
    assert client.get(path(p, "/schedule?revision=99")).status_code == 404
    assert client.get(PROFILES + "/999999999").status_code == 404


def test_list_pagination(client):
    p = create(client)
    q = create(client, name="Second loan")
    first = ok(client.get(PROFILES, params={"limit": 1}))
    assert first["items"][0]["id"] == q["id"] and first["next_offset"] == 1
    second = ok(client.get(PROFILES, params={"limit": 1, "offset": 1}))
    assert second["items"][0]["id"] == p["id"] and second["next_offset"] is None
    assert client.get(PROFILES, params={"limit": 101}).status_code == 422


@pytest.fixture
def bank_proposal_case(client, loan_accounts, db_session):
    from app.models.banking import BankAccount, BankTransaction
    p = linked(client, loan_accounts, terms=terms(fee_per_payment="5", escrow_per_payment="20"))
    post(db_session, *loan_accounts, "2024-01-31", "1200")
    feed = BankAccount(name="Synthetic bank feed", account_id=loan_accounts[0], is_active=True)
    db_session.add(feed);db_session.flush()
    line = BankTransaction(bank_account_id=feed.id, date=date(2024, 2, 29), amount=D("-425"), match_status="unmatched")
    db_session.add(line);db_session.commit()
    return p, line.id


def propose(client, p, line_id, **kw):
    return client.post(path(p, "/bank-payment-proposal"), json={"revision": p["revision"], "period": 1, "statement_line_id": line_id, **kw})


def test_exact_bank_proposal_remains_nonposting(client, bank_proposal_case, loan_accounts, db_session):
    from app.models.banking import BankTransaction
    p, line = bank_proposal_case
    before = ledger_snapshot(db_session)
    result = ok(propose(client, p, line))
    assert result["status"] == "candidate" and result["requires_lender_review"] is True and result["ledger_posted"] is False
    assert result["proposal"] == {"account_id": loan_accounts[0], "statement_date": "2024-02-29",
        "payment_amount": "425.00", "principal_account_id": loan_accounts[1], "principal_amount": "388.00",
        "interest_amount": "12.00", "fee_amount": "5.00", "escrow_amount": "20.00"}
    assert result["prior_day_gl_principal"] == "1200.00"
    assert ledger_snapshot(db_session) == before
    row = db_session.get(BankTransaction, line)
    assert row.match_status == "unmatched" and row.transaction_id is None and row.transaction_line_id is None


@pytest.mark.parametrize("kind", ["date", "amount", "opening", "existing_movement", "same_day_net_zero", "positive", "inactive_feed"])
def test_bank_proposal_suppressed_on_mismatch(client, bank_proposal_case, loan_accounts, db_session, kind):
    from app.models.banking import BankAccount, BankTransaction
    p, line = bank_proposal_case
    row = db_session.get(BankTransaction, line)
    if kind == "date": row.date = date(2024, 3, 1)
    elif kind == "amount": row.amount = D("-424.99")
    elif kind == "positive": row.amount = D("425")
    elif kind == "inactive_feed": db_session.get(BankAccount, row.bank_account_id).is_active = False
    elif kind == "opening": post(db_session, *loan_accounts, "2024-02-20", "1")
    elif kind == "existing_movement": post(db_session, *loan_accounts, "2024-02-29", "388", increase=False)
    else:
        post(db_session, *loan_accounts, "2024-02-29", "10")
        post(db_session, *loan_accounts, "2024-02-29", "10", increase=False)
    db_session.commit()
    result = ok(propose(client, p, line))
    assert result["status"] == "needs_review" and result["proposal"] is None and result["reasons"]


def test_bank_proposal_stale_revision_and_matched_row_refused(client, bank_proposal_case, db_session):
    from app.models.banking import BankTransaction
    p, line = bank_proposal_case
    revised = ok(client.put(path(p), json=edit_body(p)))
    assert propose(client, p, line).status_code == 409
    row = db_session.get(BankTransaction, line);row.match_status = "excluded";db_session.commit()
    assert propose(client, revised, line).status_code == 409
    assert propose(client, revised, 999999).status_code == 404


def test_saved_forecast_fingerprint_detects_calculation_change(client, db_session, bank_proposal_case, monkeypatch):
    from app.services import loan_plan_profiles as service
    p, line = bank_proposal_case
    result = ok(client.get(path(p, "/schedule")))
    assert result["forecast_matches_saved"] is True
    assert result["saved_forecast_sha256"] == result["calculated_forecast_sha256"] == p["forecast_sha256"]
    original = service.plan
    def changed(terms):
        out = original(terms)
        out["assumption"] += " New calculation version."
        return out
    monkeypatch.setattr(service, "plan", changed)
    result = ok(client.get(path(p, "/schedule")))
    assert result["forecast_matches_saved"] is False
    assert result["saved_forecast_sha256"] != result["calculated_forecast_sha256"]
    assert "fingerprint" in result["warnings"][-1]
    proposal = ok(propose(client, p, line))
    assert proposal["proposal"] is None and any("fingerprint" in r for r in proposal["reasons"])
    new = ok(client.put(path(p), json=edit_body(p)))
    assert new["forecast_sha256"] != p["forecast_sha256"]
    assert ok(client.get(path(p, "/schedule")))["forecast_matches_saved"] is True
    assert db_session.query(LoanPlanRevision).count() == 2


def test_future_statement_date_refused(client, loan_accounts):
    p = linked(client, loan_accounts)
    assert check(client, p, statement_date="2199-01-01").status_code == 422


def test_undated_account_not_offered_or_claimed(client, loan_accounts, db_session):
    account = db_session.get(Account, loan_accounts[1])
    account.created_at = None
    db_session.commit()
    assert account.id not in [a["id"] for a in ok(client.get(BASE + "/principal-accounts"))]
    response = client.post(PROFILES, json=body(principal_account_id=account.id, dedicated_account_confirmed=True))
    assert response.status_code == 422
