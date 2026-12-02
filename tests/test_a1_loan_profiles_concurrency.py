"""Independent SQLite sessions must not duplicate claims or lose a revision."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.database import Base, enable_sqlite_tuning
from app.models.accounts import Account, AccountType
from app.models.loan_plan_profiles import LoanPlanProfile, LoanPlanRevision, LoanStatementCheck
from app.models.transactions import Transaction
from app.schemas.loan_plan_profiles import ProfileCreate, ProfileUpdate, StatementCheckCreate
from app.services import loan_plan_profiles as service


def body(**kw):
    return {"record_id": str(uuid4()), "name": "Concurrent synthetic loan", "terms": {
        "balance_date": "2024-01-31", "beginning_balance": "1200", "apr_percent": "12",
        "installments": 3, "regular_payment": "400", "payoff_at_maturity": True}, **kw}


def engine_for(path):
    engine = create_engine(f"sqlite:///{path}")
    enable_sqlite_tuning(engine)
    @event.listens_for(engine, "connect")
    def keys(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def company(tmp_path):
    engine = engine_for(tmp_path / "company.db")
    try:
        with Session(engine) as db:
            loan = Account(name="Dedicated loan", account_type=AccountType.LIABILITY, is_active=True)
            db.add(loan);db.flush();loan_id = loan.id;db.commit()
        yield engine, loan_id
    finally:
        engine.dispose()


def parallel(engine, functions, preload=None):
    ready = Barrier(len(functions))
    def run(fn):
        with Session(engine) as db:
            # Preserve a stale identity map entry where requested; the route
            # must lock/reload the profile before testing its revision.
            old = db.get(LoanPlanProfile, preload) if preload else None
            if old:
                assert old.revision == 1
            ready.wait(timeout=10)
            try:
                return 200, fn(db)
            except HTTPException as exc:
                db.rollback()
                return exc.status_code, exc.detail
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        return list(pool.map(run, functions))


def test_simultaneous_create_retry_one_profile(company):
    engine, aid = company
    data = ProfileCreate.model_validate(body(principal_account_id=aid, dedicated_account_confirmed=True))
    results = parallel(engine, [lambda db: service.create_profile(db, data)] * 2)
    assert [status for status, _ in results] == [200, 200]
    assert results[0][1]["id"] == results[1][1]["id"]
    with Session(engine) as db:
        assert db.query(LoanPlanProfile).count() == db.query(LoanPlanRevision).count() == 1
        assert db.query(Transaction).count() == 0


def test_two_profiles_cannot_claim_same_account(company):
    engine, aid = company
    a = ProfileCreate.model_validate(body(principal_account_id=aid, dedicated_account_confirmed=True))
    b = ProfileCreate.model_validate(body(principal_account_id=aid, dedicated_account_confirmed=True))
    results = parallel(engine, [lambda db: service.create_profile(db, a), lambda db: service.create_profile(db, b)])
    assert sorted(status for status, _ in results) == [200, 409]
    with Session(engine) as db:
        assert db.query(LoanPlanProfile).count() == db.query(LoanPlanRevision).count() == 1


def test_concurrent_update_checks_current_revision(company):
    engine, _ = company
    with Session(engine) as db:
        p = service.create_profile(db, ProfileCreate.model_validate(body()))
    a = ProfileUpdate.model_validate({**p["data"], "revision": 1, "reason": "A", "name": "A"})
    b = ProfileUpdate.model_validate({**p["data"], "revision": 1, "reason": "B", "name": "B"})
    results = parallel(engine, [lambda db: service.revise_profile(db, p["id"], a),
                                lambda db: service.revise_profile(db, p["id"], b)], preload=p["id"])
    assert sorted(status for status, _ in results) == [200, 409]
    with Session(engine) as db:
        assert db.get(LoanPlanProfile, p["id"]).revision == 2
        assert db.query(LoanPlanRevision).count() == 2


def test_concurrent_statement_retry_one_observation(company):
    engine, aid = company
    with Session(engine) as db:
        p = service.create_profile(db, ProfileCreate.model_validate(body(principal_account_id=aid, dedicated_account_confirmed=True)))
    check = StatementCheckCreate.model_validate({"record_id": str(uuid4()), "revision": 1,
        "statement_date": "2024-01-31", "lender_principal": "1200", "reference": "January"})
    results = parallel(engine, [lambda db: service.save_statement_check(db, p["id"], check)] * 2)
    assert [status for status, _ in results] == [200, 200]
    assert results[0][1]["id"] == results[1][1]["id"]
    with Session(engine) as db:
        assert db.query(LoanStatementCheck).count() == 1


def test_company_databases_have_independent_identities(tmp_path):
    a, b = (engine_for(tmp_path / name) for name in ("a.db", "b.db"))
    record = str(uuid4())
    try:
        with Session(a) as db:
            p = service.create_profile(db, ProfileCreate.model_validate(body(record_id=record, name="Company A loan")))
        with Session(b) as db:
            assert db.query(LoanPlanProfile).count() == 0
            q = service.create_profile(db, ProfileCreate.model_validate(body(record_id=record, name="Company B loan")))
            assert q["id"] == p["id"] and q["record_id"] == p["record_id"]
            assert service.regenerate(db, q["id"])["profile_name"] == "Company B loan"
        with Session(a) as db:
            assert service.regenerate(db, p["id"])["profile_name"] == "Company A loan"
    finally:
        a.dispose();b.dispose()


def test_regenerating_saved_schedule_does_not_take_sqlite_write_lock(company):
    engine, _ = company
    with Session(engine) as db:
        p = service.create_profile(db, ProfileCreate.model_validate(body()))
    with Session(engine) as db:
        assert service.regenerate(db, p["id"])["forecast_matches_saved"]
        assert not db.connection().connection.dbapi_connection.in_transaction
