"""Test actual Alembic migration, not only ORM create_all, on disposable files."""
from datetime import date
from decimal import Decimal
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session

import app
from app.database import Base
from app.models.accounts import Account, AccountType
from app.models.loan_plan_profiles import LoanPlanProfile, LoanPlanRevision, LoanStatementCheck
from app.schemas.loan_plan_profiles import ProfileCreate, StatementCheckCreate
from app.services.accounting import create_journal_entry
from app.services import loan_plan_profiles

ROOT = Path(app.__file__).resolve().parent.parent
BEFORE = "a83c4d51f8e6"
AFTER = "a84c5d62f9a7"
TABLES = {"loan_plan_profiles", "loan_plan_revisions", "loan_statement_checks"}


def config(path):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["database_url"] = "sqlite:///" + path.as_posix()
    return cfg


def snapshot(path):
    with sqlite3.connect(path) as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        rows = {t: conn.execute('SELECT * FROM "' + t.replace('"', '""') + '"').fetchall()
                for t in tables - TABLES - {"alembic_version"}}
        return tables, rows


def test_additive_loan_schema_and_protected_evidence(tmp_path):
    path = tmp_path / "synthetic.db"
    cfg = config(path)
    # Seed at head so the ORM matches the schema (transactions gained
    # adjustment_approved_* in a later migration), then walk back to BEFORE.
    command.upgrade(cfg, "head")
    engine = create_engine("sqlite:///" + path.as_posix())
    with Session(engine) as db:
        bank = Account(name="Synthetic bank", account_type=AccountType.ASSET, is_active=True)
        loan = Account(name="Synthetic loan", account_type=AccountType.LIABILITY, is_active=True)
        db.add_all([bank, loan])
        db.flush()
        aid = loan.id
        create_journal_entry(db, date(2024, 1, 1), "Synthetic migration loan", [
            {"account_id": bank.id, "debit": Decimal("1200"), "credit": 0},
            {"account_id": loan.id, "debit": 0, "credit": Decimal("1200")}], source_type="manual")
        db.commit()
    engine.dispose()
    command.downgrade(cfg, BEFORE)
    before, rows = snapshot(path)
    command.upgrade(cfg, AFTER)
    after, unchanged = snapshot(path)
    assert after - before == TABLES and before <= after and unchanged == rows
    engine = create_engine("sqlite:///" + path.as_posix())
    for table in TABLES:
        assert {c["name"] for c in inspect(engine).get_columns(table)} == set(Base.metadata.tables[table].columns.keys())
    engine.dispose()
    command.downgrade(cfg, BEFORE)
    assert snapshot(path) == (before, rows)
    command.upgrade(cfg, AFTER)
    engine = create_engine("sqlite:///" + path.as_posix())
    with Session(engine) as db:
        p = loan_plan_profiles.create_profile(db, ProfileCreate.model_validate({
            "record_id": str(uuid4()), "name": "Synthetic loan", "principal_account_id": aid,
            "dedicated_account_confirmed": True, "terms": {"balance_date": "2024-01-31",
            "beginning_balance": "1200.00", "apr_percent": "12", "installments": 3,
            "regular_payment": "400.00", "payoff_at_maturity": True}}))
        check = loan_plan_profiles.save_statement_check(db, p["id"], StatementCheckCreate.model_validate({
            "record_id": str(uuid4()), "revision": 1, "statement_date": "2024-01-31",
            "lender_principal": "1200.00", "reference": "Synthetic statement"}))
        assert check["observed"]["status"] == "matches"
    engine.dispose()
    with pytest.raises(RuntimeError, match="Saved loan planning evidence exists"):
        command.downgrade(cfg, BEFORE)
    engine = create_engine("sqlite:///" + path.as_posix())
    with Session(engine) as db:
        assert db.query(LoanPlanProfile).count() == db.query(LoanPlanRevision).count() == db.query(LoanStatementCheck).count() == 1
    engine.dispose()
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (AFTER,)
    assert snapshot(path) == (after, rows)
